"""Server-owned federated authentication, independent of machine/admin credentials."""

import secrets
from typing import Annotated

import redis
import requests
from authlib.common.errors import AuthlibBaseError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from joserfc.errors import JoseError
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.services import application_auth as auth
from app.services import auth_membership as membership
from app.services import cilogon

router = APIRouter(prefix="/auth")


class StartRequest(BaseModel):
    next: str = Field(default="/analytics", max_length=2048)


class InviteRequest(BaseModel):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class CallbackRequest(BaseModel):
    state: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    code: str | None = Field(default=None, max_length=8192)
    error: str | None = Field(default=None, max_length=255)


def unavailable():
    return HTTPException(503, "Sign-in is temporarily unavailable", headers=auth.HEADERS)


@router.post("/invite", dependencies=[Depends(auth.same_origin)])
def invite(payload: InviteRequest):
    try:
        token_hash = auth.digest(payload.token)
        with auth.engine().connect() as conn:
            membership.valid_invitation(conn, token_hash)
        token = auth.save_context("enrollment", {"hash": token_hash}, auth.FLOW_TTL)
        response = JSONResponse({"next": "/analytics/login"}, headers=auth.HEADERS)
        auth.set_cookie(response, auth.INVITE_COOKIE, token, auth.FLOW_TTL)
        return response
    except (redis.RedisError, SQLAlchemyError):
        raise unavailable() from None


@router.post("/cilogon/start", dependencies=[Depends(auth.same_origin)])
def start(payload: StartRequest, request: Request):
    try:
        # A shared budget cannot be evaded with spoofed forwarding headers.
        rate_key = auth.key("rate", "start")
        count = auth.store().eval(
            "local n=redis.call('INCR',KEYS[1]); "
            "if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",
            1,
            rate_key,
            60,
        )
        if count > 120:
            raise HTTPException(429, "Please try again later", headers={"Retry-After": "60"})
        binding = secrets.token_urlsafe(32)
        enrollment_cookie = request.cookies.get(auth.INVITE_COOKIE)
        enrollment = auth.load_context("enrollment", enrollment_cookie)
        if enrollment_cookie and not enrollment:
            raise HTTPException(403, "Reopen your invitation to continue enrollment.")
        flow = {
            "binding": auth.digest(binding),
            "nonce": secrets.token_urlsafe(32),
            "verifier": secrets.token_urlsafe(64),
            "next": auth.safe_next(payload.next),
        }
        if enrollment:
            with auth.engine().connect() as conn:
                invitation = membership.valid_invitation(conn, enrollment["hash"])
            flow.update(invitation_hash=enrollment["hash"], idp=invitation["idp"])
        state = auth.save_context("flow", flow, auth.FLOW_TTL)
        url = cilogon.authorization_url(flow, state)
        response = JSONResponse({"redirect": url}, headers=auth.HEADERS)
        auth.set_cookie(response, auth.FLOW_COOKIE, binding, auth.FLOW_TTL)
        return response
    except (redis.RedisError, SQLAlchemyError, requests.RequestException, ValueError):
        raise unavailable() from None


@router.post("/cilogon/callback", dependencies=[Depends(auth.same_origin)])
def callback(payload: CallbackRequest, request: Request):
    try:
        flow = auth.load_context("flow", payload.state)
        binding = request.cookies.get(auth.FLOW_COOKIE, "")
        if (
            not flow
            or not binding
            or not secrets.compare_digest(
                flow["binding"],
                auth.digest(binding),
            )
        ):
            raise HTTPException(
                400, "Sign-in expired or could not be verified. Please start again."
            )
        flow = auth.load_context("flow", payload.state, consume=True)
        if not flow:
            raise HTTPException(400, "Sign-in has already been used. Please start again.")
        if payload.error or not payload.code:
            raise HTTPException(400, "Sign-in was cancelled. Please try again.")
        claims = cilogon.exchange(payload.code, flow)
        user = membership.enroll_or_login(claims, flow.get("invitation_hash"))
        response = JSONResponse({"next": flow["next"]}, headers=auth.HEADERS)
        auth.create_session(response, request, user)
        auth.clear_cookie(response, auth.FLOW_COOKIE)
        auth.clear_cookie(response, auth.INVITE_COOKIE)
        return response
    except (redis.RedisError, SQLAlchemyError, requests.RequestException):
        raise unavailable() from None
    except (AuthlibBaseError, JoseError, ValueError, KeyError, TypeError):
        raise HTTPException(400, "Sign-in could not be verified. Please try again.") from None


@router.get("/session")
def session(user: Annotated[dict, Depends(auth.require_user)]):
    return JSONResponse(
        {
            "authenticated": True,
            "user": {"id": user["id"], "name": user["name"]},
            "permissions": user["permissions"],
        },
        headers=auth.HEADERS,
    )


@router.post("/logout", dependencies=[Depends(auth.same_origin)])
def logout(request: Request):
    response = JSONResponse({"authenticated": False}, headers=auth.HEADERS)
    try:
        for kind, cookie in (("session", auth.COOKIE), ("enrollment", auth.INVITE_COOKIE)):
            token = request.cookies.get(cookie)
            if token:
                auth.store().delete(auth.key(kind, token))
            auth.clear_cookie(response, cookie)
        auth.clear_cookie(response, auth.FLOW_COOKIE)
    except redis.RedisError:
        raise unavailable() from None
    return response
