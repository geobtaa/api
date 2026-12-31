"""Inventory by default. Only --apply writes local evidence, never calls a paid model."""

import argparse
import asyncio
import os
import time

from app.services.conversation import enrichment


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    started = time.monotonic()
    try:
        data, counts = await enrichment.inventory()
        print(dict(counts, remote_cost_usd=0))
        if args.apply:
            if os.getenv("CONVERSATION_RESEARCH_ENABLED") != "true" or len(data) != 2500:
                raise RuntimeError("Expected enabled research pilot and complete sample")
            print(await enrichment.build(data, args.force))
        print("seconds", round(time.monotonic() - started))
    finally:
        await enrichment.es.close()


if __name__ == "__main__":
    asyncio.run(main())
