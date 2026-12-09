import { afterEach, describe, expect, it, vi } from 'vitest';
import { closeAccountApi, exportMyDataApi, forgotPasswordApi, resetPasswordApi, setStoredAccessToken } from './client';
import { adminForgotPassword, adminResetPassword, createAdminPayIn, getReconciliation, setAdminToken } from '../admin/adminClient';

function installLocalStorage(): void {
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
}
const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
const route = (call: unknown[]) => [String(call[0]).replace(/^.*\/api\/v1/, ''), (call[1] as RequestInit).method];

afterEach(() => vi.unstubAllGlobals());

describe('password reset, export and closure (customer)', () => {
  it('forgot/reset are public calls that send no Authorization header', async () => {
    installLocalStorage();
    setStoredAccessToken('should-not-be-sent');
    const fetchMock = vi.fn().mockImplementation(async () => ok({ message: 'ok' }));
    vi.stubGlobal('fetch', fetchMock);
    await forgotPasswordApi('a@example.com');
    await resetPasswordApi({ email: 'a@example.com', code: '123456', newPassword: 'x'.repeat(12), confirmPassword: 'x'.repeat(12) });
    expect(fetchMock.mock.calls.map(route)).toEqual([['/auth/forgot-password', 'POST'], ['/auth/reset-password', 'POST']]);
    for (const call of fetchMock.mock.calls) expect(new Headers((call[1] as RequestInit).headers).get('Authorization')).toBeNull();
  });

  it('close-account and export use the bearer token; export returns the file name from the server', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(ok({ message: 'closed' }))
      .mockResolvedValueOnce(new Response('{}', { status: 200, headers: { 'Content-Disposition': 'attachment; filename="paysplit-data-export.json"' } }));
    vi.stubGlobal('fetch', fetchMock);
    await closeAccountApi('pw');
    const file = await exportMyDataApi();
    expect(fetchMock.mock.calls.map((c) => String(c[0]).replace(/^.*\/api\/v1/, ''))).toEqual(['/me/close', '/me/export']);
    expect(new Headers((fetchMock.mock.calls[0][1] as RequestInit).headers).get('Authorization')).toBe('Bearer tok');
    expect(file.filename).toBe('paysplit-data-export.json');
  });
});

describe('admin pay-in, reconciliation and reset', () => {
  it('sends the Idempotency-Key and the admin token on a pay-in', async () => {
    installLocalStorage();
    setAdminToken('admin-jwt');
    const fetchMock = vi.fn().mockImplementation(async () => ok({ id: 'r1' }));
    vi.stubGlobal('fetch', fetchMock);
    await createAdminPayIn('u1', 50_000, 'key-123');
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    const headers = new Headers(init.headers);
    expect(route(fetchMock.mock.calls[0])).toEqual(['/admin/pay-ins', 'POST']);
    expect(headers.get('Idempotency-Key')).toBe('key-123');
    expect(headers.get('Authorization')).toBe('Bearer admin-jwt');
    expect(JSON.parse(String(init.body))).toEqual({ userId: 'u1', amountKobo: 50_000 });
  });

  it('admin forgot/reset are unauthenticated; reconciliation passes the provider flag', async () => {
    installLocalStorage();
    setAdminToken('admin-jwt');
    const fetchMock = vi.fn().mockImplementation(async () => ok({ message: 'ok' }));
    vi.stubGlobal('fetch', fetchMock);
    await adminForgotPassword('admin@example.com');
    await adminResetPassword({ email: 'admin@example.com', code: '123456', newPassword: 'x'.repeat(12), confirmPassword: 'x'.repeat(12) });
    await getReconciliation(false);
    expect(fetchMock.mock.calls.map((c) => String(c[0]).replace(/^.*\/api\/v1/, ''))).toEqual([
      '/admin/forgot-password', '/admin/reset-password', '/admin/reconciliation?provider_check=false',
    ]);
    expect(new Headers((fetchMock.mock.calls[0][1] as RequestInit).headers).get('Authorization')).toBeNull();
    expect(new Headers((fetchMock.mock.calls[2][1] as RequestInit).headers).get('Authorization')).toBe('Bearer admin-jwt');
  });
});

import { getStoredAccessToken, loginUser, MfaRequiredError, verifyMfaLogin } from './client';

describe('two-step sign-in', () => {
  it('login with MFA throws a challenge and stores no token; verify then stores it', async () => {
    installLocalStorage();
    const user = { id: '1', full_name: 'Ada', email: 'a@b.c', is_email_verified: true };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(ok({ mfaRequired: true, challengeId: 'c1' }))
      .mockResolvedValueOnce(ok({ accessToken: 'jwt', user }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(loginUser({ email: 'a@b.c', password: 'x' })).rejects.toMatchObject({ challengeId: 'c1' });
    expect(getStoredAccessToken()).toBeNull();
  });

  it('verifyMfaLogin posts the challenge and keeps the session token', async () => {
    installLocalStorage();
    const fetchMock = vi.fn().mockResolvedValue(ok({ accessToken: 'jwt', user: { id: '1', full_name: 'A', email: 'a@b.c', is_email_verified: true } }));
    vi.stubGlobal('fetch', fetchMock);
    await verifyMfaLogin({ challengeId: 'c1', code: '123456' });
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/auth\/mfa\/verify$/);
    expect(getStoredAccessToken()).toBe('jwt');
    expect(new MfaRequiredError('x').challengeId).toBe('x');
  });
});
