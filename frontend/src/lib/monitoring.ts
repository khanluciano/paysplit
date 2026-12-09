import * as Sentry from '@sentry/react';

type Env = Record<string, string | undefined>;
const env = (import.meta as unknown as { env?: Env }).env ?? {};

/** Strip anything that could carry secrets or PII before an error report leaves the browser. */
export function scrubEvent<T extends { request?: { headers?: unknown; data?: unknown; cookies?: unknown; query_string?: unknown }; user?: unknown }>(event: T): T {
  if (event.request) {
    delete event.request.headers;
    delete event.request.data;
    delete event.request.cookies;
    delete event.request.query_string;
  }
  delete event.user;
  return event;
}

/** Error tracking, only when VITE_SENTRY_DSN is set. Returns whether it started. */
export function initMonitoring(dsn: string | undefined = env.VITE_SENTRY_DSN): boolean {
  if (!dsn) return false;
  Sentry.init({
    dsn,
    environment: env.MODE ?? 'production',
    tracesSampleRate: 0,
    beforeSend: (event) => scrubEvent(event),
  });
  return true;
}
