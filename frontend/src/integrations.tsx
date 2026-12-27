import { Alert, Card, Space, Tag } from 'antd';
import type { Capabilities, DagAcceptance, DagAcceptanceAttempt, DagAcceptanceCheck } from './types';
import { dateTime } from './components';

const dagChecks: DagAcceptanceCheck[] = ['live_run', 'model_plan', 'reference_plan', 'shop_evidence', 'model_review', 'published_report', 'answer_audit', 'authorized_budget'];

function acceptanceReceipt(receipt: DagAcceptance | DagAcceptanceAttempt | null | undefined): DagAcceptance | DagAcceptanceAttempt | null {
  if (!receipt || !['passed', 'failed'].includes(receipt.status)
    || receipt.schema_version !== 1 || receipt.agent_engine !== 'dag'
    || receipt.data_mode !== 'live' || receipt.model_mode !== 'live' || receipt.source !== 'shop_catalog'
    || !['succeeded', 'partial'].includes(receipt.run_status)
    || !Number.isInteger(receipt.model_calls) || receipt.model_calls < 1 || receipt.model_calls > 4
    || !Number.isInteger(receipt.tool_calls) || receipt.tool_calls < 1 || receipt.tool_calls > 12
    || !receipt.checks || Object.keys(receipt.checks).length !== dagChecks.length
    || !dagChecks.every(key => typeof receipt.checks[key] === 'boolean')
    || !['llm_and_rules', 'rules_fallback'].includes(receipt.audit?.method)
    || !['valid', 'invalid'].includes(receipt.audit?.verdict)) return null;
  const allPassed = dagChecks.every(key => receipt.checks[key] === true);
  const fullAudit = receipt.audit.method === 'llm_and_rules' && receipt.audit.verdict === 'valid';
  if (receipt.checks.answer_audit && !fullAudit) return null;
  if (receipt.status === 'passed' ? !allPassed || !fullAudit : allPassed || !receipt.checks.live_run || receipt.model_calls === 0 || receipt.tool_calls === 0) return null;
  const usage = receipt.token_usage;
  if (!usage || ![usage.input_tokens, usage.output_tokens, usage.total_tokens].every(value => Number.isInteger(value) && value >= 0)
    || usage.total_tokens !== usage.input_tokens + usage.output_tokens) return null;
  if (![receipt.run_id, receipt.session_id].every(value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(value))
    || ![receipt.started_at, receipt.finished_at].every(value => typeof value === 'string' && Number.isFinite(Date.parse(value)))
    || Date.parse(receipt.finished_at) < Date.parse(receipt.started_at)) return null;
  return receipt;
}

export function IntegrationsPanel({ capabilities }: { capabilities: Capabilities | undefined }) {
  if (!capabilities?.integrations) return null;
  const receipt = capabilities.last_acceptance;
  const passed = acceptanceReceipt(capabilities.dag_acceptance);
  const attempt = acceptanceReceipt(capabilities.dag_acceptance_attempt);
  const dagReceipt = capabilities.dag_live_verification === 'passed' && passed?.status === 'passed' ? passed : null;
  const dagAttempt = capabilities.dag_live_verification === 'incomplete' && attempt?.status === 'failed' ? attempt : null;
  const unverifiedDag = capabilities.agent_engine === 'dag' && !dagReceipt && !dagAttempt;
  return <Card title="Live sources and integration status" size="small">
    {dagReceipt && <Alert type="success" showIcon title="Historical live acceptance for the new DAG engine (official Shop catalog only)"
      description={<>
        <p>Started {dateTime(dagReceipt.started_at)} · Finished {dateTime(dagReceipt.finished_at)}</p>
        <p>Receipt run: {dagReceipt.model_calls} model requests / {dagReceipt.tool_calls} tool attempts · Report status {dagReceipt.run_status}</p>
        <p>Token usage: input {dagReceipt.token_usage.input_tokens} / output {dagReceipt.token_usage.output_tokens} / total {dagReceipt.token_usage.total_tokens}; 8 checks passed, answer audit llm_and_rules / valid.</p>
        <p>This records a past local test with a live model and the Shop catalog, not current availability. It does not establish acceptance for JD, eBay or Xiaohongshu, or remove source authorization requirements or call limits.</p>
        <p>Counts apply only to the original run in this receipt, not all authorized attempts or any remaining allowance.</p>
      </>} />}
    {dagAttempt && <Alert type="warning" showIcon title="The new DAG engine was tested live but did not fully pass"
      description={<>
        <p>Started {dateTime(dagAttempt.started_at)} · Finished {dateTime(dagAttempt.finished_at)}</p>
        <p>Receipt run: {dagAttempt.model_calls} model requests / {dagAttempt.tool_calls} tool attempts · Report status {dagAttempt.run_status}</p>
        <p>Token usage: input {dagAttempt.token_usage.input_tokens} / output {dagAttempt.token_usage.output_tokens} / total {dagAttempt.token_usage.total_tokens}; {dagChecks.filter(key => dagAttempt.checks[key]).length}/8 checks passed.</p>
        <p>{dagAttempt.audit.method === 'rules_fallback' ? 'Rules check' : 'LLM + rules check'}: {dagAttempt.audit.verdict} ({dagAttempt.audit.method}); not full acceptance.</p>
        <p>This records a past local attempt with a live model and the Shop catalog, not current availability. Not all checks passed. It does not establish new DAG acceptance for any source or remove authorization requirements or call limits.</p>
        <p>Counts apply only to the original run in this receipt, not all authorized attempts or any remaining allowance.</p>
      </>} />}
    {receipt && <Alert type={unverifiedDag ? 'warning' : 'info'} showIcon title={unverifiedDag ? 'Legacy action loop passed live acceptance; the new DAG engine has not been tested live' : 'Historical acceptance receipt for the legacy action_loop engine'}
      description={`${dateTime(receipt.finished_at)} · ${receipt.model_calls} model requests / ${receipt.tool_calls} tool attempts · Report status ${receipt.run_status}. This is a historical local test of the legacy action loop, not live acceptance for the new DAG engine. It does not guarantee current availability of all sources.`} />}
    {!receipt && unverifiedDag && <Alert type="warning" showIcon title="The new DAG engine has not been tested live" description="No live acceptance receipt for the legacy action loop was provided. Demo runs do not substitute for live integration testing." />}
    <Space direction="vertical" style={{ width: '100%', marginTop: 12 }}>
      {capabilities.integrations.map(source => <div key={source.source}>
        <Space wrap><strong>{source.name}</strong>
          <Tag>{source.role === 'product' ? `${source.market} / ${source.currency}` : 'Subjective experiences, not price or specification evidence'}</Tag>
          <Tag color={source.status === 'blocked' ? 'warning' : 'blue'}>{source.status === 'blocked' ? 'Not ready' : 'Configured'}</Tag>
          <Tag color={source.verification === 'passed' ? 'green' : 'default'}>{source.verification === 'passed' ? capabilities.agent_engine === 'dag' ? 'Historical read-only source acceptance receipt available' : 'Live acceptance receipt available' : 'Not yet accepted through live testing'}</Tag>
        </Space>
        {!!source.blockers.length && <p className="subtle">{source.blockers.join('; ')}</p>}
      </div>)}
    </Space>
    <p className="subtle">Each run compares a single market and currency. JD prices in CNY are not ranked directly against USD offers. Xiaohongshu only adds public experiences; missing sources are disclosed and notes are never fabricated.</p>
    <p className="subtle">Submitting a new live-model run calls the model. Current model-request limit: {capabilities.max_model_calls ?? 'Not provided'}. The configured gateway determines charges; no cost estimate is provided.</p>
  </Card>;
}
