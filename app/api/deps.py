"""What route functions can ask for."""

from typing import Annotated

from fastapi import Depends, Request

from app.auth import Identity, ensure_user, identify
from app.config import settings
from app.errors import signed_out
from app.runtime import Runtime


async def get_runtime(request: Request) -> Runtime:
    """Async although it waits for nothing: FastAPI takes a plain function to another thread and back."""
    return request.app.state.runtime


async def get_identity(request: Request) -> Identity:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise signed_out()
    identity = await identify(token)
    if settings.hosted and identity.user_id not in _seen:
        await ensure_user(request.app.state.runtime.db, identity)
        _seen.add(identity.user_id)
    return identity


_seen: set[str] = set()  # people whose row certainly exists

App = Annotated[Runtime, Depends(get_runtime)]
Me = Annotated[Identity, Depends(get_identity)]
