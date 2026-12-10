"""CILogon protocol adapter. Validation uses Authlib and its JOSE dependency."""

import logging
import os
import time
from threading import Lock
from urllib.parse import urlsplit

import requests
from authlib.integrations.requests_client import OAuth2Session
from authlib.oidc.core import CodeIDToken
from fastapi import HTTPException
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError
from joserfc.jwk import KeySet
from joserfc.jws import JWSRegistry

from app.services import application_auth as auth

ISSUER = "https://cilogon.org"
SCOPES = "openid profile email org.cilogon.userinfo"
# Authlib debug logs may include token responses; never enable them in this service.
logging.getLogger("authlib").setLevel(logging.WARNING)
_cache = {}
_lock = Lock()


def document(url, refresh=False):
    # Discovery URLs are provider-controlled, never supplied by a browser.
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "cilogon.org":
        raise HTTPException(503, "Invalid identity provider configuration")
    with _lock:
        cached = _cache.get(url)
        if cached and cached[0] > time.monotonic() and not refresh:
            return cached[1]
    response = requests.get(url, timeout=10, allow_redirects=False)
    response.raise_for_status()
    value = response.json()
    with _lock:
        _cache[url] = (time.monotonic() + 300, value)
    return value


def metadata():
    value = document(ISSUER + "/.well-known/openid-configuration")
    if value.get("issuer") != ISSUER:
        raise HTTPException(503, "Invalid identity provider configuration")
    for field in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri"):
        parsed = urlsplit(value.get(field, ""))
        if parsed.scheme != "https" or parsed.netloc != "cilogon.org":
            raise HTTPException(503, "Invalid identity provider configuration")
    return value


def client(state=None):
    client_id, secret = os.getenv("CILOGON_CLIENT_ID"), os.getenv("CILOGON_CLIENT_SECRET")
    if not client_id or not secret:
        raise HTTPException(503, "Sign-in is not configured")
    return OAuth2Session(
        client_id,
        secret,
        scope=SCOPES,
        state=state,
        redirect_uri=auth.base_url() + "/auth/cilogon/callback",
        code_challenge_method="S256",
        token_endpoint_auth_method="client_secret_basic",
    )


def authorization_url(flow, state):
    with client(state) as oauth:
        options = {"nonce": flow["nonce"], "code_verifier": flow["verifier"]}
        if flow.get("idp"):
            options["idphint"] = flow["idp"]
        return oauth.create_authorization_url(
            metadata()["authorization_endpoint"],
            state=state,
            **options,
        )[0]


def exchange(code, flow):
    config = metadata()
    with client() as oauth:
        tokens = oauth.fetch_token(
            config["token_endpoint"],
            code=code,
            code_verifier=flow["verifier"],
            grant_type="authorization_code",
            timeout=10,
            allow_redirects=False,
        )
        # Never permit unsigned or symmetric tokens, regardless of advertised metadata.
        algorithms = [
            a
            for a in config.get("id_token_signing_alg_values_supported", ["RS256"])
            if a in {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256"}
        ]
        if not algorithms or not tokens.get("id_token"):
            raise HTTPException(400, "Invalid identity provider response")

        def decode(refresh=False):
            keys = KeySet.import_key_set(document(config["jwks_uri"], refresh=refresh))
            return jwt.decode(
                tokens["id_token"],
                keys,
                registry=JWSRegistry(
                    algorithms=algorithms,
                    strict_check_header=False,
                ),
            )

        try:
            token = decode()
        except InvalidKeyIdError:
            token = decode(refresh=True)
        claims = CodeIDToken(
            token.claims,
            token.header,
            options={"iss": {"essential": True, "value": ISSUER}},
            params={
                "client_id": oauth.client_id,
                "nonce": flow["nonce"],
                "access_token": tokens.get("access_token"),
            },
        )
        claims.validate(leeway=60)
        result = dict(claims)
        if not isinstance(result.get("sub"), str) or not result["sub"] or len(result["sub"]) > 1024:
            raise HTTPException(400, "Invalid identity provider response")
        if not result.get("idp"):
            response = oauth.get(config["userinfo_endpoint"], timeout=10, allow_redirects=False)
            response.raise_for_status()
            info = response.json()
            if info.get("sub") != result["sub"]:
                raise HTTPException(400, "Invalid identity provider response")
            for field in ("idp", "name", "email"):
                if field in info:
                    result[field] = info[field]
        return result
