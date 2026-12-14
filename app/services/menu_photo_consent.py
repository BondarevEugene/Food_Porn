"""Explicit consent for forwarding the current two menu photos to OpenAI."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime

CONSENT_VERSION = "menu-portrait-openai-adults-v1"

PROMPT = {
    "ru": (
        "Чтобы создать обложку и разворот, бот отправит эти два фото в OpenAI и получит две новые сцены. "
        "Продолжая, вы подтверждаете, что на фото только совершеннолетние, что они разрешили такую обработку "
        "и что вы согласны на отправку фото в OpenAI для этого заказа. Без согласия фото не отправятся.",
        "Разрешаю и запускаю", "Не сейчас", "Отозвать разрешение на фото",
        "Разрешение отозвано. Фото не будут отправлены для новой генерации.",
        "Фотографии изменились. Нажмите «Проверить заказ» и подтвердите его заново.",
    ),
    "uk": (
        "Щоб створити обкладинку й розворот, бот надішле ці два фото в OpenAI й отримає дві нові сцени. "
        "Продовжуючи, ви підтверджуєте, що на фото лише повнолітні, вони дозволили таку обробку "
        "і ви погоджуєтеся на надсилання фото до OpenAI для цього замовлення. Без згоди фото не надішлються.",
        "Дозволяю і запускаю", "Не зараз", "Відкликати дозвіл на фото",
        "Дозвіл відкликано. Фото не надсилатимуться для нової генерації.",
        "Фотографії змінилися. Натисніть «Перевірити замовлення» і підтвердьте його знову.",
    ),
    "en": (
        "To make the cover and inside spread, the bot sends these two photos to OpenAI to create two new scenes. "
        "By continuing, you confirm that everyone pictured is an adult and has permitted this use, "
        "and you agree to send these photos to OpenAI for this order. Without consent, we won't send them.",
        "Allow and start", "Not now", "Withdraw photo consent",
        "Consent withdrawn. The photos won't be sent for new generation.",
        "The photos changed. Select Review order and confirm again.",
    ),
}


def menu_consent_copy(language) -> tuple[str, str, str, str, str, str]:
    return PROMPT.get(str(getattr(language, "value", language)), PROMPT["en"])


def menu_photo_fingerprint(menu) -> str | None:
    # Telegram file IDs survive recovery to a new local mount/path.
    refs = tuple(getattr(menu, f"{role}_telegram_file_id", None)
                 or getattr(menu, f"{role}_photo_path", None) for role in ("cover", "spread"))
    if not all(refs):
        return None
    payload = json.dumps([CONSENT_VERSION, menu.id, *refs], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def menu_photo_consent_valid(menu) -> bool:
    consent = getattr(menu, "portrait_ai_consent", None)
    fingerprint = menu_photo_fingerprint(menu)
    return bool(
        isinstance(consent, dict) and fingerprint
        and consent.get("version") == CONSENT_VERSION and consent.get("accepted_at")
        and hmac.compare_digest(fingerprint, str(consent.get("fingerprint")))
    )


def accept_menu_photo_consent(menu, token: str) -> None:
    fingerprint = menu_photo_fingerprint(menu)
    if not fingerprint or not hmac.compare_digest(fingerprint[:24], token):
        raise ValueError("Photos changed since consent was shown")
    menu.portrait_ai_consent = {
        "version": CONSENT_VERSION,
        "accepted_at": datetime.now(UTC).isoformat(),
        "fingerprint": fingerprint,
    }
