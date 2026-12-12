"""Offline-operator maintenance: preview FACTORY limits, update only on --execute."""

import argparse
import asyncio
import json
import os

from dotenv import load_dotenv

from orchestrator.nats_client import connect
from orchestrator.stream_config import migrate_limits


async def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--execute", action="store_true", help="Stop all writers before applying"
    )
    parser.add_argument(
        "--nats-url", default=os.getenv("NATS_URL", "nats://127.0.0.1:4222")
    )
    args = parser.parse_args()
    nc = await connect(args.nats_url)
    try:
        print(
            json.dumps(
                {
                    "execute": args.execute,
                    "old_and_new": await migrate_limits(
                        nc.jetstream(), execute=args.execute
                    ),
                },
                indent=2,
            )
        )
    finally:
        await nc.close()


if __name__ == "__main__":
    asyncio.run(main())
