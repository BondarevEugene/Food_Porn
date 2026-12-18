"""Private owner-only check of the same Telegram route as operational alerts."""
from aiogram import F, Router
from aiogram.types import Message

from app.config import Settings
from app.services.critical_operations import check_alert_delivery, critical_recipient

router = Router(name="critical-alerts")


@router.message(F.chat.type == "private", F.text == "/alert_test")
async def alert_test_command(message: Message, settings: Settings) -> None:
    user = message.from_user
    if user is None or message.chat.id != user.id or user.id not in critical_recipient(settings):
        return
    if not await check_alert_delivery():
        await message.answer("Тестовое оповещение не отправлено. Проверьте настройки или повторите через 30 минут.")
