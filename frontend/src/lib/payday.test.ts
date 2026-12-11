import { describe, expect, it } from 'vitest';
import { nextExpectedPayday } from './payday';

describe('nextExpectedPayday', () => {
  it('uses the last day of a short month instead of rolling over', () => {
    expect(nextExpectedPayday(31, new Date(2026, 3, 10)).getDate()).toBe(30); // April
    expect(nextExpectedPayday(30, new Date(2027, 1, 5))).toEqual(new Date(2027, 1, 28)); // February
  });
  it('moves to next month once the day has passed', () => {
    expect(nextExpectedPayday(5, new Date(2026, 3, 10))).toEqual(new Date(2026, 4, 5));
    expect(nextExpectedPayday(31, new Date(2026, 0, 31))).toEqual(new Date(2026, 0, 31));
    expect(nextExpectedPayday(31, new Date(2026, 3, 30))).toEqual(new Date(2026, 3, 30));
  });
  it('rolls December into January of the next year', () => {
    expect(nextExpectedPayday(5, new Date(2026, 11, 20))).toEqual(new Date(2027, 0, 5));
  });
});
