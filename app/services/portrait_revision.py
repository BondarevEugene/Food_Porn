"""Generate one new portrait without touching the other role or previous variants."""

from pathlib import Path

from app.services.portrait_appearance import build_appearance_prompt
from app.services.portrait_review import ROLES
from app.services.portrait_review_store import PortraitReviewStore


class PortraitRevisionService:
    def __init__(self, session_factory, image_service, uploads_dir: Path):
        self.session_factory = session_factory
        self.image_service = image_service
        self.uploads_dir = uploads_dir

    async def generate(
        self, *, menu_id: int, customer_id: int, telegram_id: int,
        role: str, source: Path, base_prompt: str,
        choices: dict[str, str], note: str = "",
    ) -> Path:
        if role not in ROLES:
            raise ValueError("Unknown portrait role")
        prompt = base_prompt + "\nApply the selected look over default styling; preserve identity and scene action. " + build_appearance_prompt(choices, note)
        folder = (self.uploads_dir / str(menu_id)).resolve()
        source = source.resolve()
        if not source.is_relative_to(folder) or not source.is_file():
            raise ValueError("Original portrait unavailable")
        async with self.session_factory() as session:
            token = await PortraitReviewStore(session).reserve(menu_id, customer_id, role)
            await session.commit()
        destination = folder / "personal_look" / f"{role}_{token}.jpg"
        try:
            result = await self.image_service.edit_portrait(
                source, prompt, destination, customer_id=telegram_id,
                order_id=menu_id, role=role,
            )
        except Exception:
            async with self.session_factory() as session:
                await PortraitReviewStore(session).fail(menu_id, customer_id, token)
                await session.commit()
            raise
        async with self.session_factory() as session:
            await PortraitReviewStore(session).complete(
                menu_id, customer_id, role, token, str(result)
            )
            await session.commit()
        return Path(result)
