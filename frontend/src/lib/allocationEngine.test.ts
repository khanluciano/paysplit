import { describe, expect, it } from 'vitest';
import { SplitRule } from '../types/paysplit';
import { buildAllocationPlan, calculateRequiredKobo } from './allocationEngine';

function makeRule(overrides: Partial<SplitRule> & Pick<SplitRule, 'id' | 'name' | 'priority' | 'ruleType' | 'value'>): SplitRule {
  return {
    destinationType: 'WALLET',
    status: 'ACTIVE',
    allocatedThisMonthKobo: 0,
    createdAt: '2025-11-21T12:00:00Z',
    updatedAt: '2025-11-21T12:00:00Z',
    ...overrides,
  };
}

describe('allocationEngine (parity with backend allocation_engine.py)', () => {
  it('orders active rules by priority ascending and calculates percentages off original salary', () => {
    const salaryKobo = 10_000_000; // ₦100,000
    const rules: SplitRule[] = [
      makeRule({
        id: 'r2',
        name: 'Rent',
        priority: 2,
        ruleType: 'PERCENT_OF_SALARY',
        value: 50,
        destinationType: 'BENEFICIARY',
        beneficiaryId: 'ben_1',
      }),
      makeRule({
        id: 'r1',
        name: 'Savings',
        priority: 1,
        ruleType: 'PERCENT_OF_SALARY',
        value: 20,
        targetWalletId: 'wal_1',
      }),
    ];

    const plan = buildAllocationPlan(salaryKobo, rules);

    expect(plan.allocated.map((i) => i.ruleId)).toEqual(['r1', 'r2']);
    expect(plan.allocated[0].amountKobo).toBe(2_000_000);
    expect(plan.allocated[1].amountKobo).toBe(5_000_000);
    expect(plan.totalAllocatedKobo).toBe(7_000_000);
    expect(plan.remainingKobo).toBe(3_000_000);
    expect(plan.skipped).toEqual([]);
  });

  it('skips rules whose full required amount exceeds remaining kobo without stopping subsequent smaller rules', () => {
    const salaryKobo = 5_000_000; // ₦50,000
    const rules: SplitRule[] = [
      makeRule({
        id: 'r1',
        name: 'Mom Allowance',
        priority: 1,
        ruleType: 'FIXED_KOBO',
        value: 3_500_000,
      }),
      makeRule({
        id: 'r2',
        name: 'Big Bill',
        priority: 2,
        ruleType: 'FIXED_KOBO',
        value: 2_000_000,
      }),
      makeRule({
        id: 'r3',
        name: 'Small Savings',
        priority: 3,
        ruleType: 'FIXED_KOBO',
        value: 1_000_000,
      }),
    ];

    const plan = buildAllocationPlan(salaryKobo, rules);

    expect(plan.allocated.map((i) => i.ruleId)).toEqual(['r1', 'r3']);
    expect(plan.skipped).toHaveLength(1);
    expect(plan.skipped[0]).toEqual({
      ruleId: 'r2',
      ruleName: 'Big Bill',
      requiredKobo: 2_000_000,
      availableKobo: 1_500_000,
      reason: 'INSUFFICIENT_BALANCE',
    });
    expect(plan.totalAllocatedKobo).toBe(4_500_000);
    expect(plan.remainingKobo).toBe(500_000);
  });

  it('uses integer floor division for percentage calculations', () => {
    expect(
      calculateRequiredKobo(333_333, { ruleType: 'PERCENT_OF_SALARY', value: 15 })
    ).toBe(49_999);
  });

  it('ignores paused rules and does not mutate input array', () => {
    const rules: SplitRule[] = [
      makeRule({ id: 'r2', name: 'Paused', priority: 1, ruleType: 'FIXED_KOBO', value: 100_000, status: 'PAUSED' }),
      makeRule({ id: 'r1', name: 'Active', priority: 2, ruleType: 'FIXED_KOBO', value: 200_000, status: 'ACTIVE' }),
    ];
    const snapshot = [...rules];

    const plan = buildAllocationPlan(500_000, rules);

    expect(rules).toEqual(snapshot);
    expect(plan.allocated.map((a) => a.ruleId)).toEqual(['r1']);
    expect(plan.remainingKobo).toBe(300_000);
  });

  it('throws on negative salary or rule value', () => {
    expect(() => buildAllocationPlan(-1, [])).toThrow();
    expect(() =>
      calculateRequiredKobo(100_000, { ruleType: 'FIXED_KOBO', value: -10 })
    ).toThrow();
  });
});

describe('wallet target cap', () => {
  const rule = (id: string, priority: number, value: number, walletId: string) =>
    ({ id, name: id, priority, ruleType: 'FIXED_KOBO', value, destinationType: 'WALLET', targetWalletId: walletId, status: 'ACTIVE' }) as never;

  it('caps at the room under the target and leaves the excess unallocated', () => {
    const plan = buildAllocationPlan(500_000, [rule('r', 1, 110_000, 'w')], [{ id: 'w', targetKobo: 100_000, balanceKobo: 0 }]);
    expect(plan.allocated[0]).toMatchObject({ amountKobo: 100_000, requestedKobo: 110_000 });
    expect(plan.remainingKobo).toBe(400_000);
  });

  it('skips a wallet already at its target and ignores wallets without one', () => {
    const full = buildAllocationPlan(500_000, [rule('r', 1, 50_000, 'w')], [{ id: 'w', targetKobo: 100_000, balanceKobo: 100_000 }]);
    expect(full.skipped[0].reason).toBe('TARGET_REACHED');
    expect(full.allocated).toEqual([]);
    const none = buildAllocationPlan(500_000, [rule('r', 1, 110_000, 'w')], [{ id: 'w', targetKobo: null, balanceKobo: 0 }]);
    expect(none.allocated[0].amountKobo).toBe(110_000);
  });
});
