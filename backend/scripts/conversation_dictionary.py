"""Preview or refresh the separate dictionary pilot. Run as a module from backend."""

import argparse
import asyncio
import os

from app.elasticsearch.client import es
from app.services.conversation.dictionary import MAX_FIELDS, passage, sync_fields, sync_plan
from app.services.conversation.provider import BILLION, EMBED, Provider, input_bound
from db.session import async_engine


async def main(apply: bool):
    try:
        new, stale, total = await sync_plan(MAX_FIELDS)
        # One framing allowance per entry is deliberately conservative for batched calls.
        bound = sum(input_bound({"input": passage(row)}) for row in new.values()) * EMBED / BILLION
        print(
            f"Eligible {total}, embed {len(new)}, remove {len(stale)}, upper estimate ${bound:.4f}",
            flush=True,
        )
        if apply:
            if os.getenv("CONVERSATION_DICTIONARY_ENABLED") != "true":
                raise SystemExit("Enable the dictionary pilot first.")
            provider = Provider(backfill=True)
            await sync_fields(new, stale, provider)
            print(provider.usage)
    finally:
        await es.close()
        await async_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args().apply))
