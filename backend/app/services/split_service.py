"""Preview and execute a user's split rules against their salary money (FR-15, FR-18, FR-19, FR-20, FR-28).

How money is chosen
-------------------
* Only *confirmed, not-yet-split* payments into the salary account are eligible.
  Each one can be consumed by exactly one run (UNIQUE link in split_execution_sources).
* Automatic: the FIRST confirmed payment of a pay cycle (calendar month, Africa/Lagos) is "the salary"
  and is split on its own. Any other payment in that cycle is left in the salary account.
* Manual "Run Now": splits ALL currently unsplit payments together (their sum is the base for percentages).
* A rule never spends more than the salary account really holds.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.config import get_settings
from app.models.ledger import Account, AccountType
from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitExecution, SplitExecutionItem, SplitExecutionSource, SplitRule
from app.models.user import Notification, User
from app.providers.email import email_provider
from app.services.allocation_engine import RuleType, build_allocation_plan, calculate_required_kobo
from app.services.allocation_engine import SplitRule as EngineRule
from app.services.ledger_service import DuplicateJournalEntryError, LedgerPosting, get_account_balance_kobo, post_journal_entry
from app.services.salary_service import SALARY_KIND, get_or_create_clearing_account

LAGOS = timezone(timedelta(hours=1))  # West Africa Time has no daylight saving
INSUFFICIENT = "Skipped — Insufficient Funds"
PAUSED_DESTINATION = "Skipped — Destination paused"
OVER_LIMIT = "Skipped — Exceeds transfer limit"
TARGET_REACHED = "Skipped — Wallet target reached"
CAPPED_AT_TARGET = "Capped at the wallet target"


# ---------------------------------------------------------------- pay cycle
def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def pay_cycle_key(dt: datetime) -> str:
    local = _as_utc(dt).astimezone(LAGOS)
    return f"{local.year:04d}-{local.month:02d}"


def pay_cycle_bounds(key: str) -> tuple[datetime, datetime]:
    year, month = int(key[:4]), int(key[5:7])
    start = datetime(year, month, 1, tzinfo=LAGOS)
    end = datetime(year + (month == 12), 1 if month == 12 else month + 1, 1, tzinfo=LAGOS)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def current_pay_cycle() -> str:
    return pay_cycle_key(datetime.now(timezone.utc))


def previous_pay_cycle(key: str) -> str:
    start, _ = pay_cycle_bounds(key)
    return pay_cycle_key(start - timedelta(minutes=1))


def recovery_cycles(now: datetime) -> list[str]:
    """The only cycles the scheduler may recover: the previous one and the current one (oldest first)."""
    current = pay_cycle_key(now)
    return [previous_pay_cycle(current), current]


# ---------------------------------------------------------------- data classes
@dataclass
class PlanLine:
    rule_id: uuid.UUID
    rule_name: str
    destination_type: str
    destination_label: str
    priority: int
    requested_kobo: int
    actual_kobo: int
    status: str  # "Planned" (preview) | "Skipped"
    reason: str | None = None
    available_kobo: int | None = None


@dataclass
class Plan:
    base_kobo: int  # money the percentages are calculated from
    available_kobo: int
    lines: list[PlanLine]
    remaining_kobo: int
    unsplit_payment_count: int
    notes: list[str] = field(default_factory=list)

    @property
    def total_allocated_kobo(self) -> int:
        return sum(l.actual_kobo for l in self.lines if l.status != "Skipped")


@dataclass
class RunResult:
    status: str  # "executed" | "duplicate" | "nothing_to_split" | "no_active_rules" | "not_eligible"
    execution_id: uuid.UUID | None = None
    execution_status: str | None = None
    detail: str | None = None


# ---------------------------------------------------------------- queries
def salary_account(db: Session, user_id: uuid.UUID, lock: bool = False) -> Account | None:
    stmt = select(Account).where(Account.user_id == user_id, Account.account_type == AccountType.SALARY)
    if lock:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def unsplit_payments(db: Session, user_id: uuid.UUID) -> list[Transaction]:
    consumed = select(SplitExecutionSource.transaction_id)
    return list(
        db.scalars(
            select(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.kind == SALARY_KIND,
                Transaction.status == "Success",
                Transaction.id.not_in(consumed),
            )
            .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        ).all()
    )


def _active_rules(db: Session, user_id: uuid.UUID) -> list[SplitRule]:
    return list(
        db.scalars(
            select(SplitRule)
            .where(SplitRule.user_id == user_id, SplitRule.status == "ACTIVE")
            .order_by(SplitRule.priority.asc(), SplitRule.created_at.asc(), SplitRule.id.asc())
        ).all()
    )


def _destinations(db: Session, rules: list[SplitRule]) -> dict[uuid.UUID, tuple[str, Account | None, bool]]:
    """rule.id -> (label, wallet account or None, paused?)."""
    out: dict[uuid.UUID, tuple[str, Account | None, bool]] = {}
    for rule in rules:
        if rule.destination_type == "WALLET":
            wallet = db.get(Wallet, rule.target_wallet_id)
            account = db.get(Account, wallet.account_id) if wallet else None
            out[rule.id] = (wallet.name if wallet else "Deleted wallet", account, False)
        else:
            ben = db.get(Beneficiary, rule.beneficiary_id)
            label = f"{ben.name} ({ben.bank_name})" if ben else "Deleted beneficiary"
            out[rule.id] = (label, None, bool(ben and ben.status == "PAUSED"))
    return out


def _engine_rule(rule: SplitRule, cap_kobo: int | None = None) -> EngineRule:
    return EngineRule(
        cap_kobo=cap_kobo,
        id=str(rule.id),
        name=rule.name,
        priority=rule.priority,
        rule_type=RuleType(rule.rule_type),
        value=rule.value,
        created_at=rule.created_at,
    )


def _room_under_target(db: Session, rule: SplitRule) -> int | None:
    """Kobo this wallet can still take before reaching its target; None when it has no target."""
    wallet = db.get(Wallet, rule.target_wallet_id)
    if wallet is None or not wallet.target_kobo or wallet.target_kobo <= 0:
        return None
    account = db.get(Account, wallet.account_id)
    return max(0, wallet.target_kobo - (get_account_balance_kobo(db, account.id) if account else 0))


def build_plan(db: Session, user: User, base_override_kobo: int | None = None) -> tuple[Plan, list[SplitRule], list[Transaction]]:
    payments = unsplit_payments(db, user.id)
    unsplit_total = sum(p.amount_kobo for p in payments)
    salary = salary_account(db, user.id)
    balance = get_account_balance_kobo(db, salary.id) if salary else 0
    base = base_override_kobo if base_override_kobo is not None else unsplit_total
    available = max(0, min(base, balance))  # never plan to spend money the account does not hold
    rules = _active_rules(db, user.id)
    dests = _destinations(db, rules)

    notes: list[str] = []
    # Verified-tier limit (scope §3): one bank transfer may not exceed the cap. Decided from the salary base alone,
    # so it never depends on rule order, and a blocked rule frees nothing the engine has to re-plan around.
    cap = get_settings().max_single_transfer_kobo
    over_limit = {
        r.id for r in rules
        if r.destination_type == "BENEFICIARY" and not dests[r.id][2] and calculate_required_kobo(available, _engine_rule(r)) > cap
    }
    runnable = [r for r in rules if not dests[r.id][2] and r.id not in over_limit]
    # A wallet with a target never takes more than the room left under it; the excess stays in the salary account.
    caps = {r.id: _room_under_target(db, r) for r in runnable if r.destination_type == "WALLET"}
    engine_plan = build_allocation_plan(available, [_engine_rule(r, caps.get(r.id)) for r in runnable])
    by_id = {str(r.id): r for r in rules}

    lines: list[PlanLine] = []
    for item in engine_plan.allocated:
        r = by_id[item.rule_id]
        asked = item.requested_kobo if item.requested_kobo is not None else item.amount_kobo
        capped = asked > item.amount_kobo
        lines.append(PlanLine(r.id, r.name, r.destination_type, dests[r.id][0], r.priority, asked, item.amount_kobo, "Planned", CAPPED_AT_TARGET if capped else None))
    for sk in engine_plan.skipped:
        r = by_id[sk.rule_id]
        reason = TARGET_REACHED if sk.reason == "TARGET_REACHED" else INSUFFICIENT
        lines.append(PlanLine(r.id, r.name, r.destination_type, dests[r.id][0], r.priority, sk.required_kobo, 0, "Skipped", reason, sk.available_kobo))
    for r in rules:
        if dests[r.id][2]:
            lines.append(PlanLine(r.id, r.name, r.destination_type, dests[r.id][0], r.priority, calculate_required_kobo(available, _engine_rule(r)), 0, "Skipped", PAUSED_DESTINATION, available))
    for r in rules:
        if r.id in over_limit:
            lines.append(PlanLine(r.id, r.name, r.destination_type, dests[r.id][0], r.priority, calculate_required_kobo(available, _engine_rule(r)), 0, "Skipped", OVER_LIMIT, cap))
    order = {r.id: i for i, r in enumerate(rules)}
    lines.sort(key=lambda l: order[l.rule_id])  # execution order: priority, then earlier-created

    if not payments:
        notes.append("No unsplit salary payments")
    if base > balance:
        notes.append("Salary account holds less than the payments being split")
    if not rules:
        notes.append("No active split rules")
    return Plan(base, available, lines, engine_plan.remaining_kobo, len(payments), notes), rules, payments


# ---------------------------------------------------------------- run
def execution_status_from_items(statuses: list[str]) -> str:
    """FR-19 status from the CURRENT item statuses (used again when a bank transfer finishes later)."""
    live = [x for x in statuses if x in ("Success", "Pending")]
    if not live:
        return "Failed"  # nothing succeeded and nothing is still in flight
    if "Pending" in live:
        return "Pending"
    if len(live) < len(statuses):
        return "Partially Completed"  # something was skipped or failed
    return "Successful"


def _execution_status(lines: list[PlanLine], pending_ids: set[uuid.UUID]) -> str:
    allocated = [l for l in lines if l.status != "Skipped"]
    if not allocated:
        return "Failed"
    if any(l.rule_id in pending_ids for l in allocated):
        return "Pending"  # money is out of the salary account but not yet delivered (bank transfer)
    if any(l.status == "Skipped" for l in lines):
        return "Partially Completed"
    return "Successful"


def run_split(
    db: Session,
    user: User,
    *,
    trigger: str,
    source_reference: str,
    only_payment_ids: list[uuid.UUID] | None = None,
    admin_id: uuid.UUID | None = None,
) -> RunResult:
    """Atomic: ledger entry + execution + items + transactions commit together, or nothing does."""
    if user.kyc_status != "APPROVED":
        return RunResult("not_eligible", detail="Identity verification must be approved before splitting")

    existing = db.scalar(select(SplitExecution).where(SplitExecution.source_reference == source_reference))
    if existing is not None:
        return RunResult("duplicate", existing.id, existing.status)

    salary = salary_account(db, user.id, lock=True)  # SELECT ... FOR UPDATE: two clicks cannot spend the same money
    if salary is None:
        db.rollback()
        return RunResult("nothing_to_split", detail="No salary account")

    plan, rules, payments = build_plan(db, user)
    if only_payment_ids is not None:
        payments = [p for p in payments if p.id in set(only_payment_ids)]
        base = sum(p.amount_kobo for p in payments)
        plan, rules, _ = build_plan(db, user, base_override_kobo=base)
    if not payments or plan.available_kobo <= 0:
        db.rollback()
        return RunResult("nothing_to_split", detail="No unsplit salary money available")
    if not rules:
        db.rollback()
        return RunResult("no_active_rules", detail="No active split rules")

    dests = _destinations(db, rules)
    clearing = get_or_create_clearing_account(db)
    cycle = current_pay_cycle() if trigger != "AUTOMATIC" else pay_cycle_key(payments[0].created_at)
    pending_ids = {l.rule_id for l in plan.lines if l.status != "Skipped" and dests[l.rule_id][1] is None}
    total_wallets = sum(l.actual_kobo for l in plan.lines if l.status != "Skipped" and l.rule_id not in pending_ids)
    total_bens = sum(l.actual_kobo for l in plan.lines if l.rule_id in pending_ids)
    execution = SplitExecution(
        user_id=user.id, trigger_type=trigger, source_reference=source_reference, pay_cycle=cycle,
        salary_amount_kobo=plan.available_kobo, total_wallets_kobo=total_wallets, total_beneficiaries_kobo=total_bens,
        remaining_kobo=plan.remaining_kobo, status=_execution_status(plan.lines, pending_ids), initiated_by_admin_id=admin_id,
    )

    try:
        db.add(execution)
        db.flush()
        postings: list[LedgerPosting] = []
        allocated_lines = [l for l in plan.lines if l.status != "Skipped"]
        if allocated_lines:
            postings.append(LedgerPosting(salary.id, "DEBIT", plan.total_allocated_kobo))
            for l in allocated_lines:
                target = dests[l.rule_id][1]
                postings.append(LedgerPosting((target or clearing).id, "CREDIT", l.actual_kobo))
            entry = post_journal_entry(db, reference=f"split:{source_reference}", description="Salary split", postings=postings)
            execution.journal_entry_id = entry.id

        if allocated_lines:
            # Only consume the payments if money actually moved. A run where every rule was skipped
            # leaves them unsplit, so the user can fix their rules and press Run Now.
            for p in payments:
                db.add(SplitExecutionSource(execution_id=execution.id, transaction_id=p.id, amount_kobo=p.amount_kobo))

        rule_by_id = {r.id: r for r in rules}
        for i, l in enumerate(plan.lines, start=1):
            rule = rule_by_id[l.rule_id]
            is_wallet = l.rule_id not in pending_ids
            if l.status == "Skipped":
                kind = "WALLET_SPLIT" if rule.destination_type == "WALLET" else "BENEFICIARY_PAYOUT"
                tx_status, signed, note, item_status = "Skipped", 0, f"{l.reason}: needed {l.requested_kobo} kobo, {l.available_kobo} available", "Skipped"
            elif is_wallet:
                kind, tx_status, signed, note, item_status = "WALLET_SPLIT", "Success", -l.actual_kobo, f"Split to wallet ({l.reason.lower()}; the rest stayed in your salary account)" if l.reason else "Split to wallet", "Success"
            else:
                kind, tx_status, signed, note, item_status = "BENEFICIARY_PAYOUT", "Pending", -l.actual_kobo, "Held for bank transfer (not yet sent)", "Pending"
            txn = Transaction(
                user_id=user.id, journal_entry_id=execution.journal_entry_id if l.status != "Skipped" else None,
                reference=f"spl:{execution.id}:{i}", kind=kind, destination_label=l.destination_label,
                category="Split", wallet_id=rule.target_wallet_id, beneficiary_id=rule.beneficiary_id, rule_id=rule.id,
                status=tx_status, amount_kobo=l.requested_kobo if l.status == "Skipped" else l.actual_kobo,
                signed_display_kobo=signed, note=note[:300],
            )
            db.add(txn)
            db.flush()
            db.add(SplitExecutionItem(
                execution_id=execution.id, rule_id=rule.id, rule_name_snapshot=l.rule_name,
                destination_type_snapshot=l.destination_type, destination_label_snapshot=l.destination_label,
                priority_snapshot=l.priority, requested_kobo=l.requested_kobo, actual_kobo=0 if l.status == "Skipped" else l.actual_kobo,
                status=item_status, skip_or_fail_reason=l.reason, available_kobo=l.available_kobo, transaction_id=txn.id,
            ))

        db.add(Notification(
            user_id=user.id, title=f"Salary split {execution.status.lower()}",
            body=f"NGN {plan.total_allocated_kobo // 100:,} allocated; NGN {plan.remaining_kobo // 100:,} remains in your salary account.",
            link_to="/dashboard",
        ))
        record_audit(
            db, "SPLIT_RUN", user.id, entity_type="SPLIT_EXECUTION", entity_id=execution.id,
            metadata_json={"trigger": trigger, "status": execution.status, "allocatedKobo": plan.total_allocated_kobo},
        )
        db.commit()
    except (IntegrityError, DuplicateJournalEntryError):
        db.rollback()  # a concurrent identical request won; the unique constraints decided
        winner = db.scalar(select(SplitExecution).where(SplitExecution.source_reference == source_reference))
        if winner is not None:
            return RunResult("duplicate", winner.id, winner.status)
        return RunResult("duplicate", detail="Those payments were already split")
    return RunResult("executed", execution.id, execution.status)


# ---------------------------------------------------------------- automatic split
def first_payment_of_cycle(db: Session, user_id: uuid.UUID, cycle_key: str) -> Transaction | None:
    """The first confirmed payment of the pay cycle is 'the salary'. Shared by the webhook and the scheduler."""
    start, end = pay_cycle_bounds(cycle_key)
    return db.scalar(
        select(Transaction)
        .where(Transaction.user_id == user_id, Transaction.kind == SALARY_KIND, Transaction.status == "Success",
               Transaction.created_at >= start, Transaction.created_at < end)
        .order_by(Transaction.created_at.asc(), Transaction.id.asc())
        .limit(1)
    )


def auto_split_after_credit(db: Session, user: User, payment_transaction_id: uuid.UUID) -> RunResult | None:
    """Called right after a confirmed payment is recorded.

    Only the FIRST confirmed payment of the pay cycle is treated as the salary and split;
    anything else in that cycle stays in the salary account (the user can press Run Now).
    """
    if user.kyc_status != "APPROVED":
        return None
    payment = db.get(Transaction, payment_transaction_id)
    if payment is None or payment.kind != SALARY_KIND:
        return None
    first = first_payment_of_cycle(db, user.id, pay_cycle_key(payment.created_at))
    if first is None or first.id != payment.id:
        return None  # a later payment in the same cycle: leave it in the salary account
    return run_split(db, user, trigger="AUTOMATIC", source_reference=f"auto:{payment.id}", only_payment_ids=[payment.id])


# ---------------------------------------------------------------- reporting
def allocated_this_month(db: Session, user_id: uuid.UUID) -> dict[uuid.UUID, int]:
    start, end = pay_cycle_bounds(current_pay_cycle())
    rows = db.execute(
        select(SplitExecutionItem.rule_id, func.coalesce(func.sum(SplitExecutionItem.actual_kobo), 0))
        .join(SplitExecution, SplitExecution.id == SplitExecutionItem.execution_id)
        .where(SplitExecution.user_id == user_id, SplitExecution.created_at >= start, SplitExecution.created_at < end,
               SplitExecutionItem.status.in_(("Success", "Pending")), SplitExecutionItem.rule_id.is_not(None))
        .group_by(SplitExecutionItem.rule_id)
    ).all()
    return {rid: int(total) for rid, total in rows}


async def send_split_email(to_email: str, status: str, allocated_kobo: int, remaining_kobo: int) -> None:
    """Background task: best-effort, never blocks or fails the split."""
    try:
        await email_provider.send_split_summary_email(to_email, status, allocated_kobo, remaining_kobo)
    except Exception:  # noqa: BLE001
        pass


async def auto_split_in_background(bind, user_id: uuid.UUID, payment_transaction_id: uuid.UUID) -> None:
    """Webhook follow-up, run AFTER Paystack has its 200. Uses its own session so it never touches the request's."""
    from fastapi.concurrency import run_in_threadpool
    from sqlalchemy.orm import sessionmaker

    def work() -> tuple[str, str, int, int] | None:
        with sessionmaker(bind=bind)() as db:
            user = db.get(User, user_id)
            try:
                run = auto_split_after_credit(db, user, payment_transaction_id)
                if run is None or run.status != "executed":
                    return None
                ex = db.get(SplitExecution, run.execution_id)
                wants = (user.notification_prefs or {}).get("email", {}).get("splitCompleted", True)
                return (user.email, ex.status, ex.total_wallets_kobo + ex.total_beneficiaries_kobo, ex.remaining_kobo) if wants else None
            except Exception:  # noqa: BLE001 - the salary is already safely credited; just leave a trace
                db.rollback()
                record_audit(db, "AUTO_SPLIT_FAILED", user_id, entity_type="USER", entity_id=user_id)
                db.commit()
                return None

    email_args = await run_in_threadpool(work)
    if email_args is not None:
        await send_split_email(*email_args)
