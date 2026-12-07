from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from app.auth.dev import DEV_PERSONAS, find_persona, issue_dev_token
from app.config import Settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class DevPersona(BaseModel):
    key: str
    name: str
    email: str
    roles: list[str]
    department: str


class AuthConfig(BaseModel):
    """What the SPA needs to sign in. Public: contains no secrets."""

    mode: Literal["entra", "dev"]
    tenant_id: str | None = None
    client_id: str | None = None
    api_scope: str | None = None
    dev_personas: list[DevPersona] = []


@router.get("/config")
async def auth_config(request: Request) -> AuthConfig:
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "dev":
        return AuthConfig(mode="dev", dev_personas=[DevPersona(**p) for p in DEV_PERSONAS])
    return AuthConfig(
        mode="entra",
        tenant_id=settings.entra_tenant_id,
        client_id=settings.entra_client_id,
        api_scope=settings.api_scope,
    )


class DevLoginRequest(BaseModel):
    persona: str


class DevLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/dev/login")
async def dev_login(body: DevLoginRequest, request: Request) -> DevLoginResponse:
    settings: Settings = request.app.state.settings
    if settings.auth_mode != "dev":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "dev sign-in is disabled")
    persona = find_persona(body.persona)
    if persona is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown persona")
    token = issue_dev_token(persona, settings.dev_auth_secret.get_secret_value())
    return DevLoginResponse(access_token=token)
