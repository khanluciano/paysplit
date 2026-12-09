import { describe, expect, it } from 'vitest';
import {
  formatKobo,
  formatOrdinalDay,
  koboToNairaString,
  maskAccountNumber,
  nairaToKobo,
} from './money';

describe('money helpers', () => {
  it('converts naira inputs to exact integer kobo without float drift', () => {
    expect(nairaToKobo('850000')).toBe(85_000_000);
    expect(nairaToKobo('₦1,500.50')).toBe(150_050);
    expect(nairaToKobo('0.01')).toBe(1);
    expect(nairaToKobo(19.99)).toBe(1_999);
    expect(nairaToKobo('')).toBe(0);
  });

  it('formats integer kobo with Naira symbol and optional signs', () => {
    expect(formatKobo(85_000_000)).toBe('₦850,000');
    expect(formatKobo(150_050)).toBe('₦1,500.50');
    expect(formatKobo(-500_000)).toBe('-₦5,000');
    expect(formatKobo(500_000, { showPlus: true })).toBe('+₦5,000');
    expect(formatKobo(500_000, { showZeroDecimals: true })).toBe('₦5,000.00');
  });

  it('converts kobo to naira display strings', () => {
    expect(koboToNairaString(250_000)).toBe('2,500');
    expect(koboToNairaString(250_005)).toBe('2,500.05');
  });

  it('masks account numbers keeping last 4 digits', () => {
    expect(maskAccountNumber('0123454857')).toBe('*****4857');
    expect(maskAccountNumber('1234')).toBe('1234');
  });

  it('formats ordinal days 1-31 accurately', () => {
    expect(formatOrdinalDay(1)).toBe('1st');
    expect(formatOrdinalDay(2)).toBe('2nd');
    expect(formatOrdinalDay(3)).toBe('3rd');
    expect(formatOrdinalDay(11)).toBe('11th');
    expect(formatOrdinalDay(12)).toBe('12th');
    expect(formatOrdinalDay(13)).toBe('13th');
    expect(formatOrdinalDay(21)).toBe('21st');
    expect(formatOrdinalDay(22)).toBe('22nd');
    expect(formatOrdinalDay(23)).toBe('23rd');
    expect(formatOrdinalDay(25)).toBe('25th');
    expect(formatOrdinalDay(31)).toBe('31st');
  });
});
