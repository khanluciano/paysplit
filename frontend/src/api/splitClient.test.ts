import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  createRuleApi,
  getSplitHistoryApi,
  previewSplitApi,
  reorderRulesApi,
  runSplitApi,
  setStoredAccessToken,
  updateRuleApi,
} from './client';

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

describe('split rules + allocations API client', () => {
  it('needs a session and does not touch the network without one', async () => {
    installLocalStorage();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(runSplitApi()).rejects.toBeInstanceOf(ApiError);
    await expect(previewSplitApi()).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends rules with whole-number values and the right verbs', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockImplementation(async () => json({ id: 'r1' }));
    vi.stubGlobal('fetch', fetchMock);
    const body = { name: 'Rent', priority: 1, ruleType: 'PERCENT_OF_SALARY' as const, value: 20, destinationType: 'WALLET' as const, targetWalletId: 'w1', status: 'DRAFT' as const };
    await createRuleApi(body);
    await updateRuleApi('r1', { status: 'ACTIVE' });
    await reorderRulesApi(['b', 'a']);
    expect(fetchMock.mock.calls[0][1].method).toBe('POST');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual(body);
    expect(fetchMock.mock.calls[1][0]).toContain('/rules/r1');
    expect(fetchMock.mock.calls[1][1].method).toBe('PATCH');
    expect(fetchMock.mock.calls[2][0]).toContain('/rules/reorder');
    expect(fetchMock.mock.calls[2][1].method).toBe('PUT');
    expect(JSON.parse(fetchMock.mock.calls[2][1].body)).toEqual({ ruleIds: ['b', 'a'] });
  });

  it('gives every Run Now click its own Idempotency-Key', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockImplementation(async () => json({ result: 'executed', executionId: 'e', status: 'Successful' }));
    vi.stubGlobal('fetch', fetchMock);
    await runSplitApi();
    await runSplitApi();
    const k1 = fetchMock.mock.calls[0][1].headers['Idempotency-Key'];
    const k2 = fetchMock.mock.calls[1][1].headers['Idempotency-Key'];
    expect(fetchMock.mock.calls[0][0]).toContain('/allocations/run');
    expect(k1.length).toBeLessThanOrEqual(60);
    expect(k1).not.toBe(k2);
  });

  it('surfaces the server message when a rule is refused (e.g. one rule per destination)', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ detail: 'This destination already has a split rule. Edit that rule instead.' }, 409)));
    const err = (await createRuleApi({ name: 'x', priority: 1, ruleType: 'FIXED_KOBO', value: 100, destinationType: 'WALLET', targetWalletId: 'w', status: 'ACTIVE' }).then(() => null, (e: unknown) => e)) as ApiError;
    expect(err.status).toBe(409);
    expect(err.message).toContain('already has a split rule');
  });

  it('reads history with paging parameters', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(json({ items: [], total: 0, page: 2, pageSize: 5 }));
    vi.stubGlobal('fetch', fetchMock);
    await getSplitHistoryApi(2, 5);
    expect(fetchMock.mock.calls[0][0]).toContain('/allocations/history?page=2&pageSize=5');
  });
});
