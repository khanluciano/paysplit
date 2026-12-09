import { describe, expect, it } from 'vitest';
import { passwordsMatch } from './authValidation';

describe('password confirmation', () => {
  it('accepts matching passwords', () => {
    expect(passwordsMatch('safe-passphrase', 'safe-passphrase')).toBe(true);
  });

  it('rejects passwords that differ', () => {
    expect(passwordsMatch('safe-passphrase', 'safe-passphrase-2')).toBe(false);
  });
});
