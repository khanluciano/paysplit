import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, createBeneficiaryApi, deleteBeneficiaryApi, getBanks, resolveBankAccount, setStoredAccessToken } from './client';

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

describe('beneficiary API client', () => {
  it('refuses to call the network without a session', async () => {
    installLocalStorage();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(getBanks()).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('url-encodes the account lookup and returns the resolved name', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(json({ accountName: 'ADA OBI' }));
    vi.stubGlobal('fetch', fetchMock);
    expect(await resolveBankAccount('0123456789', '057')).toBe('ADA OBI');
    expect(fetchMock.mock.calls[0][0]).toContain('/banks/resolve?accountNumber=0123456789&bankCode=057');
  });

  it('sends the beneficiary body and surfaces server errors', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockResolvedValueOnce(json({ id: 'b1' }, 201)).mockResolvedValueOnce(json({ detail: 'This beneficiary is already saved' }, 409));
    vi.stubGlobal('fetch', fetchMock);
    const input = { name: 'Funke', category: 'Family', bankName: 'Zenith', bankCode: '057', accountNumber: '0123454857' };
    await createBeneficiaryApi(input);
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual(input);
    const err = (await createBeneficiaryApi(input).then(() => null, (e: unknown) => e)) as ApiError;
    expect(err.status).toBe(409);
    expect(err.message).toContain('already saved');
  });

  it('handles an empty 204 on delete', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(deleteBeneficiaryApi('b1')).resolves.toBeDefined();
  });
});
