import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { api, ApiError } from '../src/api';
import { ExecutionLimits, ExecutionPanel } from '../src/ExecutionPanel';
import type { Capabilities, ExecutionRecord } from '../src/types';

vi.mock('../src/api', async importOriginal => ({ ...await importOriginal<typeof import('../src/api')>(), api: vi.fn() }));

const created_at = '2026-12-23T08:30:00Z';
const records: ExecutionRecord[] = [
  { id: 1, kind: 'plan', created_at, payload: { round: 1, origin: 'model', steps: [
    { step_id: 'search', tool_name: 'search_products', arguments: { query: 'laptop' }, depends_on: [], goal: '初次检索' },
    { step_id: 'details', tool_name: 'get_details', arguments: { ids: { $ref: { step_id: 'search', path: ['candidate_ids'] } } }, depends_on: ['search'], goal: '核验具体配置' },
  ] } },
  { id: 2, kind: 'step', created_at, payload: { round: 1, step_id: 'search', tool_name: 'search_products', status: 'succeeded', output: { candidate_ids: ['offer-1'] }, reused: false, reason: '首次执行' } },
  { id: 3, kind: 'step', created_at, payload: { round: 1, step_id: 'details', tool_name: 'get_details', status: 'failed', error: { code: 'timeout' }, reused: false, reason: '读取超时' } },
  { id: 4, kind: 'review', created_at, payload: { round: 1, decision: 'replan', reason: '详情失败，需要局部补查' } },
  { id: 5, kind: 'plan', created_at, payload: { round: 2, origin: 'template', steps: [
    { step_id: 'search', tool_name: 'search_products', arguments: { query: 'laptop' }, depends_on: [], goal: '沿用有效检索' },
    { step_id: 'details_retry', tool_name: 'get_details', arguments: { ids: { $ref: { step_id: 'search', path: ['candidate_ids'] } } }, depends_on: ['search'], goal: '补查失败详情' },
  ] } },
  { id: 6, kind: 'step', created_at, payload: { round: 2, step_id: 'search', tool_name: 'search_products', status: 'succeeded', output: { candidate_ids: ['offer-1'] }, reused: true, reason: '参数与依赖未变，证据仍有效' } },
  { id: 7, kind: 'step', created_at, payload: { round: 2, step_id: 'details_retry', tool_name: 'get_details', status: 'failed', reused: true, reason: '复用后的校验失败', error: 'invalid evidence' } },
  { id: 8, kind: 'review', created_at, payload: { round: 2, decision: 'stop', reason: '已达到补查上限' } },
  { id: 9, kind: 'stop', created_at, payload: { reason: '工具预算耗尽，不再调用' } },
];

beforeEach(() => {
  vi.mocked(api).mockReset();
  vi.mocked(api).mockResolvedValue({ records });
});

test('renders actual round-specific nodes, dependencies, argument refs, reviewer decisions and stop reasons', async () => {
  render(<ExecutionPanel runId="current" status="partial" progress={9} />);
  const first = await screen.findByRole('region', { name: 'Round 1' });
  const second = screen.getByRole('region', { name: 'Round 2' });
  expect(within(first).getByText('Model-generated plan')).toBeVisible();
  expect(within(second).getByText('Template plan (not model-generated)')).toBeVisible();
  expect(within(first).getByText('核验具体配置', { exact: false })).toBeVisible();
  const detailNode = within(first).getByText('get_details').closest('li')!;
  expect(within(detailNode).getByText(/"\$ref"/)).not.toBeVisible();
  fireEvent.click(within(detailNode).getByText('Arguments / Ref'));
  expect(within(detailNode).getByText(/"\$ref"/)).toBeVisible();
  expect(within(detailNode).getByText(/"\$ref"/)).toHaveTextContent('candidate_ids');
  expect(within(detailNode).getByText(/"\$ref"/)).toHaveTextContent('search');
  expect(within(detailNode).getByText('search')).toBeVisible();
  expect(within(detailNode).getByText('details')).toBeVisible();
  expect(within(detailNode).getByText('Failed')).toBeVisible();
  expect(within(first).getByText(/详情失败，需要局部补查/)).toBeVisible();
  expect(within(second).queryByText('replan')).not.toBeInTheDocument();
});

test('keeps reuse independent of failed status and exposes persisted output rather than inferred success', async () => {
  render(<ExecutionPanel runId="current" status="partial" progress={9} />);
  const second = await screen.findByRole('region', { name: 'Round 2' });
  const reusedSearch = within(second).getByText('search_products').closest('li')!;
  const failedDetail = within(second).getByText('get_details').closest('li')!;
  expect(within(reusedSearch).getByText('Reused result')).toBeVisible();
  expect(within(reusedSearch).getByText('Completed')).toBeVisible();
  expect(within(reusedSearch).getByText(/参数与依赖未变，证据仍有效/)).toBeVisible();
  fireEvent.click(within(reusedSearch).getByText('Saved result'));
  expect(within(reusedSearch).getByText(/"offer-1"/)).toBeVisible();
  expect(within(failedDetail).getByText('Reused result')).toBeVisible();
  expect(within(failedDetail).getByText('Failed')).toBeVisible();
  expect(within(failedDetail).queryByText('Completed')).not.toBeInTheDocument();
  expect(within(failedDetail).getByText(/invalid evidence/)).toBeVisible();
  expect(screen.getByText('工具预算耗尽，不再调用')).toBeVisible();
  expect(within(second).getByText('stop')).toBeVisible();
  expect(vi.mocked(api)).toHaveBeenCalledWith('/runs/current/execution', expect.objectContaining({ signal: expect.any(AbortSignal) }));
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method)).toBe(true);
});

test.each(['empty', 'missing'])('historical %s records do not invent a plan or mark the task failed', async mode => {
  if (mode === 'missing') vi.mocked(api).mockRejectedValue(new ApiError('Not found', 404));
  else vi.mocked(api).mockResolvedValue({ records: [] });
  render(<ExecutionPanel runId="old" status="succeeded" progress={0} />);
  expect(await screen.findByText('No dynamic plan was recorded for this historical run')).toBeVisible();
  expect(screen.queryByText('Execution records are temporarily unavailable')).not.toBeInTheDocument();
  expect(screen.queryByText('Failed')).not.toBeInTheDocument();
  expect(screen.queryByRole('list')).not.toBeInTheDocument();
});

test('active runs wait for records, and fetch errors are not reported as run failures or absent history', async () => {
  vi.mocked(api).mockResolvedValueOnce({ records: [] });
  const view = render(<ExecutionPanel runId="new" status="queued" progress={0} />);
  expect(await screen.findByText('Waiting for recorded plans')).toBeVisible();
  vi.mocked(api).mockRejectedValueOnce(new ApiError('offline', 503));
  view.rerender(<ExecutionPanel runId="new" status="running" progress={1} />);
  expect(await screen.findByText('Execution records are temporarily unavailable')).toBeVisible();
  expect(screen.getByText(/this does not mean the run failed/)).toBeVisible();
  expect(screen.queryByText('No dynamic plan was recorded for this historical run')).not.toBeInTheDocument();
});

test('selection changes and unmount abort reads and ignore late records', async () => {
  let resolveOld: (value: { records: ExecutionRecord[] }) => void = () => {};
  vi.mocked(api).mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve; }));
  const view = render(<ExecutionPanel runId="old" status="running" progress={1} />);
  const oldSignal = vi.mocked(api).mock.calls[0][1]?.signal;
  view.rerender(<ExecutionPanel runId="new" status="succeeded" progress={2} />);
  expect(oldSignal?.aborted).toBe(true);
  expect(await screen.findByText('工具预算耗尽，不再调用')).toBeVisible();
  await act(async () => resolveOld({ records: [{ id: 99, kind: 'stop', created_at, payload: { reason: '迟到旧记录' } }] }));
  expect(screen.queryByText('迟到旧记录')).not.toBeInTheDocument();
  const newSignal = vi.mocked(api).mock.calls[1][1]?.signal;
  view.unmount();
  expect(newSignal?.aborted).toBe(true);
});

test('refreshes records on progress and completion without issuing execution requests', async () => {
  const view = render(<ExecutionPanel runId="current" status="running" progress={1} />);
  await screen.findByText('工具预算耗尽，不再调用');
  view.rerender(<ExecutionPanel runId="current" status="running" progress={2} />);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  view.rerender(<ExecutionPanel runId="current" status="succeeded" progress={2} />);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(3));
  expect(vi.mocked(api).mock.calls.every(([path, options]) => path === '/runs/current/execution' && !options?.method)).toBe(true);
});

test('unexecuted nodes stay unknown and persisted results without a plan remain visible', async () => {
  vi.mocked(api).mockResolvedValue({ records: [records[0], { id: 2, kind: 'step', created_at, payload: {
    round: 1, step_id: 'unplanned', tool_name: 'unexpected_tool', status: 'skipped', reason: '依赖失败', reused: false,
  } }] });
  render(<ExecutionPanel runId="partial" status="failed" progress={2} />);
  expect(await screen.findByText('unexpected_tool')).toBeVisible();
  expect(screen.getByText(/No matching planned step found/)).toBeVisible();
  expect(screen.getByText(/依赖失败/)).toBeVisible();
  expect(screen.getAllByText('No execution record yet')).toHaveLength(2);
});

test('execution limits show actual current configuration, explicit disabled live cache, and no historical-budget claim', () => {
  const capabilities: Capabilities = { data_mode: 'demo', model_mode: 'scripted', demo_scenario: null, ebay_environment: null, blockers: [], pipeline: 'DAG',
    agent_engine: 'dag', dag_live_verification: 'not_verified', max_model_calls: 6, max_tool_calls: 12, max_reviews: 3, max_replans: 2, max_concurrency: 3, live_cache_enabled: false };
  render(<ExecutionLimits capabilities={capabilities} />);
  expect(screen.getByText('Current configured limits (not a budget snapshot for historical runs)')).toBeVisible();
  for (const label of ['Model requests: 6', 'Tool attempts: 12', 'Reviews: 3', 'Replans: 2', 'Concurrency: 3', 'Live cache: Disabled']) expect(screen.getByText(label)).toBeVisible();
});

test('missing execution settings stay unknown rather than implying a budget or disabled cache', () => {
  const capabilities: Capabilities = { data_mode: 'demo', model_mode: 'scripted', demo_scenario: null, ebay_environment: null, blockers: [], pipeline: '' };
  render(<ExecutionLimits capabilities={capabilities} />);
  expect(screen.getByText('Live cache: Not provided')).toBeVisible();
  expect(screen.getByText('Concurrency: Not provided')).toBeVisible();
  expect(screen.queryByText('Live cache: Disabled')).not.toBeInTheDocument();
});

test.each([['dag', 'Dynamic DAG'], ['action_loop', 'Legacy action loop']] as const)('uses the persisted run engine %s instead of inferring it from today’s configuration', async (engine, label) => {
  vi.mocked(api).mockResolvedValue({ records: [] });
  render(<ExecutionPanel runId="historical" status="succeeded" progress={0} engine={engine} />);
  expect(screen.getByText(`Run engine: ${label}`)).toBeVisible();
  expect(await screen.findByText('No dynamic plan was recorded for this historical run')).toBeVisible();
});

test.each([
  ['rules_fallback', 'valid', 'Rules fallback (not a model audit)', 'Answer audit passed'],
  ['llm_and_rules', 'invalid', 'Rules + model audit', 'Answer audit did not pass'],
] as const)('renders %s audit receipts separately without inventing a round', async (method, verdict, methodLabel, verdictLabel) => {
  vi.mocked(api).mockResolvedValue({ records: [
    { id: 1, kind: 'plan', created_at, payload: { round: 0, origin: 'template', steps: [] } },
    { id: 2, kind: 'audit', created_at, payload: { method, verdict, reason: '审计原始理由' } },
    { id: 3, kind: 'stop', created_at, payload: { reason: '审计后停止' } },
  ] });
  render(<ExecutionPanel runId="audited" status="partial" progress={3} />);
  const audit = await screen.findByRole('region', { name: 'Answer audit' });
  expect(within(audit).getByText(methodLabel)).toBeVisible();
  expect(within(audit).getByText(verdictLabel)).toBeVisible();
  expect(within(audit).getByText('Audit reason: 审计原始理由')).toBeVisible();
  expect(within(audit).getByText(/does not replace product-source evidence/)).toBeVisible();
  expect(screen.getAllByRole('region', { name: /^Round / })).toHaveLength(1);
  expect(screen.getByRole('region', { name: 'Round 0' })).toBeVisible();
  expect(screen.queryByRole('heading', { name: /^Round\s*$/ })).not.toBeInTheDocument();
  expect(screen.getByText('审计后停止')).toBeVisible();
});

test('audit-only records do not produce a blank round', async () => {
  vi.mocked(api).mockResolvedValue({ records: [
    { id: 1, kind: 'audit', created_at, payload: { method: 'rules_fallback', verdict: 'valid', reason: '仅规则审计' } },
  ] });
  render(<ExecutionPanel runId="audit-only" status="succeeded" progress={1} />);
  expect(await screen.findByText('Answer audit passed')).toBeVisible();
  expect(screen.queryByRole('region', { name: /^Round / })).not.toBeInTheDocument();
});

test('only finite numeric rounds on plan, step or review records create round sections', async () => {
  vi.mocked(api).mockResolvedValue({ records: [
    { id: 1, kind: 'plan', created_at, payload: { origin: 'template', steps: [] } },
    { id: 2, kind: 'step', created_at, payload: { round: '1', step_id: 'missing', tool_name: 'search', status: 'succeeded' } },
    { id: 3, kind: 'review', created_at, payload: { round: Number.NaN, decision: 'stop', reason: '非法轮次' } },
    { id: 4, kind: 'review', created_at, payload: { round: Number.POSITIVE_INFINITY, decision: 'stop', reason: '非法轮次' } },
    { id: 5, kind: 'review', created_at, payload: { round: 0, decision: 'finish', reason: '有效轮次' } },
  ] });
  render(<ExecutionPanel runId="numeric-rounds" status="succeeded" progress={5} />);
  expect(await screen.findByText('有效轮次')).toBeVisible();
  expect(screen.getAllByRole('region', { name: /^Round / })).toHaveLength(1);
  expect(screen.getByRole('region', { name: 'Round 0' })).toBeVisible();
});
