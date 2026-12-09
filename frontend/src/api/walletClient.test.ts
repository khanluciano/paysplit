import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, createWalletApi, deleteWalletApi, moveWalletToSalaryApi, setStoredAccessToken } from './client';

function installLocalStorage(): void {
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
}
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

afterEach(() => vi.unstubAllGlobals());

describe('wallet API client', () => {
  it('requires a signed-in session and does not call the network without one', async () => {
    installLocalStorage();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(createWalletApi({ name: 'Rent', category: 'Rent', targetKobo: null, color: 'blue' })).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends a fresh Idempotency-Key and integer kobo when moving funds', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockImplementation(async () => json({ transactionId: 't', reference: 'r', amountKobo: 5000, wallet: {}, salaryBalanceKobo: 5000 }));
    vi.stubGlobal('fetch', fetchMock);
    await moveWalletToSalaryApi('w1', 5000);
    await moveWalletToSalaryApi('w1', 5000);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toContain('/wallets/w1/move-to-salary');
    expect(JSON.parse(init.body)).toEqual({ amountKobo: 5000 });
    const k1 = fetchMock.mock.calls[0][1].headers['Idempotency-Key'];
    const k2 = fetchMock.mock.calls[1][1].headers['Idempotency-Key'];
    expect(k1).toBeTruthy();
    expect(k1.length).toBeLessThanOrEqual(60);
    expect(k1).not.toBe(k2);
  });

  it('surfaces the backend conflict message when deleting a funded wallet', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: "Move this wallet's balance back first" }, 409)));
    const err = (await deleteWalletApi('w1').then(() => null, (e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(409);
    expect(err.message).toContain('balance');
  });
});
