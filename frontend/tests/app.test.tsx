import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import App, { example } from '../src/App';
import { api } from '../src/api';
import type { Run } from '../src/types';

vi.mock('../src/api', async importOriginal => ({ ...await importOriginal<typeof import('../src/api')>(), api: vi.fn() }));

beforeEach(() => {
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/capabilities') return { data_mode: 'demo', model_mode: 'scripted', blockers: [], demo_scenario: 'normal' };
    if (path === '/sessions') return [];
    if (path === '/preferences/laptop') return { category: 'laptop', revision: 0, preferences: [], updated_at: null };
    throw new Error(`unexpected ${path}`);
  });
});

test('requires explicit market, currency and budget before submission', async () => {
  render(<App />);
  const user = userEvent.setup();
  await waitFor(() => expect(screen.getByRole('button', { name: /Start research/ })).toBeEnabled());
  await user.click(screen.getByRole('button', { name: /Start research/ }));
  expect(await screen.findByText('Choose a market explicitly; it is not inferred from the interface language.')).toBeVisible();
  expect(screen.getByText('Confirm the currency.')).toBeVisible();
  expect(screen.getByText('Confirm which costs your budget includes.')).toBeVisible();
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method)).toBe(true);
});

test('example is explicit and memory conditions remain editable', async () => {
  render(<App />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Try a demo request' }));
  expect(screen.getByLabelText('What will you use it for?')).toHaveValue('Study, coding, and everyday work, with enough memory to spare within my budget.');
  await user.click(screen.getByText('More filters'));
  const memory = screen.getByRole('spinbutton', { name: 'Minimum RAM / GB' });
  await user.clear(memory);
  await user.type(memory, '32');
  expect(memory).toHaveValue('32');
  expect(screen.getByText('Scripted')).toBeVisible();
});

test('live source example uses explicit Shop market and keeps authorization blocker visible', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/capabilities') return { data_mode: 'live', model_mode: 'live', source: 'shop_catalog',
      markets: [{ market: 'SHOP_US', currency: 'USD' }], blockers: ['Potentially billable model calls have not been explicitly allowed'] };
    if (path === '/sessions') return [];
    if (path === '/preferences/laptop') return { category: 'laptop', revision: 0, preferences: [], updated_at: null };
    throw new Error(`unexpected ${path}`);
  });
  render(<App />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Use an example' }));
  expect(screen.getByText('United States · SHOP_US')).toBeVisible();
  expect(screen.getByText(/Potentially billable model calls have not been explicitly allowed/)).toBeVisible();
  expect(screen.getByText('Bounded Agent')).toBeVisible();
});

test.each([
  { dataMode: 'demo', modelMode: 'scripted', globalBlocker: null },
  { dataMode: 'live', modelMode: 'scripted', globalBlocker: 'Missing EBAY_ACCESS_TOKEN' },
  { dataMode: 'demo', modelMode: 'live', globalBlocker: 'Potentially billable model calls have not been explicitly allowed' },
] as const)('$dataMode/$modelMode only shows blockers for the active mode while retaining optional live-source warnings', async ({ dataMode, modelMode, globalBlocker }) => {
  const modelBlockers = modelMode === 'live' ? ['Potentially billable model calls have not been explicitly allowed'] : [];
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/capabilities') return { data_mode: dataMode, model_mode: modelMode, agent_engine: 'dag',
      markets: [{ market: 'EBAY_US', currency: 'USD' }], blockers: modelBlockers, model_blockers: modelBlockers,
      integrations: [{ source: 'ebay', name: 'eBay (optional live source)', market: 'EBAY_US', currency: 'USD', role: 'product',
        status: 'blocked', blockers: ['Missing EBAY_ACCESS_TOKEN'], verification: 'not_verified' }] };
    if (path === '/sessions') return [];
    if (path === '/preferences/laptop') return { category: 'laptop', revision: 0, preferences: [], updated_at: null };
    throw new Error(`unexpected ${path}`);
  });
  render(<App />);
  const user = userEvent.setup();
  await screen.findByText('eBay (optional live source)');
  await user.click(screen.getByRole('button', { name: dataMode === 'demo' ? 'Try a demo request' : 'Use an example' }));
  const globalTitle = globalBlocker ? await screen.findByText('Selected source or model needs attention') : screen.queryByText('Selected source or model needs attention');
  if (globalBlocker) {
    expect(globalTitle).toBeVisible();
    const globalAlert = within(globalTitle!.closest('[role="alert"]')!);
    expect(globalAlert.getByText(globalBlocker, { exact: true })).toBeVisible();
    if (dataMode === 'demo') expect(globalAlert.queryByText('Missing EBAY_ACCESS_TOKEN')).not.toBeInTheDocument();
  } else expect(globalTitle).not.toBeInTheDocument();
  expect(screen.getAllByText('Missing EBAY_ACCESS_TOKEN', { exact: true })).toHaveLength(dataMode === 'live' ? 2 : 1);
  expect(screen.getByText('Not ready')).not.toBeVisible();
  await user.click(screen.getByText('Sources and connections'));
  expect(screen.getByText('Not ready')).toBeVisible();
});

test('explicit preference recall changes only current soft preferences and never creates a run', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/capabilities') return { data_mode: 'demo', model_mode: 'scripted', blockers: [], demo_scenario: 'normal' };
    if (path === '/sessions') return [];
    if (path === '/preferences/laptop') return { category: 'laptop', revision: 2, preferences: ['more_storage'], updated_at: null };
    throw new Error(`unexpected ${path}`);
  });
  render(<App />);
  const user = userEvent.setup();
  await user.click(screen.getByText('More filters'));
  await screen.findByText('Saved preferences: More storage');
  expect(screen.getByText('Current soft preferences: Not set')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Try a demo request' }));
  const budget = screen.getByLabelText('Budget limit');
  fireEvent.change(budget, { target: { value: '750' } });
  const purpose = screen.getByLabelText('What will you use it for?');
  fireEvent.change(purpose, { target: { value: 'Preserve this request' } });
  expect(screen.getByText('Current soft preferences: Lower price')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Apply saved preferences' }));
  expect(screen.getByText('Current soft preferences: More storage')).toBeVisible();
  expect(budget).toHaveValue('750.00');
  expect(purpose).toHaveValue('Preserve this request');
  expect(screen.getByLabelText('Minimum RAM / GB')).toHaveValue('16');
  expect(screen.getByLabelText('Minimum storage / GB')).toHaveValue('512');
  expect(screen.getByLabelText('Shopping market').closest('.ant-select')).toHaveTextContent('EBAY_US');
  expect(screen.getByLabelText('Currency').closest('.ant-select')).toHaveTextContent('USD');
  expect(screen.getByLabelText('Price basis').closest('.ant-select')).toHaveTextContent('Item price only');
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method)).toBe(true);
  await user.click(screen.getByRole('button', { name: '＋ New research' }));
  expect(screen.getByText('Current soft preferences: Not set')).toBeVisible();
  expect(screen.getByText('Saved preferences: More storage')).toBeVisible();
});

test('selecting an old run reads execution records without fetching a pretend fixed plan or creating runs', async () => {
  const historical: Run = { id: 'old-run', session_id: 'old-session', revision: 1, status: 'succeeded', agent_engine: 'action_loop', request: example,
    data_mode: 'demo', model_mode: 'scripted', scenario: 'normal', error: null, report: null, clarifications: [],
    tool_calls: 5, model_calls: 0, created_at: '2026-12-23T00:00:00Z' };
  const conversation = { id: 'old-session', revision: 1, created_at: historical.created_at, runs: [historical] };
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/capabilities') return { data_mode: 'demo', model_mode: 'scripted', blockers: [], demo_scenario: 'normal' };
    if (path === '/preferences/laptop') return { category: 'laptop', revision: 0, preferences: [], updated_at: null };
    if (path === '/sessions') return [conversation];
    if (path === '/sessions/old-session') return conversation;
    if (path === '/runs/old-run') return historical;
    if (path === '/runs/old-run/evidence' || path === '/runs/old-run/events') return [];
    if (path === '/runs/old-run/execution') return { records: [] };
    throw new Error(`unexpected ${path}`);
  });
  render(<App />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: /Shopping research/ }));
  expect(await screen.findByText('No dynamic plan was recorded for this historical run')).not.toBeVisible();
  await user.click(screen.getByText('View workflow'));
  expect(await screen.findByText('No dynamic plan was recorded for this historical run')).toBeVisible();
  expect(screen.getByText('Run engine: Legacy action loop')).toBeVisible();
  expect(within(screen.getByRole('region', { name: 'Execution records' })).queryByRole('list')).not.toBeInTheDocument();
  expect(screen.getByText('Tool attempts')).toBeVisible();
  expect(vi.mocked(api).mock.calls.some(([path]) => path.endsWith('/plan'))).toBe(false);
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method)).toBe(true);
  const executionReads = vi.mocked(api).mock.calls.filter(([path]) => path === '/runs/old-run/execution').length;
  await user.click(screen.getByText('View workflow'));
  expect(screen.getByText('No dynamic plan was recorded for this historical run')).not.toBeVisible();
  expect(screen.getByText('Tool attempts')).toBeVisible();
  await user.click(screen.getByText('View workflow'));
  expect(screen.getByText('No dynamic plan was recorded for this historical run')).toBeVisible();
  expect(vi.mocked(api).mock.calls.filter(([path]) => path === '/runs/old-run/execution')).toHaveLength(executionReads);
});

test('starts with capabilities and essential inputs, keeping technical panels folded', async () => {
  render(<App />);
  await screen.findByRole('button', { name: 'Try a demo request' });
  expect(screen.getByRole('region', { name: 'What you can do' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'What will you use it for?' })).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Budget limit' })).toBeVisible();
  expect(screen.getByText('More filters').closest('details')).not.toHaveAttribute('open');
  expect(screen.getByText('Sources and connections').closest('details')).not.toHaveAttribute('open');
  expect(screen.getByText(/RAM ≥ 16 GB · Storage ≥ 512 GB · New/)).toBeVisible();
  expect(screen.queryByText('View workflow')).not.toBeInTheDocument();
  expect(screen.getByText(/Synthetic products for demonstration only/)).toBeVisible();
  expect(document.querySelector('main')!.textContent).not.toMatch(/\p{Script=Han}/u);
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method)).toBe(true);
});

test('positions the platform for all products without claiming unsupported category execution', async () => {
  render(<App />);
  const user = userEvent.setup();
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Find the right product. Know why.');
  expect(screen.getByRole('heading', { level: 1 })).not.toHaveTextContent(/laptop|computer/i);
  expect(screen.getByText('WorthPilot is designed for shopping across categories. This version supports laptop research; other categories are not connected yet.')).toBeVisible();
  await user.click(screen.getByLabelText('Product category'));
  const unavailable = screen.getByText('Other products · Not connected yet');
  expect(unavailable.closest('.ant-select-item-option')).toHaveClass('ant-select-item-option-disabled');
  await user.click(unavailable);
  expect(screen.getByLabelText('Product category').closest('.ant-select')).toHaveTextContent('Laptops · Available in this version');
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method)).toBe(true);
});

test('validation reopens advanced controls rather than leaving an invalid field hidden', async () => {
  render(<App />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Try a demo request' }));
  await user.click(screen.getByText('More filters'));
  await user.clear(screen.getByRole('spinbutton', { name: 'Minimum RAM / GB' }));
  await user.click(screen.getByText('More filters'));
  expect(screen.getByText('More filters').closest('details')).not.toHaveAttribute('open');
  await user.click(screen.getByRole('button', { name: /Start research/ }));
  await waitFor(() => expect(screen.getByText('More filters').closest('details')).toHaveAttribute('open'));
  expect(screen.getByRole('spinbutton', { name: 'Minimum RAM / GB' })).toBeVisible();
  expect(vi.mocked(api).mock.calls.every(([, options]) => !options?.method)).toBe(true);
});

test('sidebar switches workspaces lazily while research stays the default', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/capabilities') return { data_mode: 'demo', model_mode: 'scripted', blockers: [], demo_scenario: 'normal' };
    if (path === '/sessions') return [];
    if (path === '/preferences/laptop') return { category: 'laptop', revision: 0, preferences: [], updated_at: null };
    if (path === '/watches' || path === '/notifications') return [];
    if (path === '/memories') return { memories: [] };
    if (path === '/auth/me') throw new Error('Authentication required');
    throw new Error(`unexpected ${path}`);
  });
  render(<App />);
  const user = userEvent.setup();
  await waitFor(() => expect(screen.getByRole('button', { name: /Start research/ })).toBeEnabled());
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Find the right product. Know why.');
  expect(vi.mocked(api).mock.calls.map(([path]) => path)).not.toContain('/watches');
  await user.click(screen.getByRole('button', { name: 'Price watches' }));
  expect(await screen.findByText('Create a price watch')).toBeVisible();
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Watch prices, get notified.');
  await user.click(screen.getByRole('button', { name: 'Memory' }));
  expect(await screen.findByText('Add a memory')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Chat' }));
  expect(await screen.findByText('Chat with WorthPilot')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Account' }));
  expect(screen.getByRole('button', { name: 'Existing account' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Research' }));
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Find the right product. Know why.');
  expect(screen.getByText('What are you shopping for?')).toBeVisible();
});
