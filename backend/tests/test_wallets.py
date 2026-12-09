from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType, LedgerLine
from app.models.payment import Transaction, Wallet
from app.models.user import User
from app.services.ledger_service import credit_inflow_to_ledger
from app.models.ledger import JournalEntry


@pytest.fixture
def env():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    current: dict = {"id": None}

    def make_user(email: str, kyc: str = "APPROVED") -> uuid.UUID:
        with Session() as db:
            user = User(full_name="Test User", email=email, password_hash="x", is_email_verified=True, kyc_status=kyc)
            db.add(user)
            db.flush()
            db.add(
                Account(
                    user_id=user.id,
                    account_type=AccountType.SALARY,
                    account_number="PS" + uuid.uuid4().hex[:18],
                )
            )
            db.commit()
            return user.id

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    def override_user():
        with Session() as db:
            user = db.get(User, current["id"])
            db.expunge(user)
            return user

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_verified_user] = override_user
    with TestClient(app) as client:
        yield client, Session, make_user, current
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_verified_user, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def fund_wallet(Session, wallet_id: str, amount: int) -> None:
    """Simulate a split landing money in the wallet (Story 10 will do this for real)."""
    with Session() as db:
        wallet = db.get(Wallet, uuid.UUID(wallet_id))
        clearing = Account(account_type=AccountType.CLEARING, account_number="CL" + uuid.uuid4().hex[:18])
        db.add(clearing)
        db.flush()
        credit_inflow_to_ledger(
            db_session=db,
            reference=f"fund-{uuid.uuid4()}",
            clearing_account_id=clearing.id,
            destination_account_id=wallet.account_id,
            amount_kobo=amount,
            description="test funding",
            journal_entry_model=JournalEntry,
            ledger_line_model=LedgerLine,
        )


def create_wallet(client, **overrides):
    body = {"name": "Rent", "category": "Housing", "targetKobo": 5_000_000, "color": "blue"}
    body.update(overrides)
    return client.post("/api/v1/wallets", json=body)


def test_create_and_list_wallet(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com")
    created = create_wallet(client)
    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "Rent" and body["balanceKobo"] == 0 and body["targetKobo"] == 5_000_000
    listed = client.get("/api/v1/wallets").json()
    assert [w["id"] for w in listed] == [body["id"]]
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Account).where(Account.account_type == AccountType.SAVINGS_WALLET)) == 1
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "WALLET_CREATED")) is not None


def test_create_rejects_bad_input(env):
    client, _, make_user, current = env
    current["id"] = make_user("a@example.com")
    assert create_wallet(client, name="   ").status_code == 422
    assert create_wallet(client, targetKobo=-5).status_code == 422
    assert create_wallet(client, targetKobo=10.5).status_code == 422
    assert create_wallet(client, color="pink").status_code == 422


def test_balances_derived_from_ledger(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com")
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 800_000)
    wallet = client.get("/api/v1/wallets").json()[0]
    assert wallet["balanceKobo"] == 800_000
    assert wallet["totalAllocatedKobo"] == 800_000
    assert wallet["totalMovedBackKobo"] == 0


def test_update_wallet_partial_and_clear_target(env):
    client, _, make_user, current = env
    current["id"] = make_user("a@example.com")
    wid = create_wallet(client).json()["id"]
    patched = client.patch(f"/api/v1/wallets/{wid}", json={"name": "New Rent", "color": "red"}).json()
    assert patched["name"] == "New Rent" and patched["color"] == "red"
    assert patched["category"] == "Housing" and patched["targetKobo"] == 5_000_000
    cleared = client.patch(f"/api/v1/wallets/{wid}", json={"targetKobo": None}).json()
    assert cleared["targetKobo"] is None
    assert client.patch(f"/api/v1/wallets/{wid}", json={"name": None}).status_code == 422
    assert client.patch(f"/api/v1/wallets/{wid}", json={"balanceKobo": 5}).status_code == 422


def test_delete_with_balance_returns_409(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com")
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 100)
    assert client.delete(f"/api/v1/wallets/{wid}").status_code == 409
    assert len(client.get("/api/v1/wallets").json()) == 1


def test_delete_empty_wallet_keeps_history(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com")
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 1_000)
    assert client.post(f"/api/v1/wallets/{wid}/move-to-salary", json={"amountKobo": 1_000}).status_code == 200
    assert client.delete(f"/api/v1/wallets/{wid}").status_code == 204
    assert client.get("/api/v1/wallets").json() == []
    with Session() as db:
        txn = db.scalar(select(Transaction))
        assert txn is not None and txn.wallet_id is None and txn.destination_label == "Rent"
        # ledger lines (and the account they point to) survive
        assert db.scalar(select(func.count()).select_from(LedgerLine)) >= 2


def test_move_to_salary_posts_balanced_entry(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com")
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 500_000)
    res = client.post(f"/api/v1/wallets/{wid}/move-to-salary", json={"amountKobo": 200_000})
    assert res.status_code == 200
    body = res.json()
    assert body["wallet"]["balanceKobo"] == 300_000
    assert body["wallet"]["totalMovedBackKobo"] == 200_000
    assert body["salaryBalanceKobo"] == 200_000
    with Session() as db:
        txn = db.scalar(select(Transaction))
        assert txn.kind == "WALLET_TO_SALARY" and txn.amount_kobo == 200_000 and txn.journal_entry_id
        lines = db.scalars(select(LedgerLine).where(LedgerLine.journal_entry_id == txn.journal_entry_id)).all()
        debit = sum(l.amount_kobo for l in lines if l.entry_type.value == "DEBIT")
        credit = sum(l.amount_kobo for l in lines if l.entry_type.value == "CREDIT")
        assert debit == credit == 200_000


def test_move_validation_and_balance_limit(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com")
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 1_000)
    url = f"/api/v1/wallets/{wid}/move-to-salary"
    assert client.post(url, json={"amountKobo": 0}).status_code == 422
    assert client.post(url, json={"amountKobo": -1}).status_code == 422
    assert client.post(url, json={"amountKobo": 10.5}).status_code == 422
    assert client.post(url, json={"amountKobo": 1_001}).status_code == 400
    assert client.get("/api/v1/wallets").json()[0]["balanceKobo"] == 1_000


def test_move_requires_approved_kyc(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com", kyc="IN_PROGRESS")
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 1_000)
    res = client.post(f"/api/v1/wallets/{wid}/move-to-salary", json={"amountKobo": 100})
    assert res.status_code == 403
    assert client.get("/api/v1/wallets").json()[0]["balanceKobo"] == 1_000


def test_idempotency_key_prevents_double_move(env):
    client, Session, make_user, current = env
    current["id"] = make_user("a@example.com")
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 1_000)
    url = f"/api/v1/wallets/{wid}/move-to-salary"
    first = client.post(url, json={"amountKobo": 400}, headers={"Idempotency-Key": "abc"})
    second = client.post(url, json={"amountKobo": 400}, headers={"Idempotency-Key": "abc"})
    assert first.status_code == second.status_code == 200
    assert first.json()["transactionId"] == second.json()["transactionId"]
    assert client.get("/api/v1/wallets").json()[0]["balanceKobo"] == 600


def test_user_cannot_touch_another_users_wallet(env):
    client, Session, make_user, current = env
    owner = make_user("owner@example.com")
    intruder = make_user("intruder@example.com")
    current["id"] = owner
    wid = create_wallet(client).json()["id"]
    fund_wallet(Session, wid, 1_000)
    current["id"] = intruder
    assert client.get("/api/v1/wallets").json() == []
    assert client.patch(f"/api/v1/wallets/{wid}", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/wallets/{wid}").status_code == 404
    assert client.post(f"/api/v1/wallets/{wid}/move-to-salary", json={"amountKobo": 1}).status_code == 404
    assert client.get("/api/v1/wallets/" + str(uuid.uuid4())).status_code in (404, 405)
