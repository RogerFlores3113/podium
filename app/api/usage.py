"""What the models used, for the person who pays."""

from datetime import date

from fastapi import APIRouter

from app.api.deps import App, Me
from app.services import usage
from app.services.usage import ModelTotals

router = APIRouter(tags=["usage"])


@router.get("/usage")
async def get_usage(app: App, me: Me, since: date | None = None) -> list[ModelTotals]:
    """By model, from this day on. Also what deleted and temporary chats used."""
    async with app.db.read() as session:
        return await usage.totals(session, me.user_id, since)
