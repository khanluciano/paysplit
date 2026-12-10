import pytest

from app.services.allocation_engine import (
    RuleType,
    SplitRule,
    build_allocation_plan,
    calculate_required_kobo,
)


def test_priority_order_and_percentage_of_original_salary():
    # Salary = ₦100,000 -> 10,000,000 kobo
    salary_kobo = 10_000_000
    rules = [
        SplitRule(
            id="r2",
            name="Rent",
            priority=2,
            rule_type=RuleType.PERCENT_OF_SALARY,
            value=50,  # 50% of original 10,000,000 = 5,000,000 kobo
            beneficiary_ref="landlord_01",
        ),
        SplitRule(
            id="r1",
            name="Savings",
            priority=1,
            rule_type=RuleType.PERCENT_OF_SALARY,
            value=20,  # 20% of original 10,000,000 = 2,000,000 kobo
            target_account_id="acc_savings",
        ),
    ]

    plan = build_allocation_plan(salary_kobo=salary_kobo, rules=rules)

    assert [item.rule_id for item in plan.allocated] == ["r1", "r2"]
    assert plan.allocated[0].amount_kobo == 2_000_000
    assert plan.allocated[1].amount_kobo == 5_000_000
    assert plan.total_allocated_kobo == 7_000_000
    assert plan.remaining_kobo == 3_000_000
    assert plan.skipped == []


def test_skips_rule_when_full_required_amount_exceeds_remaining_kobo():
    # Salary = ₦50,000 -> 5,000,000 kobo
    salary_kobo = 5_000_000
    rules = [
        SplitRule(
            id="r1",
            name="Mom Allowance",
            priority=1,
            rule_type=RuleType.FIXED_KOBO,
            value=3_500_000,  # Remaining becomes 1,500,000 kobo
            beneficiary_ref="mom_01",
        ),
        SplitRule(
            id="r2",
            name="Big Bill",
            priority=2,
            rule_type=RuleType.FIXED_KOBO,
            value=2_000_000,  # Needs 2,000,000, only 1,500,000 left -> SKIPPED
            beneficiary_ref="bill_01",
        ),
        SplitRule(
            id="r3",
            name="Small Wallet Topup",
            priority=3,
            rule_type=RuleType.FIXED_KOBO,
            value=1_000_000,  # Needs 1,000,000, 1,500,000 available -> ALLOCATED
            target_account_id="acc_wallet",
        ),
    ]

    plan = build_allocation_plan(salary_kobo=salary_kobo, rules=rules)

    assert [item.rule_id for item in plan.allocated] == ["r1", "r3"]
    assert len(plan.skipped) == 1
    assert plan.skipped[0].rule_id == "r2"
    assert plan.skipped[0].required_kobo == 2_000_000
    assert plan.skipped[0].available_kobo == 1_500_000
    assert plan.skipped[0].reason == "INSUFFICIENT_BALANCE"
    assert plan.total_allocated_kobo == 4_500_000
    assert plan.remaining_kobo == 500_000


def test_integer_kobo_percentage_calculation():
    # 15% of 333,333 kobo -> (333333 * 15) // 100 = 49999
    assert calculate_required_kobo(
        333_333,
        SplitRule(
            id="r1",
            name="15% Rule",
            priority=1,
            rule_type=RuleType.PERCENT_OF_SALARY,
            value=15,
        ),
    ) == 49_999


def test_does_not_mutate_input_rules_list():
    rules = [
        SplitRule(id="r2", name="Second", priority=2, rule_type=RuleType.FIXED_KOBO, value=100_000),
        SplitRule(id="r1", name="First", priority=1, rule_type=RuleType.FIXED_KOBO, value=100_000),
    ]
    snapshot = list(rules)

    build_allocation_plan(salary_kobo=500_000, rules=rules)

    assert rules == snapshot


def test_negative_salary_or_rule_value_raises():
    with pytest.raises(ValueError):
        build_allocation_plan(salary_kobo=-1, rules=[])

    with pytest.raises(ValueError):
        calculate_required_kobo(
            100_000,
            SplitRule(id="bad", name="Bad", priority=1, rule_type=RuleType.FIXED_KOBO, value=-10),
        )
        

# ------------------------------------------------------------------ wallet target cap
def _rule(id, priority, value, cap=None, kind=RuleType.FIXED_KOBO):
    return SplitRule(id=id, name=id, priority=priority, rule_type=kind, value=value, cap_kobo=cap)


def test_cap_limits_the_allocation_and_the_excess_stays_unallocated():
    # target 100,000, rule asks 110,000, wallet is empty -> only 100,000 moves, 10,000 stays behind
    plan = build_allocation_plan(500_000, [_rule("w", 1, 110_000, cap=100_000)])
    assert plan.allocated[0].amount_kobo == 100_000 and plan.allocated[0].requested_kobo == 110_000
    assert plan.remaining_kobo == 400_000 and plan.skipped == []


def test_cap_frees_money_for_later_rules():
    # Without the cap rule 2 (needs 80,000) would be skipped: 100,000 - 90,000 leaves only 10,000.
    plan = build_allocation_plan(100_000, [_rule("w", 1, 90_000, cap=10_000), _rule("b", 2, 80_000)])
    assert [a.rule_id for a in plan.allocated] == ["w", "b"] and plan.remaining_kobo == 10_000


def test_full_wallet_is_skipped_as_target_reached_and_reserves_nothing():
    plan = build_allocation_plan(100_000, [_rule("w", 1, 50_000, cap=0), _rule("b", 2, 100_000)])
    assert plan.skipped[0].reason == "TARGET_REACHED" and plan.skipped[0].required_kobo == 50_000
    assert [a.rule_id for a in plan.allocated] == ["b"]


def test_cap_larger_than_the_ask_changes_nothing_and_no_cap_means_no_limit():
    plan = build_allocation_plan(100_000, [_rule("a", 1, 30_000, cap=500_000), _rule("b", 2, 20_000)])
    assert [a.amount_kobo for a in plan.allocated] == [30_000, 20_000]
    assert plan.allocated[0].requested_kobo == 30_000
