import { afterEach, describe, expect, it, vi } from 'vitest';
import { getBanks, getKycStatus, setStoredAccessToken, setUnauthorizedHandler } from './client';

function installLocalStorage(): void {
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => values.get(k) ?? null,
    setItem: (k: string, v: string) => values.set(k, v),
    removeItem: (k: string) => values.delete(k),
  });
}
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

afterEach(() => {
  setUnauthorizedHandler(null);
  vi.unstubAllGlobals();
});

describe('expired / revoked login handling', () => {
  it('ends the session when the server rejects a token we really had', async () => {
    installLocalStorage();
    setStoredAccessToken('stale-token');
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'Invalid or expired access token' }, 401)));
    await expect(getKycStatus()).rejects.toMatchObject({ status: 401 });   // the caller still sees the error
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it('does NOT sign anyone out when there was no token at all (the local demo)', async () => {
    installLocalStorage();
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(getBanks()).rejects.toMatchObject({ status: 401 });
    expect(handler).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('ignores other errors: 403, 404, 409, 500', async () => {
    installLocalStorage();
    setStoredAccessToken('good-token');
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    for (const status of [403, 404, 409, 500]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'nope' }, status)));
      await expect(getKycStatus()).rejects.toMatchObject({ status });
    }
    expect(handler).not.toHaveBeenCalled();
  });

  it('does not act on a stale 401 if the user already signed in again with a new token', async () => {
    installLocalStorage();
    setStoredAccessToken('old-token');
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => {
      setStoredAccessToken('new-token');                                    // a fresh login lands while the request is in flight
      return json({ detail: 'expired' }, 401);
    }));
    await expect(getKycStatus()).rejects.toMatchObject({ status: 401 });
    expect(handler).not.toHaveBeenCalled();
  });

  it('is safe when no handler is registered', async () => {
    installLocalStorage();
    setStoredAccessToken('stale-token');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'expired' }, 401)));
    await expect(getKycStatus()).rejects.toMatchObject({ status: 401 });
  });
});
