"""Application identities; deliberately separate from machine API credentials."""

from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
)

metadata = MetaData()
users = Table(
    "app_auth_users",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("namespace", String(100), nullable=False),
    Column("issuer", String(255), nullable=False),
    Column("subject", String(1024), nullable=False),
    Column("idp", String(1024), nullable=False),
    Column("name", String(255)),
    Column("email", String(320)),
    Column("active", Boolean, nullable=False, default=True),
    Column("session_version", Integer, nullable=False, default=1),
    UniqueConstraint("namespace", "issuer", "subject"),
)
grants = Table(
    "app_auth_grants",
    metadata,
    Column("user_id", ForeignKey(users.c.id), primary_key=True),
    Column("permission", String(100), primary_key=True),
)
invitations = Table(
    "app_auth_invitations",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("namespace", String(100), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("email", String(320), nullable=False),
    Column("idp", String(1024), nullable=False),
    Column("expires_at", Integer, nullable=False),
    Column("revoked", Boolean, nullable=False, default=False),
    Column("redeemed_by", ForeignKey(users.c.id)),
    Column("delivery", String(32), nullable=False, default="pending"),
)
audit = Table(
    "app_auth_audit",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("namespace", String(100), nullable=False),
    Column("occurred_at", Integer, nullable=False),
    Column("actor", String(255), nullable=False),
    Column("action", String(100), nullable=False),
    Column("target", String(36), nullable=False),
)
