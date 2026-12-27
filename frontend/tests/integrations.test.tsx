import { render, screen, within } from '@testing-library/react';
import { IntegrationsPanel } from '../src/integrations';
import { dateTime } from '../src/components';
import type { Capabilities, DagAcceptance, DagAcceptanceAttempt } from '../src/types';

test('shows prior real acceptance separately from blocked experimental sources', () => {
  const capabilities: Capabilities = {
    data_mode: 'live', model_mode: 'live', demo_scenario: null, ebay_environment: null,
    blockers: [], pipeline: 'bounded agent', last_acceptance: { status: 'passed',
      finished_at: '2026-12-23T08:30:00Z', model_calls: 4, tool_calls: 8, run_status: 'partial' },
    integrations: [
      { source: 'shop', name: 'Shop 官方目录', market: 'SHOP_US', currency: 'USD', role: 'product',
        status: 'configured', blockers: [], verification: 'passed' },
      { source: 'jd', name: '京东联盟 · 实验', market: 'JD_CN', currency: 'CNY', role: 'product',
        status: 'blocked', blockers: ['需要京东授权'], verification: 'not_verified' },
      { source: 'xiaohongshu', name: '小红书 MCP · 公开体验', market: null, currency: null, role: 'experience',
        status: 'blocked', blockers: ['需要已登录只读 MCP'], verification: 'not_verified' },
    ],
  };
  render(<IntegrationsPanel capabilities={capabilities} />);
  expect(screen.getByText(/4 model requests \/ 8 tool attempts/)).toBeVisible();
  expect(screen.getByText('需要京东授权')).toBeVisible();
  expect(screen.getByText('需要已登录只读 MCP')).toBeVisible();
  expect(screen.getAllByText('Not ready')).toHaveLength(2);
  expect(screen.getByText('Live acceptance receipt available')).toBeVisible();
  expect(screen.getByText(/Subjective experiences, not price or specification evidence/)).toBeVisible();
});

const dagCapabilities: Capabilities = {
  data_mode: 'live', model_mode: 'live', demo_scenario: null, ebay_environment: null,
  blockers: [], pipeline: 'DAG', agent_engine: 'dag', dag_live_verification: 'not_verified',
  last_acceptance: { status: 'passed', finished_at: '2026-12-23T08:30:00Z', model_calls: 4, tool_calls: 8, run_status: 'partial' },
  integrations: [
    { source: 'shop', name: 'Shop 官方目录', market: 'SHOP_US', currency: 'USD', role: 'product', status: 'configured', blockers: [], verification: 'passed' },
    { source: 'jd', name: '京东联盟 · 实验', market: 'JD_CN', currency: 'CNY', role: 'product', status: 'blocked', blockers: ['需要京东授权'], verification: 'not_verified' },
  ],
};

test('legacy action-loop receipt never becomes real DAG acceptance and Shop retains its historical read-only receipt', () => {
  render(<IntegrationsPanel capabilities={dagCapabilities} />);
  expect(screen.getByText('Legacy action loop passed live acceptance; the new DAG engine has not been tested live')).toBeVisible();
  expect(screen.getByText(/4 model requests \/ 8 tool attempts/)).toHaveTextContent('not live acceptance for the new DAG engine');
  expect(screen.queryByText('Live model + product catalog end-to-end acceptance receipt available')).not.toBeInTheDocument();
  expect(screen.getByText('Shop 官方目录')).toBeVisible();
  expect(screen.getByText('Historical read-only source acceptance receipt available')).toBeVisible();
  expect(screen.getByText('需要京东授权')).toBeVisible();
  expect(screen.getByText('Not yet accepted through live testing')).toBeVisible();
});

test('unverified DAG without a legacy receipt cannot invent one', () => {
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, last_acceptance: null }} />);
  expect(screen.getByText('The new DAG engine has not been tested live')).toBeVisible();
  expect(screen.queryByText('Legacy action loop passed live acceptance; the new DAG engine has not been tested live')).not.toBeInTheDocument();
  expect(screen.getByText(/No live acceptance receipt for the legacy action loop was provided/)).toBeVisible();
});

const passedDagReceipt: DagAcceptance = {
  schema_version: 1, status: 'passed', agent_engine: 'dag', data_mode: 'live', model_mode: 'live', source: 'shop_catalog',
  started_at: '2026-12-23T08:00:00Z', finished_at: '2026-12-23T08:01:00Z',
  run_id: 'test-dag-run', session_id: 'test-dag-session', run_status: 'partial', model_calls: 3, tool_calls: 9,
  token_usage: { input_tokens: 6000, output_tokens: 1687, total_tokens: 7687 },
  audit: { method: 'llm_and_rules', verdict: 'valid' },
  checks: { live_run: true, model_plan: true, reference_plan: true, shop_evidence: true, model_review: true, published_report: true, answer_audit: true, authorized_budget: true },
};

const incompleteDagReceipt: DagAcceptanceAttempt = {
  ...passedDagReceipt, status: 'failed', model_calls: 2, tool_calls: 8,
  checks: { ...passedDagReceipt.checks, answer_audit: false },
  audit: { method: 'rules_fallback', verdict: 'valid' },
};

test('valid DAG receipt has separate historical counts and never replaces the action-loop receipt', () => {
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, dag_live_verification: 'passed', dag_acceptance: passedDagReceipt }} />);
  const current = screen.getByText('Historical live acceptance for the new DAG engine (official Shop catalog only)').closest('.ant-alert') as HTMLElement;
  const legacy = screen.getByText('Historical acceptance receipt for the legacy action_loop engine').closest('.ant-alert') as HTMLElement;
  expect(within(current).getByText(/3 model requests \/ 9 tool attempts/)).toHaveTextContent('Report status partial');
  expect(within(legacy).getByText(/4 model requests \/ 8 tool attempts/)).toHaveTextContent('not live acceptance for the new DAG engine');
  expect(within(current).getByText(/Started/)).toHaveTextContent(dateTime(passedDagReceipt.started_at));
  expect(within(current).getByText(/Finished/)).toHaveTextContent(dateTime(passedDagReceipt.finished_at));
  expect(within(legacy).getByText(/4 model requests/)).toHaveTextContent(dateTime(dagCapabilities.last_acceptance!.finished_at));
  expect(within(current).getByText(/Token usage/)).toHaveTextContent('input 6000 / output 1687 / total 7687');
  expect(within(current).getByText(/8 checks passed/)).toHaveTextContent('llm_and_rules / valid');
  expect(within(current).getByText(/This records a past local test/)).toHaveTextContent('not current availability');
  expect(screen.queryByText(/new DAG engine has not been tested live/)).not.toBeInTheDocument();
  expect(screen.getByText('Historical read-only source acceptance receipt available')).toBeVisible();
});

test('DAG success never changes blockers or verification for any source', () => {
  const sources: Capabilities['integrations'] = [
    { source: 'shop', name: 'Shop 官方目录', market: 'SHOP_US', currency: 'USD', role: 'product', status: 'blocked', blockers: ['未启用 Shop 调用'], verification: 'not_verified' },
    { source: 'jd', name: '京东联盟', market: 'JD_CN', currency: 'CNY', role: 'product', status: 'blocked', blockers: ['需要京东授权'], verification: 'not_verified' },
    { source: 'ebay', name: 'eBay Browse', market: 'EBAY_US', currency: 'USD', role: 'product', status: 'blocked', blockers: ['需要 eBay 令牌'], verification: 'not_verified' },
    { source: 'xiaohongshu', name: '小红书 MCP', market: null, currency: null, role: 'experience', status: 'blocked', blockers: ['需要已登录只读 MCP'], verification: 'not_verified' },
  ];
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, last_acceptance: null, integrations: sources, dag_live_verification: 'passed', dag_acceptance: passedDagReceipt }} />);
  expect(screen.getAllByText('Not ready')).toHaveLength(4);
  expect(screen.getAllByText('Not yet accepted through live testing')).toHaveLength(4);
  for (const source of sources) expect(screen.getByText(source.blockers[0])).toBeVisible();
  expect(screen.queryByText('Live acceptance receipt available')).not.toBeInTheDocument();
  expect(screen.queryByText('Historical read-only source acceptance receipt available')).not.toBeInTheDocument();
});

test.each([
  ['missing receipt', null],
  ['failed status', { ...passedDagReceipt, status: 'failed' }],
  ['seven checks', { ...passedDagReceipt, checks: { ...passedDagReceipt.checks, answer_audit: false } }],
  ['rules fallback', { ...passedDagReceipt, audit: { method: 'rules_fallback', verdict: 'valid' } }],
  ['extra check', { ...passedDagReceipt, checks: { ...passedDagReceipt.checks, invented: true } }],
  ['wrong engine', { ...passedDagReceipt, agent_engine: 'action_loop' }],
  ['demo data', { ...passedDagReceipt, data_mode: 'demo' }],
  ['unapproved source', { ...passedDagReceipt, source: 'jd_union' }],
  ['model over budget', { ...passedDagReceipt, model_calls: 5 }],
  ['no model calls', { ...passedDagReceipt, model_calls: 0 }],
  ['tools over budget', { ...passedDagReceipt, tool_calls: 13 }],
  ['no tool calls', { ...passedDagReceipt, tool_calls: 0 }],
  ['invalid timestamp', { ...passedDagReceipt, finished_at: 'invalid' }],
  ['missing audit', { ...passedDagReceipt, audit: null }],
  ['invalid tokens', { ...passedDagReceipt, token_usage: { input_tokens: 1, output_tokens: 1, total_tokens: 3 } }],
])('invalid DAG receipt (%s) cannot borrow legacy success', (_name, invalid) => {
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, dag_live_verification: 'passed', dag_acceptance: invalid as DagAcceptance | null }} />);
  expect(screen.queryByText('Historical live acceptance for the new DAG engine (official Shop catalog only)')).not.toBeInTheDocument();
  expect(screen.getByText('Legacy action loop passed live acceptance; the new DAG engine has not been tested live')).toBeVisible();
  expect(screen.queryByText(/8 checks passed/)).not.toBeInTheDocument();
});

test('public not_verified flag cannot be overridden by an attached receipt', () => {
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, dag_acceptance: passedDagReceipt }} />);
  expect(screen.queryByText('Historical live acceptance for the new DAG engine (official Shop catalog only)')).not.toBeInTheDocument();
  expect(screen.getByText('Legacy action loop passed live acceptance; the new DAG engine has not been tested live')).toBeVisible();
});

test('seven of eight real checks shows a yellow incomplete attempt, not untested or fully passed', () => {
  const fetchSpy = vi.spyOn(globalThis, 'fetch');
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, dag_live_verification: 'incomplete', dag_acceptance: null, dag_acceptance_attempt: incompleteDagReceipt }} />);
  const attempt = screen.getByText('The new DAG engine was tested live but did not fully pass').closest('.ant-alert') as HTMLElement;
  expect(attempt).toHaveClass('ant-alert-warning');
  expect(within(attempt).getByText(/2 model requests \/ 8 tool attempts/)).toHaveTextContent('Report status partial');
  expect(within(attempt).getByText(/2 model requests \/ 8 tool attempts/)).toHaveTextContent('Receipt run');
  expect(within(attempt).getByText(/Counts apply only to the original run in this receipt/)).toHaveTextContent('not all authorized attempts or any remaining allowance');
  expect(within(attempt).getByText(/Token usage/)).toHaveTextContent('total 7687; 7/8 checks passed');
  expect(within(attempt).getByText(/Rules check: valid/)).toHaveTextContent('rules_fallback); not full acceptance');
  expect(within(attempt).getByText(/Started/)).toHaveTextContent(dateTime(incompleteDagReceipt.started_at));
  expect(within(attempt).getByText(/This records a past local attempt/)).toHaveTextContent('not current availability');
  expect(screen.queryByText(/new DAG engine has not been tested live/)).not.toBeInTheDocument();
  expect(screen.queryByText('Historical live acceptance for the new DAG engine (official Shop catalog only)')).not.toBeInTheDocument();
  expect(screen.getByText('Historical acceptance receipt for the legacy action_loop engine')).toBeVisible();
  expect(screen.getByText('需要京东授权')).toBeVisible();
  expect(fetchSpy).not.toHaveBeenCalled();
});

test('incomplete attempt cannot promote success through either receipt slot', () => {
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, dag_live_verification: 'incomplete', dag_acceptance: passedDagReceipt, dag_acceptance_attempt: passedDagReceipt as unknown as DagAcceptanceAttempt }} />);
  expect(screen.queryByText('Historical live acceptance for the new DAG engine (official Shop catalog only)')).not.toBeInTheDocument();
  expect(screen.queryByText('The new DAG engine was tested live but did not fully pass')).not.toBeInTheDocument();
  expect(screen.getByText('Legacy action loop passed live acceptance; the new DAG engine has not been tested live')).toBeVisible();
});

test.each(['passed', 'incomplete'] as const)('receipt display never renders private fields or audit reasons (%s)', verification => {
  const privateFields = { report: 'private-report', evidence: 'private-evidence', events: 'private-events', execution: 'private-execution', api_key: 'private-api-key' };
  const accepted = { ...passedDagReceipt, ...privateFields, audit: { ...passedDagReceipt.audit, reason: 'private-audit-reason' } };
  const attempt = { ...incompleteDagReceipt, ...privateFields, audit: { ...incompleteDagReceipt.audit, reason: 'private-audit-reason' } };
  render(<IntegrationsPanel capabilities={{ ...dagCapabilities, dag_live_verification: verification, dag_acceptance: accepted, dag_acceptance_attempt: attempt }} />);
  expect(screen.queryByText(/private-/)).not.toBeInTheDocument();
});
