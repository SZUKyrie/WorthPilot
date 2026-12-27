import { api, ApiError, getToken, setToken } from '../src/api';

test('execution reads retain the existing /api/v1 prefix and cancellation signal', async () => {
  const request = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ records: [] })));
  const controller = new AbortController();
  expect(await api('/runs/example/execution', { signal: controller.signal })).toEqual({ records: [] });
  expect(request).toHaveBeenCalledExactlyOnceWith('/api/v1/runs/example/execution', expect.objectContaining({ signal: controller.signal }));
  expect(request.mock.calls[0][1]?.method).toBeUndefined();
});

test.each([404, 409])('retains HTTP %i status so missing history and preference conflicts remain distinguishable', async status => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ detail: 'contract detail' }), { status }));
  const result = api('/preferences/laptop');
  await expect(result).rejects.toBeInstanceOf(ApiError);
  await expect(result).rejects.toMatchObject({ status, message: 'contract detail' });
});

test('preference deletion sends its revision in the query, without inventing a request body', async () => {
  const saved = { category: 'laptop', revision: 5, preferences: [], updated_at: null };
  const request = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify(saved)));
  expect(await api('/preferences/laptop?expected_revision=4', { method: 'DELETE' })).toEqual(saved);
  expect(request).toHaveBeenCalledExactlyOnceWith('/api/v1/preferences/laptop?expected_revision=4', expect.objectContaining({ method: 'DELETE' }));
  expect(request.mock.calls[0][1]?.body).toBeUndefined();
});

test('structured validation errors use an English fallback', async () => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ detail: [{ type: 'missing' }] }), { status: 422 }));
  await expect(api('/sessions')).rejects.toMatchObject({ status: 422, message: 'Request failed. Check your input and try again.' });
});

test('device token is attached as a bearer header only when stored', async () => {
  window.localStorage.clear();
  const request = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({ ok: true })));
  await api('/auth/me');
  expect((request.mock.calls[0][1]?.headers as Record<string, string>)?.Authorization).toBeUndefined();
  setToken('stored-token');
  await api('/auth/me');
  expect((request.mock.calls[1][1]?.headers as Record<string, string>).Authorization).toBe('Bearer stored-token');
  setToken(null);
  expect(getToken()).toBeNull();
});

test('auth errors prefer the human-readable message over the error code', async () => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(JSON.stringify({ detail: 'invalid_credentials', message: 'Email or password is incorrect' }), { status: 401 }));
  await expect(api('/auth/login')).rejects.toMatchObject({ status: 401, message: 'Email or password is incorrect' });
});
