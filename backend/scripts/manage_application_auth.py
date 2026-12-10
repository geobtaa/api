#!/usr/bin/env python3
"""Manage local application access. Deployed procedures live in restricted operations docs."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from app.services import application_auth as auth  # noqa: E402
from app.services import auth_membership as membership  # noqa: E402
from app.services.feedback_service import FeedbackDeliveryUnavailable  # noqa: E402
from db.auth_models import invitations, users  # noqa: E402
from db.migrations.application_auth import install_application_auth  # noqa: E402


def main(argv=None):
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=[
            "install",
            "users",
            "invitations",
            "invite",
            "resend",
            "revoke-invitation",
            "grant",
            "revoke",
            "disable",
            "enable",
        ],
    )
    parser.add_argument("--actor", help="Maintainer identifier for the audit trail")
    parser.add_argument("--email")
    parser.add_argument("--idp", help="Exact CILogon campus IdP entity ID")
    parser.add_argument("--id", help="User or invitation UUID")
    args = parser.parse_args(argv)
    if args.action not in {"install", "users", "invitations"} and not args.actor:
        parser.error("--actor is required for changes")
    try:
        auth.namespace()
        if args.action == "install":
            install_application_auth()
            result = {"installed": True}
        elif args.action == "users":
            with auth.engine().connect() as conn:
                ids = (
                    conn.execute(
                        select(users.c.id).where(
                            users.c.namespace == auth.namespace(),
                        )
                    )
                    .scalars()
                    .all()
                )
                result = [auth.user_with_permissions(conn, user_id) for user_id in ids]
        elif args.action == "invitations":
            with auth.engine().connect() as conn:
                result = [
                    dict(row)
                    for row in conn.execute(
                        select(
                            invitations.c.id,
                            invitations.c.email,
                            invitations.c.idp,
                            invitations.c.expires_at,
                            invitations.c.revoked,
                            invitations.c.redeemed_by,
                            invitations.c.delivery,
                        ).where(invitations.c.namespace == auth.namespace())
                    ).mappings()
                ]
        elif args.action in {"invite", "resend"}:
            email, idp = args.email, args.idp
            if args.action == "resend":
                with auth.engine().connect() as conn:
                    old = (
                        conn.execute(
                            select(invitations).where(
                                invitations.c.id == args.id,
                                invitations.c.namespace == auth.namespace(),
                            )
                        )
                        .mappings()
                        .first()
                    )
                if not old:
                    raise ValueError("Invitation not found")
                email, idp = old["email"], old["idp"]
            if not email or not idp:
                raise ValueError("--email and --idp are required")
            result = membership.send_invitation(
                email,
                idp,
                args.actor,
                args.id if args.action == "resend" else None,
            )
        elif args.action == "revoke-invitation":
            membership.revoke_invitation(args.id, args.actor)
            result = {"revoked": args.id}
        else:
            membership.manage_user(args.id, args.action, args.actor)
            result = {"action": args.action, "user": args.id}
    except (ValueError, FeedbackDeliveryUnavailable) as exc:
        parser.exit(1, str(exc) + "\n")
    except HTTPException as exc:
        parser.exit(1, str(exc.detail) + "\n")
    except SQLAlchemyError:
        parser.exit(1, "Authentication database unavailable; no credentials are logged.\n")
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
