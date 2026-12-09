import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, provisionDvaApi, setStoredAccessToken, simulatePayInApi } from './client';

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

afterEach(() => vi.unstubAllGlobals());

describe('pay-in API client', () => {
  it('needs a session and never touches the network without one', async () => {
    installLocalStorage();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(simulatePayInApi(1000)).rejects.toBeInstanceOf(ApiError);
    await expect(provisionDvaApi()).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends whole kobo with a fresh Idempotency-Key for every click', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockImplementation(async () => json({ transactionId: 't', reference: 'r', amountKobo: 85000000, salaryBalanceKobo: 85000000, source: 'SANDBOX', duplicate: false }));
    vi.stubGlobal('fetch', fetchMock);
    await simulatePayInApi(85_000_000);
    await simulatePayInApi(85_000_000);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toContain('/pay-in/simulate');
    expect(JSON.parse(init.body)).toEqual({ amountKobo: 85_000_000 });
    const k1 = fetchMock.mock.calls[0][1].headers['Idempotency-Key'];
    const k2 = fetchMock.mock.calls[1][1].headers['Idempotency-Key'];
    expect(k1.length).toBeLessThanOrEqual(60);
    expect(k1).not.toBe(k2);
  });

  it('surfaces the server message (e.g. KYC required) as an ApiError', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'KYC verification required' }, 403)));
    const err = (await simulatePayInApi(1000).then(() => null, (e: unknown) => e)) as ApiError;
    expect(err.status).toBe(403);
    expect(err.message).toContain('KYC');
  });

  it('posts to /me/dva to create the salary account', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(json({ status: 'ACTIVE', dvaStatus: 'ACTIVE', accountNumber: '123', accountName: 'A', bankName: 'B', missing: [], detail: null }));
    vi.stubGlobal('fetch', fetchMock);
    expect((await provisionDvaApi()).dvaStatus).toBe('ACTIVE');
    expect(fetchMock.mock.calls[0][0]).toContain('/me/dva');
    expect(fetchMock.mock.calls[0][1].method).toBe('POST');
  });
});
