"""Controlled appearance choices shared by the Telegram review interface."""

OPTIONS = {
    "makeup": ("original", "none", "natural", "nude", "evening", "glamour", "smoky", "retro"),
    "lipstick": ("original", "natural", "pink", "red", "berry", "nude"),
    "eyes": ("original", "natural", "soft", "defined", "smoky"),
    "hair": ("original", "loose", "straight", "waves", "curls", "bun", "ponytail"),
    "wardrobe": ("original", "theme", "casual", "classic", "evening", "romantic", "business"),
    "color": ("theme", "white", "black", "cream", "red", "pastel", "emerald", "navy"),
    "accessories": ("original", "none", "minimal", "elegant", "pearls"),
    "expression": ("original", "soft_smile", "smile", "romantic", "confident", "serene"),
    "pose": ("theme", "seated", "standing", "cooking", "holding_cup", "holding_glass"),
    "lighting": ("theme", "daylight", "soft", "golden", "candlelight", "cinematic"),
    "retouch": ("none", "minimal", "editorial"),
}

PRESETS = {
    "original": {"makeup": "original", "hair": "original", "wardrobe": "original"},
    "natural": {"makeup": "natural", "retouch": "minimal", "lighting": "soft"},
    "evening": {"makeup": "evening", "wardrobe": "evening", "lighting": "candlelight"},
    "romantic": {"makeup": "nude", "hair": "waves", "wardrobe": "romantic"},
    "classic": {"makeup": "natural", "wardrobe": "classic", "accessories": "minimal"},
}


def build_appearance_prompt(choices: dict[str, str], note: str = "") -> str:
    if len(note) > 300:
        raise ValueError("Appearance note exceeds 300 characters")
    for key, value in choices.items():
        if key not in OPTIONS or value not in OPTIONS[key]:
            raise ValueError("Unknown appearance option")
    details = "; ".join(f"{key}: {value}" for key, value in sorted(choices.items()))
    return (
        f"Appearance preferences: {details}. Additional preference: {note}. "
        "Preserve identity, age, facial proportions and natural skin texture. "
        "Keep the face visible and maintain the menu art direction. "
        "Use tasteful clothing and do not alter body shape."
    )


def automatic_appearance(meal: str, mood: str, role: str) -> dict[str, str]:
    """Deterministic art direction, shared with the customer summary."""
    evening = meal == "dinner"
    festive = mood in ("festive", "sensual")
    return {
        "makeup": "evening" if evening and festive else "natural",
        "lipstick": "red" if festive else "nude",
        "eyes": "defined" if festive else "soft",
        "hair": "original",
        "wardrobe": "theme",
        "color": "theme",
        "accessories": "minimal",
        "expression": "soft_smile",
        "pose": "standing" if role == "cover" else ("holding_glass" if evening else "cooking"),
        "lighting": "candlelight" if evening else "daylight",
        "retouch": "minimal",
    }
