import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { api, ApiError } from '../src/api';
import { PreferencesPanel } from '../src/PreferencesPanel';
import type { LaptopPreferences } from '../src/types';

vi.mock('../src/api', async importOriginal => ({ ...await importOriginal<typeof import('../src/api')>(), api: vi.fn() }));

const saved: LaptopPreferences = { category: 'laptop', revision: 3, preferences: ['more_ram'], updated_at: '2026-12-23T08:30:00Z' };

beforeEach(() => {
  vi.mocked(api).mockReset();
  vi.mocked(api).mockResolvedValue(saved);
});

test('loading stable preferences never applies or saves them; recall requires an explicit Apply click', async () => {
  const onApply = vi.fn();
  render(<PreferencesPanel current={['lower_price']} onApply={onApply} />);
  const user = userEvent.setup();
  expect(await screen.findByText('Saved preferences: More memory')).toBeVisible();
  expect(screen.getByText('Current soft preferences: Lower price')).toBeVisible();
  expect(onApply).not.toHaveBeenCalled();
  expect(api).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('button', { name: 'Apply saved preferences' }));
  expect(onApply).toHaveBeenCalledExactlyOnceWith(['more_ram']);
  expect(api).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/Budget, market, currency and other requirements are unchanged/)).toBeVisible();
});

test('editing a stable draft and confirming do not save until the Save button is clicked', async () => {
  const onApply = vi.fn();
  render(<PreferencesPanel current={['lower_price']} onApply={onApply} />);
  const user = userEvent.setup();
  await screen.findByText('Saved preferences: More memory');
  const saveButton = screen.getByRole('button', { name: 'Save preferences' });
  expect(saveButton).toBeDisabled();
  await user.click(screen.getByRole('combobox', { name: 'Preference draft (prioritized in selection order)' }));
  await user.click(screen.getByText('More storage', { exact: true }));
  await user.keyboard('{Escape}');
  expect(api).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('checkbox', { name: 'Confirm saving this draft as preferences across sessions' }));
  expect(api).toHaveBeenCalledTimes(1);
  vi.mocked(api).mockResolvedValueOnce({ ...saved, revision: 4, preferences: ['more_ram', 'more_storage'] });
  await user.click(saveButton);
  await screen.findByText('Preferences saved. Your current request is unchanged.');
  expect(api).toHaveBeenLastCalledWith('/preferences/laptop', expect.objectContaining({ method: 'PUT', body: JSON.stringify({ expected_revision: 3, preferences: ['more_ram', 'more_storage'], confirmed: true }) }));
  expect(onApply).not.toHaveBeenCalled();
  expect(screen.getByText('Current soft preferences: Lower price')).toBeVisible();
  expect(saveButton).toBeDisabled();
});

test('deletion is explicit, uses expected_revision, and leaves current preferences alone', async () => {
  const onApply = vi.fn();
  render(<PreferencesPanel current={['lower_price']} onApply={onApply} />);
  const user = userEvent.setup();
  await screen.findByText('Saved preferences: More memory');
  await user.click(screen.getByRole('button', { name: 'Delete preferences' }));
  expect(api).toHaveBeenCalledTimes(1);
  const dialog = screen.getByRole('dialog');
  vi.mocked(api).mockResolvedValueOnce({ ...saved, revision: 4, preferences: [] });
  await user.click(within(dialog).getByRole('button', { name: 'Confirm deletion' }));
  expect(await screen.findByText('Saved preferences: Not set')).toBeVisible();
  expect(screen.getByText(/Revision 4/)).toBeVisible();
  expect(api).toHaveBeenLastCalledWith('/preferences/laptop?expected_revision=3', expect.objectContaining({ method: 'DELETE' }));
  expect(vi.mocked(api).mock.calls.at(-1)?.[1]?.body).toBeUndefined();
  expect(onApply).not.toHaveBeenCalled();
  expect(screen.getByText('Current soft preferences: Lower price')).toBeVisible();
});

test('save conflicts reload only stable state, preserve the draft, and require fresh explicit confirmation', async () => {
  const onApply = vi.fn();
  render(<PreferencesPanel current={['lower_price']} onApply={onApply} />);
  const user = userEvent.setup();
  await screen.findByText('Saved preferences: More memory');
  vi.mocked(api).mockRejectedValueOnce(new ApiError('revision conflict', 409)).mockResolvedValueOnce({ ...saved, revision: 4, preferences: ['more_storage'] });
  await user.click(screen.getByRole('checkbox', { name: 'Confirm saving this draft as preferences across sessions' }));
  await user.click(screen.getByRole('button', { name: 'Save preferences' }));
  expect(await screen.findByText(/Preference revision conflict/)).toBeVisible();
  expect(await screen.findByText('Saved preferences: More storage')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Save preferences' })).toBeDisabled();
  expect(onApply).not.toHaveBeenCalled();
  expect(vi.mocked(api).mock.calls.filter(([, options]) => options?.method === 'PUT')).toHaveLength(1);
  vi.mocked(api).mockResolvedValueOnce({ ...saved, revision: 5 });
  await user.click(screen.getByRole('checkbox', { name: 'Confirm saving this draft as preferences across sessions' }));
  await user.click(screen.getByRole('button', { name: 'Save preferences' }));
  await screen.findByText('Preferences saved. Your current request is unchanged.');
  expect(api).toHaveBeenLastCalledWith('/preferences/laptop', expect.objectContaining({ body: JSON.stringify({ expected_revision: 4, preferences: ['more_ram'], confirmed: true }) }));
});

test('delete conflicts do not retry automatically or clear current preferences', async () => {
  const onApply = vi.fn();
  render(<PreferencesPanel current={['lower_price']} onApply={onApply} />);
  const user = userEvent.setup();
  await screen.findByText('Saved preferences: More memory');
  vi.mocked(api).mockRejectedValueOnce(new ApiError('revision conflict', 409)).mockResolvedValueOnce({ ...saved, revision: 7, preferences: ['more_storage'] });
  await user.click(screen.getByRole('button', { name: 'Delete preferences' }));
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm deletion' }));
  expect(await screen.findByText('Saved preferences: More storage')).toBeVisible();
  expect(vi.mocked(api).mock.calls.filter(([, options]) => options?.method === 'DELETE')).toHaveLength(1);
  expect(screen.getByText('Current soft preferences: Lower price')).toBeVisible();
  expect(onApply).not.toHaveBeenCalled();
  vi.mocked(api).mockResolvedValueOnce({ ...saved, revision: 8, preferences: [] });
  await user.click(screen.getByRole('button', { name: 'Delete preferences' }));
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm deletion' }));
  await screen.findByText('Preferences deleted. Your current request is unchanged.');
  expect(api).toHaveBeenLastCalledWith('/preferences/laptop?expected_revision=7', expect.objectContaining({ method: 'DELETE' }));
});

test('unavailable preferences cannot be saved or applied, and pending reads abort on unmount', async () => {
  vi.mocked(api).mockRejectedValue(new ApiError('偏好服务不可用', 503));
  const view = render(<PreferencesPanel current={[]} onApply={vi.fn()} />);
  expect(await screen.findByText('偏好服务不可用')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Save preferences' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Apply saved preferences' })).toBeDisabled();
  const signal = vi.mocked(api).mock.calls[0][1]?.signal;
  view.unmount();
  await waitFor(() => expect(signal?.aborted).toBe(true));
});
