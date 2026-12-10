import { SplitRule, Wallet } from '../types/paysplit';

export interface AllocatedItem {
  ruleId: string;
  ruleName: string;
  amountKobo: number;
  /** What the rule asked for; larger than amountKobo when the wallet's target capped it. */
  requestedKobo?: number;
  destinationType: SplitRule['destinationType'];
  targetWalletId?: string;
  beneficiaryId?: string;
}

export interface SkippedRule {
  ruleId: string;
  ruleName: string;
  requiredKobo: number;
  availableKobo: number;
  reason: 'INSUFFICIENT_BALANCE' | 'TARGET_REACHED';
}

export interface AllocationPlan {
  originalSalaryKobo: number;
  allocated: AllocatedItem[];
  skipped: SkippedRule[];
  totalAllocatedKobo: number;
  remainingKobo: number;
}

/**
 * Mirrors backend/app/services/allocation_engine.py:calculate_required_kobo
 * Uses integer math only (floor division for percentages).
 */
export function calculateRequiredKobo(originalSalaryKobo: number, rule: Pick<SplitRule, 'ruleType' | 'value'>): number {
  if (originalSalaryKobo < 0) {
    throw new Error('Salary amount cannot be negative');
  }
  if (rule.value < 0) {
    throw new Error('Rule value cannot be negative');
  }
  if (rule.ruleType === 'FIXED_KOBO') {
    return Math.trunc(rule.value);
  }
  if (rule.ruleType === 'PERCENT_OF_SALARY') {
    return Math.floor((Math.trunc(originalSalaryKobo) * Math.trunc(rule.value)) / 100);
  }
  throw new Error(`Unsupported rule type: ${String(rule.ruleType)}`);
}

/**
 * Pure allocation planner matching backend/app/services/allocation_engine.py:build_allocation_plan
 * - Sorts active rules by priority ascending (1 runs before 2)
 * - Calculates percentages off original salaryKobo
 * - Skips a rule if its full required amount exceeds remainingKobo
 * - A wallet with a target never takes more than the room left under it (the excess stays unallocated);
 *   a wallet already at its target is skipped as TARGET_REACHED
 */
export function buildAllocationPlan(salaryKobo: number, rules: SplitRule[], wallets: Pick<Wallet, 'id' | 'targetKobo' | 'balanceKobo'>[] = []): AllocationPlan {
  if (salaryKobo < 0) {
    throw new Error('Salary amount cannot be negative');
  }

  const orderedRules = [...rules]
    .filter((r) => r.status === 'ACTIVE')
    .sort((a, b) => a.priority - b.priority);

  let remainingKobo = Math.trunc(salaryKobo);
  const allocated: AllocatedItem[] = [];
  const skipped: SkippedRule[] = [];

  for (const rule of orderedRules) {
    const askedKobo = calculateRequiredKobo(salaryKobo, rule);
    const wallet = rule.destinationType === 'WALLET' ? wallets.find((w) => w.id === rule.targetWalletId) : undefined;
    const roomKobo = wallet && wallet.targetKobo && wallet.targetKobo > 0 ? Math.max(0, wallet.targetKobo - wallet.balanceKobo) : null;
    const requiredKobo = roomKobo === null ? askedKobo : Math.min(askedKobo, roomKobo);

    if (roomKobo !== null && requiredKobo === 0 && askedKobo > 0) {
      skipped.push({ ruleId: rule.id, ruleName: rule.name, requiredKobo: askedKobo, availableKobo: remainingKobo, reason: 'TARGET_REACHED' });
      continue;
    }

    if (requiredKobo > remainingKobo) {
      skipped.push({
        ruleId: rule.id,
        ruleName: rule.name,
        requiredKobo,
        availableKobo: remainingKobo,
        reason: 'INSUFFICIENT_BALANCE',
      });
      continue;
    }

    remainingKobo -= requiredKobo;
    allocated.push({
      ruleId: rule.id,
      ruleName: rule.name,
      amountKobo: requiredKobo,
      requestedKobo: askedKobo,
      destinationType: rule.destinationType,
      targetWalletId: rule.targetWalletId,
      beneficiaryId: rule.beneficiaryId,
    });
  }

  const totalAllocatedKobo = allocated.reduce((acc, item) => acc + item.amountKobo, 0);

  return {
    originalSalaryKobo: Math.trunc(salaryKobo),
    allocated,
    skipped,
    totalAllocatedKobo,
    remainingKobo,
  };
}
