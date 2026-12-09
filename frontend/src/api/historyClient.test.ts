import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, downloadReceiptApi, downloadStatementApi, getCashFlowApi, listTransactionsApi, setStoredAccessToken, setUnauthorizedHandler } from './client';
import { pageWindow } from '../lib/mapTransaction';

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

describe('history / receipts / statements client', () => {
  it('sends only the filters that were set, URL-encoded', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(json({ items: [], total: 0, page: 1, pageSize: 8 }));
    vi.stubGlobal('fetch', fetchMock);
    await listTransactionsApi({ kind: 'WALLET_SPLIT,WALLET_TO_SALARY', q: '50% off & more', page: 2, pageSize: 8, status: undefined, from: '' });
    const url = fetchMock.mock.calls[0][0] as string;
    expect(url).toContain('/transactions?');
    expect(url).toContain('kind=WALLET_SPLIT%2CWALLET_TO_SALARY');
    expect(url).toContain('q=50%25+off+%26+more');
    expect(url).toContain('page=2');
    expect(url).not.toContain('status=');
    expect(url).not.toContain('from=');
  });

  it('downloads a receipt as a file using the server-provided file name and the login token', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(
      new Response('%PDF-1.4 fake', { status: 200, headers: { 'Content-Type': 'application/pdf', 'Content-Disposition': 'attachment; filename="receipt-abc.pdf"' } }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const { blob, filename } = await downloadReceiptApi('tx-1');
    expect(filename).toBe('receipt-abc.pdf');
    expect(await blob.text()).toContain('%PDF');
    expect(fetchMock.mock.calls[0][0]).toContain('/transactions/tx-1/receipt.pdf');
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Bearer tok');
  });

  it('asks for the statement in the chosen format and period', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(new Response('x', { status: 200, headers: { 'Content-Disposition': 'attachment; filename="s.csv"' } }));
    vi.stubGlobal('fetch', fetchMock);
    await downloadStatementApi('pdf', '2026-12-01', '2026-12-31');
    expect(fetchMock.mock.calls[0][0]).toContain('/statements/export?format=pdf&from=2026-12-01&to=2026-12-31');
  });

  it('shows the server message for a refused download (e.g. no receipt for a pending payout)', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'A receipt is only available for successful transactions' }, 409)));
    const err = (await downloadReceiptApi('t').then(() => null, (e: unknown) => e)) as ApiError;
    expect(err.status).toBe(409);
    expect(err.message).toContain('only available for successful');
  });

  it('a rejected token on a download ends the session like any other call', async () => {
    installLocalStorage();
    setStoredAccessToken('stale');
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'expired' }, 401)));
    await expect(downloadStatementApi('csv')).rejects.toMatchObject({ status: 401 });
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it('needs a session and does not call the network without one', async () => {
    installLocalStorage();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(downloadReceiptApi('t')).rejects.toBeInstanceOf(ApiError);
    await expect(getCashFlowApi('6M')).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('pageWindow', () => {
  it('never renders more than 7 page buttons and keeps the current page visible', () => {
    expect(pageWindow(1, 3)).toEqual([1, 2, 3]);
    expect(pageWindow(1, 100)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(pageWindow(50, 100)).toEqual([47, 48, 49, 50, 51, 52, 53]);
    expect(pageWindow(100, 100)).toEqual([94, 95, 96, 97, 98, 99, 100]);
  });
});
