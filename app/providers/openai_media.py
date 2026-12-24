"""Pictures and recordings at OpenAI, and wherever else its addresses for them were copied.

Both protocols of OpenAI share these, and Ollama has them beside its own. The copies agree on the outline. What a
provider wants differently is a small function here. What comes back is read tolerantly instead.
"""

import base64
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.request import getproxies, proxy_bypass

import httpx2

from app.addresses import public_client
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
from app.providers.http import FormFile, Moved, bearer, get_bytes, is_local, post_form, post_json

PICTURE_SECONDS = 300.0  # a large one takes two minutes even at OpenAI
RECORDING_SECONDS = 300.0
MOST_PICTURES = 10  # of one answer. Podium asks for one, and some send a few to choose from
MOST_MOVES = 3  # from the address of a picture to the place where it lies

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
        answer = _table(answer)
        return Drawn(await _images_in(http, target, answer.get("data")), _usage(answer.get("usage")))

    async def transcribe(
        self, http: httpx2.AsyncClient, target: Target, model: str, recording: Recording
    ) -> WrittenDown:
        path, more = _LISTENERS.get(target.preset, ("audio/transcriptions", {}))
        file = ("file", f"recording.{_ending(recording.mime)}", recording.data, recording.mime)
        how = {"headers": bearer(target), "seconds": RECORDING_SECONDS}
        answer = await post_form(http, target, f"{target.base_url}/{path}", {"model": model, **more}, [file], **how)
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


def _zai(drawing: Drawing) -> _Order:
    if drawing.given:
        text = "Z.ai can only make new pictures. Choose another model for pictures under Models to change one."
        raise ProviderError("invalid_request", text)
    return _usual(drawing)


def _openrouter(drawing: Drawing) -> _Order:
    pictures = [{"type": "image_url", "image_url": {"url": url}} for url in _data_urls(drawing)]
    given = {"input_references": pictures} if pictures else {}
    return _Order("images", _asked(drawing) | _ratio(drawing) | given)


_ORDERS = {"openai": _openai, "xai": _xai, "together": _together, "openrouter": _openrouter, "zai": _zai}
# Where recordings go, and what has to come along. Cohere copied OpenAI's addresses for chats only.
_LISTENERS = {"xai": ("stt", {}), "cohere": ("../../v2/audio/transcriptions", {"language": "auto"})}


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


async def _images_in(http: httpx2.AsyncClient, target: Target, rows: Any) -> list[Image]:
    """At least one. A picture that cannot be fetched must not cost the others, which are paid as well."""
    text = f"{target.name} answered without a picture. It may not allow what was asked for."
    images, problem = [], ProviderError("bad_response", text)
    for row in rows[:MOST_PICTURES] if isinstance(rows, list) else []:
        try:
            images += filter(None, [await _image_in(http, target, _table(row))])
        except ProviderError as error:
            problem = error
    if not images:
        raise problem
    return images


async def _image_in(http: httpx2.AsyncClient, target: Target, row: dict) -> Image | None:
    """OpenAI sends the picture itself, and others an address where it lies for an hour."""
    encoded, address = _text(row.get("b64_json")), _text(row.get("url"))
    mime = _text(row.get("media_type")) or "image/png"
    if found := _DATA_URL.match(encoded or address):
        mime, encoded = found[1], (encoded or address)[found.end() :]
    if encoded:
        try:
            return Image(base64.b64decode(encoded), mime)
        except ValueError:
            return None
    return await _fetched(http, target, address, mime) if address else None


async def _fetched(http: httpx2.AsyncClient, target: Target, address: str, mime: str) -> Image:
    try:
        response = await _look_up(http, target, address, MOST_MOVES)
    except (ProviderError, httpx2.InvalidURL) as error:
        text = (
            f"{target.name} made a picture, but Podium could not fetch it from the address in the answer. "
            "If this happens again, choose another model for pictures under Models."
        )
        detail = (error.detail or error.message) if isinstance(error, ProviderError) else str(error)
        raise ProviderError("bad_response", text, detail) from error
    return Image(response.content, response.headers.get("content-type", mime).partition(";")[0])


async def _look_up(http: httpx2.AsyncClient, target: Target, address: str, moves: int) -> httpx2.Response:
    """The key only goes to the provider itself. An address in this network is only believed of a server in it."""
    ours, how = _origin(address) == _origin(target.base_url), {"seconds": PICTURE_SECONDS}
    try:
        if ours or is_local(target.base_url) or (_has_proxy(address) and not is_local(address)):
            return await get_bytes(http, target, address, headers=bearer(target) if ours else {}, **how)
        async with public_client(timeout=http.timeout, headers=http.headers) as careful:
            return await get_bytes(careful, target, address, headers={}, **how)
    except Moved as moved:
        if not moves:
            raise
        return await _look_up(http, target, moved.place, moves - 1)


def _has_proxy(address: str) -> bool:
    """A proxy looks names up by itself, and where there is one, often nothing else leads out of the network."""
    url = httpx2.URL(address)
    return bool({url.scheme, "all"} & getproxies().keys()) and not proxy_bypass(url.host)


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = httpx2.URL(url)
    return parts.scheme, parts.host, parts.port


def _usage(told: Any) -> Usage:
    """Tokens. Models that are paid by the minute or by the picture only say so in their price list."""
    told = _table(told)
    details = _table(told.get("input_tokens_details") or told.get("prompt_tokens_details"))
    return Usage(
        input=int(_number(told.get("input_tokens") or told.get("prompt_tokens")) or 0),
        output=int(_number(told.get("output_tokens") or told.get("completion_tokens")) or 0),
        cached=int(_number(details.get("cached_tokens")) or 0),
        cost=_number(told.get("cost")),
    )


def _table(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _number(value: Any) -> int | float | None:
    """One that can be added to others. A picture must not be lost, and no sum be spoiled, over anything else."""
    is_one = isinstance(value, int | float) and not isinstance(value, bool)
    return value if is_one and 0 <= value < math.inf else None
