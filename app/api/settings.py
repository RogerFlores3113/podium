"""What a person chose."""

from fastapi import APIRouter

from app.api.deps import App, Me
from app.services import user_settings
from app.services.user_settings import UserSettings

router = APIRouter(tags=["settings"])


@router.patch("/settings")
async def change(body: UserSettings, app: App, me: Me) -> UserSettings:
    """Only the fields that are sent are changed. In `ui`, too, where null removes a key."""
    async with app.db.write() as session:
        return await user_settings.change(session, me.user_id, body.model_dump(mode="json", exclude_unset=True))
