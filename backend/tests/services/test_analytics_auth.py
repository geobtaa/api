"""Access boundary tests using a real SQL repository and in-memory Redis adapter."""

import time
from urllib.parse import parse_qs, urlsplit

import pytest
import redis
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.pool import StaticPool

from app.api.v1.endpoint_modules.analytics_reports import router as reports_router
from app.api.v1.endpoint_modules.application_auth import router
from app.services import application_auth as auth
from app.services import auth_membership as membership
from app.services import cilogon
from app.services.feedback_service import FeedbackDeliveryUnavailable
from db.auth_models import audit, invitations, metadata, users


class MemoryStore:
    def __init__(self):
        self.values = {}
        self.expiries = {}

    def set(self, key, value, ex):
        self.values[key] = value
        self.expiries[key] = time.time() + ex

    def get(self, key):
        if self.expiries.get(key, 0) <= time.time():
            self.delete(key)
        return self.values.get(key)

    def getdel(self, key):
        value = self.get(key)
        self.delete(key)
        return value

    def delete(self, key):
        self.values.pop(key, None)

    def eval(self, script, numkeys, key, ttl):
        n = int(self.get(key) or 0) + 1
        self.set(key, str(n), ttl)
        return n


@pytest.fixture
def setup(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    metadata.create_all(engine)
    store = MemoryStore()
    monkeypatch.setattr(auth, "engine", lambda: engine)
    monkeypatch.setattr(auth, "store", lambda: store)
    monkeypatch.setenv("AUTH_NAMESPACE", "test")
    monkeypatch.setenv("AUTH_BASE_URL", "https://testserver")
    monkeypatch.setenv("AUTH_EMAIL_FROM", "test@example.org")
    monkeypatch.setenv("CILOGON_CLIENT_ID", "test-client")
    monkeypatch.setenv("CILOGON_CLIENT_SECRET", "test-secret")
    messages = []
    monkeypatch.setattr(
        membership, "deliver_email", lambda msg, mode: messages.append(msg) or {"sent": True}
    )
    monkeypatch.setattr(
        cilogon,
        "authorization_url",
        lambda flow, state: "https://cilogon.org/authorize?state=" + state,
    )
    monkeypatch.setattr(
        cilogon,
        "exchange",
        lambda code, flow: {
            "iss": cilogon.ISSUER,
            "sub": "person-1",
            "idp": "urn:campus:example",
        },
    )
    app = FastAPI()
    app.include_router(router)
    app.include_router(reports_router)

    @app.get("/reports", dependencies=[Depends(auth.require_permission("analytics:view"))])
    def reports():
        return {"private": True}

    @app.get("/admin", dependencies=[Depends(auth.require_permission("resources:write"))])
    def admin():
        return {}

    client = TestClient(
        app, base_url="https://testserver", headers={"Origin": "https://testserver"}
    )
    yield client, engine, store, messages
    engine.dispose()


def invite(setup):
    client, _, _, messages = setup
    result = membership.send_invitation("member@example.edu", "urn:campus:example", "maintainer")
    url = messages[-1].get_content().split("Open ")[1].split("\n")[0]
    token = parse_qs(urlsplit(url).query)["token"][0]
    assert client.post("/auth/invite", json={"token": token}).status_code == 200
    return result, token


def start(client, next="/analytics"):
    response = client.post("/auth/cilogon/start", json={"next": next})
    assert response.status_code == 200, response.text
    return parse_qs(urlsplit(response.json()["redirect"]).query)["state"][0]


def login(setup):
    invite(setup)
    client = setup[0]
    state = start(client)
    response = client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"})
    assert response.status_code == 200, response.text
    return response


def test_enrollment_session_permissions_logout(setup):
    client, engine, store, _ = setup
    assert client.get("/reports").status_code == 401
    response = login(setup)
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 4
    assert all("HttpOnly" in c and "Secure" in c and "SameSite=lax" in c for c in cookies)
    token = client.cookies.get(auth.COOKIE)
    assert token not in str(store.values)
    session = client.get("/auth/session").json()
    assert session["permissions"] == ["analytics:view"]
    assert client.get("/reports").status_code == 200
    assert client.get("/admin").status_code == 403
    # Provider omits name and email; neither is required for identity binding.
    with engine.connect() as conn:
        row = conn.execute(select(users)).mappings().one()
        assert row["email"] is None
        assert conn.execute(select(audit)).first()
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/reports").status_code == 401


def test_revocation_and_reenable_do_not_revive_sessions(setup):
    client = setup[0]
    login(setup)
    user_id = client.get("/auth/session").json()["user"]["id"]
    membership.manage_user(user_id, "revoke", "maintainer")
    assert client.get("/reports").status_code in (401, 403)
    membership.manage_user(user_id, "grant", "maintainer")
    assert client.get("/reports").status_code == 401
    state = start(client)
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"}).status_code
        == 200
    )
    membership.manage_user(user_id, "disable", "maintainer")
    assert client.get("/reports").status_code == 403
    membership.manage_user(user_id, "enable", "maintainer")
    assert client.get("/reports").status_code == 401


def test_scanner_does_not_consume_invitation_and_replay_fails(setup):
    client, engine, _, _ = setup
    _, token = invite(setup)
    assert client.post("/auth/invite", json={"token": token}).status_code == 200
    with engine.connect() as conn:
        assert conn.execute(select(invitations.c.redeemed_by)).scalar() is None
    state = start(client, "/analytics-reports/manifest.json")
    response = client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"})
    assert response.json()["next"] == "/analytics-reports/manifest.json"
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"}).status_code
        == 400
    )
    assert client.post("/auth/invite", json={"token": token}).status_code == 403


@pytest.mark.parametrize("claim_idp", ["urn:wrong", None])
def test_wrong_or_missing_campus_never_consumes_invitation(setup, monkeypatch, claim_idp):
    client, engine, _, _ = setup
    invite(setup)
    monkeypatch.setattr(
        cilogon,
        "exchange",
        lambda code, flow: {
            "iss": cilogon.ISSUER,
            "sub": "person",
            "idp": claim_idp,
        },
    )
    state = start(client)
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"}).status_code
        == 403
    )
    with engine.connect() as conn:
        assert conn.execute(select(users)).first() is None
        assert conn.execute(select(invitations.c.redeemed_by)).scalar() is None


def test_callback_bound_to_browser(setup):
    client, _, store, _ = setup
    state = start(client)
    cookie = client.cookies.get(auth.FLOW_COOKIE)
    client.cookies.clear()
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"}).status_code
        == 400
    )
    assert store.get(auth.key("flow", state))
    client.cookies.set(auth.FLOW_COOKIE, cookie)
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "error": "denied"}).status_code
        == 400
    )
    assert not store.get(auth.key("flow", state))


def test_uninvited_and_disabled_users_cannot_enroll(setup):
    client = setup[0]
    state = start(client)
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"}).status_code
        == 403
    )
    login(setup)
    user_id = client.get("/auth/session").json()["user"]["id"]
    membership.manage_user(user_id, "disable", "maintainer")
    invite(setup)
    state = start(client)
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"}).status_code
        == 403
    )


def test_invitation_resend_expiry_and_mail_failure(setup, monkeypatch):
    client, engine, _, _ = setup
    result, token = invite(setup)
    membership.send_invitation(
        "member@example.edu", "urn:campus:example", "maintainer", result["id"]
    )
    assert client.post("/auth/invite", json={"token": token}).status_code == 403
    with engine.begin() as conn:
        conn.execute(update(invitations).values(expires_at=0))
    assert client.post("/auth/cilogon/start", json={}).status_code == 403

    def fail(*args):
        raise FeedbackDeliveryUnavailable("unavailable")

    monkeypatch.setattr(membership, "deliver_email", fail)
    with pytest.raises(FeedbackDeliveryUnavailable):
        membership.send_invitation("member@example.edu", "urn:campus:example", "maintainer")
    with engine.connect() as conn:
        failed = (
            conn.execute(select(invitations).where(invitations.c.delivery == "failed"))
            .mappings()
            .one()
        )
        assert failed["revoked"]


def test_session_isolation_expiry_and_legacy_rejection(setup, monkeypatch):
    client, _, store, _ = setup
    login(setup)
    token = client.cookies.get(auth.COOKIE)
    monkeypatch.setenv("AUTH_NAMESPACE", "other")
    assert client.get("/reports").status_code == 401
    monkeypatch.setenv("AUTH_NAMESPACE", "test")
    monkeypatch.setenv("CILOGON_CLIENT_ID", "other-client")
    assert client.get("/reports").status_code == 401
    monkeypatch.setenv("CILOGON_CLIENT_ID", "test-client")
    store.expiries[auth.key("session", token)] = 0
    assert client.get("/reports").status_code == 401
    client.cookies.clear()
    client.cookies.set("btaa_analytics_session", "a" * 43)
    assert client.get("/reports").status_code == 401
    assert client.post("/analytics/auth/password", json={"password": "old"}).status_code == 404


def test_infrastructure_outage_and_cross_origin_fail_closed(setup, monkeypatch):
    client = setup[0]
    login(setup)
    for endpoint in ["invite", "cilogon/start", "cilogon/callback", "logout"]:
        assert (
            client.post(
                "/auth/" + endpoint, json={}, headers={"Origin": "https://evil.test"}
            ).status_code
            == 403
        )

    def fail():
        raise redis.RedisError("private connection details")

    monkeypatch.setattr(auth, "store", fail)
    for response in [
        client.get("/reports"),
        client.post("/auth/logout"),
        client.post("/auth/cilogon/start", json={}),
    ]:
        assert response.status_code == 503
        assert "private connection" not in response.text


@pytest.mark.parametrize(
    "value",
    [
        "//evil.test",
        "https://evil.test",
        "/analytics/../private",
        "/analytics/%2e%2e/private",
        "/analytics/\\evil",
        "/analytics/login",
    ],
)
def test_safe_redirects(value):
    assert auth.safe_next(value) == "/analytics"


def test_real_runtime_report_boundaries(setup):
    client = setup[0]
    for path in [
        "/analytics/reports/manifest",
        "/analytics/reports/all/" + "a" * 64,
        "/analytics/reports/all/" + "a" * 64 + "/evidence",
    ]:
        assert client.get(path).status_code == 401


def test_outstanding_flow_invalidated_by_resend(setup):
    client = setup[0]
    result, _ = invite(setup)
    state = start(client)
    membership.send_invitation(
        "member@example.edu", "urn:campus:example", "maintainer", result["id"]
    )
    assert (
        client.post("/auth/cilogon/callback", json={"state": state, "code": "valid"}).status_code
        == 403
    )


def test_database_failure_is_503(setup, monkeypatch):
    from sqlalchemy.exc import OperationalError

    client = setup[0]
    login(setup)

    def fail():
        raise OperationalError("connection", {}, Exception("private details"))

    monkeypatch.setattr(auth, "engine", fail)
    response = client.get("/reports")
    assert response.status_code == 503
    assert "private details" not in response.text
