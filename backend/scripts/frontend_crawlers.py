"""Preserve anonymous daily counts of frontend resource-page GETs, in UTC."""

import argparse
import fcntl
import json
import os
import re
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

START = date(2026, 12, 1)
# First match wins. Browser-compatible strings are common in declared crawler UAs.
FAMILIES = {
    "google": "googlebot|googleother|storebot-google|google-inspectiontool",
    "bing": "bingbot|bingpreview|msnbot",
    "openai": "gptbot|oai-searchbot",
    "anthropic": "claudebot|claude-searchbot|anthropic-ai",
    "apple": "applebot",
    "amazon": "amazonbot",
    "seo_archive": "ahrefsbot|semrushbot|dotbot|mj12bot|petalbot|ccbot|archive[.]org_bot",
    "other_crawler": (
        "bot([^a-z0-9_]|$)|crawler|spider|slurp|facebookexternalhit|google-richresultstest"
    ),
    "tool": (
        "curl|wget|python-requests|go-http-client|java/|aiohttp|libwww|headless|"
        "okhttp|scrapy|playwright"
    ),
    "browser_like": "mozilla/|chrome/|safari/|firefox/|edg/",
}
LABELS = {*FAMILIES, "unknown"}
CRAWLERS = LABELS - {"tool", "browser_like", "unknown"}
MINUTE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def nginx_config(directory):
    rules = "\n".join(f'    "~*{pattern}" {label};' for label, pattern in FAMILIES.items())
    (directory / "crawler-http.generated.conf").write_text(
        f"map $http_user_agent $crawler_family {{\n{rules}\n    default unknown;\n}}\n"
        + """map "$request_method:$request_uri" $crawler_record {
    "~^GET:/resources/[^/?]+/?(?:[?].*)?$" $crawler_family;
    "GET:/api/docs" tick;
    default "";
}
map $time_iso8601 $crawler_day { "~^(?<crawl_date>[0-9-]+)T" $crawl_date; }
map $time_iso8601 $crawler_minute { "~^.*T(?<crawl_min>[0-9][0-9]:[0-9][0-9]):" $crawl_min; }
log_format crawler_counts '$crawler_minute $crawler_record';
"""
    )
    (directory / "crawler-server.generated.conf").write_text(
        "access_log /var/spool/frontend-crawlers/$crawler_day.log "
        "crawler_counts if=$crawler_record;\n"
    )


def write_json(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
        try:
            json.dump(data, output, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    os.replace(tmp, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def read_day(path, live):
    counts, minutes = Counter(), set()
    with path.open("rb") as source:
        for raw in source:
            if live and not raw.endswith(b"\n"):
                break
            minute, family = raw.decode("ascii").rstrip("\n").split(" ")
            if not MINUTE.fullmatch(minute) or (family not in LABELS and family != "tick"):
                raise ValueError("Invalid frontend count record")
            minutes.add(minute)
            if family != "tick":
                counts[family] += 1
    return counts, minutes


def rollup(root, today):
    spool, archive = root / "crawler-spool", root / "crawler-days"
    if not spool.is_dir():
        raise ValueError("Frontend count spool is unavailable")
    archive.mkdir(exist_ok=True)
    with (archive / "rollup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        seeds = root / "crawler-seed"
        for name in sorted(
            {p.stem for p in spool.glob("*.log")} | {p.stem for p in seeds.glob("*.json")}
        ):
            day = date.fromisoformat(name)
            if day < START or day > today:
                continue
            source = spool / f"{name}.log"
            dest = archive / f"{name}.json"
            seed = seeds / f"{name}.json"
            if not source.exists() and dest.exists() and day < today - timedelta(days=7):
                continue
            counts, minutes = (
                read_day(source, day == today) if source.exists() else (Counter(), set())
            )
            if seed.exists():
                previous = json.loads(seed.read_bytes())
                counts.update(previous["counts"])
                minutes.update(previous["minutes"])
            if not minutes or any(not MINUTE.fullmatch(m) for m in minutes):
                raise ValueError("Invalid or missing frontend coverage")
            if any(k not in LABELS or type(v) is not int or v < 0 for k, v in counts.items()):
                raise ValueError("Invalid frontend counts")
            if dest.exists():
                saved = json.loads(dest.read_bytes())
                if saved["observedMinutes"] > len(minutes) or any(
                    counts[k] < v for k, v in saved["families"].items()
                ):
                    raise ValueError("Frontend count source shrank; previous daily counts retained")
            write_json(
                dest, {"day": name, "observedMinutes": len(minutes), "families": dict(counts)}
            )
            if source.exists() and day < today - timedelta(days=7):
                source.unlink()


def report(root, through):
    """Include missing days explicitly. A zero requires observed log coverage."""
    result = {}
    day = START
    while day < through:
        path = root / "crawler-days" / f"{day}.json"
        row = {"date": str(day), "observedMinutes": 0, "crawlerGets": None, "resourceGets": None}
        if path.exists():
            data = json.loads(path.read_bytes())
            families = data["families"]
            if (
                data["day"] != str(day)
                or type(data["observedMinutes"]) is not int
                or not 1 <= data["observedMinutes"] <= 1440
                or any(k not in LABELS or type(v) is not int or v < 0 for k, v in families.items())
            ):
                raise ValueError("Invalid archived frontend counts")
            row.update(
                observedMinutes=data["observedMinutes"],
                crawlerGets=sum(families.get(k, 0) for k in CRAWLERS),
                resourceGets=sum(families.values()),
            )
        result.setdefault(day.strftime("%Y-%m"), []).append(row)
        day += timedelta(days=1)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("nginx", "rollup"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.action == "nginx":
        nginx_config(args.directory)
    else:
        os.umask(0o077)
        rollup(args.directory, datetime.now(timezone.utc).date())
