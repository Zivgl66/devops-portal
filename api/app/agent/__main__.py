"""`python -m app.agent`: the agent container (see service.py).
`python -m app.agent --alive`: the liveness probe (exit 0 if the loop ran in the last 2 min).
The probe imports nothing heavy, so it answers in well under a second."""

import os
import sys
import time

HEARTBEAT = "/tmp/agent-heartbeat"  # touched by service.agent_loop after each pass


def alive(max_age: float = 120) -> bool:
    try:
        return time.time() - os.path.getmtime(HEARTBEAT) < max_age
    except OSError:
        return False


if __name__ == "__main__":
    if "--alive" in sys.argv:
        sys.exit(0 if alive() else 1)

    import asyncio

    from app.agent.service import main

    asyncio.run(main())
