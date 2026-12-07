from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from app.auth.deps import SessionDep

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("")
async def live() -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(session: SessionDep) -> dict[str, str]:
    """Readiness: the database answers."""
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return {"status": "ready"}
