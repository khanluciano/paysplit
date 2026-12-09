from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.core.rate_limit import limiter
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType, LedgerLine
from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitRule
from app.models.user import Notification, User
from app.services import salary_service, split_service, statement_service
from app.services.ledger_service import LedgerPosting, post_journal_entry
from app.services.salary_service import record_salary_inflow, get_or_create_system_funding_account

UTC = timezone.utc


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

    def make_user(email="a@example.com", name="Ada Obi"):
        with Session() as db:
            u = User(full_name=name, email=email, password_hash="x", is_email_verified=True, kyc_status="APPROVED")
            db.add(u)
            db.flush()
            db.add(Account(user_id=u.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
            db.commit()
            return u.id

    def wallet(uid, name="Rent"):
        with Session() as db:
            acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
            db.add(acc)
            db.flush()
            w = Wallet(user_id=uid, account_id=acc.id, name=name, category="Savings")
            db.add(w)
            db.commit()
            return w.id

    def ben(uid, name="Mum"):
        with Session() as db:
            b = Beneficiary(user_id=uid, name=name, category="Family", bank_name="Zenith", bank_code="057", account_number="0123454857")
            db.add(b)
            db.commit()
            return b.id

    def rule(uid, *, w=None, b=None, value=100, priority=1, name="rule"):
        with Session() as db:
            r = SplitRule(user_id=uid, name=name, priority=priority, rule_type="FIXED_KOBO", value=value,
                          destination_type="WALLET" if w else "BENEFICIARY", target_wallet_id=w, beneficiary_id=b, status="ACTIVE")
            db.add(r)
            db.commit()
            return r.id

    def pay(uid, amount, when=None, ref=None):
        with Session() as db:
            res = record_salary_inflow(db, user=db.get(User, uid), amount_kobo=amount,
                                       ledger_reference=ref or f"paystack:charge.success:{uuid.uuid4()}", source="PAYSTACK",
                                       provider_reference="PSK-" + uuid.uuid4().hex[:6])
            if when is not None:
                db.get(Transaction, res.transaction_id).created_at = when
                for line in db.scalars(select(LedgerLine).join(Transaction, Transaction.journal_entry_id == LedgerLine.journal_entry_id).where(Transaction.id == res.transaction_id)).all():
                    line.created_at = when
                db.commit()
            return res.transaction_id

    def run(uid):
        with Session() as db:
            return split_service.run_split(db, db.get(User, uid), trigger="MANUAL", source_reference=f"manual:{uuid.uuid4()}")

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
    h.make_user, h.wallet, h.ben, h.rule, h.pay, h.run = make_user, wallet, ben, rule, pay, run
    with TestClient(app) as client:
        h.client = client
        yield h
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_verified_user, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def as_user(env, uid):
    env.current["id"] = uid


# ================================================================= list / filter / search
def test_list_is_paginated_newest_first_and_scoped_to_the_caller(env):
    me, other = env.make_user(), env.make_user("o@example.com")
    for i in range(5):
        env.pay(me, 1000 + i, datetime(2026, 1, 1 + i, 9, tzinfo=UTC))
    env.pay(other, 999)
    as_user(env, me)
    page1 = env.client.get("/api/v1/transactions?pageSize=2").json()
    assert page1["total"] == 5 and [t["amountKobo"] for t in page1["items"]] == [1004, 1003]
    page3 = env.client.get("/api/v1/transactions?pageSize=2&page=3").json()
    assert [t["amountKobo"] for t in page3["items"]] == [1000]
    assert all(t["amountKobo"] != 999 for p in range(1, 4) for t in env.client.get(f"/api/v1/transactions?pageSize=2&page={p}").json()["items"])
    first = page1["items"][0]
    assert {"reference", "providerReference", "dateIso", "signedDisplayKobo", "feeKobo", "destinationLabel", "kind", "status"} <= set(first)


def test_filters_kind_status_wallet_beneficiary_and_date_range(env):
    uid = env.make_user()
    w, b = env.wallet(uid), env.ben(uid)
    env.rule(uid, w=w, value=1000, priority=1)
    env.rule(uid, b=b, value=2000, priority=2)
    env.rule(uid, w=env.wallet(uid, "Huge"), value=999_999, priority=3, name="huge")      # will be skipped
    env.pay(uid, 100_000)
    env.run(uid)
    as_user(env, uid)
    get = lambda qs: env.client.get(f"/api/v1/transactions?{qs}").json()
    assert get("kind=SALARY_INFLOW")["total"] == 1
    assert {t["kind"] for t in get("kind=WALLET_SPLIT,BENEFICIARY_PAYOUT")["items"]} == {"WALLET_SPLIT", "BENEFICIARY_PAYOUT"}
    assert get("status=Pending")["total"] == 1 and get("status=Skipped")["total"] == 1 and get("status=Success")["total"] == 2
    assert get(f"walletId={w}")["total"] == 1 and get(f"beneficiaryId={b}")["total"] == 1
    today = datetime.now(timezone(timedelta(hours=1))).date()
    assert get(f"from={today}&to={today}")["total"] == 4
    assert get(f"from={today + timedelta(days=1)}")["total"] == 0


def test_date_range_is_inclusive_and_uses_lagos_days(env):
    uid = env.make_user()
    env.pay(uid, 111, datetime(2026, 11, 30, 23, 30, tzinfo=UTC))     # already Dec 1 in Lagos
    env.pay(uid, 222, datetime(2026, 11, 30, 22, 30, tzinfo=UTC))     # still Nov 30 in Lagos
    as_user(env, uid)
    dec1 = env.client.get("/api/v1/transactions?from=2026-12-01&to=2026-12-01").json()
    nov30 = env.client.get("/api/v1/transactions?from=2026-11-30&to=2026-11-30").json()
    assert [t["amountKobo"] for t in dec1["items"]] == [111] and [t["amountKobo"] for t in nov30["items"]] == [222]


def test_search_matches_reference_label_and_provider_reference_and_wildcards_are_literal(env):
    uid = env.make_user()
    env.pay(uid, 500, ref="paystack:charge.success:alpha_one")
    env.pay(uid, 600, ref="paystack:charge.success:100%_real")
    env.pay(uid, 700, ref="paystack:charge.success:other")
    as_user(env, uid)
    get = lambda q: env.client.get("/api/v1/transactions", params={"q": q}).json()["total"]
    assert get("ALPHA") == 1                       # case-insensitive
    assert get("Salary Account") == 3              # destination label
    assert get("100%_real") == 1                   # % and _ are matched literally...
    assert get("%") == 1 and get("_") == 2         # ...not as wildcards ('%' only in one reference; '_' in two)
    assert get("nothing-like-this") == 0


def test_list_validation(env):
    as_user(env, env.make_user())
    for qs in ("kind=NOPE", "status=Maybe", "from=2026-12-05&to=2026-12-01", "pageSize=101", "page=0", "from=not-a-date", "walletId=xyz"):
        assert env.client.get(f"/api/v1/transactions?{qs}").status_code == 422, qs
    assert env.client.get("/api/v1/transactions", params={"q": "x" * 101}).status_code == 422


# ================================================================= detail
def test_detail_explains_source_destination_rule_run_and_failures(env):
    uid = env.make_user()
    w, b = env.wallet(uid, "Holiday"), env.ben(uid, "Mum")
    env.rule(uid, w=w, value=1000, priority=1, name="Trip")
    env.rule(uid, b=b, value=2000, priority=2, name="Allowance")
    env.rule(uid, w=env.wallet(uid, "Huge"), value=999_999, priority=3, name="Too big")
    env.pay(uid, 100_000)
    env.run(uid)
    as_user(env, uid)
    items = {t["kind"] + t["status"]: t for t in env.client.get("/api/v1/transactions").json()["items"]}
    inflow = env.client.get(f"/api/v1/transactions/{items['SALARY_INFLOWSuccess']['id']}").json()
    assert (inflow["source"], inflow["destination"], inflow["receiptAvailable"]) == ("Employer / bank transfer", "Salary Account", True)
    split = env.client.get(f"/api/v1/transactions/{items['WALLET_SPLITSuccess']['id']}").json()
    assert (split["source"], split["destination"], split["ruleName"]) == ("Salary Account", "Wallet: Holiday", "Trip")
    assert split["executionId"] and split["executionStatus"] == "Pending"
    payout = env.client.get(f"/api/v1/transactions/{items['BENEFICIARY_PAYOUTPending']['id']}").json()
    assert payout["destination"] == "Mum (••••4857)" and "0123454857" not in str(payout) and payout["receiptAvailable"] is False
    skipped = env.client.get(f"/api/v1/transactions/{items['WALLET_SPLITSkipped']['id']}").json()
    assert "Insufficient Funds" in skipped["failureReason"] and skipped["receiptAvailable"] is False


def test_detail_is_private(env):
    owner, other = env.make_user(), env.make_user("o@example.com")
    tid = env.pay(owner, 500)
    as_user(env, other)
    assert env.client.get(f"/api/v1/transactions/{tid}").status_code == 404
    assert env.client.get(f"/api/v1/transactions/{tid}/receipt.pdf").status_code == 404
    assert env.client.get(f"/api/v1/transactions/{uuid.uuid4()}").status_code == 404


# ================================================================= receipts
def test_receipt_pdf_only_for_successful_transactions(env):
    uid = env.make_user()
    b = env.ben(uid)
    env.rule(uid, b=b, value=1000)
    env.pay(uid, 50_000)
    env.run(uid)
    as_user(env, uid)
    items = {t["kind"] + t["status"]: t["id"] for t in env.client.get("/api/v1/transactions").json()["items"]}
    ok = env.client.get(f"/api/v1/transactions/{items['SALARY_INFLOWSuccess']}/receipt.pdf")
    assert ok.status_code == 200 and ok.content.startswith(b"%PDF") and ok.headers["content-type"] == "application/pdf"
    assert "attachment" in ok.headers["content-disposition"] and ok.headers["cache-control"] == "no-store"
    assert env.client.get(f"/api/v1/transactions/{items['BENEFICIARY_PAYOUTPending']}/receipt.pdf").status_code == 409


def test_receipt_filename_cannot_carry_path_or_header_tricks():
    from app.services.receipt_service import receipt_filename

    for nasty in ("../../etc/passwd", 'a"b\r\nSet-Cookie: x', "ref with spaces/and:colons"):
        name = receipt_filename(nasty)
        assert name.startswith("receipt-") and name.endswith(".pdf")
        assert not any(ch in name for ch in '/\\"\r\n: ')


# ================================================================= statements
def make_statement_data(env):
    uid = env.make_user()
    w, b = env.wallet(uid), env.ben(uid)
    env.rule(uid, w=w, value=2_000, priority=1)
    env.rule(uid, b=b, value=3_000, priority=2)
    env.pay(uid, 10_000, datetime(2026, 11, 20, 9, tzinfo=UTC))          # before the statement period
    env.pay(uid, 50_000, datetime(2026, 12, 2, 9, tzinfo=UTC))           # inside
    return uid


def parse_csv(content: bytes):
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def test_statement_reconciles_with_the_ledger_opening_plus_in_minus_out_equals_closing(env):
    uid = make_statement_data(env)
    env.run(uid)                                                         # a split run today (inside Dec): money out
    as_user(env, uid)
    today = datetime.now(timezone(timedelta(hours=1))).date()
    res = env.client.get(f"/api/v1/statements/export?format=csv&from=2026-12-01&to={today}")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv") and "attachment" in res.headers["content-disposition"]
    rows = parse_csv(res.content)
    assert rows[0] == ["Date (Lagos)", "Reference", "Description", "Money in (NGN)", "Money out (NGN)", "Balance (NGN)"]
    opening, closing, totals = rows[1], rows[-2], rows[-1]
    assert opening[2] == "Opening balance" and opening[5] == "100.00"    # the Nov payment: ₦100.00 = 10,000 kobo
    assert closing[2] == "Closing balance" and totals[2] == "Totals"
    money_in, money_out = float(totals[3]), float(totals[4])
    assert float(opening[5]) + money_in - money_out == pytest.approx(float(closing[5]))
    body = rows[2:-2]
    running = float(opening[5])
    for r in body:                                                        # every printed balance is the running ledger balance
        running += float(r[3] or 0) - float(r[4] or 0)
        assert float(r[5]) == pytest.approx(running)
    with env.Session() as db:                                             # and it equals the real derived balance
        assert round(float(closing[5]) * 100) == salary_service.salary_balance_kobo(db, uid)
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "STATEMENT_EXPORTED")) is not None


def test_statement_period_filters_and_an_empty_period_still_balances(env):
    uid = make_statement_data(env)
    as_user(env, uid)
    jan = parse_csv(env.client.get("/api/v1/statements/export?from=2027-01-01&to=2027-01-31").content)
    assert [r[2] for r in jan[1:]] == ["Opening balance", "Closing balance", "Totals"] and jan[1][5] == jan[2][5] == "600.00"
    nov = parse_csv(env.client.get("/api/v1/statements/export?from=2026-11-01&to=2026-11-30").content)
    assert nov[1][5] == "0.00" and nov[-2][5] == "100.00" and len(nov) == 5          # 1 payment line in November


def test_csv_neutralises_spreadsheet_formulas(env):
    uid = env.make_user()
    with env.Session() as db:
        salary = split_service.salary_account(db, uid)
        funding = get_or_create_system_funding_account(db)
        post_journal_entry(db, reference="=cmd|' /C calc'!A0", description='=HYPERLINK("http://evil","click")',
                           postings=[LedgerPosting(funding.id, "DEBIT", 500), LedgerPosting(salary.id, "CREDIT", 500)])
        db.commit()
    as_user(env, uid)
    today = datetime.now(timezone(timedelta(hours=1))).date()
    rows = parse_csv(env.client.get(f"/api/v1/statements/export?from={today}&to={today}").content)
    line = rows[2]
    assert line[1].startswith("'=") and line[2].startswith("'=")          # defused: Excel shows text, never runs it
    assert not any(c.startswith(("=", "+", "@")) for r in rows for c in r[:3])


def test_statement_pdf_builds_even_with_markup_and_unicode_in_descriptions(env):
    uid = env.make_user()
    with env.Session() as db:
        salary = split_service.salary_account(db, uid)
        funding = get_or_create_system_funding_account(db)
        post_journal_entry(db, reference="r<b>1</b>&x", description="<para>Ñandi & <b>bold</b></para> ₦", postings=[
            LedgerPosting(funding.id, "DEBIT", 500), LedgerPosting(salary.id, "CREDIT", 500)])
        db.commit()
    as_user(env, uid)
    res = env.client.get("/api/v1/statements/export?format=pdf")
    assert res.status_code == 200 and res.content.startswith(b"%PDF") and res.headers["content-type"] == "application/pdf"


def test_statement_validation_limits_and_integrity_check(env, monkeypatch):
    uid = make_statement_data(env)
    as_user(env, uid)
    get = lambda qs: env.client.get(f"/api/v1/statements/export?{qs}")
    assert get("format=xml").status_code == 422
    assert get("from=2026-12-10&to=2026-12-01").status_code == 422
    assert get("from=2024-01-01&to=2026-01-01").status_code == 422        # longer than a year
    assert get("from=nope").status_code == 422
    monkeypatch.setattr(statement_service, "MAX_STATEMENT_ROWS", 0)
    assert get("from=2026-11-01&to=2026-12-31").status_code == 413        # too many rows for one statement
    monkeypatch.setattr(statement_service, "MAX_STATEMENT_ROWS", 5000)
    real, calls = statement_service._signed_sum, {"n": 0}

    def drift(*a, **k):
        calls["n"] += 1
        return real(*a, **k) + (1 if calls["n"] == 2 else 0)               # the independent check disagrees by 1 kobo

    monkeypatch.setattr(statement_service, "_signed_sum", drift)
    assert get("from=2026-11-01&to=2026-12-31").status_code == 500        # refuses to print a statement that does not reconcile


# ================================================================= cash flow
def month_start(key):
    return split_service.pay_cycle_bounds(key)[0] + timedelta(days=2)


def test_cash_flow_groups_by_month_and_keeps_internal_moves_out_of_income(env):
    uid = env.make_user()
    this_month, last_month = split_service.current_pay_cycle(), split_service.previous_pay_cycle(split_service.current_pay_cycle())
    w, b = env.wallet(uid), env.ben(uid)
    env.pay(uid, 100_000, month_start(last_month))
    env.pay(uid, 40_000)
    env.rule(uid, w=w, value=10_000, priority=1)
    env.rule(uid, b=b, value=5_000, priority=2)
    env.run(uid)
    with env.Session() as db:                                             # an internal move back + a payment 13 months ago
        db.add(Transaction(user_id=uid, reference="back1", kind="WALLET_TO_SALARY", destination_label="x", status="Success", amount_kobo=777, signed_display_kobo=777))
        db.add(Transaction(user_id=uid, reference="old1", kind="SALARY_INFLOW", destination_label="x", status="Success", amount_kobo=999_999,
                           signed_display_kobo=999_999, created_at=datetime.now(UTC) - timedelta(days=400)))
        db.commit()
    as_user(env, uid)
    data = env.client.get("/api/v1/analytics/cash-flow?range=6M").json()
    assert len(data["months"]) == 6 and data["months"][-1]["month"] == this_month and data["months"][-2]["month"] == last_month
    cur, prev = data["months"][-1], data["months"][-2]
    assert prev["salaryReceivedKobo"] == 100_000 and cur["salaryReceivedKobo"] == 40_000
    assert (cur["toWalletsKobo"], cur["toBeneficiariesKobo"], cur["pendingToBeneficiariesKobo"]) == (10_000, 0, 5_000)   # pending is NOT 'sent'
    assert cur["movedBackToSalaryKobo"] == 777
    assert data["totals"]["salaryReceivedKobo"] == 140_000 and 999_999 not in (data["totals"]["salaryReceivedKobo"],)   # old data excluded
    assert data["totals"]["distributedKobo"] == 10_000 and data["totals"]["pendingKobo"] == 5_000
    assert data["totals"]["paymentsReceived"] == 2 and data["totals"]["runsTotal"] == 1 and data["totals"]["runsSuccessful"] == 0
    assert len(env.client.get("/api/v1/analytics/cash-flow?range=12M").json()["months"]) == 12
    assert env.client.get("/api/v1/analytics/cash-flow?range=3M").status_code == 422


def test_cash_flow_is_empty_but_well_formed_for_a_new_user(env):
    as_user(env, env.make_user())
    data = env.client.get("/api/v1/analytics/cash-flow").json()
    assert len(data["months"]) == 6 and all(m["salaryReceivedKobo"] == 0 for m in data["months"]) and data["totals"]["runsTotal"] == 0


# ================================================================= notifications
def test_notifications_list_unread_count_and_read_all_only_touch_the_callers_own(env):
    me, other = env.make_user(), env.make_user("o@example.com")
    with env.Session() as db:
        for i in range(5):
            db.add(Notification(user_id=me, title=f"n{i}", body="b", created_at=datetime(2026, 12, 1 + i, tzinfo=UTC), read=(i == 0)))
        db.add(Notification(user_id=other, title="theirs", body="b"))
        db.commit()
    as_user(env, me)
    page = env.client.get("/api/v1/notifications?pageSize=3").json()
    assert page["total"] == 5 and page["unreadCount"] == 4 and [n["title"] for n in page["items"]] == ["n4", "n3", "n2"]
    assert env.client.get("/api/v1/notifications?unreadOnly=true").json()["total"] == 4
    assert env.client.post("/api/v1/notifications/read-all").json() == {"updated": 4}
    assert env.client.post("/api/v1/notifications/read-all").json() == {"updated": 0}        # idempotent
    assert env.client.get("/api/v1/notifications").json()["unreadCount"] == 0
    with env.Session() as db:
        assert db.scalar(select(Notification.read).where(Notification.title == "theirs")) is False   # not touched
    assert env.client.get("/api/v1/notifications?pageSize=101").status_code == 422


def test_history_has_an_index_for_user_and_time():
    assert "ix_transactions_user_created" in {ix.name for ix in Transaction.__table__.indexes}
