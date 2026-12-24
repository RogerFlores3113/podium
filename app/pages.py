"""Serves the built interface. Every address the API does not own opens the same page."""

import gzip
import re
from functools import lru_cache
from os.path import isfile, normpath
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query
from fastapi.requests import Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from app.auth import clerk_host
from app.config import settings
from app.errors import invalid, not_found

# Not as the system knows them: on Windows any program can say there that scripts are plain text, and then no browser
# runs them.
_TEXTS = {
    ".css": "text/css",
    ".html": "text/html",
    ".js": "text/javascript",
    ".svg": "image/svg+xml",
    ".webmanifest": "application/manifest+json",
}
_THIS_COMPUTER = {"127.0.0.1", "::1"}


def content_policy(clerk: str = "") -> str:
    """For the page itself. `clerk` is the host that signs people in to hosted Podium."""
    account, faces, robots = "", "", ""
    if clerk:
        account = f" https://{clerk}"
        faces = " https://img.clerk.com"
        robots = " https://challenges.cloudflare.com"  # how Clerk keeps them out
    rules = [
        "default-src 'none'",
        f"script-src 'self' 'wasm-unsafe-eval'{account}{robots}",
        "style-src 'self' 'unsafe-inline'",  # KaTeX and diagrams set styles on their elements
        f"img-src 'self' data: blob:{faces}",  # no other site: a picture's address could carry a chat's text away
        "media-src 'self' blob:",
        "font-src 'self' data:",
        f"connect-src 'self'{account}",
        "worker-src 'self' blob:",
        f"frame-src 'self' blob:{robots}",
        "manifest-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]
    return "; ".join(rules)


_SITE = re.compile(r"(?=.{1,253}$)[a-z0-9-]+(\.[a-z0-9-]+)+")
_MOST_SITES = 20


def preview_headers(sites: list[str]) -> dict[str, str]:
    """For pages that models write. They may run, but reach neither Podium nor any site the person did not name."""
    named = "".join(f" https://{site}" for site in sites)
    policy = [
        "sandbox allow-scripts allow-forms",  # without forms, their submit event is missing too
        "default-src 'none'",
        f"script-src 'unsafe-inline' 'unsafe-eval' data: blob:{named}",
        f"style-src 'unsafe-inline'{named}",
        f"img-src data: blob:{named}",
        f"media-src data: blob:{named}",
        f"font-src data:{named}",
        f"connect-src data: blob:{named}",
        "worker-src blob:",
        "form-action 'none'",
        "base-uri 'none'",
        "frame-ancestors 'self'",
    ]
    return {
        "Content-Security-Policy": "; ".join(policy),
        # No policy covers WebRTC, which a frame inside the page can still use. This does, where browsers know it.
        # Our own address is on the list only so that a page can load itself again, as games do. The policy above
        # keeps everything else here out of its reach.
        "Connection-Allowlist": f"({' '.join(['response-origin', *(f'"https://{site}"' for site in sites)])})",
        "Cache-Control": "no-cache",
    }


NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Podium</title>
<body style="font:16px/1.6 system-ui;max-width:36rem;margin:15vh auto;padding:0 1rem">
<p>Podium is running, but its interface is not built yet.</p>
<p>In the <code>frontend</code> folder run <code>npm ci</code>, then <code>npm run build</code>, and reload.</p>"""


def install(app: FastAPI, folder: Path) -> None:
    folder = folder.resolve()
    policy = content_policy(clerk_host() if settings.hosted else "")

    @app.get("/preview", include_in_schema=False)
    def preview(request: Request, site: Annotated[list[str] | None, Query(max_length=_MOST_SITES)] = None) -> Response:
        """An empty page that becomes what it is sent. `site` names those it may load from."""
        sites = site or []
        if not all(_SITE.fullmatch(name) for name in sites):
            raise invalid("This is not the name of a site.")
        shell = folder / "preview.html"
        if not shell.is_file():
            raise not_found("page")
        return _send(shell, request, preview_headers(sites))

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str, request: Request) -> Response:
        if path.split("/", 1)[0] in ("api", "mcp", ".well-known"):
            raise not_found("address")
        if request.url.hostname == "localhost" and settings.podium_host == "127.0.0.1" and not settings.hosted:
            # Browsers keep separate storage for the two names, so a sign-in under one is unknown to the other.
            return RedirectResponse(request.url.replace(hostname="127.0.0.1"))
        file = Path(normpath(folder / path))
        if path and file.is_relative_to(folder) and isfile(file):  # also false for a name no system can have
            # File names under assets/ change with their content.
            forever = path.startswith("assets/")
            headers = {"Cache-Control": "public, max-age=31536000, immutable" if forever else "no-cache"}
            if file.suffix.lower() == ".html":  # the page has a name of its own too, /index.html
                headers["Content-Security-Policy"] = policy
            return _send(file, request, headers)
        if path.startswith("assets/"):
            raise not_found("file")
        index = folder / "index.html"
        headers = {"Cache-Control": "no-cache", "Content-Security-Policy": policy}
        return _send(index, request, headers) if index.is_file() else HTMLResponse(NOT_BUILT, 503)


def _send(file: Path, request: Request, headers: dict[str, str]) -> Response:
    """Texts are packed for other computers, which makes them three times smaller. Here that would only take longer."""
    kind = _TEXTS.get(file.suffix)
    if kind is None:
        return FileResponse(file, headers=headers)
    headers |= {"Vary": "Accept-Encoding"}
    is_near = request.client is not None and request.client.host in _THIS_COMPUTER
    if is_near or "gzip" not in request.headers.get("accept-encoding", ""):
        return FileResponse(file, headers=headers, media_type=kind)
    return Response(
        _packed(file, file.stat().st_mtime_ns), media_type=kind, headers=headers | {"Content-Encoding": "gzip"}
    )


@lru_cache(maxsize=512)  # more than the interface has
def _packed(file: Path, _changed: int) -> bytes:
    return gzip.compress(file.read_bytes())
