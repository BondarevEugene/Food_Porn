"""Kitchen adventure menus built from fixed cartoon art and saved food images."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.database.models import ItemCategory
from app.services.kids_menu import THEMES, kids_text, theme_art, validate_kids_items
from app.services.menu_wizard import display_dish_title, is_cocoa_drink


def _font(size: int, bold: bool = False):
    filename = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(filename, size)
    except OSError:
        return ImageFont.load_default(size=size)


def _center(draw, text, box, size, color, *, bold=False, lines=2):
    x0, y0, x1, y1 = box
    for font_size in range(size, max(16, size // 2) - 1, -max(1, size // 12)):
        font = _font(font_size, bold)
        chunks = [""]
        for word in text.split():
            test = (chunks[-1] + " " + word).strip()
            if chunks[-1] and draw.textlength(test, font=font) > x1 - x0:
                chunks.append(word)
            else:
                chunks[-1] = test
        wrapped = "\n".join(chunks)
        bounds = draw.multiline_textbbox((0, 0), wrapped, font=font, align="center")
        if len(chunks) <= lines and bounds[2] - bounds[0] <= x1 - x0 and bounds[3] - bounds[1] <= y1 - y0:
            break
    else:
        font = _font(max(16, size // 2), bold)
        wrapped = " ".join(text.split())
        while wrapped and draw.textlength(wrapped + "…", font=font) > x1 - x0:
            wrapped = wrapped[:-1]
        wrapped += "…"
        bounds = draw.textbbox((0, 0), wrapped, font=font)
    draw.multiline_text(
        ((x0 + x1 - bounds[2] - bounds[0]) / 2, (y0 + y1 - bounds[3] - bounds[1]) / 2),
        wrapped, fill=color, font=font, align="center",
    )


def _drink(item) -> bool:
    return item.category == ItemCategory.DRINK or (
        item.category == ItemCategory.MAIN and is_cocoa_drink(item.title)
    )


def _mix(color, amount):
    return tuple(round(v * amount) for v in ImageColor.getrgb(color))


def _backdrop(art, size, theme, dark, accent):
    """One continuous illustrated page, with no opaque header/card containers."""
    width, height = size
    base = ImageOps.fit(art, size, Image.Resampling.LANCZOS, centering=(.72, .43))
    base = base.filter(ImageFilter.GaussianBlur(max(2, width / 135)))
    base = Image.blend(base, Image.new("RGB", size, _mix(dark, .58)), .73)

    hero_height = round(height * (.43 if width > height else .35))
    hero = ImageOps.fit(art, (width, hero_height), Image.Resampling.LANCZOS,
                        centering=(.66, .02))
    # Fade the image into the same scene, rather than putting a narrow picture
    # inside a colored header. Protect title and captions with localized shading.
    mask = Image.new("L", (1, hero_height))
    mask.putdata([
        round(255 * max(0, min(1, (hero_height - y) / (hero_height * .38))))
        for y in range(hero_height)
    ])
    base.paste(hero, (0, 0), mask.resize((width, hero_height)))
    top = Image.new("L", (1, height))
    top.putdata([round(208 * max(0, 1 - y / (height * .21))) for y in range(height)])
    base.paste(Image.new("RGB", size, _mix(dark, .25)), (0, 0), top.resize(size))

    # World-specific decorative cues continue around the entire menu.
    layer = Image.new("RGBA", size)
    draw = ImageDraw.Draw(layer)
    rgb = ImageColor.getrgb(accent)
    unit = max(12, round(min(size) * .018))
    for index in range(8):
        y = round(height * (.43 + index * .07))
        x = unit * (1 + (index % 2))
        if theme == "kids_race":
            for side in (x, width - x - 2 * unit):
                draw.rectangle((side, y, side + unit, y + unit), fill=(*rgb, 75))
                draw.rectangle((side + unit, y + unit, side + 2 * unit, y + 2 * unit),
                               fill=(255, 255, 255, 60))
        elif theme in {"kids_ocean", "kids_lab"}:
            for side in (x, width - x - unit):
                draw.ellipse((side, y, side + unit, y + unit), outline=(*rgb, 100),
                             width=max(2, unit // 9))
        else:
            for side in (x, width - x - unit):
                draw.line((side, y + unit // 2, side + unit, y + unit // 2),
                          fill=(*rgb, 100), width=max(2, unit // 10))
                draw.line((side + unit // 2, y, side + unit // 2, y + unit),
                          fill=(*rgb, 100), width=max(2, unit // 10))
    base.paste(layer, (0, 0), layer)
    return base


def _food_disc(page, source, center, diameter):
    """Large food crops with a soft shadow, never white rectangular cards."""
    x, y = center
    radius = diameter // 2
    food = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"),
                        (diameter, diameter), Image.Resampling.LANCZOS, bleed=.02)
    # Gentle editorial grading for appetizing food; keep believable colors.
    food = ImageEnhance.Color(food).enhance(1.15)
    food = ImageEnhance.Contrast(food).enhance(1.07)
    food = ImageEnhance.Brightness(food).enhance(1.045)
    food = ImageEnhance.Sharpness(food).enhance(1.12)
    mask = Image.new("L", food.size)
    ImageDraw.Draw(mask).ellipse((1, 1, diameter - 2, diameter - 2), fill=255)
    # Keep the rounded edge clean without unnaturally stretching the food.
    mask = mask.filter(ImageFilter.GaussianBlur(max(1, diameter / 150)))
    draw = ImageDraw.Draw(page)
    pad = max(4, diameter // 30)
    draw.ellipse((x - radius - pad, y - radius, x + radius + pad, y + radius + pad * 2),
                 fill="#14202F")
    page.paste(food, (x - radius, y - radius), mask)


def _page(menu, size, items, art, theme, page_number, page_count):
    lang = menu.customer.language
    name, challenge, colors = THEMES[theme]
    dark, _, accent = colors
    width, height = size
    page = _backdrop(art, size, theme, dark, accent)
    draw = ImageDraw.Draw(page)
    m = round(width * .062)
    title = kids_text(lang, name)
    display_name = getattr(menu, "kids_display_name", None)
    subtitle = (kids_text(lang, ("Це твоє меню,", "Это твоё меню,", "This menu is for you,")) + f" {display_name}!"
                if display_name else kids_text(lang, ("Меню для тебе", "Меню для тебя", "A menu for you")))
    # Racing artwork places the hero on the right. Give the type its own
    # composition area and do not cover the face.
    text_right = round(width * .58) if theme == "kids_race" and width > height else width - m
    _center(draw, title, (m, round(height * .032), text_right, round(height * .145)),
            round(min(width * .058, height * .062)), "white", bold=True)
    _center(draw, subtitle, (m, round(height * .145), text_right, round(height * .193)),
            round(min(width * .031, height * .029)), "white", bold=False)

    max_cols = 3 if width > height else 2
    # Balanced last rows: fewer items get extra width and remain centered.
    cols = min(max_cols, len(items))
    if cols == 3 and len(items) == 4:
        cols = 2
    rows = (len(items) + cols - 1) // cols
    # The artwork continues behind the food, freeing a much larger area for
    # the actual menu. Six A3 items are large, rather than thumbnail tiles.
    grid_top = round(height * (.248 if width > height else .275))
    grid_bottom = round(height * .915)
    gap = round(min(width, height) * .014)
    row_height = (grid_bottom - grid_top - gap * (rows - 1)) // rows
    for row in range(rows):
        group = items[row * cols:(row + 1) * cols]
        col_width = (width - 2 * m - gap * (cols - 1)) // cols
        group_width = len(group) * col_width + (len(group) - 1) * gap
        origin = (width - group_width) // 2
        top = grid_top + row * (row_height + gap)
        caption_h = max(round(row_height * .17), round(width * .031))
        diameter = int(min(col_width * .96, (row_height - caption_h) * .99))
        for col, item in enumerate(group):
            left = origin + col * (col_width + gap)
            x = left + col_width // 2
            y = top + (row_height - caption_h) // 2
            with Image.open(item.image_path) as source:
                _food_disc(page, source, (x, y), diameter)
            caption_start = top + row_height - caption_h
            _center(draw, display_dish_title(item.title),
                    (left + gap // 4, caption_start, left + col_width - gap // 4,
                     top + row_height),
                    round(min(row_height * .12, col_width * .07)), "white", bold=True)
    footer = (m, round(height * .928), width - m, round(height * .980))
    footer_text = kids_text(lang, challenge)
    if page_count > 1:
        footer_text += f"  ·  {page_number}/{page_count}"
    draw.line((m, footer[1], width - m, footer[1]), fill=accent, width=max(3, gap // 8))
    _center(draw, footer_text, footer, round(min(width * .029, height * .026)),
            "white", bold=True, lines=2)
    return page


def render_kids_pdf(menu, directory: Path, theme: str) -> tuple[Path, Path, Path]:
    fmt = getattr(menu, "output_format", None) or "a3"
    if fmt == "mobile":
        size, paper, margin, per_page, suffix = (1080, 1920), (360, 640), 0, 4, "mobile"
    elif fmt == "a4":
        size, paper, margin, per_page, suffix = (2315, 3342), A4, 7 * mm, 6, "A4_home"
    else:
        size, paper, margin, per_page, suffix = (4961, 3508), (426 * mm, 303 * mm), 3 * mm, 6, "A3_print"

    items = sorted((i for i in menu.items if i.title != "—"), key=lambda i: (_drink(i), i.position, i.id))
    if not items:
        raise ValueError("Kids menu contains no items")
    validate_kids_items(items)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"food_porn_menu_{menu.id}_{suffix}.pdf"
    cover = directory / "preview_outside.jpg"
    inside = directory / "preview_inside.jpg"
    pdf = canvas.Canvas(str(path), pagesize=paper, pageCompression=1)
    pdf.setTitle(kids_text(menu.customer.language, THEMES[theme][0]))
    count = (len(items) + per_page - 1) // per_page
    with Image.open(theme_art(theme)) as source:
        art = source.convert("RGB")
    for i in range(count):
        with _page(menu, size, items[i * per_page:(i + 1) * per_page], art, theme, i + 1, count) as page:
            memory = BytesIO()
            if fmt == "a3":
                page.convert("CMYK").save(memory, "JPEG", quality=91, subsampling=0)
            else:
                page.save(memory, "JPEG", quality=90)
            memory.seek(0)
            pdf.drawImage(ImageReader(memory), margin, margin,
                          width=paper[0] - 2 * margin, height=paper[1] - 2 * margin)
            if fmt == "a3":
                for x in (margin, paper[0] - margin):
                    pdf.line(x, .5 * mm, x, 2.5 * mm)
                    pdf.line(x, paper[1] - 2.5 * mm, x, paper[1] - .5 * mm)
                for y in (margin, paper[1] - margin):
                    pdf.line(.5 * mm, y, 2.5 * mm, y)
                    pdf.line(paper[0] - 2.5 * mm, y, paper[0] - .5 * mm, y)
            pdf.showPage()
            if i < 2:
                page.thumbnail((920, 1200), Image.Resampling.LANCZOS)
                layer = Image.new("RGBA", page.size)
                draw = ImageDraw.Draw(layer)
                for y in range(130, page.height - 40, 160):
                    draw.text((page.width // 2 + 2, y + 2), "PREVIEW", anchor="mm",
                              font=_font(35, True), fill=(0, 0, 0, 155))
                    draw.text((page.width // 2, y), "PREVIEW", anchor="mm",
                              font=_font(35, True), fill=(255, 255, 255, 205))
                page.paste(layer, (0, 0), layer)
                page.save(cover if i == 0 else inside, "JPEG", quality=88)
                if count == 1:
                    page.save(inside, "JPEG", quality=88)
    pdf.save()
    return cover, inside, path
