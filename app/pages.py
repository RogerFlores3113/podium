"""Serves the built interface. Every address the API does not own opens the same page."""

import re
from os.path import isfile, normpath
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query
from fastapi.requests import Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from app.config import settings
from app.errors import invalid, not_found

CONTENT_POLICY = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self' 'wasm-unsafe-eval'",
        "style-src 'self' 'unsafe-inline'",  # KaTeX and diagrams set styles on their elements
        "img-src 'self' data: blob:",  # no other site: a picture's address could carry a chat's text away
        "media-src 'self' blob:",
        "font-src 'self' data:",
        "connect-src 'self'",
        "worker-src 'self' blob:",
        "frame-src 'self' blob:",
        "manifest-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]
)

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
        "Connection-Allowlist": f"({' '.join(f'"https://{site}"' for site in sites)})",
        "Cache-Control": "no-cache",
    }


NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Podium</title>
<body style="font:16px/1.6 system-ui;max-width:36rem;margin:15vh auto;padding:0 1rem">
<p>Podium is running, but its interface is not built yet.</p>
<p>In the <code>frontend</code> folder run <code>npm ci</code>, then <code>npm run build</code>, and reload.</p>"""


def install(app: FastAPI, folder: Path) -> None:
    folder = folder.resolve()

    @app.get("/preview", include_in_schema=False)
    def preview(site: Annotated[list[str] | None, Query(max_length=_MOST_SITES)] = None) -> Response:
        """An empty page that becomes what it is sent. `site` names those it may load from."""
        sites = site or []
        if not all(_SITE.fullmatch(name) for name in sites):
            raise invalid("This is not the name of a site.")
        shell = folder / "preview.html"
        if not shell.is_file():
            raise not_found("page")
        return FileResponse(shell, headers=preview_headers(sites))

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
                headers["Content-Security-Policy"] = CONTENT_POLICY
            return FileResponse(file, headers=headers)
        if path.startswith("assets/"):
            raise not_found("file")
        index = folder / "index.html"
        headers = {"Cache-Control": "no-cache", "Content-Security-Policy": CONTENT_POLICY}
        return FileResponse(index, headers=headers) if index.is_file() else HTMLResponse(NOT_BUILT, 503)
