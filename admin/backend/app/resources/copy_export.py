"""PostgreSQL-native CSV formatting with bounded network backpressure."""

import asyncio
from contextlib import suppress

from sqlalchemy import ARRAY, Boolean, Text, case, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from app.resources import csv_format, search
from app.resources.models import distributions, resources
from app.sets.models import sets


def pipe_cell(column):
    """Keep the common COPY path cheap. Quote ambiguous items within the pipe list."""
    joined = func.array_to_string(column, "|")
    items = func.unnest(column).table_valued("item", with_ordinality="position").render_derived()
    item = cast(items.c.item, Text)
    quoted = literal('"') + func.replace(item, '"', '""') + literal('"')
    escaped = (
        select(func.string_agg(quoted, aggregate_order_by("|", items.c.position)))
        .select_from(items)
        .correlate(resources)
        .scalar_subquery()
    )
    return case(
        (func.cardinality(column) == 0, literal(r"\0")),
        (
            or_(
                joined == r"\0",
                # Distinguish literal bracketed text from legacy JSON array cells.
                joined.op("~")(r"^[[:space:]]*\["),
                joined.op("~")(r'(^|\|)("|[[:space:]]*(\||$))|[\r\n]'),
                func.array_to_string(column, "").contains("|", autoescape=True),
            ),
            escaped,
        ),
        # Quoted items and the empty-list marker already have safe prefixes.
        else_=safe_text(joined),
    )


def query(actor, names, q, set_id, filters, ids, *, format: csv_format.Format = "labels"):
    link = func.jsonb_build_object(
        "distribution_type_id",
        distributions.c.distribution_type_id,
        "url",
        distributions.c.url,
        "label",
        distributions.c.label,
    )
    links = (
        select(
            func.jsonb_agg(aggregate_order_by(link, distributions.c.position, distributions.c.id))
        )
        .where(distributions.c.resource_id == resources.c.id)
        .correlate(resources)
        .scalar_subquery()
    )
    columns = []
    for label in names:
        name = csv_format.field_name(label)
        if name == "_csv_encoding":
            value = literal(csv_format.ENCODINGS[format])
        elif name == "distributions":
            value = func.coalesce(cast(links, Text), "[]")
        else:
            column = (
                func.coalesce(sets.c.source_id, resources.c.standalone_source_id).label("source_id")
                if name == "source_id"
                else resources.c[name]
            )
            if format == "labels" and isinstance(column.type, ARRAY):
                value = pipe_cell(column)
            elif (format == "geomg" or name == "gbl_dateRange_drsim") and isinstance(
                column.type, ARRAY
            ):
                joined = func.array_to_string(column, "|")
                # JSON is a lossless fallback for values ambiguous in v1's pipe notation.
                flattened = func.array_to_string(column, "")
                value = case(
                    (
                        or_(
                            func.cardinality(column) == 0,
                            flattened.contains("|", autoescape=True),
                            joined.startswith("[", autoescape=True),
                            joined.op("~")(r"(^|\|)\s*(\||$)"),
                        ),
                        cast(func.to_jsonb(column), Text),
                    ),
                    else_=joined,
                )
                value = safe_text(value)
            elif isinstance(column.type, (ARRAY, Boolean)):
                value = cast(func.to_jsonb(column), Text)
            else:
                value = safe_text(cast(column, Text))
        columns.append(value.label(label))
    return (
        select(*columns)
        .join_from(resources, sets, resources.c.set_id == sets.c.set_id, isouter=True)
        .where(search.predicate(actor, q, set_id, filters, ids))
        .order_by(resources.c.id)
    )


def safe_text(value):
    return case(
        (
            func.left(value, 1).in_(csv_format.ESCAPED_PREFIXES),
            literal("'") + value,
        ),
        else_=value,
    )


async def stream(connection, statement):
    queue = asyncio.Queue(maxsize=8)

    async def produce():
        try:
            compiled = statement.compile(
                dialect=connection.dialect, compile_kwargs={"render_postcompile": True}
            )
            arguments = [compiled.params[name] for name in compiled.positiontup]
            raw = await connection.get_raw_connection()
            try:
                await raw.driver_connection.copy_from_query(
                    str(compiled),
                    *arguments,
                    output=queue.put,
                    format="csv",
                    header=True,
                    encoding="UTF8",
                )
            except asyncio.CancelledError:
                # A cancelled COPY can leave asyncpg mid-protocol. Never pool it.
                await connection.invalidate()
                raise

        except Exception as exc:
            await queue.put(exc)
        await queue.put(None)

    task = asyncio.create_task(produce())
    try:
        while True:
            chunk = await queue.get()
            if chunk is None:
                break
            if isinstance(chunk, Exception):
                raise chunk
            yield bytes(chunk)
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
