import { useEffect, useState } from 'react';
import { Alert, Button, Card, Descriptions, Form, Input, InputNumber, Modal, Select, Space, Spin, Tag } from 'antd';
import { api } from './api';
import { dateTime } from './components';
import type { Watch, WatchCurrency, WatchMarket, WatchNotification, WatchStatus } from './types';

const errorMessage = (error: unknown) => error instanceof Error ? error.message : 'Connection failed. Check that the API and worker are running.';

export const watchMarkets: { value: WatchMarket; label: string; currency: WatchCurrency }[] = [
  { value: 'EBAY_US', label: 'eBay · US (USD)', currency: 'USD' },
  { value: 'SHOP_US', label: 'Shop catalog · US (USD)', currency: 'USD' },
  { value: 'BESTBUY_US', label: 'Best Buy · US (USD)', currency: 'USD' },
  { value: 'JD_CN', label: 'JD · Mainland China (CNY)', currency: 'CNY' },
  { value: 'PDD_CN', label: 'Pinduoduo · Mainland China (CNY)', currency: 'CNY' },
  { value: 'TAOBAO_CN', label: 'Taobao · Mainland China (CNY)', currency: 'CNY' },
];

const watchStatusColors: Record<WatchStatus, string> = {
  active: 'processing', paused: 'warning', expired: 'default', cancelled: 'default',
};

const filterOptions = [
  { value: 'all', label: 'All statuses' },
  { value: 'active', label: 'Active' },
  { value: 'paused', label: 'Paused' },
  { value: 'expired', label: 'Expired' },
  { value: 'cancelled', label: 'Cancelled' },
];

interface WatchForm {
  title?: string;
  source: string;
  source_item_id: string;
  market: WatchMarket;
  currency: WatchCurrency;
  url: string;
  target_price: string;
}

export function WatchesPanel() {
  const [form] = Form.useForm<WatchForm>();
  const selectedMarket = Form.useWatch('market', form);
  const [watches, setWatches] = useState<Watch[]>([]);
  const [notifications, setNotifications] = useState<WatchNotification[]>([]);
  const [filter, setFilter] = useState('all');
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [editing, setEditing] = useState<Watch | null>(null);
  const [editTarget, setEditTarget] = useState('');

  async function load() {
    setLoading(true);
    try {
      const [watchRows, notificationRows] = await Promise.all([
        api<Watch[]>('/watches'), api<WatchNotification[]>('/notifications'),
      ]);
      setWatches(watchRows);
      setNotifications(notificationRows);
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setLoading(false); }
  }

  useEffect(() => { void load(); }, []);

  async function create(values: WatchForm) {
    if (submitting) return;
    setSubmitting(true);
    setError('');
    setNotice('');
    try {
      const created = await api<Watch>('/watches', {
        method: 'POST',
        body: JSON.stringify({ ...values, title: values.title?.trim() || undefined, target_price: String(values.target_price) }),
      });
      setWatches(previous => [created, ...previous]);
      form.resetFields();
      form.setFieldsValue({ market: 'EBAY_US', currency: 'USD' });
      setNotice('Price watch created. It will be rechecked on the schedule and notify you when the target is reached.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setSubmitting(false); }
  }

  async function act(identifier: string, action: 'pause' | 'resume' | 'cancel') {
    setBusyId(identifier);
    setError('');
    setNotice('');
    try {
      const updated = await api<Watch>(`/watches/${identifier}/${action}`, { method: 'POST' });
      setWatches(previous => previous.map(item => item.id === updated.id ? updated : item));
      setNotice(action === 'pause' ? 'Watch paused. No checks run while it is paused.'
        : action === 'resume' ? 'Watch resumed. Checks will continue on the schedule.'
        : 'Watch cancelled. No further checks or notifications will be sent.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusyId(''); }
  }

  async function saveTarget() {
    if (!editing) return;
    const target = String(editTarget ?? '').trim();
    if (!target) { setError('Enter a target price.'); return; }
    setBusyId(editing.id);
    setError('');
    setNotice('');
    try {
      const updated = await api<Watch>(`/watches/${editing.id}`, {
        method: 'PATCH', body: JSON.stringify({ target_price: target }),
      });
      setWatches(previous => previous.map(item => item.id === updated.id ? updated : item));
      setEditing(null);
      setNotice('Target price updated.');
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setBusyId(''); }
  }

  const visible = filter === 'all' ? watches : watches.filter(item => item.status === filter);

  return <div className="panel-stack">
    {error && <Alert type="error" title={error} showIcon closable onClose={() => setError('')} />}
    {notice && <Alert type="info" title={notice} showIcon closable onClose={() => setNotice('')} />}
    <Card title="Create a price watch">
      <p className="subtle">WorthPilot rechecks the listing on a schedule and sends an in-app notification when the price reaches your target. A watch never buys anything or contacts a seller.</p>
      <Form form={form} layout="vertical" onFinish={create} initialValues={{ market: 'EBAY_US', currency: 'USD' }}>
        <div className="form-row">
          <Form.Item name="title" label="Watch name (optional)"><Input maxLength={300} placeholder="For example: Aurora 16" /></Form.Item>
          <Form.Item name="url" label="Product link" rules={[{ required: true, message: 'Enter the product link.' }, { type: 'url', message: 'Enter an http(s) link.' }]}><Input maxLength={2048} placeholder="https://" /></Form.Item>
        </div>
        <div className="form-row">
          <Form.Item name="source" label="Source" rules={[{ required: true, message: 'Enter the source identifier.' }]}><Input maxLength={64} placeholder="For example: shop_catalog" /></Form.Item>
          <Form.Item name="source_item_id" label="Source item ID" rules={[{ required: true, message: 'Enter the source item ID.' }]}><Input maxLength={256} placeholder="The item ID from the source" /></Form.Item>
        </div>
        <div className="form-row thirds">
          <Form.Item name="market" label="Market" rules={[{ required: true, message: 'Choose a market.' }]}>
            <Select options={watchMarkets.map(item => ({ value: item.value, label: item.label }))} onChange={value => form.setFieldValue('currency', watchMarkets.find(item => item.value === value)?.currency ?? 'USD')} />
          </Form.Item>
          <Form.Item name="currency" label="Currency" rules={[{ required: true }]}>
            <Select options={(selectedMarket?.endsWith('_CN') ? ['CNY'] : ['USD']).map(value => ({ value, label: value }))} />
          </Form.Item>
          <Form.Item name="target_price" label="Target price" rules={[{ required: true, message: 'Enter a target price.' }]}>
            <InputNumber stringMode min="0" max="9999999999.99" precision={2} style={{ width: '100%' }} placeholder="899.00" />
          </Form.Item>
        </div>
        <Button type="primary" htmlType="submit" loading={submitting}>Create watch</Button>
      </Form>
    </Card>
    <Card title={`Your price watches · ${watches.length}`} extra={<Select aria-label="Filter watches by status" value={filter} options={filterOptions} onChange={setFilter} style={{ width: 160 }} />}>
      {loading && <Spin size="small" aria-label="Loading watches" />}
      {!loading && !visible.length && <p className="subtle">{watches.length ? 'No watches match this status.' : 'No price watches yet. Create one above with a product link and your target price.'}</p>}
      <div className="panel-list">{visible.map(watch => <div key={watch.id} className="watch-item" role="group" aria-label={`Watch ${watch.title}`}>
        <Space wrap><strong>{watch.title}</strong><Tag color={watchStatusColors[watch.status]}>{watch.status}</Tag></Space>
        <Descriptions column={1} size="small" items={[
          { key: 'item', label: 'Source', children: `${watch.source} · ${watch.source_item_id} · ${watch.market}` },
          { key: 'target', label: 'Target price', children: `${watch.currency} ${watch.target_price}` },
          { key: 'last', label: 'Last observed price', children: watch.last_price === null ? 'Not checked yet' : `${watch.currency} ${watch.last_price}` },
          { key: 'checked', label: 'Last checked', children: watch.last_checked_at ? dateTime(watch.last_checked_at) : 'Not checked yet' },
          { key: 'link', label: 'Product link', children: <a href={watch.url} target="_blank" rel="noopener noreferrer">Open listing ↗</a> },
        ]} />
        {(watch.status === 'active' || watch.status === 'paused') && <div className="watch-actions">
          {watch.status === 'active' && <Button aria-label={`Pause watch ${watch.title}`} disabled={busyId === watch.id} onClick={() => { void act(watch.id, 'pause'); }}>Pause</Button>}
          {watch.status === 'paused' && <Button aria-label={`Resume watch ${watch.title}`} disabled={busyId === watch.id} onClick={() => { void act(watch.id, 'resume'); }}>Resume</Button>}
          <Button aria-label={`Update target for ${watch.title}`} disabled={busyId === watch.id} onClick={() => { setEditing(watch); setEditTarget(watch.target_price); }}>Update target</Button>
          <Button aria-label={`Cancel watch ${watch.title}`} danger disabled={busyId === watch.id} onClick={() => { void act(watch.id, 'cancel'); }}>Cancel watch</Button>
        </div>}
      </div>)}</div>
    </Card>
    <Card title={`Notifications · ${notifications.length}`}>
      {!loading && !notifications.length && <p className="subtle">No notifications yet. When a watched price reaches your target, the alert appears here.</p>}
      <div className="panel-list">{notifications.map(note => <div key={note.id} className="notification-item">
        <Space wrap><strong>{note.title}</strong><Tag color={note.status === 'sent' ? 'success' : note.status === 'failed' ? 'error' : 'processing'}>{note.status}</Tag><span className="subtle">{dateTime(note.created_at)}</span></Space>
        <p>{note.message}</p>
        <p className="subtle">Target {note.currency} {note.target_price} · Observed {note.currency} {note.current_price} · {note.source} · {note.source_item_id}</p>
        {note.url && <a href={note.url} target="_blank" rel="noopener noreferrer">Open listing ↗</a>}
      </div>)}</div>
    </Card>
    <Modal title="Update target price" open={!!editing} onCancel={() => setEditing(null)} onOk={() => { void saveTarget(); }} okText="Save target" confirmLoading={!!editing && busyId === editing.id}>
      <p>Set the price at which you want to be notified for {editing?.title}.</p>
      <InputNumber aria-label="New target price" stringMode min="0" max="9999999999.99" precision={2} value={editTarget} onChange={value => setEditTarget(value === null ? '' : String(value))} style={{ width: '100%' }} />
    </Modal>
  </div>;
}
