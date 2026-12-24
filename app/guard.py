"""Checks every request before the app sees it.

A page on any website can make a browser send requests to 127.0.0.1. Two headers it cannot forge
give it away: `Host` (after DNS rebinding it still names the attacker's site) and `Origin`.
"""

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import Problem, answer

LOOPBACK = {"127.0.0.1", "localhost", "[::1]"}

HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    # Otherwise a browser may look up the name in a link before anybody clicks it. A name can carry a chat's words.
    "X-DNS-Prefetch-Control": "off",
}


def host_name(host: str) -> str:
    """The name in a Host header, without the port."""
    return host.lower() if host.endswith("]") else host.lower().rsplit(":", 1)[0]


class Guard:
    """`hosts` None means any name, for hosted Podium behind its own proxy."""

    def __init__(self, app: ASGIApp, hosts: set[str] | None, origins: set[str] = frozenset()):
        self.app = app
        self.hosts = None if hosts is None else {host.lower() for host in hosts}
        self.origins = origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if problem := self._problem(Headers(scope=scope)):
            await answer(problem)(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)

    def _problem(self, headers: Headers) -> Problem | None:
        host = headers.get("host", "")
        if self.hosts is not None and host_name(host) not in self.hosts:
            message = f"Podium does not answer to the name {host_name(host)!r}. Add it to PODIUM_ALLOWED_HOSTS."
            return Problem(421, "wrong_host", message)
        origin = headers.get("origin")
        if origin and origin.partition("://")[2].lower() != host.lower() and origin not in self.origins:
            return Problem(403, "wrong_origin", "Podium refused a request from another website.")
        return None
