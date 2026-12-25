"""A tool server that only lets in who has signed in, together with the service where people do that."""

import secrets
import time

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, AuthorizationCode, RefreshToken, construct_redirect_uri
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken


class Desk:
    """The service. It agrees to everything at once, in the name of `person`."""

    def __init__(self) -> None:
        self.person = "Ada"
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.codes: dict[str, tuple[AuthorizationCode, str]] = {}
        self.access: dict[str, AccessToken] = {}
        self.refresh: dict[str, RefreshToken] = {}
        self.renewed = 0

    async def get_client(self, client_id):
        return self.clients.get(client_id)

    async def register_client(self, client_info):
        self.clients[client_info.client_id] = client_info

    async def authorize(self, client, params):
        code = AuthorizationCode(
            code=secrets.token_hex(8),
            client_id=client.client_id,
            scopes=params.scopes or [],
            expires_at=time.time() + 60,
            subject=self.person,
            **params.model_dump(
                include={"code_challenge", "redirect_uri", "redirect_uri_provided_explicitly", "resource"}
            ),
        )
        self.codes[code.code] = code
        return construct_redirect_uri(str(params.redirect_uri), code=code.code, state=params.state)

    async def load_authorization_code(self, client, authorization_code):
        return self.codes.get(authorization_code)

    async def exchange_authorization_code(self, client, authorization_code):
        del self.codes[authorization_code.code]
        return self._tokens(client, authorization_code)

    async def load_refresh_token(self, client, refresh_token):
        return self.refresh.get(refresh_token)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        del self.refresh[refresh_token.token]
        self.renewed += 1
        return self._tokens(client, refresh_token)

    async def load_access_token(self, token):
        return self.access.get(token)

    async def revoke_token(self, token):
        self.access.clear()
        self.refresh.clear()

    def _tokens(self, client, grant) -> OAuthToken:
        access, refresh = f"access-{secrets.token_hex(8)}", f"refresh-{secrets.token_hex(8)}"
        about = {"client_id": client.client_id, **grant.model_dump(include={"scopes", "subject", "resource"})}
        self.access[access] = AccessToken(token=access, **about)
        self.refresh[refresh] = RefreshToken(token=refresh, **about)
        return OAuthToken(access_token=access, refresh_token=refresh, expires_in=3600)


def build(address: str, desk: Desk, takes_new_apps: bool = True) -> MCPServer:
    """The tool server at this address. Without `takes_new_apps` an app has to be known to the service before."""
    auth = AuthSettings(
        issuer_url=address,
        resource_server_url=f"{address}/mcp",
        validate_token_resource=True,
        client_registration_options=ClientRegistrationOptions(enabled=takes_new_apps),
        revocation_options=RevocationOptions(enabled=True),
    )
    server = MCPServer("Club", version="1.0", log_level="ERROR", auth_server_provider=desk, auth=auth)

    @server.tool()
    def who() -> str:
        """The person who signed in."""
        return get_access_token().subject

    return server
