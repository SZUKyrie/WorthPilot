import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Checkbox, Modal, Select, Space, Spin } from 'antd';
import { api, ApiError } from './api';
import { dateTime } from './components';
import type { LaptopPreference, LaptopPreferences } from './types';

export const preferenceOptions: { value: LaptopPreference; label: string }[] = [
  { value: 'lower_price', label: 'Lower price' },
  { value: 'more_ram', label: 'More memory' },
  { value: 'more_storage', label: 'More storage' },
];

function preferenceSummary(preferences: LaptopPreference[]) {
  return preferences.map(preference => preferenceOptions.find(option => option.value === preference)?.label ?? preference).join(' → ') || 'Not set';
}

export function PreferencesPanel({ current, onApply, disabled = false }: {
  current: LaptopPreference[]; onApply: (preferences: LaptopPreference[]) => void; disabled?: boolean;
}) {
  const [saved, setSaved] = useState<LaptopPreferences>();
  const [draft, setDraft] = useState<LaptopPreference[]>([]);
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const lifecycle = useRef<AbortController | null>(null);
  const mutation = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    lifecycle.current = controller;
    void api<LaptopPreferences>('/preferences/laptop', { signal: controller.signal }).then(result => {
      if (controller.signal.aborted) return;
      setSaved(result);
      setDraft(result.preferences);
    }).catch(reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : 'Could not load preferences');
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, []);

  async function persist(method: 'PUT' | 'DELETE') {
    const controller = lifecycle.current;
    if (!saved || !controller || controller.signal.aborted || mutation.current || (method === 'PUT' && !confirmed)) return;
    mutation.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await api<LaptopPreferences>(method === 'DELETE' ? `/preferences/laptop?expected_revision=${saved.revision}` : '/preferences/laptop', {
        method, signal: controller.signal,
        ...(method === 'PUT' ? { body: JSON.stringify({ expected_revision: saved.revision, preferences: draft, confirmed: true }) } : {}),
      });
      if (controller.signal.aborted) return;
      setSaved(result);
      setDraft(result.preferences);
      setConfirmed(false);
      setDeleteOpen(false);
      setNotice(method === 'PUT' ? 'Preferences saved. Your current request is unchanged.' : 'Preferences deleted. Your current request is unchanged.');
    } catch (reason) {
      if (controller.signal.aborted) return;
      setConfirmed(false);
      setDeleteOpen(false);
      if (reason instanceof ApiError && reason.status === 409) {
        setError('Preference revision conflict: another action changed your saved preferences. Loading the latest version. Your draft and current request are unchanged; please confirm again before continuing.');
        try {
          const latest = await api<LaptopPreferences>('/preferences/laptop', { signal: controller.signal });
          if (!controller.signal.aborted) {
            setSaved(latest);
            setError('Preference revision conflict: the latest version has been loaded. Your draft and current request are unchanged; please confirm again before continuing.');
          }
        } catch {
          if (!controller.signal.aborted) {
            setSaved(undefined);
            setError('Preference revision conflict: the latest version could not be loaded. Refresh the page before trying again. Your current request is unchanged.');
          }
        }
      } else setError(reason instanceof Error ? reason.message : 'Could not update preferences');
    } finally {
      mutation.current = false;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section className="preferences-panel" aria-label="Saved laptop preferences">
    <h3>Saved laptop preferences</h3>
    <p className="subtle">For this local, single-user workspace only. Saved preferences are separate from your current request. Nothing is saved or applied automatically.</p>
    <p>Current soft preferences: {preferenceSummary(current)}</p>
    {loading && <Spin size="small" aria-label="Loading saved preferences" />}
    {saved && <><p>Saved preferences: {preferenceSummary(saved.preferences)}</p><p className="subtle">Revision {saved.revision} · {saved.updated_at ? dateTime(saved.updated_at) : 'Not saved yet'}</p></>}
    {error && <Alert type="warning" title={error} showIcon />}
    {notice && <Alert type="info" title={notice} showIcon />}
    <Button disabled={!saved || loading || busy || disabled} onClick={() => {
      if (!saved) return;
      onApply([...saved.preferences]);
      setNotice('Applied to your current soft preferences. Budget, market, currency and other requirements are unchanged. Starting a run still requires a separate confirmation.');
    }}>Apply saved preferences</Button>
    <label htmlFor="stable-preferences">Preference draft (prioritized in selection order)</label>
    <Select id="stable-preferences" mode="multiple" value={draft} options={preferenceOptions} placeholder="Choose soft preferences to save across sessions" disabled={loading || busy || disabled || !saved} onChange={values => { setDraft(values); setConfirmed(false); setNotice(''); }} />
    <p className="subtle">Apply replaces only the current soft preferences, not your budget, market, currency, purpose or required criteria. Save updates only saved preferences, not your current request.</p>
    <Checkbox checked={confirmed} disabled={loading || busy || disabled || !saved} onChange={event => setConfirmed(event.target.checked)}>Confirm saving this draft as preferences across sessions</Checkbox>
    <Space wrap>
      <Button disabled={!saved || !confirmed || loading || busy || disabled} onClick={() => { void persist('PUT'); }}>Save preferences</Button>
      <Button danger disabled={!saved || loading || busy || disabled} onClick={() => setDeleteOpen(true)}>Delete preferences</Button>
    </Space>
    <Modal title="Delete saved preferences?" open={deleteOpen} onCancel={() => setDeleteOpen(false)} onOk={() => { void persist('DELETE'); }} okText="Confirm deletion" cancelText="Cancel" confirmLoading={busy} okButtonProps={{ danger: true }}><p>This clears only saved preferences, not the current form or historical reports. Preferences will only be remembered again if you explicitly save them.</p></Modal>
  </section>;
}
