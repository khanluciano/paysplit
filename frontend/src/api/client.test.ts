import { afterEach, describe, expect, it, vi } from 'vitest';
import { getKycStatus, setStoredAccessToken, startKycVerification } from './client';

function installLocalStorage(): void {
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('KYC API client', () => {
  it('starts a KYC session with the stored bearer token', async () => {
    installLocalStorage();
    setStoredAccessToken('test-access-token');
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          sessionId: 'session-123',
          verificationUrl: 'https://verify.didit.me/session/123',
          status: 'IN_PROGRESS',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    );
    vi.stubGlobal('fetch', fetchMock);

    const result = await startKycVerification();

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/kyc/start',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          Authorization: 'Bearer test-access-token',
        }),
      })
    );
    expect(result.sessionId).toBe('session-123');
    expect(result.status).toBe('IN_PROGRESS');
  });

  it('loads status with the stored bearer token', async () => {
    installLocalStorage();
    setStoredAccessToken('test-access-token');
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          status: 'APPROVED',
          tierLabel: 'Tier 2',
          idType: null,
          last4: null,
          reason: null,
          nextStep: 'Verification approved.',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    );
    vi.stubGlobal('fetch', fetchMock);

    const result = await getKycStatus();

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8000/api/v1/kyc/status',
      expect.objectContaining({
        headers: expect.objectContaining({
          Authorization: 'Bearer test-access-token',
        }),
      })
    );
    expect(result.status).toBe('APPROVED');
    expect(result.tierLabel).toBe('Tier 2');
  });

  it('rejects KYC requests when there is no stored access token', async () => {
    installLocalStorage();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(getKycStatus()).rejects.toMatchObject({
      status: 401,
      message: 'Please sign in again to continue.',
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
