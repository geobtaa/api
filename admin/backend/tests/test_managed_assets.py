import hashlib
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import boto3
import pytest
import requests
import test_resources
from botocore.config import Config
from moto import mock_aws
from sqlalchemy import text
from test_managing_sets import headers
from test_resource_editor import seed

from app.assets import inventory, storage
from app.jobs import worker
from app.url_ids import encode_id

api = test_resources.api
BASE = "/api/v1/admin/assets"


@pytest.fixture
def asset_bucket(monkeypatch):
    with mock_aws():
        s3 = boto3.client(
            "s3",
            region_name="us-east-1",
            endpoint_url="https://s3.us-east-1.amazonaws.com",
            config=Config(signature_version="s3v4"),
        )
        s3.create_bucket(Bucket="geomg-test-assets")
        monkeypatch.setattr(storage, "client", lambda browser=False: s3)
        monkeypatch.setenv("ASSET_BUCKET", "geomg-test-assets")
        monkeypatch.setenv("ASSET_MEDIA_TYPES", "text/plain,text/csv")
        monkeypatch.setenv("ASSET_CLAMD_HOST", "test-scanner")
        monkeypatch.setattr(storage, "scan_stream", lambda *_: b"stream: OK")
        yield s3


@pytest.mark.integration
async def test_inbox_manifest_retry_and_same_name_download(
    api, database_engine, monkeypatch, asset_bucket
):
    client, actors, scope, _ = await seed(api)
    actors[0] = replace(
        actors[0],
        permissions=actors[0].permissions
        | {"assets:manage", "jobs:read", "jobs:submit", "jobs:artifacts:read"},
    )
    sid = scope["set_id"]
    monkeypatch.setenv("ASSET_WRITE_SETS", sid)
    monkeypatch.setenv("ASSET_MANIFEST_ENABLED", "true")
    monkeypatch.setenv("ASSET_MAX_BYTES", "65536")
    monkeypatch.setenv("ASSET_DELIVERY_BASE", "https://example.test/api/v1/asset-files")
    resource_destination = {"resource_id": "editor/test"}
    options = (await client.get(BASE + "/options", params=resource_destination)).json()
    assert options["can_attach"]
    assert options["max_upload_bytes"] == 65536
    north = b"station,reading\nNorth,14\n"
    south = b"station,reading\nSouth,27\n"
    file = dict(
        filename="same.txt", byte_count=len(north), sha256=hashlib.sha256(north).hexdigest()
    )
    for destination, expected in [
        ({"resource_id": "missing"}, 404),
        ({**resource_destination, "set_id": "wrong"}, 422),
    ]:
        invalid = await client.post(
            BASE + "/uploads", json={**file, **destination}, headers=headers()
        )
        assert invalid.status_code == expected
    actor = actors[0]
    actors[0] = replace(actor, set_ids=frozenset())
    assert not (await client.get(BASE + "/options", params=resource_destination)).json()[
        "can_attach"
    ]
    forbidden = await client.post(
        BASE + "/uploads", json={**file, **resource_destination}, headers=headers()
    )
    assert forbidden.status_code == 404
    actors[0] = actor
    keys = []
    for destination, body in [(resource_destination, north), ({"set_id": sid}, south)]:
        key = uuid4()
        keys.append(key)
        upload = {
            **file,
            **destination,
            "byte_count": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
        }
        res = await client.post(BASE + "/uploads", json=upload, headers=headers(key))
        assert res.status_code == 200, res.text
        form = res.json()["form"]
        staged = requests.post(
            form["url"], data=form["fields"], files={"file": ("same.txt", body)}, timeout=5
        )
        assert staged.status_code == 204
        if destination == resource_destination:
            from app.domain import DomainError

            def reject(_upload):
                raise DomainError(422, "scan_rejected", "File failed malware inspection")

            verify = f"{BASE}/uploads/{key}/verify"
            with monkeypatch.context() as failed:
                failed.setattr(storage, "promote", reject)
                assert (await client.post(verify, headers=headers())).status_code == 202
                assert (await client.post(verify, headers=headers())).status_code == 422
            assert (
                await client.post(BASE + "/uploads", json=upload, headers=headers(key))
            ).is_success
            assert (await client.post(verify, headers=headers())).status_code == 202
            assert (await client.post(verify, headers=headers())).json()["asset_id"] == str(key)
        for _attempt in range(2):
            res = await client.post(f"{BASE}/uploads/{key}/complete", headers=headers())
            assert res.status_code == 200, res.text
            assert res.json()["asset_id"] == str(key)
    assert (await client.get(BASE, params={"inbox": "true"})).json()["total"] == 2
    content = "file_key,resource_id,reference_type,display_label\n" + "".join(
        f"{key},editor/test,download,{label}\n"
        for key, label in zip(keys, ["North", "South"], strict=True)
    )
    invalid = await client.post(
        BASE + "/manifests/preview",
        json={"csv": content.replace("download", "wrong")},
        headers=headers(),
    )
    assert invalid.status_code == 200 and not invalid.json()["valid"]
    prev = await client.post(BASE + "/manifests/preview", json={"csv": content}, headers=headers())
    assert prev.json()["valid"], prev.text
    cmd = {"csv": content, "preview_hash": prev.json()["preview_hash"]}
    header = headers()
    commit = await client.post(BASE + "/manifests", json=cmd, headers=header)
    assert commit.status_code == 200, commit.text
    assert (
        await client.post(BASE + "/manifests", json=cmd, headers=header)
    ).json() == commit.json()
    lease = await worker.claim(database_engine)

    async def resolve(_conn, _subject):
        return actors[0]

    assert not await worker.step(database_engine, *lease, resolve)
    path = BASE + "/manifests/" + commit.json()["batch_id"]
    result = await client.get(path)
    assert [r["disposition"] for r in result.json()["rows"]] == ["applied", "applied"], result.text
    assert (await client.get(path, params={"download": "true"})).text.count("applied") == 2
    async with database_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM resource_assets")) == 2
        assert await conn.scalar(text("SELECT count(*) FROM resource_distributions")) == 3
    assert (await client.get("/api/v1/asset-files/" + str(keys[0]))).status_code == 404
    # Public delivery reflects the current Resource, even after the URL was shared.
    from sqlalchemy import update

    from app.assets import cleanup
    from app.resources.models import resources

    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).values(publication_state="published", dct_accessRights_s="Public")
        )
    staff = await client.get(f"{BASE}/{keys[0]}/file", follow_redirects=False)
    assert staff.status_code == 307
    north_url = staff.headers["location"]
    assert parse_qs(urlsplit(north_url).query)["response-content-disposition"] == [
        "attachment; filename*=UTF-8''same.txt"
    ]
    assert requests.get(north_url, timeout=5).content == north
    public = "/api/v1/asset-files/" + str(keys[0])
    response = await client.get(public, follow_redirects=False)
    assert response.status_code == 307
    assert requests.get(response.headers["location"], timeout=5).content == north
    origin = {"Origin": "https://web.geolibre.app"}
    reader = public + ".pmtiles"
    preflight = {
        **origin,
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "Range",
    }
    assert (await client.options(reader, headers=preflight)).status_code == 200
    assert (await client.options(BASE, headers=preflight)).status_code == 400
    head = await client.head(reader, headers=origin)
    assert head.status_code == 200
    assert head.headers["content-length"] == str(len(north))
    assert not head.content
    for suffix in [".geojson", ".tif", ".parquet", ".pmtiles"]:
        data = await client.get(public + suffix, headers=origin)
        assert data.status_code == 200
        assert data.content == north
        assert data.headers["access-control-allow-origin"] == origin["Origin"]
        assert "access-control-allow-credentials" not in data.headers
    cross = await client.get(
        reader, headers={**origin, "Range": "bytes=1-4"}, follow_redirects=True
    )
    assert cross.status_code == 206
    assert cross.content == north[1:5]
    assert [r.status_code for r in cross.history] == [307]
    for leg in [*cross.history, cross]:
        assert leg.headers["access-control-allow-origin"] == origin["Origin"]
        assert "Content-Range" in leg.headers["access-control-expose-headers"]
    assert (await client.get(public + ".html", headers=origin)).status_code == 422
    for interval, start, end in [
        ("0-16383", 0, len(north)),
        ("1-4", 1, 5),
        ("5-", 5, len(north)),
        ("-5", len(north) - 5, len(north)),
    ]:
        redirect = await client.get(
            public, headers={"Range": f"bytes={interval}"}, follow_redirects=False
        )
        assert redirect.status_code == 307
        assert redirect.headers["location"] == f"./{keys[0]}/bytes/{start}-{end - 1}"
        # Safari can omit the header after a redirect. The target still serves only this slice.
        target = public + f"/bytes/{start}-{end - 1}"
        partial = await client.get(target)
        assert partial.status_code == 206
        assert partial.content == north[start:end]
        assert partial.headers["content-length"] == str(end - start)
        assert partial.headers["accept-ranges"] == "bytes"
        assert partial.headers["content-range"] == f"bytes {start}-{end - 1}/{len(north)}"
        assert partial.headers["content-type"] == "application/octet-stream"
        assert partial.headers["content-disposition"].startswith("attachment")
    followed = await client.get(public, headers={"Range": "bytes=2-5"}, follow_redirects=True)
    assert followed.status_code == 206
    assert followed.content == north[2:6]
    assert (await client.get(public + "/bytes/100-200")).status_code == 416
    for invalid in ["bytes=55-", "bytes=-0", "bytes=4-2", "bytes=0-1,4-5", "bytes=-"]:
        unsatisfied = await client.get(public, headers={"Range": invalid})
        assert unsatisfied.status_code == 416
        assert unsatisfied.headers["content-range"] == f"bytes */{len(north)}"
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(dct_accessRights_s="Restricted"))
    assert (await client.get(public)).status_code == 404
    assert (await client.get(public, headers={"Range": "bytes=0-1"})).status_code == 404
    assert (await client.get(target)).status_code == 404
    assert (await client.get(reader, headers=origin)).status_code == 404
    assert (await client.head(reader, headers=origin)).status_code == 404
    async with database_engine.begin() as conn:
        await conn.execute(update(resources).values(dct_accessRights_s="Public"))
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"resources:edit-published"})
    cmd = {"revision": 2, "title": "same.txt", "remove": True}
    assert (
        await client.patch(BASE + "/" + str(keys[0]), json=cmd, headers=headers())
    ).status_code == 200
    assert (await client.get(public)).status_code == 404
    assert (await client.get(public, headers={"Range": "bytes=0-1"})).status_code == 404
    assert (await client.get(target)).status_code == 404
    assert (await client.get(reader, headers=origin)).status_code == 404
    assert (await client.head(reader, headers=origin)).status_code == 404
    await cleanup.purge_removed(database_engine, 1)
    assert requests.get(north_url, timeout=5).content == north
    await cleanup.purge_removed(database_engine, 0)
    await cleanup.purge_removed(database_engine, 0)
    north_key = storage.original(
        storage.configured_prefix(), keys[0], hashlib.sha256(north).hexdigest()
    )
    with pytest.raises(asset_bucket.exceptions.NoSuchKey):
        asset_bucket.get_object(Bucket=storage.bucket(), Key=north_key)

    attached = (await client.get(BASE, params=resource_destination)).json()
    assert attached["total"] == 1
    (survivor,) = attached["items"]
    assert (survivor["asset_id"], survivor["filename"], survivor["label"]) == (
        str(keys[1]),
        "same.txt",
        "South",
    )
    detail = await client.get(f"{test_resources.BASE}/{encode_id('editor/test')}")
    assert detail.status_code == 200
    links = detail.json()["distributions"]
    assert not any(link["label"] == "North" for link in links)
    (south_link,) = [link["url"] for link in links if link["label"] == "South"]
    delivery = await client.get(south_link, follow_redirects=False)
    assert delivery.status_code == 307
    download = requests.get(delivery.headers["location"], timeout=5)
    assert download.status_code == 200
    assert download.content == south
    actors[0] = replace(actors[0], set_ids=frozenset())
    assert (await client.get(BASE)).json()["total"] == 0
    assert (await client.get(path)).status_code == 404


@pytest.mark.integration
async def test_adoption_and_removal(api, database_engine, monkeypatch):
    client, actors, scope, _ = await seed(api)
    sid = scope["set_id"]
    monkeypatch.setenv("ASSET_WRITE_SETS", sid)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"assets:manage"})
    async with database_engine.begin() as conn:
        await conn.execute(
            text("""INSERT INTO resource_assets(resource_id,bridge_asset_id,title,
            position,file_url) VALUES('editor/test','legacy-1','Test image',3,'https://example.test/file')""")
        )
    # Before adoption the live bridge owns the attachment. Inventory reads do
    # not freeze its metadata, grant access to other Sets, or enable edits.
    for query in ({"q": "legacy-1"}, {"q": "file"}, {"resource_id": "editor/test"}):
        listing = (await client.get(BASE, params=query)).json()
        assert listing["total"] == 1
        observed = listing["items"][0]
        assert observed["resource_title"] == "Original title"
        assert observed["asset_id"] is None and observed["version_id"] is None
        assert observed["bridge_row_id"] and observed["filename"] == "file"
        assert observed["original_url"] == "https://example.test/file"
    beyond = (await client.get(BASE, params={"offset": 100})).json()
    assert beyond == {"items": [], "total": 1, "offset": 100, "limit": 25}
    async with database_engine.begin() as conn:
        await conn.execute(
            text("""INSERT INTO resource_assets(resource_id,bridge_asset_id,title,
            thumbnail,file_mime_type,file_size,file_url) VALUES('editor/test','test-thumb',
            'Thumbnail',true,'image/png',2048,'https://example.test/thumb.png')""")
        )
    observed = (await client.get(BASE, params={"q": "legacy-1"})).json()["items"][0]
    assert observed["resource_thumbnail_url"] == "https://example.test/thumb.png"
    async with database_engine.begin() as conn:
        await conn.execute(text("DELETE FROM resource_assets WHERE bridge_asset_id='test-thumb'"))
    assert (await client.get(BASE, params={"inbox": "true"})).json()["total"] == 0
    actor = actors[0]
    actors[0] = replace(actor, set_ids=frozenset())
    assert (await client.get(BASE)).json()["total"] == 0
    actors[0] = actor
    async with database_engine.begin() as conn:
        assert not await conn.scalar(text("SELECT count(*) FROM asset_managed_resources"))
        await conn.execute(text("UPDATE resource_assets SET label='Bridge update'"))
    assert (await client.get(BASE)).json()["items"][0]["label"] == "Bridge update"
    async with database_engine.begin() as conn:
        for i in range(2):
            stats = await inventory.adopt(
                conn,
                [
                    dict(
                        id="inbox",
                        resource_id=None,
                        title="Unassigned",
                        url="https://example.test/inbox",
                        exists=False,
                    )
                ],
                sid,
            )
            assert stats["counts"].get("adopted", 0) == (2 if i == 0 else 0)
            assert ["inbox", "missing original"] in stats["issues"]
    result = (await client.get(BASE, params={"q": "legacy-1"})).json()
    assert result["total"] == 1
    a = result["items"][0]
    assert (
        UUID(a["asset_id"])
        and a["position"] == 3
        and a["original_url"] == "https://example.test/file"
    )
    file = await client.get(f"{BASE}/{a['asset_id']}/file", follow_redirects=False)
    assert file.status_code == 404 and "location" not in file.headers
    payload = dict(
        revision=1,
        title="Renamed",
        resource_id="editor/test",
        reference_type="download",
        label="Download",
    )
    assert (
        await client.patch(BASE + "/" + a["asset_id"], headers=headers(), json=payload)
    ).status_code == 200
    assert (
        await client.patch(BASE + "/" + a["asset_id"], headers=headers(), json=payload)
    ).status_code == 409
    assert (
        await client.patch(
            BASE + "/" + a["asset_id"],
            headers=headers(),
            json={**payload, "remove": True, "revision": 2},
        )
    ).status_code == 200
    async with database_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM resource_assets")) == 0
        assert await conn.scalar(text("SELECT count(*) FROM resource_distributions")) == 1


@pytest.mark.integration
async def test_move_rechecks_both_sets_and_refreshes_both_public_resources(
    api, database_engine, monkeypatch
):
    from sqlalchemy import select, update
    from test_managing_sets import create

    from app.resources.models import projection_requests, resources

    client, actors, source, record = await seed(api)
    dest = await create(client, set_id="second")
    payload, _ = await test_resources.preview(client, dest, [{**record, "id": "other"}])
    assert (
        await client.post(test_resources.BASE + "/imports", headers=headers(), json=payload)
    ).json()["created"] == 1
    sid = source["set_id"]
    monkeypatch.setenv("ASSET_WRITE_SETS", sid + ",second")
    actors[0] = replace(
        actors[0], permissions=actors[0].permissions | {"assets:manage", "resources:edit-published"}
    )
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).values(publication_state="published", dct_accessRights_s="Public")
        )
        await conn.execute(
            text("""INSERT INTO resource_assets(resource_id,bridge_asset_id,title,
            file_url,file_size,file_mime_type) VALUES('editor/test','legacy', 'Image',
            'https://example.test/original',2048,'image/png')""")
        )
        await inventory.adopt(conn)
        aid = await conn.scalar(text("SELECT asset_id FROM managed_assets"))
        before = set(
            (
                await conn.execute(
                    select(
                        projection_requests.c.resource_id, projection_requests.c.resource_version
                    )
                )
            ).all()
        )
    url = BASE + "/" + str(aid)
    cmd = dict(
        resource_id="other",
        revision=1,
        title="Scanned map",
        thumbnail=True,
        reference_type="download",
    )
    for visible_set in ("second", sid):
        actors[0] = replace(actors[0], set_ids=frozenset({visible_set}))
        assert (await client.patch(url, headers=headers(), json=cmd)).status_code == 404
    actors[0] = replace(actors[0], set_ids=frozenset({sid, "second"}))
    assert (await client.patch(url, headers=headers(), json=cmd)).status_code == 200
    async with database_engine.connect() as conn:
        after = set(
            (
                await conn.execute(
                    select(
                        projection_requests.c.resource_id, projection_requests.c.resource_version
                    )
                )
            ).all()
        )
        assert {r for r, _ in after - before} == {"editor/test", "other"}
        assert (
            await conn.scalar(text("SELECT resource_id FROM resource_assets WHERE thumbnail"))
            == "other"
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM resource_distributions WHERE url='https://example.org/original'"
                )
            )
            == 2
        )
        assert (
            await conn.scalar(
                text(
                    "SELECT label FROM resource_distributions WHERE url='https://example.test/original'"
                )
            )
            == "original"
        )


@pytest.mark.integration
async def test_manifest_rechecks_versions_and_retries_unsuccessful_rows(
    api, database_engine, monkeypatch
):
    from sqlalchemy import update

    from app.resources.models import resources

    client, actors, scope, record = await seed(api)
    sid = scope["set_id"]
    actors[0] = replace(
        actors[0], permissions=actors[0].permissions | {"assets:manage", "jobs:read", "jobs:submit"}
    )
    monkeypatch.setenv("ASSET_WRITE_SETS", sid)
    monkeypatch.setenv("ASSET_MANIFEST_ENABLED", "true")
    monkeypatch.setenv("ASSET_DELIVERY_BASE", "https://example.test/files")
    payload, _ = await test_resources.preview(client, scope, [{**record, "id": "other"}])
    await client.post(test_resources.BASE + "/imports", headers=headers(), json=payload)
    keys = [uuid4(), uuid4()]
    async with database_engine.begin() as conn:
        for key in keys:
            await conn.execute(
                text("INSERT INTO managed_assets(asset_id,set_id,title) VALUES(:id,:sid,'File')"),
                {"id": key, "sid": sid},
            )
            await conn.execute(
                text("""INSERT INTO asset_versions
                    (version_id,asset_id,filename,checksums,object_key,integrity)
                VALUES(:id,:id,'same.zip','{}',:path,'verified')"""),
                {"id": key, "path": str(key)},
            )
    header = "file_key,resource_id,reference_type,display_label\n"
    first = f"{keys[0]},editor/test,download,One\n"
    second = f"{keys[1]},other,download,Two\n"

    async def pre(csv):
        return (
            await client.post(BASE + "/manifests/preview", headers=headers(), json={"csv": csv})
        ).json()

    async def confirm(csv, plan):
        return await client.post(
            BASE + "/manifests",
            headers=headers(),
            json={"csv": csv, "preview_hash": plan["preview_hash"]},
        )

    async def resolve(_conn, _subject):
        return actors[0]

    async def change():
        async with database_engine.begin() as conn:
            await conn.execute(
                update(resources)
                .where(resources.c.id == "other")
                .values(lock_version=resources.c.lock_version + 1)
            )

    original = header + first + second
    duplicate = await pre(header + first + first)
    assert duplicate["valid"] and duplicate["rows"][1]["errors"]
    mixed = await pre(original.replace(",other,", ",unknown,"))
    assert mixed["valid"] and mixed["rows"][1]["errors"]
    plan = await pre(original)
    await change()
    assert (await confirm(original, plan)).status_code == 409
    result = await confirm(original, await pre(original))
    await change()
    job = await worker.claim(database_engine)
    assert not await worker.step(database_engine, *job, resolve)
    batch_url = BASE + "/manifests/" + result.json()["batch_id"]
    rows = (await client.get(batch_url)).json()["rows"]
    assert [r["disposition"] for r in rows] == ["applied", "conflicted"]
    assert (await client.get(batch_url, params={"download": True})).status_code == 200
    remaining = await pre(original)
    assert remaining["valid"] and remaining["rows"][0]["errors"]
    retry = header + second
    assert (await confirm(retry, await pre(retry))).status_code == 200
    job = await worker.claim(database_engine)
    assert not await worker.step(database_engine, *job, resolve)
    async with database_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM resource_assets")) == 2
        assert (
            await conn.scalar(
                text(
                    "SELECT count(*) FROM lifecycle_activity_entries "
                    "WHERE action='resource.updated'"
                )
            )
            == 2
        )


@pytest.mark.integration
async def test_bridge_cannot_resurrect_removed_adopted_asset(api, database_engine, monkeypatch):
    from test_managing_sets import create

    from app.resources.alpha_bridge import Batch, ingest

    client, actors = api
    scope = await create(client)
    sid = scope["set_id"]
    actors[0] = replace(
        actors[0], permissions=actors[0].permissions | {"assets:manage", "resources:update"}
    )
    monkeypatch.setenv("ASSET_WRITE_SETS", sid)
    async with database_engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO alpha_bridge_membership VALUES('legacy-map',:sid,'production')"),
            {"sid": sid},
        )
    asset = {
        "id": "file-1",
        "title": "Raster",
        "dct_references_uri_key": "download",
        "file": {
            "url": "https://example.test/opaque",
            "metadata": {"filename": "map.tiff", "size": 20},
        },
    }
    record = {
        "id": "legacy-map",
        "publication_state": "draft",
        "dct_title_s": "Map",
        "kithe_updated_at": "2026-11-20T00:00:00Z",
        "assets": [asset],
        "document_downloads": [],
        "document_data_dictionary_entries": [],
        "document_data_dictionaries": [],
        "document_licensed_accesses": [],
        "document_distributions": [],
    }

    async def feed(r):
        return (await ingest(database_engine, Batch(records=[r]), uuid4(), "test")).items[0].outcome

    assert await feed(record) == "created"
    async with database_engine.begin() as conn:
        await inventory.adopt(conn)
        assert await conn.scalar(text("SELECT distribution_id FROM managed_assets"))
    item = (await client.get(BASE, params={"q": "map.tiff"})).json()["items"][0]
    cmd = {"revision": 1, "title": "Raster", "remove": True}
    res = await client.patch(BASE + "/" + item["asset_id"], headers=headers(), json=cmd)
    assert res.status_code == 200, res.text
    assert await feed(record) == "unchanged"
    assert (
        await feed(
            {
                **record,
                "kithe_updated_at": "2026-11-21T00:00:00Z",
                "assets": [{**asset, "title": "New upstream title"}],
            }
        )
        == "conflict"
    )
    async with database_engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM resource_distributions")) == 0
        assert await conn.scalar(text("SELECT count(*) FROM resource_assets")) == 0


@pytest.mark.integration
async def test_reservation_retry_and_expiry_use_original_prefix(api, database_engine, monkeypatch):
    from app.assets import cleanup

    client, actors, scope, _ = await seed(api)
    actors[0] = replace(actors[0], permissions=actors[0].permissions | {"assets:manage"})
    monkeypatch.setenv("ASSET_WRITE_SETS", scope["set_id"])
    monkeypatch.setenv("ASSET_MAX_BYTES", "1024")
    monkeypatch.setenv("ASSET_S3_PREFIX", "pilot/first")
    key, checksum = uuid4(), "f" * 64
    monkeypatch.setattr(
        storage,
        "upload_form",
        lambda key, size, prefix: {
            "url": "https://example.test",
            "fields": {"key": storage.staging(prefix, key)},
        },
    )
    data = dict(set_id=scope["set_id"], filename="small.txt", byte_count=10, sha256=checksum)
    for _ in range(2):
        response = await client.post(BASE + "/uploads", json=data, headers=headers(key))
        assert response.json()["form"]["fields"]["key"] == f"pilot/first/staging/{key}"
        monkeypatch.setenv("ASSET_S3_PREFIX", "pilot/second")
    async with database_engine.begin() as conn:
        await conn.execute(
            text("UPDATE asset_uploads SET expires_at=now() WHERE file_key=:key"), {"key": key}
        )
    discarded = []
    monkeypatch.setattr(cleanup, "discard", discarded.extend)
    await cleanup.expire_staging(database_engine)
    assert discarded == [
        f"pilot/first/staging/{key}",
        f"pilot/first/originals/{key}/{checksum}",
        f"pilot/first/previews/{key}/{checksum}.png",
    ]


@pytest.mark.integration
@pytest.mark.parametrize("destination", ["personal", "standalone", "deleted", "retired"])
async def test_staff_upload_without_active_set(
    api, database_engine, monkeypatch, asset_bucket, destination
):
    from app.identity.local_schemas import CATALOG_EDITOR_PERMISSIONS

    client, actors, scope, _ = await seed(api)
    actor = replace(actors[0], permissions=CATALOG_EDITOR_PERMISSIONS)
    actors[0] = actor
    monkeypatch.setenv("ASSET_WRITE_SETS", "obsolete")
    monkeypatch.setenv("ASSET_MAX_BYTES", "65536")
    monkeypatch.setenv("ASSET_DELIVERY_BASE", "https://example.test/api/v1/asset-files")
    async with database_engine.begin() as conn:
        if destination == "retired":
            await conn.execute(text("UPDATE sets SET status='retired'"))
        else:
            await conn.execute(text("UPDATE sets SET deleted_at=now()"))
        if destination in ("personal", "standalone"):
            await conn.execute(text("UPDATE resources SET set_id=NULL"))
        await conn.execute(
            text("""UPDATE resources SET gbl_suppressed_b=true,
                                 publication_state='unpublished'""")
        )
    rid = {"resource_id": "editor/test"}
    options = (await client.get(BASE + "/options")).json()
    assert options["personal_inbox"]
    assert (await client.get(BASE + "/options", params=rid)).json()["can_attach"]
    data = b"Verified staff file.\n"
    key = uuid4()
    file = dict(filename="test.txt", byte_count=len(data), sha256=hashlib.sha256(data).hexdigest())
    upload = file if destination == "personal" else file | rid
    if destination in ("retired", "deleted"):
        actors[0] = replace(actor, set_ids=frozenset({"other"}))
        restricted = (await client.get(BASE + "/options", params=rid)).json()
        assert not restricted["can_attach"]
        assert not restricted["sets"] and not restricted["deleted_inbox_set_ids"]
        for target in (rid, {"set_id": scope["set_id"]}):
            res = await client.post(BASE + "/uploads", headers=headers(), json=file | target)
            assert res.status_code == 404
        actors[0] = actor
    res = await client.post(BASE + "/uploads", json=upload, headers=headers(key))
    assert res.status_code == 200, res.text
    form = res.json()["form"]
    assert (
        requests.post(
            form["url"], data=form["fields"], files={"file": ("test.txt", data)}, timeout=5
        ).status_code
        == 204
    )
    verify = f"{BASE}/uploads/{key}/verify"
    assert (await client.post(verify, headers=headers())).status_code == 202
    assert (await client.post(verify, headers=headers())).json()["asset_id"] == str(key)
    path = f"{BASE}/{key}"
    if destination in ("personal", "standalone"):
        actors[0] = replace(actor, actor_id="second-editor")
        assert (await client.get(BASE)).json()["total"] == 0
        assert (await client.get(path + "/file")).status_code == 404
        actors[0] = actor
    edit = dict(title="New file", revision=1, reference_type="download")
    res = await client.patch(path, json=edit | rid, headers=headers())
    assert res.status_code == 200, res.text
    assert (await client.get(BASE, params=rid)).json()["total"] == 1
    res = await client.patch(path, json=edit | {"revision": 2}, headers=headers())
    assert res.status_code == 200, res.text
    assert (await client.get(BASE, params={"inbox": True})).json()["total"] == 1
    monkeypatch.delenv("ASSET_WRITE_SETS")
    options = (await client.get(BASE + "/options", params=rid)).json()
    assert options["can_attach"] and options["personal_inbox"]
    actors[0] = replace(actor, permissions=actor.permissions - {"assets:manage"})
    assert (
        await client.post(BASE + "/uploads", json=file | rid, headers=headers())
    ).status_code == 403
