"""Validate and atomically publish completed months for the authenticated dashboard."""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.analytics_reporting.contract import START, next_month  # noqa: E402
from app.services.analytics_reporting.public_export import public_report  # noqa: E402
from app.services.analytics_reporting.storage import checksum  # noqa: E402
from db.migrations.analytics_storage import analytics_storage_engine  # noqa: E402
from scripts import frontend_crawlers  # noqa: E402
from scripts.capture_dashboard_month import capture  # noqa: E402
from scripts.update_monthly_analytics import reporting_boundary, update  # noqa: E402


def read_json(path):
    return json.loads(path.read_bytes())


def supplemental_month(month):
    engine = analytics_storage_engine()
    try:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            conn.execute(text("SET LOCAL statement_timeout='120s'"))
            params = {"start": month, "end": next_month(month)}
            rows = (
                conn.execute(
                    text("""
                SELECT encode(sha256(convert_to(nullif(trim(query),''),'UTF8')),'hex') AS hash,
                       count(*) AS searches, count(*) FILTER (WHERE zero_results) AS zero
                FROM analytics_searches WHERE occurred_at >= :start AND occurred_at < :end
                GROUP BY 1
            """),
                    params,
                )
                .mappings()
                .all()
            )
            hashes = sorted(row["hash"] for row in rows if row["hash"])
            events, engaged = conn.execute(
                text("""
                SELECT count(*), count(DISTINCT visit_token) FROM analytics_events
                WHERE occurred_at >= :start AND occurred_at < :end
            """),
                params,
            ).one()
            return {
                "searches": sum(row["searches"] for row in rows),
                "with_query": sum(row["searches"] for row in rows if row["hash"]),
                "zero_with_query": sum(row["zero"] for row in rows if row["hash"]),
                "distinct_queries": len(hashes),
                "queryHashes": hashes,
                "engaged_visits": engaged,
                "events": events,
            }
    finally:
        engine.dispose()


def inputs_for(root, through, pending_counts):
    inputs = root / "inputs"
    inputs.mkdir(exist_ok=True)
    archives, supplemental, distinct = [], {}, set()
    cumulative = {"searches": 0, "with_query": 0, "zero_with_query": 0}
    month = START
    while month < through:
        key = month.strftime("%Y-%m")
        files = list(inputs.glob(f"{key}-*.json.gz"))
        if len(files) > 1:
            raise ValueError(f"Multiple archive revisions supplied for {key}")
        if not files:
            if month < date(2026, 11, 1):
                raise ValueError(f"Install the preserved historical archive for {key}")
            files.append(capture(month, inputs))
        archives.extend(files)
        path = inputs / f"{key}-counts.json"
        if not path.exists():
            counts = supplemental_month(month)
            pending = pending_counts / path.name
            pending.write_text(json.dumps(counts))
        else:
            counts = read_json(path)
        distinct.update(counts.pop("queryHashes"))
        supplemental[key] = counts
        for metric in cumulative:
            cumulative[metric] += counts[metric]
        month = next_month(month)
    supplemental["all"] = {**cumulative, "distinct_queries": len(distinct)}
    return archives, supplemental


def validate_generation(stage, supplemental, latest):
    manifest = read_json(stage / "private-analytics-reports/manifest.json")
    snapshot = read_json(stage / "snapshot.json")
    if manifest["latest"] != latest or snapshot["manifest"] != manifest:
        raise ValueError("Dashboard and download periods differ")
    for entry in manifest["periods"]:
        period = entry["id"]
        directory = stage / "private-analytics-reports" / period / entry["revision"]
        report = read_json(directory / "report.json")
        packet = entry["evidence"]["checksum"]
        evidence = read_json(directory / f"evidence-{packet}.json")
        if (
            report != public_report(report)
            or checksum(report) != entry["previewChecksum"]
            or report["revision"] != entry["revision"]
            or evidence["reportChecksum"] != checksum(report)
            or evidence["verification"]["preservedInputReplay"] != "passed"
            or evidence["verification"]["dailyCalendar"] != "passed"
            or evidence["evidenceChecksum"] != packet
            or checksum({k: v for k, v in evidence.items() if k != "evidenceChecksum"}) != packet
        ):
            raise ValueError(f"Invalid evidence for {period}")
        for filename in ("tables.zip", f"evidence-{packet}.zip"):
            with zipfile.ZipFile(directory / filename) as archive:
                if archive.testzip() or json.loads(archive.read("report.json")) != report:
                    raise ValueError(f"Invalid report download for {period}")
        if period != "all" and report["totals"]["events"] != supplemental[period]["events"]:
            raise ValueError(f"Event count mismatch for {period}")
        if report["totals"]["searches"] != supplemental[period]["searches"]:
            raise ValueError(f"Search count mismatch for {period}")
        if period >= "2026-09" and period != "all":
            summary = snapshot["september2026"]["monthlySnapshots"][period]["summary"]
            for metric, field in (
                ("requests", "requests"),
                ("searches", "searches"),
                ("events", "events"),
                ("views", "resourceViews"),
                ("downloads", "downloadClicks"),
                ("impressions", "impressions"),
            ):
                if summary[field] != report["totals"][metric]:
                    raise ValueError(f"Snapshot {metric} mismatch for {period}")
            if summary["uniqueEngagedVisits"] != supplemental[period]["engaged_visits"]:
                raise ValueError(f"Visit count mismatch for {period}")


def publish(root, frontend, through, *, replay=False):
    latest = (through - timedelta(days=1)).strftime("%Y-%m")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        delivery = root / "delivery"
        delivery.mkdir(exist_ok=True)
        current = delivery / "current"
        if current.exists():
            existing = read_json(current / "private-analytics-reports/manifest.json")
            if existing["latest"] > latest or (existing["latest"] == latest and not replay):
                print(f"Dashboard already includes {latest}")
                return
        generations = delivery / "generations"
        generations.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as temporary:
            temporary = Path(temporary)
            pending_counts = temporary / "counts"
            pending_counts.mkdir()
            archives, supplemental = inputs_for(root, through, pending_counts)
            stage = temporary / "frontend"
            shutil.copytree(frontend / "src/data/analytics", stage / "src/data/analytics")
            counts = temporary / "counts.json"
            counts.write_text(json.dumps(supplemental))
            update(archives, counts, stage, through, disk_backed=True)
            subprocess.run(
                [
                    "node",
                    str(frontend / "analytics-writer.cjs"),
                    str(stage),
                    str(stage / "snapshot.json"),
                ],
                check=True,
            )
            if through > frontend_crawlers.START:
                frontend_crawlers.rollup(root, datetime.now(timezone.utc).date())
                snapshot_path = stage / "snapshot.json"
                snapshot = read_json(snapshot_path)
                snapshot["frontendCrawlerTraffic"] = frontend_crawlers.report(root, through)
                frontend_crawlers.write_json(snapshot_path, snapshot)
            validate_generation(stage, supplemental, latest)
            # Immutable downloads stay reachable for readers holding an older generation.
            public = stage / "private-analytics-reports"
            for file in public.glob("*/*/*"):
                dest = delivery / "downloads" / file.relative_to(public)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    if dest.read_bytes() != file.read_bytes():
                        raise ValueError("Immutable download collision")
                else:
                    os.link(file, dest)
            generation = (
                generations
                / f"{latest}-{hashlib.sha256((stage / 'snapshot.json').read_bytes()).hexdigest()}"
            )
            if not generation.exists():
                stage.rename(generation)
            for path in pending_counts.iterdir():
                path.replace(root / "inputs" / path.name)
            pending = temporary / "current"
            pending.symlink_to(generation.relative_to(delivery))
            pending.replace(current)
        print(f"Published verified dashboard through {latest}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=os.environ.get("ANALYTICS_DASHBOARD_ROOT"))
    parser.add_argument("--frontend", type=Path, default=Path("/app/frontend"))
    parser.add_argument(
        "--replay", action="store_true", help="Rebuild and validate an already published month"
    )
    args = parser.parse_args()
    if args.root is None:
        parser.error("Configure a private persistent dashboard directory")
    os.umask(0o077)
    publish(args.root.resolve(), args.frontend.resolve(), reporting_boundary(), replay=args.replay)
