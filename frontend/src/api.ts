const TOKEN_KEY = 'worthpilot.auth.token';

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
    this.name = 'ApiError';
  }
}

export function getToken(): string | null {
  try { return window.localStorage.getItem(TOKEN_KEY); } catch { return null; }
}

export function setToken(token: string | null): void {
  try {
    if (token) window.localStorage.setItem(TOKEN_KEY, token);
    else window.localStorage.removeItem(TOKEN_KEY);
  } catch { /* Storage may be unavailable in private browsing; the session stays anonymous. */ }
}

function errorText(body: unknown, status: number): string {
  if (body && typeof body === 'object') {
    const record = body as { detail?: unknown; message?: unknown };
    if (typeof record.message === 'string' && record.message) return record.message;
    if (typeof record.detail === 'string' && record.detail) return record.detail;
  }
  return status === 0 ? 'Connection failed.' : 'Request failed. Check your input and try again.';
}

export async function api<Result>(path: string, options?: RequestInit): Promise<Result> {
  const token = getToken();
  const response = await fetch(`/api/v1${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...options?.headers,
    },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `HTTP ${response.status}` }));
    throw new ApiError(errorText(body, response.status), response.status);
  }
  return response.status === 204 ? undefined as Result : response.json();
}
