"""Explicit API simulation. Replay with make -C admin staff-sessions GEOMG_SEEDS=17."""

import csv
import io
import os
from collections import Counter
from dataclasses import replace
from random import Random

import pytest
from sqlalchemy import func, select
from staff_catalog import catalog, verify
from test_managing_sets import headers
from test_resources import BASE
from test_resources import api as api

from app.activity import activity
from app.identity.local_schemas import CATALOG_EDITOR_PERMISSIONS
from app.resources.models import projection_requests

pytestmark = pytest.mark.integration
BULK = "/api/v1/admin/resource-bulk-actions"
SIZES = (1, 24, 25, 26, 198, 301)
STATES = ("draft", "published", "unpublished")
SETS = ("north", "south", None)
SEEDS = (
    [int(s) for s in os.environ["GEOMG_SEEDS"].split(",")]
    if "GEOMG_SEEDS" in os.environ
    else range(1, 101)
)


def other(rng, choices, current):
    return rng.choice([value for value in choices if value != current])


class Session:
    def __init__(self, api, engine, rng, rows, manager):
        self.client, self.actors = api
        self.engine, self.rng, self.rows = engine, rng, rows
        self.ids = [rid for rid in rows if rid.startswith("atlas-")]
        self.editable = [rid for rid in self.ids if rows[rid]["publication_state"] != "retired"]
        self.manager = manager
        grants = CATALOG_EDITOR_PERMISSIONS | ({"identity:manage"} if manager else set())
        self.actors[0] = replace(self.actors[0], actor_id="curator", permissions=grants)
        self.requests = 0
        self.revisions = set()
        self.events = 0
        self.step = 0

    async def call(self, method, url, data=None, *, status=200, key=None, params=None):
        self.requests += 1
        result = await self.client.request(
            method, url, headers=key or headers(), json=data, params=params
        )
        assert result.status_code == status, (method, url, result.status_code, result.text[:500])
        if url.endswith("/csv/export"):
            return list(csv.DictReader(io.StringIO(result.text, newline="")))
        return result.json()

    async def check(self):
        await verify(self.engine, self.rows)
        async with self.engine.connect() as conn:
            events = await conn.scalar(
                select(func.count())
                .select_from(activity)
                .where(activity.c.action.in_(["resource.updated", "resource.associated"]))
            )
            assert events == self.events
            queued = await conn.execute(
                select(projection_requests.c.resource_id, projection_requests.c.resource_version)
            )
            assert set(queued.tuples()) == self.revisions

    async def commit(self, method, url, data, changes):
        """Model the requested changes independently. Repeat a lost response with its key."""
        key = headers()
        result = await self.call(method, url, data, key=key)
        for rid, fields in changes.items():
            row = self.rows[rid]
            if "set_id" in fields:
                assert row["set_id"] != fields["set_id"]
                row["standalone_source_id"] = None if fields["set_id"] else "parent"
                self.events += int(row["set_id"] is not None) + int(fields["set_id"] is not None)
            if not url.endswith("/set"):
                self.events += 1
            row.update(fields)
            row["b1g_publication_state_s"] = row["publication_state"]
            row["lock_version"] += 1
            self.revisions.add((rid, row["lock_version"]))
        await self.check()
        replay = await self.call(method, url, data, key=key)
        assert replay == result
        await self.check()
        return result

    async def search(self):
        missing = await self.call("GET", BASE, params={"q": "no-such-map"})
        assert missing["total"] == 0 and not missing["items"]
        ordered = sorted(self.ids, key=lambda rid: self.rows[rid]["dct_title_s"].lower())
        for offset in range(0, len(ordered), 25):
            page = await self.call("GET", BASE, params={"q": "atlas-", "offset": offset})
            assert page["total"] == len(ordered)
            assert page["can_bulk_edit"] and page["can_associate"] and page["can_publish"]
            assert [r["id"] for r in page["items"]] == ordered[offset : offset + 25]
            for saved in page["items"]:
                row = self.rows[saved["id"]]
                for field in ("publication_state", "lock_version", "set_id"):
                    assert saved[field] == row[field]

    async def selection(self):
        saved = await self.call("POST", BASE + "/selections", {"q": "atlas-"}, status=201)
        assert saved["total"] == len(self.ids)
        return saved["selection_id"]

    async def export(self):
        params = {"selection_id": await self.selection()}
        rows = await self.call("GET", BASE + "/csv/export", params=params)
        assert sorted(r["ID"] for r in rows) == self.ids
        for data in rows:
            row = self.rows[data["ID"]]
            assert data["Title"] == row["dct_title_s"]
            assert data["Code"] == row["b1g_code_s"]
            assert (
                next(csv.reader([data["Description"]], delimiter="|")) == row["dct_description_sm"]
            )
            assert next(csv.reader([data["Subject"]], delimiter="|")) == row["dct_subject_sm"]
            assert data["Set ID"] == (row["set_id"] or "")
            assert data["Source ID"] == (
                "parent" if row["set_id"] else row["standalone_source_id"] or ""
            )
            assert data["Publication State"] == row["publication_state"]
            assert "Lock Version" not in data
        return rows

    async def edit(self, rid=None):
        rid = rid or self.rng.choice(self.editable)
        row = self.rows[rid]
        path = BASE + "/" + rid
        fields = {"dct_title_s": f'Map {rid}, "Québec" revision {self.step}'}
        body = {"values": fields}
        if row["publication_state"] == "published":
            body["lock_version"] = row["lock_version"]
            path += "/published-edits"
            preview = await self.call("POST", path + "/preview", body)
            assert preview["changes"]["dct_title_s"]["after"] == fields["dct_title_s"]
            confirm = {"confirmed": True, "preview_id": preview["preview_id"], "edit": body}
            await self.commit("POST", path, confirm, {rid: fields})
        else:
            await self.commit("PATCH", path, body, {rid: fields})

    async def interrupt(self, rid):
        actor = self.actors[0]
        self.actors[0] = replace(actor, actor_id="second-editor", display_name="Second editor")
        try:
            await self.edit(rid)
        finally:
            self.actors[0] = actor

    async def publish(self, conflict=False):
        rid = self.rng.choice(self.editable)
        row = self.rows[rid]
        url = BASE + "/" + rid + "/publication"
        target = other(self.rng, STATES, row["publication_state"])
        body = {"lock_version": row["lock_version"], "target": target}
        if conflict:
            await self.interrupt(rid)
            error = await self.call("PUT", url, body, status=409)
            assert error["detail"]["code"] == "stale_version" and error["detail"]["message"]
            await self.check()
            fresh = await self.call("GET", BASE + "/" + rid)
            assert fresh["metadata"]["dct_title_s"] == row["dct_title_s"]
            body["lock_version"] = fresh["lock_version"]
        await self.commit("PUT", url, body, {rid: {"publication_state": target}})

    async def publish_all(self):
        url = BASE + "/selections/" + await self.selection() + "/publication"
        preview = await self.call("GET", url)
        counts = Counter(self.rows[r]["publication_state"] for r in self.editable)
        assert preview["counts"] == counts
        assert preview["excluded"] == len(self.ids) - len(self.editable)
        target = other(self.rng, STATES, self.rows[self.editable[0]]["publication_state"])
        changes = {
            r: {"publication_state": target}
            for r in self.editable
            if self.rows[r]["publication_state"] != target
        }
        result = await self.commit(
            "PUT", url, {"target": target, "revision": preview["revision"]}, changes
        )
        assert result["changed"] == len(changes)

    async def move(self):
        rid = self.rng.choice(self.ids)
        row = self.rows[rid]
        target = other(self.rng, SETS, row["set_id"])
        body = {
            "source_set_id": row["set_id"],
            "target_set_id": target,
            "resource_version": row["lock_version"],
        }
        await self.commit("PUT", BASE + "/" + rid + "/set", body, {rid: {"set_id": target}})

    async def move_all(self):
        url = BASE + "/selections/" + await self.selection() + "/set"
        target = other(self.rng, SETS, self.rows[self.ids[0]]["set_id"])
        changes = {r: {"set_id": target} for r in self.ids if self.rows[r]["set_id"] != target}
        result = await self.commit("PUT", url, {"target_set_id": target}, changes)
        assert result["changed"] == len(changes) and not result["excluded"]

    async def bulk(self, revert=False):
        field = "dct_subject_sm"
        value = f"Hydrology {self.step}"
        command = {"selection_id": await self.selection(), "append_values": {field: [value, value]}}
        before, after = {}, {}
        for rid in self.ids:
            row = self.rows[rid]
            if row["publication_state"] != "retired":
                before[rid] = {field: row[field]}
                after[rid] = {field: [*row[field], value]}
        action = await self.call("POST", BULK, command, status=201)
        path = BULK + "/" + action["id"]
        preview = await self.call("GET", path)
        assert preview["totals"].get("ready", 0) == len(after)
        assert preview["totals"].get("read_only", 0) == len(self.ids) - len(after)
        if not after:
            await self.check()
            return
        await self.commit("PUT", path + "/confirmation", {"confirmed": True}, after)
        if revert:
            undo = await self.call("POST", path + "/reversions", status=201)
            await self.commit(
                "PUT", BULK + "/" + undo["id"] + "/confirmation", {"confirmed": True}, before
            )

    async def spreadsheet(self, conflict=False):
        rows = await self.export()
        sample = self.rng.sample(rows, min(len(rows), self.rng.randint(2, 12)))
        if conflict and rows[0] not in sample:
            sample[0] = rows[0]
        changes = {}
        for data in sample:
            rid = data["ID"]
            data["Title"] = f"Revised {rid}, édition {self.step}"
            fields = {"dct_title_s": data["Title"]}
            if (conflict and rid == self.editable[0]) or self.rng.choice([False, True]):
                target = other(self.rng, SETS, self.rows[rid]["set_id"])
                data["Set ID"] = target or "(none)"
                data["Source ID"] = ""
                fields["set_id"] = target
            changes[rid] = fields
        body, plan = await self.preview_csv(sample)
        assert plan["ready"] == len(sample), plan["items"][0]
        if conflict:
            rid = self.editable[0]
            await self.interrupt(rid)
            error = await self.call("POST", BASE + "/csv/import", body, status=409)
            assert error["detail"]["code"] == "stale_preview"
            await self.check()
            _, reviewed = await self.preview_csv(sample)
            assert reviewed["ready"] == len(sample)
            updated = next(r for r in reviewed["items"] if r["resource_id"] == rid)
            assert updated["changes"]["dct_title_s"]["before"] == self.rows[rid]["dct_title_s"]
            fresh = {r["ID"]: r for r in await self.export()}
            # Reapply only the Set move to the fresh row, keeping the colleague's title.
            revised = next(data for data in sample if data["ID"] == rid)
            revised.update(fresh[rid] | {"Set ID": revised["Set ID"], "Source ID": ""})
            del changes[rid]["dct_title_s"]
            body, plan = await self.preview_csv(sample)
            assert plan["ready"] == len(sample)
        result = await self.commit("POST", BASE + "/csv/import", body, changes)
        assert all(r["outcome"] == "updated" for r in result["items"])

    async def preview_csv(self, rows):
        data = io.StringIO(newline="")
        writer = csv.DictWriter(data, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
        payload = {"mode": "upsert", "csv": data.getvalue()}
        plan = await self.call("POST", BASE + "/csv/preview", payload)
        return {**payload, "preview_hash": plan["preview_hash"], "confirmed": True}, plan

    async def roundtrip(self):
        rows = await self.export()
        _, preview = await self.preview_csv(rows)
        assert len(preview["items"]) == len(rows)
        assert all(r["outcome"] == "unchanged" for r in preview["items"]), preview["items"][0]

    async def recover(self):
        if self.manager:
            await self.spreadsheet(conflict=True)
        else:
            await self.publish(conflict=True)

    async def undo(self):
        if all(self.rows[r]["publication_state"] == "unpublished" for r in self.editable):
            await self.publish()
        await self.bulk(revert=True)

    async def run(self):
        tasks = [self.search, self.edit, self.publish, self.export, self.recover]
        weighted = [self.edit, self.publish, self.search, self.export]
        if self.manager:
            tasks.extend(
                [
                    self.bulk,
                    self.undo,
                    self.move,
                    self.move_all,
                    self.publish_all,
                    self.spreadsheet,
                    self.roundtrip,
                ]
            )
            weighted += [self.bulk, self.move, self.spreadsheet, self.spreadsheet, self.publish_all]
        tasks.extend(self.rng.choices(weighted, k=19 - len(tasks)))
        self.rng.shuffle(tasks)
        tasks.append(self.export)
        for self.step, task in enumerate(tasks, 1):
            print(f"{self.step}:{task.__name__}", end=" ", flush=True)
            await task()
        await self.check()


@pytest.mark.parametrize("seed", SEEDS)
async def test_staff_session(seed, api, database_engine):
    rng = Random(seed)
    size = SIZES[(seed - 1) % len(SIZES)]
    manager = seed % 5 != 0
    print(f"\nseed={seed} size={size} role={'manager' if manager else 'editor'}", end=" ")
    rows = await catalog(api[0], database_engine, rng, size)
    session = Session(api, database_engine, rng, rows, manager)
    await session.run()
    print(f"requests={session.requests} revisions={len(session.revisions)} events={session.events}")
