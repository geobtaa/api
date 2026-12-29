"""Synthetic catalog and independent expected rows shared by browser and API journeys."""

from sqlalchemy import insert, select
from test_managing_sets import create

from app.resources.models import resources
from app.sources.models import sources


async def catalog(client, engine, rng, size, *, assigned_only=False):
    for name in ("north", "south"):
        await create(client, set_id=name, title=name.title())

    # Guarantee a mixed first page regardless of the seed. Titles sort by zero-padded ID.
    states = ["draft", "published", "unpublished", "retired"]
    owners = ["north", "south"] if assigned_only else ["north", "south", None]
    expected = {}
    async with engine.begin() as conn:
        creator = await conn.scalar(select(sources.c.created_by_actor_id))
        for i in range(size + 1):
            rid = f"atlas-{i:03}" if i < size else "outside-search"
            state = states[i] if i < len(states) else rng.choice(states)
            expected[rid] = dict(
                id=rid,
                set_id=owners[i] if i < len(owners) else rng.choice(owners),
                standalone_source_id=None,
                dct_title_s=f"Map {rid}",
                dct_description_sm=[f'County, "Café" {i}', "Line one\nLine two"],
                dct_subject_sm=["Roads", f"District {i}"],
                dct_language_sm=["eng"],
                dct_accessRights_s="Public",
                gbl_resourceClass_sm=["Maps"],
                gbl_mdVersion_s="Aardvark",
                gbl_suppressed_b=i % 5 == 0,
                b1g_code_s=f"code-{i}",
                publication_state=state,
                b1g_publication_state_s=state,
                lock_version=rng.randint(1, 9),
                created_by_actor_id=creator,
                deleted_at=None,
            )
            if assigned_only and i == size:
                expected[rid]["set_id"] = None
        await conn.execute(insert(resources), list(expected.values()))
    return expected


async def verify(engine, expected):
    # Check every record, including excluded, unselected and out-of-search controls.
    columns = [resources.c[key] for key in next(iter(expected.values()))]
    async with engine.connect() as conn:
        rows = (await conn.execute(select(*columns))).mappings().all()
    assert {r["id"] for r in rows} == expected.keys()
    for row in rows:
        assert dict(row) == expected[row["id"]], row["id"]
