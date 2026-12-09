"""Double-entry ledger invariants, proved on a real PostgreSQL (see conftest.py)."""
from __future__ import annotations

import threading
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.api.deps import get_db
from app.core.rate_limit import limiter
from app.main import app
from app.models.ledger import Account, AccountType, JournalEntry, LedgerLine, LineEntryType
from app.models.payment import Transaction
from app.models.rule import SplitExecution, SplitRule
from app.models.user import User
from app.services import salary_service, split_service, transfer_service
from app.services.ledger_service import (
    LedgerImbalanceError,
    LedgerPosting,
    get_account_balance_kobo,
    post_journal_entry,
    validate_balanced_postings,
)
from app.services.salary_service import CLEARING_ACCOUNT_NUMBER
from app.services.transfer_service import PAYOUTS_ACCOUNT_NUMBER, process_payout, payout_reference
from tests.pg_kit import FakeTransfers, Kit, PASSWORD, settings_namespace

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
def kit(pg, monkeypatch):
    monkeypatch.setattr(transfer_service, "get_settings", lambda: settings_namespace())
    monkeypatch.setattr("app.core.security.get_settings", lambda: settings_namespace())

    def override_db():
        db = pg()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    limiter.reset()
    yield Kit(pg)
    app.dependency_overrides.pop(get_db, None)


def token(client, email):
    res = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


# ============================================================ balance, atomicity, whole-kobo money
def test_every_journal_entry_balances_and_all_accounts_sum_to_zero_after_a_full_money_journey(kit, pg):
    """Salary in -> split (wallet + two beneficiaries) -> one transfer succeeds, one fails -> everything still balances."""
    ps = FakeTransfers()
    a, b = kit.user("a@example.com"), kit.user("b@example.com")
    wa = kit.wallet(a)
    kit.rule(a, wallet=wa, value=1_000_000, priority=1)
    kit.rule(a, beneficiary=kit.beneficiary(a, "Mum"), value=2_000_000, priority=2)
    kit.rule(b, beneficiary=kit.beneficiary(b, "Dad"), value=1_500_000, priority=1)
    kit.pay(a, 10_000_000)
    kit.pay(b, 5_000_000)
    assert kit.run(a).status == "executed" and kit.run(b).status == "executed"
    with pg() as db:
        payouts = db.scalars(select(Transaction).where(Transaction.kind == "BENEFICIARY_PAYOUT").order_by(Transaction.user_id)).all()
        ids = {t.user_id: t.id for t in payouts}
    ps.status = "success"
    with pg() as db:
        assert process_payout(db, ids[a], ps).status == "settled"
    class Refuse(FakeTransfers):
        def initiate_transfer(self, **kw):
            raise __import__("app.providers.paystack", fromlist=["TransferRejected"]).TransferRejected("Account closed")
    with pg() as db:
        assert process_payout(db, ids[b], Refuse()).status == "failed"

    with pg() as db:
        unbalanced = db.execute(text("""
            SELECT journal_entry_id FROM ledger_lines GROUP BY journal_entry_id
            HAVING SUM(CASE WHEN entry_type='DEBIT' THEN amount_kobo ELSE 0 END)
                <> SUM(CASE WHEN entry_type='CREDIT' THEN amount_kobo ELSE 0 END)""")).all()
        assert unbalanced == []                                          # every single entry balances, not just the total
        per_account = db.execute(text("""
            SELECT SUM(CASE WHEN entry_type='CREDIT' THEN amount_kobo ELSE -amount_kobo END) FROM ledger_lines""")).scalar()
        assert per_account == 0                                          # conservation of money: all balances sum to zero
    d, c = kit.totals()
    assert d == c > 0
    # the named accounts tell the same story
    assert kit.balance_of(CLEARING_ACCOUNT_NUMBER) == 0                  # one sent, one returned: nothing left in limbo
    assert kit.balance_of(PAYOUTS_ACCOUNT_NUMBER) == 2_000_000           # only the successful transfer left the platform
    assert kit.salary(a) == 10_000_000 - 1_000_000 - 2_000_000
    assert kit.salary(b) == 5_000_000                                    # the failed transfer came back in full
    assert kit.wallet_balance(wa) == 1_000_000


def test_balances_are_derived_the_sql_sum_equals_the_python_property(kit, pg):
    uid = kit.user()
    kit.rule(uid, wallet=kit.wallet(uid), value=300)
    kit.pay(uid, 1_000)
    kit.pay(uid, 2_500)
    kit.run(uid)
    with pg() as db:
        acc = split_service.salary_account(db, uid)
        assert get_account_balance_kobo(db, acc.id) == acc.derived_balance_kobo == 3_500 - 300


@pytest.mark.parametrize("bad", [0, -5, 10.5, True, None, "100"])
def test_postings_must_be_positive_whole_kobo(bad):
    with pytest.raises(ValueError):
        LedgerPosting(uuid.uuid4(), "DEBIT", bad)


def test_an_unbalanced_entry_is_refused_and_leaves_nothing_behind(kit, pg):
    uid = kit.user()
    with pg() as db:
        salary = split_service.salary_account(db, uid)
        funding = salary_service.get_or_create_system_funding_account(db)
        db.commit()  # keep the system account; only the bad entry must vanish
        with pytest.raises(LedgerImbalanceError):
            post_journal_entry(db, reference="bad-1", description="x", postings=[LedgerPosting(funding.id, "DEBIT", 100), LedgerPosting(salary.id, "CREDIT", 90)])
        db.rollback()
        with pytest.raises(LedgerImbalanceError):
            validate_balanced_postings([LedgerPosting(funding.id, "DEBIT", 100)])                   # one-sided
    assert kit.count(JournalEntry, JournalEntry.reference == "bad-1") == 0 and kit.count(LedgerLine) == 0


def test_a_failure_halfway_through_a_split_rolls_everything_back(kit, pg, monkeypatch):
    uid = kit.user()
    kit.rule(uid, wallet=kit.wallet(uid), value=300)
    kit.pay(uid, 1_000)
    before = (kit.count(LedgerLine), kit.count(Transaction), kit.count(SplitExecution))
    real_add = split_service.SplitExecutionItem

    def boom(**kw):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(split_service, "SplitExecutionItem", boom)
    with pytest.raises(RuntimeError):
        kit.run(uid)
    monkeypatch.setattr(split_service, "SplitExecutionItem", real_add)
    assert (kit.count(LedgerLine), kit.count(Transaction), kit.count(SplitExecution)) == before      # all or nothing
    assert kit.salary(uid) == 1_000                                                                    # no money moved
    assert kit.run(uid).status == "executed"                                                           # and a retry works


# ============================================================ constraints only Postgres can prove
def test_postgres_check_constraints_reject_bad_rules_even_if_the_application_is_bypassed(kit, pg):
    uid = kit.user()
    wid = kit.wallet(uid)

    def insert(**over):
        base = dict(user_id=uid, name="r", priority=1, rule_type="FIXED_KOBO", value=100, destination_type="WALLET", target_wallet_id=wid)
        with pg() as db:
            db.add(SplitRule(**{**base, **over}))
            db.commit()

    for bad in ({"value": 0}, {"rule_type": "PERCENT_OF_SALARY", "value": 101}, {"priority": 11}, {"priority": 0},
                {"target_wallet_id": None}, {"beneficiary_id": kit.beneficiary(uid)}):
        with pytest.raises(IntegrityError):
            insert(**bad)


def test_the_database_rejects_an_unknown_account_type_and_a_duplicate_journal_reference(kit, pg):
    uid = kit.user()
    with pg() as db:
        with pytest.raises(DBAPIError):
            db.execute(text("INSERT INTO accounts (id, account_type, account_number, currency, created_at) "
                            "VALUES (gen_random_uuid(), 'MAGIC', 'X1', 'NGN', now())"))
        db.rollback()
    with pg() as db:
        funding = salary_service.get_or_create_system_funding_account(db)
        salary = split_service.salary_account(db, uid)
        post_journal_entry(db, reference="dup-1", description="x", postings=[LedgerPosting(funding.id, "DEBIT", 5), LedgerPosting(salary.id, "CREDIT", 5)])
        db.commit()
        with pytest.raises(Exception):
            post_journal_entry(db, reference="dup-1", description="x", postings=[LedgerPosting(funding.id, "DEBIT", 5), LedgerPosting(salary.id, "CREDIT", 5)])
        db.rollback()
    assert kit.count(JournalEntry, JournalEntry.reference == "dup-1") == 1


def test_an_account_with_ledger_history_cannot_be_deleted(kit, pg):
    uid = kit.user()
    kit.pay(uid, 100)
    with pg() as db:
        with pytest.raises(IntegrityError):
            db.execute(text("DELETE FROM accounts WHERE id = :i"), {"i": split_service.salary_account(db, uid).id})
            db.commit()


def test_one_dedicated_account_number_cannot_belong_to_two_users(kit, pg):
    a, b = kit.user("a@example.com"), kit.user("b@example.com")
    with pg() as db:
        db.get(User, a).dva_account_number = "1234567890"
        db.commit()
    with pg() as db:
        db.get(User, b).dva_account_number = "1234567890"
        with pytest.raises(IntegrityError):
            db.commit()


# ============================================================ rules: one per destination, tie-break
def test_second_rule_for_a_destination_is_a_409_via_the_api_and_a_constraint_in_the_database(kit, pg):
    uid = kit.user()
    wid, bid = kit.wallet(uid), kit.beneficiary(uid)
    with TestClient(app) as client:
        h = token(client, "a@example.com")
        body = {"name": "A", "priority": 1, "ruleType": "FIXED_KOBO", "value": 100, "destinationType": "WALLET", "targetWalletId": str(wid)}
        assert client.post("/api/v1/rules", json=body, headers=h).status_code == 201
        assert client.post("/api/v1/rules", json={**body, "name": "B"}, headers=h).status_code == 409
        ben = {"name": "C", "priority": 2, "ruleType": "FIXED_KOBO", "value": 100, "destinationType": "BENEFICIARY", "beneficiaryId": str(bid)}
        assert client.post("/api/v1/rules", json=ben, headers=h).status_code == 201
        assert client.post("/api/v1/rules", json={**ben, "name": "D"}, headers=h).status_code == 409
    with pg() as db:                                                      # the API is a courtesy; the database is the guarantee
        db.add(SplitRule(user_id=uid, name="sneaky", priority=3, rule_type="FIXED_KOBO", value=1, destination_type="WALLET", target_wallet_id=wid))
        with pytest.raises(IntegrityError):
            db.commit()


def test_concurrent_requests_for_the_same_destination_create_exactly_one_rule(kit):
    uid = kit.user()
    wid = kit.wallet(uid)
    codes: list[int] = []
    barrier = threading.Barrier(6)
    with TestClient(app) as warm:
        headers = token(warm, "a@example.com")

    def attempt(i):
        with TestClient(app) as client:
            barrier.wait()
            codes.append(client.post("/api/v1/rules", headers=headers, json={
                "name": f"r{i}", "priority": 1, "ruleType": "FIXED_KOBO", "value": 100, "destinationType": "WALLET", "targetWalletId": str(wid)}).status_code)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [201] + [409] * 5 and kit.count(SplitRule) == 1


def test_equal_priority_rules_run_earlier_created_first_with_real_timestamps(kit, pg):
    uid = kit.user()
    first, second = kit.wallet(uid, "First"), kit.wallet(uid, "Second")
    late = kit.rule(uid, wallet=second, value=700, priority=1, name="created-second")
    with pg() as db:                                                      # make the other rule genuinely older
        from datetime import timedelta
        db.get(SplitRule, late).created_at = db.get(SplitRule, late).created_at + timedelta(hours=1)
        db.commit()
    kit.rule(uid, wallet=first, value=700, priority=1, name="created-first")
    kit.pay(uid, 1_000)                                                   # only one of the two ₦7 rules fits
    kit.run(uid)
    assert kit.wallet_balance(first) == 700 and kit.wallet_balance(second) == 0


# ============================================================ concurrency: nobody can spend the same money twice
def test_two_simultaneous_run_nows_cannot_spend_the_same_salary_twice(kit):
    uid = kit.user()
    wid = kit.wallet(uid)
    kit.rule(uid, wallet=wid, value=600)
    kit.pay(uid, 1_000)
    outcomes: list[tuple[int, dict]] = []
    barrier = threading.Barrier(4)
    with TestClient(app) as warm:
        headers = token(warm, "a@example.com")

    def go(i):
        with TestClient(app) as client:
            barrier.wait()
            res = client.post("/api/v1/allocations/run", headers={**headers, "Idempotency-Key": f"k{i}"})
            outcomes.append((res.status_code, res.json()))

    threads = [threading.Thread(target=go, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(code for code, _ in outcomes) == [200, 409, 409, 409]         # exactly one run; the rest find nothing left
    assert kit.salary(uid) == 400 and kit.wallet_balance(wid) == 600
    assert kit.count(SplitExecution) == 1 and kit.totals()[0] == kit.totals()[1]


def test_two_simultaneous_moves_cannot_overdraw_a_wallet(kit):
    uid = kit.user()
    wid = kit.wallet(uid)
    kit.rule(uid, wallet=wid, value=1_000)
    kit.pay(uid, 1_000)
    kit.run(uid)                                                           # the wallet now holds 1,000
    results: list[int] = []
    barrier = threading.Barrier(4)
    with TestClient(app) as warm:
        headers = token(warm, "a@example.com")

    def move(i):
        with TestClient(app) as client:
            barrier.wait()
            results.append(client.post(f"/api/v1/wallets/{wid}/move-to-salary", headers={**headers, "Idempotency-Key": f"m{i}"}, json={"amountKobo": 700}).status_code)

    threads = [threading.Thread(target=move, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200, 400, 400, 400]                         # 4 x 700 from 1,000: exactly one fits
    assert kit.wallet_balance(wid) == 300 and kit.salary(uid) == 700 and kit.totals()[0] == kit.totals()[1]
