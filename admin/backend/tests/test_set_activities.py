from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from test_sets import BASE, EDITOR, create, headers
from test_sets import api as set_api

from app.lifecycles.models import activity
from app.resources.models import resources
from app.sets.curation_import import parse
from app.sets.models import set_activities
from app.sets.service import HISTORY, UPDATE

api = set_api
ALL = "/api/v1/admin/activities"
ENTRY = {
    "date": "1999-12-31",
    "activity_type": "review",
    "notes": "Reviewed county portal",
    "new_records": 0,
}
HEADER = "set_id,date,activity_type,notes,new_records,retired_records\n"


async def test_manual_activity_lifecycle_is_independent_and_retryable(api, database_engine):
    client, _ = api
    initial = await create(client, set_id="county")
    path = BASE + "/county/activities"
    audit = (await client.get(BASE + "/county/activity")).json()
    assert (await client.get(path)).json()["items"] == []
    before = (await client.get(BASE + "/county")).json()
    key = headers()
    created = await client.post(path, json=ENTRY, headers=key)
    assert created.status_code == 201, created.text
    entry = created.json()
    assert entry["set_id"] == initial["set_id"] and entry["set_title"] == initial["title"]
    assert entry["date"] == ENTRY["date"] and entry["new_records"] == 0
    assert entry["retired_records"] is None and entry["created_at"] != entry["date"]
    assert (await client.post(path, json=ENTRY, headers=key)).json() == entry
    assert (
        await client.post(path, json={**ENTRY, "notes": "different"}, headers=key)
    ).status_code == 409
    reviewed = (await client.get(BASE + "/county")).json()
    assert reviewed == {**before, "last_activity": ENTRY["date"], "last_reviewed": ENTRY["date"]}
    identifier = entry["activity_id"]
    url = path + "/" + identifier
    edit = {
        **ENTRY,
        "activity_type": "harvest",
        "date": "2000-04-07",
        "notes": None,
        "retired_records": 3,
        "lock_version": 1,
    }
    edited = await client.put(url, json=edit, headers=headers())
    assert edited.status_code == 200, edited.text
    harvested = (await client.get(BASE + "/county")).json()
    assert harvested == {**before, "last_activity": edit["date"], "last_harvested": edit["date"]}
    assert edited.json()["lock_version"] == 2 and edited.json()["created_at"] == entry["created_at"]
    assert (await client.get(ALL + "/" + identifier)).json() == edited.json()
    assert (await client.get(ALL)).json()["items"] == [edited.json()]
    assert (await client.put(url, json=edit, headers=headers())).status_code == 409
    assert (
        await client.request("DELETE", url, json={"lock_version": 1}, headers=headers())
    ).status_code == 409
    delete_key = headers()
    for _ in range(2):
        assert (
            await client.request("DELETE", url, json={"lock_version": 2}, headers=delete_key)
        ).json() == edited.json()
    assert (await client.get(ALL + "/" + identifier)).status_code == 404
    assert (await client.get(ALL)).json()["items"] == []
    assert (await client.get(BASE + "/county")).json() == before
    assert (await client.get(BASE + "/county/activity")).json() == audit
    async with database_engine.connect() as conn:
        assert await conn.scalar(select(func.count()).select_from(resources)) == 0
        assert await conn.scalar(select(func.count()).select_from(activity)) == 1


async def test_manual_filters_scope_and_sort(api):
    client, actors = api
    for set_id in ["one", "two"]:
        await create(client, set_id=set_id, title=set_id.title())
    for set_id, date, kind in [
        ("one", "2020-01-02", "review"),
        ("two", "2019-12-31", "harvest"),
        ("one", "2020-01-02", "enrich"),
    ]:
        response = await client.post(
            f"{BASE}/{set_id}/activities",
            headers=headers(),
            json={"date": date, "activity_type": kind},
        )
        assert response.status_code == 201
    page = (await client.get(ALL)).json()
    assert [x["date"] for x in page["items"]] == ["2020-01-02", "2020-01-02", "2019-12-31"]
    assert (await client.get(ALL, params={"limit": 1, "offset": 1})).json()["items"] == page[
        "items"
    ][1:2]
    assert (await client.get(ALL, params={"order": "asc"})).json()["items"] == list(
        reversed(page["items"])
    )
    params = {
        "set_id": "one",
        "date_from": "2020-01-02",
        "date_to": "2020-01-02",
        "activity_type": "review",
    }
    filtered = (await client.get(ALL, params=params)).json()
    assert filtered["total"] == 1 and filtered["items"][0]["activity_type"] == "review"
    assert (
        await client.get(ALL, params={"date_from": "2020-02-01", "date_to": "2019-01-01"})
    ).status_code == 422
    actors[0] = replace(EDITOR, set_ids=frozenset({"one"}))
    assert (await client.get(ALL + "/sets")).json() == [{"set_id": "one", "title": "One"}]
    assert (await client.get(ALL)).json()["total"] == 2
    hidden = page["items"][-1]["activity_id"]
    assert (await client.get(ALL + "/" + hidden)).status_code == 404
    assert (await client.get(BASE + "/two/activities")).status_code == 404
    assert (
        await client.post(BASE + "/two/activities", headers=headers(), json=ENTRY)
    ).status_code == 404
    assert (
        await client.put(
            BASE + "/one/activities/" + hidden, headers=headers(), json={**ENTRY, "lock_version": 1}
        )
    ).status_code == 404
    actors[0] = replace(EDITOR, permissions=EDITOR.permissions - {UPDATE})
    assert (await client.get(ALL)).status_code == 200
    assert (
        await client.post(BASE + "/one/activities", headers=headers(), json=ENTRY)
    ).status_code == 403
    actors[0] = replace(EDITOR, permissions=EDITOR.permissions - {HISTORY})
    assert (await client.get(ALL)).status_code == 403
    actors[0] = replace(EDITOR, kind="service_account")
    assert (await client.get(ALL)).status_code == 403


async def test_validation_and_partial_import(api, database_engine):
    client, actors = api
    await create(client, set_id="one")
    await create(client, set_id="two")
    path = BASE + "/one/activities"
    for invalid in [
        {"date": "2025-02-29"},
        {"date": 0},
        {"activity_type": "auto"},
        {"new_records": -1},
        {"new_records": "0"},
        {"retired_records": True},
        {"new_records": 1.2},
        {"set_id": "two"},
    ]:
        assert (
            await client.post(path, json={**ENTRY, **invalid}, headers=headers())
        ).status_code == 422
    assert (await client.post(path, json=ENTRY)).status_code == 422
    assert (await client.get(ALL + "/" + str(uuid4()))).status_code == 404
    good = HEADER + 'one,2020-02-29,acquisition,"Quoted, field",0,\ntwo,2021-12-31,retire,,,7\n'
    bad = good + "missing,2020-01-01,other,,,\none,2020-02-30,other,,,\none,1999-01-01,other,,-1,\n"
    url = ALL + "/import"
    key = headers()
    response = await client.post(url, headers=key, json={"csv": bad})
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 2
    assert [x["row"] for x in response.json()["errors"]] == [4, 5, 6]
    assert (await client.get(ALL)).json()["total"] == 2
    result = await client.post(url, headers=key, json={"csv": bad})
    assert result.json() == response.json()
    for set_id, expected_date in [("one", "2020-02-29"), ("two", "2021-12-31")]:
        summary = (await client.get(BASE + "/" + set_id)).json()
        assert summary["last_activity"] == expected_date
        assert summary["last_reviewed"] is None and summary["last_harvested"] is None
    items = (await client.get(ALL)).json()["items"]
    assert len({item["activity_id"] for item in items}) == 2
    assert items[1]["notes"] == "Quoted, field" and items[1]["new_records"] == 0
    assert items[1]["retired_records"] is None
    actors[0] = replace(EDITOR, set_ids=frozenset({"one"}))
    denied = await client.post(url, headers=key, json={"csv": bad})
    assert denied.json()["imported"] == 0 and denied.json()["errors"][0]["row"] == 3
    async with database_engine.connect() as conn:
        assert await conn.scalar(select(func.count()).select_from(set_activities)) == 2


@pytest.mark.parametrize(
    "source,row",
    [
        ("set_id,date\n", 1),
        (HEADER, 2),
        (HEADER + "one,", 2),
        (HEADER + 'one,2020-01-01,other,"unfinished', 2),
        (HEADER + "one,2020-01-01,other,\0,,", 2),
    ],
)
def test_invalid_csv_reports_row(source, row):
    _, errors = parse(source)
    assert errors[0].row == row


async def test_resource_edits_and_manual_entries_do_not_change_each_other(api):
    from test_resource_editor import patch, seed
    from test_resources import BASE as resource_base

    from app.url_ids import encode_id

    client, actors = api
    actors[0] = replace(
        EDITOR, permissions=EDITOR.permissions | {"resources:read", "resources:import"}
    )
    _, _, scope, _ = await seed(api)
    edited = await patch(client, {"lock_version": 1, "values": {"dct_title_s": "Corrected title"}})
    assert edited.status_code == 200
    assert (await client.get(ALL)).json()["total"] == 0
    path = resource_base + "/" + encode_id("editor/test")
    before = await client.get(path)
    assert before.status_code == 200
    added = await client.post(
        f"{BASE}/{scope['set_id']}/activities",
        json={**ENTRY, "activity_type": "retire", "retired_records": 9},
        headers=headers(),
    )
    assert added.status_code == 201
    assert (await client.get(path)).json() == before.json()
    assert (await client.get(BASE + "/" + scope["set_id"])).json()["status"] == "active"


async def test_import_script_against_staff_api(api, tmp_path):
    import asyncio
    import socket
    import sys
    from pathlib import Path

    import uvicorn

    client, _ = api
    await create(client, set_id="county")
    source = tmp_path / "activities.csv"
    script = Path(__file__).resolve().parents[2] / "scripts/import_set_activities.py"
    app = client._transport.app
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        base_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:

            async def run_csv(text):
                source.write_text(text, encoding="utf-8")
                process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    str(script),
                    str(source),
                    "--api",
                    base_url,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out, err = await process.communicate()
                return process.returncode, out.decode(), err.decode()

            good = HEADER + "county,1990-01-31,harvest,First harvest,4,0\n"
            code, out, err = await run_csv(good + "missing,2000-01-31,review,,,\n")
            assert code == 1 and "Imported 1" in out and "Row 3:" in err
            assert (await client.get(ALL)).json()["total"] == 1
            for _ in range(2):
                code, out, err = await run_csv(
                    "set_id,date,activity_type\ncounty,2000-01-31,review\n"
                )
                assert (code, out.strip(), err) == (0, "Imported 1 activity.", "")
            assert (await client.get(ALL)).json()["total"] == 2
        finally:
            server.should_exit = True
            await serving
