"""Serves the built interface. Every address the API does not own opens the same page."""

from os.path import isfile, normpath
from pathlib import Path

from fastapi import FastAPI
from fastapi.requests import Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from app.config import settings
from app.errors import not_found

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

NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Podium</title>
<body style="font:16px/1.6 system-ui;max-width:36rem;margin:15vh auto;padding:0 1rem">
<p>Podium is running, but its interface is not built yet.</p>
<p>In the <code>frontend</code> folder run <code>npm ci</code>, then <code>npm run build</code>, and reload.</p>"""


def install(app: FastAPI, folder: Path) -> None:
    folder = folder.resolve()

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
