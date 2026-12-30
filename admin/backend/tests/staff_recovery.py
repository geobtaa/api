"""Fail one local browser request, then complete the same task as an editor."""

from random import Random

import pytest
from playwright.async_api import expect
from staff_browser import SEEDS, search
from staff_catalog import catalog, verify
from test_managing_sets import api as set_api

from app.identity.local_schemas import CATALOG_EDITOR_PERMISSIONS

pytest_plugins = ("browser_support",)
pytestmark = pytest.mark.integration
set_fixture = set_api


@pytest.fixture
def browser_permissions():
    return sorted(CATALOG_EDITOR_PERMISSIONS)


async def interrupt(page, endpoint, *, lose_response=False):
    """Intercept exactly one request, only on the mounted test server."""
    url = page.url.split("/admin/")[0] + "/admin/api/v1/admin/" + endpoint
    fired = []

    async def fail(route):
        if lose_response:
            # Let the real server commit. Only the response fails to reach the editor.
            response = await route.fetch(max_redirects=0)
            fired.append(response.status)
            await route.abort("connectionreset")
        else:
            fired.append(503)
            await route.fulfill(status=503, json={})

    await page.route(url, fail, times=1)
    return fired


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("fault", ["sets", "preview", "apply", "lost-receipt"])
async def test_finish_csv_after_interruption(page, set_fixture, database_engine, seed, fault):
    rng = Random(seed)
    expected = await catalog(set_fixture[0], database_engine, rng, 26)
    rid = rng.choice(
        [
            k
            for k in expected
            if expected[k]["set_id"] == "north"
            and expected[k]["publication_state"] != "retired"
            and k != "outside-search"
        ]
    )
    title = f"'90s atlas {seed}"
    text = f"ID,Title\n{rid},{title}"
    print(f"{fault} on {rid}, seed={seed}")
    await search(page, 26)
    if fault == "sets":
        fired = await interrupt(page, "sets?limit=500&status=all")
    await page.get_by_role("link", name="Import CSV").click()
    source = page.get_by_label("CSV text")
    if fault == "sets":
        await expect(page.get_by_role("alert")).to_be_visible()
        assert fired == [503]
        await source.fill(text)
        await page.get_by_role("button", name="Retry loading Sets").click()
        await expect(source).to_have_value(text)
    await page.get_by_role("combobox", name="Set", exact=True).select_option("north")
    if fault != "sets":
        await source.fill(text)
    preview = page.get_by_role("button", name="Preview CSV")
    if fault == "preview":
        fired = await interrupt(page, "resources/csv/preview")
        await preview.click()
        await expect(page.get_by_role("alert")).to_be_visible()
        assert fired == [503]
        await expect(source).to_have_value(text)
        await verify(database_engine, expected)
    await preview.click()
    apply = page.get_by_role("button", name="Apply 1 ready row", exact=True)
    await expect(apply).to_be_enabled()
    saved = expected | {
        rid: dict(expected[rid], dct_title_s=title, lock_version=expected[rid]["lock_version"] + 1)
    }
    if fault in ("apply", "lost-receipt"):
        committed = fault == "lost-receipt"
        fired = await interrupt(page, "resources/csv/import", lose_response=committed)
        await apply.click()
        await expect(page.get_by_role("alert")).to_be_visible()
        assert fired == ([200] if committed else [503])
        await expect(source).to_have_value(text)
        await verify(database_engine, saved if committed else expected)
    await apply.click()
    await expect(page.get_by_role("heading", name="Import results")).to_be_visible()
    await verify(database_engine, saved)


@pytest.mark.parametrize("seed", SEEDS)
async def test_retry_resource_detail(page, set_fixture, database_engine, seed):
    rng = Random(seed)
    expected = await catalog(set_fixture[0], database_engine, rng, 26)
    rid = f"atlas-{rng.randrange(25):03}"
    title = expected[rid]["dct_title_s"]
    await search(page, 26)
    fired = await interrupt(page, f"resources/{rid}")
    await page.get_by_role("link", name=title, exact=True).click()
    await expect(page.get_by_role("alert")).to_be_visible()
    assert fired == [503]
    await expect(page.get_by_role("alert")).to_contain_text("Could not load this Resource")
    await page.get_by_role("button", name="Retry").click()
    await expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    await page.get_by_role("link", name="← Resources", exact=True).click()
    await expect(page.get_by_label("Search keywords or Resource ID")).to_have_value("atlas-")
    await verify(database_engine, expected)


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("fault", ["counts", "lost-receipt"])
async def test_finish_group_publication(page, set_fixture, database_engine, seed, fault):
    rng = Random(seed)
    size = rng.choice([26, 51, 198])
    expected = await catalog(set_fixture[0], database_engine, rng, size)
    await search(page, size)
    await page.get_by_role("button", name=f"Select all {size} matches").click()
    await expect(page.get_by_text(f"All {size} selected", exact=True)).to_be_visible()
    endpoint = "resources/selections/*/publication"
    menu = page.get_by_role("button", name="Actions", exact=True)
    if fault == "counts":
        fired = await interrupt(page, endpoint)
        await menu.click()
        await expect(page.get_by_role("alert")).to_be_visible()
        assert fired == [503]
        await menu.click()
    await menu.click()
    publish = page.get_by_role("button", name="Publish", exact=True)
    confirm = page.get_by_role("dialog").get_by_role("button", name="Publish")
    await expect(publish).to_be_enabled()
    for rid, row in expected.items():
        if rid != "outside-search" and row["publication_state"] in ("draft", "unpublished"):
            row["publication_state"] = row["b1g_publication_state_s"] = "published"
            row["lock_version"] += 1
    if fault == "lost-receipt":
        fired = await interrupt(page, endpoint, lose_response=True)
        await publish.click()
        await confirm.click()
        await expect(page.get_by_role("alert")).to_be_visible()
        assert fired == [200]
        await verify(database_engine, expected)
        await menu.click()
    await publish.click()
    await confirm.click()
    await expect(page.get_by_role("button", name="Dismiss message")).to_be_visible()
    await verify(database_engine, expected)
