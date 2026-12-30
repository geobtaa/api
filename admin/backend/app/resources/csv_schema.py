"""Check a standard Resource export or header-only template, independently of import."""

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts/resource_csv.json").read_text(
        encoding="utf-8"
    )
)

# Shared with PostgreSQL COPY. Only complete numeric tuples can omit the sign escape.
COORDINATE = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
COORDINATE_PATTERNS = {
    field["name"]: r" *, *".join([COORDINATE] * field["coordinateCount"]) + " *"
    for field in SCHEMA["fields"]
    if "coordinateCount" in field
}


def validate_cell(field, cell):
    if not cell:
        if field.get("required"):
            raise ValueError("missing required value")
        return
    prefixes = ("=", "+", "-", "@", "\t", "\r", "\n", "'")
    pattern = COORDINATE_PATTERNS.get(field["name"])
    if cell.startswith(prefixes) and not (pattern and re.fullmatch(pattern, cell)):
        if not cell.startswith("'") or not cell[1:].startswith(prefixes):
            raise ValueError("missing spreadsheet escape")
        cell = cell[1:]
        if pattern and re.fullmatch(pattern, cell):
            raise ValueError("unexpected spreadsheet escape on numeric coordinates")
    if field.get("required") and not cell.strip():
        raise ValueError("missing required value")
    if "enum" in field and cell not in field["enum"]:
        raise ValueError("expected " + " or ".join(field["enum"]))

    values = [cell]
    if separator := field.get("separator"):
        if cell == r"\0":
            raise ValueError("expected a blank cell for an empty list")
        if cell.lstrip().startswith("["):
            raise ValueError("expected pipe-separated values, found an unquoted bracket")
        if cell.startswith(SCHEMA["quoteChar"]):
            values = next(
                csv.reader([cell], delimiter=separator, quotechar=SCHEMA["quoteChar"], strict=True)
            )
        else:
            values = cell.split(separator)
            if any(not value.strip() for value in values):
                raise ValueError("empty list items must be quoted")

    for value in values:
        if field["type"] == "integer" and not re.fullmatch(r"-?[0-9]+", value):
            raise ValueError("expected a whole number")
        if field["type"] == "boolean" and value not in {"true", "false"}:
            raise ValueError("expected true or false")
        if field["type"] == "datetime":
            try:
                datetime.fromisoformat(value)
            except ValueError:
                raise ValueError("expected an ISO date or timestamp") from None


def validate_export(source: TextIO) -> int:
    """Read one record at a time. Raise ValueError on the first format mismatch."""
    csv.field_size_limit(sys.maxsize)
    fields = SCHEMA["fields"]
    reader = csv.reader(
        source, delimiter=SCHEMA["delimiter"], quotechar=SCHEMA["quoteChar"], strict=True
    )
    count = 0
    try:
        header = next(reader, [])
        if len(header) != len(fields):
            raise ValueError(f"Header: expected {len(fields)} columns, found {len(header)}")
        for index, (label, field) in enumerate(zip(header, fields, strict=True), 1):
            if label != field["name"]:
                raise ValueError(f"Column {index}: expected {field['name']!r}, found {label!r}")
        for count, cells in enumerate(reader, 1):
            if len(cells) != len(fields):
                raise ValueError(f"Row {count}: expected {len(fields)} cells, found {len(cells)}")
            for field, cell in zip(fields, cells, strict=True):
                try:
                    validate_cell(field, cell)
                except (ValueError, csv.Error) as exc:
                    raise ValueError(f"Row {count}, {field['name']}: {exc}") from exc
    except csv.Error as exc:
        raise ValueError(f"Line {reader.line_num}: malformed CSV ({exc})") from exc
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        with args.file.open(encoding=SCHEMA["encoding"], newline="") as source:
            count = validate_export(source)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{args.file}: {exc}\n")
    print(f"Valid GEOMG Resource CSV ({count} data rows)")


if __name__ == "__main__":
    main()
