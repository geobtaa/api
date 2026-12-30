"""PostgreSQL-native CSV formatting with bounded network backpressure."""

import asyncio
from contextlib import suppress

from sqlalchemy import ARRAY, Boolean, Text, case, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from app.resources import csv_format, csv_schema, search
from app.resources.models import resources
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
        (
            or_(
                # Quote a literal value that older geomg-v2 files used for empty lists.
                joined == r"\0",
                # Distinguish literal bracketed text from legacy JSON array cells.
                joined.op("~")(r"^[[:space:]]*\["),
                joined.op("~")(r'(^|\|)("|[[:space:]]*(\||$))|[\r\n]'),
                func.array_to_string(column, "").contains("|", autoescape=True),
            ),
            escaped,
        ),
        else_=safe_text(joined),
    )


def query(actor, names, q, set_id, filters, ids, *, format: csv_format.Format = "labels"):
    columns = []
    for label in names:
        name = csv_format.field_name(label)
        if name == "_csv_encoding":
            value = literal(csv_format.ENCODINGS[format])
        else:
            column = (
                func.coalesce(sets.c.source_id, resources.c.standalone_source_id).label("source_id")
                if name == "source_id"
                else resources.c[name]
            )
            if format == "labels" and isinstance(column.type, ARRAY):
                value = pipe_cell(column)
            elif name == "gbl_dateRange_drsim":
                joined = func.array_to_string(column, "|")
                # JSON is a lossless fallback for values ambiguous in pipe-separated ranges.
                flattened = func.array_to_string(column, "")
                value = case(
                    (
                        or_(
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
                value = safe_text(cast(column, Text), csv_format.PROFILE_LABELS.get(name))
            if isinstance(column.type, ARRAY):
                # COPY renders SQL NULL as an empty cell in both export formats.
                value = case((func.cardinality(column) > 0, value))
        columns.append(value.label(label))
    return (
        select(*columns)
        .join_from(resources, sets, resources.c.set_id == sets.c.set_id, isouter=True)
        .where(search.predicate(actor, q, set_id, filters, ids))
        .order_by(resources.c.id)
    )


def safe_text(value, label=None):
    escape = func.left(value, 1).in_(csv_format.ESCAPED_PREFIXES)
    if pattern := csv_schema.COORDINATE_PATTERNS.get(label):
        escape &= ~value.op("~")(f"^{pattern}$")
    return case((escape, literal("'") + value), else_=value)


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
