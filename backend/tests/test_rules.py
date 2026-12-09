from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType
from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitRule
from app.models.user import User
from app.services.allocation_engine import RuleType, build_allocation_plan
from app.services.allocation_engine import SplitRule as EngineRule


@pytest.fixture
def env():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    current = {"id": None}

    def make_user(email, kyc="APPROVED"):
        with Session() as db:
            u = User(full_name="T U", email=email, password_hash="x", is_email_verified=True, kyc_status=kyc)
            db.add(u)
            db.commit()
            return u.id

    def make_wallet(user_id, name="Rent"):
        with Session() as db:
            acc = Account(user_id=user_id, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
            db.add(acc)
            db.flush()
            w = Wallet(user_id=user_id, account_id=acc.id, name=name)
            db.add(w)
            db.commit()
            return w.id

    def make_beneficiary(user_id, acct="0123454857"):
        with Session() as db:
            b = Beneficiary(user_id=user_id, name="Funke", category="Family", bank_name="Zenith", bank_code="057", account_number=acct)
            db.add(b)
            db.commit()
            return b.id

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
    with TestClient(app) as client:
        yield client, Session, make_user, make_wallet, make_beneficiary, current
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_verified_user, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def wallet_rule(wid, **kw):
    return {"name": "Rent", "priority": 1, "ruleType": "PERCENT_OF_SALARY", "value": 20,
            "destinationType": "WALLET", "targetWalletId": str(wid), **kw}


def ben_rule(bid, **kw):
    return {"name": "Mum", "priority": 2, "ruleType": "FIXED_KOBO", "value": 5_000_000,
            "destinationType": "BENEFICIARY", "beneficiaryId": str(bid), **kw}


def test_create_list_and_defaults_to_draft(env):
    client, Session, mk_user, mk_wallet, mk_ben, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    res = client.post("/api/v1/rules", json=wallet_rule(mk_wallet(uid)))
    assert res.status_code == 201
    body = res.json()
    assert body["status"] == "DRAFT" and body["allocatedThisMonthKobo"] == 0 and body["beneficiaryId"] is None
    assert [r["id"] for r in client.get("/api/v1/rules").json()] == [body["id"]]
    with Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "RULE_CREATED")) is not None


def test_second_rule_for_same_destination_is_409_for_wallet_and_beneficiary(env):
    client, _, mk_user, mk_wallet, mk_ben, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    wid, bid = mk_wallet(uid), mk_ben(uid)
    assert client.post("/api/v1/rules", json=wallet_rule(wid)).status_code == 201
    assert client.post("/api/v1/rules", json=wallet_rule(wid, name="Again", priority=3)).status_code == 409
    assert client.post("/api/v1/rules", json=ben_rule(bid)).status_code == 201
    assert client.post("/api/v1/rules", json=ben_rule(bid, name="Again", priority=4)).status_code == 409
    assert len(client.get("/api/v1/rules").json()) == 2


def test_database_itself_rejects_duplicates_and_bad_rows(env):
    """The API pre-check is a courtesy; these are the constraints that hold under concurrent requests."""
    _, Session, mk_user, mk_wallet, mk_ben, _ = env
    uid = mk_user("a@example.com")
    wid, bid = mk_wallet(uid), mk_ben(uid)

    def row(**kw):
        base = dict(user_id=uid, name="r", priority=1, rule_type="FIXED_KOBO", value=100,
                    destination_type="WALLET", target_wallet_id=wid)
        return SplitRule(**{**base, **kw})

    with Session() as db:
        db.add(row())
        db.commit()
    for bad in (
        row(name="dup"),                                              # same wallet twice
        row(target_wallet_id=None, beneficiary_id=None),              # no destination
        row(beneficiary_id=bid),                                      # both destinations
        row(value=0, target_wallet_id=mk_wallet(uid, "x")),           # non-positive fixed
        row(rule_type="PERCENT_OF_SALARY", value=101, target_wallet_id=mk_wallet(uid, "y")),
        row(priority=11, target_wallet_id=mk_wallet(uid, "z")),
    ):
        with Session() as db:
            db.add(bad)
            with pytest.raises(IntegrityError):
                db.commit()


def test_validation(env):
    client, _, mk_user, mk_wallet, mk_ben, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    wid = mk_wallet(uid)
    bad_bodies = [
        wallet_rule(wid, value=0, ruleType="FIXED_KOBO"),
        wallet_rule(wid, value=101),
        wallet_rule(wid, value=10.5),
        wallet_rule(wid, priority=0),
        wallet_rule(wid, priority=11),
        wallet_rule(wid, name="   "),
        wallet_rule(wid, ruleType="HALF"),
        {**wallet_rule(wid), "beneficiaryId": str(uuid.uuid4())},     # both destinations
        {k: v for k, v in wallet_rule(wid).items() if k != "targetWalletId"},
        {**wallet_rule(wid), "extra": 1},
    ]
    for body in bad_bodies:
        assert client.post("/api/v1/rules", json=body).status_code == 422, body


def test_destination_must_belong_to_the_caller(env):
    client, _, mk_user, mk_wallet, mk_ben, cur = env
    owner, other = mk_user("o@example.com"), mk_user("x@example.com")
    cur["id"] = other
    assert client.post("/api/v1/rules", json=wallet_rule(mk_wallet(owner))).status_code == 404
    assert client.post("/api/v1/rules", json=ben_rule(mk_ben(owner))).status_code == 404
    assert client.post("/api/v1/rules", json=wallet_rule(uuid.uuid4())).status_code == 404


def test_kyc_gates_activation_but_not_drafts_or_edits(env):
    client, _, mk_user, mk_wallet, _, cur = env
    uid = mk_user("a@example.com", kyc="IN_PROGRESS")
    cur["id"] = uid
    wid = mk_wallet(uid)
    assert client.post("/api/v1/rules", json=wallet_rule(wid, status="ACTIVE")).status_code == 403
    rid = client.post("/api/v1/rules", json=wallet_rule(wid, status="DRAFT")).json()["id"]
    assert client.patch(f"/api/v1/rules/{rid}", json={"name": "Renamed", "value": 25}).status_code == 200
    assert client.patch(f"/api/v1/rules/{rid}", json={"status": "PAUSED"}).status_code == 200
    assert client.patch(f"/api/v1/rules/{rid}", json={"status": "ACTIVE"}).status_code == 403


def test_activate_pause_resume_when_verified(env):
    client, _, mk_user, mk_wallet, _, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    rid = client.post("/api/v1/rules", json=wallet_rule(mk_wallet(uid), status="ACTIVE")).json()["id"]
    assert client.patch(f"/api/v1/rules/{rid}", json={"status": "PAUSED"}).json()["status"] == "PAUSED"
    assert client.patch(f"/api/v1/rules/{rid}", json={"status": "ACTIVE"}).json()["status"] == "ACTIVE"
    assert [r["id"] for r in client.get("/api/v1/rules?status=PAUSED").json()] == []


def test_patch_revalidates_value_against_type_and_rejects_nulls_and_destination_change(env):
    client, _, mk_user, mk_wallet, _, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    rid = client.post("/api/v1/rules", json=wallet_rule(mk_wallet(uid))).json()["id"]
    assert client.patch(f"/api/v1/rules/{rid}", json={"value": 150}).status_code == 422       # 150% not allowed
    assert client.patch(f"/api/v1/rules/{rid}", json={"ruleType": "FIXED_KOBO"}).status_code == 200  # 20 kobo is positive
    assert client.patch(f"/api/v1/rules/{rid}", json={"ruleType": "PERCENT_OF_SALARY", "value": 500}).status_code == 422
    assert client.patch(f"/api/v1/rules/{rid}", json={"name": None}).status_code == 422
    assert client.patch(f"/api/v1/rules/{rid}", json={"targetWalletId": str(uuid.uuid4())}).status_code == 422


def test_reorder_assigns_priorities_and_validates_the_list(env):
    client, Session, mk_user, mk_wallet, mk_ben, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    a = client.post("/api/v1/rules", json=wallet_rule(mk_wallet(uid, "A"), name="A", priority=1)).json()["id"]
    b = client.post("/api/v1/rules", json=ben_rule(mk_ben(uid), name="B", priority=2)).json()["id"]
    c = client.post("/api/v1/rules", json=wallet_rule(mk_wallet(uid, "C"), name="C", priority=3)).json()["id"]
    res = client.put("/api/v1/rules/reorder", json={"ruleIds": [c, a, b]})
    assert res.status_code == 200
    assert [(r["id"], r["priority"]) for r in res.json()] == [(c, 1), (a, 2), (b, 3)]
    assert client.put("/api/v1/rules/reorder", json={"ruleIds": [a, b]}).status_code == 422          # missing one
    assert client.put("/api/v1/rules/reorder", json={"ruleIds": [a, a, b, c]}).status_code == 422     # duplicate
    assert client.put("/api/v1/rules/reorder", json={"ruleIds": [a, b, c, str(uuid.uuid4())]}).status_code == 422  # foreign
    with Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "RULES_REORDERED")) is not None


def test_reorder_with_more_than_ten_rules_caps_priority_at_ten(env):
    client, _, mk_user, mk_wallet, _, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    ids = [client.post("/api/v1/rules", json=wallet_rule(mk_wallet(uid, f"W{i}"), name=f"R{i}", priority=1)).json()["id"] for i in range(12)]
    out = client.put("/api/v1/rules/reorder", json={"ruleIds": ids}).json()
    assert [r["priority"] for r in out] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 10]


def test_other_users_rules_are_invisible(env):
    client, _, mk_user, mk_wallet, _, cur = env
    owner, other = mk_user("o@example.com"), mk_user("x@example.com")
    cur["id"] = owner
    rid = client.post("/api/v1/rules", json=wallet_rule(mk_wallet(owner))).json()["id"]
    cur["id"] = other
    assert client.get("/api/v1/rules").json() == []
    assert client.patch(f"/api/v1/rules/{rid}", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/rules/{rid}").status_code == 404
    # reorder cannot be used to touch someone else's rule
    assert client.put("/api/v1/rules/reorder", json={"ruleIds": [rid]}).status_code == 422


def test_delete_rule_then_destination_can_get_a_new_one(env):
    client, Session, mk_user, mk_wallet, _, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    wid = mk_wallet(uid)
    rid = client.post("/api/v1/rules", json=wallet_rule(wid)).json()["id"]
    assert client.delete(f"/api/v1/rules/{rid}").status_code == 204
    assert client.post("/api/v1/rules", json=wallet_rule(wid)).status_code == 201
    with Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "RULE_DELETED")) is not None


def test_deleting_a_wallet_or_beneficiary_removes_its_rule_but_keeps_history(env):
    client, Session, mk_user, mk_wallet, mk_ben, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    wid, bid = mk_wallet(uid), mk_ben(uid)
    client.post("/api/v1/rules", json=wallet_rule(wid))
    client.post("/api/v1/rules", json=ben_rule(bid))
    with Session() as db:
        db.add(Transaction(user_id=uid, reference="t1", kind="WALLET_SPLIT", destination_label="Rent", wallet_id=wid,
                           status="Success", amount_kobo=10, signed_display_kobo=10))
        db.commit()
    assert client.delete(f"/api/v1/wallets/{wid}").status_code == 204
    assert client.delete(f"/api/v1/beneficiaries/{bid}").status_code == 204
    with Session() as db:
        assert db.scalar(select(SplitRule.id).where(SplitRule.target_wallet_id == wid)) is None
        assert db.scalar(select(Transaction.destination_label)) == "Rent"


def test_engine_breaks_priority_ties_by_created_at_then_id():
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def rule(id_, created):
        return EngineRule(id=id_, name=id_, priority=1, rule_type=RuleType.FIXED_KOBO, value=600, beneficiary_ref=id_, created_at=created)

    # Only 1000 kobo available: the earlier-created rule must win, whatever order the list arrives in.
    late, early = rule("late", t0 + timedelta(days=1)), rule("early", t0)
    plan = build_allocation_plan(1000, [late, early])
    assert [a.rule_id for a in plan.allocated] == ["early"]
    assert [s.rule_id for s in plan.skipped] == ["late"]
    assert build_allocation_plan(1000, [early, late]).allocated == plan.allocated
    # identical timestamps fall back to id, so the result is still deterministic
    same_a, same_b = rule("a", t0), rule("b", t0)
    assert [a.rule_id for a in build_allocation_plan(1000, [same_b, same_a]).allocated] == ["a"]
    # priority still beats age
    prio = EngineRule(id="p2", name="p2", priority=2, rule_type=RuleType.FIXED_KOBO, value=600, created_at=t0 - timedelta(days=9))
    assert [a.rule_id for a in build_allocation_plan(1000, [prio, late]).allocated] == ["late"]


def test_bootstrap_returns_the_users_real_rules_in_execution_order(env):
    client, Session, mk_user, mk_wallet, mk_ben, cur = env
    uid = mk_user("a@example.com")
    cur["id"] = uid
    a = client.post("/api/v1/rules", json=wallet_rule(mk_wallet(uid, "A"), name="Second", priority=2)).json()
    b = client.post("/api/v1/rules", json=ben_rule(mk_ben(uid), name="First", priority=1)).json()
    rules = client.get("/api/v1/bootstrap").json()["rules"]
    assert [(r["name"], r["priority"]) for r in rules] == [("First", 1), ("Second", 2)]
    assert {r["id"] for r in rules} == {a["id"], b["id"]} and rules[0]["status"] == "DRAFT"
