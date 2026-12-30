"""Public identifiers for staff-created Sources, Sets and Resources."""

import string

import nanoid
from sqlalchemy.dialects.postgresql import insert

from app.domain import DomainError

# Match the GeoBTAA Resource profile's exclusions for look-alike characters.
ALPHABET = "".join(c for c in string.ascii_letters + string.digits if c not in "1lI0Oouv5Ss")


def generate_catalog_id() -> str:
    return nanoid.generate(alphabet=ALPHABET, size=12)


async def insert_catalog_record(connection, id_column, *, generated: bool, **values) -> str | None:
    """Let the primary key arbitrate collisions. Never replace a caller-supplied ID."""
    statement = (
        insert(id_column.table)
        .on_conflict_do_nothing(index_elements=[id_column])
        .returning(id_column)
    )
    for attempt in range(5):
        if attempt:
            values[id_column.key] = generate_catalog_id()
        identifier = await connection.scalar(statement.values(**values))
        if identifier is not None or not generated:
            return identifier
    raise DomainError(
        409, "id_unavailable", "Could not generate a unique catalog ID. Retry creation."
    )
