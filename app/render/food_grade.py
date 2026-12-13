"""Menu food-photo grading, independent of portraits and page styling."""

from PIL import Image, ImageChops, ImageEnhance, ImageFilter


def _tone_table(theme: str) -> list[int]:
    # A soft S curve gives texture in the sauce and herbs, not a flat
    # brightness boost. Preserve the white and black points.
    strength = {"dark": 39, "light": 29, "color": 34}.get(theme, 29)
    table = []
    for value in range(256):
        level = value / 255
        offset = strength * (4 * level * (1 - level)) ** 2 * (2 * level - 0.82)
        table.append(min(255, max(0, round(value + offset))))
    return table


def grade_food_photo(photo: Image.Image, theme: str) -> Image.Image:
    """Restore depth and appetizing color while keeping whites neutral."""
    rgb = photo.convert("RGB")
    gray = rgb.convert("L")
    target = gray.point(_tone_table(theme))
    light = ImageChops.subtract(target, gray)
    shade = ImageChops.subtract(gray, target)
    toned = ImageChops.add(rgb, Image.merge("RGB", (light, light, light)))
    toned = ImageChops.subtract(toned, Image.merge("RGB", (shade, shade, shade)))
    toned = toned.filter(ImageFilter.UnsharpMask(radius=2, percent=70, threshold=4))

    red, green, blue = toned.split()
    high = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    low = ImageChops.darker(ImageChops.darker(red, green), blue)
    spread = ImageChops.subtract(high, low)
    # Give muted ingredients more color than already strong reds/oranges.
    # Respect nearly clipped highlights and leave neutral crockery neutral.
    weight = spread.point([max(130, 255 - c // 2) for c in range(256)])
    protection = high.point([max(115, min(255, (255 - c) * 15)) for c in range(256)])
    mask = ImageChops.multiply(weight, protection)
    rich = ImageEnhance.Color(toned).enhance(1.55 if theme == "dark" else 1.46)
    return Image.composite(rich, toned, mask)
