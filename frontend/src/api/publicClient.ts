const API_BASE_URL =
  ((import.meta as unknown as { env?: Record<string, string | undefined> }).env?.VITE_API_URL)?.replace(/\/$/, '') ||
  'http://localhost:8000/api/v1';

export interface StoreLink {
  url: string | null;
  available: boolean;
}

export interface LandingContent {
  headline: string;
  subheadline: string;
  features: { title: string; body: string }[];
  appStore: StoreLink;
  googlePlay: StoreLink;
}

export type WaitlistPlatform = 'ios' | 'android' | 'web';

/** Used when the API is unreachable so the page still renders. */
export const FALLBACK_LANDING: LandingContent = {
  headline: 'We automate salary partitions that ignite financial clarity.',
  subheadline: 'Route every salary into wallets and beneficiaries, automatically, with a record of every movement.',
  features: [
    { title: 'Rules that run themselves', body: 'Set fixed or percentage rules once. Every confirmed salary is split in priority order.' },
    { title: 'Wallets with real targets', body: 'Create purpose-based wallets, track progress, and move money back to your salary account when you need it.' },
    { title: 'Every kobo accounted for', body: 'A double-entry ledger means balances are derived from records that are never edited in place.' },
    { title: 'Verified before money moves', body: 'Identity and liveness checks gate transfers, enforced on the server, not just in the app.' },
  ],
  appStore: { url: null, available: false },
  googlePlay: { url: null, available: false },
};

export async function getLandingContent(): Promise<LandingContent> {
  const res = await fetch(`${API_BASE_URL}/public/landing`);
  if (!res.ok) throw new Error(`Request failed (${res.status})`);
  return (await res.json()) as LandingContent;
}

export async function joinWaitlist(email: string, platform: WaitlistPlatform): Promise<string> {
  const res = await fetch(`${API_BASE_URL}/public/waitlist`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, platform }),
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 429) throw new Error('Too many attempts. Please try again in a minute.');
  if (!res.ok) {
    const detail = Array.isArray(data?.detail) ? data.detail[0]?.msg : data?.detail;
    throw new Error(typeof detail === 'string' ? detail : 'Could not save your email. Please try again.');
  }
  return typeof data?.message === 'string' ? data.message : "Thanks! We'll email you when the app is ready.";
}
