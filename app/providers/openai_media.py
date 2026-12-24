"""Pictures and recordings at OpenAI, and wherever else its addresses for them were copied.

Both protocols of OpenAI share these, and Ollama has them beside its own. The copies agree on the outline. What a
provider wants differently is a small function here. What comes back is read tolerantly instead.
"""

import base64
import re
from dataclasses import dataclass, field, replace
from typing import Any

import httpx2

from app.providers.base import (
    RATIOS,
    Drawing,
    Drawn,
    Image,
    ProviderError,
    Recording,
    Target,
    Usage,
    WrittenDown,
    data_url,
)
from app.providers.http import FormFile, bearer, get_bytes, is_local, post_form, post_json

PICTURE_SECONDS = 300.0  # a large one takes two minutes even at OpenAI
RECORDING_SECONDS = 300.0

SIZES = {"square": "1024x1024", "wide": "1536x1024", "tall": "1024x1536"}

_DATA_URL = re.compile(r"data:([\w/+.-]+);base64,")


class Media:
    """The part of an adapter that is the same for every protocol with these addresses."""

    async def draw(self, http: httpx2.AsyncClient, target: Target, drawing: Drawing) -> Drawn:
        order = _ORDERS.get(target.preset, _usual)(drawing)
        url, how = f"{target.base_url}/{order.path}", {"headers": bearer(target), "seconds": PICTURE_SECONDS}
        if order.files:
            answer = await post_form(http, target, url, order.body, order.files, **how)
        else:
            answer = await post_json(http, target, url, order.body, **how)
        answer = answer if isinstance(answer, dict) else {}
        rows = [row for row in answer.get("data") or [] if isinstance(row, dict)]
        images = [image for row in rows if (image := await _image_in(http, target, row))]
        if not images:
            text = f"{target.name} answered without a picture. It may not allow what was asked for."
            raise ProviderError("bad_response", text)
        return Drawn(images, _usage(answer.get("usage")))

    async def transcribe(
        self, http: httpx2.AsyncClient, target: Target, model: str, recording: Recording
    ) -> WrittenDown:
        url = f"{target.base_url}/{'stt' if target.preset == 'xai' else 'audio/transcriptions'}"
        file = ("file", f"recording.{_ending(recording.mime)}", recording.data, recording.mime)
        how = {"headers": bearer(target), "seconds": RECORDING_SECONDS}
        answer = await post_form(http, target, url, {"model": model}, [file], **how)
        text = answer.get("text") if isinstance(answer, dict) else None
        if not isinstance(text, str):
            raise ProviderError("bad_response", f"{target.name} did not write the recording down. Pick another model.")
        return WrittenDown(text.strip(), _usage(answer.get("usage")))


# ---- what goes out ----


@dataclass(frozen=True, slots=True)
class _Order:
    """A request for a picture. With files it goes out as a form, else as JSON."""

    path: str
    body: dict[str, Any]
    files: list[FormFile] = field(default_factory=list)


def _usual(drawing: Drawing) -> _Order:
    """Without `response_format`, which OpenAI's own models refuse. Some copies then send an address."""
    body = _asked(drawing) | ({"size": SIZES[drawing.shape]} if drawing.shape else {})
    if not drawing.given:
        return _Order("images/generations", body)
    name = "image[]" if len(drawing.given) > 1 else "image"
    files = [
        (name, f"picture-{number}.{_ending(image.mime)}", image.data, image.mime)
        for number, image in enumerate(drawing.given, 1)
    ]
    return _Order("images/edits", body, files)


def _openai(drawing: Drawing) -> _Order:
    """A picture goes out again with every later message of its chat, and as a PNG it has ten times the size."""
    order = _usual(drawing)
    return replace(order, body=order.body | {"output_format": "webp", "output_compression": 90})


def _xai(drawing: Drawing) -> _Order:
    body = _asked(drawing) | {"response_format": "b64_json"} | _ratio(drawing)
    if not drawing.given:
        return _Order("images/generations", body)
    pictures = [{"url": url, "type": "image_url"} for url in _data_urls(drawing)]
    return _Order("images/edits", body | ({"image": pictures[0]} if len(pictures) == 1 else {"images": pictures}))


def _together(drawing: Drawing) -> _Order:
    pictures = _data_urls(drawing)
    if len(pictures) > 1:
        raise ProviderError("invalid_request", "Together AI can only change one picture at a time.")
    body = _asked(drawing) | {"response_format": "base64"}
    if drawing.shape:
        width, height = map(int, SIZES[drawing.shape].split("x"))
        body |= {"width": width, "height": height}
    return _Order("images/generations", body | ({"image_url": pictures[0]} if pictures else {}))


def _openrouter(drawing: Drawing) -> _Order:
    pictures = [{"type": "image_url", "image_url": {"url": url}} for url in _data_urls(drawing)]
    given = {"input_references": pictures} if pictures else {}
    return _Order("images", _asked(drawing) | _ratio(drawing) | given)


_ORDERS = {"openai": _openai, "xai": _xai, "together": _together, "openrouter": _openrouter}


def _asked(drawing: Drawing) -> dict[str, Any]:
    return {"model": drawing.model.id, "prompt": drawing.prompt}


def _ratio(drawing: Drawing) -> dict[str, Any]:
    return {"aspect_ratio": RATIOS[drawing.shape]} if drawing.shape else {}


def _data_urls(drawing: Drawing) -> list[str]:
    return [data_url(image.data, image.mime) for image in drawing.given]


def _ending(mime: str) -> str:
    """Servers look at the name of a file to know what is in it."""
    return mime.partition("/")[2].removeprefix("x-")


# ---- what comes back ----


async def _image_in(http: httpx2.AsyncClient, target: Target, row: dict) -> Image | None:
    """OpenAI sends the picture itself, and others an address where it lies for an hour."""
    encoded, address = row.get("b64_json") or "", row.get("url") or ""
    mime = row.get("media_type") or "image/png"
    if found := _DATA_URL.match(encoded or address):
        mime, encoded = found[1], (encoded or address)[found.end() :]
    if encoded:
        try:
            return Image(base64.b64decode(encoded), mime)
        except ValueError:
            return None
    if not address:
        return None
    response = await get_bytes(http, target, address, headers=_for_picture(target, address), seconds=PICTURE_SECONDS)
    return Image(response.content, response.headers.get("content-type", mime).partition(";")[0])


def _for_picture(target: Target, address: str) -> dict[str, str]:
    """The key only goes to the provider itself. An address in this network is only believed of a server in it."""
    if _origin(address) == _origin(target.base_url):
        return bearer(target)
    if not address.startswith(("http://", "https://")) or (is_local(address) and not is_local(target.base_url)):
        raise ProviderError("bad_response", f"{target.name} sent a picture from an address that makes no sense.")
    return {}


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = httpx2.URL(url)
    return parts.scheme, parts.host, parts.port


def _usage(told: Any) -> Usage:
    """Tokens. Models that are paid by the minute or by the picture only say so in their price list."""
    told = told if isinstance(told, dict) else {}
    details = told.get("input_tokens_details") or told.get("prompt_tokens_details") or {}
    cost = told.get("cost")
    return Usage(
        input=told.get("input_tokens") or told.get("prompt_tokens") or 0,
        output=told.get("output_tokens") or told.get("completion_tokens") or 0,
        cached=details.get("cached_tokens") or 0,
        cost=cost if isinstance(cost, int | float) else None,
    )
