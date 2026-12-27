import { useEffect, useState } from 'react';
import { Alert, Button, Card, Descriptions, Form, Input, Modal, Select, Space, Spin, Switch, Tag } from 'antd';
import { api, ApiError, getToken, setToken } from './api';
import { dateTime } from './components';
import type { Account, AccountExport, AuthIssued, Consent, Conversation, Device } from './types';

const errorMessage = (error: unknown) => error instanceof Error ? error.message : 'Connection failed. Check that the API and worker are running.';

const consentTypeLabels: Record<string, string> = {
  xhs_research: 'Xiaohongshu experience research',
  continue_product_search: 'Continue product search',
  price_watch: 'Price watch',
  jd_browser_access: 'JD browser access',
};

const consentStatusColors: Record<string, string> = { pending: 'orange', granted: 'green', denied: 'default', revoked: 'default' };

interface AuthForm {
  email: string;
  password: string;
  display_name?: string;
  device_name?: string;
}

export function AccountPanel() {
  const [account, setAccount] = useState<Account | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [submitting, setSubmitting] = useState(false);
  const [displayName, setDisplayName] = useState('');
  const [savingProfile, setSavingProfile] = useState(false);
  const [savingPersonalization, setSavingPersonalization] = useState(false);
  const [disableConfirm, setDisableConfirm] = useState(false);
  const [consents, setConsents] = useState<Consent[] | null>(null);
  const [loadingConsents, setLoadingConsents] = useState(false);
  const [exported, setExported] = useState<AccountExport | null>(null);
  const [exporting, setExporting] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteConfirm, setDeleteConfirm] = useState('');
  const [deleting, setDeleting] = useState(false);

  async function load() {
    setLoading(true);
    setError('');
    try {
      const profile = await api<{ account: Account; devices: Device[] }>('/auth/me');
      setAccount(profile.account);
      setDevices(profile.devices);
      setDisplayName(profile.account.display_name);
    } catch (reason) {
      if (reason instanceof ApiError && (reason.status === 401 || reason.status === 404)) {
        setToken(null);
      } else {
        setError(errorMessage(reason));
      }
      setAccount(null);
    } finally { setLoading(false); }
  }

  useEffect(() => { if (getToken()) void load(); else setLoading(false); }, []);

  async function submit(values: AuthForm) {
    if (submitting) return;
    setSubmitting(true);
    setError('');
    setNotice('');
    try {
      const payload = mode === 'register'
        ? { email: values.email, password: values.password, display_name: values.display_name ?? '', device_name: values.device_name ?? '' }
        : { email: values.email, password: values.password, device_name: values.device_name ?? '' };
      const issued = await api<AuthIssued>(mode === 'register' ? '/auth/register' : '/auth/login', {
        method: 'POST', body: JSON.stringify(payload),
      });
      setToken(issued.token);
      setAccount(issued.account);
      setDisplayName(issued.account.display_name);
      setNotice(mode === 'register' ? 'Account created. Your sessions, memories and watches are private to this account.' : 'Signed in. Your sessions, memories and watches are private to this account.');
      const profile = await api<{ account: Account; devices: Device[] }>('/auth/me');
      setDevices(profile.devices);
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setSubmitting(false); }
  }

  async function logout() {
    setBusy('logout');
    setError('');
    try { await api('/auth/logout', { method: 'POST' }); }
    catch { /* The token is cleared locally either way. */ }
    setToken(null);
    setAccount(null);
    setDevices([]);
    setConsents(null);
    setExported(null);
    setNotice('Signed out. This device token was revoked.');
    setBusy('');
  }

  async function saveProfile() {
    setSavingProfile(true);
    setError('');
    try {
      const result = await api<{ account: Account }>('/auth/profile', { method: 'PATCH', body: JSON.stringify({ display_name: displayName }) });
      setAccount(result.account);
      setNotice('Display name updated.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setSavingProfile(false); }
  }

  async function setPersonalization(enabled: boolean) {
    setSavingPersonalization(true);
    setError('');
    try {
      const result = await api<{ account: Account }>('/auth/personalization', { method: 'POST', body: JSON.stringify({ enabled }) });
      setAccount(result.account);
      setNotice(enabled ? 'Personalization is on. WorthPilot can save long-term memories you approve.' : 'Personalization is off. All long-term memories were cleared.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setDisableConfirm(false); setSavingPersonalization(false); }
  }

  async function revokeDevice(device: Device) {
    setBusy(device.id);
    setError('');
    try {
      const result = await api<{ device: Device }>(`/auth/devices/${device.id}`, { method: 'DELETE' });
      setDevices(previous => previous.map(item => item.id === result.device.id ? result.device : item));
      setNotice(`Device "${device.device_name || device.id}" revoked. It can no longer access this account.`);
      if (device.id === undefined) await load();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(''); }
  }

  async function loadConsents() {
    setLoadingConsents(true);
    setError('');
    try {
      const sessions = await api<Conversation[]>('/sessions');
      const groups = await Promise.all(sessions.map(item => api<Consent[]>(`/sessions/${item.id}/consents`)));
      setConsents(groups.flat());
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setLoadingConsents(false); }
  }

  async function decide(consent: Consent, allowed: boolean) {
    setBusy(consent.id);
    setError('');
    try {
      const updated = await api<Consent>(`/consents/${consent.id}/decision`, { method: 'POST', body: JSON.stringify({ allowed }) });
      setConsents(previous => previous?.map(item => item.id === updated.id ? updated : item) ?? null);
      setNotice(allowed ? 'Consent granted. You can revoke it at any time.' : 'Consent denied. The action will not run.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(''); }
  }

  async function revoke(consent: Consent) {
    setBusy(consent.id);
    setError('');
    try {
      const updated = await api<Consent>(`/consents/${consent.id}/revoke`, { method: 'POST' });
      setConsents(previous => previous?.map(item => item.id === updated.id ? updated : item) ?? null);
      setNotice('Consent revoked.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(''); }
  }

  async function exportData() {
    setExporting(true);
    setError('');
    try {
      const result = await api<AccountExport>('/account/export');
      setExported(result);
      try {
        const blob = new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = 'worthpilot-account-export.json';
        link.click();
        URL.revokeObjectURL(url);
      } catch { /* The preview below still shows the export if a download is not available. */ }
      setNotice('Account export prepared.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setExporting(false); }
  }

  async function deleteAccount() {
    if (deleteConfirm.trim().toUpperCase() !== 'DELETE') { setError('Type DELETE to confirm account deletion.'); return; }
    setDeleting(true);
    setError('');
    try {
      await api('/account', { method: 'DELETE' });
      setToken(null);
      setAccount(null);
      setDevices([]);
      setConsents(null);
      setExported(null);
      setDeleteOpen(false);
      setDeleteConfirm('');
      setNotice('Account deleted. Sessions, runs, preferences, memories and watches were removed.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setDeleting(false); }
  }

  if (loading) return <div className="panel-stack"><Spin aria-label="Loading account" /></div>;

  if (!account) {
    return <div className="panel-stack">
      {error && <Alert type="error" title={error} showIcon closable onClose={() => setError('')} />}
      {notice && <Alert type="info" title={notice} showIcon closable onClose={() => setNotice('')} />}
      <Card title={mode === 'register' ? 'Create an account' : 'Sign in'}>
        <p className="subtle">An account keeps your sessions, memories and price watches private. Each account can only see its own data. Passwords and tokens are never written to logs.</p>
        <Space wrap style={{ marginBottom: 16 }}>
          <Button type={mode === 'login' ? 'primary' : 'default'} onClick={() => setMode('login')}>Existing account</Button>
          <Button type={mode === 'register' ? 'primary' : 'default'} onClick={() => setMode('register')}>New account</Button>
        </Space>
        <Form layout="vertical" key={mode} onFinish={values => { void submit(values); }} initialValues={{ device_name: 'Web browser' }}>
          <div className="form-row">
            <Form.Item name="email" label="Email" rules={[{ required: true, message: 'Enter your email.' }, { type: 'email', message: 'Enter a valid email.' }]}>
              <Input aria-label="Email" maxLength={254} autoComplete="email" />
            </Form.Item>
            <Form.Item name="password" label="Password" rules={[{ required: true, message: 'Enter your password.' }]}>
              <Input.Password aria-label="Password" maxLength={256} autoComplete={mode === 'register' ? 'new-password' : 'current-password'} />
            </Form.Item>
          </div>
          <div className="form-row">
            {mode === 'register' && <Form.Item name="display_name" label="Display name (optional)"><Input aria-label="Display name" maxLength={80} /></Form.Item>}
            <Form.Item name="device_name" label="Device name (optional)"><Input aria-label="Device name" maxLength={80} /></Form.Item>
          </div>
          <Button type="primary" htmlType="submit" loading={submitting}>{mode === 'register' ? 'Create account' : 'Sign in'}</Button>
        </Form>
      </Card>
    </div>;
  }

  return <div className="panel-stack">
    {error && <Alert type="error" title={error} showIcon closable onClose={() => setError('')} />}
    {notice && <Alert type="info" title={notice} showIcon closable onClose={() => setNotice('')} />}
    <Card title="Your account" extra={<Button onClick={() => { void logout(); }} loading={busy === 'logout'}>Sign out</Button>}>
      <Descriptions column={1} size="small" items={[
        { key: 'email', label: 'Email', children: account.email },
        { key: 'id', label: 'Account ID', children: <span className="mono">{account.id}</span> },
        { key: 'created', label: 'Created', children: dateTime(account.created_at) },
      ]} />
      <Space wrap className="inline-form">
        <Input aria-label="Display name" maxLength={80} value={displayName} onChange={event => setDisplayName(event.target.value)} placeholder="Display name" style={{ width: 260 }} />
        <Button onClick={() => { void saveProfile(); }} loading={savingProfile}>Save display name</Button>
      </Space>
    </Card>
    <Card title="Personalization">
      <div className="pref-row">
        <div>
          <strong>Long-term memory</strong>
          <p className="subtle">When off, WorthPilot does not recall or save long-term memories and turning it off clears your memory center. Your sessions and preferences are kept.</p>
        </div>
        <Switch aria-label="Long-term memory personalization" checked={account.personalization_enabled} loading={savingPersonalization}
          onChange={checked => { if (checked) void setPersonalization(true); else setDisableConfirm(true); }} />
      </div>
    </Card>
    <Card title={`Devices · ${devices.length}`}>
      <p className="subtle">Each sign-in issues a device token. Revoke a device you no longer trust to end its access.</p>
      <div className="panel-list">{devices.map(device => <div key={device.id} className="device-item">
        <Space wrap><strong>{device.device_name || 'Unnamed device'}</strong>{device.revoked_at ? <Tag>Revoked</Tag> : <Tag color="green">Active</Tag>}</Space>
        <p className="subtle">Created {dateTime(device.created_at)} · Last used {device.last_used_at ? dateTime(device.last_used_at) : '—'} · Expires {dateTime(device.expires_at)}</p>
        <p className="mono subtle">{device.id}</p>
        {!device.revoked_at && <Button size="small" danger aria-label={`Revoke device ${device.device_name || device.id}`} loading={busy === device.id} onClick={() => { void revokeDevice(device); }}>Revoke</Button>}
      </div>)}</div>
    </Card>
    <Card title="Consent records" extra={<Button onClick={() => { void loadConsents(); }} loading={loadingConsents}>Load consent records</Button>}>
      <p className="subtle">Every consent request is recorded with what it covers and why. You can grant, deny or revoke it here.</p>
      {consents !== null && <div className="panel-list">{consents.length ? consents.map(consent => <div key={consent.id} className="consent-item">
        <Space wrap><strong>{consentTypeLabels[consent.type] ?? consent.type}</strong><Tag color={consentStatusColors[consent.status]}>{consent.status}</Tag>{consent.executed_at && <Tag color="blue">Executed</Tag>}</Space>
        <p className="subtle">{consent.explanation}</p>
        <p className="subtle">Session <span className="mono">{consent.session_id}</span> · Requested {dateTime(consent.created_at)}{consent.decided_at ? ` · Decided ${dateTime(consent.decided_at)}` : ''}{consent.decided_at ? ` via ${consent.decision_source ?? 'unknown'}` : ''}</p>
        <Space wrap>
          {consent.status === 'pending' && <>
            <Button size="small" type="primary" disabled={busy === consent.id} onClick={() => { void decide(consent, true); }}>Allow</Button>
            <Button size="small" disabled={busy === consent.id} onClick={() => { void decide(consent, false); }}>Deny</Button>
          </>}
          {consent.status === 'granted' && !consent.executed_at && <Button size="small" danger disabled={busy === consent.id} onClick={() => { void revoke(consent); }}>Revoke</Button>}
        </Space>
      </div>) : <p className="subtle">No consent records yet.</p>}</div>}
    </Card>
    <Card title="Export or delete your data">
      <p className="subtle">Export downloads a JSON file with your account, devices, sessions, runs, preferences and memories. Deleting your account removes them permanently.</p>
      <Space wrap>
        <Button onClick={() => { void exportData(); }} loading={exporting}>Export my data</Button>
        <Button danger onClick={() => setDeleteOpen(true)}>Delete account</Button>
      </Space>
      {exported && <details className="export-preview">
        <summary>Export preview · {exported.exported_at}</summary>
        <pre className="facts-json">{JSON.stringify(exported, null, 2)}</pre>
      </details>}
    </Card>
    <Modal title="Turn off personalization?" open={disableConfirm} onCancel={() => setDisableConfirm(false)} onOk={() => { void setPersonalization(false); }} okText="Turn off and clear memory" okButtonProps={{ danger: true }} confirmLoading={savingPersonalization}>
      <p>Turning off personalization permanently clears all long-term memories. You can turn it back on later; it will start empty.</p>
    </Modal>
    <Modal title="Delete your account?" open={deleteOpen} onCancel={() => { setDeleteOpen(false); setDeleteConfirm(''); }} footer={<Space>
      <Button onClick={() => { setDeleteOpen(false); setDeleteConfirm(''); }}>Cancel</Button>
      <Button danger loading={deleting} disabled={deleteConfirm.trim().toUpperCase() !== 'DELETE'} onClick={() => { void deleteAccount(); }}>Delete account</Button>
    </Space>}>
      <p>This permanently deletes your account, sessions, runs, preferences, memories and price watches. It cannot be undone. Export your data first if you want a copy.</p>
      <Input aria-label="Type DELETE to confirm" value={deleteConfirm} onChange={event => setDeleteConfirm(event.target.value)} placeholder="Type DELETE to confirm" />
    </Modal>
  </div>;
}
