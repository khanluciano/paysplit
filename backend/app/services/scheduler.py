"""Background jobs (Story 11): recover missed salary splits and send payday reminders.

Why this exists
---------------
Story 10 splits a salary the moment it arrives. This is the safety net for when that didn't happen:
the server restarted mid-split, or the salary arrived BEFORE the user was KYC-approved or had an active rule.

Rules it follows
----------------
* It never acts on the calendar alone. Reaching ``expected_payday_day`` with no confirmed salary does nothing
  to money (PRD FR-08, §9.1). The date only produces in-app reminders.
* It only recovers the previous and the current pay cycle; older money waits for a manual Run Now.
* It uses the SAME idempotency key as the webhook (``auto:{payment id}``) plus the database's one-automatic-run-
  per-cycle constraint, so a payment can never be split twice, however many times or from wherever this runs.
* One user's failure never stops the others.
"""
from __future__ import annotations

import calendar
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import exists, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.audit import record_audit
from app.models.payment import Transaction
from app.models.reminder import PaydayReminder
from app.models.rule import SplitExecution, SplitExecutionSource, SplitRule
from app.models.user import Notification, User
from app.services import transfer_service
from app.services.salary_service import SALARY_KIND
from app.services.split_service import (
    LAGOS,
    first_payment_of_cycle,
    pay_cycle_bounds,
    pay_cycle_key,
    recovery_cycles,
    run_split,
    send_split_email,
)

logger = logging.getLogger("paysplit.scheduler")

ADVISORY_LOCK_KEY = 7_203_011  # any constant, shared by every process running this app
UPCOMING_DAYS = 3  # remind from this many days before the expected payday

STOP = threading.Event()  # set on shutdown; the sweep stops between users


@dataclass
class SweepReport:
    users_checked: int = 0
    splits_executed: int = 0
    reminders_sent: int = 0
    payouts_processed: int = 0
    errors: int = 0
    skipped_lock: bool = False
    stopped_early: bool = False
    emails: list[tuple[str, str, int, int]] = field(default_factory=list)  # (to, status, allocated, remaining)
    transfer_emails: list = field(default_factory=list)


# ---------------------------------------------------------------- locking
@contextmanager
def _sweep_lock(bind):
    """Only one process sweeps at a time. A transaction-level advisory lock also works behind pgbouncer.

    Correctness does not depend on this lock (the unique keys already prevent double runs); it only avoids wasted work.
    """
    if bind.dialect.name != "postgresql":
        yield True
        return
    conn = bind.connect()
    trans = conn.begin()
    try:
        yield bool(conn.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": ADVISORY_LOCK_KEY}).scalar())
    finally:
        trans.rollback()  # ends the transaction, which releases the lock
        conn.close()


# ---------------------------------------------------------------- 1. recover missed splits
def _candidate_user_ids(db: Session, since: datetime) -> list:
    consumed = select(SplitExecutionSource.transaction_id)
    return list(
        db.scalars(
            select(Transaction.user_id)
            .distinct()
            .join(User, User.id == Transaction.user_id)
            .where(
                User.kyc_status == "APPROVED",
                User.role == "USER",
                Transaction.kind == SALARY_KIND,
                Transaction.status == "Success",
                Transaction.created_at >= since,
                Transaction.id.not_in(consumed),
                exists(select(SplitRule.id).where(SplitRule.user_id == Transaction.user_id, SplitRule.status == "ACTIVE")),
            )
        ).all()
    )


def _recover_one_user(db: Session, user: User, now: datetime, report: SweepReport) -> None:
    for cycle in recovery_cycles(now):
        payment = first_payment_of_cycle(db, user.id, cycle)
        if payment is None:
            continue
        if db.scalar(select(SplitExecutionSource.id).where(SplitExecutionSource.transaction_id == payment.id)) is not None:
            continue  # already split
        result = run_split(db, user, trigger="AUTOMATIC", source_reference=f"auto:{payment.id}", only_payment_ids=[payment.id])
        if result.status != "executed":
            continue  # duplicate / nothing to split / no active rules / not eligible: all safe no-ops
        report.splits_executed += 1
        execution = db.get(SplitExecution, result.execution_id)
        if (user.notification_prefs or {}).get("email", {}).get("splitCompleted", True):
            report.emails.append((user.email, execution.status, execution.total_wallets_kobo + execution.total_beneficiaries_kobo, execution.remaining_kobo))


def _recover_missed_splits(session_factory, now: datetime, stop: threading.Event, report: SweepReport) -> None:
    since = pay_cycle_bounds(recovery_cycles(now)[0])[0]
    with session_factory() as db:
        user_ids = _candidate_user_ids(db, since)
    for uid in user_ids:
        if stop.is_set():
            report.stopped_early = True
            return
        report.users_checked += 1
        with session_factory() as db:
            try:
                _recover_one_user(db, db.get(User, uid), now, report)
            except Exception as exc:  # noqa: BLE001 - isolate: one user must not stop the rest
                _record_user_failure(db, uid, exc)
                report.errors += 1


def _record_user_failure(db: Session, user_id, exc: Exception) -> None:
    try:
        db.rollback()
        record_audit(db, "SCHEDULER_USER_FAILED", user_id, entity_type="USER", entity_id=user_id, metadata_json={"error": type(exc).__name__})
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    logger.warning("scheduler: user %s failed (%s)", user_id, type(exc).__name__)


# ---------------------------------------------------------------- 1b. bank payouts: send the unsent, finish the unfinished
def _process_payouts(session_factory, stop: threading.Event, report: SweepReport) -> None:
    """Safety net for transfers: payouts never sent (crash after the split) and ones whose webhook never arrived."""
    try:
        from app.providers.paystack import get_transfer_provider

        done, emails = transfer_service.process_pending_payouts(session_factory, get_transfer_provider(), stop=stop)
        report.payouts_processed += done
        report.transfer_emails.extend(emails)
    except Exception as exc:  # noqa: BLE001 - never let payouts stop reminders or the next sweep
        report.errors += 1
        logger.warning("scheduler: payout pass failed (%s)", type(exc).__name__)


# ---------------------------------------------------------------- 2. payday reminders (notifications only, no money)
def expected_payday(year: int, month: int, day: int) -> date:
    """FR-08: a day that doesn't exist in the month (e.g. the 31st in June) means the last day of that month."""
    return date(year, month, min(max(1, day), calendar.monthrange(year, month)[1]))


def reminder_kind(db: Session, user: User, today: date, cycle: str) -> str | None:
    expected = expected_payday(today.year, today.month, user.expected_payday_day)
    if first_payment_of_cycle(db, user.id, cycle) is not None:
        return None  # salary already arrived this cycle
    days_until = (expected - today).days
    if 0 <= days_until <= UPCOMING_DAYS:
        return "UPCOMING"
    if days_until < 0:
        return "AWAITED"
    return None


def _reminder_text(kind: str, expected: date, today: date) -> tuple[str, str]:
    day = f"{expected.day}{'th' if 10 <= expected.day % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(expected.day % 10, 'th')}"
    if kind == "UPCOMING":
        n = (expected - today).days
        when = "today" if n == 0 else f"in {n} day{'s' if n != 1 else ''}, on the {day}"
        return "Salary expected soon", f"Your salary is expected {when}. We'll split it automatically once it arrives."
    return "Salary not received yet", f"Your salary was expected on the {day} and hasn't arrived yet. Nothing has been split."


def _send_reminder(db: Session, user: User, cycle: str, kind: str, expected: date, today: date) -> bool:
    try:
        with db.begin_nested():  # savepoint: the UNIQUE key decides, so two sweeps can never both send it
            db.add(PaydayReminder(user_id=user.id, pay_cycle=cycle, kind=kind))
    except IntegrityError:
        return False
    title, body = _reminder_text(kind, expected, today)
    db.add(Notification(user_id=user.id, title=title, body=body, link_to="/dashboard"))
    db.commit()
    return True


def _send_payday_reminders(session_factory, now: datetime, stop: threading.Event, report: SweepReport) -> None:
    today = now.astimezone(LAGOS).date()
    cycle = pay_cycle_key(now)
    with session_factory() as db:
        # Only users who can actually receive salary (verified, with a dedicated account).
        user_ids = list(db.scalars(select(User.id).where(User.kyc_status == "APPROVED", User.role == "USER", User.dva_account_number.is_not(None))).all())
    for uid in user_ids:
        if stop.is_set():
            report.stopped_early = True
            return
        with session_factory() as db:
            try:
                user = db.get(User, uid)
                kind = reminder_kind(db, user, today, cycle)
                if kind and _send_reminder(db, user, cycle, kind, expected_payday(today.year, today.month, user.expected_payday_day), today):
                    report.reminders_sent += 1
            except Exception as exc:  # noqa: BLE001
                _record_user_failure(db, uid, exc)
                report.errors += 1


# ---------------------------------------------------------------- the sweep + scheduling
def run_recovery_sweep(session_factory: sessionmaker, *, now: datetime | None = None, stop_event: threading.Event | None = None) -> SweepReport:
    """One idempotent pass. Safe to run at any time, any number of times, from any number of processes."""
    now = now or datetime.now(timezone.utc)
    stop = stop_event or threading.Event()
    report = SweepReport()
    with _sweep_lock(session_factory.kw["bind"]) as acquired:
        if not acquired:
            report.skipped_lock = True
            return report
        _recover_missed_splits(session_factory, now, stop, report)
        _process_payouts(session_factory, stop, report)
        _send_payday_reminders(session_factory, now, stop, report)

    if report.splits_executed or report.reminders_sent or report.errors or report.payouts_processed:
        with session_factory() as db:
            record_audit(db, "SCHEDULER_SWEEP", None, entity_type="SCHEDULER", metadata_json={
                "splits": report.splits_executed, "reminders": report.reminders_sent, "payouts": report.payouts_processed, "errors": report.errors})
            db.commit()
    return report


async def scheduled_sweep() -> None:
    """The APScheduler job: heavy database work in a worker thread, then best-effort emails."""
    from fastapi.concurrency import run_in_threadpool

    from app.core.database import SessionLocal

    report = await run_in_threadpool(run_recovery_sweep, SessionLocal, stop_event=STOP)
    for args in report.emails:
        await send_split_email(*args)
    await transfer_service.send_transfer_emails(report.transfer_emails)
    logger.info(
        "scheduler sweep: users=%d splits=%d payouts=%d reminders=%d errors=%d%s",
        report.users_checked, report.splits_executed, report.payouts_processed, report.reminders_sent, report.errors,
        " (another process held the lock)" if report.skipped_lock else "",
    )


def build_scheduler(interval_minutes: int) -> AsyncIOScheduler:
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        scheduled_sweep,
        IntervalTrigger(minutes=max(1, interval_minutes)),
        id="recovery-sweep",
        max_instances=1,  # never overlap with itself
        coalesce=True,  # many missed ticks collapse into one run
        misfire_grace_time=300,
        # Catch up shortly after startup: this is the "missed-run recovery" after downtime.
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=5),
    )
    return scheduler
