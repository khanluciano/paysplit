from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import List


class RuleType(str, Enum):
    FIXED_KOBO = "FIXED_KOBO"
    PERCENT_OF_SALARY = "PERCENT_OF_SALARY"


@dataclass(frozen=True)
class SplitRule:
    id: str
    name: str
    priority: int
    rule_type: RuleType
    value: int  # Fixed kobo amount OR percentage (e.g. 20 for 20%)
    target_account_id: str | None = None
    beneficiary_ref: str | None = None
    created_at: datetime | None = None  # tie-breaker for equal priorities (FR-15)
    cap_kobo: int | None = None  # most this rule may take (room left under a wallet's target); None = no cap


@dataclass(frozen=True)
class AllocatedItem:
    rule_id: str
    rule_name: str
    amount_kobo: int
    target_account_id: str | None
    beneficiary_ref: str | None
    requested_kobo: int | None = None  # what the rule asked for; differs from amount_kobo when capped


@dataclass(frozen=True)
class SkippedRule:
    rule_id: str
    rule_name: str
    required_kobo: int
    available_kobo: int
    reason: str


@dataclass(frozen=True)
class AllocationPlan:
    original_salary_kobo: int
    allocated: List[AllocatedItem]
    skipped: List[SkippedRule]
    remaining_kobo: int

    @property
    def total_allocated_kobo(self) -> int:
        return sum(item.amount_kobo for item in self.allocated)


def execution_order_key(rule: SplitRule) -> tuple[int, float, str]:
    """Priority 1 first; equal priorities run earlier-created first; id makes the order fully deterministic."""
    created = rule.created_at.timestamp() if rule.created_at is not None else 0.0
    return (rule.priority, created, rule.id)


def calculate_required_kobo(original_salary_kobo: int, rule: SplitRule) -> int:
    if original_salary_kobo < 0:
        raise ValueError("Salary amount cannot be negative")
    if rule.value < 0:
        raise ValueError("Rule value cannot be negative")

    if rule.rule_type == RuleType.FIXED_KOBO:
        return rule.value
    if rule.rule_type == RuleType.PERCENT_OF_SALARY:
        # Integer floor division of percentage against the original salary
        return (original_salary_kobo * rule.value) // 100
    raise ValueError(f"Unsupported rule type: {rule.rule_type}")


def build_allocation_plan(salary_kobo: int, rules: List[SplitRule]) -> AllocationPlan:
    """
    Pure function:
    - Sorts rules by (priority, created_at, id): 1 runs before 2; equal priorities run earlier-created first
    - Calculates percentages off original salary_kobo
    - Skips a rule if its full required amount exceeds remaining_kobo
    - A rule with cap_kobo never takes more than the cap (the excess simply stays unallocated);
      a rule whose cap is 0 is skipped as TARGET_REACHED
    """
    if salary_kobo < 0:
        raise ValueError("Salary amount cannot be negative")

    ordered_rules = sorted(rules, key=execution_order_key)
    remaining_kobo = salary_kobo
    allocated: List[AllocatedItem] = []
    skipped: List[SkippedRule] = []

    for rule in ordered_rules:
        asked_kobo = calculate_required_kobo(salary_kobo, rule)
        required_kobo = asked_kobo if rule.cap_kobo is None else min(asked_kobo, max(0, rule.cap_kobo))

        if rule.cap_kobo is not None and required_kobo == 0 and asked_kobo > 0:
            # The destination is already full: nothing to send, and nothing is reserved for it.
            skipped.append(SkippedRule(rule.id, rule.name, asked_kobo, remaining_kobo, "TARGET_REACHED"))
            continue

        if required_kobo > remaining_kobo:
            skipped.append(
                SkippedRule(
                    rule_id=rule.id,
                    rule_name=rule.name,
                    required_kobo=required_kobo,
                    available_kobo=remaining_kobo,
                    reason="INSUFFICIENT_BALANCE",
                )
            )
            continue

        remaining_kobo -= required_kobo
        allocated.append(
            AllocatedItem(
                rule_id=rule.id,
                rule_name=rule.name,
                amount_kobo=required_kobo,
                target_account_id=rule.target_account_id,
                beneficiary_ref=rule.beneficiary_ref,
                requested_kobo=asked_kobo,
            )
        )

    return AllocationPlan(
        original_salary_kobo=salary_kobo,
        allocated=allocated,
        skipped=skipped,
        remaining_kobo=remaining_kobo,
    )
    