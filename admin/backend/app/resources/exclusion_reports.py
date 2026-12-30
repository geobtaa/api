"""Keep the complete exclusion list with its command, outside the inline summary."""

from urllib.parse import urlencode

from sqlalchemy import select, update

from app.csv_exchange import chunks, csv_line, safe_cell
from app.domain import DomainError
from app.resources.models import resources
from app.resources.search import resource_visible
from app.sets.membership import existing_actor_id
from app.sets.models import commands, sets

INLINE_LIMIT = 10


async def save(conn, criteria, result, key, operation, rows):
    if rows:
        result.report_url = f"/api/v1/admin/resources/exclusions/{key}?" + urlencode(
            {"operation": operation}
        )
    receipt = result.model_dump(mode="json")
    if rows:
        receipt["excluded_rows"] = rows
    await conn.execute(update(commands).where(*criteria).values(response=receipt))


async def download(conn, actor, key, operation):
    """Only the submitter can download, and only while the records are visible."""
    unavailable = DomainError(404, "not_found", "Report unavailable. Review your selection again.")
    owner = await existing_actor_id(conn, actor)
    rows = await conn.scalar(
        select(commands.c.response["excluded_rows"]).where(
            commands.c.actor_id == owner,
            commands.c.operation == operation,
            commands.c.idempotency_key == key,
        )
    )
    if not rows:
        raise unavailable
    for group in chunks(rows):
        identifiers = {rid for rid, _ in group}
        visible = await conn.scalars(
            select(resources.c.id)
            .outerjoin(sets, sets.c.set_id == resources.c.set_id)
            .where(resources.c.id.in_(identifiers), resource_visible(actor))
        )
        if set(visible) != identifiers:
            raise unavailable
    return csv_line(["resource_id", "reason_and_next_step"]) + "".join(
        csv_line([safe_cell(rid), safe_cell(reason)]) for rid, reason in rows
    )
