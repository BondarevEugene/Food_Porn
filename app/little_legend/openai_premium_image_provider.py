"""Opt-in OpenAI Images edit adapter for Little Legend premium illustrations.

Uses the child's authorized in-memory JPEG as image input, not a text-only
identity description. Never logs or persists the input photo or API key.
"""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass

import httpx

from app.little_legend.illustration_provider_receipts import IllustrationProviderResult
from app.little_legend.photo_provider_policy import (
    DEFAULT_PHOTO_MODEL,
    require_verified_openai_photo_project,
)
from app.little_legend.premium_batch_manifest import PremiumArtRequest
from app.little_legend.premium_private_reference import PrivatePremiumReference
from app.little_legend.premium_visual_contract import BookVisualPlan


@dataclass(frozen=True)
class OpenAIPremiumImageSettings:
    api_key: str
    project_id: str = ""
    model: str = DEFAULT_PHOTO_MODEL
    timeout_seconds: float = 180.0

    def __post_init__(self) -> None:
        if not self.api_key.strip() or not 10 <= self.timeout_seconds <= 300:
            raise ValueError("Premium image provider is not configured")


class OpenAIPremiumImageProvider:
    def __init__(self, settings: OpenAIPremiumImageSettings) -> None:
        self._settings = settings

    async def generate_premium_image(
        self, *, request: PremiumArtRequest, plan: BookVisualPlan,
        reference: PrivatePremiumReference,
    ) -> IllustrationProviderResult:
        require_verified_openai_photo_project(
            project_id=self._settings.project_id, model=self._settings.model,
        )
        if request.reference_id != reference.reference_id:
            raise PermissionError("Reference identity mismatch")
        if not reference.image_jpeg.startswith(bytes((255, 216, 255))):
            raise ValueError("Identity reference must be sanitized JPEG")
        cover = request.moment_id == "premium-cover"
        prompt = (
            "Create one premium illustrated children's storybook scene. "
            "Use the attached private child portrait only as an identity "
            "reference for the protagonist; do not paste the photograph, "
            "make a collage, or repeat the same pose. "
            "Keep the entire head visible with safe margins, no text, "
            "no watermark. Preserve consistent recognizable facial traits. "
            f"Genre: {plan.genre.value}. "
            f"Scene: {request.scene_description}. "
            f"Costume: {request.costume_direction}. "
            f"Environment: {request.background_direction}. "
            + (
                "Portrait front cover: show the hero in the story world with a familiar visual clue. "
                "Leave the top quarter free for independently typeset text. No scene spoilers."
                if cover else "Wide chapter illustration; show the character in action."
            )
        )
        if len(prompt.encode("utf-8")) > 10_000:
            raise ValueError("Reference illustration prompt exceeds request bound")
        async with httpx.AsyncClient(
            timeout=self._settings.timeout_seconds, trust_env=False, follow_redirects=False,
        ) as client:
            response = await client.post(
                "https://api.openai.com/v1/images/edits",
                headers={
                    "Authorization": f"Bearer {self._settings.api_key}",
                    "OpenAI-Project": self._settings.project_id,
                },
                data={
                    "model": self._settings.model,
                    "prompt": prompt,
                    "size": "1024x1536" if cover else "1536x1024",
                    "quality": "high" if cover else "medium",
                    "n": "1",
                },
                files={
                    "image": (
                        "identity.jpg", reference.image_jpeg, "image/jpeg",
                    ),
                },
            )
            response.raise_for_status()
            payload = response.json()
        images = payload.get("data")
        if not isinstance(images, list) or len(images) != 1:
            raise ValueError("Image provider returned no unique image")
        encoded = images[0].get("b64_json")
        if not isinstance(encoded, str) or not encoded:
            raise ValueError("Image provider returned no image bytes")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Image provider returned invalid image bytes") from exc
        return IllustrationProviderResult(image=data)
