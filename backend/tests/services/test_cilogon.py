"""Exercise real cryptographic token validation, mocking only provider HTTP."""

import time
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from authlib.common.errors import AuthlibBaseError
from fastapi import HTTPException
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import RSAKey

from app.services import cilogon


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("CILOGON_CLIENT_ID", "client")
    monkeypatch.setenv("CILOGON_CLIENT_SECRET", "secret")
    monkeypatch.setenv("AUTH_BASE_URL", "https://example.test")
    key = RSAKey.generate_key(2048, parameters={"kid": "key1"})
    config = {
        "issuer": cilogon.ISSUER,
        "authorization_endpoint": cilogon.ISSUER + "/authorize",
        "token_endpoint": cilogon.ISSUER + "/oauth2/token",
        "userinfo_endpoint": cilogon.ISSUER + "/oauth2/userinfo",
        "jwks_uri": cilogon.ISSUER + "/oauth2/certs",
        "id_token_signing_alg_values_supported": ["RS256"],
    }
    monkeypatch.setattr(cilogon, "metadata", lambda: config)
    monkeypatch.setattr(
        cilogon, "document", lambda url, refresh=False: {"keys": [key.as_dict(private=False)]}
    )
    claims = {
        "iss": cilogon.ISSUER,
        "sub": "person",
        "aud": "client",
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
        "nonce": "expected",
        "idp": "urn:campus:example",
    }
    return key, claims


def token_response(monkeypatch, key, claims):
    token = jwt.encode({"alg": "RS256", "kid": "key1"}, claims, key)
    monkeypatch.setattr(
        cilogon.OAuth2Session,
        "fetch_token",
        lambda *args, **kw: {
            "id_token": token,
            "access_token": "access",
            "token_type": "Bearer",
        },
    )


def test_valid_token_and_pkce(provider, monkeypatch):
    key, claims = provider
    token_response(monkeypatch, key, claims)
    flow = {"nonce": "expected", "verifier": "a" * 86, "idp": "urn:campus:example"}
    assert cilogon.exchange("code", flow)["sub"] == "person"
    params = parse_qs(urlsplit(cilogon.authorization_url(flow, "state")).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["redirect_uri"] == ["https://example.test/auth/cilogon/callback"]
    assert params["nonce"] == ["expected"]
    assert params["state"] == ["state"]
    assert "offline_access" not in params["scope"][0]


@pytest.mark.parametrize(
    "field,value",
    [("iss", "https://evil.test"), ("aud", "other"), ("nonce", "wrong"), ("exp", 1), ("sub", "")],
)
def test_invalid_claims(provider, monkeypatch, field, value):
    key, claims = provider
    claims[field] = value
    token_response(monkeypatch, key, claims)
    with pytest.raises((AuthlibBaseError, HTTPException, JoseError)):
        cilogon.exchange("code", {"nonce": "expected", "verifier": "a" * 86})


def test_invalid_signature(provider, monkeypatch):
    _, claims = provider
    token_response(monkeypatch, RSAKey.generate_key(2048), claims)
    with pytest.raises((AuthlibBaseError, HTTPException, JoseError)):
        cilogon.exchange("code", {"nonce": "expected", "verifier": "a" * 86})


def test_userinfo_subject_must_match(provider, monkeypatch):
    key, claims = provider
    del claims["idp"]
    token_response(monkeypatch, key, claims)
    response = Mock()
    response.json.return_value = {"sub": "other", "idp": "urn:campus:example"}
    monkeypatch.setattr(cilogon.OAuth2Session, "get", lambda *a, **kw: response)
    with pytest.raises((AuthlibBaseError, HTTPException, JoseError)):
        cilogon.exchange("code", {"nonce": "expected", "verifier": "a" * 86})


def test_uvicorn_auth_log_redaction():
    import logging

    from app.services.auth_privacy import AuthAccessLogFilter

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        1,
        "%s %s %s HTTP/%s %s",
        ("local", "POST", "/api/v1/auth/invite?token=private", "1.1", 200),
        None,
    )
    assert AuthAccessLogFilter().filter(record)
    assert "private" not in record.getMessage()
    assert "/api/v1/auth/invite" in record.getMessage()


@pytest.mark.parametrize("field", ["nonce", "iss", "sub", "aud", "exp", "iat"])
def test_required_claims_cannot_be_omitted(provider, monkeypatch, field):
    key, claims = provider
    del claims[field]
    token_response(monkeypatch, key, claims)
    with pytest.raises((AuthlibBaseError, HTTPException, JoseError)):
        cilogon.exchange("code", {"nonce": "expected", "verifier": "a" * 86})
