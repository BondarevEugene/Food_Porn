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
from app.little_legend.likeness_review import COVER
from app.little_legend.premium_batch_manifest import PremiumArtRequest
from app.little_legend.premium_private_reference import PrivatePremiumReference
from app.little_legend.premium_visual_contract import BookVisualPlan

SUPPORTED_PREMIUM_IMAGE_MODELS = frozenset({"gpt-image-2.6-sunburst", "gpt-image-2.6-flare"})

_STORYBOOK_ART_DIRECTION = (
    "Original feature-animation-style 3D storybook illustration, with hand-painted textures, "
    "soft volume, matte materials and expressive, believable proportions. "
    "Keep the head proportional to the shoulders, torso and limbs for the hero's apparent age, "
    "and preserve the reference's natural eye size as well as shape and spacing. "
    "Put expressiveness into the gaze, brows and gesture, not an enlarged head or eyes. "
    "Avoid chibi, toddler-like body proportions on older children, and doll-like eyes. "
    "Keep the face fully illustrated in the same medium as the character and world: "
    "no pasted face, photoreal skin patch, face-swap seam or generic doll face. "
    "Hero, props and setting share a coherent light direction, shadows and texture. "
)


@dataclass(frozen=True)
class OpenAIPremiumImageSettings:
    api_key: str
    model: str = "gpt-image-2.6-sunburst"
    timeout_seconds: float = 180.0

    def __post_init__(self) -> None:
        if self.model not in SUPPORTED_PREMIUM_IMAGE_MODELS:
            raise ValueError("Unsupported premium image model")
        if not self.api_key.strip() or not 10 <= self.timeout_seconds <= 300:
            raise ValueError("Premium image provider is not configured")


class OpenAIPremiumImageProvider:
    def __init__(self, settings: OpenAIPremiumImageSettings) -> None:
        self._settings = settings

    async def generate_premium_image(
        self, *, request: PremiumArtRequest, plan: BookVisualPlan,
        reference: PrivatePremiumReference,
    ) -> IllustrationProviderResult:
        if request.reference_id != reference.reference_id:
            raise PermissionError("Reference identity mismatch")
        if not reference.image_jpeg.startswith(bytes((255, 216, 255))):
            raise ValueError("Identity reference must be sanitized JPEG")
        cover = request.moment_id == COVER
        identity = (
            "The attached parent-approved cover drawing is the only character reference. "
            "Keep the approved character design and rendering style consistent. "
            "Draw the same hero in the scene, recognizably the same person in a new pose "
            "and with a natural expression for what is happening. Do not reuse the cover composition. "
            if reference.approved_illustration else
            "The attached private portrait is an identity reference, not an image to paste. "
            "Redraw the same person as a storybook character, at the same apparent age. "
        )
        composition = (
            "Vertical cover, one main hero, face clearly visible and large enough to recognize. "
            "Leave clean space above for the title and keep the entire head inside the safe area. "
            if cover else
            "Horizontal chapter illustration composed as a panoramic picture-book spread. "
            "Show the hero making the story moment happen through a gesture or interaction, not posing. "
            "Use a clear story focal point, foreground, middle distance and background. "
            "Keep the identifiable face and important action off the centre fold. "
            "Put quiet scenery at the centre fold and reserve a calm area for separately typeset prose. "
            "Keep the entire head inside the frame and avoid tiny faces. "
        )
        prompt = (
            "Create one premium illustrated children's storybook image. "
            f"{identity}{_STORYBOOK_ART_DIRECTION}"
            "Preserve stable likeness: face shape, eye shape and spacing, nose, smile shape, "
            "hairline and distinctive visible features. Do not invent a substitute face, age up, "
            "or smooth the person into a generic character. Style, pose, clothing and setting can change. "
            f"{composition}"
            "Do not make a collage, copy a photograph, or add lettering or a watermark. "
            f"Genre: {plan.genre.value}. "
            f"Scene: {request.scene_description}. "
            f"Costume: {request.costume_direction}. "
            f"Environment: {request.background_direction}."
        )
        async with httpx.AsyncClient(
            timeout=self._settings.timeout_seconds,
        ) as client:
            response = await client.post(
                "https://api.openai.com/v1/images/edits",
                headers={
                    "Authorization": f"Bearer {self._settings.api_key}",
                },
                data={
                    "model": self._settings.model,
                    "prompt": prompt,
                    "size": "1024x1536" if cover else "1536x1024",
                    "quality": "high" if cover else "medium",
                    "output_format": "jpeg",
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
