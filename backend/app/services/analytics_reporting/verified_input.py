"""Read a checksummed monthly archive without materializing its processing receipts."""

import gzip
import hashlib
import json
import re
import sqlite3
import tempfile
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date
from pathlib import Path

import ijson
from ijson.common import ObjectBuilder
from pydantic_core import from_json

from .archive import reconcile_dimension_rows, validate_dimension_metadata, validate_dimensions
from .contract import SOURCES, month_day_labels


class VerifiedInput(dict):
    """Report inputs with receipt counts computed during checksum-verified decoding."""

    def __init__(self, document, digest, source_counts):
        super().__init__(document)
        self.digest = digest
        self.source_counts = source_counts

    def __eq__(self, other):
        # Verification provenance does not change the report document's value.
        return super().__eq__(other)


class DigestReader:
    def __init__(self, stream):
        self.stream = stream
        self.hash = hashlib.sha256()

    def read(self, size=-1):
        data = self.stream.read(size)
        self.hash.update(data)
        return data


def json_value(events, first):
    builder = ObjectBuilder()
    event, value = first
    builder.event(event, value)
    depth = int(event in ("start_map", "start_array"))
    while depth:
        event, value = next(events)
        builder.event(event, value)
        if event in ("start_map", "start_array"):
            depth += 1
        elif event in ("end_map", "end_array"):
            depth -= 1
    return builder.value


def array_values(events):
    for item in events:
        if item[0] == "end_array":
            return
        yield json_value(events, item)


def map_entries(events):
    for event, key in events:
        if event == "end_map":
            return
        if event != "map_key":
            raise ValueError("Invalid archive object")
        yield key, json_value(events, next(events))


def report_fields(reader, month, scratch):
    # Stream individual catalog records and daily dimensions, including on first capture.
    # Materializing these first and then spilling them still exhausts the cron budget.
    events = iter(ijson.basic_parse(reader, use_float=True))
    if next(events)[0] != "start_map":
        raise ValueError("Expected a monthly archive")
    document = {}
    for event, key in events:
        if event == "end_map":
            break
        if event != "map_key":
            raise ValueError("Invalid monthly archive field")
        first = next(events)
        if key == "receipts":
            if first[0] != "start_array":
                raise ValueError("Invalid archive receipts")
            depth = 1
            for receipt_event, _ in events:
                if receipt_event in ("start_array", "start_map"):
                    depth += 1
                elif receipt_event in ("end_array", "end_map"):
                    depth -= 1
                if not depth:
                    break
        elif scratch is not None and key == "catalog" and first[0] == "start_map":
            document[key] = DiskCatalog(scratch / f"{month}.sqlite", map_entries(events))
        elif scratch is not None and key == "daily" and first[0] == "start_array":
            document[key] = DiskRows(scratch / f"{month}.jsonl", array_values(events))
        else:
            document[key] = json_value(events, first)
    if next(events, None) is not None:
        raise ValueError("Trailing archive data")
    return document


def verify_receipts(reader, document, month, scratch):
    valid_days = month_day_labels(month)
    counts = Counter()
    pending = defaultdict(Counter)
    with ExitStack() as stack:
        buckets = {}
        if scratch is not None:
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=scratch)))

        def flush():
            for (day, key), metrics in pending.items():
                if day not in buckets:
                    buckets[day] = stack.enter_context((temp / day).open("w+"))
                buckets[day].write(json.dumps([key, metrics], separators=(",", ":")) + "\n")
            pending.clear()

        for number, row in enumerate(ijson.items(reader, "receipts.item", use_float=True), 1):
            source, day = row["source"], row["metric_date"]
            if source not in SOURCES or day not in valid_days:
                raise ValueError("Receipt outside archive bounds")
            counts[source] += 1
            pending[day, row["dimension_key"]].update(row["contribution"])
            if scratch is not None and number % 20000 == 0:
                flush()
        if scratch is None:
            validate_dimensions(document, pending)
        else:
            flush()
            validate_dimension_metadata(document)
            daily = document["daily"]
            for day in set(buckets) | set(daily.ranges):
                expected = defaultdict(Counter)
                bucket = buckets.get(day)
                if bucket is not None:
                    bucket.seek(0)
                    for key, metrics in map(json.loads, bucket):
                        expected[day, key].update(metrics)
                reconcile_dimension_rows(daily.on(day), expected)
    return counts


def read_verified_input(path, scratch=None):
    match = re.fullmatch(r"(\d{4}-\d{2})-([a-f0-9]{64})\.json\.gz", path.name)
    if not match:
        raise ValueError("Expected a checksummed monthly archive filename")
    month = date.fromisoformat(match[1] + "-01")
    # Read the same file descriptor twice and authenticate both passes.
    with path.open("rb") as raw:
        with gzip.GzipFile(fileobj=raw) as gz:
            reader = DigestReader(gz)
            document = report_fields(reader, month, scratch)
            if reader.hash.hexdigest() != match[2] or document["month"] != str(month):
                raise ValueError("Archive checksum or month mismatch")
        raw.seek(0)
        with gzip.GzipFile(fileobj=raw) as gz:
            reader = DigestReader(gz)
            counts = verify_receipts(reader, document, month, scratch)
            if reader.hash.hexdigest() != match[2]:
                raise ValueError("Archive checksum mismatch")
    for source in SOURCES:
        baseline = document["coverage"]["sources"].get(source)
        if baseline is not None and (type(baseline) is not int or counts[source] != baseline):
            raise ValueError("Processing receipts do not match the declared source baseline")
    return VerifiedInput(document, match[2], counts)


class DiskCatalog:
    """A read-only catalog shared by the repeated report projections."""

    def __init__(self, path, catalog):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE catalog (id TEXT PRIMARY KEY, data TEXT) WITHOUT ROWID")
        self.db.executemany(
            "INSERT INTO catalog VALUES (?,?)",
            ((key, json.dumps(value, separators=(",", ":"))) for key, value in catalog),
        )
        self.db.commit()

    def get(self, key, default=None):
        row = self.db.execute("SELECT data FROM catalog WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def items(self):
        for key, value in self.db.execute("SELECT id,data FROM catalog ORDER BY id"):
            yield key, json.loads(value)

    def values(self):
        return (value for _, value in self.items())


class DiskRows:
    """Retain archive order for replay and index contiguous spans for day-wise validation."""

    def __init__(self, path, rows):
        self.path = path
        self.ranges = defaultdict(list)
        previous = None
        with path.open("wb") as stream:
            for row in rows:
                day = row["metric_date"]
                if previous != day:
                    span = [stream.tell(), 0]
                    self.ranges[day].append(span)
                    previous = day
                stream.write(json.dumps(row, separators=(",", ":")).encode() + b"\n")
                span[1] = stream.tell()

    def __iter__(self):
        with self.path.open("rb") as stream:
            yield from map(from_json, stream)

    def on(self, day):
        with self.path.open("rb") as stream:
            for start, end in self.ranges.get(day, []):
                stream.seek(start)
                while stream.tell() < end:
                    yield from_json(stream.readline())
