"""Signing in, and the check that tells this Podium apart from another program on the same port."""

import time
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from app import VERSION, appkey
from app.api.deps import App, Me
from app.auth import DAY, SESSION_SECONDS, clerk_key, files_purpose
from app.config import settings
from app.errors import Problem
from app.launch import health_proof
from app.services import user_settings
from app.services.user_settings import UserSettings

router = APIRouter(tags=["session"])


class Welcome(BaseModel):
    mode: Literal["local", "hosted"]
    version: str
    takes_password: bool
    clerk_key: str  # for accounts of hosted Podium
    takes_guests: bool


class SignIn(BaseModel):
    code: str | None = None
    password: str | None = None


class Session(BaseModel):
    token: str
    ends: float | None = None


class Abilities(BaseModel):
    """What this Podium allows. Hosted leaves out what is only safe on your own computer."""

    connections: bool  # guests chat on the server's key and add none of their own
    mcp_programs: bool
    modules: bool


class MeOut(BaseModel):
    user_id: str
    guest: bool
    settings: UserSettings
    files_key: str  # goes into the addresses of pictures and files, because those cannot carry a header
    abilities: Abilities


class Health(BaseModel):
    version: str
    proof: str


@router.get("/welcome")
async def welcome(app: App) -> Welcome:
    """What the sign-in page needs to know. Open to everyone."""
    return Welcome(
        mode="hosted" if settings.hosted else "local",
        version=VERSION,
        takes_password=bool(settings.podium_password),
        clerk_key=clerk_key() if settings.hosted else "",
        takes_guests=settings.hosted and app.door.is_open,
    )


@router.post("/session")
async def sign_in(body: SignIn, app: App) -> Session:
    if settings.hosted:
        raise Problem(404, "not_found", "Hosted Podium signs in with an account.")
    if body.code:
        return Session(token=app.desk.with_code(body.code))
    return Session(token=app.desk.with_password(body.password or ""))


@router.post("/guest/session")
async def sign_in_as_guest(app: App, request: Request) -> Session:
    if not settings.hosted:
        raise Problem(404, "not_found", "Only hosted Podium has guests.")
    # Cloudflare stands in front and says who called. What it says cannot be made up from outside.
    place = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")
    token, ends = await app.door.let_in(app.db, place)
    return Session(token=token, ends=ends)


@router.get("/me")
async def me(app: App, me: Me) -> MeOut:
    """Everything the interface needs before it can show anything."""
    async with app.db.read() as session:
        chosen = await user_settings.load(session, me.user_id)
    return MeOut(
        user_id=me.user_id,
        guest=me.guest,
        settings=chosen,
        files_key=_files_key(me.user_id),
        abilities=Abilities(connections=not me.guest, mcp_programs=not settings.hosted, modules=not settings.hosted),
    )


def _files_key(user_id: str) -> str:
    """The same all day, so that a browser finds the pictures it has loaded before. On a server it ends sooner,
    because addresses end up in the logs of whatever stands in between."""
    today = time.time() // DAY * DAY
    seconds = 7 * DAY if settings.hosted else SESSION_SECONDS
    return appkey.sign(files_purpose(), {"user": user_id}, seconds, since=today)


@router.get("/health")
async def health(app: App, nonce: str = "") -> Health:
    async with app.db.read() as session:
        await session.execute(text("SELECT 1"))
    return Health(version=VERSION, proof=health_proof(nonce, app.port))
