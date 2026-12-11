from __future__ import annotations

import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType
from app.models.payment import Transaction, Wallet
from app.models.reminder import PaydayReminder
from app.models.rule import SplitExecution, SplitRule
from app.models.user import Notification, User
from app.services import salary_service, scheduler, split_service
from app.services.ledger_service import get_account_balance_kobo
from app.services.salary_service import record_salary_inflow

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)  # mid-December in Lagos: cycles are 2026-11 and 2026-12


@pytest.fixture
def env():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    class H:
        pass

    h = H()
    h.Session = Session

    def make_user(email="a@example.com", kyc="APPROVED", dva="auto", payday=25):
        if dva == "auto":
            dva = str(uuid.uuid4().int)[:10]  # each user has their own dedicated account number
        with Session() as db:
            u = User(full_name="Ada Obi", email=email, password_hash="x", is_email_verified=True, kyc_status=kyc,
                     dva_account_number=dva, expected_payday_day=payday)
            db.add(u)
            db.flush()
            db.add(Account(user_id=u.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
            db.commit()
            return u.id

    def make_rule(uid, value=100, status="ACTIVE", kind="FIXED_KOBO"):
        with Session() as db:
            acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
            db.add(acc)
            db.flush()
            w = Wallet(user_id=uid, account_id=acc.id, name="W" + uuid.uuid4().hex[:4], category="Savings")
            db.add(w)
            db.flush()
            db.add(SplitRule(user_id=uid, name="r", priority=1, rule_type=kind, value=value, destination_type="WALLET",
                             target_wallet_id=w.id, status=status))
            db.commit()

    def pay(uid, amount, when):
        with Session() as db:
            res = record_salary_inflow(db, user=db.get(User, uid), amount_kobo=amount,
                                       ledger_reference=f"paystack:charge.success:{uuid.uuid4()}", source="PAYSTACK")
            db.get(Transaction, res.transaction_id).created_at = when
            db.commit()
            return res.transaction_id

    def balance(uid):
        with Session() as db:
            return get_account_balance_kobo(db, split_service.salary_account(db, uid).id)

    def executions():
        with Session() as db:
            return db.scalars(select(SplitExecution).order_by(SplitExecution.created_at)).all()

    def sweep(now=NOW, stop=None):
        return scheduler.run_recovery_sweep(Session, now=now, stop_event=stop)

    h.make_user, h.make_rule, h.pay, h.balance, h.executions, h.sweep = make_user, make_rule, pay, balance, executions, sweep
    yield h
    Base.metadata.drop_all(engine)
    engine.dispose()


DEC3 = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
NOV10 = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- recovery
def test_salary_that_arrived_before_the_rule_existed_is_split_by_the_sweep_exactly_once(env):
    uid = env.make_user()
    pid = env.pay(uid, 10_000, DEC3)                       # arrived while the user had no rule: nothing split
    assert env.executions() == []
    env.make_rule(uid, value=2_500)                        # the user adds a rule later
    first = env.sweep()
    assert first.splits_executed == 1 and first.errors == 0 and env.balance(uid) == 7_500
    assert env.sweep().splits_executed == 0                # a second sweep is a no-op
    assert env.sweep().splits_executed == 0
    (ex,) = env.executions()
    assert ex.trigger_type == "AUTOMATIC" and ex.source_reference == f"auto:{pid}" and ex.pay_cycle == "2026-12"
    with env.Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "SCHEDULER_SWEEP")) is not None


def test_salary_that_arrived_before_kyc_approval_is_recovered_once_approved(env):
    uid = env.make_user(kyc="IN_PROGRESS")
    env.make_rule(uid, value=1_000)
    env.pay(uid, 10_000, DEC3)
    assert env.sweep().splits_executed == 0 and env.balance(uid) == 10_000     # still unverified: untouched
    with env.Session() as db:
        db.get(User, uid).kyc_status = "APPROVED"
        db.commit()
    assert env.sweep().splits_executed == 1 and env.balance(uid) == 9_000


def test_same_key_as_the_webhook_so_the_two_paths_can_never_double_split(env):
    uid = env.make_user()
    env.make_rule(uid, value=1_000)
    pid = env.pay(uid, 10_000, DEC3)
    with env.Session() as db:   # the webhook path ran first...
        assert split_service.auto_split_after_credit(db, db.get(User, uid), pid).status == "executed"
    assert env.sweep().splits_executed == 0                                     # ...so the scheduler finds nothing to do
    assert env.balance(uid) == 9_000 and len(env.executions()) == 1
    with env.Session() as db:   # and the other way round: a late webhook redelivery after the sweep is a duplicate
        assert split_service.auto_split_after_credit(db, db.get(User, uid), pid).status == "duplicate"


def test_only_the_first_payment_of_the_cycle_is_recovered_the_other_one_is_left_alone(env):
    uid = env.make_user()
    env.make_rule(uid, value=1_000)
    env.pay(uid, 10_000, DEC3)
    env.pay(uid, 5_000, DEC3 + timedelta(days=4))
    assert env.sweep().splits_executed == 1
    assert env.balance(uid) == 15_000 - 1_000


def test_recovers_previous_cycle_but_not_older_ones(env):
    uid = env.make_user()
    env.make_rule(uid, value=100)
    env.pay(uid, 1_000, datetime(2026, 9, 5, 9, 0, tzinfo=timezone.utc))        # three months old
    assert env.sweep().splits_executed == 0                                     # too old: left for a manual Run Now
    env.pay(uid, 2_000, NOV10)                                                  # previous cycle
    assert env.sweep().splits_executed == 1
    (ex,) = env.executions()
    assert ex.pay_cycle == "2026-11" and ex.salary_amount_kobo == 2_000


def test_nothing_is_split_on_the_expected_payday_if_no_salary_has_arrived(env):
    """PRD FR-08 / section 9.1: the calendar alone never moves money."""
    uid = env.make_user(payday=15)                                              # NOW is the 15th: payday itself
    env.make_rule(uid, value=100)
    report = env.sweep()
    assert report.splits_executed == 0 and env.executions() == [] and env.balance(uid) == 0
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(Transaction)) == 0


def test_ineligible_users_are_skipped(env):
    unverified = env.make_user("u@example.com", kyc="IN_PROGRESS")
    no_rules = env.make_user("n@example.com")
    paused = env.make_user("p@example.com")
    draft = env.make_user("d@example.com")
    for uid in (unverified, no_rules, paused, draft):
        env.pay(uid, 1_000, DEC3)
    env.make_rule(unverified)
    env.make_rule(paused, status="PAUSED")
    env.make_rule(draft, status="DRAFT")
    assert env.sweep().splits_executed == 0 and env.executions() == []


def test_a_run_where_every_rule_was_skipped_is_not_retried_every_sweep(env):
    uid = env.make_user()
    env.make_rule(uid, value=999_999)                                           # can never fit
    env.pay(uid, 1_000, DEC3)
    assert env.sweep().splits_executed == 1                                     # recorded as a Failed run
    assert [e.status for e in env.executions()] == ["Failed"]
    for _ in range(3):
        env.sweep()
    assert len(env.executions()) == 1 and env.balance(uid) == 1_000             # no spam, no money moved


# ---------------------------------------------------------------- resilience
def test_one_users_failure_never_stops_the_others(env, monkeypatch):
    bad, good = env.make_user("bad@example.com"), env.make_user("good@example.com")
    for uid in (bad, good):
        env.make_rule(uid, value=100)
        env.pay(uid, 1_000, DEC3)
    real = split_service.run_split

    def flaky(db, user, **kw):
        if user.id == bad:
            raise RuntimeError("boom")
        return real(db, user, **kw)

    monkeypatch.setattr(scheduler, "run_split", flaky)
    report = env.sweep()
    assert (report.errors, report.splits_executed) == (1, 1)
    assert env.balance(good) == 900 and env.balance(bad) == 1_000
    with env.Session() as db:
        failure = db.scalar(select(AuditLog).where(AuditLog.action == "SCHEDULER_USER_FAILED"))
        assert failure.actor_user_id == bad and failure.metadata_json == {"error": "RuntimeError"}   # class only, no details leaked


def test_shutdown_stops_the_sweep_between_users(env):
    ids = [env.make_user(f"u{i}@example.com") for i in range(3)]
    for uid in ids:
        env.make_rule(uid, value=100)
        env.pay(uid, 1_000, DEC3)
    stop = threading.Event()
    stop.set()
    report = env.sweep(stop=stop)
    assert report.stopped_early and report.splits_executed == 0 and env.executions() == []


def test_lock_not_acquired_means_the_pass_is_skipped_safely(env, monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def busy(_bind):
        yield False

    uid = env.make_user()
    env.make_rule(uid, value=100)
    env.pay(uid, 1_000, DEC3)
    monkeypatch.setattr(scheduler, "_sweep_lock", busy)
    assert env.sweep().skipped_lock is True and env.executions() == []


def test_lock_helper_is_a_no_op_off_postgres(env):
    with scheduler._sweep_lock(env.Session.kw["bind"]) as acquired:
        assert acquired is True


# ---------------------------------------------------------------- payday reminders (no money involved)
def reminders(env):
    with env.Session() as db:
        return [(r.kind, r.pay_cycle) for r in db.scalars(select(PaydayReminder)).all()]


def titles(env, uid):
    with env.Session() as db:
        return [n.title for n in db.scalars(select(Notification).where(Notification.user_id == uid)).all()]


def test_upcoming_reminder_is_sent_once_in_the_window_and_never_earlier(env):
    uid = env.make_user(payday=25)
    assert env.sweep(datetime(2026, 12, 20, 12, tzinfo=timezone.utc)).reminders_sent == 0       # 5 days out: too early
    assert env.sweep(datetime(2026, 12, 22, 12, tzinfo=timezone.utc)).reminders_sent == 1       # 3 days out
    assert env.sweep(datetime(2026, 12, 23, 12, tzinfo=timezone.utc)).reminders_sent == 0       # already sent for this cycle
    assert reminders(env) == [("UPCOMING", "2026-12")] and titles(env, uid) == ["Salary expected soon"]


def test_awaited_reminder_after_payday_only_if_nothing_arrived(env):
    waiting, paid = env.make_user("w@example.com", payday=25), env.make_user("p@example.com", payday=25)
    env.pay(paid, 1_000, DEC3)                                                                   # salary already in this cycle
    day = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
    assert env.sweep(day).reminders_sent == 1
    assert env.sweep(day).reminders_sent == 0                                                    # not repeated
    assert titles(env, waiting) == ["Salary not received yet"]
    assert "Salary not received yet" not in titles(env, paid) and reminders(env) == [("AWAITED", "2026-12")]


def test_reminders_never_move_money_or_run_a_split(env):
    uid = env.make_user(payday=25)
    env.make_rule(uid, value=100)
    env.sweep(datetime(2026, 12, 26, 12, tzinfo=timezone.utc))
    assert env.executions() == [] and env.balance(uid) == 0
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(Transaction)) == 0


def test_next_cycle_gets_its_own_reminders_and_the_database_blocks_duplicates(env):
    uid = env.make_user(payday=25)
    env.sweep(datetime(2026, 12, 24, 12, tzinfo=timezone.utc))
    env.sweep(datetime(2027, 1, 24, 12, tzinfo=timezone.utc))
    assert reminders(env) == [("UPCOMING", "2026-12"), ("UPCOMING", "2027-01")]
    from sqlalchemy.exc import IntegrityError

    with env.Session() as db:
        db.add(PaydayReminder(user_id=uid, pay_cycle="2026-12", kind="UPCOMING"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_only_verified_users_with_a_dedicated_account_get_reminders(env):
    env.make_user("a@example.com", kyc="IN_PROGRESS")
    env.make_user("b@example.com", dva=None)
    assert env.sweep(datetime(2026, 12, 24, 12, tzinfo=timezone.utc)).reminders_sent == 0


def test_payday_that_does_not_exist_in_a_short_month_is_the_last_day_of_that_month():
    assert scheduler.expected_payday(2026, 6, 31) == date(2026, 6, 30)
    assert scheduler.expected_payday(2027, 2, 31) == date(2027, 2, 28)
    assert scheduler.expected_payday(2028, 2, 30) == date(2028, 2, 29)         # leap year
    assert scheduler.expected_payday(2026, 12, 25) == date(2026, 12, 25)


# ---------------------------------------------------------------- lifecycle
def test_previous_cycle_helper_crosses_year_boundaries():
    assert split_service.previous_pay_cycle("2027-01") == "2026-12"
    assert split_service.recovery_cycles(datetime(2027, 1, 5, tzinfo=timezone.utc)) == ["2026-12", "2027-01"]


def test_scheduler_is_configured_to_never_overlap_and_to_catch_up_after_downtime():
    import asyncio

    async def inspect():
        sched = scheduler.build_scheduler(15)
        job = sched.get_job("recovery-sweep") or sched.add_job  # job is pending until start
        return sched

    sched = asyncio.run(inspect())
    (job,) = sched.get_jobs()
    assert job.max_instances == 1 and job.coalesce is True and job.misfire_grace_time == 300
    assert job.trigger.interval == timedelta(minutes=15)


def test_app_starts_and_stops_the_scheduler_with_its_lifespan(monkeypatch):
    import app.main as main

    ran = []

    async def fake_sweep():
        ran.append(1)

    monkeypatch.setattr(scheduler, "scheduled_sweep", fake_sweep)
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(jwt_secret_key="x" * 40, scheduler_enabled=True, scheduler_interval_minutes=15))
    captured = {}
    real_build = scheduler.build_scheduler

    def spy(minutes):
        captured["s"] = real_build(minutes)
        return captured["s"]

    monkeypatch.setattr(scheduler, "build_scheduler", spy)
    with TestClient(main.app):
        assert captured["s"].running is True and not scheduler.STOP.is_set()
    assert scheduler.STOP.is_set()                                                # shutdown signalled the sweep to stop


def test_scheduler_stays_off_when_disabled(monkeypatch):
    import app.main as main

    built = []
    monkeypatch.setattr(main, "get_settings", lambda: SimpleNamespace(jwt_secret_key="x" * 40, scheduler_enabled=False, scheduler_interval_minutes=15))
    monkeypatch.setattr(scheduler, "build_scheduler", lambda m: built.append(m))
    with TestClient(main.app):
        pass
    assert built == []
