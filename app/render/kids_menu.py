"""Kitchen adventure menus built from fixed cartoon art and saved food images."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.database.models import ItemCategory
from app.services.kids_menu import THEMES, kids_text, theme_art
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


def _place(image: Image.Image, source: Image.Image, box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    fitted = ImageOps.contain(source, (x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
    image.paste(fitted, (x0 + (x1 - x0 - fitted.width) // 2, y0 + (y1 - y0 - fitted.height) // 2))


def _page(menu, size, items, art, theme, page_number, page_count):
    lang = menu.customer.language
    name, challenge, colors = THEMES[theme]
    dark, paper, accent = colors
    width, height = size
    cols = 1 if width / height < .65 else 2
    m = round(width * .048)
    page = Image.new("RGB", size, ImageColor.getrgb(paper))
    draw = ImageDraw.Draw(page)
    draw.rounded_rectangle((m // 3, m // 3, width - m // 3, height - m // 3),
                           radius=max(10, m // 2), outline=dark, width=max(2, m // 20))
    hero_top, hero_bottom = round(height * .12), round(height * .345)
    hero_box = (m, hero_top, width - m, hero_bottom)
    draw.rounded_rectangle(hero_box, radius=m // 4, fill=dark)
    _place(page, art, hero_box)
    title = kids_text(lang, name)
    display_name = getattr(menu, "kids_display_name", None)
    subtitle = (kids_text(lang, ("Це твоє меню,", "Это твоё меню,", "This menu is for you,")) + f" {display_name}!"
                if display_name else kids_text(lang, ("Меню для тебе", "Меню для тебя", "A menu for you")))
    _center(draw, title, (m, m // 3, width - m, round(height * .075)),
            round(width * .05), dark, bold=True)
    _center(draw, subtitle, (m, round(height * .075), width - m, hero_top),
            round(width * .033), dark)

    grid_top, grid_bottom = round(height * .37), round(height * .88)
    gap = round(min(width, height) * .018)
    cell_width = (width - 2 * m - gap * (cols - 1)) // cols
    cell_height = (grid_bottom - grid_top - gap) // 2
    for index, item in enumerate(items):
        row, col = divmod(index, cols)
        left = m + col * (cell_width + gap)
        top = grid_top + row * (cell_height + gap)
        right, bottom = left + cell_width, top + cell_height
        draw.rounded_rectangle((left, top, right, bottom), radius=gap // 2,
                               fill="white", outline=dark, width=max(2, gap // 14))
        img_bottom = top + round(cell_height * .73)
        with Image.open(item.image_path) as source:
            _place(page, ImageOps.exif_transpose(source).convert("RGB"),
                   (left + gap // 2, top + gap // 4, right - gap // 2, img_bottom))
        caption_top = img_bottom
        if _drink(item):
            caption_top += round(cell_height * .07)
            _center(draw, kids_text(lang, ("НАПІЙ", "НАПИТОК", "DRINK")),
                    (left, img_bottom, right, caption_top),
                    round(cell_height * .055), dark, bold=True, lines=1)
        _center(draw, display_dish_title(item.title),
                (left + gap // 3, caption_top, right - gap // 3, bottom - gap // 6),
                round(min(cell_height * .095, cell_width * .075)), dark, bold=True)
    footer = (m, round(height * .903), width - m, round(height * .966))
    draw.rounded_rectangle(footer, radius=max(8, gap), fill=accent)
    footer_text = "• " + kids_text(lang, challenge)
    if page_count > 1:
        footer_text += f"  ·  {page_number}/{page_count}"
    _center(draw, footer_text, footer, round(min(width * .032, height * .035)),
            dark if theme == "kids_space" else "white", bold=True, lines=2)
    return page


def render_kids_pdf(menu, directory: Path, theme: str) -> tuple[Path, Path, Path]:
    fmt = getattr(menu, "output_format", None) or "a3"
    if fmt == "mobile":
        size, paper, margin, per_page, suffix = (1080, 1920), (360, 640), 0, 2, "mobile"
    elif fmt == "a4":
        size, paper, margin, per_page, suffix = (2315, 3342), A4, 7 * mm, 4, "A4_home"
    else:
        size, paper, margin, per_page, suffix = (4961, 3508), (426 * mm, 303 * mm), 3 * mm, 4, "A3_print"

    items = sorted((i for i in menu.items if i.title != "—"), key=lambda i: (_drink(i), i.position, i.id))
    if not items:
        raise ValueError("Kids menu contains no items")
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
