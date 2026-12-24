"""How every adapter talks to a provider: send, try again where that helps, read the stream, explain a refusal.

Nothing here knows a wire protocol. An adapter builds the request and reads the events. This file makes sure
that it gets a good response, or a ProviderError that a person can understand.

A streaming adapter looks like this:

    async with open_stream(http, target, url, body, headers=bearer(target)) as response:
        async with aclosing(read_events(response)) as events:
            async for event in events:
                ...            # yield text; leave the loop at the protocol's own end marker
            await drain(events)  # so that the next reply can use the same connection
    yield Done(...)              # or raise interrupted(target) when the end marker never came
"""

import asyncio
import json
import logging
import random
import re
from asyncio import sleep
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import aclosing, asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx2

from app.addresses import PrivateAddress, is_public
from app.providers.base import ErrorKind, Event, Learned, ProviderError, Target

logger = logging.getLogger(__name__)

Headers = Mapping[str, str]

RETRIES = 2
FIRST_PAUSE, LONGEST_PAUSE = 0.5, 8.0  # seconds between tries when the server does not say how long
LONGEST_WAIT = 20.0  # when the server asks for more, the person hears about it instead of watching a spinner
LOADING_PAUSE, LOADING_TRIES = 1.0, 600  # a big local model can need minutes to get into memory
ANSWER_SECONDS = 20.0  # for everything that is not a stream
LAST_BYTES_SECONDS = 0.05
REFUSED_FIELDS = 3  # in one request, before the refusal is shown to the person
MAX_DETAIL = 500  # characters of the provider's own text

# ---- reading a stream ----

_LINE_END = re.compile(rb"\r\n|\n|\r")
_BYTE_ORDER_MARK = b"\xef\xbb\xbf"


async def read_lines(response: httpx2.Response) -> AsyncGenerator[bytes]:
    """The body cut at \\n, \\r\\n and \\r only, however the network cut it.

    The client's own aiter_lines() also cuts at U+2028 and a few other characters. JSON may hold those
    as they are, and a line cut there is broken JSON in the middle of an answer.
    """
    buffer = bytearray()
    async with aclosing(response.aiter_bytes()) as chunks:
        async for chunk in chunks:
            for line in _complete_lines(buffer, chunk):
                yield line
    if buffer:
        yield bytes(buffer).removesuffix(b"\r")


def _complete_lines(buffer: bytearray, chunk: bytes) -> list[bytes]:
    """Adds the chunk and takes out what is complete. A \\r at the very end waits: it may be half of \\r\\n."""
    unread = max(len(buffer) - 1, 0)
    buffer += chunk
    ends = [match.span() for match in _LINE_END.finditer(buffer, unread)]
    if ends and ends[-1][1] == len(buffer) and buffer.endswith(b"\r"):
        ends.pop()
    lines, begin = [], 0
    for end, next_begin in ends:
        lines.append(bytes(buffer[begin:end]))
        begin = next_begin
    del buffer[:begin]
    return lines


@dataclass(frozen=True, slots=True)
class ServerEvent:
    """`name` is empty when the server sent none. `data` is the text, also for the marker [DONE]."""

    name: str
    data: str


async def read_events(response: httpx2.Response) -> AsyncGenerator[ServerEvent]:
    """The server-sent events of a response. Comments and events without data are left out.

    An event the server did not finish with a blank line is given out too, because some never send the last
    one. When the connection was cut, that event holds half a JSON object.
    """
    name, data, first = "", [], True
    async with aclosing(read_lines(response)) as lines:
        async for line in lines:
            if first:
                line, first = line.removeprefix(_BYTE_ORDER_MARK), False
            if not line:
                if data:
                    yield ServerEvent(name, "\n".join(data))
                name, data = "", []
                continue
            field, _, value = line.partition(b":")  # a comment has an empty field name
            text = value.removeprefix(b" ").decode("utf-8", "replace")
            if field == b"data":
                data.append(text)
            elif field == b"event":
                name = text
    if data:
        yield ServerEvent(name, "\n".join(data))


async def drain(events: AsyncIterator) -> None:
    """Reads what is left after the end marker, so that the next reply can use the same connection.

    A connection that is dropped half read costs the next reply a new TLS handshake. A few servers never
    end their streams, so this waits only a moment.
    """
    with suppress(TimeoutError, httpx2.RequestError):
        async with asyncio.timeout(LAST_BYTES_SECONDS):
            async for _ in events:
                pass


def json_object(text: str | bytes) -> dict | None:
    """The JSON object in an event or a line. None for anything else, such as the half event of a cut stream."""
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def whole_answer(response: httpx2.Response) -> dict | None:
    """The answer of a server that ignored `stream` and sent one JSON object. None when it is a stream."""
    return json_object(response.content) if _content_type(response) == "application/json" else None


# ---- sending ----


def bearer(target: Target) -> dict[str, str]:
    """The usual way to show a key. A header the person set for this connection wins."""
    if not target.key or "authorization" in {name.lower() for name in target.headers}:
        return dict(target.headers)
    return {"Authorization": f"Bearer {target.key}", **target.headers}


@asynccontextmanager
async def open_stream(
    http: httpx2.AsyncClient, target: Target, url: str, body: dict, *, headers: Headers
) -> AsyncIterator[httpx2.Response]:
    """POSTs JSON and hands over the response once it is good. Everything else is a ProviderError.

    The body is still to be read with read_events or read_lines. Some servers ignore `stream` and answer in one
    piece: then `whole_answer(response)` has it. A connection that breaks while the stream is read
    becomes ProviderError("interrupted").
    """
    content = _encode(body)

    async def attempt() -> httpx2.Response:
        return await _send(http, target, "POST", url, headers=headers, content=content)

    response = await _persist(target, attempt, LOADING_TRIES)
    try:
        yield response
    except httpx2.TimeoutException as error:
        text = f"{target.name} went silent in the middle of the reply. Try again."
        raise ProviderError("interrupted", text) from error
    except httpx2.RequestError as error:
        raise interrupted(target) from error
    finally:
        await response.aclose()


async def get_json(
    http: httpx2.AsyncClient,
    target: Target,
    url: str,
    *,
    headers: Headers,
    params: dict | None = None,
    seconds: float = ANSWER_SECONDS,
) -> Any:
    """What the address answers to a GET. A server that is still loading its model is an error here at once."""
    return await _ask(http, target, "GET", url, seconds, headers=headers, params=params)


async def post_json(
    http: httpx2.AsyncClient,
    target: Target,
    url: str,
    body: dict,
    *,
    headers: Headers,
    seconds: float = ANSWER_SECONDS,
) -> Any:
    return await _ask(http, target, "POST", url, seconds, headers=headers, content=_encode(body))


def _encode(body: dict) -> bytes:
    """Half an emoji cannot be sent as UTF-8. It becomes a question mark, so the rest still arrives."""
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace")


async def _ask(http: httpx2.AsyncClient, target: Target, method: str, url: str, seconds: float, **request) -> Any:
    async def attempt() -> httpx2.Response:
        try:
            async with asyncio.timeout(seconds):
                response = await _send(http, target, method, url, **request)
                async with aclosing(response):
                    await _read_body(target, response)
        except TimeoutError as error:
            raise ProviderError("network", f"{target.name} did not answer within {seconds:g} seconds.") from error
        return response

    response = await _persist(target, attempt, loading_tries=0)
    try:
        return json.loads(response.content)
    except ValueError as error:
        raise _not_a_model_server(target, response) from error


class _Again(Exception):
    """A failure that can pass by itself. `wait` is how long the server asked for, None when it did not say."""

    def __init__(self, error: ProviderError, wait: float | None = None):
        super().__init__(error.message)
        self.error = error
        self.wait = wait


async def _persist(
    target: Target, attempt: Callable[[], Awaitable[httpx2.Response]], loading_tries: int
) -> httpx2.Response:
    """Tries again as long as that can help. Loading a model is progress and not a failure, so it counts apart."""
    failures = loading = 0
    while True:
        try:
            return await attempt()
        except _Again as again:
            error, wait = again.error, again.wait
        if error.kind == "loading":
            if loading == loading_tries:
                raise error
            loading += 1
            wait = LOADING_PAUSE
        else:
            if failures == RETRIES or (wait or 0) > LONGEST_WAIT:
                raise error
            wait = _pause(failures) if wait is None else wait
            failures += 1
        logger.info("%s: %s. Trying again in %.1f s.", target.name, error.kind, wait)
        await sleep(wait)


def _pause(failures: int) -> float:
    """Longer every time, and a little different for everyone who was refused at the same moment."""
    return min(FIRST_PAUSE * 2**failures, LONGEST_PAUSE) * random.uniform(0.75, 1)


async def _send(http: httpx2.AsyncClient, target: Target, method: str, url: str, **parts) -> httpx2.Response:
    """One try. The body of the response is still unread, unless it had to be read to know that it is good."""
    request = _request(http, target, method, url, **parts)
    limits = request.extensions["timeout"]  # the client looks at this again when it reads the body
    silence = limits["read"]
    if is_local(url):
        limits["read"] = None  # a local runtime first loads the model, however long that takes
    try:
        response = await http.send(request, stream=True, follow_redirects=False)
    except httpx2.RequestError as error:
        raise _no_answer(target, url, error) from _without_secrets(error)
    limits["read"] = silence
    try:
        await _check(target, response)
    except BaseException:
        await response.aclose()
        raise
    return response


def _request(
    http: httpx2.AsyncClient, target: Target, method: str, url: str, headers: Headers, **parts
) -> httpx2.Request:
    if "content" in parts:
        headers = {"Content-Type": "application/json", **headers}
    try:
        return http.build_request(method, url, headers=headers, **parts)
    except httpx2.InvalidURL as error:
        raise ProviderError("network", f"The address of {target.name} is not valid. Correct it in Settings.") from error
    except UnicodeEncodeError:
        raise _unsendable(target) from None


async def _check(target: Target, response: httpx2.Response) -> None:
    """Returns when the response is good, and raises what is wrong with it otherwise."""
    kind = _content_type(response)
    if response.is_success and kind not in ("application/json", "text/html"):
        return
    if response.has_redirect_location:
        raise _moved(target, response)
    body = await _read_body(target, response)
    if not response.is_success:
        error = refusal(target, response.status_code, response.headers, body)
    elif kind == "text/html":
        raise _not_a_model_server(target, response)
    elif (payload := _error_in(body)) is not None:
        error = refusal_in_stream(target, payload)
    else:
        return
    raise _Again(error, error.retry_after) if _can_pass(error, response.headers) else error


async def _read_body(target: Target, response: httpx2.Response) -> bytes:
    try:
        return await response.aread()
    except httpx2.RequestError as error:
        if response.is_success:
            raise _Again(interrupted(target)) from error
        return b""  # the status alone still says what happened


def _error_in(body: bytes) -> Any:
    """The JSON of an answer that is an error in spite of its good status. None when it is a real answer."""
    try:
        payload = json.loads(body)
    except ValueError:
        return None
    first = payload[0] if isinstance(payload, list) and payload else payload
    return payload if isinstance(first, dict) and first.get("error") else None


def _can_pass(error: ProviderError, headers: Headers) -> bool:
    """Whether the same request can work in a moment. The server's own word counts more than the status."""
    if error.kind not in ("rate_limit", "overloaded", "loading", "invalid_request"):
        return False
    told = headers.get("x-should-retry", "").strip().lower()
    if told in ("true", "false"):
        return told == "true"
    return error.status in (408, 409, 429) or error.status >= 500


def _content_type(response: httpx2.Response) -> str:
    return response.headers.get("content-type", "").partition(";")[0].strip().lower()


# ---- fields a model refuses ----


async def without_refused(
    known: Iterable[str],
    ask: Callable[[frozenset[str]], AsyncGenerator[Event]],
    quirk_of: Callable[[ProviderError], str | None],
) -> AsyncGenerator[Event]:
    """Asks again without the field a model refused, and says which one that was before its answer begins.

    `known` are the quirks from before. `ask` starts one request that leaves out the given quirks. `quirk_of`
    translates the provider's name for a field into ours, or returns None when we did not send such a field.
    """
    left_out, learned, began = set(known), [], False
    while True:
        try:
            async with aclosing(ask(frozenset(left_out))) as events:
                async for event in events:
                    if not began:
                        began = True
                        for quirk in learned:
                            yield Learned(quirk)
                    yield event
            return
        except ProviderError as error:
            if began or error.kind != "unsupported_parameter" or len(learned) == REFUSED_FIELDS:
                raise
            quirk = quirk_of(error)
            if quirk is None or quirk in left_out:
                raise
        left_out.add(quirk)
        learned.append(quirk)


# ---- when there is no answer ----


def is_local(url: str) -> bool:
    """Whether an address leads to this computer or the network around it."""
    host = httpx2.URL(url).host.rstrip(".")
    try:
        return not is_public(host)
    except ValueError:  # a name
        return "." not in host or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa"))


def interrupted(target: Target, anything_came: bool = True) -> ProviderError:
    """For a stream that ended without the end marker of its protocol. What was shown stays, no tool runs."""
    if anything_came:
        return ProviderError("interrupted", f"The connection to {target.name} ended before the reply did. Try again.")
    return ProviderError("interrupted", f"{target.name} sent nothing back. Try again.")


def _no_answer(target: Target, url: str, error: httpx2.RequestError) -> Exception:
    """What a failure before the first byte means."""
    name = target.name
    match error:
        case PrivateAddress():
            return ProviderError("network", str(error))
        case httpx2.UnsupportedProtocol():
            text = f"The address of {name} has to begin with http:// or https://. Correct it in Settings."
            return ProviderError("network", text)
        case httpx2.LocalProtocolError():
            return _unsendable(target)
        case httpx2.ConnectError() | httpx2.ConnectTimeout() if is_local(url):
            text = f"Nothing answers at {httpx2.URL(url).netloc.decode()}. Start {name}, then try again."
            return ProviderError("not_running", text, _detail(target, str(error)))
        case httpx2.ReadError() | httpx2.WriteError() | httpx2.RemoteProtocolError():
            # The server closed a connection that had been idle, or fell over. A new connection tells which.
            return _Again(_unreachable(target, error), wait=0)
    return _unreachable(target, error)


def _unreachable(target: Target, error: Exception) -> ProviderError:
    text = f"Podium could not reach {target.name}. Check your internet connection and the address in Settings."
    if isinstance(error, httpx2.ReadTimeout | httpx2.WriteTimeout):
        text = f"{target.name} did not answer in time. Try again."
    return ProviderError("network", text, _detail(target, str(error)))


def _unsendable(target: Target) -> ProviderError:
    text = f"The key for {target.name} has a character that no key can have. Enter it again."
    return ProviderError("bad_key", text)


def _without_secrets(error: Exception) -> Exception | None:
    """The cause to show in a log. This one repeats the header it could not send, and that is the key."""
    return None if isinstance(error, httpx2.LocalProtocolError) else error


def _moved(target: Target, response: httpx2.Response) -> ProviderError:
    """A redirect is never followed: the key would travel along, perhaps to another company."""
    place = response.url.join(response.headers["location"]).copy_with(query=None, fragment=None)
    text = f"The address of {target.name} moved to {_detail(target, str(place))}. Change it in Settings."
    return ProviderError("bad_response", text, status=response.status_code)


def _not_a_model_server(target: Target, response: httpx2.Response) -> ProviderError:
    text = f"The address of {target.name} does not look like a model server. Check it in Settings."
    return ProviderError("bad_response", text, _detail(target, _plain(response.content)), status=response.status_code)


# ---- refusals ----

_NO_CREDIT = {
    "insufficient_quota",
    "credit_balance_exhausted",
    "billing_not_active",
    "organization_spend_limit_exceeded",
    "project_spend_limit_exceeded",
    "api_key_spend_limit_exceeded",
    "organization_usage_limit_exceeded",
    "billing_error",
    "enforced_spend_limit_reached",
}
_TOO_LONG = {"context_length_exceeded", "exceed_context_size_error", "request_too_large"}
_TOO_LONG_WORDS = (
    "prompt is too long",
    "maximum context length",
    "context length",
    "context size",
    "context window",
    "too many tokens",
)
_UNKNOWN_MODEL_WORDS = ("non-serverless model", "model_not_found", "model_not_supported", "does not exist")
_UNSUPPORTED = {"unsupported_parameter", "unsupported_value"}
_UNSUPPORTED_WORDS = (
    "does not support",
    "unsupported parameter",
    "extra inputs are not permitted",
    "is not supported",
    "are not supported",
    "is unsupported",
    "is not enabled for this model",
    "must be verified to generate",
)
# llama.cpp says these with status 500. The second is about how the server was started.
_CANNOT = ("image input is not supported", "requires --")
_NO_HOST = "no endpoints found that"  # OpenRouter has the model, but nobody there takes this request, status 404

# How a refusal names the field when it has no `param`. The first group is the name.
_FIELD_NAMES = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(reasoning_effort)",
        r"(tools?) \w+ requires --",
        r"must be verified to generate ([\w ]+)",
        r"unsupported (?:parameter|value)s?:? [`'\"]?([\w.-]+)",
        r"does not support (?:the )?(?:parameter |argument |field )?[`'\"]?([\w.-]+)",
        r"no endpoints found that support (tool|image)",
        r"([\w.-]+): extra inputs are not permitted",
        r"extra inputs are not permitted, field: [`'\"]?([\w.-]+)",
        r"(image|tool) (?:input|use|calling)[`'\"]? is not supported",
        r"([\w.-]+)[`'\"]? (?:is|are) (?:not supported|unsupported)",
        r"([\w.-]+) sampling is not enabled",
    )
]

_MESSAGES: dict[ErrorKind, str] = {
    "bad_key": "{name} did not accept the key. Check it in Settings.",
    "no_permission": "Your account at {name} may not use this. Pick another model, or change its rights there.",
    "no_credit": "Your account at {name} has no credit left. Add credit there, or pick another model.",
    "rate_limit": "{name} is getting more requests than it allows. Try again {when}.",
    "unknown_model": "{name} does not offer this model. Pick another one, or check the address in Settings.",
    "context_too_long": "This chat is too long for the model. Start a new chat, or pick a model that can read more.",
    "unsupported_parameter": "{name} does not accept one of the settings of this request.",
    "invalid_request": "{name} did not accept the request.",
    "overloaded": "{name} is busy or has a problem. Try again {when}.",
    "loading": "{name} is still loading the model. Try again {when}.",
    "bad_response": "The address of {name} does not look like a model server. Check it in Settings.",
}


@dataclass(frozen=True, slots=True)
class _Told:
    """What an error body says, whatever its shape."""

    text: str = ""
    marks: frozenset[str] = frozenset()  # codes, types and reasons, in lower case
    field: str | None = None
    wait: float | None = None


def refusal(target: Target, status: int, headers: Headers, body: bytes) -> ProviderError:
    """What a refused request means, as a sentence for the person and a kind for the code.

    `detail` has the provider's own text without the key. `param` names the field when the kind is
    unsupported_parameter, spelled the way the provider does.
    """
    told = _read_refusal(body)
    kind = _kind_of(status, told)
    wait = None
    if kind in ("rate_limit", "overloaded", "loading"):
        asked = _asked_to_wait(httpx2.Headers(headers))
        wait = asked if asked is not None else told.wait
    message = _MESSAGES[kind]
    if kind == "bad_key" and not target.key:
        message = "{name} needs a key. Enter it in Settings."
    return ProviderError(
        kind,
        message.format(name=target.name, when=_when(wait)),
        _detail(target, told.text),
        status=status,
        retry_after=wait,
        param=(told.field or _named_field(told.text)) if kind == "unsupported_parameter" else None,
    )


def refusal_in_stream(target: Target, error: Any) -> ProviderError:
    """The same for an error inside a stream, where the good status has already been sent.

    Takes the value of `error` or the whole frame around it, because some servers put the status beside it.
    """
    frame = {"error": error} if isinstance(error, str) else error
    return refusal(target, _status_in(frame), {}, json.dumps(frame).encode())


_STATUS_OF_MARK = {
    "rate_limit_exceeded": 429,
    "rate_limit_error": 429,
    "resource_exhausted": 429,
    "authentication_error": 401,
    "invalid_request_error": 400,
}


def _status_in(frame: Any) -> int:
    outer = frame[0] if isinstance(frame, list) and frame else frame
    outer = outer if isinstance(outer, dict) else {}
    inner = outer.get("error") if isinstance(outer.get("error"), dict) else outer
    for value in (outer.get("status_code"), inner.get("status_code"), inner.get("code")):
        if str(value).isdecimal() and 400 <= int(value) <= 599:  # LiteLLM sends it as a text
            return int(value)
    marks = _marks_of(inner)
    return next((status for mark, status in _STATUS_OF_MARK.items() if mark in marks), 500)


def _kind_of(status: int, told: _Told) -> ErrorKind:
    """The first rule that fits wins. Codes and types come first where a provider sends them, words last."""
    text, marks = told.text.lower(), told.marks
    bad_input = status in (400, 422)
    if status == 401 or (status == 400 and ("api_key_invalid" in marks or "api key not valid" in text)):
        return "bad_key"
    if status == 402 or marks & _NO_CREDIT or "credit balance is too low" in text:
        return "no_credit"
    if _NO_HOST in text:
        return "unsupported_parameter"
    if status == 404 or (status == 400 and any(words in marks or words in text for words in _UNKNOWN_MODEL_WORDS)):
        return "unknown_model"
    if status == 413 or marks & _TOO_LONG or any(words in text for words in _TOO_LONG_WORDS):
        return "context_too_long"
    unsupported = marks & _UNSUPPORTED or any(words in text for words in _UNSUPPORTED_WORDS)
    if (bad_input and unsupported) or any(words in text for words in _CANNOT):
        return "unsupported_parameter"
    if status == 403:
        return "no_permission"
    if status == 429:
        return "rate_limit"
    if status == 503 and "loading model" in text:
        return "loading"
    if status >= 500:
        return "overloaded"
    return "bad_response" if status < 300 else "invalid_request"


def _read_refusal(body: bytes) -> _Told:
    try:
        return _told(json.loads(body))
    except ValueError:
        return _Told(_plain(body))


def _told(payload: Any) -> _Told:
    """Errors come as a text, an object, an object in an object or a list of them. Marks can sit at every level."""
    if isinstance(payload, list):
        return _together([_told(item) for item in payload])
    if not isinstance(payload, dict):
        return _Told(str(payload or ""))
    inner = payload.get("error") or payload.get("errors") or payload.get("detail")
    told = _told(inner) if inner else _Told(str(payload.get("message") or payload.get("msg") or ""))
    behind = _provider_behind(payload)
    return _Told(
        behind.text or told.text,
        told.marks | behind.marks | _marks_of(payload),
        told.field or _field_of(payload) or behind.field,
        told.wait or _retry_delay(payload),
    )


def _together(told: list[_Told]) -> _Told:
    return _Told(
        "; ".join(dict.fromkeys(one.text for one in told if one.text)),
        frozenset().union(*(one.marks for one in told)),
        next((one.field for one in told if one.field), None),
        next((one.wait for one in told if one.wait), None),
    )


def _provider_behind(payload: dict) -> _Told:
    """OpenRouter only says "Provider returned error". What went wrong is in the answer it passes on."""
    metadata = payload.get("metadata")
    raw = metadata.get("raw") if isinstance(metadata, dict) else None
    if isinstance(raw, str) and raw:
        return _read_refusal(raw.encode())
    return _told(raw) if isinstance(raw, dict) else _Told()


def _marks_of(payload: dict) -> frozenset[str]:
    details, metadata = payload.get("details"), payload.get("metadata")
    marks = [payload.get("code"), payload.get("type"), payload.get("status")]
    if isinstance(details, dict):
        marks.append(details.get("error_code"))
    if isinstance(details, list):
        marks += [detail.get("reason") for detail in details if isinstance(detail, dict)]
    if isinstance(metadata, dict):
        marks.append(metadata.get("error_type"))
    return frozenset(str(mark).lower() for mark in marks if mark)


def _field_of(payload: dict) -> str | None:
    """`param`, or the place FastAPI gives as ["body", "top_k"]."""
    if isinstance(payload.get("param"), str) and payload["param"]:
        return payload["param"]
    place = payload.get("loc")
    steps = [str(step) for step in place if step != "body"] if isinstance(place, list) else []
    return ".".join(steps) or None


def _named_field(text: str) -> str | None:
    found = next(filter(None, (pattern.search(text) for pattern in _FIELD_NAMES)), None)
    return found[1].rstrip(".") if found else None


def _retry_delay(payload: dict) -> float | None:
    """Google puts the wait into the body, as {"retryDelay": "37s"}."""
    details = payload.get("details")
    for detail in details if isinstance(details, list) else []:
        delay = detail.get("retryDelay") if isinstance(detail, dict) else None
        if isinstance(delay, str) and (found := re.fullmatch(r"([\d.]+)s", delay)):
            return float(found[1])
    return None


def _asked_to_wait(headers: Headers) -> float | None:
    """Seconds, from retry-after-ms or Retry-After, which is a number or a date."""
    with suppress(KeyError, ValueError):
        return max(float(headers["retry-after-ms"]) / 1000, 0)
    value = headers.get("retry-after")
    if value is None:
        return None
    with suppress(ValueError):
        return max(float(value), 0)
    with suppress(ValueError):
        moment = parsedate_to_datetime(value)
        return max((moment - datetime.now(UTC)).total_seconds(), 0)
    return None


def _when(seconds: float | None) -> str:
    if not seconds:
        return "in a moment"
    for size, unit in ((3600, "hour"), (60, "minute")):
        if seconds > 1.5 * size:
            return f"in {round(seconds / size)} {unit}s"
    count = max(round(seconds), 1)
    return f"in {count} second{'s' if count > 1 else ''}"


def _plain(body: bytes) -> str:
    """A body that is not JSON. Of a web page only its title says something to a person."""
    text = body.decode("utf-8", "replace").strip()
    if not text.startswith("<"):
        return text
    title = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    return title[1].strip() if title else ""


def _detail(target: Target, text: str) -> str:
    """The provider's own text, short, and without the key. Some repeat a part of it: sk-abc***xyz."""
    for secret in (target.key, *target.headers.values()):
        if len(secret) >= 8:
            text = text.replace(secret, "[key]")

    def hide(match: re.Match) -> str:
        begin, end = match[1], match[2]
        ours = (len(begin) > 1 and target.key.startswith(begin)) or (len(end) > 1 and target.key.endswith(end))
        return "[key]" if ours else match[0]

    if len(target.key) >= 8:
        text = re.sub(r"([\w-]*)(?:\*{2,}|\.{3}|\u2026)([\w-]*)", hide, text)
    return text[:MAX_DETAIL]
