"""Import a pinned GeoParquet release. Ready releases are immutable."""

import json
import re
from pathlib import Path

import duckdb
from shapely import from_wkb, to_wkb
from shapely.ops import unary_union

from app.services.extent.classifier import STATE_CODES, normalize_land
from db.database import database

DIVISION_COLUMNS = {
    "id",
    "names",
    "subtype",
    "country",
    "region",
    "parent_division_id",
    "hierarchies",
    "version",
    "sources",
}
AREA_COLUMNS = {
    "id",
    "division_id",
    "geometry",
    "is_land",
    "version",
    "sources",
    "subtype",
    "country",
}


def validate_schema(columns, required):
    missing = required - set(columns)
    if missing:
        raise ValueError(f"Unsupported Overture schema: missing {sorted(missing)}")


def selected_divisions(records):
    """Retain classification entities plus their actual default ancestors."""
    by_id = {r["id"]: r for r in records}
    selected = {
        r["id"]
        for r in records
        if r["subtype"] == "country"
        or (
            r["country"] == "US"
            and (
                (r["subtype"] == "region" and r.get("region") in {f"US-{c}" for c in STATE_CODES})
                or (r["subtype"] == "county" and state_id(r, by_id) is not None)
            )
        )
    }
    pending = list(selected)
    while pending:
        record = by_id[pending.pop()]
        parent = record.get("parent_division_id")
        if parent and parent not in selected:
            if parent not in by_id:
                raise ValueError(f"Missing default ancestor {parent}")
            selected.add(parent)
            pending.append(parent)
    return [by_id[key] for key in sorted(selected)]


def state_id(record, by_id):
    visited = set()
    current = record
    while current:
        if current["id"] in visited:
            raise ValueError("Cyclic Overture hierarchy")
        visited.add(current["id"])
        if current["subtype"] == "region" and current.get("region") in {
            f"US-{code}" for code in STATE_CODES
        }:
            return current["id"]
        parent = current.get("parent_division_id")
        if parent and parent not in by_id:
            raise ValueError(f"Missing default ancestor {parent}")
        current = by_id.get(parent)
    return None


def normalized_footprint(geometries):
    """Allow disjoint pieces and identical duplicates; flag competing overlaps."""
    unique = []
    ambiguous = False
    for geometry in geometries:
        land = normalize_land(geometry)
        if any(land.equals(previous) for previous in unique):
            continue
        if any(land.intersection(previous).area > 1e-10 for previous in unique):
            ambiguous = True
        unique.append(land)
    return unary_union(unique), ambiguous


def extract_table(connection, kind, required, source, target):
    """Validate and checkpoint one filtered table; points never become land geometry."""
    if not target.exists():
        print(f"Extracting Overture {kind} into {target}", flush=True)
        location = f"{source}/type={kind}/*"
        description = connection.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [location]
        ).fetchall()
        columns = {r[0]: r[1] for r in description}
        validate_schema(columns, required)
        # Import all coarse ancestors; only U.S. counties are needed in v1.
        where = (
            "(subtype IN ('country','dependency','macroregion','region','macrocounty') "
            "OR (country='US' AND subtype='county'))"
        )
        if kind == "division_area":
            where = (
                "is_land = true AND (subtype='country' OR "
                "(country='US' AND subtype IN ('region','county')))"
            )
        partial = target.with_suffix(".partial.parquet")
        partial.unlink(missing_ok=True)
        # DuckDB parameters cannot bind COPY destinations; quote as SQL literals.
        dest = str(partial).replace("'", "''")
        location_sql = location.replace("'", "''")
        connection.execute(
            f"COPY (SELECT * FROM read_parquet('{location_sql}') WHERE {where}) "
            f"TO '{dest}' (FORMAT PARQUET, ROW_GROUP_SIZE 2048)"
        )
        partial.replace(target)
    description = connection.execute(
        "DESCRIBE SELECT * FROM read_parquet(?)", [str(target)]
    ).fetchall()
    schema = {r[0]: r[1] for r in description}
    validate_schema(schema, required)
    return schema


def extract_release(release, cache_dir, source=None):
    """Filtered Parquet files are restartable download checkpoints, never tracked assets."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", release):
        raise ValueError("Expected an explicit Overture release YYYY-MM-DD.N")
    root = Path(cache_dir) / release
    root.mkdir(parents=True, exist_ok=True)
    source = source or ("s3://overturemaps-us-west-2/release/" + release + "/theme=divisions")
    connection = duckdb.connect()
    try:
        connection.execute("INSTALL spatial")
        connection.execute("LOAD spatial")
        connection.execute("INSTALL httpfs")
        connection.execute("LOAD httpfs")
        connection.execute("SET s3_region='us-west-2'")
        connection.execute("SET http_timeout=120")
        schemas = {}
        for kind, required in (("division", DIVISION_COLUMNS), ("division_area", AREA_COLUMNS)):
            target = root / f"{kind}.parquet"
            schemas[kind] = extract_table(connection, kind, required, source, target)
        divs = connection.execute(
            """
            SELECT id, names.primary AS name, subtype, country, region, parent_division_id,
                to_json(hierarchies), version, to_json(sources)
            FROM read_parquet(?)
            """,
            [str(root / "division.parquet")],
        ).fetchall()
        records = [
            dict(
                zip(
                    (
                        "id",
                        "name",
                        "subtype",
                        "country",
                        "region",
                        "parent_division_id",
                        "hierarchies",
                        "version",
                        "sources",
                    ),
                    row,
                )
            )
            for row in divs
        ]
        geometry_sql = (
            "geometry" if schemas["division_area"]["geometry"] == "BLOB" else "ST_AsWKB(geometry)"
        )
        areas = connection.execute(
            f"""
            SELECT id, division_id, version, to_json(sources), {geometry_sql}
            FROM read_parquet(?) WHERE is_land = true
            """,
            [str(root / "division_area.parquet")],
        ).fetchall()
        return records, areas, schemas
    finally:
        connection.close()


async def import_records(release, records, areas, schemas):
    existing = await database.fetch_val(
        "SELECT status FROM overture_releases WHERE release=:release", {"release": release}
    )
    if existing == "ready":
        return {"release": release, "status": "already_ready"}
    records = selected_divisions(records)
    by_id = {r["id"]: r for r in records}
    region_codes = {
        r["region"] for r in records if r["subtype"] == "region" and r["country"] == "US"
    }
    if not {f"US-{code}" for code in STATE_CODES} <= region_codes:
        raise ValueError("Release lacks one or more U.S. states/D.C.")
    grouped = {}
    accepted = []
    for area_id, division_id, version, sources, wkb in areas:
        if division_id not in by_id:
            continue
        land = normalize_land(from_wkb(bytes(wkb)))
        grouped.setdefault(division_id, []).append(land)
        accepted.append(
            {
                "release": release,
                "id": area_id,
                "division": division_id,
                "version": version,
                "sources": sources or "[]",
                "wkb": to_wkb(land).hex(),
            }
        )
    needed = {
        r["id"]
        for r in records
        if r["subtype"] in {"country", "region", "county"}
        and (r["subtype"] == "country" or r["country"] == "US")
    }
    missing = needed - grouped.keys()
    if missing:
        raise ValueError(f"Release lacks land boundaries for {len(missing)} divisions")
    async with database.transaction():
        await database.execute(
            """
            INSERT INTO overture_releases(release,schema_info,status)
            VALUES (:release,CAST(:schema AS jsonb),'staging')
            """,
            {"release": release, "schema": json.dumps(schemas)},
        )
        await database.execute_many(
            """
            INSERT INTO gazetteer_overture_divisions
            (release,id,name,subtype,country,region,parent_id,state_id,hierarchies,version,sources)
            VALUES (:release,:id,:name,:subtype,:country,:region,:parent,:state,
                    CAST(:hierarchies AS jsonb),:version,CAST(:sources AS jsonb))
            """,
            [
                {
                    "release": release,
                    "id": r["id"],
                    "name": r["name"],
                    "subtype": r["subtype"],
                    "country": r["country"],
                    "region": r.get("region"),
                    "parent": r.get("parent_division_id"),
                    "state": state_id(r, by_id),
                    "hierarchies": r["hierarchies"] or "[]",
                    "version": r["version"],
                    "sources": r["sources"] or "[]",
                }
                for r in records
            ],
        )
        await database.execute_many(
            """
            INSERT INTO gazetteer_overture_areas(release,id,division_id,version,sources,geometry)
            VALUES (:release,:id,:division,:version,CAST(:sources AS jsonb),
                    ST_Multi(ST_GeomFromWKB(decode(:wkb,'hex'),4326)))
            """,
            accepted,
        )
        for division_id, geometries in grouped.items():
            geometry, ambiguous = normalized_footprint(geometries)
            await database.execute(
                """
                INSERT INTO gazetteer_overture_land(release,division_id,geometry,ambiguous)
                VALUES (:release,:division,
                    ST_Multi(ST_GeomFromWKB(decode(:wkb,'hex'),4326)),:ambiguous)
                """,
                {
                    "release": release,
                    "division": division_id,
                    "wkb": to_wkb(geometry).hex(),
                    "ambiguous": ambiguous,
                },
            )
        await database.execute(
            "UPDATE overture_releases SET status='ready' WHERE release=:release",
            {"release": release},
        )
    return {
        "release": release,
        "status": "ready",
        "divisions": len(records),
        "areas": len(accepted),
    }
