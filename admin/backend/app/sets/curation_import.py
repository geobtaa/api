"""Import eligible historical activities and report each excluded row."""

import csv
import io
import sys

from pydantic import BaseModel, ValidationError
from sqlalchemy import insert, select, update

from app.csv_exchange import chunks
from app.identity.actors import actor_identity
from app.sets import service
from app.sets.curation import ActivityFields, visible
from app.sets.models import commands, set_activities, sets
from app.sets.schemas import SetID


class ImportRow(ActivityFields):
    set_id: SetID


class ImportIssue(BaseModel):
    row: int
    message: str


class ImportReport(BaseModel):
    imported: int = 0
    errors: list[ImportIssue]


COLUMNS = ("set_id", "date", "activity_type", "notes", "new_records", "retired_records")


def parse(source):
    csv.field_size_limit(sys.maxsize)
    reader = csv.reader(io.StringIO(source.removeprefix("\ufeff"), newline=""), strict=True)
    rows, errors = [], []
    number = 1
    try:
        header = next(reader, [])
        if len(header) != len(set(header)) or not set(COLUMNS[:3]) <= set(header) <= set(COLUMNS):
            return [], [ImportIssue(row=1, message="Expected columns: " + ", ".join(COLUMNS))]
        while True:
            number = reader.line_num + 1
            raw = next(reader, None)
            if raw is None:
                break
            try:
                if len(raw) != len(header):
                    raise ValueError(f"Expected {len(header)} columns, found {len(raw)}")
                values = dict.fromkeys(COLUMNS, "") | dict(zip(header, raw, strict=True))
                for field in ("new_records", "retired_records"):
                    cell = values[field].strip()
                    if cell and not (cell.isascii() and cell.isdigit()):
                        raise ValueError(f"{field} must be blank or a non-negative integer")
                    values[field] = int(cell) if cell else None
                values["notes"] = values["notes"] or None
                if any("\0" in cell for cell in raw):
                    raise ValueError("Unexpected NUL character")
                rows.append((number, ImportRow.model_validate(values)))
            except ValidationError as exc:
                for error in exc.errors():
                    errors.append(
                        ImportIssue(row=number, message=f"{error['loc'][0]}: {error['msg']}")
                    )
            except ValueError as exc:
                errors.append(ImportIssue(row=number, message=str(exc)))
    except csv.Error as exc:
        errors.append(ImportIssue(row=number, message=str(exc)))
    if not rows and not errors:
        errors.append(ImportIssue(row=2, message="The CSV contains no activities"))
    return rows, errors


async def import_csv(engine, actor, source, key):
    service.authorize(actor, service.HISTORY, service.UPDATE)
    rows, errors = parse(source)
    async with engine.begin() as conn:
        available = set()
        for group in chunks(sorted({row.set_id for _, row in rows})):
            available.update(
                await conn.scalars(
                    select(sets.c.set_id)
                    .where(visible(actor), sets.c.set_id.in_(group))
                    .order_by(sets.c.set_id)
                    .with_for_update(read=True)
                )
            )
        for number, row in rows:
            if row.set_id not in available:
                errors.append(ImportIssue(row=number, message="Choose an accessible Set ID"))
        eligible = [(number, row) for number, row in rows if row.set_id in available]
        errors.sort(key=lambda error: error.row)
        actor_id = await actor_identity(conn, actor)
        criteria, replay = await service.command_receipt(
            conn, actor_id, "curation:csv", key, source, ImportReport
        )
        if replay is not None:
            # Never reveal which inaccessible Sets accepted data after a scope change.
            excluded = {issue.row for issue in replay.errors}
            if any(row.set_id not in available and number not in excluded for number, row in rows):
                return ImportReport(errors=errors)
            return replay
        for group in chunks(eligible):
            await conn.execute(insert(set_activities), [row.model_dump() for _, row in group])
        result = ImportReport(imported=len(eligible), errors=errors)
        await conn.execute(update(commands).where(*criteria).values(response=result.model_dump()))
        return result
