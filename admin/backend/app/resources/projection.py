"""Keep a pending withdrawal claimable when a draft is edited again."""

from sqlalchemy import String, any_, bindparam, insert, select
from sqlalchemy.dialects.postgresql import ARRAY

from app.resources.models import projection_requests, resources


async def carry_pending_removal(conn, ids):
    # The projector claims only the current version. Ordinary drafts that
    # have never been published should not create any public work.
    pending = projection_requests.c
    await conn.execute(
        insert(projection_requests).from_select(
            ["resource_id", "resource_version"],
            select(resources.c.id, resources.c.lock_version)
            .join(projection_requests, pending.resource_id == resources.c.id)
            .where(
                resources.c.id == any_(bindparam(None, ids, type_=ARRAY(String))),
                pending.resource_version == resources.c.lock_version - 1,
                pending.visible_at.is_(None),
            ),
        )
    )
