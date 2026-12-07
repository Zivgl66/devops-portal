"""Validation of Microsoft Entra ID access tokens issued for this API."""

from typing import Any, Protocol

import jwt

from app.auth.principal import AuthError

REQUIRED_SCOPE = "access_as_user"


class SigningKeySource(Protocol):
    def get_signing_key_from_jwt(self, token: str) -> Any: ...


class EntraVerifier:
    """Checks signature (tenant JWKS), audience, issuer, tenant and delegated scope.

    Accepts v2 tokens (aud = client id) and v1 tokens (aud = api://client-id) so a manifest
    still on token version 1 doesn't lock everyone out; docs/entra-setup.md sets version 2.
    `verify` is blocking (it may fetch the JWKS), so call it via asyncio.to_thread.
    """

    def __init__(
        self, tenant_id: str, client_id: str, key_source: SigningKeySource | None = None
    ) -> None:
        self.tenant_id = tenant_id
        self.audiences = [client_id, f"api://{client_id}"]
        self.issuers = {
            f"https://login.microsoftonline.com/{tenant_id}/v2.0",
            f"https://sts.windows.net/{tenant_id}/",
        }
        self.key_source: SigningKeySource = key_source or jwt.PyJWKClient(
            f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
            cache_keys=True,
            lifespan=3600,
        )

    def verify(self, token: str) -> dict[str, Any]:
        try:
            signing_key = self.key_source.get_signing_key_from_jwt(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self.audiences,
                options={"require": ["exp", "iat", "iss", "aud", "oid", "tid"]},
                leeway=60,
            )
        except jwt.PyJWTError as exc:
            raise AuthError(f"invalid token: {exc}") from exc

        if claims["iss"] not in self.issuers:
            raise AuthError("token issuer is not this tenant")
        if claims["tid"] != self.tenant_id:
            raise AuthError("token is from another tenant")
        scopes = str(claims.get("scp", "")).split()
        if REQUIRED_SCOPE not in scopes:
            raise AuthError(f"token lacks the {REQUIRED_SCOPE} scope")
        return claims
