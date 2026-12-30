"""Synthetic GEOMGv1 examples; never copy staff exports into the repository."""

import csv
import io
import json
from uuid import uuid4

import pytest
from test_managing_sets import headers
from test_resource_csv import document, preview
from test_resource_editor import seed
from test_resources import BASE
from test_resources import api as resource_api

from app.resources.csv_schema import validate_export
from app.resources.models import resources
from app.url_ids import encode_id

api = resource_api
pytestmark = pytest.mark.integration


async def test_primary_import_evidence_and_copy_roundtrip(api):
    client, _, scope, _ = await seed(api)
    source = document(
        [
            "ID",
            "Title",
            "Description",
            "Resource Class",
            "Index Year",
            "Georeferenced",
            "Provenance",
            "Publication State",
            "Harvest Workflow",
            "Admin Note",
        ],
        [
            "primary-example",
            'Synthetic, quoted "map"',
            "First paragraph\ncontinued|Second",
            "Maps|Datasets",
            "1900|2000",
            "false",
            "Source statement",
            "draft",
            "legacy-workflow",
            "Synthetic internal note",
        ],
    )
    body, plan = await preview(client, scope, source, "create")
    assert plan["ready"] == 1
    assert any("Admin Note" in item for item in plan["items"][0]["warnings"])
    response = await client.post(BASE + "/csv/import", headers=headers(uuid4()), json=body)
    assert response.status_code == 200, response.text
    saved = (await client.get(BASE + "/" + encode_id("primary-example"), params={})).json()
    assert saved["metadata"]["b1g_dct_provenance_sm"] == ["Source statement"]
    assert saved["source_record"]["geomg_v1_source"]["Harvest Workflow"] == "legacy-workflow"
    assert saved["source_record"]["publication_state"] == "draft"
    assert saved["publication_state"] == "draft"
    exported = await client.get(BASE + "/csv/export")
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    row = next(row for row in rows if row["ID"] == "primary-example")
    assert row["Publication State"] == "draft"
    assert row["CSV Encoding"] == "geomg-v2" and "Distributions" not in row
    assert row["Resource Class"] == "Maps|Datasets"
    assert row["Index Year"] == "1900|2000"
    assert row["Georeferenced"] == "false"
    assert "Admin Note" not in row
    _, result = await preview(client, scope, exported.text)
    assert all(item["outcome"] == "unchanged" for item in result["items"])
    template = await client.get(BASE + "/csv/template")
    assert next(csv.reader(io.StringIO(template.text))) == list(row)


@pytest.mark.parametrize("legacy_input", [False, True])
@pytest.mark.parametrize(
    "values",
    [
        [],
        ["A|B", "C"],
        ["[literal]"],
        ['["one literal value"]'],
        ['"quoted"', "line\nbreak", "A|B", "C"],
        [r"\0"],
        [""],
        ["A", ""],
        ["A", " ", "B"],
        ["=1+1", "'quoted"],
        ["Back\\slash", "Unicode café"],
    ],
)
async def test_lossless_friendly_lists(api, values, legacy_input):
    client, _, scope, _ = await seed(api)
    if legacy_input:
        source = document(
            ["ID", "Description", "CSV Encoding"], ["editor/test", json.dumps(values), "geomg-v1"]
        )
    else:
        source = document(["id", "dct_description_sm"], ["editor/test", json.dumps(values)])
    body, _ = await preview(client, scope, source)
    assert (
        await client.post(BASE + "/csv/import", headers=headers(uuid4()), json=body)
    ).status_code == 200
    exported = await client.get(BASE + "/csv/export")
    assert validate_export(io.StringIO(exported.text)) == 1
    (row,) = csv.DictReader(io.StringIO(exported.text))
    assert row["Description"] != json.dumps(values)
    if not values:
        assert row["Description"] == ""
    if values == [r"\0"]:
        assert row["Description"] == r'"\0"'
    if values == ["A|B", "C"]:
        assert row["Description"] == '"A|B"|"C"'
    _, plan = await preview(client, scope, exported.text)
    assert plan["items"][0]["outcome"] == "unchanged", plan


async def test_empty_lists_and_signed_coordinates_in_new_and_older_exports(api):
    client, _, scope, _ = await seed(api)
    bbox = "-74.010,40.680,-73.950,40.750"
    centroid = "-33.865, 151.209"
    older = document(
        [
            "ID",
            "Description",
            "Index Year",
            "Date Range",
            "Bounding Box",
            "Centroid",
            "CSV Encoding",
        ],
        ["editor/test", r"\0", r"\0", r"\0", "'" + bbox, "'" + centroid, "geomg-v2"],
    )
    (change,) = await import_sheet(client, older)
    assert change["changes"]["dct_description_sm"]["after"] == []
    exported = await client.get(BASE + "/csv/export")
    (row,) = csv.DictReader(io.StringIO(exported.text))
    assert r"\0" not in exported.text
    assert row["Description"] == row["Index Year"] == row["Date Range"] == row["Subject"] == ""
    assert row["Bounding Box"] == bbox and row["Centroid"] == centroid
    assert validate_export(io.StringIO(exported.text)) == 1
    technical = await client.get(BASE + "/csv/export", params={"format": "technical"})
    (raw,) = csv.DictReader(io.StringIO(technical.text))
    assert raw["dct_description_sm"] == raw["gbl_indexYear_im"] == raw["gbl_dateRange_drsim"] == ""
    assert raw["dcat_bbox"] == bbox and raw["dcat_centroid"] == centroid
    for source in (older, exported.text, technical.text):
        _, plan = await preview(client, scope, source)
        assert plan["items"][0]["outcome"] == "unchanged", plan


async def test_export_still_escapes_formula_like_coordinates_and_non_coordinate_text(
    api, database_engine
):
    client, _, _, _ = await seed(api)
    # Older records may contain free text in the coordinate fields.
    async with database_engine.begin() as connection:
        await connection.execute(
            resources.update().values(
                dct_title_s="-74,40,-73,41", dcat_bbox="-74,40,-73,41+1", dcat_centroid="-1+2,3"
            )
        )
    exported = await client.get(BASE + "/csv/export")
    (row,) = csv.DictReader(io.StringIO(exported.text))
    assert row["Title"] == "'-74,40,-73,41"
    assert row["Bounding Box"] == "'-74,40,-73,41+1"
    assert row["Centroid"] == "'-1+2,3"
    assert validate_export(io.StringIO(exported.text)) == 1


async def test_standard_export_matches_template_and_preserves_repeated_fields(api):
    client, _, scope, _ = await seed(api)
    source = document(
        ["ID", "Resource Class", "Index Year", "Spatial Resolution as Text"],
        ["editor/test", "Maps|Datasets", "1898|1899", "30 meters per pixel"],
    )
    await import_sheet(client, source)
    exported = await client.get(BASE + "/csv/export")
    (row,) = csv.DictReader(io.StringIO(exported.text))
    assert validate_export(io.StringIO(exported.text)) == 1
    assert row["Resource Class"] == "Maps|Datasets"
    assert row["Index Year"] == "1898|1899"
    assert row["Spatial Resolution as Text"] == "30 meters per pixel"
    assert row["Institutional Holdings"] == "Provider"
    crosswalk = await client.get(BASE + "/csv/crosswalk")
    headings = [r["CSV heading"] for r in csv.DictReader(io.StringIO(crosswalk.text))]
    assert [h for h in headings if h in row] == list(row)
    _, plan = await preview(client, scope, exported.text)
    assert plan["items"][0]["outcome"] == "unchanged"


async def test_friendly_validation_and_preview_conflicts(api):
    client, _, scope, _ = await seed(api)
    for names, values in [(["ID", "id"], ["a", "a"]), (["ID", "Unknown"], ["a", "x"])]:
        response = await client.post(
            BASE + "/csv/preview",
            headers=headers(),
            json={
                "set_id": scope["set_id"],
                "mode": "create",
                "csv": document(names, values),
            },
        )
        assert response.status_code == 422
    for names, values in [
        (["Description"], ["A||B"]),
        (["Index Year"], ["no year"]),
    ]:
        _, plan = await preview(client, scope, document(["ID", *names], ["editor/test", *values]))
        assert plan["items"][0]["outcome"] == "invalid"
        assert plan["items"][0]["errors"][0].startswith(names[0])
    body, plan = await preview(
        client,
        scope,
        document(["ID", "Title", "Provider__clear"], ["editor/test", "New title", "true"]),
    )
    assert plan["ready"] == 1
    assert (
        await client.post(BASE + "/csv/import", headers=headers(uuid4()), json=body)
    ).status_code == 200
    assert (
        await client.post(BASE + "/csv/import", headers=headers(uuid4()), json=body)
    ).status_code == 409


async def test_large_place_array_and_explicit_empty_subject_round_trip(api):
    client, _, scope, _ = await seed(api)
    places = [f"Place {i}" for i in range(2000)]
    source = document(
        ["ID", "Title", "Spatial Coverage", "dct_subject_sm"],
        ["large-places", "Many places", "|".join(places), '["A","","B"]'],
    )
    body, plan = await preview(client, scope, source, "create")
    assert plan["ready"] == 1
    assert (
        await client.post(BASE + "/csv/import", headers=headers(uuid4()), json=body)
    ).status_code == 200
    detail = (await client.get(BASE + "/" + encode_id("large-places"), params={})).json()
    assert detail["metadata"]["dct_spatial_sm"] == places
    assert detail["metadata"]["dct_subject_sm"] == ["A", "", "B"]
    exported = await client.get(BASE + "/csv/export")
    _, plan = await preview(client, scope, exported.text)
    assert all(row["outcome"] == "unchanged" for row in plan["items"]), [
        (r["outcome"], r["errors"], list(r["changes"])) for r in plan["items"]
    ]


@pytest.mark.parametrize("format", ["technical", "geomg", "gbl-admin"])
async def test_partial_headers_keep_validation_for_required_ids(api, format):
    client, _, scope, _ = await seed(api)
    header = {
        "technical": ["id", "dct_title_s"],
        "geomg": ["ID", "Title"],
        "gbl-admin": ["ID", "Title", "Harvest Workflow"],
    }[format]
    row = ["header-test", "Example map", "Legacy"][: len(header)]
    payload = {"set_id": scope["set_id"], "csv": document(header, row)}
    accepted = await client.post(BASE + "/csv/preview", headers=headers(), json=payload)
    assert accepted.status_code == 200, accepted.text
    plan = accepted.json()
    assert plan["ready"] == 1
    assert "gbl_mdVersion_s" not in plan["items"][0]["values"]

    for endpoint in ("preview", "import"):
        body = {**payload, "csv": document(header[1:], row[1:])}
        if endpoint == "import":
            body.update(confirmed=True, preview_hash=plan["preview_hash"])
        result = await client.post(BASE + "/csv/" + endpoint, headers=headers(), json=body)
        assert result.status_code == 422
        error = result.json()["detail"]
        assert error["code"] == "invalid_csv" and "ID" in error["message"]

    payload["csv"] = document(["ID"], ["missing-title"])
    invalid = await client.post(BASE + "/csv/preview", headers=headers(), json=payload)
    assert invalid.json()["ready"] == 1


async def import_sheet(client, source):
    payload = {"csv": source}
    result = await client.post(BASE + "/csv/preview", headers=headers(), json=payload)
    assert result.status_code == 200, result.text
    plan = result.json()
    assert plan["ready"] == len(plan["items"]), plan
    body = {**payload, "confirmed": True, "preview_hash": plan["preview_hash"]}
    applied = await client.post(BASE + "/csv/import", headers=headers(), json=body)
    assert applied.status_code == 200, applied.text
    return plan["items"]


async def test_omitted_cells_preserve_provider_and_links_but_empty_cells_clear(api):
    client, _, _, record = await seed(api)
    rid = record["id"]
    await import_sheet(client, document(["ID", "Title"], [rid, "New title"]))
    url = BASE + "/" + encode_id(rid)
    saved = (await client.get(url)).json()
    assert saved["metadata"]["schema_provider_s"] == "Provider"
    assert saved["distributions"][0]["url"] == "https://example.org/original"
    await import_sheet(client, document(["ID", "Provider", "Distributions"], [rid, "", ""]))
    cleared = (await client.get(url)).json()
    assert cleared["metadata"]["dct_title_s"] == "New title"
    assert "schema_provider_s" not in cleared["metadata"] and cleared["distributions"] == []


@pytest.mark.parametrize("format", ["labels", "technical"])
async def test_literal_apostrophes_survive_edit_and_formula_safe_export(api, format):
    client, _, _, _ = await seed(api)
    url = BASE + "/csv/export?format=" + format
    header, row = csv.reader(io.StringIO((await client.get(url)).text))
    title = header.index("Title" if format != "technical" else "dct_title_s")
    subjects = header.index("Subject" if format != "technical" else "dct_subject_sm")
    row[title] = "'90s street map"
    row[subjects] = "'Twas|O'Brien" if format != "technical" else json.dumps(["'Twas", "O'Brien"])
    (item,) = await import_sheet(client, document(header, row))
    assert item["changes"]["dct_title_s"]["after"] == "'90s street map"
    assert item["changes"]["dct_subject_sm"]["after"] == ["'Twas", "O'Brien"]
    exported = (await client.get(url)).text
    _, saved = csv.reader(io.StringIO(exported))
    assert saved[title] == "''90s street map"
    previewed = await client.post(BASE + "/csv/preview", headers=headers(), json={"csv": exported})
    assert previewed.json()["items"][0]["outcome"] == "unchanged"


async def test_resource_code_csv_edit_filter_and_clear(api):
    client, _, _, record = await seed(api)
    contract = (await client.get("/api/v1/admin/contracts/resources")).json()
    assert any(f["name"] == "b1g_code_s" and f["label"] == "Code" for f in contract["fields"])
    rid = record["id"]
    url = BASE + "/" + encode_id(rid)
    edit = {"lock_version": 1, "values": {"b1g_code_s": "001-A"}}
    saved = await client.patch(url, headers=headers(), json=edit)
    assert saved.json()["metadata"]["b1g_code_s"] == "001-A"
    await import_sheet(client, document(["ID", "Title"], [rid, "Revised"]))
    params = {"filters": json.dumps({"code": ["001-A"]})}
    assert (await client.get(BASE, params=params)).json()["total"] == 1
    for fmt, label in [("labels", "Code"), ("technical", "b1g_code_s")]:
        exported = await client.get(BASE + "/csv/export", params={**params, "format": fmt})
        (row,) = csv.DictReader(io.StringIO(exported.text))
        assert row[label] == "001-A"
    await import_sheet(client, document(["ID", "Code"], [rid, "002-B"]))
    assert (await client.get(BASE, params=params)).json()["total"] == 0
    assert (await client.get(url)).json()["metadata"]["b1g_code_s"] == "002-B"
    await import_sheet(client, document(["id", "b1g_code_s"], [rid, ""]))
    assert "b1g_code_s" not in (await client.get(url)).json()["metadata"]
