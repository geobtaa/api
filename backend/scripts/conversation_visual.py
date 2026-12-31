"""Index local map previews or caption a small opt-in sample."""

import argparse
import asyncio

from app.services.conversation.visual import build


async def captions(args, limit):
    from app.elasticsearch.client import es
    from app.services.conversation.provider import Provider
    from app.services.conversation.visual_descriptions import describe
    from db.session import async_engine

    provider = Provider(backfill=True)
    try:
        await describe(provider, limit, apply=args.apply, selected=args.resource_id)
    finally:
        print(provider.usage)
        await es.close()
        await async_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="Write changes and permit paid calls in caption mode"
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--caption", action="store_true", help="Send public map previews to OpenAI for descriptions"
    )
    parser.add_argument(
        "--resource-id", action="append", help="Limit caption sample to specific public map IDs"
    )
    args = parser.parse_args()
    maximum = 64 if args.caption else 50000
    limit = args.limit if args.limit is not None else (20 if args.caption else 500)
    if not 1 <= limit <= maximum:
        parser.error(f"Limit must be between 1 and {maximum}")
    if args.resource_id and not args.caption:
        parser.error("Resource IDs only apply to caption mode")
    if args.caption:
        asyncio.run(captions(args, limit))
    else:
        build(limit, args.apply)
