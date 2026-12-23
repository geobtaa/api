"""Run explicitly with make e2e so ordinary pytest runs need no browser or frontend build."""

import asyncio
import csv
import socket
from dataclasses import replace
from uuid import uuid4

import pytest
import uvicorn
from playwright.async_api import Page, async_playwright, expect
from sqlalchemy import func, insert, select, update
from starlette.applications import Starlette
from starlette.routing import Mount
from test_api import make_settings
from test_managing_sets import api as set_api
from test_managing_sets import create

from app.identity import passwords
from app.identity.local_schemas import LocalAccount
from app.main import create_app
from app.resources.models import distributions, resources
from app.sets.models import sets
from app.sources.models import sources

pytestmark = pytest.mark.integration
set_fixture = set_api
PREFIX = "csv107-qa"
IDS = [f"{PREFIX}-{i}" for i in range(1, 5)]
INITIAL = ["draft", "published", "unpublished", "retired"]
CHANGED = ["published", "unpublished", "retired", "draft"]


@pytest.fixture
async def admin_url(database_engine):
    # Reproduce the /admin mount and session cookie path using only the test schema.
    settings = replace(
        make_settings(), auth_mode="local-password", app_env="dev2", geomg_v2_enabled=True
    )
    app = create_app(settings=settings)
    app.state.database_engine = database_engine
    root = Starlette(routes=[Mount("/admin", app=app)])
    server = uvicorn.Server(uvicorn.Config(root, log_level="warning"))
    with socket.create_server(("127.0.0.1", 0)) as sock:
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Admin server stopped during startup")
                    await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/admin"
        finally:
            server.should_exit = True
            await task


@pytest.fixture
async def page(admin_url, database_engine):
    account = LocalAccount(
        email="csv@example.edu",
        permissions=["identity:manage", "resources:import", "resources:associate"],
        set_ids=None,
    )
    user = await passwords.provision(database_engine, None, account, uuid4(), bootstrap=True)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page()
        page.set_default_timeout(10000)
        await page.goto(f"{admin_url}/access")
        await page.get_by_role("button", name="Use a setup or reset code").click()
        await page.get_by_label("Email", exact=True).fill(account.email)
        await page.get_by_label("Setup code", exact=True).fill(user["setup_code"])
        await page.get_by_label("New password").fill(uuid4().hex)
        await page.get_by_role("button", name="Set password and sign in").click()
        await page.get_by_role("link", name="Open catalog").click()
        yield page
        await browser.close()


async def check_catalog(page, label, states):
    await page.get_by_role("link", name="Resources", exact=True).click()
    await page.get_by_label("Search title or Resource ID").fill(PREFIX)
    await page.get_by_role("button", name="Search", exact=True).click()
    results = page.get_by_role("region", name="Resource results")
    await expect(results.get_by_text("4 Resources", exact=True)).to_be_visible()
    items = results.get_by_role("listitem")
    await expect(items).to_have_count(4)
    for rid, state in zip(IDS, states, strict=True):
        item = items.filter(has=page.get_by_role("checkbox", name=f"Select {rid}", exact=True))
        await expect(item.get_by_role("link", name=f"{label} {rid}", exact=True)).to_be_visible()
        await expect(item.get_by_text(state.title(), exact=True)).to_be_visible()


async def test_resource_csv_workflow(page: Page, set_fixture, database_engine, tmp_path):
    client, _ = set_fixture
    scope = await create(client, title="CSV test Set")
    await page.get_by_role("link", name="Import CSV").click()
    async with page.expect_download() as download:
        await page.get_by_role("link", name="Download CSV template").click()
    template = await (await download.value).path()
    with template.open(encoding="utf-8-sig", newline="") as file:
        columns = next(csv.reader(file))

    def spreadsheet(label, states, ids=IDS):
        path = tmp_path / f"{label}.csv"
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=columns)
            writer.writeheader()
            for rid, state in zip(ids, states, strict=True):
                writer.writerow(
                    {
                        "ID": rid,
                        "Title": f"{label} {rid}",
                        "Description": "Synthetic, temporary import check",
                        "Language": "eng",
                        "Access Rights": "Public",
                        "Metadata Version": "Aardvark",
                        "Publication State": state,
                    }
                )
        return path

    outcomes = page.get_by_role("region", name="CSV outcomes")
    status = outcomes.get_by_role("status")
    scope_picker = page.get_by_role("combobox", name="Set", exact=True)

    async def preview(path, summary):
        await page.get_by_label("CSV file").set_input_files(path)
        await page.get_by_role("button", name="Preview CSV").click()
        await expect(status).to_have_text(summary)

    async def apply(expected):
        await page.get_by_role("button", name="Apply 4 ready rows").click()
        await expect(outcomes.get_by_role("heading", name="Import results")).to_be_visible()
        await expect(status).to_have_text(f"4 records applied. {expected} 4")

    await scope_picker.select_option(label="CSV test Set")
    await preview(spreadsheet("Original", INITIAL), "4 records ready. create 4")
    await apply("created")
    await page.get_by_role("button", name="Start another CSV import").click()
    await scope_picker.select_option(value="")
    await preview(spreadsheet("Revised", [""] * 4), "4 records ready. update 4")
    await apply("updated")
    await check_catalog(page, "Revised", INITIAL)

    await page.get_by_role("link", name="Import CSV").click()
    changed = spreadsheet("Changed", CHANGED)
    await preview(changed, "4 records ready. update 4")
    for rid, before, after in zip(IDS, INITIAL, CHANGED, strict=True):
        row = outcomes.get_by_role("row").filter(has_text=rid)
        await expect(row).to_contain_text(f"Publication State {before} → {after}")
    await apply("updated")

    await page.get_by_role("button", name="Start another CSV import").click()
    await page.get_by_role("button", name="Preview CSV").click()
    await expect(status).to_have_text("0 records ready. unchanged 4")
    apply_zero = page.get_by_role("button", name="Apply 0 ready rows")
    await expect(apply_zero).to_be_disabled()
    duplicate = spreadsheet("Duplicate", ["draft", "published"], [IDS[0]] * 2)
    await preview(duplicate, "0 records ready. invalid 2")
    await expect(outcomes.get_by_text("Duplicate Resource ID in this batch")).to_have_count(2)
    await expect(apply_zero).to_be_disabled()
    await check_catalog(page, "Changed", CHANGED)

    # A fresh schema makes this an exact count, including any new or hidden IDs.
    async with database_engine.connect() as conn:
        rows = (await conn.execute(select(resources).order_by(resources.c.id))).mappings().all()
    assert [row["id"] for row in rows] == IDS
    for row, state in zip(rows, CHANGED, strict=True):
        assert row["set_id"] == scope["set_id"]
        assert row["publication_state"] == row["b1g_publication_state_s"] == state
        assert row["lock_version"] == 3

    # Import a link without unpublishing the Resource or filling optional metadata.
    await page.get_by_role("link", name="Import CSV").click()
    await page.get_by_role("link", name="Import Distribution links").click()
    await expect(page.get_by_role("heading", name="Distributions CSV import")).to_be_visible()
    links = tmp_path / "links.csv"
    links.write_text(
        "friendlier_id,reference_type,distribution_url,label\n"
        f"{IDS[0]},download,https://example.org/map,Download map\n",
        encoding="utf-8",
    )
    await page.get_by_label("CSV file").set_input_files(links)
    await page.get_by_role("button", name="Preview CSV").click()
    await expect(outcomes.get_by_text("1 added", exact=False)).to_be_visible()
    await page.get_by_role("button", name="Apply 1 ready Resource group").click()
    await expect(outcomes.get_by_role("heading", name="Import results")).to_be_visible()
    async with database_engine.connect() as conn:
        assert (
            await conn.scalar(
                select(distributions.c.url).where(distributions.c.resource_id == IDS[0])
            )
            == "https://example.org/map"
        )
    await check_catalog(page, "Changed", CHANGED)

    await page.get_by_role("checkbox", name="Select all Resources on this page").check()
    await page.get_by_role("button", name="Bulk Actions").click()
    await page.get_by_role("button", name="Delete selected").click()
    await page.get_by_role("button", name="Delete 4 Resources").click()
    await expect(page.get_by_text("0 Resources", exact=True)).to_be_visible()


async def test_move_published_resources_out_of_deleted_set(
    page: Page, set_fixture, database_engine, tmp_path
):
    """Reproduce the seven-row Bloomington export with just Set ID and Source ID edited."""
    client, _ = set_fixture
    old = await create(client, title="Full Harvest")
    async with database_engine.begin() as conn:
        creator = await conn.scalar(select(sources.c.created_by_actor_id))
        await conn.execute(
            insert(sources).values(
                source_id="city",
                title="City portal",
                created_by_actor_id=creator,
                updated_by_actor_id=creator,
            )
        )
    new = await create(client, title="Urban Base Layers", source_id="city")
    versions = {f"layer-{n}": 4 if n == 3 else 2 for n in range(1, 8)}
    async with database_engine.begin() as conn:
        await conn.execute(
            insert(resources),
            [
                dict(
                    id=rid,
                    set_id=old["set_id"],
                    dct_title_s=f"Map {rid}",
                    dct_description_sm=["City, boundaries"],
                    publication_state="published",
                    b1g_publication_state_s="published",
                    lock_version=version,
                    created_by_actor_id=creator,
                )
                for rid, version in versions.items()
            ],
        )
        await conn.execute(
            update(sources)
            .where(sources.c.source_id == old["source_id"])
            .values(deleted_at=func.now())
        )
        await conn.execute(
            update(sets).where(sets.c.set_id == old["set_id"]).values(deleted_at=func.now())
        )

    async def export_rows():
        async with page.expect_download() as download:
            await page.get_by_role("link", name="Export filtered CSV").click()
        path = await (await download.value).path()
        with path.open(encoding="utf-8-sig", newline="") as file:
            return list(csv.DictReader(file))

    await page.reload()
    await expect(page.get_by_text("7 Resources", exact=True)).to_be_visible()
    rows = await export_rows()
    assert [r["ID"] for r in rows] == list(versions)
    upload = tmp_path / "resources.csv"
    with upload.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        for row in rows:
            assert (row["Set ID"], row["Source ID"]) == (old["set_id"], old["source_id"])
            row.update({"Set ID": new["set_id"], "Source ID": new["source_id"]})
            writer.writerow(row)

    await page.get_by_role("link", name="Import CSV").click()
    await page.get_by_label("CSV file").set_input_files(upload)
    status = page.get_by_role("region", name="CSV outcomes").get_by_role("status")
    for label in [None, "Urban Base Layers"]:
        if label:
            await page.get_by_role("combobox", name="Set", exact=True).select_option(label=label)
        await page.get_by_role("button", name="Preview CSV").click()
        await expect(status).to_have_text("7 records ready. update 7")
        await expect(
            page.get_by_text("Managing Set Full Harvest (deleted) → Urban Base Layers")
        ).to_have_count(7)
        await expect(page.get_by_text("Source ID parent → city")).to_have_count(7)
    await page.get_by_role("button", name="Apply 7 ready rows and move 7 Resources").click()
    await expect(status).to_have_text("7 records applied. updated 7")
    await page.get_by_role("link", name="Resources", exact=True).click()
    await expect(page.get_by_text("7 Resources", exact=True)).to_be_visible()
    saved = await export_rows()
    for row in rows:
        row["Lock Version"] = str(versions[row["ID"]] + 1)
    assert saved == rows
