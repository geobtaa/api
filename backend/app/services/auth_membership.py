"""Invitation enrollment and maintainer operations with transactional audit records."""

import os
import re
import secrets
import time
from email.message import EmailMessage
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.services import application_auth as auth
from app.services.feedback_service import FeedbackDeliveryUnavailable, deliver_email
from db.auth_models import audit, grants, invitations, users

PERMISSION = "analytics:view"


def record(conn, actor, action, target):
    conn.execute(
        insert(audit).values(
            id=str(uuid4()),
            namespace=auth.namespace(),
            occurred_at=int(time.time()),
            actor=actor,
            action=action,
            target=target,
        )
    )


def valid_invitation(conn, token_hash, lock=False):
    query = select(invitations).where(
        invitations.c.namespace == auth.namespace(),
        invitations.c.token_hash == token_hash,
        invitations.c.revoked.is_(False),
        invitations.c.redeemed_by.is_(None),
        invitations.c.expires_at > int(time.time()),
        invitations.c.delivery.in_(["relay_accepted", "preview"]),
    )
    row = conn.execute(query.with_for_update() if lock else query).mappings().first()
    if not row:
        raise HTTPException(403, "Invitation is invalid or expired. Contact the project team.")
    return row


def enroll_or_login(claims, invitation_hash=None):
    issuer, subject, idp = claims["iss"], claims["sub"], claims.get("idp")
    if not isinstance(idp, str) or not idp:
        raise HTTPException(403, "Your institution did not supply a campus identity.")
    with auth.engine().begin() as conn:
        invitation = valid_invitation(conn, invitation_hash, lock=True) if invitation_hash else None
        if invitation and invitation["idp"] != idp:
            raise HTTPException(403, "Sign in through the institution named in your invitation.")
        query = (
            select(users)
            .where(
                users.c.namespace == auth.namespace(),
                users.c.issuer == issuer,
                users.c.subject == subject,
            )
            .with_for_update()
        )
        user = conn.execute(query).mappings().first()
        if not user and not invitation:
            raise HTTPException(403, "An invitation from the project team is required.")
        if not user:
            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(users).values(
                            id=str(uuid4()),
                            namespace=auth.namespace(),
                            issuer=issuer,
                            subject=subject,
                            idp=idp,
                            active=True,
                            session_version=1,
                        )
                    )
            except IntegrityError:
                # Another invitation may have enrolled this same identity concurrently.
                pass
            user = conn.execute(query).mappings().one()
        if not user["active"] or user["idp"] != idp:
            raise HTTPException(403, "Access is not authorized. Contact the project team.")
        # Claims describe this identity; they never merge or identify accounts.
        conn.execute(
            update(users)
            .where(users.c.id == user["id"])
            .values(
                name=str(claims.get("name", ""))[:255] or None,
                email=str(claims.get("email", ""))[:320] or None,
            )
        )
        if invitation:
            existing = conn.execute(
                select(grants).where(
                    grants.c.user_id == user["id"],
                    grants.c.permission == PERMISSION,
                )
            ).first()
            if not existing:
                conn.execute(insert(grants).values(user_id=user["id"], permission=PERMISSION))
            conn.execute(
                update(invitations)
                .where(
                    invitations.c.id == invitation["id"],
                )
                .values(redeemed_by=user["id"])
            )
            record(conn, user["id"], "invitation_redeemed", invitation["id"])
        record(conn, user["id"], "login", user["id"])
        return auth.user_with_permissions(conn, user["id"])


def send_invitation(email, idp, actor, resend_id=None):
    if not re.fullmatch(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+", email) or len(email) > 320:
        raise ValueError("A single valid recipient email is required")
    if not idp or len(idp) > 1024 or any(c.isspace() for c in idp):
        raise ValueError("An exact campus IdP entity ID is required")
    sender = os.getenv("AUTH_EMAIL_FROM") or os.getenv("SMTP_FROM")
    if not sender:
        raise ValueError("Invitation email sender is not configured")
    token, invite_id = secrets.token_urlsafe(32), str(uuid4())
    origin = auth.base_url()
    with auth.engine().begin() as conn:
        if resend_id:
            old = (
                conn.execute(
                    select(invitations)
                    .where(
                        invitations.c.id == resend_id,
                        invitations.c.namespace == auth.namespace(),
                    )
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if not old or old["redeemed_by"]:
                raise ValueError("Only unredeemed invitations can be resent")
            conn.execute(
                update(invitations)
                .where(
                    invitations.c.id == resend_id,
                )
                .values(revoked=True)
            )
            record(conn, actor, "invitation_revoked", resend_id)
        conn.execute(
            insert(invitations).values(
                id=invite_id,
                namespace=auth.namespace(),
                token_hash=auth.digest(token),
                email=email,
                idp=idp,
                expires_at=int(time.time()) + 7 * 86400,
                revoked=False,
                delivery="pending",
            )
        )
        record(conn, actor, "invitation_created", invite_id)
    message = EmailMessage()
    message["From"], message["To"] = sender, email
    message["Subject"] = f"BTAA Geoportal analytics invitation ({auth.namespace()})"
    message.set_content(
        f"You are invited to view BTAA GIN analytics at {origin}.\n\n"
        f"Open {origin}/auth/invite?token={token}\n\n"
        f"Then sign in through your campus: {idp}\n"
        "This invitation expires in seven days and can be used once. Do not forward it.\n"
        "Your campus email address may differ from the address receiving this invitation.\n"
    )
    try:
        result = deliver_email(message, os.getenv("AUTH_EMAIL_DELIVERY"))
    except FeedbackDeliveryUnavailable:
        with auth.engine().begin() as conn:
            conn.execute(
                update(invitations)
                .where(invitations.c.id == invite_id)
                .values(
                    delivery="failed",
                    revoked=True,
                )
            )
            record(conn, actor, "email_failed", invite_id)
        raise FeedbackDeliveryUnavailable(
            f"Invitation {invite_id}: delivery failed; resend required"
        ) from None
    delivery = "preview" if "preview" in result else "relay_accepted"
    with auth.engine().begin() as conn:
        conn.execute(
            update(invitations).where(invitations.c.id == invite_id).values(delivery=delivery)
        )
        record(conn, actor, "email_" + delivery, invite_id)
    # Preview contains the link only in the existing transport's local-only preview mode.
    return {
        "id": invite_id,
        "delivery": delivery,
        "recipient_delivery_confirmed": False,
        **({"preview": result["preview"]} if "preview" in result else {}),
    }


def manage_user(user_id, action, actor):
    with auth.engine().begin() as conn:
        row = (
            conn.execute(
                select(users)
                .where(
                    users.c.id == user_id,
                    users.c.namespace == auth.namespace(),
                )
                .with_for_update()
            )
            .mappings()
            .first()
        )
        if not row:
            raise ValueError("User not found in this environment")
        if action in {"disable", "enable"}:
            conn.execute(
                update(users)
                .where(users.c.id == user_id)
                .values(
                    active=action == "enable",
                    session_version=users.c.session_version + 1,
                )
            )
        elif action == "revoke":
            conn.execute(
                delete(grants).where(
                    grants.c.user_id == user_id,
                    grants.c.permission == PERMISSION,
                )
            )
            conn.execute(
                update(users)
                .where(users.c.id == user_id)
                .values(
                    session_version=users.c.session_version + 1,
                )
            )
        elif action == "grant":
            if not row["active"]:
                raise ValueError("Enable the user explicitly before granting access")
            if not conn.execute(
                select(grants).where(
                    grants.c.user_id == user_id,
                    grants.c.permission == PERMISSION,
                )
            ).first():
                conn.execute(insert(grants).values(user_id=user_id, permission=PERMISSION))
        else:
            raise ValueError("Unknown user action")
        record(conn, actor, "user_" + action, user_id)


def revoke_invitation(invite_id, actor):
    with auth.engine().begin() as conn:
        result = conn.execute(
            update(invitations)
            .where(
                invitations.c.id == invite_id,
                invitations.c.namespace == auth.namespace(),
            )
            .values(revoked=True)
        )
        if not result.rowcount:
            raise ValueError("Invitation not found in this environment")
        record(conn, actor, "invitation_revoked", invite_id)
