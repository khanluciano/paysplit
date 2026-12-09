import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api/client';
import { adminLogin, clearAdminToken, getAdminStats, getAdminToken, listAdminUsers } from './adminClient';

function installLocalStorage(): Map<string, string> {
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
  return values;
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

afterEach(() => vi.unstubAllGlobals());

describe('admin API client', () => {
  it('stores the admin token under its own key, not the customer key', async () => {
    const store = installLocalStorage();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ accessToken: 'admin-jwt' })));
    await adminLogin('admin@example.com', 'a-long-password');
    expect(store.get('paysplit_admin_token')).toBe('admin-jwt');
    expect(store.has('paysplit_access_token')).toBe(false);
    expect(getAdminToken()).toBe('admin-jwt');
    clearAdminToken();
    expect(getAdminToken()).toBeNull();
  });

  it('refuses authenticated calls without a token and never hits the network', async () => {
    installLocalStorage();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(getAdminStats()).rejects.toMatchObject({ status: 401 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends the bearer token and only non-empty query params', async () => {
    const store = installLocalStorage();
    store.set('paysplit_admin_token', 'tok');
    const fetchMock = vi.fn().mockResolvedValue(json({ items: [], total: 0, page: 1, pageSize: 20 }));
    vi.stubGlobal('fetch', fetchMock);
    await listAdminUsers({ search: 'ada', kyc: '', page: 2 });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toContain('/admin/users?search=ada&page=2');
    expect(url).not.toContain('kyc=');
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok');
  });

  it('surfaces the server error detail as an ApiError', async () => {
    installLocalStorage();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'Invalid admin credentials' }, 401)));
    const err = await adminLogin('x@example.com', 'bad').catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe('Invalid admin credentials');
  });
});
