"""Capture a completed UTC month for the authenticated dashboard using read-only SQL."""

import argparse
import gzip
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.analytics_reporting.contract import (  # noqa: E402
    SOURCES,
    Visits,
    month_day_labels,
    next_month,
)
from app.services.analytics_reporting.pipeline import read_catalog  # noqa: E402
from app.services.analytics_reporting.storage import (  # noqa: E402
    FIELDS,
    canonical,
    checksum,
    contribution,
    dimensions,
)
from db.migrations.analytics_storage import analytics_storage_engine  # noqa: E402


def source_records(conn, month, expected):
    """Keep identifiers and fingerprints private. Never write raw tokens or user agents."""
    fields = ",".join(f"'{field}'" for field in FIELDS)
    sketches = {}
    valid_days = month_day_labels(month)
    for source, timestamp in sorted(SOURCES.items()):
        query = text(f"""
            SELECT r.id, b.body, md5(b.body::text) AS fingerprint
            FROM {source} r CROSS JOIN LATERAL (
                SELECT coalesce(jsonb_object_agg(key, CASE WHEN key='properties'
                    THEN jsonb_build_object('constraints', value->'constraints')
                    ELSE value END), '{{}}'::jsonb)
                    || jsonb_build_object('qgisAgent', position('qgis' in
                        lower(coalesce(to_jsonb(r)->>'user_agent',''))) > 0) AS body
                FROM jsonb_each(to_jsonb(r)) WHERE key IN ({fields})
            ) b WHERE partition_month=:month ORDER BY r.id
        """)
        count = 0
        result = conn.execute(query.execution_options(yield_per=1000), {"month": month})
        try:
            for row in result.mappings():
                body = row["body"]
                day = body[timestamp][:10]
                if day not in valid_days:
                    raise ValueError(f"Timestamp outside the selected partition: {source}")
                if source != "analytics_search_impressions":
                    key = (day, "api" if source == "analytics_api_usage_logs" else "discovery")
                    if key not in sketches:
                        sketches[key] = Visits()
                    sketches[key].add(body.get("visit_token"))
                count += 1
                yield {
                    "kind": "record",
                    "id": row["id"],
                    "fingerprint": row["fingerprint"],
                    "day": day,
                    "dimensions": dimensions(source, body),
                    "contribution": contribution(source, body),
                }
        finally:
            result.close()
        if count != expected[source]:
            raise ValueError(f"Source count mismatch: {source}")
    yield {
        "kind": "metadata",
        "expected": expected,
        "catalog": read_catalog(conn),
        "catalogCapturedAt": datetime.now(timezone.utc),
        "visits": [
            {"metric_date": day, "audience": audience, "registers": sketch.registers}
            for (day, audience), sketch in sorted(sketches.items())
        ],
    }


def spill_dimensions(grouped, stage):
    by_day = {}
    try:
        for (day, _), row in grouped.items():
            if day not in by_day:
                by_day[day] = (stage / f"daily-{day}").open("ab")
            by_day[day].write(canonical(row) + b"\n")
    finally:
        for stream in by_day.values():
            stream.close()
    grouped.clear()


def merged_dimensions(stage):
    for path in sorted(stage.glob("daily-*")):
        rows = {}
        with path.open("rb") as stream:
            for row in map(json.loads, stream):
                key = row["dimension_key"]
                if key in rows:
                    rows[key]["metrics"].update(row["metrics"])
                else:
                    row["metrics"] = Counter(row["metrics"])
                    rows[key] = row
        for key in sorted(rows):
            yield rows[key]


def write_archive(records, month, destination):
    """Spool receipts to disk so archive size does not determine peak memory."""
    grouped = {}
    counts = Counter()
    metadata = None
    valid_days = month_day_labels(month)
    with tempfile.TemporaryDirectory(dir=destination) as temp:
        stage = Path(temp)
        receipts = {source: (stage / source).open("wb") for source in SOURCES}
        try:
            for number, record in enumerate(records, 1):
                if record["kind"] == "metadata":
                    metadata = record
                    continue
                dim = record["dimensions"]
                source = dim["source"]
                day = record["day"]
                if day not in valid_days:
                    raise ValueError("Invalid capture date")
                key = (day, checksum(dim))
                if key not in grouped:
                    grouped[key] = {
                        "metric_date": day,
                        "dimension_key": key[1],
                        "dimensions": dim,
                        "metrics": Counter(),
                    }
                grouped[key]["metrics"].update(record["contribution"])
                receipt = {
                    "source": source,
                    "source_id": record["id"],
                    "fingerprint": record["fingerprint"],
                    "metric_date": day,
                    "dimension_key": key[1],
                    "contribution": record["contribution"],
                }
                if counts[source]:
                    receipts[source].write(b",")
                receipts[source].write(canonical(receipt))
                counts[source] += 1
                if number % 20000 == 0:
                    spill_dimensions(grouped, stage)
            spill_dimensions(grouped, stage)
        finally:
            for stream in receipts.values():
                stream.close()
        if not metadata or counts != metadata["expected"]:
            raise ValueError("Capture does not reconcile to source counts")
        document = {
            "schemaVersion": 1,
            "month": str(month),
            "legacy": None,
            "deliveries": [],
            "generation": counts.total() + 1,
            "coverage": {
                "complete": True,
                "sources": dict(counts),
                "observed": dict(counts),
                "aggregateSources": {},
                "basis": "read-only source export reconciled to source counts",
            },
            "catalog": metadata["catalog"],
            "catalogCapturedAt": metadata["catalogCapturedAt"],
            "daily": merged_dimensions(stage),
            "visits": metadata["visits"],
            "receipts": None,
        }
        digest = hashlib.sha256()
        target = stage / "archive.gz"
        with gzip.open(target, "wb", compresslevel=1) as output:

            def emit(data):
                digest.update(data)
                output.write(data)

            emit(b"{")
            for index, key in enumerate(sorted(document)):
                if index:
                    emit(b",")
                emit(canonical(key) + b":")
                if key == "receipts":
                    emit(b"[")
                    for i, source in enumerate(sorted(counts)):
                        if i:
                            emit(b",")
                        with (stage / source).open("rb") as stream:
                            while block := stream.read(1024 * 1024):
                                emit(block)
                    emit(b"]")
                elif key == "daily":
                    emit(b"[")
                    for i, row in enumerate(document[key]):
                        if i:
                            emit(b",")
                        emit(canonical(row))
                    emit(b"]")
                else:
                    emit(canonical(document[key]))
            emit(b"}")
        final = destination / f"{month:%Y-%m}-{digest.hexdigest()}.json.gz"
        target.replace(final)
        return final


def capture(month, destination):
    if month.day != 1 or next_month(month) > datetime.now(timezone.utc).date():
        raise ValueError("Select a completed UTC calendar month")
    engine = analytics_storage_engine()
    try:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            conn.execute(text("SET LOCAL statement_timeout='30min'"))
            expected = {}
            for source, timestamp in SOURCES.items():
                count, days = conn.execute(
                    text(f"""
                    SELECT count(*), count(distinct {timestamp}::date)
                    FROM {source} WHERE partition_month=:month
                    AND {timestamp} >= :month AND {timestamp} < :end
                """),
                    {"month": month, "end": next_month(month)},
                ).one()
                if days != (next_month(month) - month).days:
                    raise ValueError(f"Incomplete UTC day coverage for {source}")
                expected[source] = count
            return write_archive(source_records(conn, month, expected), month, destination)
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("month", type=date.fromisoformat)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    args.destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    print(capture(args.month, args.destination))
