import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { api, ApiError, getToken, setToken } from '../src/api';
import { AccountPanel } from '../src/AccountPanel';
import { ChatPanel } from '../src/ChatPanel';
import { MemoryPanel } from '../src/MemoryPanel';
import { WatchesPanel } from '../src/WatchesPanel';
import type { Account, AuthIssued, Device, Memory, Watch } from '../src/types';

vi.mock('../src/api', async importOriginal => ({ ...await importOriginal<typeof import('../src/api')>(), api: vi.fn() }));

const watch: Watch = {
  id: 'w1', session_id: null, title: 'Aurora 16', source: 'shop_catalog', source_item_id: 'demo-aurora-16',
  market: 'EBAY_US', currency: 'USD', url: 'https://example.test/items/demo-aurora-16', target_price: '899.00',
  status: 'active', created_at: '2026-12-23T08:30:00Z', updated_at: '2026-12-23T08:30:00Z', expires_at: null,
  paused_at: null, cancelled_at: null, last_checked_at: null, last_price: null, last_observed_at: null, last_notified_at: null,
};

const memory: Memory = {
  id: 'm1', kind: 'owned_device', label: 'Owned device', key: 'owned_device', value: 'I own a MacBook Pro 14',
  source: 'user_stated', confidence: 1, status: 'active', category: 'laptop',
  created_at: '2026-12-23T08:30:00Z', updated_at: '2026-12-23T08:30:00Z', confirmed_at: null,
};

const suggested: Memory = {
  ...memory, id: 'm2', kind: 'preference', label: 'Preference', key: 'preference', value: 'Prefers 32 GB memory',
  source: 'inferred', confidence: 0.6, status: 'pending_confirmation',
};

const account: Account = {
  id: 'acct-1', email: 'buyer@example.test', display_name: 'Buyer', personalization_enabled: true,
  created_at: '2026-12-23T08:30:00Z', updated_at: '2026-12-23T08:30:00Z',
};

const device: Device = {
  id: 'dev-1', device_name: 'Web browser', created_at: '2026-12-23T08:30:00Z', last_used_at: null,
  expires_at: '2027-01-23T08:30:00Z', revoked_at: null,
};

beforeEach(() => {
  vi.mocked(api).mockReset();
  window.localStorage.clear();
});

test('watches surface lists watches and notifications, and pause/resume act on the selected watch', async () => {
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/watches' && !options?.method) return [watch];
    if (path === '/notifications') return [];
    if (path === '/watches/w1/pause') return { ...watch, status: 'paused', paused_at: '2026-12-23T09:00:00Z' };
    if (path === '/watches/w1/resume') return { ...watch, status: 'active' };
    throw new Error(`unexpected ${path}`);
  });
  render(<WatchesPanel />);
  const user = userEvent.setup();
  expect(await screen.findByText('Aurora 16')).toBeVisible();
  expect(screen.getByText('No notifications yet. When a watched price reaches your target, the alert appears here.')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Pause watch Aurora 16' }));
  expect(vi.mocked(api)).toHaveBeenCalledWith('/watches/w1/pause', { method: 'POST' });
  expect(await screen.findByRole('button', { name: 'Resume watch Aurora 16' })).toBeVisible();
});

test('creating a watch posts the explicit market, currency and target price', async () => {
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/watches' && !options?.method) return [];
    if (path === '/notifications') return [];
    if (path === '/watches' && options?.method === 'POST') return watch;
    throw new Error(`unexpected ${path}`);
  });
  render(<WatchesPanel />);
  const user = userEvent.setup();
  await screen.findByText('No price watches yet. Create one above with a product link and your target price.');
  await user.type(screen.getByLabelText('Watch name (optional)'), 'Aurora 16');
  await user.type(screen.getByLabelText('Product link'), 'https://example.test/items/demo-aurora-16');
  await user.type(screen.getByLabelText('Source'), 'shop_catalog');
  await user.type(screen.getByLabelText('Source item ID'), 'demo-aurora-16');
  await user.type(screen.getByLabelText('Target price'), '899');
  await user.click(screen.getByRole('button', { name: 'Create watch' }));
  await waitFor(() => expect(vi.mocked(api)).toHaveBeenCalledWith('/watches', expect.objectContaining({ method: 'POST' })));
  const body = JSON.parse(vi.mocked(api).mock.calls.find(([path, options]) => path === '/watches' && options?.method === 'POST')![1]!.body as string);
  expect(body).toMatchObject({ title: 'Aurora 16', source: 'shop_catalog', source_item_id: 'demo-aurora-16', market: 'EBAY_US', currency: 'USD', target_price: '899' });
});

test('memory center labels source and confidence, and confirmation activates a suggestion', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/memories') return { memories: [memory, suggested] };
    if (path === '/auth/me') throw new ApiError('Authentication required', 401);
    if (path === '/memories/m2/confirm') return { ...suggested, source: 'confirmed', status: 'active', confidence: 1 };
    throw new Error(`unexpected ${path}`);
  });
  render(<MemoryPanel />);
  const user = userEvent.setup();
  expect((await screen.findAllByText('Prefers 32 GB memory')).length).toBeGreaterThan(0);
  expect(screen.getByText(/Source: You told us · Confidence 100%/)).toBeVisible();
  expect(screen.getByText('Confidence 60%')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Confirm memory Prefers 32 GB memory' }));
  expect(vi.mocked(api)).toHaveBeenCalledWith('/memories/m2/confirm', { method: 'POST' });
  expect(await screen.findByText(/Memory confirmed/)).toBeVisible();
});

test('deleting a memory removes it without touching other memories', async () => {
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/memories' && !options?.method) return { memories: [memory, suggested] };
    if (path === '/auth/me') throw new ApiError('Authentication required', 401);
    if (path === '/memories/m1' && options?.method === 'DELETE') return memory;
    throw new Error(`unexpected ${path}`);
  });
  render(<MemoryPanel />);
  const user = userEvent.setup();
  await screen.findByText('I own a MacBook Pro 14');
  await user.click(screen.getAllByRole('button', { name: 'Delete memory I own a MacBook Pro 14' })[0]);
  await waitFor(() => expect(screen.queryByText('I own a MacBook Pro 14')).not.toBeInTheDocument());
  expect(screen.getAllByText('Prefers 32 GB memory').length).toBeGreaterThan(0);
});

test('memory center offers to open Account when no signed-in account is available', async () => {
  vi.mocked(api).mockImplementation(async path => {
    if (path === '/memories') return { memories: [] };
    if (path === '/auth/me') throw new ApiError('Authentication required', 401);
    throw new Error(`unexpected ${path}`);
  });
  const onOpenAccount = vi.fn();
  render(<MemoryPanel onOpenAccount={onOpenAccount} />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Go to Account' }));
  expect(onOpenAccount).toHaveBeenCalledOnce();
});

test('account panel signs in, stores the token and shows the account and devices', async () => {
  const issued: AuthIssued = { account, token: 'issued-token', token_type: 'bearer', session: device };
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/auth/login' && options?.method === 'POST') return issued;
    if (path === '/auth/me') return { account, devices: [device] };
    throw new Error(`unexpected ${path}`);
  });
  render(<AccountPanel />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('Email'), 'buyer@example.test');
  await user.type(screen.getByLabelText('Password'), 'correct horse battery staple');
  await user.click(screen.getByRole('button', { name: 'Sign in' }));
  expect(await screen.findByText('Your account')).toBeVisible();
  expect(getToken()).toBe('issued-token');
  expect(screen.getByText('buyer@example.test')).toBeVisible();
  expect(screen.getByText('Web browser')).toBeVisible();
});

test('signed-in account requires typed confirmation before deleting and clears the token afterwards', async () => {
  setToken('stored-token');
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/auth/me') return { account, devices: [device] };
    if (path === '/account' && options?.method === 'DELETE') return { deleted: true };
    throw new Error(`unexpected ${path}`);
  });
  render(<AccountPanel />);
  const user = userEvent.setup();
  await screen.findByText('Your account');
  await user.click(screen.getByRole('button', { name: 'Delete account' }));
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByRole('button', { name: 'Delete account' })).toBeDisabled();
  await user.type(within(dialog).getByLabelText('Type DELETE to confirm'), 'DELETE');
  await user.click(within(dialog).getByRole('button', { name: 'Delete account' }));
  await waitFor(() => expect(getToken()).toBeNull());
  expect(vi.mocked(api)).toHaveBeenCalledWith('/account', { method: 'DELETE' });
  expect(await screen.findByText(/Account deleted/)).toBeVisible();
});

test('chat sends a message in a new session and shows the reply', async () => {
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/sessions' && !options?.method) return [];
    if (path === '/sessions' && options?.method === 'POST') return { id: 's1', revision: 1, created_at: '2026-12-23T08:30:00Z' };
    if (path === '/sessions/s1/messages' && options?.method === 'POST') return { session_id: 's1', kind: 'question', reply: 'What is your budget?', awaiting: 'budget' };
    throw new Error(`unexpected ${path}`);
  });
  render(<ChatPanel onOpenRun={vi.fn()} />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('Message WorthPilot'), 'I need a laptop under 6000 CNY');
  await user.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByText('What is your budget?')).toBeVisible();
  expect(vi.mocked(api)).toHaveBeenCalledWith('/sessions/s1/messages', expect.objectContaining({ method: 'POST', body: JSON.stringify({ message: 'I need a laptop under 6000 CNY' }) }));
});

test('chat shows a run card with cancel and open-research actions', async () => {
  const run = {
    id: 'run-1', session_id: 's1', revision: 1, status: 'running', request: {} as never, data_mode: 'live', model_mode: 'live',
    scenario: 'normal', error: null, report: null, clarifications: [], tool_calls: 0, model_calls: 0, created_at: '2026-12-23T08:30:00Z',
  };
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/sessions' && !options?.method) return [];
    if (path === '/sessions' && options?.method === 'POST') return { id: 's1', revision: 1, created_at: '2026-12-23T08:30:00Z' };
    if (path === '/sessions/s1/messages') return { session_id: 's1', kind: 'run_created', reply: 'Research started.', run };
    if (path === '/runs/run-1/cancel') return { ...run, status: 'cancelled' };
    throw new Error(`unexpected ${path}`);
  });
  const onOpenRun = vi.fn();
  render(<ChatPanel onOpenRun={onOpenRun} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'I want to buy a laptop' }));
  await screen.findByText('Research started.');
  await user.click(screen.getByRole('button', { name: 'Cancel run' }));
  expect(vi.mocked(api)).toHaveBeenCalledWith('/runs/run-1/cancel', { method: 'POST' });
  expect(await screen.findByText(/Run cancelled/)).toBeVisible();
  await user.click(screen.getAllByRole('button', { name: 'Open research' })[0]);
  expect(onOpenRun).toHaveBeenCalledWith('s1', 'run-1');
});

test('chat retry restores the message after a failed send', async () => {
  let fail = true;
  vi.mocked(api).mockImplementation(async (path, options) => {
    if (path === '/sessions' && !options?.method) return [];
    if (path === '/sessions' && options?.method === 'POST') return { id: 's1', revision: 1, created_at: '2026-12-23T08:30:00Z' };
    if (path === '/sessions/s1/messages') {
      if (fail) { fail = false; throw new ApiError('Connection failed.', 503); }
      return { session_id: 's1', kind: 'reply', reply: 'Recovered reply.' };
    }
    throw new Error(`unexpected ${path}`);
  });
  render(<ChatPanel onOpenRun={vi.fn()} />);
  const user = userEvent.setup();
  await user.type(screen.getByLabelText('Message WorthPilot'), 'Hello');
  await user.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByText('Connection failed.')).toBeVisible();
  expect(screen.getByLabelText('Message WorthPilot')).toHaveValue('Hello');
  await user.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Recovered reply.')).toBeVisible();
});
