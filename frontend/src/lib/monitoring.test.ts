import { describe, expect, it } from 'vitest';
import { initMonitoring, scrubEvent } from './monitoring';

describe('monitoring', () => {
  it('stays off without a DSN', () => {
    expect(initMonitoring('')).toBe(false);
  });

  it('removes headers, bodies, cookies, query strings and user data from reports', () => {
    const event = scrubEvent({ request: { headers: { Authorization: 'x' }, data: { password: 'p' }, cookies: {}, query_string: 'code=1' }, user: { email: 'a@b.c' } });
    expect(event).toEqual({ request: {} });
  });
});
