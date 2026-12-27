import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, Checkbox, Empty, Form, Input, InputNumber, Modal, Select, Space, Spin, Tag } from 'antd';
import { AccountPanel } from './AccountPanel';
import { api } from './api';
import { ChatPanel } from './ChatPanel';
import { ComparisonView, dateTime, EvidenceDrawer, ModeTags, StatusTag } from './components';
import { IntegrationsPanel } from './integrations';
import { ExecutionLimits, ExecutionPanel } from './ExecutionPanel';
import { MemoryPanel } from './MemoryPanel';
import { preferenceOptions, PreferencesPanel } from './PreferencesPanel';
import type { Capabilities, Conversation, Evidence, Run, RunEvent, ShoppingRequest } from './types';
import { WatchesPanel } from './WatchesPanel';

type View = 'research' | 'chat' | 'watches' | 'memory' | 'account';

const views: { value: View; label: string; breadcrumb: string; eyebrow: string; title: string; summary: string }[] = [
  { value: 'research', label: 'Research', breadcrumb: 'Product research', eyebrow: 'WORTHPILOT · YOUR SHOPPING AGENT', title: 'Find the right product. Know why.', summary: 'Compare your options, check the evidence, and make an informed choice.' },
  { value: 'chat', label: 'Chat', breadcrumb: 'Shopping chat', eyebrow: 'WORTHPILOT · CONVERSATION', title: 'Shop by talking it through.', summary: 'Tell WorthPilot what you need. It asks one question at a time, requests consent before outside searches, and hands off to the research workbench when a run starts.' },
  { value: 'watches', label: 'Price watches', breadcrumb: 'Price watches', eyebrow: 'WORTHPILOT · BUYING TIMING', title: 'Watch prices, get notified.', summary: 'Create a price watch for a product you already found. WorthPilot rechecks it on a schedule and alerts you when the price reaches your target.' },
  { value: 'memory', label: 'Memory', breadcrumb: 'Memory center', eyebrow: 'WORTHPILOT · MEMORY CENTER', title: 'What WorthPilot remembers.', summary: 'Review, confirm, edit or delete long-term memories. Temporary budgets and one-off requests are never stored.' },
  { value: 'account', label: 'Account', breadcrumb: 'Account and consent', eyebrow: 'WORTHPILOT · ACCOUNT', title: 'Account, consent and data.', summary: 'Sign in so only you can see your sessions, memories and watches. Review consent records, export your data, or delete your account.' },
];

export const example: ShoppingRequest = {
  category: 'laptop', market: 'EBAY_US', currency: 'USD', budget: '1000', budget_basis: 'item',
  purpose: 'Study, coding, and everyday work, with enough memory to spare within my budget.',
  minimum_ram_gb: 16, minimum_storage_gb: 512, condition: 'new', preferences: ['lower_price'],
};

const activeStatuses = new Set(['queued', 'running']);
const errorMessage = (error: unknown) => error instanceof Error ? error.message : 'Connection failed. Check that the API and worker are running.';

export default function App() {
  const [form] = Form.useForm<ShoppingRequest>();
  const [view, setView] = useState<View>('research');
  const selectedMarket = Form.useWatch('market', form);
  const includeExperiences = Form.useWatch('include_experiences', form);
  const currentPreferences = Form.useWatch('preferences', form);
  const minimumRam = Form.useWatch('minimum_ram_gb', form);
  const minimumStorage = Form.useWatch('minimum_storage_gb', form);
  const condition = Form.useWatch('condition', form);
  const advancedOptions = useRef<HTMLDetailsElement>(null);
  const requestDisclosure = useRef<HTMLDetailsElement>(null);
  const [capabilities, setCapabilities] = useState<Capabilities>();
  const [sessions, setSessions] = useState<Conversation[]>([]);
  const [conversation, setConversation] = useState<Conversation>();
  const [run, setRun] = useState<Run>();
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [selectedEvidence, setSelectedEvidence] = useState<string>();
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [streamState, setStreamState] = useState('Not started');
  const [deleteOpen, setDeleteOpen] = useState(false);
  const pending = useRef<{ serialized: string; key: string } | null>(null);
  const selection = useRef(0);

  async function loadSessions() {
    setSessions(await api<Conversation[]>('/sessions'));
  }

  useEffect(() => {
    void Promise.all([api<Capabilities>('/capabilities').then(setCapabilities), loadSessions()])
      .catch(reason => setError(errorMessage(reason)));
  }, []);

  useEffect(() => {
    if (!run?.id) return;
    const identifier = run.id;
    let stopped = false;
    let loading = false;
    let stream: EventSource | undefined;
    setEvents([]);
    setEvidence([]);
    setStreamState('Connecting');

    async function refresh() {
      if (loading || stopped) return;
      loading = true;
      try {
        const [latest, facts, timeline] = await Promise.all([
          api<Run>(`/runs/${identifier}`), api<Evidence[]>(`/runs/${identifier}/evidence`),
          api<RunEvent[]>(`/runs/${identifier}/events`),
        ]);
        if (stopped) return;
        setRun(latest);
        setEvidence(facts);
        setEvents(timeline);
        if (!activeStatuses.has(latest.status)) {
          stream?.close();
          setStreamState('Updates synced');
        }
      } catch (reason) {
        if (!stopped) setError(errorMessage(reason));
      } finally {
        loading = false;
      }
    }
    stream = new EventSource(`/api/v1/runs/${identifier}/stream`);
    stream.onopen = () => { if (!stopped) setStreamState('Live updates connected'); };
    stream.addEventListener('run_event', () => { void refresh(); });
    stream.onerror = () => { if (!stopped) setStreamState('Connection interrupted. Reconnecting with polling as a fallback.'); };
    void refresh();
    const timer = window.setInterval(() => { void refresh(); }, 2000);
    return () => { stopped = true; stream?.close(); window.clearInterval(timer); };
  }, [run?.id]);

  async function openSession(identifier: string, runId?: string) {
    const token = ++selection.current;
    try {
      const result = await api<Conversation>(`/sessions/${identifier}`);
      if (token !== selection.current) return;
      setConversation(result);
      const selected = result.runs?.find(item => item.id === runId) ?? result.runs?.[0];
      setRun(selected);
      if (selected) form.setFieldsValue(selected.request);
      setError('');
    } catch (reason) { setError(errorMessage(reason)); }
  }

  async function submit(values: ShoppingRequest) {
    if (submitting) return;
    setSubmitting(true);
    setError('');
    try {
      let current = conversation;
      if (!current) {
        current = await api<Conversation>('/sessions', { method: 'POST' });
        setConversation(current);
      }
      const body = { expected_revision: current.revision, request: { ...values, budget: String(values.budget), preferences: values.preferences ?? [] } };
      const serialized = JSON.stringify(body);
      if (pending.current?.serialized !== serialized) pending.current = { serialized, key: crypto.randomUUID() };
      const result = await api<Run>(`/sessions/${current.id}/runs`, {
        method: 'POST', headers: { 'Idempotency-Key': pending.current.key }, body: serialized,
      });
      pending.current = null;
      ++selection.current;
      setConversation({ ...current, revision: result.revision, runs: [result, ...current.runs ?? []] });
      setRun(result);
      await loadSessions();
    } catch (reason) { setError(errorMessage(reason)); }
    finally { setSubmitting(false); }
  }

  async function cancel() {
    if (!run) return;
    try { setRun(await api<Run>(`/runs/${run.id}/cancel`, { method: 'POST' })); }
    catch (reason) { setError(errorMessage(reason)); }
  }

  function newSession() {
    ++selection.current;
    setConversation(undefined); setRun(undefined); setEvents([]); setEvidence([]);
    setError(''); pending.current = null; form.resetFields();
  }

  function openFromChat(sessionId: string, runId: string) {
    setView('research');
    void openSession(sessionId, runId);
  }

  async function removeSession() {
    if (!conversation) return;
    try {
      await api(`/sessions/${conversation.id}`, { method: 'DELETE' });
      setDeleteOpen(false); newSession(); await loadSessions();
    } catch (reason) { setError(errorMessage(reason)); }
  }

  const report = run?.report;
  const active = run && activeStatuses.has(run.status);
  const mode = run ?? capabilities;
  const shownMarket = run?.request.market ?? selectedMarket ?? capabilities?.markets?.[0]?.market;
  const sourceLabel = shownMarket === 'JD_CN' ? 'JD Union experimental · CNY'
    : shownMarket === 'PDD_CN' ? 'Pinduoduo DDK experimental · CNY'
    : shownMarket === 'TAOBAO_CN' ? 'Taobao Union experimental · CNY'
    : shownMarket === 'BESTBUY_US' ? 'Best Buy Products API · US / USD'
    : shownMarket === 'EBAY_US' ? 'eBay authorized API · US / USD' : 'Shop public catalog · US / USD';
  const chineseMarket = shownMarket === 'JD_CN' || shownMarket === 'PDD_CN' || shownMarket === 'TAOBAO_CN';
  const selectedSource = capabilities?.integrations?.find(source => source.market === selectedMarket);
  const currentBlockers = capabilities?.data_mode === 'live' && selectedSource
    ? [...(capabilities?.model_blockers ?? []), ...selectedSource.blockers]
    : capabilities?.blockers ?? [];

  const currentView = views.find(item => item.value === view)!;

  return <div className="app-shell">
    <aside className="sidebar">
      <a className="brand" href="/" aria-label="WorthPilot home"><span className="brand-mark">w<span>↗</span></span><div>WorthPilot<small>Shop with confidence</small></div></a>
      <nav className="sidebar-nav" aria-label="Workspace">
        {views.map(item => <button key={item.value} type="button" className={`nav-item ${view === item.value ? 'selected' : ''}`} aria-current={view === item.value ? 'page' : undefined} onClick={() => setView(item.value)}>{item.label}</button>)}
      </nav>
      {view === 'research' && <>
        <Button className="new-session" block onClick={newSession} disabled={submitting}>＋ New research</Button>
        <div className="history-label"><span className="sidebar-label">Recent research</span><span>{sessions.length}</span></div>
        <div className="history-list">{sessions.length ? sessions.map(item => <button key={item.id} className={`history-item ${conversation?.id === item.id ? 'selected' : ''}`} disabled={submitting} onClick={() => { void openSession(item.id); }}>
          <span>Shopping research <small>v{item.revision}</small></span><time>{dateTime(item.created_at)}</time>
        </button>) : <p className="sidebar-hint">Your requests and reports stay in this local workspace.</p>}</div>
      </>}
      <div className="sidebar-footer"><span className="local-dot" />Local, single-user workspace<p>Read-only product research<br />No checkout or public deployment.</p></div>
    </aside>
    <main>
      <header className="topbar"><span>Shopping workspace <span className="slash">/</span> {currentView.breadcrumb}</span><Space><Tag variant="filled">{mode?.model_mode === 'live' ? 'Bounded Agent' : 'Scripted'}</Tag><span className="local-indicator">● Local workspace</span></Space></header>
      {view === 'research' ? <>
      <div className="mobile-actions"><Button onClick={newSession} disabled={submitting}>＋ New</Button><Select aria-label="Choose previous research" placeholder="Previous research" value={conversation?.id} disabled={submitting} options={sessions.map(item => ({ value: item.id, label: `${dateTime(item.created_at)} · v${item.revision}` }))} onChange={identifier => { void openSession(identifier); }} /></div>
      <div className="page-content">
        <section className={`hero${run ? ' hero-compact' : ''}`}><span className="eyebrow">WORTHPILOT · YOUR SHOPPING AGENT</span><h1>{run ? 'Your findings, backed by evidence.' : 'Find the right product. Know why.'}</h1><p>{run ? 'Start with the findings. Explore the workflow whenever you need it.' : 'Compare your options, check the evidence, and make an informed choice.'}</p></section>
        <div className="mode-banner">{mode ? <><ModeTags dataMode={mode.data_mode} modelMode={mode.model_mode} /><span>{mode.data_mode === 'demo' ? 'Synthetic products for demonstration only—not live shopping advice.' : `${sourceLabel}; only collected evidence represents results from this run.`}</span></> : <Spin size="small" />}</div>
        {capabilities?.demo_scenario && capabilities.demo_scenario !== 'normal' && <Alert type="warning" title={`Demo failure scenario: ${capabilities.demo_scenario}`} showIcon />}
        {!!currentBlockers.length && <Alert type="warning" title="Selected source or model needs attention" description={currentBlockers.join('; ')} showIcon />}
        {error && <Alert type="error" title={error} showIcon closable onClose={() => setError('')} />}
        {!run && <section className="capability-strip" aria-label="What you can do">
          <div><span>01</span><strong>Research within your budget</strong><p>Set your market, budget, and must-haves</p></div>
          <div><span>02</span><strong>Compare options and evidence</strong><p>See what meets your needs—and what is unknown</p></div>
          <div><span>03</span><strong>Refine your search</strong><p>Keep previous findings and inspect the process</p></div>
        </section>}
        {run && <section className="run-overview" aria-label="Current research overview">
          <div className="run-heading"><div><span className="eyebrow">CURRENT RESEARCH · v{run.revision}</span><h2>{report ? 'Your research findings' : run.status === 'queued' ? 'Submitted, waiting to start' : active ? 'Researching product options' : 'Research status'}</h2></div><StatusTag status={run.status} /></div>
          <p className="request-summary">{run.request.purpose || 'Purpose not provided'} · {run.request.currency ?? 'Currency not confirmed'} {run.request.budget == null ? 'Budget not confirmed' : `${run.request.budget} maximum`} · {run.request.budget_basis === 'item' ? 'Item price' : run.request.budget_basis === 'total' ? 'Total cost' : 'Price basis not confirmed'}</p>
          <div className="run-stats"><div><strong>{run.tool_calls}</strong><span>Tool attempts</span></div><div><strong>{run.model_calls}</strong><span>Model calls</span></div><div><strong>{evidence.length}</strong><span>Evidence records</span></div></div>
          <p className="latest-activity" role="status">{events.at(-1)?.summary ?? (active ? 'Waiting for a progress update.' : 'Showing only the recorded results for this run.')}</p>
          {report && <p className="subtle">Compared {report.comparisons.length} candidates · {report.recommended_ids.length ? `${report.recommended_ids.length} recommendations` : 'No sufficiently supported recommendation'}. See the report for trade-offs and unknowns.</p>}
          {run.error && <Alert type={run.status === 'blocked' ? 'warning' : 'error'} title={run.error.message} description={`Error: ${run.error.code}; no silent mode fallback.`} showIcon />}
          {run.clarifications.length > 0 && <Alert type="info" title="More information needed" description={`${run.clarifications.join('; ')}. Open “Refine your request” and submit a new version; this does not resume the paused run.`} showIcon />}
          {run.status === 'cancelled' && <Alert type="info" title="Run cancelled. Late results will not be published." showIcon />}
          {run.status === 'queued' && <Alert type="info" title="Request saved. Waiting for the worker." description="If this takes too long, check that the worker is running. Closing this page does not cancel the task." />}
          {(active || run.status === 'waiting_for_input') && <Button danger onClick={() => { void cancel(); }}>Cancel run</Button>}
          {!report && evidence.length > 0 && <Space wrap>{evidence.map(item => <Button key={item.evidence_id} onClick={() => setSelectedEvidence(item.evidence_id)}>View collected evidence {item.source_entity_id}</Button>)}</Space>}
        </section>}
        {report && <ComparisonView report={report} onEvidence={setSelectedEvidence} />}
        <details className="request-disclosure" open={!run} ref={requestDisclosure}>
          <summary><span>{run ? 'Refine your request' : 'What are you shopping for?'}</span><span className="disclosure-hint">{run ? 'Submit a new version without losing previous findings' : 'Start with your needs, budget, and market'}</span></summary>
          <Card className="request-card" variant="borderless">
            <div className="request-intro"><p>Your requirements stay explicit. WorthPilot never places orders.</p><Button type="link" onClick={() => form.setFieldsValue({ ...example, market: capabilities?.markets?.[0]?.market ?? example.market, currency: capabilities?.markets?.[0]?.currency ?? example.currency })} disabled={submitting}>{capabilities?.data_mode === 'live' ? 'Use an example' : 'Try a demo request'}</Button></div>
            <Form form={form} layout="vertical" onFinish={submit} onFinishFailed={({ errorFields }) => {
              if (requestDisclosure.current) requestDisclosure.current.open = true;
              if (advancedOptions.current && errorFields.some(field => ['minimum_ram_gb', 'minimum_storage_gb', 'condition', 'preferences', 'experience_terms'].includes(String(field.name[0])))) advancedOptions.current.open = true;
            }} initialValues={{ category: 'laptop', minimum_ram_gb: 16, minimum_storage_gb: 512, condition: 'new', preferences: [] }} disabled={submitting}>
              <Form.Item name="category" label="Product category" rules={[{ required: true, message: 'Choose a supported product category.' }]} extra="WorthPilot is designed for shopping across categories. This version supports laptop research; other categories are not connected yet.">
                <Select options={[{ value: 'laptop', label: 'Laptops · Available in this version' }, { value: 'other', label: 'Other products · Not connected yet', disabled: true }]} />
              </Form.Item>
              <Form.Item name="purpose" label="What will you use it for?" rules={[{ required: true, message: 'Describe what you need it for.' }]}><Input.TextArea rows={2} maxLength={500} placeholder="Describe your needs and priorities. Set your must-haves below." /></Form.Item>
              <div className="request-fields">
              <div className="form-row"><Form.Item name="market" label="Shopping market" rules={[{ required: true, message: 'Choose a market explicitly; it is not inferred from the interface language.' }]}><Select placeholder="Choose a market" onChange={() => form.setFieldValue('currency', null)} options={(capabilities?.markets ?? [{ market: 'EBAY_US' }]).map(item => ({ value: item.market, label: `${item.market === 'JD_CN' || item.market === 'PDD_CN' || item.market === 'TAOBAO_CN' ? 'Mainland China' : 'United States'} · ${item.market}` }))} /></Form.Item><Form.Item name="currency" label="Currency" rules={[{ required: true, message: 'Confirm the currency.' }]}><Select placeholder="Choose a currency" options={selectedMarket === 'JD_CN' || selectedMarket === 'PDD_CN' || selectedMarket === 'TAOBAO_CN' ? [{ value: 'CNY', label: 'Chinese yuan · CNY' }] : [{ value: 'USD', label: 'US dollar · USD' }]} /></Form.Item></div>
              <div className="form-row"><Form.Item name="budget" label="Budget limit" rules={[{ required: true, message: 'Enter a budget.' }]}><InputNumber stringMode min="0" max="9999999999.99" precision={2} placeholder="1000.00" style={{ width: '100%' }} /></Form.Item><Form.Item name="budget_basis" label="Price basis" rules={[{ required: true, message: 'Confirm which costs your budget includes.' }]}><Select placeholder="Choose a price basis" options={[{ value: 'item', label: 'Item price only' }, { value: 'total', label: 'Total cost (shipping, tax, and fees)' }]} /></Form.Item></div>
              </div>
              <details className="advanced-options" ref={advancedOptions}><summary><span>More filters</span><span className="disclosure-hint">RAM ≥ {minimumRam ?? 'Not set'} GB · Storage ≥ {minimumStorage ?? 'Not set'} GB · {condition === 'new' ? 'New' : condition === 'any' ? 'Any condition' : 'Condition not set'}</span></summary><div className="disclosure-body">
              <p className="form-note">Laptop requirements · These filters apply to the selected category, not every product.</p>
              <div className="form-row thirds"><Form.Item name="minimum_ram_gb" label="Minimum RAM / GB" rules={[{ required: true }]}><InputNumber min={1} max={256} precision={0} style={{ width: '100%' }} /></Form.Item><Form.Item name="minimum_storage_gb" label="Minimum storage / GB" rules={[{ required: true }]}><InputNumber min={1} max={16000} precision={0} style={{ width: '100%' }} /></Form.Item><Form.Item name="condition" label="Condition" rules={[{ required: true }]}><Select options={[{ value: 'new', label: 'New only' }, { value: 'any', label: 'Any condition' }]} /></Form.Item></div>
              <Form.Item name="preferences" label="Preferences (in priority order; must-haves still apply)"><Select mode="multiple" placeholder="Default: lower comparable price" options={preferenceOptions} /></Form.Item>
              <p className="form-note">Use-case text does not automatically set constraints. Weight and battery life are not supported yet. Confirm the market and currency explicitly.</p>
              <Form.Item name="include_experiences" valuePropName="checked"><Checkbox>Include Xiaohongshu experiences and risk signals (requires signed-in, read-only MCP)</Checkbox></Form.Item>
              {includeExperiences && <Form.Item name="experience_terms" label="Experience search: brand and exact model" rules={[{ required: true, message: 'Include the brand and exact model, not just a generic brand name.' }]} extra="For example: Lenovo, ThinkBook 14 G6. Keyword matches do not prove that a note describes the same SKU."><Select mode="tags" maxCount={6} tokenSeparators={[',', '，']} placeholder="Press Enter after each term. Include a model or generation." /></Form.Item>}
              <PreferencesPanel current={currentPreferences ?? []} disabled={submitting} onApply={preferences => form.setFieldValue('preferences', preferences)} />
              </div></details>
              <p className="form-note">Only explicit requirements are checked. Your description does not automatically create hard constraints.</p>
              <Button block size="large" type="primary" htmlType="submit" loading={submitting} disabled={!capabilities}>{conversation ? `Submit version v${conversation.revision + 1}` : 'Start research'} <span aria-hidden>→</span></Button>
              {conversation && <p className="form-note">The new version uses your current requirements. Saved execution records show what actually ran or was reused.</p>}
            </Form>
          </Card>
        </details>
        {run && <details className="workflow-disclosure" key={run.id}>
          <summary><span>View workflow</span><span className="disclosure-hint">{run.tool_calls} tool attempts · {evidence.length} evidence records · Expand or collapse</span></summary>
          <div className="disclosure-body">
            <div className="run-meta"><span>Request v{run.revision}</span><span className="mono">{run.id.slice(0, 8)}</span><span>{streamState}</span></div>
            <ExecutionLimits capabilities={capabilities} />
              <ExecutionPanel key={run.id} runId={run.id} status={run.status} progress={events.at(-1)?.id ?? 0} engine={run.agent_engine} />
              <details className="event-log"><summary>Saved events · {events.length} records</summary><ol>{events.map(item => <li key={item.id}><time>{dateTime(item.created_at)}</time><span>{item.summary}{item.duration_ms !== null ? ` · ${item.duration_ms} ms` : ''}</span></li>)}</ol></details>
          </div>
        </details>}
        <details className="integration-disclosure"><summary><span>Sources and connections</span><span className="disclosure-hint">{capabilities?.dag_live_verification === 'incomplete' ? 'Live DAG acceptance is incomplete' : capabilities?.agent_engine === 'dag' && capabilities.dag_live_verification !== 'passed' ? 'Live DAG acceptance not completed' : 'Platform access and past verification'}</span></summary><div className="disclosure-body"><IntegrationsPanel capabilities={capabilities} /></div></details>
        {conversation && <Card className="history-card" title="Research history" extra={<Button danger type="text" onClick={() => setDeleteOpen(true)}>Delete research</Button>}>
          <Space wrap>{conversation.runs?.map(item => <Button key={item.id} type={item.id === run?.id ? 'primary' : 'default'} onClick={() => { void openSession(conversation.id, item.id); }}>Version {item.revision}</Button>) ?? <Empty description="No previous versions" />}</Space>
          <p className="subtle">Previous reports reflect their original collection time, not current prices. Preferences persist only when you explicitly save them.</p>
        </Card>}
        <footer className="page-footer"><span>WorthPilot / Evidence for every purchase decision</span><span>Traceable sources · Clear unknowns · No automatic purchases</span></footer>
      </div>
      </> : <>
      <div className="mobile-actions"><Select aria-label="Choose workspace section" value={view} options={views.map(item => ({ value: item.value, label: item.label }))} onChange={value => setView(value)} /></div>
      <div className="page-content">
        <section className="hero"><span className="eyebrow">{currentView.eyebrow}</span><h1>{currentView.title}</h1><p>{currentView.summary}</p></section>
        {error && <Alert type="error" title={error} showIcon closable onClose={() => setError('')} />}
        {view === 'chat' && <ChatPanel onOpenRun={openFromChat} />}
        {view === 'watches' && <WatchesPanel />}
        {view === 'memory' && <MemoryPanel onOpenAccount={() => setView('account')} />}
        {view === 'account' && <AccountPanel />}
        <footer className="page-footer"><span>WorthPilot / Evidence for every purchase decision</span><span>Traceable sources · Clear unknowns · No automatic purchases</span></footer>
      </div>
      </>}
    </main>
    <EvidenceDrawer evidence={evidence.find(item => item.evidence_id === selectedEvidence)} onClose={() => setSelectedEvidence(undefined)} />
    <Modal title="Delete this research?" open={deleteOpen} onCancel={() => setDeleteOpen(false)} onOk={() => { void removeSession(); }} okText="Delete research" okButtonProps={{ danger: true }}><p>This deletes the requests, runs, reports, evidence, and checkpoints in this research session. Late results cannot restore a deleted session.</p></Modal>
  </div>;
}
