import pytest
from shapely.geometry import MultiPolygon, Polygon, box

from app.gazetteer.importers.overture_importer import (
    normalized_footprint,
    selected_divisions,
    state_id,
    validate_schema,
)
from app.services.extent.classifier import (
    Classifier,
    Reference,
    area,
    envelope,
    fingerprint,
    normalize_land,
    parse_bbox,
)


@pytest.fixture
def classifier():
    # Synthetic administrative rectangles: no upstream licensed geometry in these fixtures.
    refs = [
        Reference("us", "United States", "country", "US", None, None, box(-130, 20, -60, 55)),
        Reference("is", "Iceland", "country", "IS", None, None, box(-25, 63, -13, 67)),
        Reference("ca", "Canada", "country", "CA", None, None, box(-130, 55, -60, 80)),
        Reference(
            "pa", "Pennsylvania", "region", "US", "US-PA", "pa", box(-80.5, 39.7, -74.7, 42.3)
        ),
        Reference("oh", "Ohio", "region", "US", "US-OH", "oh", box(-84.8, 38.4, -80.5, 42)),
        Reference(
            "county", "Example County", "county", "US", "US-PA", "pa", box(-80.4, 40, -79.6, 40.8)
        ),
    ]
    return Classifier(refs, "2026-10-21.0")


@pytest.mark.parametrize(
    "bounds,category,states",
    [
        ("-80.5,39.7,-74.7,42.3", "statewide", ["pa"]),
        ("ENVELOPE(-80.5,-74.7,42.3,39.7)", "statewide", ["pa"]),
        ("-80.6,39.6,-74.6,42.4", "statewide", ["pa"]),
        ("-80.4,40,-79.6,40.8", "county_wide", ["pa"]),
        ("-80.3,40.1,-80.2,40.2", "local", ["pa"]),
        ("-80.4,40,-78,41.5", "regional", ["pa"]),
        ("-84.8,38.4,-74.7,42.3", "multi_state", ["oh", "pa"]),
        ("-130,20,-60,55", "national", []),
        ("-25,63,-13,67", "national", []),
        ("-22,64,-21,65", "unknown", []),
        ("-100,45,-90,65", "international", []),
        ("-180,-90,180,90", "global", []),
        ("-150,0,-149,1", "unknown", []),
        (None, "unknown", []),
        ("-80,40,-80,40", "unknown", []),
    ],
)
def test_classifications(classifier, bounds, category, states):
    result = classifier.classify(bounds)
    assert result["category"] == category
    assert [state["id"] for state in result["states"]] == states
    assert result["source"] == "overture"


def test_whole_area_thresholds():
    # Longitude strips at the same latitudes give controlled coverage/fit ratios.
    ref = Reference("pa", "Pennsylvania", "region", "US", "US-PA", "pa", box(0, 0, 10, 1))
    classifier = Classifier([ref], "test")
    assert classifier.classify("0,0,9,1")["category"] == "statewide"
    assert classifier.classify("0,0,8.99,1")["category"] == "regional"
    assert classifier.classify("0,0,12.5,1")["category"] == "statewide"
    assert classifier.classify("0,0,12.51,1")["category"] == "regional"


def test_dateline_and_islands():
    raw = Polygon([(170, 50), (-170, 50), (-170, 60), (170, 60), (170, 50)])
    land = normalize_land(raw)
    assert land.area == pytest.approx(200)
    assert envelope(land).area == pytest.approx(200)
    classifier = Classifier(
        [Reference("ak", "Alaska", "region", "US", "US-AK", "ak", land)], "test"
    )
    assert classifier.classify("170,50,-170,60")["category"] == "statewide"
    assert classifier.classify("-180,50,180,60")["category"] != "global"
    islands = MultiPolygon([box(-160, 20, -159, 21), box(-156, 19, -155, 20)])
    assert len(normalize_land(islands).geoms) == 2


@pytest.mark.parametrize(
    "raw", ["nan,0,1,1", "0,0,inf,1", "0,2,1,1", "0,0,181,1", "1,2,3", "", "0,0,0,1"]
)
def test_invalid_bounds(raw):
    with pytest.raises(ValueError):
        parse_bbox(raw)


def test_geographic_area_and_freshness():
    assert area(box(0, 0, 1, 1)) > area(box(0, 60, 1, 61)) * 1.9
    assert fingerprint("0,0,1,1", "r1") != fingerprint("0,0,1,1", "r2")
    assert fingerprint(None, "r1") != fingerprint("0,0,1,1", "r1")


def test_ambiguous_geometry(classifier):
    classifier.references[3].ambiguous = True
    assert classifier.classify("-80.5,39.7,-74.7,42.3")["reason"] == "ambiguous_reference"
    a = box(0, 0, 1, 1)
    assert normalized_footprint([a, a])[1] is False
    assert normalized_footprint([a, box(2, 0, 3, 1)])[1] is False
    assert normalized_footprint([a, box(0.5, 0, 1.5, 1)])[1] is True


def test_import_hierarchy_and_schema():
    us = {"id": "us", "subtype": "country", "country": "US"}
    pa = {
        "id": "pa",
        "subtype": "region",
        "country": "US",
        "region": "US-PA",
        "parent_division_id": "us",
    }
    county = {
        "id": "county",
        "subtype": "county",
        "country": "US",
        "region": "US-PA",
        "parent_division_id": "pa",
    }
    pr = {"id": "pr", "subtype": "dependency", "country": "PR"}
    records = selected_divisions([us, pa, county, pr])
    assert {r["id"] for r in records} == {"us", "pa", "county"}
    assert state_id(county, {r["id"]: r for r in records}) == "pa"
    with pytest.raises(ValueError, match="ancestor"):
        selected_divisions([county])
    with pytest.raises(ValueError, match="missing"):
        validate_schema({"id": "VARCHAR"}, {"id", "division_id"})


def test_polar_cap_is_not_collapsed():
    cap = normalize_land(box(-180, -90, 180, -70))
    classifier = Classifier(
        [Reference("aq", "Antarctica", "country", "AQ", None, None, cap)], "test"
    )
    assert classifier.classify("-180,-90,180,-70")["category"] == "national"


def test_county_uses_parent_when_optional_region_code_missing():
    records = [
        {"id": "us", "subtype": "country", "country": "US"},
        {
            "id": "pa",
            "subtype": "region",
            "country": "US",
            "region": "US-PA",
            "parent_division_id": "us",
        },
        {"id": "county", "subtype": "county", "country": "US", "parent_division_id": "pa"},
    ]
    assert {r["id"] for r in selected_divisions(records)} == {"us", "pa", "county"}


def test_small_coastal_county_and_local_tie():
    # A coastal county's envelope includes water; coverage uses only its land.
    coast = Polygon([(0, 0), (0.1, 0), (0.1, 0.1), (0, 0)])
    county = Reference("coast", "Coastal county", "county", "US", "US-PA", "pa", coast)
    state = Reference("pa", "Pennsylvania", "region", "US", "US-PA", "pa", box(0, 0, 5, 5))
    classifier = Classifier([state, county], "test")
    assert classifier.classify("0,0,0.1,0.1")["category"] == "county_wide"
    assert classifier.classify("0.04,0.01,0.05,0.02")["category"] == "local"
    duplicate = Reference("a", "Alternative county", "county", "US", "US-PA", "pa", coast)
    classifier = Classifier([county, duplicate, state], "test")
    assert classifier.classify("0.04,0.01,0.05,0.02")["divisions"][0]["id"] == "a"


def test_multistate_and_international_thresholds():
    refs = [
        Reference("a", "A", "region", "US", "US-PA", "a", box(0, 0, 10, 1)),
        Reference("b", "B", "region", "US", "US-OH", "b", box(10, 0, 20, 1)),
    ]
    classifier = Classifier(refs, "test")
    assert classifier.classify("8,0,12,1")["category"] == "multi_state"
    assert classifier.classify("8.01,0,12,1")["category"] == "regional"
    for ref in refs:
        ref.subtype = "country"
        ref.state_id = None
    classifier = Classifier(refs, "test")
    assert classifier.classify("6,0,11,1")["category"] == "international"
    assert classifier.classify("5.99,0,11,1")["category"] == "unknown"


def test_global_thresholds():
    classifier = Classifier([], "test")
    assert classifier.classify("-175,-80,175,80")["category"] == "global"
    assert classifier.classify("-174.99,-80,175,80")["category"] == "unknown"
    assert classifier.classify("-175,-79.99,175,80")["category"] == "unknown"


def test_parquet_extraction_preserves_landlocked_and_joins_division_ids(tmp_path):
    import duckdb

    from app.gazetteer.importers.overture_importer import AREA_COLUMNS, extract_table

    source = tmp_path / "source"
    partition = source / "type=division_area"
    partition.mkdir(parents=True)
    connection = duckdb.connect()
    try:
        connection.execute("""
            CREATE TABLE areas(id VARCHAR,division_id VARCHAR,geometry BLOB,is_land BOOLEAN,
              is_territorial BOOLEAN,version INTEGER,sources VARCHAR,
              subtype VARCHAR,country VARCHAR)
        """)
        connection.executemany(
            "INSERT INTO areas VALUES (?,?,?, ?,?,1,'[]','region','US')",
            [
                ("land-area", "pa-division", box(0, 0, 1, 1).wkb, True, False),
                ("maritime-area", "pa-division", box(0, 0, 2, 2).wkb, False, True),
                ("landlocked-area", "co-division", box(3, 0, 4, 1).wkb, True, True),
            ],
        )
        connection.table("areas").write_parquet(str(partition / "part.parquet"))
        target = tmp_path / "land.parquet"
        target.with_suffix(".partial.parquet").write_bytes(b"interrupted extraction")
        schema = extract_table(connection, "division_area", AREA_COLUMNS, str(source), target)
        assert schema["geometry"] == "BLOB"
        records = connection.execute(
            "SELECT id,division_id FROM read_parquet(?) ORDER BY id", [str(target)]
        ).fetchall()
        assert records == [("land-area", "pa-division"), ("landlocked-area", "co-division")]
        assert not target.with_suffix(".partial.parquet").exists()
        # Restart uses the complete checkpoint without requiring the source.
        assert extract_table(connection, "division_area", AREA_COLUMNS, "missing", target) == schema
    finally:
        connection.close()
