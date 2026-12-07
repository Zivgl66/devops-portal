"""Wait until the database schema is at the latest migration, without migrating anything.

The worker's init container runs this, so on a first install the worker doesn't start (and
crash-loop) before the api's init container has created the tables.

    python -m scripts.wait_for_schema --timeout 600

Exit 0 when `alembic current` equals `alembic heads`; exit 1 on timeout. Read-only: it only
reads the alembic_version table (a missing table means "not migrated yet").
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.db import connect_args

API_DIR = Path(__file__).resolve().parents[1]


def heads() -> set[str]:
    return set(ScriptDirectory.from_config(Config(str(API_DIR / "alembic.ini"))).get_heads())


async def current(url: str, args: dict) -> set[str]:
    engine = create_async_engine(url, connect_args=args)
    try:
        async with engine.connect() as conn:
            return set(
                await conn.run_sync(lambda c: MigrationContext.configure(c).get_current_heads())
            )
    finally:
        await engine.dispose()


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--timeout", type=float, default=600, help="seconds to wait")
    parser.add_argument("--interval", type=float, default=3, help="seconds between checks")
    opts = parser.parse_args()

    settings = get_settings()
    want = heads()
    deadline = time.monotonic() + opts.timeout
    last = ""
    while True:
        try:
            have = await current(settings.sqlalchemy_url(direct=True), connect_args(settings))
            state = f"at {sorted(have) or 'nothing'}, want {sorted(want)}"
            if have == want:
                print(f"schema is current ({sorted(have)})", flush=True)
                return 0
        except Exception as exc:  # database not reachable yet, auth not ready, ...
            state = f"database not ready: {type(exc).__name__}: {exc}"[:300]
        if state != last:
            print(f"waiting for migrations: {state}", flush=True)
            last = state
        if time.monotonic() >= deadline:
            print(f"gave up after {opts.timeout:.0f}s: {state}", file=sys.stderr, flush=True)
            return 1
        await asyncio.sleep(opts.interval)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
