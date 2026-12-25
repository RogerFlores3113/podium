"""Whatever goes wrong, the answer has one shape and gives nothing away."""

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

from app import errors
from app.errors import Problem, not_found


class Body(BaseModel):
    size: int


@pytest.fixture
async def browser():
    app = FastAPI()
    errors.install(app)

    @app.get("/problem")
    async def problem():
        raise Problem(429, "rate_limit", "Slow down.", "from the provider", retry_after=7)

    @app.get("/gone")
    async def gone():
        raise not_found("chat")

    @app.get("/crash")
    async def crash():
        raise RuntimeError("key sk-12345 is wrong")

    @app.get("/left")
    async def left():
        raise ClientDisconnect

    @app.post("/body")
    async def body(body: Body):
        return body

    transport = httpx2.ASGITransport(app, raise_app_exceptions=False)
    async with httpx2.AsyncClient(transport=transport, base_url="http://podium") as client:
        yield client


async def test_a_problem_carries_its_kind_message_and_waiting_time(browser):
    answer = await browser.get("/problem")
    assert answer.status_code == 429
    assert answer.headers["retry-after"] == "7"
    assert answer.json()["error"] == {
        "kind": "rate_limit",
        "message": "Slow down.",
        "detail": "from the provider",
        "retry_after": 7,
    }


async def test_a_missing_thing_is_named(browser):
    assert "This chat does not exist" in (await browser.get("/gone")).json()["error"]["message"]


async def test_a_crash_is_logged_but_not_shown(browser, caplog):
    answer = await browser.get("/crash")
    assert answer.status_code == 500
    assert "sk-12345" not in answer.text
    assert "sk-12345" in caplog.text


async def test_a_wrong_request_names_the_field(browser):
    answer = await browser.post("/body", json={"size": "big"})
    assert answer.status_code == 422
    assert answer.json()["error"]["detail"].startswith("size:")
    assert (await browser.put("/body")).json()["error"]["kind"] == "http"


async def test_a_browser_that_goes_away_is_no_crash(browser, caplog):
    assert (await browser.get("/left")).status_code == 499
    assert caplog.records == []
