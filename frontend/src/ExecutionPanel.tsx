import { useEffect, useState } from 'react';
import { Alert, Space, Spin, Tag } from 'antd';
import { api, ApiError } from './api';
import { dateTime, StatusTag } from './components';
import type { AgentEngine, Capabilities, ExecutionRecord, ExecutionStep } from './types';

function hasNumericRound(record: ExecutionRecord): record is Extract<ExecutionRecord, { kind: 'plan' | 'step' | 'review' }> {
  return (record.kind === 'plan' || record.kind === 'step' || record.kind === 'review')
    && typeof record.payload.round === 'number' && Number.isFinite(record.payload.round);
}

export function ExecutionLimits({ capabilities }: { capabilities: Capabilities | undefined }) {
  if (!capabilities) return null;
  return <aside aria-label="Current execution limits" className="execution-limits">
    <p className="subtle">Current configured limits (not a budget snapshot for historical runs)</p>
    <Space wrap>
      <Tag>Model requests: {capabilities.max_model_calls ?? 'Not provided'}</Tag>
      <Tag>Tool attempts: {capabilities.max_tool_calls ?? 'Not provided'}</Tag>
      <Tag>Reviews: {capabilities.max_reviews ?? 'Not provided'}</Tag>
      <Tag>Replans: {capabilities.max_replans ?? 'Not provided'}</Tag>
      <Tag>Concurrency: {capabilities.max_concurrency ?? 'Not provided'}</Tag>
      <Tag>Live cache: {capabilities.live_cache_enabled === false ? 'Disabled' : capabilities.live_cache_enabled === true ? 'Enabled' : 'Not provided'}</Tag>
    </Space>
  </aside>;
}

function StepResult({ result }: { result: ExecutionStep }) {
  return <div className="execution-result">
    <Space wrap><StatusTag status={result.status} /><code>{result.status}</code>
      {result.reused !== undefined && <Tag color={result.reused ? 'blue' : 'default'}>{result.reused ? 'Reused result' : 'Not reused'}</Tag>}
    </Space>
    {result.reason && <p>Execution / reuse reason: {result.reason}</p>}
    {result.error != null && <div><strong>Error</strong><pre className="facts-json">{JSON.stringify(result.error, null, 2)}</pre></div>}
    {result.output !== undefined && <details><summary>Saved result</summary><pre className="facts-json">{JSON.stringify(result.output, null, 2)}</pre></details>}
  </div>;
}

export function ExecutionPanel({ runId, status, progress, engine }: { runId: string; status: string; progress: number; engine?: AgentEngine }) {
  const [snapshot, setSnapshot] = useState<{ runId: string; records: ExecutionRecord[] }>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const records = snapshot?.runId === runId ? snapshot.records : [];

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    void api<{ records: ExecutionRecord[] }>(`/runs/${runId}/execution`, { signal: controller.signal }).then(result => {
      if (!controller.signal.aborted) setSnapshot({ runId, records: result.records });
    }).catch(reason => {
      if (controller.signal.aborted) return;
      if (reason instanceof ApiError && reason.status === 404) setSnapshot({ runId, records: [] });
      else setError(reason instanceof Error ? reason.message : 'Connection failed');
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [runId, status, progress]);

  const roundedRecords = records.filter(hasNumericRound);
  const rounds = [...new Set(roundedRecords.map(record => record.payload.round))].sort((left, right) => left - right);
  const audits = records.filter(record => record.kind === 'audit');
  const active = status === 'queued' || status === 'running';

  return <section className="execution-records" aria-label="Execution records">
    <h3>Recorded plans and replans</h3>
    <Tag>Run engine: {engine === 'dag' ? 'Dynamic DAG' : engine === 'action_loop' ? 'Legacy action loop' : 'Not recorded'}</Tag>
    <p className="subtle">Only server-saved plans and results are shown. Dependencies and argument references are unchanged. Viewing these records does not execute tools or call a model.</p>
    {loading && <Spin size="small" aria-label="Loading execution records" />}
    {error && <Alert type="warning" title="Execution records are temporarily unavailable" description={`${error}; this does not mean the run failed.`} showIcon />}
    {!loading && !error && !records.length && <Alert type="info" title={active ? 'Waiting for recorded plans' : 'No dynamic plan was recorded for this historical run'} description="No fixed template is used to infer how this run executed." />}
    {rounds.map(round => {
      const roundRecords = roundedRecords.filter(record => record.payload.round === round);
      const plans = roundRecords.filter(record => record.kind === 'plan');
      const results = roundRecords.filter(record => record.kind === 'step');
      const reviews = roundRecords.filter(record => record.kind === 'review');
      const plannedIds = new Set(plans.flatMap(record => record.payload.steps.map(step => step.step_id)));
      return <section key={round} className="execution-round" aria-label={`Round ${round}`}>
        <h4>Round {round}</h4>
        {plans.map(record => <div key={record.id}>
          <Space wrap><Tag color={record.payload.origin === 'model' ? 'purple' : 'default'}>{record.payload.origin === 'model' ? 'Model-generated plan' : 'Template plan (not model-generated)'}</Tag><time className="subtle">{dateTime(record.created_at)}</time></Space>
          {!record.payload.steps.length && <p className="subtle">This round has no planned steps.</p>}
          <ol className="execution-plan">{record.payload.steps.map(step => <li key={step.step_id}>
            <div><strong>{step.tool_name}</strong><p>Step ID: <code>{step.step_id}</code></p>
              <p>Goal: {step.goal}</p>
              <p>Dependencies: {step.depends_on.length ? step.depends_on.map(dependency => <code className="dependency-id" key={dependency}>{dependency}</code>) : 'None'}</p>
              <details className="execution-arguments"><summary>Arguments / Ref</summary><pre className="facts-json">{JSON.stringify(step.arguments, null, 2)}</pre></details>
              {results.filter(result => result.payload.step_id === step.step_id).map(result => <div key={result.id}><time className="subtle">{dateTime(result.created_at)}</time><StepResult result={result.payload} /></div>)}
              {!results.some(result => result.payload.step_id === step.step_id) && <Tag>No execution record yet</Tag>}
            </div>
          </li>)}</ol>
        </div>)}
        {results.filter(record => !plannedIds.has(record.payload.step_id)).map(record => <div key={record.id} className="execution-orphan">
          <strong>{record.payload.tool_name}</strong><p>Step ID: <code>{record.payload.step_id}</code> · No matching planned step found</p>
          <time className="subtle">{dateTime(record.created_at)}</time><StepResult result={record.payload} />
        </div>)}
        {reviews.map(record => <Alert key={record.id} type="info" title={<span>Reviewer decision: <code>{record.payload.decision}</code></span>} description={<><p>{record.payload.reason}</p><time>{dateTime(record.created_at)}</time></>} showIcon />)}
      </section>;
    })}
    {audits.length > 0 && <section aria-label="Answer audit">
      <h4>Answer audit receipts</h4>
      <p className="subtle">An answer audit does not replace product-source evidence or establish that the new DAG engine has passed live integration testing.</p>
      {audits.map(record => <Alert key={record.id} type={record.payload.verdict === 'valid' ? 'success' : 'warning'} title={record.payload.verdict === 'valid' ? 'Answer audit passed' : 'Answer audit did not pass'} description={<>
        <Tag>{record.payload.method === 'llm_and_rules' ? 'Rules + model audit' : 'Rules fallback (not a model audit)'}</Tag>
        <p>Audit reason: {record.payload.reason}</p><time>{dateTime(record.created_at)}</time>
      </>} showIcon />)}
    </section>}
    {records.filter(record => record.kind === 'stop').map(record => <Alert key={record.id} type="info" title="Stop reason" description={<><p>{record.payload.reason}</p><time>{dateTime(record.created_at)}</time></>} showIcon />)}
  </section>;
}
