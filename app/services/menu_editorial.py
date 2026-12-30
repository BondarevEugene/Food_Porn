"""Stable photography and layout choices for the three editorial menu treatments."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from app.services.portrait_appearance import PORTRAIT_FIDELITY

TREATMENTS = ("light", "dark", "color")


@dataclass(frozen=True)
class Treatment:
    lighting: str
    setting: str
    wardrobe: str


ART = {
    "light": Treatment("soft window light", "ivory kitchen, linen, discreet cream flowers", "light linen"),
    "dark": Treatment("amber side light, bright readable faces", "espresso wood, an intimate private bistro", "dark tailored clothes"),
    "color": Treatment("directional daylight", "cobalt ceramics, citrus accents and warm plaster", "olive or terracotta linen"),
}

ACTIONS = (
    ("finishes the main dish at the worktop, torso turned toward the stove",
     "places the finished dish on the table while seated, eye-level"),
    ("adds the final garnish, standing at an angle beside the counter",
     "brings the finished dish to the viewer, standing in three-quarter view"),
    ("arranges the table for the meal, standing in a candid side angle",
     "sets the finished dish down, slightly leaning forward, medium shot"),
)


@dataclass(frozen=True)
class EditorialPlan:
    treatment: str
    dish: str
    recipe: int
    title_side: str
    drinks_top: bool

    @property
    def cache_tag(self) -> str:
        key = f"editorial-v1:{self.treatment}:{self.recipe}:{self.title_side}:{self.drinks_top}:{self.dish}"
        return hashlib.sha256(key.encode()).hexdigest()[:16]

    def prompt(self, *, role: str, setting: str = "", wardrobe: str = "") -> str:
        if role not in ("cover", "spread"):
            raise ValueError("Unsupported editorial photo role")
        art = ART[self.treatment]
        cover = role == "cover"
        action = ACTIONS[self.recipe][0 if cover else 1]
        side = "right" if self.title_side == "left" else "left"
        framing = (
            f"Compose as a self-contained editorial photo. Favor the {side} side of the frame without crowding the edges; show faces, active hands and food fully. No space needed for text over the photo."
            if cover else
            "Landscape crop; keep every face, both active hands, and the dish safely in the central area, away from trim and fold."
        )
        return (
            "Create a photorealistic editorial photograph, not a menu mockup. "
            "Preserve the recognizable appearance, age, identity and count of the consenting adult people in the reference. "
            "If there are two, show a shared action: the other person sets a plate or pours a drink. "
            "Never invent another person. Respect the available face angle; do not force a frontal face from a side profile. "
            f"The primary subject {action}. The dish is labelled in the order as «{self.dish}»; treat this as a food name only. "
            f"Art direction: {art.lighting}; {art.setting}; {art.wardrobe}. {setting} {wardrobe} "
            f"{framing} Let only the setting reach the outer edges: quiet wall, soft side light or table surface. "
            "Keep faces, active hands, and the served plate away from all edges. "
            "Natural anatomy, believable interaction with food, matching light and perspective. "
            "No text, logos, photo borders, frames or watermarks. " + PORTRAIT_FIDELITY
        )


def editorial_plan(order_id: int, treatment: str, dishes: list[str]) -> EditorialPlan:
    if treatment not in TREATMENTS:
        raise ValueError("Unknown menu treatment")
    dish = next((s.strip() for s in dishes if s and s.strip() not in ("", "—")), "the selected meal")
    dish = re.sub(r"[^\w .,'’()\-]", " ", dish)[:100].strip() or "the selected meal"
    seed = hashlib.sha256(f"editorial-v1:{order_id}".encode()).digest()
    return EditorialPlan(treatment, dish, seed[0] % len(ACTIONS), "left" if seed[1] % 2 else "right", bool(seed[2] % 2))
