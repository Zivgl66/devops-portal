"""`python -m app.agent`: the agent container (see service.py).
`python -m app.agent --alive`: the liveness probe (exit 0 if the loop ran in the last 2 min)."""

import asyncio
import sys

from app.agent.service import alive, main

if __name__ == "__main__":
    if "--alive" in sys.argv:
        sys.exit(0 if alive() else 1)
    asyncio.run(main())
