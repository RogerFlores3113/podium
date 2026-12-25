"""Checks every request before the app sees it.

A page on any website can make a browser send requests to 127.0.0.1. Two headers it cannot forge
give it away: `Host` (after DNS rebinding it still names the attacker's site) and `Origin`.
"""

from ipaddress import ip_address

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import host_name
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


class Guard:
    """`hosts` None means any name, for hosted Podium behind its own proxy."""

    def __init__(self, app: ASGIApp, hosts: set[str] | None):
        self.app = app
        self.hosts = hosts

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
        name = host_name(host)
        if self.hosts is not None and name not in self.hosts and not _is_address(name):
            message = f"Podium does not answer to the name {name!r}. Add it to PODIUM_ALLOWED_HOSTS."
            return Problem(421, "wrong_host", message)
        origin = headers.get("origin")
        if origin and origin.partition("://")[2].lower() != host.lower():
            return Problem(403, "wrong_origin", "Podium refused a request from another website.")
        return None


def _is_address(name: str) -> bool:
    """Whether it is an IP address. Nobody can make one lead to another computer, as they can with their own name."""
    try:
        ip_address(name.strip("[]"))
    except ValueError:
        return False
    return True
