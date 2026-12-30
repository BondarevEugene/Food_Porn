"""Controlled appearance choices shared by the Telegram review interface."""

PORTRAIT_FIDELITY = (
    "Preserve the person's natural build and visible body proportions, including head-to-shoulder "
    "ratio, neck, torso and hands. Do not slim, bulk up, reshape or normalize body type. "
    "If the reference is face-only, use plausible balanced adult proportions, not an invented extreme build. "
    "Avoid wide-angle distortion and oversized clothing; maintain believable anatomy and perspective. "
    "Preserve natural skin texture, lifelike contrast, rich natural color and image detail; "
    "no gray veil, washed-out filter or aggressive retouching."
)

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

# Twelve distinct, complete styling concepts. The pose remains the art director's
# responsibility so both scenes keep their own action and composition.
PRESETS = {
    "original": {"makeup": "original", "lipstick": "original", "eyes": "original", "hair": "original", "wardrobe": "original", "accessories": "original", "expression": "original", "lighting": "theme", "retouch": "none"},
    "natural": {"makeup": "natural", "lipstick": "nude", "eyes": "soft", "hair": "loose", "wardrobe": "casual", "color": "cream", "accessories": "minimal", "expression": "soft_smile", "lighting": "daylight", "retouch": "minimal"},
    "romantic": {"makeup": "nude", "lipstick": "pink", "eyes": "soft", "hair": "waves", "wardrobe": "romantic", "color": "pastel", "accessories": "minimal", "expression": "romantic", "lighting": "soft", "retouch": "minimal"},
    "classic": {"makeup": "natural", "lipstick": "nude", "eyes": "defined", "hair": "bun", "wardrobe": "classic", "color": "cream", "accessories": "pearls", "expression": "serene", "lighting": "soft", "retouch": "minimal"},
    "evening": {"makeup": "evening", "lipstick": "berry", "eyes": "defined", "hair": "waves", "wardrobe": "evening", "color": "black", "accessories": "elegant", "expression": "confident", "lighting": "candlelight", "retouch": "editorial"},
    "glamour": {"makeup": "glamour", "lipstick": "red", "eyes": "defined", "hair": "curls", "wardrobe": "evening", "color": "emerald", "accessories": "elegant", "expression": "confident", "lighting": "cinematic", "retouch": "editorial"},
    "paris": {"makeup": "natural", "lipstick": "red", "eyes": "soft", "hair": "waves", "wardrobe": "classic", "color": "black", "accessories": "minimal", "expression": "smile", "lighting": "daylight", "retouch": "minimal"},
    "linen": {"makeup": "none", "lipstick": "natural", "eyes": "natural", "hair": "loose", "wardrobe": "casual", "color": "white", "accessories": "none", "expression": "serene", "lighting": "daylight", "retouch": "minimal"},
    "business": {"makeup": "nude", "lipstick": "nude", "eyes": "defined", "hair": "straight", "wardrobe": "business", "color": "navy", "accessories": "minimal", "expression": "confident", "lighting": "soft", "retouch": "minimal"},
    "retro": {"makeup": "retro", "lipstick": "red", "eyes": "defined", "hair": "curls", "wardrobe": "classic", "color": "red", "accessories": "pearls", "expression": "smile", "lighting": "golden", "retouch": "editorial"},
    "golden": {"makeup": "nude", "lipstick": "pink", "eyes": "soft", "hair": "waves", "wardrobe": "romantic", "color": "cream", "accessories": "minimal", "expression": "soft_smile", "lighting": "golden", "retouch": "minimal"},
    "chic": {"makeup": "smoky", "lipstick": "nude", "eyes": "smoky", "hair": "ponytail", "wardrobe": "classic", "color": "black", "accessories": "none", "expression": "confident", "lighting": "cinematic", "retouch": "editorial"},
}

# Keep titles separate from individual option labels.
PRESET_LABELS = {
    "original": ("📷 Как на фото", "📷 Як на фото", "📷 As in photo"),
    "natural": ("🌿 Естественная красота", "🌿 Природна краса", "🌿 Natural beauty"),
    "romantic": ("🌸 Романтика", "🌸 Романтика", "🌸 Romance"),
    "classic": ("💎 Тихая роскошь", "💎 Тиха розкіш", "💎 Quiet luxury"),
    "evening": ("🌙 Вечерняя элегантность", "🌙 Вечірня елегантність", "🌙 Evening elegance"),
    "glamour": ("✨ Красная дорожка", "✨ Червона доріжка", "✨ Red carpet"),
    "paris": ("🥐 Парижский шик", "🥐 Паризький шик", "🥐 Parisian chic"),
    "linen": ("☀️ Льняное утро", "☀️ Лляний ранок", "☀️ Linen morning"),
    "business": ("🖋 Деловой стиль", "🖋 Діловий стиль", "🖋 Business style"),
    "retro": ("🎞 Винтаж", "🎞 Вінтаж", "🎞 Vintage"),
    "golden": ("🌅 Золотой час", "🌅 Золота година", "🌅 Golden hour"),
    "chic": ("🖤 Модный минимализм", "🖤 Модний мінімалізм", "🖤 Modern chic"),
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
        "Use tasteful clothing and do not alter body shape. " + PORTRAIT_FIDELITY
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
