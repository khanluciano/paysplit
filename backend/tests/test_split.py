from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.core.rate_limit import limiter
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType, JournalEntry, LedgerLine, LineEntryType
from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitExecution, SplitExecutionItem, SplitExecutionSource, SplitRule
from app.models.user import User
from app.services import salary_service, split_service
from app.services.ledger_service import LedgerPosting, get_account_balance_kobo, post_journal_entry
from app.services.salary_service import record_salary_inflow

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def env(monkeypatch):
    class Quiet:
        async def send_split_summary_email(self, *a, **k): ...
        async def send_salary_received_email(self, *a, **k): ...

    monkeypatch.setattr(split_service, "email_provider", Quiet())
    monkeypatch.setattr(salary_service, "email_provider", Quiet())
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    current = {"id": None}

    class H:
        pass

    h = H()
    h.Session, h.current = Session, current

    def make_user(email="a@example.com", kyc="APPROVED"):
        with Session() as db:
            u = User(full_name="Ada Obi", email=email, password_hash="x", is_email_verified=True, kyc_status=kyc)
            db.add(u)
            db.flush()
            db.add(Account(user_id=u.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
            db.commit()
            return u.id

    def make_wallet(uid, name="Rent"):
        with Session() as db:
            acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
            db.add(acc)
            db.flush()
            w = Wallet(user_id=uid, account_id=acc.id, name=name, category="Savings")
            db.add(w)
            db.commit()
            return w.id

    def make_ben(uid, name="Mum", status="ACTIVE"):
        with Session() as db:
            b = Beneficiary(user_id=uid, name=name, category="Family", bank_name="Zenith", bank_code="057",
                            account_number=str(uuid.uuid4().int)[:10], status=status)
            db.add(b)
            db.commit()
            return b.id

    seq = {"n": 0}

    def make_rule(uid, *, wallet=None, ben=None, priority=1, kind="FIXED_KOBO", value=100, status="ACTIVE", name=None, age=0):
        seq["n"] += 1
        with Session() as db:
            r = SplitRule(user_id=uid, name=name or f"rule{seq['n']}", priority=priority, rule_type=kind, value=value,
                          destination_type="WALLET" if wallet else "BENEFICIARY", target_wallet_id=wallet, beneficiary_id=ben,
                          status=status, created_at=T0 + timedelta(minutes=seq["n"] - age))
            db.add(r)
            db.commit()
            return r.id

    def pay(uid, amount, ref=None):
        with Session() as db:
            u = db.get(User, uid)
            res = record_salary_inflow(db, user=u, amount_kobo=amount, ledger_reference=ref or f"paystack:charge.success:{uuid.uuid4()}", source="PAYSTACK")
            return res.transaction_id

    def balance(uid):
        with Session() as db:
            return get_account_balance_kobo(db, split_service.salary_account(db, uid).id)

    def run(uid, trigger="MANUAL", ref=None, only=None):
        with Session() as db:
            return split_service.run_split(db, db.get(User, uid), trigger=trigger, source_reference=ref or f"manual:{uuid.uuid4()}", only_payment_ids=only)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    def override_user():
        with Session() as db:
            u = db.get(User, current["id"])
            db.expunge(u)
            return u

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_verified_user] = override_user
    limiter.reset()
    h.make_user, h.make_wallet, h.make_ben, h.make_rule, h.pay, h.balance, h.run = make_user, make_wallet, make_ben, make_rule, pay, balance, run
    with TestClient(app) as client:
        h.client = client
        yield h
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_verified_user, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


# ------------------------------------------------------------------ the core run
def test_run_moves_money_atomically_with_a_balanced_ledger(env):
    uid = env.make_user()
    wid, bid = env.make_wallet(uid), env.make_ben(uid)
    env.make_rule(uid, wallet=wid, priority=1, kind="PERCENT_OF_SALARY", value=20)       # 20% of 10,000,000 = 2,000,000
    env.make_rule(uid, ben=bid, priority=2, kind="FIXED_KOBO", value=1_500_000)
    env.pay(uid, 10_000_000)
    res = env.run(uid)
    assert res.status == "executed" and res.execution_status == "Pending"          # beneficiary money is held, not delivered
    assert env.balance(uid) == 10_000_000 - 3_500_000                              # remainder stays in the salary account
    with env.Session() as db:
        wallet = db.get(Wallet, wid)
        assert get_account_balance_kobo(db, wallet.account_id) == 2_000_000
        clearing = db.scalar(select(Account).where(Account.account_type == AccountType.CLEARING))
        assert get_account_balance_kobo(db, clearing.id) == 1_500_000
        ex = db.scalar(select(SplitExecution))
        assert (ex.salary_amount_kobo, ex.total_wallets_kobo, ex.total_beneficiaries_kobo, ex.remaining_kobo) == (10_000_000, 2_000_000, 1_500_000, 6_500_000)
        lines = db.scalars(select(LedgerLine).where(LedgerLine.journal_entry_id == ex.journal_entry_id)).all()
        assert sum(l.amount_kobo for l in lines if l.entry_type == LineEntryType.DEBIT) == sum(l.amount_kobo for l in lines if l.entry_type == LineEntryType.CREDIT) == 3_500_000
        txns = {t.kind: t for t in db.scalars(select(Transaction).where(Transaction.reference.like("spl:%"))).all()}
        assert (txns["WALLET_SPLIT"].status, txns["WALLET_SPLIT"].signed_display_kobo) == ("Success", -2_000_000)
        assert (txns["BENEFICIARY_PAYOUT"].status, txns["BENEFICIARY_PAYOUT"].amount_kobo) == ("Pending", 1_500_000)
        assert db.scalar(select(func.count()).select_from(SplitExecutionSource)) == 1
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "SPLIT_RUN")) is not None


def test_wallet_only_run_is_successful(env):
    uid = env.make_user()
    env.make_rule(uid, wallet=env.make_wallet(uid), kind="PERCENT_OF_SALARY", value=50)
    env.pay(uid, 1000)
    assert env.run(uid).execution_status == "Successful" and env.balance(uid) == 500


# ------------------------------------------------------------------ "fully affordable" = per rule, not all-or-nothing
def test_each_rule_is_judged_on_its_own_against_what_is_left(env):
    uid = env.make_user()
    w1, w2, w3, w4 = (env.make_wallet(uid, f"W{i}") for i in range(4))
    env.make_rule(uid, wallet=w1, priority=1, value=600, name="first")                          # fits: 1000 -> 400 left
    env.make_rule(uid, wallet=w2, priority=2, value=600, name="too big")                        # needs 600, only 400 left -> skipped
    env.make_rule(uid, wallet=w3, priority=3, kind="PERCENT_OF_SALARY", value=50, name="half")  # 50% of ORIGINAL 1000 = 500 > 400 -> skipped
    env.make_rule(uid, wallet=w4, priority=4, value=300, name="small")                          # fits: 400 -> 100 left
    env.pay(uid, 1000)
    res = env.run(uid)
    assert res.execution_status == "Partially Completed"                                        # some ran, some skipped
    assert env.balance(uid) == 100
    with env.Session() as db:
        items = {i.rule_name_snapshot: i for i in db.scalars(select(SplitExecutionItem)).all()}
        assert (items["first"].status, items["first"].actual_kobo) == ("Success", 600)
        assert (items["too big"].status, items["too big"].requested_kobo, items["too big"].available_kobo) == ("Skipped", 600, 400)
        assert items["too big"].skip_or_fail_reason == "Skipped — Insufficient Funds" and items["too big"].actual_kobo == 0
        assert (items["half"].status, items["half"].requested_kobo) == ("Skipped", 500)         # percentage uses the original salary
        assert (items["small"].status, items["small"].actual_kobo) == ("Success", 300)          # later rules still get their turn
        skipped_txn = db.scalar(select(Transaction).where(Transaction.status == "Skipped"))
        assert skipped_txn is not None and skipped_txn.signed_display_kobo == 0                 # recorded, but moved no money


def test_equal_priority_runs_earlier_created_rule_first(env):
    uid = env.make_user()
    early, late = env.make_wallet(uid, "Early"), env.make_wallet(uid, "Late")
    env.make_rule(uid, wallet=late, priority=1, value=700, name="late", age=0)
    env.make_rule(uid, wallet=early, priority=1, value=700, name="early", age=50)               # created earlier
    env.pay(uid, 1000)
    env.run(uid)
    with env.Session() as db:
        status = {i.rule_name_snapshot: i.status for i in db.scalars(select(SplitExecutionItem)).all()}
    assert status == {"early": "Success", "late": "Skipped"}


def test_all_rules_skipped_is_failed_moves_nothing_and_keeps_the_payment_splittable(env):
    uid = env.make_user()
    wid = env.make_wallet(uid)
    rid = env.make_rule(uid, wallet=wid, value=5000)
    env.pay(uid, 1000)
    res = env.run(uid)
    assert res.execution_status == "Failed" and env.balance(uid) == 1000
    with env.Session() as db:
        assert db.scalar(select(SplitExecution.journal_entry_id)) is None
        assert db.scalar(select(func.count()).select_from(SplitExecutionSource)) == 0       # payment NOT consumed
        db.get(SplitRule, rid).value = 400                                                  # the user fixes the rule...
        db.commit()
    assert env.run(uid).execution_status == "Successful" and env.balance(uid) == 600        # ...and Run Now works


def test_paused_and_draft_rules_and_paused_beneficiaries_do_not_receive_money(env):
    uid = env.make_user()
    ok, paused_w, draft_w = env.make_wallet(uid, "OK"), env.make_wallet(uid, "P"), env.make_wallet(uid, "D")
    ben = env.make_ben(uid, status="PAUSED")
    env.make_rule(uid, wallet=ok, priority=1, value=100)
    env.make_rule(uid, wallet=paused_w, priority=2, value=100, status="PAUSED")
    env.make_rule(uid, wallet=draft_w, priority=3, value=100, status="DRAFT")
    env.make_rule(uid, ben=ben, priority=4, value=100, name="to paused ben")
    env.pay(uid, 1000)
    env.run(uid)
    with env.Session() as db:
        items = db.scalars(select(SplitExecutionItem)).all()
        assert {i.rule_name_snapshot for i in items} == {"rule1", "to paused ben"}
        paused = next(i for i in items if i.rule_name_snapshot == "to paused ben")
        assert paused.status == "Skipped" and paused.skip_or_fail_reason == "Skipped — Destination paused"
    assert env.balance(uid) == 900


def test_never_spends_more_than_the_salary_account_really_holds(env):
    uid = env.make_user()
    env.make_rule(uid, wallet=env.make_wallet(uid), kind="PERCENT_OF_SALARY", value=100)
    env.pay(uid, 1000)
    with env.Session() as db:  # 600 leaves the salary account by some other route
        salary = split_service.salary_account(db, uid)
        funding = salary_service.get_or_create_system_funding_account(db)
        post_journal_entry(db, reference="other-spend", description="x", postings=[LedgerPosting(salary.id, "DEBIT", 600), LedgerPosting(funding.id, "CREDIT", 600)])
        db.commit()
    env.run(uid)
    assert env.balance(uid) == 0                                                            # 400 allocated, never negative
    with env.Session() as db:
        assert db.scalar(select(SplitExecution.salary_amount_kobo)) == 400


# ------------------------------------------------------------------ duplicates and concurrency
def test_same_source_reference_is_a_duplicate_and_a_payment_is_never_split_twice(env):
    uid = env.make_user()
    env.make_rule(uid, wallet=env.make_wallet(uid), value=300)
    env.pay(uid, 1000)
    first = env.run(uid, ref="manual:fixed-key")
    again = env.run(uid, ref="manual:fixed-key")
    assert first.status == "executed" and again.status == "duplicate" and again.execution_id == first.execution_id
    assert env.run(uid).status == "nothing_to_split"                                        # new key, but nothing unsplit remains
    assert env.balance(uid) == 700


def test_database_refuses_double_use_of_a_payment_and_a_second_automatic_run_per_cycle(env):
    uid = env.make_user()
    pid = env.pay(uid, 1000)
    with env.Session() as db:
        def ex(ref, trigger, cycle="2026-12"):
            e = SplitExecution(user_id=uid, trigger_type=trigger, source_reference=ref, pay_cycle=cycle, salary_amount_kobo=1,
                               remaining_kobo=1, status="Successful")
            db.add(e)
            db.flush()
            return e
        a, b = ex("r1", "MANUAL"), ex("r2", "MANUAL")                                       # many manual runs are fine
        db.add(SplitExecutionSource(execution_id=a.id, transaction_id=pid, amount_kobo=1000))
        db.commit()
        db.add(SplitExecutionSource(execution_id=b.id, transaction_id=pid, amount_kobo=1000))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        ex("a1", "AUTOMATIC")
        db.commit()
        with pytest.raises(IntegrityError):                                                 # one automatic run per user per cycle
            ex("a2", "AUTOMATIC")
            db.commit()
        db.rollback()
        ex("a3", "AUTOMATIC", cycle="2027-01")
        db.commit()                                                                         # a different cycle is fine


def test_lost_race_is_reported_as_duplicate_not_a_crash(env, monkeypatch):
    uid = env.make_user()
    env.make_rule(uid, wallet=env.make_wallet(uid), value=300)
    pid = env.pay(uid, 1000)
    assert env.run(uid, trigger="AUTOMATIC", ref=f"auto:{pid}", only=[pid]).status == "executed"
    monkeypatch.setattr(split_service, "unsplit_payments", lambda db, user_id: [db.get(Transaction, pid)])  # pretend the first looked unsplit
    res = env.run(uid, trigger="AUTOMATIC", ref="auto:other-request", only=[pid])
    assert res.status == "duplicate"
    assert env.balance(uid) == 700                                                          # nothing moved a second time


# ------------------------------------------------------------------ automatic split
def test_first_payment_of_the_cycle_is_split_and_the_next_one_is_left_alone(env):
    uid = env.make_user()
    env.make_rule(uid, wallet=env.make_wallet(uid), kind="PERCENT_OF_SALARY", value=10)
    salary = env.pay(uid, 10_000)
    bonus = env.pay(uid, 5_000)
    with env.Session() as db:
        u = db.get(User, uid)
        assert split_service.auto_split_after_credit(db, u, salary).status == "executed"
        assert split_service.auto_split_after_credit(db, u, bonus) is None                  # same cycle, not the first payment
        assert split_service.auto_split_after_credit(db, u, salary).status == "duplicate"   # redelivery
    assert env.balance(uid) == 15_000 - 1_000                                               # only the salary was split (10% of 10,000)
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(SplitExecution)) == 1
    # Run Now picks up the leftover payment when the user wants it split
    assert env.run(uid).status == "executed"
    assert env.balance(uid) == 15_000 - 1_000 - 500                                         # 10% of the 5,000 bonus


def test_auto_split_skips_unverified_users_and_users_with_no_rules(env):
    unverified = env.make_user("u@example.com", kyc="IN_PROGRESS")
    env.make_rule(unverified, wallet=env.make_wallet(unverified), value=100)
    norules = env.make_user("n@example.com")
    p1, p2 = env.pay(unverified, 1000), env.pay(norules, 1000)
    with env.Session() as db:
        assert split_service.auto_split_after_credit(db, db.get(User, unverified), p1) is None
        res = split_service.auto_split_after_credit(db, db.get(User, norules), p2)
        assert res.status == "no_active_rules"
    assert env.balance(unverified) == env.balance(norules) == 1000


def test_pay_cycle_is_the_calendar_month_in_lagos_time():
    assert split_service.pay_cycle_key(datetime(2026, 11, 30, 22, 59, tzinfo=timezone.utc)) == "2026-11"
    assert split_service.pay_cycle_key(datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc)) == "2026-12"   # already Dec 1 in Lagos
    assert split_service.pay_cycle_key(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)) == "2027-01"
    start, end = split_service.pay_cycle_bounds("2026-12")
    assert start == datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc) and end == datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------ API
def test_preview_writes_nothing_and_matches_what_run_then_does(env):
    uid = env.make_user()
    env.current["id"] = uid
    env.make_rule(uid, wallet=env.make_wallet(uid), value=400, priority=1)
    env.make_rule(uid, ben=env.make_ben(uid), value=900, priority=2)
    env.pay(uid, 1000)
    before = env.balance(uid)
    pv = env.client.get("/api/v1/allocations/preview").json()
    assert pv["canRun"] is True and pv["availableKobo"] == 1000 and pv["totalAllocatedKobo"] == 400 and pv["remainingKobo"] == 600
    assert [(l["status"], l["reason"]) for l in pv["lines"]] == [("Planned", None), ("Skipped", "Skipped — Insufficient Funds")]
    assert env.balance(uid) == before
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(SplitExecution)) == 0
        assert db.scalar(select(func.count()).select_from(JournalEntry).where(JournalEntry.reference.like("split:%"))) == 0
    what_if = env.client.get("/api/v1/allocations/preview?amountKobo=5000").json()
    assert what_if["availableKobo"] == 1000 and what_if["totalAllocatedKobo"] == 400          # capped at what the account holds
    small = env.client.get("/api/v1/allocations/preview?amountKobo=300").json()
    assert small["availableKobo"] == 300 and small["totalAllocatedKobo"] == 0 and small["remainingKobo"] == 300
    assert env.client.get("/api/v1/allocations/preview?amountKobo=0").status_code == 422
    run = env.client.post("/api/v1/allocations/run").json()
    assert run["result"] == "executed" and run["status"] == "Partially Completed"
    assert env.balance(uid) == pv["remainingKobo"]


def test_run_endpoint_requires_kyc_and_reports_nothing_to_do(env):
    uid = env.make_user(kyc="IN_PROGRESS")
    env.current["id"] = uid
    assert env.client.post("/api/v1/allocations/run").status_code == 403
    ok = env.make_user("ok@example.com")
    env.current["id"] = ok
    assert env.client.post("/api/v1/allocations/run").status_code == 409                    # no money, no rules
    env.pay(ok, 1000)
    assert env.client.post("/api/v1/allocations/run").status_code == 409                    # money but no active rule


def test_run_endpoint_idempotency_key(env):
    uid = env.make_user()
    env.current["id"] = uid
    env.make_rule(uid, wallet=env.make_wallet(uid), value=100)
    env.pay(uid, 1000)
    h = {"Idempotency-Key": "k1"}
    first = env.client.post("/api/v1/allocations/run", headers=h).json()
    again = env.client.post("/api/v1/allocations/run", headers=h).json()
    assert again["result"] == "duplicate" and again["executionId"] == first["executionId"]
    assert env.balance(uid) == 900


def test_simulated_pay_in_auto_splits_first_payment_only(env):
    uid = env.make_user()
    env.current["id"] = uid
    env.make_rule(uid, wallet=env.make_wallet(uid), kind="PERCENT_OF_SALARY", value=25)
    first = env.client.post("/api/v1/pay-in/simulate", json={"amountKobo": 8000}).json()
    assert first["autoSplit"]["result"] == "executed" and first["autoSplit"]["status"] == "Successful"
    second = env.client.post("/api/v1/pay-in/simulate", json={"amountKobo": 4000}).json()
    assert second["autoSplit"] is None                                                       # the "other payment" is left
    assert second["salaryBalanceKobo"] == 8000 - 2000 + 4000


def test_history_list_and_detail_survive_deleting_the_rule_and_wallet(env):
    uid = env.make_user()
    env.current["id"] = uid
    wid = env.make_wallet(uid, "Holiday")
    rid = env.make_rule(uid, wallet=wid, value=250, name="Trip money")
    env.pay(uid, 1000)
    exec_id = env.client.post("/api/v1/allocations/run").json()["executionId"]
    assert env.client.delete(f"/api/v1/rules/{rid}").status_code == 204                       # rule gone...
    assert env.client.delete(f"/api/v1/wallets/{wid}").status_code in (204, 409)               # ...wallet too (409 if it holds money)
    listing = env.client.get("/api/v1/allocations/history").json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == exec_id
    detail = env.client.get(f"/api/v1/allocations/history/{exec_id}").json()
    (line,) = detail["items"]
    assert (line["ruleName"], line["destinationLabel"], line["actualKobo"], line["status"]) == ("Trip money", "Holiday", 250, "Success")
    assert len(detail["sourcePaymentIds"]) == 1
    env.current["id"] = env.make_user("other@example.com")
    assert env.client.get(f"/api/v1/allocations/history/{exec_id}").status_code == 404
    assert env.client.get("/api/v1/allocations/history").json()["total"] == 0


def test_rules_list_shows_what_each_rule_allocated_this_month(env):
    uid = env.make_user()
    env.current["id"] = uid
    env.make_rule(uid, wallet=env.make_wallet(uid), value=250, name="A")
    env.make_rule(uid, wallet=env.make_wallet(uid, "B"), value=10_000, priority=2, name="B")   # will be skipped
    env.pay(uid, 1000)
    env.client.post("/api/v1/allocations/run")
    rules = {r["name"]: r["allocatedThisMonthKobo"] for r in env.client.get("/api/v1/rules").json()}
    assert rules == {"A": 250, "B": 0}


# ------------------------------------------------------------------ wallet target caps the allocation
def _set_target(env, wid, target):
    with env.Session() as db:
        db.get(Wallet, wid).target_kobo = target
        db.commit()


def _wallet_balance(env, wid):
    with env.Session() as db:
        return get_account_balance_kobo(db, db.get(Wallet, wid).account_id)


def test_allocation_over_the_wallet_target_is_capped_and_the_rest_stays_in_salary(env):
    uid = env.make_user()
    wid = env.make_wallet(uid)
    _set_target(env, wid, 10_000_000)  # target 100,000.00
    env.make_rule(uid, wallet=wid, kind="FIXED_KOBO", value=11_000_000)  # asks for 110,000.00
    env.pay(uid, 50_000_000)
    res = env.run(uid)
    assert res.status == "executed" and res.execution_status == "Successful"
    assert _wallet_balance(env, wid) == 10_000_000 and env.balance(uid) == 40_000_000
    with env.Session() as db:
        item = db.scalar(select(SplitExecutionItem))
        assert (item.requested_kobo, item.actual_kobo, item.status) == (11_000_000, 10_000_000, "Success")
        assert "target" in item.skip_or_fail_reason.lower()
        ex = db.scalar(select(SplitExecution))
        assert ex.total_wallets_kobo == 10_000_000 and ex.remaining_kobo == 40_000_000


def test_a_wallet_already_at_its_target_receives_nothing_and_the_rule_is_skipped_with_a_reason(env):
    uid = env.make_user()
    wid = env.make_wallet(uid)
    _set_target(env, wid, 10_000_000)
    env.make_rule(uid, wallet=wid, kind="FIXED_KOBO", value=11_000_000)
    env.pay(uid, 50_000_000)
    env.run(uid)
    env.pay(uid, 50_000_000)
    res = env.run(uid)
    assert res.execution_status == "Failed"  # nothing moved this time
    assert _wallet_balance(env, wid) == 10_000_000 and env.balance(uid) == 90_000_000
    with env.Session() as db:
        last = db.scalars(select(SplitExecutionItem).order_by(SplitExecutionItem.id)).all()
        skipped = [i for i in last if i.status == "Skipped"]
        assert len(skipped) == 1 and skipped[0].skip_or_fail_reason == split_service.TARGET_REACHED


def test_wallet_without_a_target_is_never_capped(env):
    uid = env.make_user()
    wid = env.make_wallet(uid)
    env.make_rule(uid, wallet=wid, kind="FIXED_KOBO", value=11_000_000)
    env.pay(uid, 50_000_000)
    env.run(uid)
    assert _wallet_balance(env, wid) == 11_000_000


def test_preview_shows_the_capped_amount(env):
    uid = env.make_user()
    wid = env.make_wallet(uid)
    _set_target(env, wid, 10_000_000)
    env.make_rule(uid, wallet=wid, kind="FIXED_KOBO", value=11_000_000)
    env.pay(uid, 50_000_000)
    with env.Session() as db:
        plan, _, _ = split_service.build_plan(db, db.get(User, uid))
    line = plan.lines[0]
    assert (line.requested_kobo, line.actual_kobo, line.status) == (11_000_000, 10_000_000, "Planned")
    assert plan.remaining_kobo == 40_000_000
