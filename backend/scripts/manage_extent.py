#!/usr/bin/env python3
"""Local Overture import, resumable enrichment, and read-only classification audit."""

import argparse
import asyncio
import json
from collections import Counter
from pathlib import Path

from app.gazetteer.importers.overture_importer import extract_release, import_records
from app.services.extent.classifier import DEFAULT_RELEASE
from app.services.extent.service import enrich_resource, load_classifier
from db.database import database


async def run(args):
    await database.connect()
    try:
        if args.command == "import":
            records, areas, schemas = await asyncio.to_thread(
                extract_release, args.release, args.cache_dir, args.source
            )
            print(json.dumps(await import_records(args.release, records, areas, schemas)))
            return
        await load_classifier(args.release)
        counts, reasons = Counter(), Counter()
        last = args.after
        report = Path(args.report).open("w") if args.report else None
        try:
            while True:
                rows = await database.fetch_all(
                    """
                    SELECT id,dcat_bbox,dct_title_s FROM resources
                    WHERE id > :last ORDER BY id LIMIT :batch
                    """,
                    {"last": last, "batch": args.batch_size},
                )
                if not rows:
                    break
                for row in rows:
                    result = await enrich_resource(
                        dict(row), args.release, persist=args.command == "backfill"
                    )
                    counts[result["category"]] += 1
                    reasons[result["reason"]] += 1
                    near = any(
                        abs(m["coverage"] - 0.90) <= 0.03
                        or abs(m["extent_fit"] - 0.80) <= 0.03
                        or (m.get("subtype") == "region" and abs(m["coverage"] - 0.20) <= 0.03)
                        or abs(m.get("land_share", 0) - 0.20) <= 0.03
                        for m in result["metrics"]
                    )
                    pa = any(s.get("region") == "US-PA" for s in result["states"])
                    # Audit cue only: text never changes a geometric classification.
                    suspect = (
                        pa
                        and result["category"] == "statewide"
                        and any(
                            word in (row["dct_title_s"] or "").lower()
                            for word in ("coal", "county", "quadrangle", "township", "portion")
                        )
                    )
                    if report:
                        report.write(
                            json.dumps(
                                {
                                    "id": row["id"],
                                    "title": row["dct_title_s"],
                                    "bbox": row["dcat_bbox"],
                                    "near_threshold": near,
                                    "review_metadata": suspect,
                                    **result,
                                }
                            )
                            + "\n"
                        )
                    last = row["id"]
                print(json.dumps({"after": last, "counts": counts, "reasons": reasons}), flush=True)
        finally:
            if report:
                report.close()
    finally:
        await database.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("import", "backfill", "audit"))
    parser.add_argument("--release", default=DEFAULT_RELEASE)
    parser.add_argument("--cache-dir", default="/tmp/btaa-overture")
    parser.add_argument("--source", help="Optional local GeoParquet release directory")
    parser.add_argument("--after", default="", help="Resume after this resource ID")
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--report", help="JSONL audit output (outside the repository)")
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
