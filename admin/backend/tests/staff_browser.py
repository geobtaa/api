"""Replayable staff journeys. Run with make -C admin e2e GEOMG_SEEDS=614,615."""

import csv
import json
import os
from random import Random
from urllib.parse import urlencode, urljoin

import pytest
from playwright.async_api import expect
from staff_catalog import catalog, verify
from test_managing_sets import api as set_api

from app.identity.local_schemas import CATALOG_EDITOR_PERMISSIONS
from app.resources.csv_schema import validate_export
from app.resources.profile import EDITABLE, PROFILE, SECTIONS

pytest_plugins = ("browser_support",)
pytestmark = pytest.mark.integration
set_fixture = set_api
SEEDS = [int(value) for value in os.environ.get("GEOMG_SEEDS", "614").split(",")]
ACTIONS = {"published": "Publish", "unpublished": "Unpublish", "draft": "Set as Draft"}
MANAGER = ["identity:manage", "resources:import", "resources:associate", "resources:bulk-update"]


async def search(page, size):
    await page.get_by_role("link", name="Resources", exact=True).click()
    await page.get_by_label("Search keywords or Resource ID").fill("atlas-")
    await page.get_by_role("button", name="Search", exact=True).click()
    nav = page.get_by_role("navigation", name="Resource pagination top")
    await expect(nav).to_contain_text(f"1–25 of {size}")


async def export_selected(page, ids, expected):
    async with page.expect_download() as download:
        await page.get_by_role("link", name="Export selected CSV", exact=True).click()
    path = await (await download.value).path()
    with path.open(encoding="utf-8-sig", newline="") as file:
        assert validate_export(file) == len(ids)
        file.seek(0)
        rows = list(csv.DictReader(file))
    for row in rows:
        record = expected[row["ID"]]
        assert row["Title"] == record["dct_title_s"]
        assert row["Code"] == record["b1g_code_s"]
        assert row["Set ID"] == (record["set_id"] or "")
        assert "lock_version" not in row
        assert row["Publication State"] == record["publication_state"]
        assert row["Subject"] == "|".join(record["dct_subject_sm"])
    assert sorted(r["ID"] for r in rows) == sorted(ids)
    return {r["ID"]: r for r in rows}


async def export_matches(page, ids, expected):
    if len(ids) > 25:
        await page.get_by_role("button", name=f"Select all {len(ids)} matches").click()
    else:
        await page.get_by_role("checkbox", name="Select all Resources on this page").check()
    await page.get_by_role("button", name="Actions", exact=True).click()
    rows = await export_selected(page, ids, expected)
    await page.get_by_role("button", name="Clear selection").click()
    return rows


async def publish(page, rng, scope, ids, expected):
    if scope == "all":
        await page.get_by_role("button", name=f"Select all {len(ids)} matches").click()
        await expect(page.get_by_text(f"All {len(ids)} selected", exact=True)).to_be_visible()
    elif scope == "page":
        await page.get_by_role("checkbox", name="Select all Resources on this page").check()
    else:
        await page.get_by_role("checkbox", name=f"Select {ids[0]}", exact=True).check()

    eligible = [rid for rid in ids if expected[rid]["publication_state"] != "retired"]
    target = rng.choice([s for s in ACTIONS if s != expected[eligible[0]]["publication_state"]])
    changed = [rid for rid in eligible if expected[rid]["publication_state"] != target]
    print(f"{scope}: {len(ids)} selected, {len(changed)} → {target}, first {changed[0]}")
    menu = page.get_by_role("button", name="Actions", exact=True)
    await menu.click()
    if excluded := len(ids) - len(eligible):
        await expect(page.get_by_text(f"{excluded} retired", exact=True)).to_be_visible()
        await expect(
            page.get_by_text("Use Restore to Draft for retired Resources.", exact=False)
        ).to_be_visible()
    await export_selected(page, ids, expected)
    await menu.click()
    await page.get_by_role("button", name=ACTIONS[target], exact=True).click()
    if scope != "one":
        dialog = page.get_by_role("dialog")
        if scope == "all":
            await expect(dialog).to_contain_text(f"All {len(ids)} matches across all pages")
            await expect(dialog.get_by_role("button", name="Cancel")).to_be_focused()
            await page.keyboard.press("Escape")
            await expect(menu).to_be_focused()
            await menu.click()
            await page.get_by_role("button", name=ACTIONS[target], exact=True).click()
        count = f"{len(changed)} Resource" + ("s" if len(changed) != 1 else "")
        action = f"Move {count} to draft" if target == "draft" else f"{ACTIONS[target]} {count}"
        await dialog.get_by_role("button", name=action, exact=True).click()
    # Single saves wait up to 12s for a projector. The isolated schema has no worker.
    await expect(page.get_by_role("button", name="Dismiss message")).to_be_visible(timeout=20000)
    await expect(page.get_by_role("button", name="Clear selection")).to_be_hidden()
    for rid in changed:
        expected[rid]["publication_state"] = target
        expected[rid]["b1g_publication_state_s"] = target
        expected[rid]["lock_version"] += 1
    item = page.get_by_role("listitem").filter(
        has=page.get_by_role("checkbox", name=f"Select {changed[0]}", exact=True)
    )
    await expect(item.get_by_text(target.title(), exact=True)).to_be_visible()
    await page.reload()
    await expect(item.get_by_text(target.title(), exact=True)).to_be_visible()


async def preview(page, path, row):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=row.keys())
        writer.writeheader()
        writer.writerow(row)
    await page.get_by_role("link", name="Import CSV").click()
    await page.get_by_label("CSV file").set_input_files(path)
    await page.get_by_role("button", name="Preview CSV").click()
    return page.get_by_role("region", name="CSV outcomes").get_by_role("status")


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_source_filtered_export_and_published_updates(page, set_fixture, database_engine):
    """GEOMG #103, #107 and #114. Follow both paths from a 25-row page to 112 matches."""
    expected = await catalog(set_fixture[0], database_engine, Random(103), 112, assigned_only=True)
    ids = sorted(rid for rid in expected if rid != "outside-search")
    await page.get_by_role("link", name="Resources", exact=True).click()
    filters = urlencode({"filters": json.dumps({"source": ["parent"]})})
    await page.goto(urljoin(page.url, "?" + filters))
    await expect(page.get_by_role("navigation", name="Resource pagination top")).to_contain_text(
        "1–25 of 112"
    )
    for page_first in (False, True):
        if page_first:
            await page.get_by_role("checkbox", name="Select all Resources on this page").check()
        await page.get_by_role("button", name="Select all 112 matches").click()
        await expect(page.get_by_text("All 112 selected", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Actions", exact=True).click()
        await export_selected(page, ids, expected)
        await page.get_by_role("button", name="Clear selection").click()

    published = [rid for rid in ids if expected[rid]["publication_state"] == "published"]
    lines = ["ID,Title,Provider,License,B1G Language"]
    for rid in (published[0], published[-1]):
        row = expected[rid]
        title = f"Revised {rid}"
        lines.append(f"{rid},{title},,,")
        row["dct_title_s"] = title
        row["lock_version"] += 1
    await page.get_by_role("link", name="Import CSV").click()
    await page.get_by_label("CSV text").fill("\n".join(lines))
    await page.get_by_role("button", name="Preview CSV").click()
    await page.get_by_role("button", name="Apply 2 ready rows").click()
    await expect(page.get_by_role("heading", name="Import results")).to_be_visible()
    await verify(database_engine, expected)


@pytest.mark.parametrize("browser_permissions", [pytest.param(MANAGER, id="manager")])
@pytest.mark.parametrize("seed", SEEDS)
async def test_staff_round_trip(page, set_fixture, database_engine, tmp_path, seed):
    rng = Random(seed)
    size = 198 if seed == 614 else rng.choice([26, 49, 50, 51, 198])
    print(f"Replay: make -C admin e2e GEOMG_SEEDS={seed} ({size} matches)")
    expected = await catalog(set_fixture[0], database_engine, rng, size)
    ids = sorted(rid for rid in expected if rid.startswith("atlas-"))
    await search(page, size)
    assigned = [
        rid
        for rid in ids[:25]
        if expected[rid]["set_id"] and expected[rid]["publication_state"] != "retired"
    ]
    selections = {"one": [rng.choice(assigned)], "page": ids[:25], "all": ids}
    for scope in rng.sample(list(selections), len(selections)):
        await publish(page, rng, scope, selections[scope], expected)
        await verify(database_engine, expected)

    # A targeted upload needs only the ID and the intended changes.
    rid = selections["one"][0]
    destination = "north" if expected[rid]["set_id"] == "south" else "south"
    edits = {"Title": f"Revised, Québec {rid}", "Set ID": destination}
    fresh = await export_matches(page, ids, expected)
    status = await preview(page, tmp_path / "changes.csv", {"ID": rid, **edits})
    await expect(status).to_have_text("1 records ready. update 1")
    await page.get_by_role("button", name="Apply 1 ready row and move 1 Resource").click()
    await expect(status).to_have_text("1 records applied. updated 1")
    expected[rid].update(set_id=destination, dct_title_s=edits["Title"])
    expected[rid]["lock_version"] += 1
    await verify(database_engine, expected)
    await search(page, size)
    saved = await export_matches(page, ids, expected)
    fresh[rid].update(edits)
    assert saved == fresh


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_restore_one_then_restore_only_retired_across_pages(
    page, set_fixture, database_engine
):
    expected = await catalog(set_fixture[0], database_engine, Random(1), 51)
    await search(page, 51)
    await page.get_by_role("link", name="Map atlas-003", exact=True).click()
    restore = page.get_by_role("button", name="Restore to Draft", exact=True)
    await restore.click()
    dialog = page.get_by_role("dialog")
    await expect(dialog).to_contain_text("atlas-003")
    await dialog.get_by_role("button", name="Cancel").click()
    await expect(restore).to_be_focused()
    await verify(database_engine, expected)
    await restore.click()
    await dialog.get_by_role("button", name="Restore 1 Resource to Draft").click()
    await expect(page.get_by_role("combobox", name="Publication state")).to_have_value(
        "draft", timeout=20000
    )
    expected["atlas-003"].update(publication_state="draft", b1g_publication_state_s="draft")
    expected["atlas-003"]["lock_version"] += 1
    await verify(database_engine, expected)

    await page.get_by_role("link", name="← Resources", exact=True).click()
    await page.get_by_role("button", name="Select all 51 matches").click()
    await page.get_by_role("button", name="Actions", exact=True).click()
    await restore.click()
    await expect(dialog).to_contain_text("All 51 matches across all pages")
    changed = [
        row
        for rid, row in expected.items()
        if rid.startswith("atlas-") and row["publication_state"] == "retired"
    ]
    await dialog.get_by_role("button", name=f"Restore {len(changed)} Resources to Draft").click()
    await expect(page.get_by_role("button", name="Dismiss message")).to_be_visible()
    for row in changed:
        row.update(publication_state="draft", b1g_publication_state_s="draft")
        row["lock_version"] += 1
    await verify(database_engine, expected)


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_catalog_editor_can_publish_move_and_import(
    page, set_fixture, database_engine, tmp_path
):
    expected = await catalog(set_fixture[0], database_engine, Random(1), 26)
    await search(page, 26)
    await publish(page, Random(1), "one", ["atlas-000"], expected)
    ids = [rid for rid in expected if rid.startswith("atlas-")]
    await publish(page, Random(2), "all", ids, expected)
    await verify(database_engine, expected)
    changes = {"ID": "atlas-000", "Code": "001-A", "Title": "'90s street map", "Set ID": "south"}
    status = await preview(page, tmp_path / "edited.csv", changes | {"CSV Encoding": "geomg-v1"})
    await expect(status).to_have_text("1 records ready. update 1")
    await page.get_by_role("button", name="Apply 1 ready row and move 1 Resource").click()
    await expect(status).to_have_text("1 records applied. updated 1")
    expected["atlas-000"].update(set_id="south", b1g_code_s="001-A", dct_title_s=changes["Title"])
    expected["atlas-000"]["lock_version"] += 1
    await verify(database_engine, expected)


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_set_move_skips_record_changed_in_another_tab(page, set_fixture, database_engine):
    expected = await catalog(set_fixture[0], database_engine, Random(618), 26)
    await search(page, 26)
    other = await page.context.new_page()
    await other.goto(page.url)
    await other.get_by_role("link", name="Map atlas-000", exact=True).click()
    await page.get_by_role("button", name="Select all 26 matches").click()
    await page.get_by_role("button", name="Actions", exact=True).click()
    await page.get_by_role("button", name="Change Set").click()
    dialog = page.get_by_role("dialog", name="Change Set for 26 Resources")
    destination = dialog.get_by_role("button", name="South (south)")
    await expect(destination).to_be_enabled()

    # Clear one assignment after the snapshot. The batch must preserve this newer edit.
    await other.get_by_role("button", name="Remove from Set", exact=True).click()
    await expect(other.get_by_text("None (standalone)", exact=True)).to_be_visible()
    expected["atlas-000"]["set_id"] = None
    expected["atlas-000"]["standalone_source_id"] = "parent"
    expected["atlas-000"]["lock_version"] += 1
    await verify(database_engine, expected)
    await other.close()

    await destination.click()
    await expect(
        page.get_by_text(
            "atlas-000 (Changed since the selection was saved. Select this Resource again.)",
            exact=False,
        )
    ).to_be_visible()
    report = page.get_by_role("link", name="Download all excluded Resources and next steps (CSV)")
    await expect(report).to_be_visible()
    async with page.expect_download() as download:
        await report.click()
    path = await (await download.value).path()
    assert "atlas-000" in path.read_text()
    moved = 0
    for rid, row in expected.items():
        if rid not in {"atlas-000", "outside-search"} and row["set_id"] != "south":
            row["set_id"] = "south"
            row["lock_version"] += 1
            moved += 1
    await expect(
        page.get_by_text(f"Moved {moved} Resources to South.", exact=False)
    ).to_be_visible()
    await verify(database_engine, expected)


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_schema_guide_preserves_unsaved_metadata(
    page, admin_url, set_fixture, database_engine
):
    expected = await catalog(set_fixture[0], database_engine, Random(625), 4)
    await page.get_by_role("link", name="Schema", exact=True).click()
    await expect(page.get_by_role("heading", name="Resource schema")).to_be_visible()
    await expect(page.get_by_role("status")).to_have_text("63 of 63 attributes")
    await page.get_by_role("combobox", name="Show", exact=True).select_option(
        label="Required to publish"
    )
    await expect(page.get_by_role("status")).to_have_text("2 of 63 attributes")
    await page.goto(f"{admin_url}/resources/atlas-000")
    title = page.get_by_label("Title", exact=True)
    await title.fill("Unsaved map title")
    await page.get_by_role("tab", name="Spatial", exact=True).click()
    async with page.expect_popup() as popup:
        await page.get_by_role("link", name="Spatial field guide").click()
    guide = await popup.value
    await expect(guide.get_by_role("combobox", name="Section", exact=True)).to_have_value("Spatial")
    await guide.get_by_label("Search attributes").fill("dcat_bbox")
    await expect(guide.get_by_role("status")).to_have_text("1 of 63 attributes")
    await guide.locator("summary").click()
    await expect(guide.get_by_text("-97,43,-89,49", exact=True)).to_be_visible()
    await guide.set_viewport_size({"width": 375, "height": 812})
    assert await guide.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    await guide.close()
    await page.get_by_role("tab", name="Description", exact=True).click()
    await expect(title).to_have_value("Unsaved map title")
    await verify(database_engine, expected)


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_two_tabs_can_save_ordinary_resource_edits(
    page, admin_url, set_fixture, database_engine
):
    expected = await catalog(set_fixture[0], database_engine, Random(625), 4)
    other = await page.context.new_page()
    for tab in (page, other):
        await tab.goto(f"{admin_url}/resources/atlas-000")
        await expect(tab.get_by_label("Title", exact=True)).to_have_value("Map atlas-000")
    await page.get_by_label("Title", exact=True).fill("First title")
    await page.get_by_label("Description 1", exact=True).fill("First description")
    await other.get_by_label("Title", exact=True).fill("Second title")
    for tab in (page, other):
        async with tab.expect_request(lambda request: request.method == "PATCH") as sent:
            await tab.get_by_role("button", name="Save changes", exact=True).click()
        assert "lock_version" not in (await sent.value).post_data_json
        await expect(tab.get_by_text("Changes saved.", exact=True)).to_be_visible()
    await page.reload()
    await expect(page.get_by_label("Title", exact=True)).to_have_value("Second title")
    await expect(page.get_by_label("Description 1", exact=True)).to_have_value("First description")
    row = expected["atlas-000"]
    row["dct_title_s"] = "Second title"
    row["dct_description_sm"][0] = "First description"
    row["lock_version"] += 2
    await verify(database_engine, expected)


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_profile_form_recovers_from_invalid_coordinates_across_sections(page, admin_url):
    await page.goto(f"{admin_url}/resources/new")
    await page.get_by_role("button", name="Create draft", exact=True).click()
    await expect(page.get_by_role("heading", name="Untitled", exact=True)).to_be_visible()
    await expect(page.get_by_label("Title", exact=True)).to_have_value("")
    save = page.get_by_role("button", name="Save changes", exact=True)

    async def visit(section):
        await page.get_by_role("tab", name=section, exact=True).click()
        await expect(save).to_be_visible()
        return {
            name: field["example"]
            for name, field in PROFILE.items()
            if name in EDITABLE and field["section"] == section
        }

    for section in SECTIONS:
        for name, example in (await visit(section)).items():
            control = page.locator("#resource-field-" + name)
            if await control.evaluate("element => element.tagName") == "BUTTON":
                await control.click()
            if await control.evaluate("element => element.tagName") == "SELECT":
                await control.select_option(example)
            else:
                await control.fill("invalid" if name == "dcat_bbox" else example)

    # A save in Distributions should focus the invalid Spatial field and keep all edits.
    await save.click()
    box = page.locator("#resource-field-dcat_bbox")
    await expect(box).to_be_focused()
    await box.fill(PROFILE["dcat_bbox"]["example"])
    await save.click()
    await expect(page.get_by_text("Changes saved.", exact=True)).to_be_visible()
    await page.reload()
    for section in SECTIONS:
        for name, example in (await visit(section)).items():
            await expect(page.locator("#resource-field-" + name)).to_have_value(example)

    # Erase values directly in the inputs, without using the separate Clear buttons.
    erased = {
        "Description": ["dct_title_s"],
        "Spatial": ["dcat_bbox"],
        "Lifecycle": ["b1g_dateAccessioned_dt", "b1g_dateRetired_dt"],
    }
    for section, names in erased.items():
        await visit(section)
        for name in names:
            await page.locator("#resource-field-" + name).fill("")
    await save.click()
    await expect(page.get_by_text("Changes saved.", exact=True)).to_be_visible()
    await page.reload()
    for section, names in erased.items():
        await visit(section)
        for name in names:
            await expect(page.locator("#resource-field-" + name)).to_have_value("")


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_nested_link_errors_focus_the_invalid_row_after_switching_sections(page, admin_url):
    await page.goto(f"{admin_url}/resources/new")
    await page.get_by_role("button", name="Create draft", exact=True).click()
    await page.get_by_label("Title", exact=True).fill("Unfinished links")
    await page.get_by_role("tab", name="Distributions", exact=True).click()
    await page.get_by_role("button", name="Add Distribution").click()
    await page.get_by_label("URL 1", exact=True).fill("https://example.org/map")

    async def correct_link(label):
        field = page.get_by_label(label, exact=True)
        await field.fill("ftp://example.org/download")
        await page.get_by_role("tab", name="Description", exact=True).click()
        await expect(page.get_by_label("Title", exact=True)).to_have_value("Unfinished links")
        await page.get_by_role("button", name="Save changes", exact=True).click()
        await expect(page.get_by_role("heading", name="Changes need attention")).to_be_visible()
        await expect(field).to_be_focused()
        await expect(field).to_have_value("ftp://example.org/download")
        await field.fill("https://example.org/download")

    await page.get_by_role("button", name="Add Distribution").click()
    await correct_link("URL 2")
    await page.get_by_role("button", name="Add Access Link").click()
    await page.get_by_label("Institution code 1").fill("umn")
    await correct_link("Access URL 1")
    await page.get_by_role("button", name="Save changes", exact=True).click()
    await expect(page.get_by_text("Changes saved.", exact=True)).to_be_visible()


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_access_links_csv_round_trip_keeps_distributions(page, admin_url):
    await page.goto(f"{admin_url}/resources/new")
    await page.get_by_role("button", name="Create draft", exact=True).click()
    tab = page.get_by_role("tab", name="Distributions", exact=True)
    await tab.click()
    await page.get_by_role("button", name="Add Distribution").click()
    await page.get_by_label("URL 1", exact=True).fill("https://example.org/map")
    url = "https://example.org/access?ids=1,2"
    await page.get_by_role("button", name="Add Access Link").click()
    await page.get_by_label("Institution code 1").fill("umn")
    await page.get_by_label("Access URL 1").fill(url)
    async with page.expect_download() as download:
        await page.get_by_role("link", name="Export Access Links CSV").click()
    path = await (await download.value).path()
    await page.get_by_role("button", name="Remove link", exact=True).click()
    await page.get_by_label("Replace links from CSV").set_input_files(path)
    await expect(page.get_by_label("Access URL 1")).to_have_value(url)
    await page.get_by_role("button", name="Save changes", exact=True).click()
    await expect(page.get_by_text("Changes saved.", exact=True)).to_be_visible()
    await page.reload()
    await tab.click()
    await expect(page.get_by_label("Institution code 1")).to_have_value("umn")
    await expect(page.get_by_label("Access URL 1")).to_have_value(url)
    await expect(page.get_by_label("URL 1", exact=True)).to_have_value("https://example.org/map")


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_advanced_search_bulk_edit_and_exports(page, set_fixture, database_engine):
    expected = await catalog(set_fixture[0], database_engine, Random(623), 50)
    ids = sorted(
        rid
        for rid, row in expected.items()
        if rid.startswith("atlas-") and row["publication_state"] != "retired"
    )
    assert len(ids) > 25
    await page.get_by_role("link", name="Resources", exact=True).click()
    await page.get_by_label("Search keywords or Resource ID").fill("Café")
    await page.get_by_role("button", name="Advanced Search").click()
    builder = page.get_by_role("region", name="Advanced Search Builder")
    field = builder.get_by_role("combobox", name="Field", exact=True)
    await field.select_option("id")
    await builder.get_by_label("Value").fill("atlas-")
    await builder.get_by_role("button", name="Add Condition").click()
    await field.last.select_option("publication")
    await builder.get_by_label("Operator").last.select_option("NOT")
    await builder.get_by_role("combobox", name="Value").click()
    await page.get_by_role("listbox").get_by_role("option", name="retired").click()
    await builder.get_by_role("button", name="Apply").click()
    nav = page.get_by_role("navigation", name="Resource pagination top")
    await expect(nav).to_contain_text(f"1–25 of {len(ids)}")
    await nav.get_by_role("button", name="Next").click()
    await expect(nav).to_contain_text(f"26–{len(ids)} of {len(ids)}")
    await page.get_by_role("button", name=f"Select all {len(ids)} matches").click()
    await expect(page.get_by_text(f"All {len(ids)} selected", exact=True)).to_be_visible()
    await page.get_by_role("button", name="Actions", exact=True).click()
    await export_selected(page, ids, expected)
    await nav.get_by_role("button", name="Previous").click()
    await expect(nav).to_contain_text(f"1–25 of {len(ids)}")
    await expect(page.get_by_role("checkbox", name=f"Select {ids[0]}")).to_be_checked()
    menu = page.get_by_role("button", name="Actions", exact=True)
    await menu.click()
    await export_selected(page, ids, expected)
    await menu.click()
    await page.get_by_role("button", name="Edit metadata").click()
    await page.get_by_label("Add a field").select_option("b1g_code_s")
    await page.get_by_label("New code").fill("Reviewed")
    await page.get_by_role("button", name="Preview changes").click()
    await page.get_by_role("button", name=f"Confirm changes to {len(ids)} Resources").click()
    await expect(page.get_by_role("button", name="Preview revert")).to_be_visible()
    for rid in ids:
        expected[rid]["b1g_code_s"] = "Reviewed"
        expected[rid]["lock_version"] += 1
    await verify(database_engine, expected)


@pytest.mark.parametrize(
    "browser_permissions", [pytest.param(sorted(CATALOG_EDITOR_PERMISSIONS), id="editor")]
)
async def test_resource_search_shortcuts(page, set_fixture, database_engine):
    from datetime import datetime

    from sqlalchemy import update

    from app.resources.models import resources

    expected = await catalog(set_fixture[0], database_engine, Random(623), 30)
    async with database_engine.begin() as conn:
        await conn.execute(
            update(resources).values(
                import_id="batch-1", b1g_dateAccessioned_dt=datetime(2026, 9, 1, 23, 59)
            )
        )
        await conn.execute(
            update(resources).where(resources.c.id == "outside-search").values(import_id="batch-10")
        )
    await page.get_by_role("link", name="Resources", exact=True).click()
    await page.set_viewport_size({"width": 390, "height": 844})
    await page.get_by_role("button", name="Import ID", exact=True).click()
    suggestions = page.get_by_role("listbox")
    await expect(page.get_by_placeholder("Find an import ID or choose a batch")).to_be_focused()
    await expect(suggestions).to_contain_text("batch-10")
    await page.set_viewport_size({"width": 1280, "height": 860})
    await suggestions.get_by_role("option", name="batch-1 30", exact=True).click()
    await page.get_by_role("button", name="Apply", exact=True).click()
    await expect(page.get_by_role("button", name="Select all 30 matches")).to_be_visible()
    await page.get_by_role("button", name="Code", exact=True).click()
    await page.get_by_label("Sort suggestions").select_option("alpha_asc")
    await page.get_by_role("button", name="Next values").click()
    await expect(suggestions).to_contain_text("code-9")
    await page.get_by_placeholder("Find or choose a code").fill("code-1")
    await expect(suggestions).to_contain_text("code-10")
    await suggestions.get_by_role("option", name="code-1 1", exact=True).click()
    await page.get_by_role("button", name="Apply", exact=True).click()
    await expect(page.get_by_text("1 Resource", exact=True)).to_be_visible()
    await export_matches(page, ["atlas-001"], expected)
    await page.get_by_role("button", name="Clear all").click()
    await page.get_by_role("button", name="Date Range", exact=True).click()
    await expect(page.get_by_label("From", exact=True)).to_be_focused()
    await page.get_by_label("From", exact=True).fill("2026-09-01")
    await page.get_by_label("Through", exact=True).fill("2026-09-01")
    await page.get_by_role("button", name="Publication Status", exact=True).click()
    published = [rid for rid, row in expected.items() if row["publication_state"] == "published"]
    await suggestions.get_by_role("option", name=f"published {len(published)}", exact=True).click()
    await page.get_by_role("button", name="Apply", exact=True).click()
    await expect(page.get_by_text(f"{len(published)} Resources", exact=True)).to_be_visible()
    await export_matches(page, published, expected)
