import { afterEach, describe, expect, it, vi } from 'vitest';
import { changePasswordApi, pickEditableProfileFields, setStoredAccessToken, updateNotificationPrefsApi, updateProfileApi } from './client';

function installLocalStorage(): void {
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
}
const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });

afterEach(() => vi.unstubAllGlobals());

describe('profile API client', () => {
  it('sends only server-editable fields, dropping local-only KYC/display fields', () => {
    expect(
      pickEditableProfileFields({ firstName: 'Ada', kycStatus: 'VERIFIED', tierLabel: 'Tier 2', dvaAccountNumber: '1', phone: '0803', email: 'x@y.z' }),
    ).toEqual({ firstName: 'Ada', phone: '0803' });
    expect(pickEditableProfileFields({ kycLast4: '1234' })).toEqual({});
  });

  it('uses PATCH /me, PUT prefs and POST change-password with the bearer token', async () => {
    installLocalStorage();
    setStoredAccessToken('tok');
    const fetchMock = vi.fn().mockImplementation(async () => ok({}));
    vi.stubGlobal('fetch', fetchMock);
    await updateProfileApi({ phone: '0803' });
    await updateNotificationPrefsApi({} as never);
    await changePasswordApi({ currentPassword: 'a', newPassword: 'b'.repeat(12) });
    const calls = fetchMock.mock.calls.map(([url, init]) => [String(url).replace(/^.*\/api\/v1/, ''), init.method]);
    expect(calls).toEqual([['/me', 'PATCH'], ['/me/notifications/prefs', 'PUT'], ['/me/change-password', 'POST']]);
    expect(new Headers(fetchMock.mock.calls[0][1].headers).get('Authorization')).toBe('Bearer tok');
  });
});
