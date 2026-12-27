import { useEffect, useState } from 'react';
import { Alert, Button, Card, Form, Input, Modal, Select, Space, Spin, Switch, Tag } from 'antd';
import { api } from './api';
import { dateTime } from './components';
import type { Account, Memory, MemoryKind } from './types';

const errorMessage = (error: unknown) => error instanceof Error ? error.message : 'Connection failed. Check that the API and worker are running.';

const kindLabels: Record<MemoryKind, string> = {
  owned_device: 'Device I own',
  brand_taboo: 'Brand to avoid',
  long_term_use: 'Long-term use',
  preference: 'Preference',
};

const kindOptions = (Object.keys(kindLabels) as MemoryKind[]).map(value => ({ value, label: kindLabels[value] }));

const sourceLabels: Record<string, string> = { user_stated: 'You told us', inferred: 'Inferred', confirmed: 'Confirmed by you' };
const sourceColors: Record<string, string> = { user_stated: 'blue', inferred: 'orange', confirmed: 'green' };

const filterOptions = [
  { value: 'all', label: 'All memories' },
  { value: 'active', label: 'Active' },
  { value: 'pending_confirmation', label: 'Awaiting confirmation' },
];

const kindLabelsList = (Object.keys(kindLabels) as MemoryKind[]).map(value => ({ value, label: kindLabels[value] }));

export function MemoryPanel({ onOpenAccount }: { onOpenAccount?: () => void }) {
  const [memories, setMemories] = useState<Memory[]>([]);
  const [account, setAccount] = useState<Account | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [filter, setFilter] = useState('all');
  const [adding, setAdding] = useState(false);
  const [newKind, setNewKind] = useState<MemoryKind>('preference');
  const [newValue, setNewValue] = useState('');
  const [newCategory, setNewCategory] = useState('');
  const [editing, setEditing] = useState<Memory | null>(null);
  const [editValue, setEditValue] = useState('');
  const [clearing, setClearing] = useState(false);
  const [recallQuery, setRecallQuery] = useState('');
  const [recallResults, setRecallResults] = useState<Memory[] | null>(null);
  const [recalling, setRecalling] = useState(false);
  const [disableConfirm, setDisableConfirm] = useState(false);
  const [savingPersonalization, setSavingPersonalization] = useState(false);

  async function load() {
    setLoading(true);
    setError('');
    try {
      const response = await api<{ memories: Memory[] }>('/memories');
      setMemories(response.memories);
    } catch (reason) { setError(errorMessage(reason)); }
    try {
      const profile = await api<{ account: Account }>('/auth/me');
      setAccount(profile.account);
    } catch { setAccount(null); }
    finally { setLoading(false); }
  }

  useEffect(() => { void load(); }, []);

  async function confirm(memory: Memory) {
    setBusyId(memory.id);
    setError('');
    try {
      const updated = await api<Memory>(`/memories/${memory.id}/confirm`, { method: 'POST' });
      setMemories(previous => previous.map(item => item.id === updated.id ? updated : item));
      setNotice('Memory confirmed. It is now active and can be recalled in future conversations.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusyId(''); }
  }

  async function remove(memory: Memory) {
    setBusyId(memory.id);
    setError('');
    try {
      await api<Memory>(`/memories/${memory.id}`, { method: 'DELETE' });
      setMemories(previous => previous.filter(item => item.id !== memory.id));
      setRecallResults(previous => previous?.filter(item => item.id !== memory.id) ?? null);
      setNotice('Memory deleted. It will no longer be used in future conversations.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusyId(''); }
  }

  async function saveEdit() {
    if (!editing) return;
    const value = editValue.trim();
    if (!value) { setError('Enter the memory value.'); return; }
    setBusyId(editing.id);
    setError('');
    try {
      const updated = await api<Memory>(`/memories/${editing.id}`, {
        method: 'PATCH', body: JSON.stringify({ value }),
      });
      setMemories(previous => previous.map(item => item.id === updated.id ? updated : item));
      setEditing(null);
      setNotice('Memory updated.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusyId(''); }
  }

  async function add() {
    const value = newValue.trim();
    if (!value) { setError('Enter the memory value.'); return; }
    setAdding(true);
    setError('');
    try {
      const created = await api<Memory>('/memories', {
        method: 'POST',
        body: JSON.stringify({ kind: newKind, value, source: 'user_stated', confidence: 1, status: 'active', category: newCategory.trim() || null }),
      });
      setMemories(previous => [created, ...previous]);
      setNewValue('');
      setNewCategory('');
      setNotice('Memory added. WorthPilot will use it in future conversations.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setAdding(false); }
  }

  async function clearAll() {
    setClearing(true);
    setError('');
    try {
      const result = await api<{ deleted: number }>('/memories', { method: 'DELETE' });
      setMemories([]);
      setRecallResults(null);
      setNotice(`Deleted ${result.deleted} memories. WorthPilot will not recall them.`);
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setClearing(false); }
  }

  async function recall() {
    const query = recallQuery.trim();
    if (!query) return;
    setRecalling(true);
    setError('');
    try {
      const response = await api<{ memories: Memory[] }>(`/memories/recall?q=${encodeURIComponent(query)}&limit=10`);
      setRecallResults(response.memories);
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setRecalling(false); }
  }

  async function setPersonalization(enabled: boolean) {
    setSavingPersonalization(true);
    setError('');
    try {
      const result = await api<{ account: Account }>('/auth/personalization', {
        method: 'POST', body: JSON.stringify({ enabled }),
      });
      setAccount(result.account);
      if (!enabled) {
        setMemories([]);
        setRecallResults(null);
        setNotice('Personalization is off. All long-term memories were cleared.');
      } else {
        setNotice('Personalization is on. WorthPilot can save long-term memories you approve.');
      }
    } catch (reason) { setError(errorMessage(reason)); }
    finally {
      setDisableConfirm(false);
      setSavingPersonalization(false);
    }
  }

  const visible = filter === 'all' ? memories : memories.filter(item => item.status === filter);
  const pending = memories.filter(item => item.status === 'pending_confirmation');
  const active = memories.filter(item => item.status === 'active');

  return <div className="panel-stack">
    {error && <Alert type="error" title={error} showIcon closable onClose={() => setError('')} />}
    {notice && <Alert type="info" title={notice} showIcon closable onClose={() => setNotice('')} />}
    <Card title="Personalization">
      <div className="pref-row">
        <div>
          <strong>Long-term memory</strong>
          <p className="subtle">WorthPilot only saves long-term facts and preferences that you state or confirm. Temporary budgets and one-off requests are never stored. Important inferred preferences stay as suggestions until you confirm them.</p>
        </div>
        {account ? <Switch aria-label="Long-term memory personalization" checked={account.personalization_enabled} loading={savingPersonalization}
          onChange={checked => { if (checked) void setPersonalization(true); else setDisableConfirm(true); }} /> : <Space>
          <span className="subtle">Sign in to manage personalization.</span>
          {onOpenAccount && <Button onClick={onOpenAccount}>Go to Account</Button>}
        </Space>}
      </div>
    </Card>
    <Card title={`Memories awaiting confirmation · ${pending.length}`}>
      <p className="subtle">Inferred preferences are labelled with their source and confidence. Confirm the ones that are right; delete the rest.</p>
      {loading && <Spin size="small" aria-label="Loading memories" />}
      {!loading && !pending.length && <p className="subtle">No suggestions waiting for confirmation.</p>}
      <div className="panel-list">{pending.map(memory => <div key={memory.id} className="memory-item">
        <Space wrap><strong>{memory.value}</strong><Tag>{kindLabels[memory.kind]}</Tag><Tag color={sourceColors[memory.source] ?? 'default'}>{sourceLabels[memory.source] ?? memory.source}</Tag><Tag color="orange">Confidence {Math.round(memory.confidence * 100)}%</Tag></Space>
        <p className="subtle">Added {dateTime(memory.created_at)}{memory.category ? ` · Category: ${memory.category}` : ''}</p>
        <Space wrap>
          <Button size="small" type="primary" aria-label={`Confirm memory ${memory.value}`} loading={busyId === memory.id} onClick={() => { void confirm(memory); }}>Confirm</Button>
          <Button size="small" onClick={() => { setEditing(memory); setEditValue(memory.value); }}>Edit</Button>
          <Button size="small" danger aria-label={`Delete memory ${memory.value}`} disabled={busyId === memory.id} onClick={() => { void remove(memory); }}>Delete</Button>
        </Space>
      </div>)}</div>
    </Card>
    <Card title={`Long-term memories · ${active.length}`} extra={<Select aria-label="Filter memories" value={filter} options={filterOptions} onChange={setFilter} style={{ width: 190 }} />}>
      {!loading && !visible.length && <p className="subtle">{memories.length ? 'No memories match this filter.' : 'No long-term memories yet. Tell WorthPilot something durable, such as the device you own, or add one below.'}</p>}
      <div className="panel-list">{visible.map(memory => <div key={memory.id} className="memory-item">
        <Space wrap><strong>{memory.value}</strong><Tag>{kindLabels[memory.kind]}</Tag><Tag color={sourceColors[memory.source] ?? 'default'}>{sourceLabels[memory.source] ?? memory.source}</Tag>{memory.status === 'pending_confirmation' && <Tag color="orange">Awaiting confirmation</Tag>}</Space>
        <p className="subtle">Source: {sourceLabels[memory.source] ?? memory.source} · Confidence {Math.round(memory.confidence * 100)}% · Updated {dateTime(memory.updated_at)}{memory.category ? ` · Category: ${memory.category}` : ''}</p>
        <Space wrap>
          <Button size="small" aria-label={`Edit memory ${memory.value}`} disabled={busyId === memory.id} onClick={() => { setEditing(memory); setEditValue(memory.value); }}>Edit</Button>
          <Button size="small" danger aria-label={`Delete memory ${memory.value}`} disabled={busyId === memory.id} onClick={() => { void remove(memory); }}>Delete</Button>
          {memory.status === 'pending_confirmation' && <Button size="small" type="primary" onClick={() => { void confirm(memory); }}>Confirm</Button>}
        </Space>
      </div>)}</div>
    </Card>
    <Card title="Add a memory">
      <Form layout="vertical" onFinish={() => { void add(); }}>
        <div className="form-row thirds">
          <Form.Item label="Kind"><Select aria-label="Memory kind" value={newKind} options={kindOptions} onChange={value => setNewKind(value)} /></Form.Item>
          <Form.Item label="Value" required><Input aria-label="Memory value" maxLength={200} value={newValue} onChange={event => setNewValue(event.target.value)} placeholder="For example: I own a MacBook Pro 14" /></Form.Item>
          <Form.Item label="Category (optional)"><Input aria-label="Memory category" maxLength={32} value={newCategory} onChange={event => setNewCategory(event.target.value)} placeholder="For example: laptop" /></Form.Item>
        </div>
        <Button type="primary" htmlType="submit" loading={adding}>Add memory</Button>
      </Form>
      <Space wrap style={{ marginTop: 16 }}>
        <Button danger disabled={!memories.length} onClick={() => setClearing(true)}>Clear all memories</Button>
      </Space>
    </Card>
    <Card title="Test memory recall">
      <p className="subtle">Ask what WorthPilot would recall for a sentence. Only active memories are returned.</p>
      <Space wrap className="recall-form">
        <Input aria-label="Recall test message" value={recallQuery} maxLength={500} onChange={event => setRecallQuery(event.target.value)} placeholder="For example: recommend a laptop for my current setup" onPressEnter={() => { void recall(); }} />
        <Button onClick={() => { void recall(); }} loading={recalling} disabled={!recallQuery.trim()}>Test recall</Button>
      </Space>
      {recallResults !== null && <div className="panel-list">{recallResults.length ? recallResults.map(memory => <div key={memory.id} className="memory-item">
        <Space wrap><strong>{memory.value}</strong><Tag>{kindLabels[memory.kind]}</Tag><Tag color="green">Active</Tag></Space>
      </div>) : <p className="subtle">No active memories matched this sentence.</p>}</div>}
    </Card>
    <Modal title="Edit memory" open={!!editing} onCancel={() => setEditing(null)} onOk={() => { void saveEdit(); }} okText="Save memory" confirmLoading={!!editing && busyId === editing.id}>
      <p>Update what WorthPilot remembers. Changes apply to future conversations.</p>
      <Input aria-label="Edited memory value" maxLength={200} value={editValue} onChange={event => setEditValue(event.target.value)} />
    </Modal>
    <Modal title="Clear all memories?" open={clearing} onCancel={() => setClearing(false)} onOk={() => { setClearing(false); void clearAll(); }} okText="Delete all memories" okButtonProps={{ danger: true }}>
      <p>This permanently deletes all {memories.length} long-term memories. WorthPilot will not recall them. Your sessions and preferences are kept.</p>
    </Modal>
    <Modal title="Turn off personalization?" open={disableConfirm} onCancel={() => setDisableConfirm(false)} onOk={() => { void setPersonalization(false); }} okText="Turn off and clear memory" okButtonProps={{ danger: true }} confirmLoading={savingPersonalization}>
      <p>Turning off personalization permanently clears all long-term memories. You can turn it back on later; it will start empty. Your sessions and preferences are kept.</p>
    </Modal>
  </div>;
}
