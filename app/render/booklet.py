"""
==========================================================
FOOD_PORN

Module: A3 Booklet Renderer
Layer: Rendering

Responsibilities:
    - Compose outside and inside folded A3 artwork
    - Blend customer and food photography into the design
    - Export Telegram previews and print-ready PDF files
==========================================================
"""

from __future__ import annotations

import colorsys
import textwrap
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.database.models import FileKind, ItemCategory, Language, Menu
from app.locales.messages import t
from app.render.caption import caption_height, caption_layout
from app.render.food_grade import grade_food_photo
from app.render.kids_menu import render_kids_pdf
from app.services.kids_menu import kids_theme
from app.services.menu_art_directions import BY_CODE, choose_direction
from app.services.menu_editorial import TREATMENTS
from app.services.menu_living_scene import plan_living_scene
from app.services.menu_playful_payment import RULES, playful_prices
from app.services.menu_wizard import (
    MEAL_FULL_DAY,
    display_dish_title,
    is_cocoa_drink,
)


def _cover_dedication(meal: str | None, language: str) -> tuple[str, str, str, str]:
    meal = meal or "dinner"
    meals = {
        "ru": {"breakfast": "каждый завтрак", "lunch": "каждый обед", MEAL_FULL_DAY: "каждое блюдо"},
        "uk": {"breakfast": "кожен сніданок", "lunch": "кожен обід", MEAL_FULL_DAY: "кожну страву"},
        "en": {"breakfast": "every breakfast", "lunch": "every lunch", MEAL_FULL_DAY: "every dish"},
    }
    if language == "uk":
        subject = meals["uk"].get(meal, "кожну вечерю")
        return (
            "Душе моя,", f"{subject} я готую з любов’ю та ніжністю до тебе.",
            "І це лише найпростіший прояв моєї любові.", "Смачного!",
        )
    if language == "en":
        subject = meals["en"].get(meal, "every dinner")
        return (
            "My love,", f"I make {subject} for you with love and tenderness.",
            "And that is just the simplest way I show my love.", "Enjoy your meal.",
        )
    subject = meals["ru"].get(meal, "каждый ужин")
    return (
        "Душа моя,", f"{subject} я готовлю с любовью и трепетом к тебе.",
        "И это лишь самое простое моё проявление любви.", "Приятного аппетита.",
    )


@dataclass(frozen=True)
class RenderedFiles:
    outside_preview: Path
    inside_preview: Path
    print_pdf: Path

    def as_mapping(self) -> dict[FileKind, Path]:
        return {
            FileKind.PREVIEW_OUTSIDE: self.outside_preview,
            FileKind.PREVIEW_INSIDE: self.inside_preview,
            FileKind.PRINT_PDF: self.print_pdf,
        }


def menu_render_snapshot(menu: Menu) -> SimpleNamespace:
    """Freeze ORM values on the async side before sending the PDF job to a thread.

    A renderer must never cause SQLAlchemy lazy loading or DB IO from the
    Pillow/ReportLab worker thread.
    """
    customer = menu.customer
    meal = getattr(menu, "meal_period", None)
    scene = (
        plan_living_scene(
            meal=meal,
            mood=getattr(menu, "menu_mood", "romantic")
            if getattr(menu, "menu_mood", "romantic") in ("family", "romantic", "sensual", "festive", "playful")
            else "romantic",
            order_seed=getattr(menu, "design_seed", None) or menu.id,
            treatment=menu.visual_style if getattr(menu, "visual_style", None) in TREATMENTS else None,
        )
        if meal in ("breakfast", "lunch", "dinner") else None
    )
    return SimpleNamespace(
        id=menu.id,
        cover_photo_path=menu.cover_photo_path,
        spread_photo_path=menu.spread_photo_path,
        meal_period=menu.meal_period,
        output_format=getattr(menu, "output_format", None),
        kids_theme=kids_theme(menu),
        kids_display_name=getattr(menu, "kids_display_name", None),
        visual_style=scene.visual_theme if scene else getattr(menu, "visual_style", "dark"),
        design_seed=getattr(menu, "design_seed", menu.id),
        design_preset=scene.art_direction if scene else getattr(menu, "design_preset", None),
        customer=SimpleNamespace(
            name=customer.name,
            language=customer.language,
        ),
        items=[
            SimpleNamespace(
                id=item.id,
                title=item.title,
                # Repair the old free-list classification for print/reprint
                # without altering the paid order, saved artwork or pricing.
                category=(
                    ItemCategory.DRINK
                    if item.category == ItemCategory.MAIN and is_cocoa_drink(item.title)
                    else item.category
                ),
                position=item.position,
                image_path=item.image_path,
                meal_slot=item.meal_slot,
            )
            for item in menu.items
        ],
    )


@dataclass(frozen=True)
class PhotoGridPlan:
    columns: int
    card_width: int
    photo_height: int
    title_heights: tuple[int, ...]
    payment_height: int
    gap: int
    font_size: int
    split_words: bool = False

    def row_height(self, row: int) -> int:
        return self.photo_height + self.title_heights[row] + self.payment_height

    def row_offset(self, row: int) -> int:
        return sum(self.row_height(i) + self.gap for i in range(row))

    @property
    def total_height(self) -> int:
        return self.row_offset(len(self.title_heights)) - self.gap


class BookletRenderer:
    DPI = 300
    TRIM_W_MM = 420
    TRIM_H_MM = 297
    BLEED_MM = 3

    BG = (20, 17, 17)
    PANEL = (31, 27, 26)
    GOLD = (214, 171, 92)
    CREAM = (244, 232, 211)
    MUTED = (182, 169, 151)

    # Restaurant Edition palettes. The existing dark look remains the default
    # until a customer-facing style selector persists a choice on the order.
    PALETTES = {
        "dark": ((10, 11, 14), (17, 19, 23), (218, 184, 126), (249, 243, 232), (182, 177, 167)),
        "light": ((248, 246, 240), (255, 253, 248), (103, 95, 73), (38, 39, 35), (107, 105, 96)),
        "color": ((255, 247, 239), (255, 252, 246), (174, 49, 83), (47, 43, 39), (114, 133, 75)),
    }

    EDITORIAL_PALETTES = {
        "light": ((250, 245, 238), (253, 247, 240), (108, 86, 68), (57, 44, 36), (127, 100, 85)),
        "dark": ((21, 14, 11), (27, 17, 12), (224, 175, 111), (252, 231, 207), (177, 146, 122)),
        "color": ((252, 241, 223), (252, 242, 225), (20, 54, 103), (29, 44, 66), (157, 75, 33)),
    }

    def _apply_style(self, menu: Menu) -> None:
        style = str(getattr(menu, "visual_style", "dark") or "dark").lower()
        self.style = style if style in self.PALETTES else "dark"
        seed = getattr(menu, "design_seed", None) or getattr(menu, "id", 0)
        preset = getattr(menu, "design_preset", None)
        direction = BY_CODE.get(preset) if preset else None
        if direction is None or direction.theme != self.style:
            direction = choose_direction(self.style, seed)
        self.direction = direction
        self.layout_variant = (int(direction.code[-2:]) - 1) % 5
        self.BG, self.PANEL, self.GOLD, self.CREAM, self.MUTED = self.PALETTES[self.style]
        if getattr(menu, "editorial_plan", None):
            self.BG, self.PANEL, self.GOLD, self.CREAM, self.MUTED = self.EDITORIAL_PALETTES[self.style]
            return
        # Preserve the established dark fallback for old orders and fixtures.
        if style not in self.PALETTES:
            return
        # Each direction gets a deterministic color family, rather than merely
        # reusing one of three theme-wide palettes.
        index = int(direction.code[-2:]) - 1
        hue = ((index * 0.61803398875) + {"light": 0.08, "dark": 0.1, "color": 0.0}[self.style]) % 1
        def rgb(h: float, lightness: float, saturation: float) -> tuple[int, int, int]:
            return tuple(round(255 * value) for value in colorsys.hls_to_rgb(h, lightness, saturation))
        if self.style == "light":
            self.BG = rgb(hue, 0.967, 0.22)
            self.PANEL = rgb(hue, 0.987, 0.12)
            self.GOLD = rgb(hue, 0.35, 0.39)
            self.CREAM = (35, 35, 35)
            self.MUTED = rgb(hue, 0.43, 0.15)
        elif self.style == "dark":
            self.BG = rgb(hue, 0.068, 0.29)
            self.PANEL = rgb(hue, 0.105, 0.31)
            self.GOLD = rgb((hue + 0.11) % 1, 0.72, 0.53)
            self.CREAM = (248, 242, 231)
            self.MUTED = rgb(hue, 0.64, 0.12)
        else:
            self.BG = rgb(hue, 0.93, 0.53)
            self.PANEL = rgb((hue + 0.07) % 1, 0.975, 0.33)
            self.GOLD = rgb(hue, 0.35, 0.69)
            self.CREAM = (38, 35, 34)
            self.MUTED = rgb((hue + 0.3) % 1, 0.43, 0.29)

    def __init__(self, output_root: Path) -> None:
        self.output_root = output_root
        self.bleed = self._px(self.BLEED_MM)
        self.trim_w = self._px(self.TRIM_W_MM)
        self.trim_h = self._px(self.TRIM_H_MM)
        self.page_w = self.trim_w + 2 * self.bleed
        self.page_h = self.trim_h + 2 * self.bleed
        self.panel_w = self.trim_w // 2

    def render(self, menu: Menu) -> RenderedFiles:
        if theme := kids_theme(menu):
            return RenderedFiles(*render_kids_pdf(menu, self.output_root / str(menu.id), theme))
        if not menu.cover_photo_path or not menu.spread_photo_path:
            raise ValueError("Both customer photos are required")
        self._apply_style(menu)
        directory = self.output_root / str(menu.id)
        directory.mkdir(parents=True, exist_ok=True)

        output_format = getattr(menu, "output_format", None)
        if output_format == "mobile":
            return self._render_mobile(menu, directory)

        outside = self._new_page()
        inside = self._new_page()
        self._draw_outside(outside, menu)
        self._draw_inside(inside, menu)
        if output_format == "a4":
            return self._render_home(menu, directory, outside, inside)

        self._draw_print_marks(outside)
        self._draw_print_marks(inside)

        # Preserve the approved RGB appearance in the delivered PDF. An unmanaged
        # CMYK conversion produces a washed-out proof on phones and is not a
        # press-specific color separation. The print shop applies its own profile.

        outside_preview = directory / "preview_outside.jpg"
        inside_preview = directory / "preview_inside.jpg"
        self._save_preview(outside, outside_preview)
        self._save_preview(inside, inside_preview)

        pdf_path = directory / f"food_porn_menu_{menu.id}_A3_print.pdf"
        self._write_pdf(pdf_path, outside, inside, menu.id)
        return RenderedFiles(outside_preview, inside_preview, pdf_path)

    @staticmethod
    def _pdf_jpeg(image: Image.Image, *, quality: int) -> ImageReader:
        buffer = BytesIO()
        image.save(buffer, "JPEG", quality=quality, subsampling=0)
        buffer.seek(0)
        return ImageReader(buffer)

    def _render_home(self, menu: Menu, directory: Path, outside: Image.Image, inside: Image.Image) -> RenderedFiles:
        """Four portrait pages with an ordinary printer's safe white margin."""
        x0, y0 = self.bleed, self.bleed
        x1, x2, y1 = x0 + self.panel_w, x0 + self.trim_w, y0 + self.trim_h
        panels = (
            (outside, (x1, y0, x2, y1)),  # Front cover
            (inside, (x0, y0, x1, y1)),
            (inside, (x1, y0, x2, y1)),
            (outside, (x0, y0, x1, y1)),  # Dedication / back cover
        )
        pdf_path = directory / f"food_porn_menu_{menu.id}_A4_home.pdf"
        pdf = canvas.Canvas(str(pdf_path), pagesize=A4, pageCompression=1)
        pdf.setTitle(f"Food_Porn Menu {menu.id} — A4 Home")
        w, h = A4
        margin = 7 * mm
        for artwork, box in panels:
            with artwork.crop(box) as panel:
                pdf.drawImage(
                    self._pdf_jpeg(panel, quality=91), margin, margin,
                    width=w - 2 * margin, height=h - 2 * margin,
                    preserveAspectRatio=True, anchor="c",
                )
            pdf.showPage()
        pdf.save()
        outside_preview = directory / "preview_outside.jpg"
        inside_preview = directory / "preview_inside.jpg"
        with outside.crop(panels[0][1]) as cover:
            self._save_preview(cover, outside_preview)
        with inside.crop(panels[1][1]) as spread:
            self._save_preview(spread, inside_preview)
        return RenderedFiles(outside_preview, inside_preview, pdf_path)

    def _mobile_pages(self, menu: Menu):
        width, height, margin = 1080, 1920, 64
        center = width // 2
        lang = str(getattr(menu.customer.language, "value", menu.customer.language))
        heading = self._font(15, serif=True, bold=True)
        body = self._font(11, serif=True)
        small = self._font(9)
        prices = self._printed_prices(menu)
        title = self._menu_title(menu)
        x0, x1 = margin, width - margin

        def new_page(label: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
            page = Image.new("RGB", (width, height), self.PANEL)
            draw = ImageDraw.Draw(page)
            draw.rectangle((18, 18, width - 18, height - 18), outline=self.GOLD, width=2)
            self._fit_text(draw, label, (x0, 64, x1, 215), heading, self.GOLD, max_lines=2, align="center")
            draw.line((x0, 219, x1, 219), fill=self.GOLD, width=2)
            return page, draw

        def portrait(page: Image.Image, path: str, y: int, max_height: int) -> None:
            # Extend the scene naturally into spare space without cropping.
            self._paste_scene_background(
                page, Path(path), (20, y, width - 20, y + max_height),
                (42, y + 55, width - 42, y + max_height - 90),
            )

        cover, draw = new_page(title)
        portrait(cover, menu.cover_photo_path, 242, 1060)
        greeting, first, second, farewell = _cover_dedication(menu.meal_period, lang)
        for line, top, font in (
            (greeting, 1340, heading), (first, 1440, body),
            (second, 1600, body), (farewell, 1770, body),
        ):
            self._fit_text(draw, line, (x0, top, x1, top + 135), font, self.CREAM, max_lines=3, align="center")
        yield cover

        captions = {
            "ru": ("Блюда", "Напитки"), "uk": ("Страви", "Напої"), "en": ("Dishes", "Drinks"),
        }.get(lang, ("Блюда", "Напитки"))
        items = sorted((i for i in menu.items if i.title != "—"), key=lambda i: (i.position, i.id))
        for is_drink, label in enumerate(captions):
            section = [i for i in items if (i.category == ItemCategory.DRINK) == bool(is_drink)]
            for start in range(0, len(section), 2):
                page, draw = new_page(label)
                pair = section[start:start + 2]
                top = 300 if len(pair) == 1 else 258
                plan = self._plan_photo_rows(
                    draw, [display_dish_title(item.title) for item in pair],
                    columns=1, card_width=x1-x0, height=1840-top, gap=40,
                    title_pad=20, min_title=70, payment_height=80,
                    max_photo=965 if len(pair)==1 else 530, min_photo=220, title_width=x1-x0,
                )
                for row, item in enumerate(pair):
                    row_top = top + plan.row_offset(row)
                    with self._editorial_dish_image(Path(item.image_path), x1-x0, plan.photo_height) as food:
                        image_y = row_top + (plan.photo_height - food.height) // 2
                        page.paste(food, (center - food.width // 2, image_y))
                    title_top = row_top + plan.photo_height
                    title_bottom = title_top + plan.title_heights[row]
                    self._fit_card_title(
                        draw, display_dish_title(item.title), (x0, title_top, x1, title_bottom),
                        compact=True, centered=True, font_limit=plan.font_size,
                    )
                    payment = prices.get(item.id, "")
                    if payment:
                        self._fit_text(
                            draw, payment, (x0, title_bottom + 5, x1, title_bottom + plan.payment_height),
                            small, self.GOLD, max_lines=2, align="center",
                        )
                yield page

        rule_title, rules, note = RULES.get(lang, RULES["ru"])
        last, draw = new_page(rule_title.capitalize())
        portrait(last, menu.spread_photo_path, 242, 1090)
        for index, line in enumerate((*rules, note)):
            y = 1360 + 100 * index
            self._fit_text(draw, line, (x0, y, x1, y + 95), small, self.CREAM, max_lines=2, align="center")
        yield last

    def _render_mobile(self, menu: Menu, directory: Path) -> RenderedFiles:
        """Compose a tall, reflowed PDF from the saved scenes and dish photos."""
        pdf_path = directory / f"food_porn_menu_{menu.id}_mobile.pdf"
        size = (360, 640)  # 9:16; three source pixels per PDF point
        pdf = canvas.Canvas(str(pdf_path), pagesize=size, pageCompression=1)
        pdf.setTitle(f"Food_Porn Menu {menu.id} — Mobile")
        outside_preview = directory / "preview_outside.jpg"
        inside_preview = directory / "preview_inside.jpg"
        for index, page in enumerate(self._mobile_pages(menu)):
            with page:
                if index < 2:
                    self._save_preview(page, outside_preview if index == 0 else inside_preview)
                pdf.drawImage(self._pdf_jpeg(page, quality=89), 0, 0, width=size[0], height=size[1])
                pdf.showPage()
        pdf.save()
        return RenderedFiles(outside_preview, inside_preview, pdf_path)

    def _new_page(self) -> Image.Image:
        page = Image.new("RGB", (self.page_w, self.page_h), self.BG)
        draw = ImageDraw.Draw(page)
        # Palette-aware subtle print texture, without dark dots on ivory.
        step = max(16, self._px(1.8))
        for y in range(0, self.page_h, step):
            offset = (y // step % 2) * (step // 2)
            for x in range(offset, self.page_w, step):
                draw.point((x, y), fill=tuple(max(0, channel - 3) for channel in self.BG))
        return page

    def _decorate_panel(self, page: Image.Image, box: tuple[int, int, int, int]) -> None:
        """Print-safe vector ornaments, distinct by theme and away from content."""
        draw = ImageDraw.Draw(page)
        x1, y1, x2, y2 = box
        inset = self._px(4)
        if self.style == "light":
            gold = (192, 165, 111)
            # Imperial double rules and symmetric scrollwork.
            for delta in (0, self._px(1.4)):
                draw.rounded_rectangle(
                    (x1 + inset + delta, y1 + inset + delta,
                     x2 - inset - delta, y2 - inset - delta),
                    radius=self._px(3), outline=gold, width=max(1, self._px(.12)),
                )
            for cx in (x1 + self._px(18), x2 - self._px(18)):
                for cy in (y1 + self._px(17), y2 - self._px(17)):
                    for r in (self._px(4), self._px(7)):
                        draw.arc((cx-r, cy-r, cx+r, cy+r), 10, 170,
                                 fill=gold, width=max(1, self._px(.2)))
                        draw.arc((cx-r, cy-r, cx+r, cy+r), 190, 350,
                                 fill=gold, width=max(1, self._px(.2)))
        elif self.style == "color":
            # Floral corners: botanical leaves and flowers drawn as vector
            # shapes, not overlays or filters on the customer's photographs.
            stems = (82, 132, 83)
            petals = ((224, 83, 114), (242, 153, 89), (175, 91, 159))
            for cx, cy, sx, sy in (
                (x1+self._px(11), y1+self._px(12), 1, 1),
                (x2-self._px(11), y1+self._px(12), -1, 1),
                (x1+self._px(11), y2-self._px(12), 1, -1),
                (x2-self._px(11), y2-self._px(12), -1, -1),
            ):
                for index in range(3):
                    dx = sx * self._px(5 + index * 5)
                    dy = sy * self._px(3 + index * 4)
                    draw.line((cx, cy, cx+dx, cy+dy), fill=stems,
                              width=max(1, self._px(.25)))
                    leaf_r = self._px(2.3)
                    draw.ellipse((cx+dx-leaf_r, cy+dy-leaf_r,
                                  cx+dx+leaf_r, cy+dy+leaf_r), fill=stems)
                flower_r = self._px(3)
                for index, (ox, oy) in enumerate(((0,-4),(4,0),(0,4),(-4,0))):
                    px, py = cx+self._px(ox), cy+self._px(oy)
                    draw.ellipse((px-flower_r, py-flower_r,
                                  px+flower_r, py+flower_r),
                                 fill=petals[index % len(petals)])
                core = self._px(1.8)
                draw.ellipse((cx-core, cy-core, cx+core, cy+core),
                             fill=(244, 192, 78))
        else:
            line = (90, 77, 58)
            draw.line((x1+inset, y1+self._px(5), x2-inset, y1+self._px(5)),
                      fill=line, width=max(1, self._px(.15)))
            draw.line((x1+inset, y2-self._px(5), x2-inset, y2-self._px(5)),
                      fill=line, width=max(1, self._px(.15)))

    @staticmethod
    def _menu_title(menu: Menu) -> str:
        language = getattr(getattr(menu, "customer", None), "language", Language.RU)
        language = getattr(language, "value", language)
        if getattr(menu, "meal_period", None) == MEAL_FULL_DAY:
            return {
                "uk": "МЕНЮ НА ДЕНЬ",
                "ru": "МЕНЮ НА ДЕНЬ",
                "en": "DAILY MENU",
            }.get(str(language), "МЕНЮ НА ДЕНЬ")
        if getattr(menu, "meal_period", None) == "breakfast":
            return {
                "uk": "МЕНЮ СНІДАНКІВ",
                "ru": "МЕНЮ ЗАВТРАКОВ",
                "en": "BREAKFAST MENU",
            }.get(str(language), "МЕНЮ ЗАВТРАКОВ")
        if getattr(menu, "meal_period", None) == "lunch":
            return {"uk": "МЕНЮ ОБІДІВ", "ru": "МЕНЮ ОБЕДОВ", "en": "LUNCH MENU"}.get(str(language), "МЕНЮ ОБЕДОВ")
        return t("cover_title", menu.customer.language)

    def _draw_outside(self, page: Image.Image, menu: Menu) -> None:
        x0, y0 = self.bleed, self.bleed
        left = (x0, y0, x0 + self.panel_w, y0 + self.trim_h)
        right = (x0 + self.panel_w, y0, x0 + self.trim_w, y0 + self.trim_h)

        draw = ImageDraw.Draw(page)
        draw.rectangle(left, fill=self.PANEL)
        self._decorate_panel(page, left)
        if not getattr(menu, "editorial_plan", None):
            self._decorate_panel(page, right)
        self._draw_back_cover(page, left, menu)
        self._draw_cover(page, right, menu)

    def _draw_back_cover(self, page: Image.Image, box: tuple[int, int, int, int], menu: Menu) -> None:
        draw = ImageDraw.Draw(page)
        x1, y1, x2, y2 = box
        cx = (x1 + x2) // 2
        width = x2 - x1 - 2 * self._px(23)
        language = menu.customer.language
        lang = str(getattr(language, "value", language))
        greeting, first, second, farewell = _cover_dedication(getattr(menu, "meal_period", None), lang)
        spacing = self._px(2)

        def wrap(text: str, font: ImageFont.FreeTypeFont) -> str:
            lines: list[str] = []
            current = ""
            for word in text.split():
                trial = f"{current} {word}" if current else word
                left, _, right, _ = draw.textbbox((0, 0), trial, font=font)
                if current and right - left > width:
                    lines.append(current)
                    current = word
                else:
                    current = trial
            return "\n".join([*lines, current])

        body_font = self._font(25, serif=True)
        sections = [
            (greeting, self._font(48, serif=True, italic=True), self.GOLD, self._px(9)),
            (wrap(first, body_font), body_font, self.CREAM, self._px(7)),
            (wrap(second, body_font), body_font, self.CREAM, self._px(10)),
            ("", None, self.MUTED, self._px(9)),
            (farewell, self._font(29, serif=True, italic=True), self.GOLD, 0),
        ]
        bounds = [
            draw.multiline_textbbox((0, 0), text, font=font, spacing=spacing, align="center")
            if font else (0, 0, 0, self._px(4))
            for text, font, _, _ in sections
        ]
        height = sum(rect[3] - rect[1] + gap for rect, (_, _, _, gap) in zip(bounds, sections, strict=True))
        y = (y1 + y2 - height) // 2
        for (text, font, color, gap), (left, top, right, bottom) in zip(sections, bounds, strict=True):
            if font:
                draw.multiline_text(
                    (cx - (right - left) // 2 - left, y - top), text,
                    font=font, fill=color, spacing=spacing, align="center",
                )
            else:
                self._draw_dedication_flourish(draw, cx, y + (bottom - top) // 2)
            y += bottom - top + gap

    def _draw_dedication_flourish(self, draw: ImageDraw.ImageDraw, cx: int, cy: int) -> None:
        end, gap = self._px(27), self._px(5)
        weight = self._px(.22)
        draw.line((cx - end, cy, cx - gap, cy), fill=self.MUTED, width=weight)
        draw.line((cx + gap, cy, cx + end, cy), fill=self.MUTED, width=weight)
        r = self._px(1)
        draw.ellipse((cx - 2 * r, cy - 2 * r, cx, cy), fill=self.GOLD)
        draw.ellipse((cx, cy - 2 * r, cx + 2 * r, cy), fill=self.GOLD)
        draw.polygon([(cx - 2 * r, cy - r), (cx + 2 * r, cy - r), (cx, cy + 2 * r)], fill=self.GOLD)

    def _draw_cover(self, page: Image.Image, box: tuple[int, int, int, int], menu: Menu) -> None:
        editorial = getattr(menu, "editorial_plan", None)
        if editorial:
            self._draw_editorial_cover(page, box, menu)
            return
        width = box[2] - box[0]
        height = box[3] - box[1]
        photo = self._portrait_contain_image(Path(menu.cover_photo_path), width, height)

        # Keep the supplied photo's pixels intact. Only a narrow text-side
        # overlay provides contrast; theme never color-grades customer photos.
        shade = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        shade_draw = ImageDraw.Draw(shade)
        shade_width = max(1, self._px(128))
        for x in range(min(width, shade_width)):
            strength = 1.0 - x / shade_width
            alpha = int((160 if self.style == "dark" else 90) * strength * strength)
            shade_draw.line((x, 0, x, height), fill=(10, 10, 12, alpha))
        photo = Image.alpha_composite(photo.convert("RGBA"), shade).convert("RGB")
        page.paste(photo, (box[0], box[1]))

        draw = ImageDraw.Draw(page)
        text_x = box[0] + self._px(14)
        text_right = box[0] + self._px(125)
        title_font = self._font(38, serif=True, bold=True)
        script_font = self._font(30, serif=True, italic=True)
        sub_font = self._font(18, serif=True)
        self._fit_text(
            draw,
            self._menu_title(menu),
            (text_x, box[1] + self._px(38), text_right, box[1] + self._px(83)),
            title_font,
            self.GOLD,
            max_lines=2,
        )
        line_y = box[1] + self._px(104)
        draw.line((text_x, line_y, text_x + self._px(38), line_y), fill=self.GOLD, width=max(2, self._px(0.35)))
        draw.ellipse((text_x + self._px(49), line_y - self._px(2), text_x + self._px(52), line_y + self._px(1)), fill=self.GOLD)
        draw.line(
            (text_x + self._px(59), line_y, min(text_right, text_x + self._px(97)), line_y),
            fill=self.GOLD,
            width=max(2, self._px(0.35)),
        )
        draw.text((text_x, box[1] + self._px(112)), t("cover_subtitle", menu.customer.language), font=script_font, fill=self.GOLD)
        self._fit_text(draw, t("cover_whisper", menu.customer.language),
                       (text_x, box[1]+self._px(160), text_right, box[1]+self._px(211)),
                       self._font(12, serif=True, italic=True), self.CREAM, max_lines=3)
        draw.text((text_x, box[3] - self._px(28)), menu.customer.name, font=sub_font, fill=self.CREAM)

    @staticmethod
    def _paste_whole_photo(page: Image.Image, path: Path, box: tuple[int, int, int, int]) -> None:
        """Resize proportionally. No source area is cropped and no mask or overlay is applied."""
        x1, y1, x2, y2 = box
        with Image.open(path) as original:
            source = ImageOps.exif_transpose(original).convert("RGB")
            photo = ImageOps.contain(source, (x2 - x1, y2 - y1), Image.Resampling.LANCZOS)
        page.paste(photo, (x1 + (x2 - x1 - photo.width) // 2, y1 + (y2 - y1 - photo.height) // 2))

    @staticmethod
    def _edge_ambient(edge: Image.Image, size: tuple[int, int], color: tuple[int, int, int],
                      *, axis: int, reverse: bool, easing: float) -> Image.Image:
        """Carry only the edge pixels out onto the paper, never mirroring the subject."""
        depth = size[axis]
        def ramp(power: float) -> Image.Image:
            alpha = [round(255 * (i / (depth - 1)) ** power) if depth > 1 else 255
                     for i in range(depth)]
            if reverse:
                alpha.reverse()
            strip = Image.frombytes("L", (depth, 1) if axis == 0 else (1, depth), bytes(alpha))
            return strip.resize(size, Image.Resampling.NEAREST)

        detail = edge.resize(size, Image.Resampling.NEAREST)
        diffuse = edge.filter(ImageFilter.GaussianBlur(max(2, max(edge.size) // 22)))
        ambient = Image.composite(detail, diffuse.resize(size, Image.Resampling.NEAREST), ramp(18))
        return Image.composite(ambient, Image.new("RGB", size, color), ramp(easing))

    def _paste_scene_background(
        self, page: Image.Image, path: Path,
        panel: tuple[int, int, int, int], protected: tuple[int, int, int, int],
    ) -> None:
        """Blend the atmosphere into the page outside the complete, unmasked scene.

        All headings and cards remain outside the protected photo viewport.
        Outer margins begin with the matching boundary pixels and gradually
        become the paper color; the original complete scene is never masked.
        """
        x1, y1, x2, y2 = panel
        px1, py1, px2, py2 = protected
        with Image.open(path) as original:
            source = ImageOps.exif_transpose(original).convert("RGB")
            photo = ImageOps.contain(source, (px2 - px1, py2 - py1), Image.Resampling.LANCZOS)
        width, height = photo.size
        full_width, full_height = x2 - x1, y2 - y1
        left = px1 - x1 + (px2 - px1 - width) // 2
        top = py1 - y1 + (py2 - py1 - height) // 2
        right, bottom = full_width - left - width, full_height - top - height

        horizontal = Image.new("RGB", (full_width, height), self.PANEL)
        if left:
            left_edge = photo.crop((0, 0, 1, height))
            horizontal.paste(self._edge_ambient(left_edge, (left, height), self.PANEL,
                                                axis=0, reverse=False, easing=2.2), (0, 0))
        horizontal.paste(photo, (left, 0))
        if right:
            right_edge = photo.crop((width - 1, 0, width, height))
            horizontal.paste(self._edge_ambient(right_edge, (right, height), self.PANEL,
                                                axis=0, reverse=True, easing=2.2), (left + width, 0))

        backdrop = Image.new("RGB", (full_width, full_height), self.PANEL)
        if top:
            top_edge = horizontal.crop((0, 0, full_width, 1))
            backdrop.paste(self._edge_ambient(top_edge, (full_width, top), self.PANEL,
                                              axis=1, reverse=False, easing=4), (0, 0))
        backdrop.paste(horizontal, (0, top))
        if bottom:
            bottom_edge = horizontal.crop((0, height - 1, full_width, height))
            backdrop.paste(self._edge_ambient(bottom_edge, (full_width, bottom), self.PANEL,
                                              axis=1, reverse=True, easing=4), (0, top + height))
        page.paste(backdrop, (x1, y1))

    def _draw_editorial_cover(self, page, box, menu):
        x1, y1, x2, y2 = box
        pad = self._px(8)
        image_top = y1 + self._px(68)
        self._paste_scene_background(page, Path(menu.cover_photo_path), box,
                                     (x1, image_top, x2, y2 - pad))
        draw = ImageDraw.Draw(page)
        title = self._menu_title(menu)
        self._draw_editorial_cover_title(
            draw, title, (x1 + pad, y1 + self._px(13), x2 - pad, y1 + self._px(43)),
        )
        self._fit_text(draw, t("cover_subtitle", menu.customer.language),
                       (x1 + pad, y1 + self._px(46), x2 - pad, y1 + self._px(61)),
                       self._font(23, serif=True, italic=True), self.MUTED, max_lines=1, align="center")

    def _draw_editorial_cover_title(self, draw, text, box):
        x1, y1, x2, y2 = box
        for size in range(31, 9, -1):
            font = self._font(size, serif=True, bold=True)
            left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
            width, height = right - left, bottom - top
            if width <= x2 - x1 and height <= y2 - y1:
                draw.text(
                    (x1 + (x2 - x1 - width) // 2 - left, y1 + (y2 - y1 - height) // 2 - top),
                    text, font=font, fill=self.GOLD,
                )
                return
        raise ValueError(f"Cover title does not fit: {text!r}")

    def _draw_inside(self, page: Image.Image, menu: Menu) -> None:
        x0, y0 = self.bleed, self.bleed
        left = (x0, y0, x0 + self.panel_w, y0 + self.trim_h)
        right = (x0 + self.panel_w, y0, x0 + self.trim_w, y0 + self.trim_h)
        draw = ImageDraw.Draw(page)
        draw.rectangle(left, fill=self.BG)
        draw.rectangle(right, fill=self.PANEL)
        if not getattr(menu, "editorial_plan", None):
            self._decorate_panel(page, left)
            self._decorate_panel(page, right)

        left_items = [
            item
            for item in menu.items
            if item.title != "—" and item.category != ItemCategory.DRINK
        ]
        drinks = [item for item in menu.items if item.title != "—" and item.category == ItemCategory.DRINK]
        if not left_items and not drinks:
            raise ValueError("Menu contains no dishes")
        if len(left_items) > 18 or len(drinks) > 18:
            raise ValueError("Too many menu items for the two-panel print layout")
        editorial = getattr(menu, "editorial_plan", None)
        if editorial:
            self._draw_food_grid(page, left, left_items, menu)
            self._draw_editorial_spread(page, right, menu, drinks, editorial.drinks_top)
        else:
            self._draw_food_grid(page, left, left_items, menu, drinks=drinks)
            self._draw_right_panel(page, right, menu, drinks=[])

    def _draw_food_grid(self, page: Image.Image, box: tuple[int, int, int, int], items: list, menu: Menu, *, drinks: list | None = None) -> None:
        draw = ImageDraw.Draw(page)
        x1, y1, x2, y2 = box
        pad = self._px(8)
        editorial = bool(getattr(menu, "editorial_plan", None))
        title_box = (x1 + pad, y1 + self._px(4), x2 - pad, y1 + self._px(20))
        if editorial:
            self._draw_editorial_cover_title(draw, self._menu_title(menu), title_box)
        else:
            draw.text(
                (x1 + pad, y1 + self._px(7)),
                self._menu_title(menu),
                font=self._font(23, serif=True, bold=True),
                fill=self.GOLD,
            )
            draw.line(
                (x1 + self._px(113), y1 + self._px(17), x2 - pad, y1 + self._px(17)),
                fill=self.MUTED, width=max(1, self._px(0.2)),
            )

        meal_order = {"breakfast": 0, "lunch": 1, "dinner": 2, "other": 3}
        order = {category: index for index, category in enumerate((
            ItemCategory.MAIN, ItemCategory.SOUP, ItemCategory.APPETIZER,
            ItemCategory.SALAD, ItemCategory.DESSERT,
        ))}
        items = sorted(
            items,
            key=lambda item: (
                meal_order.get(getattr(item, "meal_slot", None), 4),
                order.get(item.category, 99),
                item.position,
                item.id or 0,
            ),
        )
        drinks = drinks or []
        columns = (2 if self.layout_variant in (0, 2, 4) else 3) if len(items) <= 9 else 3
        gap = self._px((3, 5, 7, 4, 6)[self.layout_variant])
        grid_x, grid_y = x1 + pad, y1 + self._px(22 if editorial else 27)
        # Reserve dedicated space for drinks and the playful, non-monetary bill.
        bill_h = self._px(36 if editorial else 52)
        prices = self._printed_prices(menu)
        grid_w = x2 - x1 - 2 * pad
        base_height = y2 - grid_y - pad - bill_h - self._px(4 if editorial else 8)
        drinks_plan = None
        if drinks:
            # Legacy drinks are compact text rows, but they also reflow by
            # their actual titles rather than using a hardcoded 16 mm pitch.
            drink_budget = base_height - self._px(14)
            if items:
                drink_budget = min(drink_budget, max(self._px(28), base_height // 2))
            drink_price_height = self._payment_height(draw, [prices.get(item.id, "") for item in drinks],
                                                       grid_w // 3 - self._px(3), self._px(6))
            drinks_plan = self._plan_photo_rows(
                draw, [display_dish_title(item.title) for item in drinks],
                columns=3, card_width=grid_w // 3, height=drink_budget, gap=self._px(1),
                title_pad=self._px(2), min_title=self._px(10), payment_height=drink_price_height,
                max_photo=0, min_photo=0, title_width=grid_w // 3 - self._px(3),
            )
        drinks_h = self._px(14) + drinks_plan.total_height if drinks_plan else 0
        reserved = drinks_h + bill_h + self._px(4 if editorial else 8)
        grid_h = base_height - drinks_h
        if items:
            gap = self._px(4) if editorial else gap
            plan = self._plan_food_grid(
                draw, [display_dish_title(item.title) for item in items],
                grid_w, grid_h, gap, columns, editorial=editorial,
                payments=[prices.get(item.id, "") for item in items],
            )
            for index, item in enumerate(items):
                row, col = divmod(index, plan.columns)
                row_count = min(plan.columns, len(items) - row * plan.columns) if editorial else plan.columns
                if self.layout_variant in (1, 3):
                    col = row_count - 1 - col
                row_offset = (grid_w - (row_count * plan.card_width + (row_count - 1) * gap)) // 2 if editorial else 0
                bx = grid_x + row_offset + col * (plan.card_width + gap)
                by = grid_y + plan.row_offset(row)
                self._draw_item_card(
                    page, (bx, by, bx + plan.card_width, by + plan.row_height(row)),
                    item, menu, compact=True, playful_price=prices.get(item.id, ""),
                    allocated_title_h=plan.title_heights[row], allocated_payment_h=plan.payment_height,
                    allocated_font_size=plan.font_size,
                )

        section_y = y2 - pad - reserved + self._px(4 if editorial else 5)
        if drinks:
            self._draw_drinks_section(page, (x1 + pad, section_y, x2 - pad, section_y + drinks_h), drinks, menu, drinks_plan)
            section_y += drinks_h
        self._draw_love_bill(page, (x1 + pad, section_y, x2 - pad, y2 - pad), menu)

    def _plan_photo_rows(
        self, draw, titles, *, columns, card_width, height, gap, title_pad,
        min_title, payment_height, max_photo, min_photo, title_width=None,
    ) -> PhotoGridPlan:
        """Lay out complete captions first, then distribute the remaining image space.

        Each row has its own measured title height. A wrapped name moves every
        later row and its photo down instead of making that one caption tiny.
        Only if even the minimum photo space cannot fit do we reduce type.
        """
        rows = (len(titles) + columns - 1) // columns
        title_width = title_width or card_width - self._px(8)
        # Keep ordinary words together; only genuinely oversized tokens may
        # be split. If the print panel is dense, lower the shared font after
        # exhausting the geometric space rather than silently abbreviating.
        for allow_split in (False, True):
            for size in (13, 12, 11, 10, 9, 8, 7, 6, 5, 4):
                font = self._font(size, serif=True, bold=True)
                spacing = self._px(.7 if size >= 8 else .35)
                required = [caption_height(draw, title, font, title_width, spacing, allow_split=allow_split) for title in titles]
                if any(value is None for value in required):
                    continue
                title_heights = tuple(
                    max(min_title, max(required[i:i + columns]) + title_pad)
                    for i in range(0, len(titles), columns)
                )
                remaining = height - sum(title_heights) - rows * payment_height - (rows - 1) * gap
                photo = min(max_photo, remaining // rows)
                if photo >= min_photo:
                    return PhotoGridPlan(columns, card_width, photo, title_heights, payment_height, gap, size, allow_split)
        raise ValueError("Menu captions cannot fit the selected panel")

    def _plan_food_grid(self, draw, titles, width, height, gap, preferred, *, editorial, payments=()):
        count = len(titles)
        choices = (count,) if count <= 2 else (2, 3) if count <= 9 else (3, 4)
        plans = []
        for columns in choices:
            card_w = (width - (columns - 1) * gap) // columns
            if editorial and columns == 1:
                card_w = min(card_w, self._px(112))
            price_height = self._payment_height(draw, payments, card_w-self._px(8),
                                                self._px(7 if editorial else 6))
            try:
                plan = self._plan_photo_rows(
                    draw, titles, columns=columns, card_width=card_w, height=height, gap=gap,
                    title_pad=2*self._px(2), min_title=self._px(12 if editorial else 15),
                    payment_height=price_height, max_photo=min(card_w, self._px(156)),
                    min_photo=self._px(10),
                )
            except ValueError:
                continue
            plans.append(plan)
        if not plans:
            raise ValueError("Menu grid cannot fit the supplied titles")
        # Prefer a real readable photo, but preserve text size before choosing
        # extra columns. Avoid a needless fourth column on ordinary menus.
        return max(plans, key=lambda p: (not p.split_words, p.font_size, min(p.photo_height, p.card_width), p.columns == preferred))

    def _editorial_food_grid(
        self, count: int, grid_w: int, grid_h: int, gap: int, preferred: int,
    ) -> tuple[int, int, int]:
        """Choose the column count that leaves the largest whole plate."""
        if count <= 2:
            candidates = (count,)
        elif count <= 9:
            candidates = (2, 3)
        else:
            candidates = (3,)

        def measure(columns: int) -> tuple[int, int, int]:
            rows = (count + columns - 1) // columns
            column_w = (grid_w - gap * (columns - 1)) // columns
            height = (grid_h - gap * (rows - 1)) // rows
            width = min(column_w, self._px(112)) if columns == 1 else column_w
            title_h = self._editorial_food_title_height(height)
            return columns, width, min(height, width + title_h + self._px(7))

        def photo_size(plan: tuple[int, int, int]) -> tuple[int, bool]:
            columns, width, height = plan
            return min(width, height - self._editorial_food_title_height(height) - self._px(7)), columns == preferred

        return max(map(measure, candidates), key=photo_size)

    def _editorial_food_title_height(self, card_height: int) -> int:
        # Compact the title area in dense menus, but leave room for wrapping.
        return min(self._px(14), max(self._px(10), card_height // 3))

    def _draw_drinks_section(self, page: Image.Image, box: tuple[int, int, int, int], drinks: list, menu: Menu, plan: PhotoGridPlan) -> None:
        x1, y1, x2, _ = box
        draw = ImageDraw.Draw(page)
        lang = str(getattr(menu.customer.language, "value", menu.customer.language) or "ru")
        title = {"uk": "НАПОЇ", "ru": "НАПИТКИ", "en": "DRINKS"}.get(lang, "НАПИТКИ")
        draw.text((x1, y1), title, font=self._font(13, serif=True, bold=True), fill=self.GOLD)
        draw.line((x1 + self._px(48), y1 + self._px(8), x2, y1 + self._px(8)), fill=self.GOLD, width=max(1, self._px(.25)))
        width = (x2 - x1) // 3
        prices = self._printed_prices(menu)
        for index, item in enumerate(drinks):
            row, col = divmod(index, plan.columns)
            xx = x1 + col * width
            yy = y1 + self._px(14) + plan.row_offset(row)
            label_bottom = yy + plan.title_heights[row]
            self._fit_card_title(draw, display_dish_title(item.title),
                                 (xx + self._px(1), yy, xx + width - self._px(2), label_bottom),
                                 compact=True, font_limit=plan.font_size)

            self._draw_playful_price(draw, prices.get(item.id, ""),
                                     (xx + self._px(1), label_bottom, xx + width - self._px(2), label_bottom + plan.payment_height))

    @staticmethod
    def _printed_prices(menu: Menu) -> dict[int, str]:
        language = str(getattr(menu.customer.language, "value", menu.customer.language))
        return playful_prices(menu.id, [item.id for item in menu.items if item.id is not None and item.title != "—"], language)

    def _payment_height(self, draw, payments, width, baseline):
        """Reserve subtitle height before selecting the grid. Price strings wrap too."""
        result = baseline
        for text in payments:
            if not text:
                continue
            for size in (9.5, 8.5, 7.5, 6.5, 6):
                font = self._font(size, serif=True, italic=True)
                height = caption_height(draw, text, font, width, self._px(.25), allow_split=False)
                if height is not None:
                    result = max(result, height + self._px(2))
                    break
        return result

    def _draw_playful_price(self, draw, text, box, *, centered=False):
        if not text:
            return
        x1, y1, x2, y2 = box
        width, height = x2 - x1, y2 - y1
        align = "center" if centered else "left"
        for size in (10.5, 9.5, 8.5, 7.5, 6.5, 6, 5, 4):
            font = self._font(size, serif=True, italic=True)
            layout = caption_layout(draw, text, font, width, height, self._px(.25),
                                    align=align, allow_split=False)
            if not layout:
                continue
            font, block, spacing = layout
            left, top, right, bottom = draw.multiline_textbbox((0, 0), block, font=font, spacing=spacing, align=align)
            xx = x1 - left + ((width - right + left) // 2 if centered else 0)
            yy = y1 - top + (height - bottom + top) // 2
            draw.multiline_text((xx, yy), block, fill=self.GOLD, font=font, spacing=spacing, align=align)
            return
        raise ValueError(f"Playful price does not fit: {text!r}")

    def _draw_love_bill(self, page: Image.Image, box: tuple[int, int, int, int], menu: Menu) -> None:
        """Explain the printed game separately from any real payment method."""
        x1, y1, x2, y2 = box
        draw = ImageDraw.Draw(page)
        lang = str(getattr(menu.customer.language, "value", menu.customer.language))
        title, rules, note = RULES.get(lang, RULES["ru"])
        if getattr(menu, "editorial_plan", None):
            self._center_text(draw, title, (x1 + x2) // 2, y1 + self._px(2),
                              self._font(13, serif=True, bold=True), self.GOLD)
            draw.line((x1, y1 + self._px(10), x2, y1 + self._px(10)),
                      fill=self.MUTED, width=max(1, self._px(.2)))
            for index, rule in enumerate(rules):
                row, column = divmod(index, 2)
                xx = x1 + column * ((x2 - x1) // 2)
                yy = y1 + self._px(12 + row * 8)
                available = (x2 - x1) // 2 - self._px(4)
                for size in (10, 9, 8, 7):
                    font = self._font(size, serif=True)
                    if draw.textlength(rule, font=font) <= available:
                        draw.text((xx + self._px(2), yy), rule, font=font, fill=self.CREAM)
                        break
                else:
                    raise ValueError(f"Payment rule does not fit: {rule!r}")
            self._center_text(draw, note, (x1 + x2) // 2, y2 - self._px(7),
                              self._font(9, serif=True, italic=True), self.GOLD)
            return
        draw.rounded_rectangle((x1, y1, x2, y2), radius=self._px(4), outline=self.MUTED, width=max(1, self._px(.25)))
        self._center_text(draw, title, (x1 + x2) // 2, y1 + self._px(4), self._font(14, serif=True, bold=True), self.GOLD)
        draw.line((x1 + self._px(8), y1 + self._px(13), x2 - self._px(8), y1 + self._px(13)), fill=self.MUTED, width=max(1, self._px(.2)))
        for index, rule in enumerate(rules):
            yy = y1 + self._px(16 + index * 6)
            draw.text((x1 + self._px(8), yy), rule, font=self._font(10, serif=True), fill=self.CREAM)
        self._center_text(draw, note, (x1 + x2) // 2, y2 - self._px(9), self._font(9, serif=True, italic=True), self.GOLD)

    def _draw_item_card(
        self,
        page: Image.Image,
        box: tuple[int, int, int, int],
        item,
        menu: Menu,
        *,
        compact: bool = False,
        playful_price: str = "",
        allocated_title_h: int | None = None,
        allocated_payment_h: int | None = None,
        allocated_font_size: int | None = None,
    ) -> None:
        x1, y1, x2, y2 = box
        width = x2 - x1
        height = y2 - y1
        radius = self._px(3.2)

        shadow = Image.new("RGBA", (width + self._px(4), height + self._px(4)), (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow)
        shadow_draw.rounded_rectangle(
            (self._px(2), self._px(2), width, height),
            radius=radius,
            fill=(0, 0, 0, 150),
        )


        # Render directly to the actual photograph viewport. Cropping an image
        # sized for the entire card used to remove the lower half of dishes.
        editorial = bool(getattr(menu, "editorial_plan", None))
        item_title = display_dish_title(item.title)
        draw = ImageDraw.Draw(page)
        title_pad = self._px(2)
        if editorial:
            payment_h = self._px(7) if playful_price else 0
            title_h = self._editorial_food_title_height(height)
        else:
            payment_h = self._px(6) if playful_price else 0
            title_h = min(height // 3, self._px(28 if compact else 32))
        # Keep the whole name. For a long caption allocate additional height
        # before shrinking type, while preserving a real food viewport.
        if allocated_title_h is not None and allocated_payment_h is not None:
            title_h, payment_h = allocated_title_h, allocated_payment_h
        else:
            max_title_h = max(title_h, height - payment_h - self._px(12))
            while title_h < max_title_h and not self._card_title_layout(
                draw, item_title, width - 2 * self._px(4), title_h - 2 * title_pad, compact=compact,
            ):
                title_h = min(max_title_h, title_h + self._px(2))
        caption_h = title_h + payment_h
        photo_h = height - caption_h
        caption_color = (24, 25, 26) if self.style != "dark" else (249, 243, 232)
        if editorial:
            dish = self._editorial_dish_image(Path(item.image_path), width, photo_h)
            page.paste(dish, (x1 + (width - dish.width) // 2, y1 + photo_h - dish.height))
        else:
            picture = self._safe_item_image(item.image_path, width, photo_h)
            card = Image.new("RGB", (width, height), self.BG)
            card.paste(picture, (0, 0))
            mask = Image.new("L", card.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
            page.paste(card, (x1, y1), mask)

        # Open editorial layout: captions and photography need no enclosing border.
        self._fit_card_title(
            draw, item_title,
            (x1 + self._px(4), y2 - caption_h + self._px(2), x2 - self._px(4), y2 - self._px(2) - payment_h),
            compact=compact,
            text_color=caption_color,
            centered=editorial, font_limit=allocated_font_size,
        )
        self._draw_playful_price(draw, playful_price,
                                 (x1 + self._px(4), y2 - payment_h - self._px(1), x2 - self._px(4), y2 - self._px(1)),
                                 centered=editorial)

    def _card_title_layout(self, draw, text, width, height, *, compact, min_size=7, max_size=13):
        """Measure every glyph; prefer keeping words whole before breaking one."""
        for allow_split in (False, True):
            for size in range(max_size, min(min_size, max_size) - 1, -1):
                font = self._font(size if compact else size + 1, serif=True, bold=True)
                spacing = self._px(.7 if size >= 8 else .35)
                layout = caption_layout(draw, text, font, width, height, spacing, align="center", allow_split=allow_split)
                if layout:
                    return layout
        return None

    def _fit_card_title(
        self, draw: ImageDraw.ImageDraw, text: str,
        box: tuple[int, int, int, int], *, compact: bool,
        text_color: tuple[int, int, int] | None = None,
        centered: bool = False,
        font_limit: int | None = None,
    ) -> int:
        """Keep all valid dish-name characters inside their measured caption."""
        x1, y1, x2, y2 = box
        width, height = x2 - x1, y2 - y1
        text = " ".join(text.split())
        if not text or width <= 0 or height <= 0:
            return y1
        layout = self._card_title_layout(draw, text, width, height, compact=compact, max_size=font_limit or 13)
        if not layout and len(text) <= 200:
            layout = self._card_title_layout(draw, text, width, height, compact=compact, min_size=4, max_size=font_limit or 13)
            if not layout:
                # Very dense legacy layouts can have unusually tiny type boxes.
                # Use measured pixel sizes as a last resort, not text slicing.
                base = self._font(4, serif=True, bold=True)
                for size in range(base.size - 1, 1, -1):
                    font = base.font_variant(size=size) if hasattr(base, "font_variant") else base
                    layout = caption_layout(draw, text, font, width, height, 1, align="center")
                    if layout:
                        break
        if not layout:
            # Only malformed historical data beyond the accepted title length
            # (or an impossible box) can use an explicit abbreviation.
            font = self._font(7 if compact else 8, serif=True, bold=True)
            best = ""
            for index in range(len(text)):
                candidate = text[:index+1].rstrip() + "…"
                left, top, right, bottom = draw.textbbox((0, 0), candidate, font=font)
                if right - left > width or bottom - top > height:
                    break
                best = candidate
            if not best:
                return y1
            prefix = best[:-1]
            if len(prefix) < len(text) and not text[len(prefix)].isspace() and " " in prefix:
                best = prefix.rsplit(" ", 1)[0] + "…"
            layout = font, best, self._px(.7)
        font, block, spacing = layout
        align = "center" if centered else "left"
        left, top, right, bottom = draw.multiline_textbbox((0, 0), block, font=font, spacing=spacing, align=align)
        xx = x1 - left + ((width - right + left) // 2 if centered else 0)
        yy = y1 - top + (height - bottom + top) // 2
        draw.multiline_text((xx, yy), block, font=font, fill=text_color or self.CREAM, spacing=spacing, align=align)
        return yy + bottom

    def _draw_editorial_spread(self, page, box, menu, drinks, drinks_top):
        """Put beverage cards and the staged portrait in disjoint print-safe zones."""
        x1, y1, x2, y2 = box
        pad = self._px(8)
        columns = min(4 if len(drinks) <= 8 else 6, len(drinks))
        width = x2 - x1 - 2 * pad
        gap = self._px(3)
        draw = ImageDraw.Draw(page)
        if drinks:
            prices = self._printed_prices(menu)
            slots = max(3, columns)
            card_w = (width - gap * (slots - 1)) // slots
            rows = (len(drinks) + columns - 1) // columns
            photo_mm = (54 if columns <= 3 else 42) if rows == 1 else 21
            price_height = self._payment_height(draw, [prices.get(item.id, "") for item in drinks],
                                                card_w, self._px(10))
            plan = self._plan_photo_rows(
                draw, [display_dish_title(item.title) for item in drinks],
                columns=columns, card_width=card_w, height=y2-y1-self._px(88), gap=gap,
                title_pad=self._px(2), min_title=self._px(12),
                payment_height=price_height, max_photo=self._px(photo_mm), min_photo=self._px(8),
                title_width=card_w,
            )
            strip = self._px(20) + plan.total_height
        else:
            strip = 0
        photo_top = y1 + strip if drinks_top else y1
        photo_bottom = y2 if drinks_top else y2 - strip
        scene_pad = self._px(2)
        self._paste_scene_background(page, Path(menu.spread_photo_path), box,
                                     (x1, photo_top + scene_pad, x2, photo_bottom - scene_pad))
        if not drinks:
            return
        top = (y1 if drinks_top else photo_bottom) + pad
        lang = str(getattr(menu.customer.language, "value", menu.customer.language))
        label = {"uk": "НАПОЇ", "ru": "НАПИТКИ", "en": "DRINKS"}.get(lang, "НАПИТКИ")
        draw.text((x1 + pad, top), label, font=self._font(15, serif=True, bold=True), fill=self.GOLD)
        prices = self._printed_prices(menu)
        for index, item in enumerate(drinks):
            row, col = divmod(index, plan.columns)
            xx = x1 + pad + col * (plan.card_width + gap)
            img_y = top + self._px(12) + plan.row_offset(row)
            label_top = img_y + plan.photo_height
            label_bottom = label_top + plan.title_heights[row]
            self._paste_whole_photo(page, Path(item.image_path),
                                   (xx, img_y, xx + plan.card_width, label_top))
            self._fit_card_title(draw, display_dish_title(item.title),
                                 (xx, label_top, xx + plan.card_width, label_bottom),
                                 compact=True, text_color=self.CREAM, font_limit=plan.font_size)
            self._draw_playful_price(draw, prices.get(item.id, ""),
                                     (xx, label_bottom, xx + plan.card_width, label_bottom + plan.payment_height))

    def _draw_right_panel(self, page: Image.Image, box: tuple[int, int, int, int], menu: Menu, *, drinks: list | None = None) -> None:
        """Editorial portrait hero: about 40 percent of the full A3 spread.

        The portrait occupies 80% of the right-hand panel, while the remaining
        strip holds drinks. No food or text is painted over the customer's face.
        """
        x1, y1, x2, y2 = box
        width, height = x2 - x1, y2 - y1
        pad = self._px(8)
        portrait_height = round(height * 0.91)
        portrait_box = (x1 + pad, y1 + pad, x2 - pad, y1 + portrait_height)
        px1, py1, px2, py2 = portrait_box
        portrait = self._portrait_contain_image(
            Path(menu.spread_photo_path), px2 - px1, py2 - py1
        )
        # Feather only the outer edges; keep the central portrait intact.
        alpha = Image.new("L", portrait.size, 255)
        mask_draw = ImageDraw.Draw(alpha)
        fade = max(1, min(self._px(12), portrait.width // 8, portrait.height // 8))
        for offset in range(fade):
            value = round(255 * offset / fade)
            mask_draw.rectangle(
                (offset, offset, portrait.width - 1 - offset, portrait.height - 1 - offset),
                outline=value,
            )
        page.paste(portrait, (px1, py1), alpha)

        draw = ImageDraw.Draw(page)
        lang = str(getattr(menu.customer.language, "value", menu.customer.language) or "ru")
        title = {"uk": "НАПОЇ", "ru": "НАПИТКИ", "en": "DRINKS"}.get(lang, "НАПИТКИ")
        drinks = drinks or []
        if not drinks:
            return
        drinks_top = y1 + portrait_height + self._px(5)
        draw.text(
            (x1+pad, drinks_top), title,
            font=self._font(15, serif=True, bold=True), fill=self.GOLD,
        )
        columns = min(4, len(drinks))
        rows = (len(drinks)+columns-1)//columns
        gap = self._px(3)
        cell_w = (width-2*pad-gap*(columns-1))//columns
        cell_h = max(self._px(13), (y2-drinks_top-self._px(19))//rows)
        for index, item in enumerate(drinks):
            row, col = divmod(index, columns)
            cx = x1+pad+col*(cell_w+gap)
            cy = drinks_top+self._px(15)+row*cell_h
            photo_h = max(self._px(6), cell_h-self._px(12))
            photo = self._safe_item_image(item.image_path, cell_w, photo_h)
            page.paste(photo, (cx, cy))
            self._fit_card_title(
                draw, display_dish_title(item.title),
                (cx, cy+photo_h+self._px(1), cx+cell_w, cy+cell_h),
                compact=True,
            )

    def _draw_inside_letter(self, page: Image.Image, box: tuple[int, int, int, int], menu: Menu) -> None:
        draw = ImageDraw.Draw(page)
        x1, y1, x2, y2 = box
        draw.line((x1, y1, x1, y2), fill=(130, 96, 55), width=max(2, self._px(.45)))
        draw.text((x1+self._px(8), y1+self._px(2)), t("payment_rules", menu.customer.language),
                  font=self._font(12, serif=True, bold=True), fill=self.GOLD)
        self._fit_text(draw, t("love_letter", menu.customer.language),
                       (x1+self._px(8), y1+self._px(18), x2, y2),
                       self._font(13, serif=True, italic=True), self.CREAM, max_lines=14)

    def _draw_print_marks(self, page: Image.Image) -> None:
        draw = ImageDraw.Draw(page)
        x1, y1 = self.bleed, self.bleed
        x2, y2 = x1 + self.trim_w, y1 + self.trim_h
        mark = max(8, self.bleed - 3)
        color = (20, 20, 20)
        width = max(1, self._px(0.18))
        for x in (x1, x2):
            draw.line((x, 0, x, mark), fill=color, width=width)
            draw.line((x, self.page_h - mark, x, self.page_h), fill=color, width=width)
        for y in (y1, y2):
            draw.line((0, y, mark, y), fill=color, width=width)
            draw.line((self.page_w - mark, y, self.page_w, y), fill=color, width=width)
        fold_x = x1 + self.panel_w
        draw.line((fold_x, 0, fold_x, max(5, self.bleed // 2)), fill=(105, 85, 62), width=width)
        draw.line((fold_x, self.page_h - max(5, self.bleed // 2), fold_x, self.page_h), fill=(105, 85, 62), width=width)

    def _write_pdf(self, path: Path, outside: Image.Image, inside: Image.Image, menu_id: int) -> None:
        page_size = ((self.TRIM_W_MM + 2 * self.BLEED_MM) * mm, (self.TRIM_H_MM + 2 * self.BLEED_MM) * mm)
        pdf = canvas.Canvas(str(path), pagesize=page_size, pageCompression=1)
        pdf.setTitle(f"Food_Porn Menu {menu_id} — A3 Print")
        pdf.setAuthor("Food_Porn Telegram Bot")
        pdf.setSubject("Two-sided A3 folded menu, 3 mm bleed, RGB artwork; press profile conversion by printer")
        for label, artwork in (("OUTSIDE", outside), ("INSIDE", inside)):
            pdf.addPageLabel(0 if label == "OUTSIDE" else 1, style="D", start=1, prefix=f"{label}-")
            pdf.drawImage(self._pdf_jpeg(artwork, quality=96), 0, 0, width=page_size[0], height=page_size[1], preserveAspectRatio=False, mask=None)
            pdf.showPage()
        pdf.save()

    def _save_preview(self, image: Image.Image, path: Path) -> None:
        preview = image.copy()
        preview.thumbnail((1800, 1400), Image.Resampling.LANCZOS)
        preview.save(path, "JPEG", quality=88, optimize=True)

    def _cover_image(
        self,
        path: Path,
        width: int,
        height: int,
        *,
        centering: tuple[float, float] = (0.5, 0.5),
    ) -> Image.Image:
        with Image.open(path) as source:
            source = ImageOps.exif_transpose(source).convert("RGB")
            return ImageOps.fit(
                source,
                (width, height),
                method=Image.Resampling.LANCZOS,
                centering=centering,
            )

    def _portrait_contain_image(self, path: Path, width: int, height: int) -> Image.Image:
        """Keep the full portrait visible, filling spare space with a soft backdrop."""
        with Image.open(path) as original:
            source = ImageOps.exif_transpose(original).convert("RGB")
            backdrop = ImageOps.fit(
                source, (width, height), method=Image.Resampling.LANCZOS
            ).filter(ImageFilter.GaussianBlur(radius=max(8, min(width, height) // 25)))
            foreground = ImageOps.contain(
                source, (width, height), method=Image.Resampling.LANCZOS
            )
            x = (width - foreground.width) // 2
            y = (height - foreground.height) // 2
            backdrop.paste(foreground, (x, y))
            return backdrop

    def _editorial_dish_image(self, path: Path, width: int, height: int) -> Image.Image:
        """A whole, color-corrected dish; keep the original file and aspect ratio."""
        with Image.open(path) as original:
            source = ImageOps.exif_transpose(original).convert("RGB")
            food = ImageOps.contain(source, (width, height), Image.Resampling.LANCZOS)
        return grade_food_photo(food, self.style)

    def _safe_item_image(self, path: str | None, width: int, height: int) -> Image.Image:
        if not path or not Path(path).is_file():
            raise ValueError(f"Dish photograph missing: {path}")
        try:
            return grade_food_photo(self._cover_image(Path(path), width, height), self.style)
        except OSError as exc:
            raise ValueError(f"Dish photograph is unreadable: {path}") from exc

    def _font(self, size_mm: float, *, serif: bool = False, bold: bool = False, italic: bool = False) -> ImageFont.FreeTypeFont:
        size = max(10, self._px(size_mm * 0.36))
        family = "DejaVuSerif" if serif else "DejaVuSans"
        suffix = ""
        if bold and italic:
            suffix = "-BoldItalic"
        elif bold:
            suffix = "-Bold"
        elif italic:
            suffix = "-Italic"
        regular_suffix = "-Bold" if bold else ""
        candidates = [
            Path(f"/usr/share/fonts/truetype/dejavu/{family}{suffix}.ttf"),
            Path(f"/usr/share/fonts/truetype/dejavu/{family}{regular_suffix}.ttf"),
            Path(f"C:/Windows/Fonts/{'georgiab' if serif and bold else 'georgiai' if serif and italic else 'georgia' if serif else 'arial'}.ttf"),
        ]
        for candidate in candidates:
            if candidate.exists():
                return ImageFont.truetype(str(candidate), size=size)
        return ImageFont.load_default(size=size)

    def _fit_text(self, draw: ImageDraw.ImageDraw, text: str, box: tuple[int, int, int, int], font: ImageFont.ImageFont, fill: tuple[int, int, int], max_lines: int = 2, *, align: str = "left") -> int:
        x1, y1, x2, y2 = box
        words = text.split()
        lines: list[str] = []
        current = ""
        for word in words:
            trial = f"{current} {word}".strip()
            if draw.textbbox((0, 0), trial, font=font)[2] <= x2 - x1:
                current = trial
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)
        lines = lines[:max_lines]
        if len(lines) == max_lines and " ".join(lines) != text and lines:
            while lines[-1] and draw.textbbox((0, 0), lines[-1] + "…", font=font)[2] > x2 - x1:
                lines[-1] = lines[-1][:-1]
            lines[-1] += "…"
        line_height = draw.textbbox((0, 0), "Ag", font=font)[3] + self._px(1)
        for line in lines:
            if y1 + line_height > y2:
                break
            if align == "center":
                self._center_text(draw, line, (x1 + x2) // 2, y1, font, fill)
            else:
                draw.text((x1, y1), line, font=font, fill=fill)
            y1 += line_height
        return y1

    def _center_text(self, draw: ImageDraw.ImageDraw, text: str, center_x: int, y: int, font: ImageFont.ImageFont, fill: tuple[int, int, int]) -> None:
        bbox = draw.textbbox((0, 0), text, font=font)
        draw.text((center_x - (bbox[2] - bbox[0]) // 2, y), text, font=font, fill=fill)

    def _multiline_center(self, draw: ImageDraw.ImageDraw, text: str, center_x: int, y: int, font: ImageFont.ImageFont, fill: tuple[int, int, int], max_width: int) -> None:
        average = max(1, draw.textbbox((0, 0), "abcdefghijklmnopqrstuvwxyz", font=font)[2] // 26)
        lines = textwrap.wrap(text, width=max(8, max_width // average))
        for line in lines:
            self._center_text(draw, line, center_x, y, font, fill)
            y += draw.textbbox((0, 0), "Ag", font=font)[3] + self._px(2)

    def _px(self, millimeters: float) -> int:
        return max(1, round(millimeters / 25.4 * self.DPI))
