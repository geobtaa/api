"""Profile v2 acceptance cases (#625)."""

import csv
import io
import json
import re
from dataclasses import replace
from random import Random

import pytest
from sqlalchemy import ARRAY, select
from staff_catalog import catalog
from test_managing_sets import headers
from test_resource_csv import document
from test_staff_csv import BASE, RESOURCE, SOURCE, apply, preview
from test_staff_csv import api as resource_api

from app.identity.local_schemas import CATALOG_EDITOR_PERMISSIONS
from app.resources import csv_io, editor
from app.resources.models import resources
from app.resources.preview import record
from app.resources.profile import EDITABLE, PROFILE
from app.resources.reference import resource_reference
from app.resources.validation import normalize

api = resource_api


def test_profile_field_order_and_publication_gates():
    from app.auth import Actor

    actor = Actor("staff", "user", "Staff", None, CATALOG_EDITOR_PERMISSIONS)
    contract = editor.contract(actor)
    assert len(PROFILE) == 63
    assert contract["sections"] == [
        "Collection Management",
        "Description",
        "Credits",
        "Categories",
        "Temporal",
        "Spatial",
        "Lifecycle",
        "Relationships",
        "Rights",
        "Access",
        "System",
        "Distributions",
    ]
    assert [f["name"] for f in contract["fields"]] == [k for k in PROFILE if k in EDITABLE]
    for field in contract["fields"]:
        name = field["name"]
        assert PROFILE[name]["multiple"] == isinstance(resources.c[name].type, ARRAY), name
        assert field["label"] == PROFILE[name]["label"]
    assert csv_io.columns(actor) == [
        n
        for n in PROFILE
        if n in EDITABLE or n in {"id", "source_id", "set_id", "b1g_publication_state_s"}
    ] + ["_csv_encoding"]
    assert (
        editor.publication_problems({"dct_title_s": "Map", "gbl_resourceClass_sm": ["Legacy"]})
        == []
    )
    assert set(editor.publication_problems({"dct_title_s": " ", "gbl_resourceClass_sm": []})) == {
        "Title",
        "Resource Class",
    }


@pytest.mark.parametrize(
    "name,value",
    [
        ("gbl_dateRange_drsim", ["2022-2001"]),
        ("gbl_dateRange_drsim", ["2020"]),
        ("dcat_bbox", "0,-100,10,10"),
        ("dcat_bbox", "not a box"),
        ("locn_geometry", "POINT(0 1)"),
        ("locn_geometry", "POLYGON((0 0,181 1,2 0,0 0))"),
        ("locn_geometry", "POLYGON((0 0))"),
    ],
)
def test_invalid_coordinates_and_years(name, value):
    assert name in str(normalize({"id": "test", name: value})[2])


def test_derived_values_and_nonblocking_quality_warnings():
    values, _, errors, warnings = normalize(
        {
            "id": "map",
            "gbl_dateRange_drsim": ["1981-1982", "1980-1981"],
            "dcat_bbox": "-97,43,-89,49",
            "locn_geometry": "POLYGON((0 0,0 1,1 0,0 0))",
            "dct_language_sm": ["English", "xyz-legacy"],
            "dct_issued_s": "spring",
            "b1g_dateAccessioned_dt": "2026-02-01",
            "b1g_dateRetired_dt": "2025-01-01",
            "dct_accessRights_s": "Local",
            "dct_license_sm": ["legacy"],
            "b1g_image_ss": "http://example.org",
            "dcat_theme_sm": ["Custom"],
            "b1g_geonames_sm": ["x"],
            "b1g_creatorID_sm": ["x"],
            "b1g_dcat_spatialResolutionInMeters_sm": ["-5"],
            "gbl_fileSize_s": "big",
            "dct_relation_sm": ["map"],
        }
    )
    assert len(warnings) >= 11 and not errors
    assert values["dct_language_sm"] == ["eng", "xyz-legacy"] and values["b1g_language_sm"] == [
        "English"
    ]
    assert values["dcat_centroid"] == "46,-93" and values["gbl_indexYear_im"] == [1980, 1981, 1982]
    assert values["dct_accessRights_s"] == "Local"
    edited, _, errors, _ = normalize(
        {"id": "map", "dcat_bbox": "-90,20,-70,40", "gbl_dateRange_drsim": ["1900-1910"]},
        old=values,
    )
    assert not errors and set(edited) == {"id", "dcat_bbox", "gbl_dateRange_drsim"}


@pytest.mark.integration
async def test_untitled_manual_draft_access_links_and_ogm(api, database_engine):
    client, actors = api
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    key = headers()
    created = await client.post(BASE, headers=key, json={})
    assert created.status_code == 201, created.text
    rid = created.json()["id"]
    assert re.fullmatch("[a-zA-Z0-9]{12}", rid) and not set(rid) & set("1lI0Oouv5Ss")
    assert (await client.post(BASE, headers=key, json={})).json() == created.json()
    path = BASE + "/" + rid
    item = (await client.get(path)).json()
    assert not item["metadata"].get("dct_title_s")
    assert item["metadata"]["gbl_resourceClass_sm"] == ["Other"]
    assert item["metadata"]["dct_accessRights_s"] == "Public"
    assert (
        await client.put(
            path + "/publication",
            headers=headers(),
            json={"lock_version": 1, "target": "published"},
        )
    ).status_code == 422
    link = {"institution_code": "umn", "access_url": "https://example.org/map"}
    result = await client.patch(
        path,
        headers=headers(),
        json={
            "lock_version": 1,
            "values": {"dcat_bbox": "-97,43,-89,49", "b1g_adminNote_sm": ["private"]},
            "access_links": [link],
            "clear_fields": ["dct_accessRights_s"],
        },
    )
    assert result.status_code == 200, result.text
    projected = await record(database_engine, actors[0], rid)
    assert projected["b1g_access_s"] == {"umn": link["access_url"]}
    assert (
        projected["gbl_mdVersion_s"] == "Aardvark"
        and projected["dcat_bbox"] == "ENVELOPE(-97,-89,49,43)"
    )
    assert "b1g_adminNote_sm" not in projected and "dct_accessRights_s" not in projected
    result = await client.patch(
        path, headers=headers(), json={"lock_version": 2, "access_links": []}
    )
    assert result.status_code == 200 and not result.json()["metadata"].get("b1g_access_s")


@pytest.mark.integration
async def test_profile_csv_roundtrip_and_source_changes(api, database_engine):
    client, actors = api
    await catalog(client, database_engine, Random(99), 5)
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)

    async def upload(text):
        body, plan = await preview(client, RESOURCE, None, text)
        assert plan["ready"] == 1, plan
        await apply(client, RESOURCE, body)

    await upload(
        "id,source_id,b1g_dateAccessioned_dt,gbl_dateRange_drsim\nnew-map,parent,2026-01-12,1981-1982|1984-1984"
    )
    item = (await client.get(BASE + "/new-map")).json()
    assert not item["metadata"].get("dct_title_s") and item["source_id"] == "parent"
    assert item["metadata"]["gbl_indexYear_im"] == [1981, 1982, 1984]
    response = await client.get(RESOURCE + "/export", params={"ids": "new-map"})
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 1 and rows[0]["gbl_dateRange_drsim"] == "1981-1982|1984-1984"
    assert json.loads(rows[0]["gbl_resourceClass_sm"]) == ["Other"]
    _, plan = await preview(client, RESOURCE, None, response.text)
    assert plan["items"][0]["outcome"] == "unchanged", plan
    await upload("id,source_id\nnew-map,(none)")
    await upload("id,set_id\nnew-map,north")
    _, invalid = await preview(client, RESOURCE, None, "id,source_id\nnew-map,other")
    assert invalid["ready"] == 0
    await upload("id,set_id\nnew-map,(none)")
    async with database_engine.connect() as db:
        row = (
            (await db.execute(select(resources).where(resources.c.id == "new-map")))
            .mappings()
            .one()
        )
        assert row["set_id"] is None and row["standalone_source_id"] == "parent"


@pytest.mark.integration
async def test_independent_source_permission_conflict_and_clear(api, database_engine):
    client, actors = api
    await catalog(client, database_engine, Random(92), 3)
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    path = BASE + "/atlas-002"
    version = (await client.get(path)).json()["lock_version"]
    change = {
        "resource_version": version,
        "source_set_id": None,
        "target_set_id": None,
        "target_source_id": "parent",
    }
    denied = replace(actors[0], permissions=actors[0].permissions - {"resources:associate"})
    staff = actors[0]
    actors[0] = denied
    assert (await client.put(path + "/set", headers=headers(), json=change)).status_code == 403
    actors[0] = staff
    assert (
        await client.put(
            path + "/set",
            headers=headers(),
            json={**change, "target_set_id": "north", "target_source_id": "other"},
        )
    ).status_code == 422
    key = headers()
    for _ in range(2):
        saved = await client.put(path + "/set", headers=key, json=change)
        assert saved.status_code == 200, saved.text
        assert saved.json()["source_id"] == "parent"
    assert (await client.get(path)).json()["set_id"] is None
    clear = {**change, "resource_version": version + 1, "target_source_id": None}
    assert (await client.put(path + "/set", headers=headers(), json=clear)).status_code == 200
    assert (await client.get(path)).json()["source_id"] is None


@pytest.mark.integration
async def test_relationship_and_institution_warnings_preserve_staged_metadata(api, database_engine):
    client, actors = api
    rows = await catalog(client, database_engine, Random(10), 4)
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    values = {
        "b1g_dct_mediator_sm": ["Future library"],
        "dct_relation_sm": ["atlas-001", "future-map"],
    }
    edited = await client.patch(
        BASE + "/atlas-000",
        headers=headers(),
        json={"lock_version": rows["atlas-000"]["lock_version"], "values": values},
    )
    assert edited.status_code == 200, edited.text
    saved = edited.json()
    assert all(saved["metadata"][name] == value for name, value in values.items())
    assert any("not found" in w for w in saved["quality_warnings"])
    assert any("Mediator" in w for w in saved["quality_warnings"])
    _, plan = await preview(
        client, RESOURCE, None, "ID,Relation,Mediator\nnew,atlas-001,University of Minnesota"
    )
    assert not any("not found" in w or "Mediator" in w for w in plan["items"][0]["warnings"])


@pytest.mark.integration
async def test_profile_csv_examples_survive_reimport_and_a_second_edit(api, database_engine):
    client, actors = api
    await catalog(client, database_engine, Random(625), 4)
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    fields = {
        field.name: field.csv_example
        for field in resource_reference(actors[0]).attributes
        if field.csv_heading
    }
    fields.update(id="atlas-000", source_id="parent", set_id="north")
    fields["dct_description_sm"] = json.dumps(['County, "Café"', "Second\nline", "A|B"])

    async def export_row():
        response = await client.get(RESOURCE + "/export", params={"ids": fields["id"]})
        assert response.status_code == 200
        (row,) = csv.DictReader(io.StringIO(response.text))
        assert list(row) == [*fields, "_csv_encoding"]
        return row

    body, plan = await preview(client, RESOURCE, "update", document(fields, fields.values()))
    assert plan["ready"] == 1, plan
    await apply(client, RESOURCE, body)
    original = await export_row()
    for name, value in fields.items():
        if PROFILE[name]["multiple"] and name != "gbl_dateRange_drsim":
            assert json.loads(original[name]) == json.loads(value), name
        elif PROFILE[name]["control"] == "Date picker":
            assert original[name] == value + " 00:00:00", name
        elif name == "dcat_bbox":
            assert original[name] == "'" + value
        else:
            assert original[name] == value, name
    _, same = await preview(client, RESOURCE, "update", document(original, original.values()))
    assert same["items"][0]["outcome"] == "unchanged", same
    edited = {**original, "dct_title_s": "A revised map"}
    body, plan = await preview(client, RESOURCE, "update", document(edited, edited.values()))
    assert set(plan["items"][0]["changes"]) == {"dct_title_s"}
    await apply(client, RESOURCE, body)
    assert await export_row() == edited


@pytest.mark.integration
async def test_id_only_csv_and_batch_source_moves_preserve_identity_and_facets(
    api, database_engine
):
    client, actors = api
    await catalog(client, database_engine, Random(625), 4)
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS | {"sources:create"})
    body, _ = await preview(client, SOURCE, "create", "source_id,title\nwest,West")
    await apply(client, SOURCE, body)
    ids = ["new-map", "new-atlas"]

    async def upload(**columns):
        body, plan = await preview(
            client,
            RESOURCE,
            None,
            document(["id", *columns], *[[rid, *columns.values()] for rid in ids]),
        )
        assert plan["ready"] == len(ids), plan
        await apply(client, RESOURCE, body)

    await upload()
    path = BASE + "/" + ids[0]
    draft = (await client.get(path)).json()
    assert not draft["metadata"].get("dct_title_s")
    assert draft["metadata"]["gbl_resourceClass_sm"] == ["Other"]
    assert draft["set_id"] is None and draft["source_id"] is None
    assert "Distributions" in draft["export_warnings"]
    publish = await client.put(
        path + "/publication",
        headers=headers(),
        json={"lock_version": draft["lock_version"], "target": "published"},
    )
    assert publish.status_code == 422 and "Title" in publish.text
    await upload(source_id="west", gbl_resourceClass_sm='["Maps"]')
    assert (await client.get(path)).json()["source_id"] == "west"
    await upload(set_id="north")
    moved = (await client.get(path)).json()
    assert moved["set_id"] == "north" and moved["source_id"] == "parent"
    await upload(set_id="(none)")
    params = {"q": "new-"}
    facet = (await client.get(BASE + "/facets/source", params=params)).json()
    assert {row["value"]: row["count"] for row in facet["items"]} == {"parent": 2}
    params["filters"] = json.dumps({"source": ["parent"]})
    exported = await client.get(RESOURCE + "/export", params=params)
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert {row["id"] for row in rows} == set(ids)
    for row in rows:
        assert row["source_id"] == "parent" and not row["set_id"]
        assert json.loads(row["gbl_resourceClass_sm"]) == ["Maps"]
    await upload(source_id="(none)")
    assert (await client.get(path)).json()["source_id"] is None


@pytest.mark.integration
async def test_missing_distributions_warn_without_preventing_publication_or_ogm_preview(api):
    client, actors = api
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    created = await client.post(BASE, headers=headers(), json={"title": "Draft with no links"})
    assert created.status_code == 201
    path = BASE + "/" + created.json()["id"]
    draft = (await client.get(path)).json()
    published = await client.put(
        path + "/publication",
        headers=headers(),
        json={"lock_version": draft["lock_version"], "target": "published"},
    )
    assert published.status_code == 200, published.text
    assert "Distributions" in published.json()["export_warnings"]
    ogm = await client.get(path + "/metadata")
    assert ogm.status_code == 200
    assert json.loads(ogm.json()["dct_references_s"]) == {}


def test_profile_warning_examples_and_language_names():
    bad = {
        "b1g_creatorID_sm": ["https://idXworldcatYorg/fast/123"],
        "b1g_geonames_sm": ["https://geonamesXorg/123"],
        "dct_issued_s": "2026-W01-1",
        "b1g_image_ss": "https://?",
    }
    result, _, errors, warnings = normalize({"id": "a", "dct_title_s": "A", **bad})
    assert not errors and bad.items() <= result.items()
    assert {w.split(":")[0] for w in warnings} == {
        "Creator ID",
        "GeoNames",
        "Date Issued",
        "B1G Image",
    }
    for name in ("Luiseño", "Luiseno", "lui"):
        result, _, errors, warnings = normalize(
            {
                "id": "a",
                "dct_title_s": "A",
                "dct_language_sm": [name],
                "b1g_creatorID_sm": ["https://id.worldcat.org/fast/123"],
                "b1g_geonames_sm": ["https://sws.geonames.org/123/"],
                "b1g_image_ss": "https://example.org/map",
                "dct_issued_s": "2024-02-29",
            }
        )
        assert not errors and not warnings
        assert result["dct_language_sm"] == ["lui"] and result["b1g_language_sm"] == ["Luiseño"]


@pytest.mark.integration
async def test_derived_values_follow_source_edits_and_clears_until_overridden(api):
    client, actors = api
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    created = await client.post(BASE, headers=headers(), json={})
    path = BASE + "/" + created.json()["id"]

    async def save(values, clear=()):
        result = await client.patch(
            path, headers=headers(), json={"values": values, "clear_fields": clear}
        )
        assert result.status_code == 200, result.text
        metadata = result.json()["metadata"]
        assert not {"index_year_derived", "centroid_derived"}.intersection(metadata)
        return metadata

    initial = {
        "dcat_bbox": "-98.1234567,40,-90,50",
        "gbl_dateRange_drsim": ["1991-1992", "2000-2000"],
    }
    changed = {"dcat_bbox": "-80,41,-78,43", "gbl_dateRange_drsim": ["2010-2011"]}
    values = await save(initial)
    assert values["gbl_indexYear_im"] == [1991, 1992, 2000]
    assert values["dcat_centroid"] == "45,-94.06172835"
    assert (await client.get(path + "/metadata")).json()[
        "dcat_bbox"
    ] == "ENVELOPE(-98.1234567,-90,50,40)"
    values = await save(changed)
    assert values["dcat_centroid"] == "42,-79" and values["gbl_indexYear_im"] == [2010, 2011]
    values = await save({}, list(initial))
    assert not {"dcat_centroid", "gbl_indexYear_im"}.intersection(values)
    await save(initial)
    manual = {"gbl_indexYear_im": [2010, 2011], "dcat_centroid": "42,-79"}
    await save(manual)
    await save(changed)
    assert manual.items() <= (await save(initial)).items()
    assert manual.items() <= (await save({}, list(initial))).items()


@pytest.mark.integration
async def test_csv_calculation_tracks_full_exports_and_explicit_replacements(api):
    client, actors = api
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)

    async def upload(data):
        body, report = await preview(client, RESOURCE, None, data)
        assert report["ready"] == 1, report
        await apply(client, RESOURCE, body)
        return (await client.get(BASE + "/repeat")).json()["metadata"]

    await upload('id,gbl_dateRange_drsim,dcat_bbox\nrepeat,1991-1992,"1,2,3,4"')
    exported = (await client.get(RESOURCE + "/export", params={"ids": "repeat"})).text
    row = next(csv.DictReader(io.StringIO(exported)))
    row.update(gbl_dateRange_drsim="1999-1999|2001-2002", dcat_bbox="2,3,4,5")
    metadata = await upload(document(row, row.values()))
    assert metadata["gbl_indexYear_im"] == [1999, 2001, 2002] and metadata["dcat_centroid"] == "4,3"
    await upload('id,gbl_indexYear_im,dcat_centroid\nrepeat,[1900],"44,-93"')
    metadata = await upload('id,gbl_dateRange_drsim,dcat_bbox\nrepeat,2003-2004,"10,20,30,40"')
    assert metadata["gbl_indexYear_im"] == [1900] and metadata["dcat_centroid"] == "44,-93"


@pytest.mark.integration
async def test_csv_create_requires_slug_and_profile_state_even_with_a_set(api, database_engine):
    client, actors = api
    await catalog(client, database_engine, Random(625), 4)
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    for mode in ("create", "upsert"):
        _, report = await preview(
            client,
            RESOURCE,
            mode,
            "id,b1g_publication_state_s\nbad/slug,draft\nbad slug,draft\n"
            "new,retired\nvalid_ID-3,draft",
            set_id="north",
        )
        assert [r["outcome"] for r in report["items"]] == [
            "invalid",
            "invalid",
            "invalid",
            "create",
        ]
    _, report = await preview(
        client, RESOURCE, None, "id,b1g_publication_state_s\natlas-000,retired"
    )
    assert "Publication State" in str(report["items"][0]["errors"])
