"""Optional real-Postgres race checks, isolated in a fresh schema per test."""

import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text

from app.services import application_auth as auth
from app.services import auth_membership as membership
from db.auth_models import grants, invitations, metadata, users


@pytest.fixture
def postgres(monkeypatch):
    url = os.getenv("AUTH_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set AUTH_TEST_POSTGRES_URL to a disposable test database")
    assert "cilogon_auth_test" in url, "Use only the dedicated disposable authentication database"
    admin = create_engine(url, hide_parameters=True)
    schema = "auth_test_" + uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(
        url, hide_parameters=True, connect_args={"options": f"-csearch_path={schema}"}
    )
    metadata.create_all(engine)
    monkeypatch.setattr(auth, "engine", lambda: engine)
    monkeypatch.setenv("AUTH_NAMESPACE", "test")
    monkeypatch.setenv("AUTH_BASE_URL", "https://example.test")
    monkeypatch.setenv("AUTH_EMAIL_FROM", "test@example.org")
    messages = []
    monkeypatch.setattr(
        membership, "deliver_email", lambda msg, mode: messages.append(msg) or {"sent": True}
    )
    yield engine
    engine.dispose()
    with admin.begin() as conn:
        conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    admin.dispose()


def invitation_hash(engine):
    result = membership.send_invitation("member@example.edu", "urn:campus:test", "maintainer")
    with engine.connect() as conn:
        return conn.execute(
            select(invitations.c.token_hash).where(invitations.c.id == result["id"])
        ).scalar_one()


def redeem(subject, token_hash):
    try:
        return membership.enroll_or_login(
            {"iss": "https://cilogon.org", "sub": subject, "idp": "urn:campus:test"}, token_hash
        )
    except HTTPException as exc:
        return exc.status_code


def test_only_one_identity_can_redeem_an_invitation(postgres):
    token_hash = invitation_hash(postgres)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda subject: redeem(subject, token_hash), ["first", "second"]))
    assert sum(isinstance(result, dict) for result in results) == 1
    assert 403 in results
    with postgres.connect() as conn:
        assert len(conn.execute(select(users)).all()) == 1
        assert len(conn.execute(select(grants)).all()) == 1


def test_two_invites_for_one_identity_do_not_duplicate_users_or_grants(postgres):
    tokens = [invitation_hash(postgres), invitation_hash(postgres)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda token: redeem("same-person", token), tokens))
    assert all(isinstance(result, dict) for result in results)
    assert results[0]["id"] == results[1]["id"]
    with postgres.connect() as conn:
        assert len(conn.execute(select(users)).all()) == 1
        assert len(conn.execute(select(grants)).all()) == 1
