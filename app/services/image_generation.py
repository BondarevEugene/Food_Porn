"""Generate one real, validated photograph for each menu item."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from openai import APIConnectionError, APITimeoutError, AsyncOpenAI, BadRequestError, RateLimitError
from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import Settings
from app.database.session import async_session_maker

# --- NEW: Import AI cost tracker ---
from app.services.cost_tracker import log_openai_response
from app.services.critical_operations import AIResultUnavailable
from app.services.gift_pricing import image_cost_usd

logger = logging.getLogger(__name__)


class ImageGenerationError(Exception):
    """An item has no usable image; never publish a finished menu."""


class NoImageReturned(ImageGenerationError, AIResultUnavailable):
    """Provider did not return usable image data."""


class PortraitInputRejected(ImageGenerationError):
    """The provider refused the submitted input; do not retry the same photo."""


class RetryableImageGenerationError(ImageGenerationError):
    pass


class QuotaExhaustedError(ImageGenerationError):
    def __init__(self, message: str = "Image API credits exhausted", code: str = "credit_balance_exhausted"):
        super().__init__(message)
        self.code = code


class ImageGenerationService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.http_client = httpx.AsyncClient(timeout=30.0)
        self.openai_client = AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value())
        self._quota_blocked_until = 0.0

    async def close(self) -> None:
        await self.http_client.aclose()
        await self.openai_client.close()

    @staticmethod
    def _openai_error_code(error: Any) -> str | None:
        body = getattr(error, "body", error)
        if isinstance(body, dict):
            details = body.get("error", body)
            if isinstance(details, dict):
                return details.get("code") or details.get("type")
        return getattr(error, "code", None) or getattr(error, "type", None)

    def allow_quota_probe(self) -> None:
        self._quota_blocked_until = 0.0

    async def generate(
        self,
        prompt: str,
        destination: Path,
        customer_id: int | None = None,
        *,
        product_type: str | None = None,
        order_id: str | int | None = None,
    ) -> Path:
        # A demo placeholder must never become a paid PDF or a VIP delivery.
        if self.settings.use_mock_images:
            raise ImageGenerationError("USE_MOCK_IMAGES=true: выключите режим заглушек в .env для настоящих блюд")
        if self.settings.openai_api_key.get_secret_value() in ("", "replace_me"):
            raise ImageGenerationError("OPENAI_API_KEY не настроен")

        attempts = max(1, self.settings.image_retries)
        for attempt in range(attempts):
            try:
                transparent = destination.suffix.lower() == ".png"
                data = await self._request_image(
                    prompt,
                    customer_id=customer_id,
                    product_type=product_type,
                    order_id=order_id,
                    **({"transparent": True} if transparent else {}),
                )
                return (self._save_verified_png(data, destination) if transparent
                        else self._save_verified_jpeg(data, destination))
            except RateLimitError as exc:
                code = self._openai_error_code(exc)
                if code in ("insufficient_quota", "credit_balance_exhausted"):
                    raise QuotaExhaustedError() from exc
                if attempt + 1 == attempts:
                    raise RetryableImageGenerationError("Image API rate limit; try again later") from exc
            except (APITimeoutError, APIConnectionError, httpx.TransportError) as exc:
                if attempt + 1 == attempts:
                    raise RetryableImageGenerationError("Image API temporarily unavailable") from exc
            except (UnidentifiedImageError, ValueError) as exc:
                raise NoImageReturned("Image API returned an invalid image") from exc
            except (ImageGenerationError, OSError):
                raise
            except Exception as exc:
                logger.warning("Image API failed (request ID: %s): %s", getattr(exc, "request_id", "unknown"), type(exc).__name__)
                raise ImageGenerationError("Не удалось создать фотографию блюда; заказ не завершён") from exc
            await asyncio.sleep(min(2**attempt, 8))
        raise RetryableImageGenerationError("Image API unavailable")

    async def edit_portrait(
        self, source: Path, prompt: str, destination: Path,
        *, customer_id: int | None = None, order_id: int | None = None,
        role: str = "portrait",
    ) -> Path:
        """Create a reference-based scene without overwriting the upload."""
        if self.settings.use_mock_images:
            raise ImageGenerationError("Portrait editing requires real images")
        if source.resolve() == destination.resolve():
            raise ValueError("Portrait output must differ from source")
        if destination.is_file():
            with Image.open(destination) as cached:
                cached.verify()
            return destination
        try:
            with source.open("rb") as reference:
                response = await self.openai_client.images.edit(
                    model=self.settings.openai_image_model,
                    image=reference,
                    prompt=prompt,
                    size=self.settings.openai_image_size,
                    quality=self.settings.openai_image_quality,
                    n=1,
                )
        except BadRequestError as exc:
            if self._openai_error_code(exc) == "moderation_blocked":
                raise PortraitInputRejected("The portrait input was not accepted") from None
            raise
        try:
            measured_cost = image_cost_usd(response.usage, self.settings.openai_image_model)
        except (AttributeError, ValueError):
            measured_cost = getattr(self.settings, "openai_image_fallback_cost_usd", Decimal("0.040"))
        try:
            async with async_session_maker() as session:
                await log_openai_response(
                    session,
                    settings=self.settings,
                    response=response,
                    user_id=customer_id or 0,
                    model_name=self.settings.openai_image_model,
                    operation="menu_portrait_image",
                    product_type="menu",
                    order_id=order_id,
                    cost_usd=Decimal(measured_cost),
                    details={
                        "role": role,
                        "size": self.settings.openai_image_size,
                        "quality": self.settings.openai_image_quality,
                    },
                )
        except Exception:
            logger.exception("Failed to persist AI image cost")

        if not response.data:
            raise NoImageReturned("Portrait API returned no image")
        result = response.data[0]
        if result.b64_json:
            payload = base64.b64decode(result.b64_json, validate=True)
        elif result.url:
            download = await self.http_client.get(result.url)
            download.raise_for_status()
            payload = download.content
        else:
            raise NoImageReturned("Portrait API returned no image bytes")
        return self._save_verified_jpeg(payload, destination)

    async def _request_image(
        self,
        prompt: str,
        destination: Path | None = None,
        customer_id: int | None = None,
        *,
        product_type: str | None = None,
        order_id: str | int | None = None,
        transparent: bool = False,
    ) -> bytes | Path:
        # GPT Image returns b64_json; its URL is often null. Preserve the exact
        # dish name and styling instructions already composed by PromptBuilder.
        use_alpha = transparent and self.settings.openai_image_model.startswith("gpt-image")
        response = await self.openai_client.images.generate(
            model=self.settings.openai_image_model,
            prompt=prompt,
            size=self.settings.openai_image_size,
            quality=self.settings.openai_image_quality,
            n=1,
            **({"background": "transparent", "output_format": "png"} if use_alpha else {}),
        )

        try:
            measured_cost = image_cost_usd(response.usage, self.settings.openai_image_model)
        except (AttributeError, ValueError):
            measured_cost = getattr(self.settings, "openai_image_fallback_cost_usd", Decimal("0.040"))
        try:
            async with async_session_maker() as session:
                await log_openai_response(
                    session,
                    settings=self.settings,
                    response=response,
                    user_id=customer_id or 0,
                    model_name=self.settings.openai_image_model,
                    operation="menu_dish_image",
                    product_type=product_type,
                    order_id=order_id,
                    cost_usd=Decimal(measured_cost),
                    details={
                        "size": self.settings.openai_image_size,
                        "quality": self.settings.openai_image_quality,
                    },
                )
        except Exception:
            logger.exception("Failed to persist AI image cost")

        if not response.data:
            raise NoImageReturned("Image API returned no image")
        image = response.data[0]
        if image.b64_json:
            try:
                payload = base64.b64decode(image.b64_json, validate=True)
            except ValueError as exc:
                raise NoImageReturned("Image API returned invalid base64") from exc
        elif image.url:
            result = await self.http_client.get(image.url)
            result.raise_for_status()
            payload = result.content
        else:
            raise NoImageReturned("Image API returned neither image bytes nor URL")

        if destination is not None:
            return self._save_verified_jpeg(payload, destination)
        return payload

    @staticmethod
    def _save_verified_png(payload: bytes, destination: Path) -> Path:
        """Keep provider alpha for child menus without another image request.

        An opaque legacy/provider result is retained for local foreground
        extraction; never lie about or synthesize missing food pixels.
        """
        if len(payload) < 1000:
            raise ValueError("Image data is too small")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary=destination.with_suffix(destination.suffix+".tmp")
        try:
            with Image.open(io.BytesIO(payload)) as source:
                source.load()
                if source.width<512 or source.height<512:
                    raise ValueError("Image resolution is too low for print")
                photo=ImageOps.exif_transpose(source).convert("RGBA")
                alpha=photo.getchannel("A")
                if not alpha.getbbox():
                    raise ValueError("Image is entirely transparent")
                photo.save(temporary,"PNG",compress_level=3)
            os.replace(temporary,destination)
        finally:
            temporary.unlink(missing_ok=True)
        return destination

    @staticmethod
    def _save_verified_jpeg(payload: bytes, destination: Path) -> Path:
        if len(payload) < 1000:
            raise ValueError("Image data is too small")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        try:
            with Image.open(io.BytesIO(payload)) as source:
                source.load()
                if source.width < 512 or source.height < 512:
                    raise ValueError("Image resolution is too low for print")
                photo = ImageOps.exif_transpose(source).convert("RGB")
                photo.save(temporary, "JPEG", quality=94, subsampling=0)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return destination
