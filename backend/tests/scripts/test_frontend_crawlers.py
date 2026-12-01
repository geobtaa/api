import json
from datetime import date

import pytest

from scripts.frontend_crawlers import nginx_config, report, rollup


def test_rollup_retries_overlap_gaps_and_retention(tmp_path):
    spool = tmp_path / "crawler-spool"
    spool.mkdir()
    seed = tmp_path / "crawler-seed"
    seed.mkdir()
    day = date(2026, 12, 1)
    (seed / f"{day}.json").write_text(json.dumps({"minutes": ["00:01"], "counts": {"bing": 2}}))
    log = spool / f"{day}.log"
    log.write_text("00:01 tick\n00:01 google\n00:02 browser_like\n00:02 unknown\n")
    (spool / "2026-12-02.log").write_text("00:00 tick\n")
    for today in (day, date(2026, 12, 11), date(2026, 12, 12)):
        rollup(tmp_path, today)
    assert not log.exists()
    rows = report(tmp_path, date(2027, 1, 1))["2026-12"]
    assert len(rows) == 31
    assert rows[0] == {"date": str(day), "observedMinutes": 2, "crawlerGets": 3, "resourceGets": 5}
    assert rows[1]["crawlerGets"] == rows[1]["resourceGets"] == 0
    assert rows[2]["crawlerGets"] is None


def test_invalid_completed_record_preserves_archived_counts(tmp_path):
    spool = tmp_path / "crawler-spool"
    spool.mkdir()
    today = date(2026, 12, 2)
    path = spool / "2026-12-01.log"
    path.write_text("00:01 bing\n")
    rollup(tmp_path, today)
    path.write_text("00:01 invalid\n")
    with pytest.raises(ValueError):
        rollup(tmp_path, today)
    assert report(tmp_path, today)["2026-12"][0]["crawlerGets"] == 1
    assert path.exists()


def test_config_records_only_time_and_class(tmp_path):
    nginx_config(tmp_path)
    config = (tmp_path / "crawler-http.generated.conf").read_text()
    assert "log_format crawler_counts '$crawler_minute $crawler_record';" in config
    assert "googlebot" in config and "GET:/resources/" in config
