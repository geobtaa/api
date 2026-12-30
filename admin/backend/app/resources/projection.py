"""Keep direct Resource pages and exact import searches current after edits."""

from sqlalchemy import String, any_, bindparam, insert, select
from sqlalchemy.dialects.postgresql import ARRAY

from app.resources.models import projection_requests, resources


async def queue_projections(conn, ids):
    if not ids:
        return
    await conn.execute(
        insert(projection_requests).from_select(
            ["resource_id", "resource_version"],
            select(resources.c.id, resources.c.lock_version).where(
                resources.c.id == any_(bindparam(None, ids, type_=ARRAY(String)))
            ),
        )
    )
