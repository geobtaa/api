"""Generated Source, Set and Resource IDs follow the same catalog profile."""

import string
from dataclasses import replace

import nanoid
import pytest
from test_managing_sets import headers
from test_resources import BASE
from test_resources import api as api

from app.identity.local_schemas import CATALOG_EDITOR_PERMISSIONS

pytestmark = pytest.mark.integration
SOURCES = "/api/v1/admin/sources"
SETS = "/api/v1/admin/sets"
ALLOWED = set(string.ascii_letters + string.digits) - set("1lI0Oouv5Ss")


async def test_generated_catalog_ids_and_replay(api):
    client, actors = api
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)

    async def create(path, field, **values):
        key = headers()
        response = await client.post(path, headers=key, json=values)
        assert response.status_code == 201, response.text
        identifier = response.json()[field]
        assert len(identifier) == 12 and set(identifier) <= ALLOWED
        assert response.headers["location"] == f"{path}/{identifier}"
        assert (await client.post(path, headers=key, json=values)).json() == response.json()
        return identifier

    source_id = await create(SOURCES, "source_id", title="Portal")
    set_id = await create(SETS, "set_id", title="Maps", source_id=source_id)
    rid = await create(BASE, "id", set_id=set_id)
    item = (await client.get(f"{BASE}/{rid}")).json()
    assert (item["source_id"], item["set_id"]) == (source_id, set_id)


@pytest.mark.parametrize("path,field", [(SOURCES, "source_id"), (SETS, "set_id"), (BASE, "id")])
async def test_generated_id_collision_retries_without_overwriting(api, monkeypatch, path, field):
    client, actors = api
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    values = {}
    if path == SETS:
        parent = await client.post(SOURCES, headers=headers(), json={"title": "Portal"})
        values["source_id"] = parent.json()["source_id"]
    candidates = iter(["A" * 12, "A" * 12, "B" * 12])

    def generate(alphabet, size):
        assert set(alphabet) == ALLOWED
        assert size == 12
        return next(candidates)

    monkeypatch.setattr(nanoid, "generate", generate)
    for title, expected in [("Original", "A" * 12), ("Second", "B" * 12)]:
        response = await client.post(path, headers=headers(), json={**values, "title": title})
        assert response.status_code == 201, response.text
        assert response.json()[field] == expected
    assert (await client.get(path)).json()["total"] == 2


async def test_exhausted_collisions_allow_retry_with_same_key(api, monkeypatch):
    client, actors = api
    actors[0] = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    monkeypatch.setattr(nanoid, "generate", lambda alphabet, size: "A" * size)
    original = await client.post(SOURCES, headers=headers(), json={"title": "Original"})
    assert original.status_code == 201
    key = headers()
    failed = await client.post(SOURCES, headers=key, json={"title": "Second"})
    assert failed.status_code == 409 and failed.json()["detail"]["code"] == "id_unavailable"
    assert (await client.get(SOURCES)).json()["total"] == 1

    monkeypatch.setattr(nanoid, "generate", lambda alphabet, size: "B" * size)
    retry = await client.post(SOURCES, headers=key, json={"title": "Second"})
    assert retry.status_code == 201 and retry.json()["source_id"] == "B" * 12
    assert (await client.get(SOURCES)).json()["total"] == 2
