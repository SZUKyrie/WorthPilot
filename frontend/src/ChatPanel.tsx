import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, Input, Space, Spin, Tag } from 'antd';
import { api } from './api';
import { dateTime, StatusTag } from './components';
import type { ChatResult, Conversation, Run } from './types';

const activeStatuses = new Set(['queued', 'running']);
const errorMessage = (error: unknown) => error instanceof Error ? error.message : 'Connection failed. Check that the API and worker are running.';
const starters = ['I want to buy a laptop', 'I have a MacBook Pro', 'When is a good time to buy?'];

interface Turn {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  result?: ChatResult;
}

export function ChatPanel({ onOpenRun }: { onOpenRun: (sessionId: string, runId: string) => void }) {
  const [sessions, setSessions] = useState<Conversation[]>([]);
  const [sessionId, setSessionId] = useState<string>();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sessionRuns, setSessionRuns] = useState<Run[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [lastMessage, setLastMessage] = useState('');
  const counter = useRef(0);

  async function loadSessions() {
    try { setSessions(await api<Conversation[]>('/sessions')); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setLoading(false); }
  }

  useEffect(() => { void loadSessions(); }, []);

  async function send(text: string) {
    const message = text.trim();
    if (!message || sending) return;
    setSending(true);
    setError('');
    setNotice('');
    setLastMessage(message);
    const turnId = ++counter.current;
    setTurns(previous => [...previous, { id: turnId, role: 'user', text: message }]);
    try {
      let activeId = sessionId;
      if (!activeId) {
        const created = await api<Conversation>('/sessions', { method: 'POST' });
        activeId = created.id;
        setSessionId(created.id);
        setSessionRuns([]);
      }
      const result = await api<ChatResult>(`/sessions/${activeId}/messages`, {
        method: 'POST', body: JSON.stringify({ message }),
      });
      setTurns(previous => [...previous, { id: ++counter.current, role: 'assistant', text: result.reply, result }]);
      if (result.run) {
        const created = result.run;
        setSessionRuns(previous => [created, ...previous.filter(item => item.id !== created.id)]);
      }
      setInput('');
      void loadSessions();
    } catch (reason) {
      setTurns(previous => previous.filter(turn => turn.id !== turnId));
      setInput(message);
      setError(errorMessage(reason));
    } finally {
      setSending(false);
    }
  }

  async function openSession(identifier: string) {
    try {
      const result = await api<Conversation>(`/sessions/${identifier}`);
      setSessionId(result.id);
      setSessionRuns(result.runs ?? []);
      setTurns([]);
      setError('');
      setNotice('Chat turns are not stored; the saved runs for this session are listed below.');
    } catch (reason) { setError(errorMessage(reason)); }
  }

  async function cancelRun(turnId: number, runId: string) {
    try {
      const updated = await api<Run>(`/runs/${runId}/cancel`, { method: 'POST' });
      setTurns(previous => previous.map(turn => turn.id === turnId && turn.result?.run
        ? { ...turn, result: { ...turn.result, run: updated } } : turn));
      setSessionRuns(previous => previous.map(item => item.id === updated.id ? updated : item));
      setNotice('Run cancelled. Late results will not be published.');
    } catch (reason) { setError(errorMessage(reason)); }
  }

  function newConversation() {
    setSessionId(undefined);
    setTurns([]);
    setSessionRuns([]);
    setInput('');
    setError('');
    setNotice('');
  }

  return <div className="chat-layout">
    <section aria-label="Shopping chat">
      <Card title="Chat with WorthPilot" extra={<Button onClick={newConversation} disabled={sending}>New conversation</Button>}>
        <p className="subtle">Describe what you want to buy. WorthPilot asks one question at a time, shows candidate cards with sources when a run finishes, and asks for your consent before any outside search.</p>
        {!turns.length && <Space wrap className="chat-starters">{starters.map(prompt => <Button key={prompt} disabled={sending} onClick={() => { void send(prompt); }}>{prompt}</Button>)}</Space>}
        <div className="chat-turns" role="log" aria-label="Conversation" aria-live="polite">
          {turns.map(turn => <div key={turn.id} className={`chat-turn ${turn.role}`}>
            <span className="chat-role">{turn.role === 'user' ? 'You' : 'WorthPilot'}</span>
            <p>{turn.text}</p>
            {!!turn.result?.memories_created?.length && <p className="subtle">Saved to long-term memory: {turn.result.memories_created.map(item => item.value).join(', ')}.</p>}
            {!!turn.result?.memory_suggestions?.length && <p className="subtle">Suggested memory awaiting your confirmation: {turn.result.memory_suggestions.map(item => item.value).join(', ')}. Review it in Memory.</p>}
            {turn.result?.kind === 'consent_requested' && turn.result.consent && <Space wrap>
              <Button type="primary" size="small" disabled={sending} onClick={() => { void send('yes'); }}>Allow this search</Button>
              <Button size="small" disabled={sending} onClick={() => { void send('no'); }}>Do not allow</Button>
            </Space>}
            {!!turn.result?.run && <div className="chat-run">
              <Space wrap><Tag>{`Research run v${turn.result.run.revision}`}</Tag><StatusTag status={turn.result.run.status} /></Space>
              <Space wrap>
                <Button size="small" type="primary" onClick={() => onOpenRun(turn.result!.session_id, turn.result!.run!.id)}>Open research</Button>
                {activeStatuses.has(turn.result.run.status) && <Button size="small" danger disabled={sending} onClick={() => { void cancelRun(turn.id, turn.result!.run!.id); }}>Cancel run</Button>}
              </Space>
            </div>}
          </div>)}
          {sending && <p className="subtle"><Spin size="small" /> WorthPilot is thinking…</p>}
        </div>
        {error && <Alert type="error" title={error} showIcon action={<Button size="small" disabled={sending} onClick={() => { void send(lastMessage); }}>Retry</Button>} />}
        <div className="chat-composer">
          <Input.TextArea aria-label="Message WorthPilot" value={input} onChange={event => setInput(event.target.value)} placeholder="For example: I want to buy a laptop under 6000 CNY on JD." maxLength={2000} autoSize={{ minRows: 2, maxRows: 5 }} disabled={sending} onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); void send(input); } }} />
          <Button type="primary" onClick={() => { void send(input); }} loading={sending} disabled={!input.trim()}>Send message</Button>
        </div>
      </Card>
    </section>
    <aside aria-label="Session history">
      <Card title="Session history" size="small">
        {loading && <Spin size="small" aria-label="Loading sessions" />}
        {notice && <Alert type="info" title={notice} showIcon closable onClose={() => setNotice('')} />}
        {!!sessions.length && <div className="history-list compact">{sessions.map(item => <button key={item.id} type="button" className={`history-item ${sessionId === item.id ? 'selected' : ''}`} onClick={() => { void openSession(item.id); }}>
          <span>Session <small>v{item.revision}</small></span><time>{dateTime(item.created_at)}</time>
        </button>)}</div>}
        {!loading && !sessions.length && <p className="subtle">No saved sessions yet.</p>}
        {sessionId && sessionRuns.length > 0 && <div className="chat-session-runs">
          <p className="subtle">Runs in this session</p>
          {sessionRuns.map(run => <div key={run.id} className="chat-session-run">
            <span>Version {run.revision}</span><StatusTag status={run.status} />
            <Button size="small" type="link" onClick={() => onOpenRun(sessionId, run.id)}>Open research</Button>
          </div>)}
        </div>}
      </Card>
    </aside>
  </div>;
}
