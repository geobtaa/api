"""Bounded legacy-code reads for reviewed Set reassignment; retain standalone Source identity."""

from pydantic import BaseModel
from sqlalchemy import case, func, literal, select

from app.resources import search
from app.resources.models import resources
from app.sets.membership import authorize
from app.sets.models import sets
from app.sets.schemas import SetID


class SourceCandidate(BaseModel):
    id: str
    set_id: SetID | None
    lock_version: int
    source_id: str | None
    b1g_code_s: str | None
    code_origin: str | None
    editable: bool


class SourceCandidatePage(BaseModel):
    items: list[SourceCandidate]
    next_cursor: str | None


async def candidates(engine, actor, after, limit, set_id=None):
    authorize(actor, "resources:associate")
    # A cleared Code must stay empty even when the original upload included one.
    statement = (
        select(
            resources.c.id,
            resources.c.set_id,
            resources.c.lock_version,
            func.coalesce(sets.c.source_id, resources.c.standalone_source_id).label("source_id"),
            resources.c.b1g_code_s,
            case((resources.c.b1g_code_s.is_not(None), "resource")).label("code_origin"),
            # The caller already has association access to each visible Resource.
            literal(True).label("editable"),
        )
        .outerjoin(sets, resources.c.set_id == sets.c.set_id)
        .where(search.predicate(actor, set_id=set_id))
        .order_by(resources.c.id)
        .limit(limit + 1)
    )
    if after is not None:
        statement = statement.where(resources.c.id > after)
    async with engine.connect() as connection:
        rows = (await connection.execute(statement)).mappings().all()
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
    }
