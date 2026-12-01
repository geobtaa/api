"""Read a checksummed monthly archive without materializing its processing receipts."""

import gzip
import hashlib
import re
from collections import Counter, defaultdict
from datetime import date

import ijson
from ijson.common import ObjectBuilder

from .archive import validate_dimensions
from .contract import SOURCES, next_month


class VerifiedInput(dict):
    """Report inputs with receipt counts computed during checksum-verified decoding."""

    def __init__(self, document, digest, source_counts):
        super().__init__(document)
        self.digest = digest
        self.source_counts = source_counts


class DigestReader:
    def __init__(self, stream):
        self.stream = stream
        self.hash = hashlib.sha256()

    def read(self, size=-1):
        data = self.stream.read(size)
        self.hash.update(data)
        return data


def read_verified_input(path, scratch=None):
    match = re.fullmatch(r"(\d{4}-\d{2})-([a-f0-9]{64})\.json\.gz", path.name)
    if not match:
        raise ValueError("Expected a checksummed monthly archive filename")
    month = date.fromisoformat(match[1] + "-01")
    start, end = str(month), str(next_month(month))
    expected = defaultdict(Counter)
    counts = Counter()
    # Preserve the whole reporting document except the multi-million-row receipt array.
    # Both passes use the same open file descriptor. Verify bytes on both passes.
    builder = ObjectBuilder()
    with path.open("rb") as raw:
        with gzip.GzipFile(fileobj=raw) as gz:
            reader = DigestReader(gz)
            for prefix, event, value in ijson.parse(reader, use_float=True):
                if prefix == "receipts" or prefix.startswith("receipts."):
                    continue
                if not prefix and event == "map_key" and value == "receipts":
                    continue
                builder.event(event, value)
            if reader.hash.hexdigest() != match[2]:
                raise ValueError("Archive checksum mismatch")
        document = builder.value
        if scratch is not None:
            document["catalog"] = DiskCatalog(scratch / f"{month}.sqlite", document["catalog"])
            document["daily"] = DiskRows(scratch / f"{month}.jsonl", document["daily"])
        raw.seek(0)
        with gzip.GzipFile(fileobj=raw) as gz:
            reader = DigestReader(gz)
            for row in ijson.items(reader, "receipts.item", use_float=True):
                source, day = row["source"], row["metric_date"]
                if source not in SOURCES or not start <= day < end:
                    raise ValueError("Receipt outside archive bounds")
                counts[source] += 1
                expected[day, row["dimension_key"]].update(row["contribution"])
            if reader.hash.hexdigest() != match[2]:
                raise ValueError("Archive checksum mismatch")
    document = builder.value
    if document["month"] != start:
        raise ValueError("Archive month mismatch")
    validate_dimensions(document, expected)
    for source in SOURCES:
        baseline = document["coverage"]["sources"].get(source)
        if baseline is not None and (type(baseline) is not int or counts[source] != baseline):
            raise ValueError("Processing receipts do not match the declared source baseline")
    return VerifiedInput(document, match[2], counts)


class DiskCatalog:
    """A read-only catalog shared by the repeated report projections."""

    def __init__(self, path, catalog):
        import json
        import sqlite3

        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE catalog (id TEXT PRIMARY KEY, data TEXT) WITHOUT ROWID")
        self.db.executemany(
            "INSERT INTO catalog VALUES (?,?)",
            ((key, json.dumps(value, separators=(",", ":"))) for key, value in catalog.items()),
        )
        self.db.commit()

    def get(self, key, default=None):
        import json

        row = self.db.execute("SELECT data FROM catalog WHERE id=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def items(self):
        import json

        for key, value in self.db.execute("SELECT id,data FROM catalog ORDER BY id"):
            yield key, json.loads(value)

    def values(self):
        return (value for _, value in self.items())


class DiskRows:
    def __init__(self, path, rows):
        import json

        self.path = path
        with path.open("w") as stream:
            for row in rows:
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")

    def __iter__(self):
        import json

        with self.path.open() as stream:
            yield from map(json.loads, stream)
