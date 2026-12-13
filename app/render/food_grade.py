"""Menu food-photo grading, independent of portraits and page styling."""

from PIL import Image, ImageChops, ImageEnhance, ImageFilter


def _tone_table(theme: str) -> list[int]:
    # A soft S curve gives texture in the sauce and herbs, not a flat
    # brightness boost. Preserve almost-black and white points.
    strength = {"dark": 44, "light": 35, "color": 39}.get(theme, 35)
    table = []
    for value in range(256):
        level = value / 255
        offset = strength * (4 * level * (1 - level)) ** 2 * (2 * level - 0.76)
        table.append(min(255, max(0, round(value + offset))))
    return table


def _chroma_mask(rgb: Image.Image) -> Image.Image:
    hue, _, _ = rgb.convert("HSV").split()
    red, green, blue = rgb.split()
    high = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    low = ImageChops.darker(ImageChops.darker(red, green), blue)
    spread = ImageChops.subtract(high, low)
    # Prefer subtle colors to already vivid ones. Avoid a global orange cast:
    # warm amber gets less boost than herbs, red produce and berries.
    intensity = spread.point([min(255, c * 14, max(96, 300 - c)) for c in range(256)])
    highlights = high.point([max(100, min(255, (255 - c) * 12)) for c in range(256)])
    selective = hue.point([153 if 16 <= c <= 37 else 255 for c in range(256)])
    return ImageChops.multiply(ImageChops.multiply(intensity, highlights), selective)


def grade_food_photo(photo: Image.Image, theme: str) -> Image.Image:
    """Lift food midtones and recover color separation and crisp texture."""
    rgb = photo.convert("RGB")
    gray = rgb.convert("L")
    target = gray.point(_tone_table(theme))
    light = ImageChops.subtract(target, gray)
    shade = ImageChops.subtract(gray, target)
    toned = ImageChops.add(rgb, Image.merge("RGB", (light, light, light)))
    toned = ImageChops.subtract(toned, Image.merge("RGB", (shade, shade, shade)))
    toned = toned.filter(ImageFilter.UnsharpMask(radius=2, percent=72, threshold=4))
    clarity = toned.filter(ImageFilter.UnsharpMask(radius=9, percent=22, threshold=5))
    rich = ImageEnhance.Color(clarity).enhance(1.86 if theme == "dark" else 1.82)
    return Image.composite(rich, toned, _chroma_mask(toned))
