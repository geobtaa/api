"""Helpers for normalizing OGM temporal indexing fields."""

from __future__ import annotations

import re
from calendar import monthrange
from datetime import time
from typing import Any, Optional

_DATE_RANGE_START_YEAR = re.compile(r"^\s*\[?\s*(\d{1,4})(?=\D|$)")
_COMPACT_YEAR_RANGE = re.compile(r"(-?\d{1,4})\s*[-–]\s*(-?\d{4})")
_DATE_BOUND = re.compile(
    r"(-?\d{1,4})(?:-(\d{2})(?:-(\d{2})"
    r"(?:T(\d{2})(?::(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?Z?)?)?)?"
)


def _date_bound(text: str, *, upper: bool) -> tuple[int, int, int, time]:
    """Expand partial Solr UTC dates to the first or last instant at their precision."""
    match = _DATE_BOUND.fullmatch(text)
    if not match:
        raise ValueError(text)
    year = int(match[1])
    month = int(match[2]) if match[2] else (12 if upper else 1)
    last_day = monthrange(year, month)[1]
    day = int(match[3]) if match[3] else (last_day if upper else 1)
    if not 1 <= day <= last_day:
        raise ValueError(text)
    hour = int(match[4]) if match[4] else (23 if upper else 0)
    minute = int(match[5]) if match[5] else (59 if upper else 0)
    second = int(match[6]) if match[6] else (59 if upper else 0)
    # Solr truncates fractions to milliseconds. A complete UTC instant ending
    # in Z is exact, even when its fractional part is omitted.
    millis = int((match[7] or "").ljust(3, "0")[:3])
    if upper and not match[7] and not (match[6] and text.endswith("Z")):
        millis = 999
    return year, month, day, time(hour, minute, second, millis * 1000)


def coverage_year_ranges(date_ranges: Any) -> list[dict[str, int]]:
    """Keep each usable Aardvark or bridge coverage interval separate."""
    values = date_ranges if isinstance(date_ranges, (list, tuple)) else [date_ranges]
    ranges = []
    for value in values:
        if not isinstance(value, str):
            continue
        text = value.strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1].strip()
        if text == "*":
            continue
        compact = _COMPACT_YEAR_RANGE.fullmatch(text)
        if compact:
            start, end = compact.groups()
        else:
            parts = re.split(r"\s+TO\s+", text, maxsplit=1, flags=re.IGNORECASE)
            start, end = parts[0], parts[-1]
        try:
            lower = None if start == "*" else _date_bound(start, upper=False)
            upper = None if end == "*" else _date_bound(end, upper=True)
        except ValueError:
            continue
        if lower and upper and lower > upper:
            continue
        bounds = {}
        if lower:
            bounds["gte"] = lower[0]
        if upper:
            bounds["lte"] = upper[0]
        ranges.append(bounds)  # An explicit [* TO *] is an unbounded range.
    return ranges


def normalize_index_year(value: Any) -> Optional[list[int]]:
    """Normalize an OGM index-year value to the database's ``list[int]`` shape."""
    values = value if isinstance(value, (list, tuple)) else [value]
    years: list[int] = []

    for candidate in values:
        if isinstance(candidate, bool) or candidate is None:
            continue
        text = str(candidate).strip()
        if text.isdigit():
            years.append(int(text))

    return years or None


def derive_index_year(date_range: Any) -> Optional[list[int]]:
    """Derive the start year from the first OGM date-range value.

    Bridge records store editable ranges as ``YYYY-YYYY`` while canonical
    Aardvark records commonly use ``[YYYY TO YYYY]``. The legacy application
    used the start year of the first range for ``gbl_indexYear_im``.
    """
    if isinstance(date_range, (list, tuple)):
        if not date_range:
            return None
        first_value = date_range[0]
    else:
        first_value = date_range
    if first_value is None:
        return None

    match = _DATE_RANGE_START_YEAR.match(str(first_value))
    if not match:
        return None
    return [int(match.group(1))]


def normalize_or_derive_index_year(index_year: Any, date_range: Any) -> Optional[list[int]]:
    """Preserve valid supplied index years, otherwise derive the range's start year."""
    return normalize_index_year(index_year) or derive_index_year(date_range)
