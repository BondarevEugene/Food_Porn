"""Kitchen adventure menus built from fixed cartoon art and saved food images."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from statistics import median

from PIL import (
    Image,
    ImageChops,
    ImageColor,
    ImageDraw,
    ImageEnhance,
    ImageFilter,
    ImageFont,
    ImageOps,
)
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.database.models import ItemCategory
from app.render.caption import caption_layout
from app.render.kids_scene_layout import SCENE_CROP, landscape_fixtures
from app.services.kids_menu import THEMES, kids_text, theme_art, validate_kids_items
from app.services.menu_wizard import display_dish_title, is_cocoa_drink

# Type and copy are a coherent design system per world, not artwork labels
# pasted on top. All names remain exactly as entered; no invented identity.
WORLD_TYPE = {
    "kids_space": ("DejaVuSansMono-Bold.ttf", "#FFE297",
                   ("Час поповнити запаси енергії!", "Пора пополнить запасы энергии!", "Time to refuel for your expedition!")),
    "kids_lab": ("DejaVuSerif-BoldItalic.ttf", "#F6D6FF",
                 ("Час для смачних відкриттів!", "Время вкусных открытий!", "Time for delicious discoveries!")),
    "kids_dino": ("DejaVuSansCondensed-Bold.ttf", "#F2EDAC",
                  ("Вирушай назустріч пригодам!", "Вперёд навстречу приключениям!", "Off on an adventure!")),
    "kids_race": ("DejaVuSansCondensed-BoldOblique.ttf", "#FFE4A4",
                  ("Час добре заправитися перед гонкою!", "Пора заправиться как следует!", "Time to fuel up for the race!")),
    "kids_ocean": ("DejaVuSansCondensed-Bold.ttf", "#B9F4FF",
                   ("Пірнай у смачну пригоду!", "Ныряй в вкусное приключение!", "Dive into a delicious adventure!")),
    "kids_dragon": ("DejaVuSerifCondensed-BoldItalic.ttf", "#FFE2B2",
                    ("Дракони чекають на бенкет!", "Драконы ждут пиршества!", "The dragons await a feast!")),
    "kids_comic": ("DejaVuSansCondensed-BoldOblique.ttf", "#D4F1FF",
                   ("Твоя місія починається!", "Твоя миссия начинается!", "Your mission begins!")),
    "kids_night": ("DejaVuSansCondensed-BoldOblique.ttf", "#FFD99E",
                   ("Зарядися перед новою місією!", "Зарядись перед новой миссией!", "Power up for the next mission!")),
    "kids_quantum": ("DejaVuSansMono-Bold.ttf", "#FFD39A",
                     ("Винахідливість — твоя суперсила!", "Изобретательность — твоя суперсила!", "Ingenuity is your superpower!")),
    "kids_sky": ("DejaVuSansCondensed-BoldOblique.ttf", "#FFE6A5",
                 ("Новий горизонт чекає!", "Новый горизонт ждёт!", "A new horizon awaits!")),
    "kids_deep": ("DejaVuSansCondensed-Bold.ttf", "#AEFFF0",
                  ("Час для великого занурення!", "Время большого погружения!", "Time for a deep dive!")),
    "kids_time": ("DejaVuSerifCondensed-BoldItalic.ttf", "#FBE1A6",
                  ("Твоя пригода поза часом!", "Твоё приключение вне времени!", "Your timeless adventure!")),
    "kids_heroes": ("DejaVuSansCondensed-BoldOblique.ttf", "#FFD38B",
                    ("Час відновити суперсилу!", "Время восстановить суперсилу!", "Time to recharge your superpowers!")),
    "kids_mage": ("DejaVuSerifCondensed-BoldItalic.ttf", "#FCE2A0",
                  ("Час для чарівного частування!", "Время волшебного угощения!", "Time for a magical feast!")),
}


def _font(size: int, bold: bool = False, family: str | None = None):
    filename = family or ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    try:
        return ImageFont.truetype(filename, size)
    except OSError:
        try:
            return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
        except OSError:
            return ImageFont.load_default(size=size)


def _center(draw, text, box, size, color, *, bold=False, lines=2, family=None, complete=False):
    x0, y0, x1, y1 = box
    if complete:
        # Captions, child names and credits are content, not decoration: use
        # actual glyph bounds and preserve every letter, even for long tokens.
        sizes = list(range(size, 11, -max(1, size // 18))) + list(range(12, 1, -1))
        fallback = None
        for font_size in sizes:
            font = _font(font_size, bold, family)
            shadow = max(1, font.size // 28)
            spacing = max(1, font.size // 12)
            layout = caption_layout(draw, text, font, x1 - x0 - 2 * shadow, y1 - y0 - 2 * shadow,
                                    spacing, align="center")
            if not layout:
                continue
            if fallback is None:
                fallback = layout
            if layout[1].count("\n") + 1 <= lines:
                fallback = layout
                break
        if fallback is None:
            raise ValueError("Complete menu caption does not fit")
        font, wrapped, spacing = fallback
        shadow = max(1, font.size // 28)
        left, top, right, bottom = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=spacing, align="center")
        position = (x0 + (x1 - x0 - (right - left) - shadow) / 2 - left,
                    y0 + (y1 - y0 - (bottom - top) - shadow) / 2 - top)
        draw.multiline_text((position[0] + shadow, position[1] + shadow), wrapped, fill="#14202b",
                            font=font, spacing=spacing, align="center")
        draw.multiline_text(position, wrapped, fill=color, font=font, spacing=spacing, align="center")
        return
    floor = max(16, size // 2)
    for font_size in range(size, floor - 1, -max(1, size // 18)):
        font = _font(font_size, bold, family)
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
        font = _font(floor, bold, family)
        wrapped = " ".join(text.split())
        while wrapped and draw.textlength(wrapped + "…" , font=font) > x1 - x0:
            wrapped = wrapped[:-1]
        wrapped += "…"
        bounds = draw.textbbox((0, 0), wrapped, font=font)
    position = ((x0 + x1 - bounds[2] - bounds[0]) / 2, (y0 + y1 - bounds[3] - bounds[1]) / 2)
    # Soft offset shadow, not the heavy black outline of the previous version.
    shadow = max(1, font.size // 28)
    draw.multiline_text((position[0]+shadow, position[1]+shadow), wrapped, fill="#14202b",
                        font=font, align="center")
    draw.multiline_text(position, wrapped, fill=color, font=font, align="center")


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
    base = base.filter(ImageFilter.GaussianBlur(max(2, width / 220)))
    base = Image.blend(base, Image.new("RGB", size, _mix(dark, .58)), .59)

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


def _edge_fade(size):
    """A narrow, smooth edge blend; no circular or geometric crop."""
    w, h = size
    def axis(n):
        distance = max(2, round(n * .12))
        strip = Image.new("L", (n, 1))
        values = []
        for i in range(n):
            t = min(1., min(i, n - 1 - i) / distance)
            values.append(round(255 * t * t * (3 - 2 * t)))
        strip.putdata(values)
        return strip
    return ImageChops.multiply(axis(w).resize(size), axis(h).transpose(Image.Transpose.TRANSPOSE).resize(size))


def _subject_mask(source):
    """Remove connected plain tabletop only when a reliable border exists.

    A bounded thumbnail makes this deterministic and inexpensive. Never force
    opaque photographs into a preset plate shape. If corners or coverage do
    not establish a trustworthy separation, retain the photo and fade edges.
    """
    sample = source.copy()
    sample.thumbnail((240, 240), Image.Resampling.LANCZOS)
    w, h = sample.size
    if min(w, h) < 12:
        return None
    pixels = sample.load()
    offset = max(1, min(w, h) // 25)
    points = [(offset, offset), (w - 1 - offset, offset),
              (offset, h - 1 - offset), (w - 1 - offset, h - 1 - offset)]
    corners = [pixels[p] for p in points]
    background = tuple(round(median(c[channel] for c in corners)) for channel in range(3))
    if max(max(abs(c[i] - background[i]) for i in range(3)) for c in corners) > 42:
        return None
    delta = ImageChops.difference(sample, Image.new("RGB", sample.size, background))
    r, g, b = delta.split()
    allowed = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v <= 37 else 0)
    edges = ([(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)]
             + [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)])
    for point in edges:
        if allowed.getpixel(point) == 255:
            ImageDraw.floodfill(allowed, point, 128)
    mask = allowed.point(lambda value: 0 if value == 128 else 255)
    visible = mask.histogram()[255] / (w * h)
    if not .38 <= visible <= .93 or mask.getpixel((w // 2, h // 2)) != 255:
        return None
    # Reject suspiciously fragmented centre. Soft one-pixel boundaries preserve
    # the existing plate, bowl, glass and their natural silhouette.
    if sum(mask.getpixel((round(w * x), round(h * y))) == 255
           for x in (.33, .5, .67) for y in (.33, .5, .67)) < 7:
        return None
    return mask.resize(source.size, Image.Resampling.LANCZOS).filter(
        ImageFilter.GaussianBlur(max(1, min(source.size) / 350))
    )


def _food_scene(page, source, box):
    """Place a large whole food photograph into the illustrated world."""
    x0, y0, x1, y1 = box
    original=ImageOps.exif_transpose(source).convert("RGBA")
    alpha=original.getchannel("A")
    hist=alpha.histogram()
    visible=sum(hist[32:])/(original.width*original.height)
    # Actual provider alpha is the best possible foreground separator. Never
    # square-crop, fade or clip its natural serving edges.
    identified=alpha.getextrema()[0]<32 and .05<visible<.985
    if not identified:
        alpha=_subject_mask(original.convert("RGB"))
        identified=alpha is not None
    if identified:
        bounds=alpha.point(lambda v: 255 if v>14 else 0).getbbox()
        if bounds:
            original=original.crop(bounds)
            alpha=alpha.crop(bounds)
        original.putalpha(alpha)
        composite=ImageOps.contain(original,(x1-x0,y1-y0),Image.Resampling.LANCZOS)
        food=composite.convert("RGB")
        mask=composite.getchannel("A")
    else:
        food=ImageOps.contain(original.convert("RGB"),(x1-x0,y1-y0),Image.Resampling.LANCZOS)
        mask=_edge_fade(food.size)
    # Colour grading affects food only. No artificial neon saturation.
    food = ImageEnhance.Color(food).enhance(1.15)
    food = ImageEnhance.Contrast(food).enhance(1.07)
    food = ImageEnhance.Brightness(food).enhance(1.045)
    food = ImageEnhance.Sharpness(food).enhance(1.12)
    x = (x0 + x1 - food.width) // 2
    # All dishes in a row sit on the same visual surface.
    y = y1 - food.height
    # A narrow contact shadow anchors the plate or retained photo on
    # its real surface; it is not a circular crop or a plate replacement.
    ellipse = Image.new("L", (food.width, max(8,food.height//7)))
    ImageDraw.Draw(ellipse).ellipse((food.width//12, 0, food.width*11//12, ellipse.height-1),fill=95)
    ellipse = ellipse.filter(ImageFilter.GaussianBlur(max(2,food.height//85)))
    page.paste(Image.new("RGB",ellipse.size,"#111a22"),(x,y1-ellipse.height//2),ellipse)
    if identified:
        # Shadow follows the actual photo silhouette, not an imposed disc.
        shadow = mask.filter(ImageFilter.GaussianBlur(max(3, food.height / 48))).point(lambda v: round(v * .33))
        page.paste(Image.new("RGB", food.size, "#14202b"), (x, y + max(2, food.height // 40)), shadow)
    page.paste(food, (x, y), mask)


# Every world has a physical serving surface. The food remains a real photo;
# these stage elements are drawn behind it and never change its ingredients.
WORLD_STAGE = {
    "kids_race": ("#172634", "#465b70", "#b74436", "#e9b35d"),
    "kids_space": ("#0d203b", "#335875", "#79b8dc", "#f7d16f"),
    "kids_lab": ("#261c38", "#755776", "#df92d4", "#b4ece9"),
    "kids_dino": ("#173a2c", "#5a6246", "#9ca66b", "#e5d5a0"),
    "kids_ocean": ("#123947", "#34717c", "#68bcc2", "#b3e4d2"),
    "kids_dragon": ("#282333", "#62516a", "#ba9564", "#f9dca0"),
    "kids_comic": ("#202a49", "#485878", "#8c87e6", "#d4efff"),
    "kids_night": ("#142032", "#344252", "#a86737", "#ffd99e"),
    "kids_quantum": ("#253c3d", "#566d67", "#b56e38", "#ffd39a"),
    "kids_sky": ("#233f73", "#738db3", "#e1b666", "#ffe6a5"),
    "kids_deep": ("#103f46", "#367a79", "#65c8bc", "#aefff0"),
    "kids_time": ("#44253f", "#6d4b53", "#bd8c42", "#fbe1a6"),
    "kids_heroes": ("#172e35", "#45616a", "#ab7741", "#ffe3a5"),
    "kids_mage": ("#30231e", "#705239", "#c59a52", "#f3dfad"),
}


def stage_art(theme: str) -> Path:
    return theme_art(theme).with_name(f"{'kids_heroes' if theme in {'kids_comic', 'kids_night'} else theme}_stage.webp")


def _world_stage(page, theme, box):
    """An original 3-D serving prop, not a graphic frame or photo tile."""
    left,top,right,bottom=box
    width,height=right-left,bottom-top
    with Image.open(stage_art(theme)) as source:
        stage=ImageOps.contain(source.convert("RGBA"),(width,round(height*.38)),Image.Resampling.LANCZOS)
    # Position top of the actual physical tabletop at the food contact point.
    x=(left+right-stage.width)//2
    y=bottom-stage.height
    page.paste(stage,(x,y),stage)
    baseline=y+round(stage.height*.27)
    # Wide photo and natural alpha shadow, with full food/plate retained.
    food_box=(left,top,right,baseline)
    label_box=(left,baseline+round(stage.height*.34),right,bottom)
    return food_box,label_box


# One completely illustrated workshop, not a repeated sprite. The coordinates
# reference six real tool cabinets in the actual art. The positions are in
# visual reading order; empty benches remain part of the room for small menus.
RACE_FIXTURES = (
    ((.055,.23,.38,.485),(.07,.488,.37,.535)),
    ((.40,.228,.67,.407),(.43,.425,.64,.48)),
    ((.69,.25,.96,.484),(.71,.50,.94,.55)),
    ((.045,.535,.222,.709),(.045,.74,.222,.80)),
    ((.39,.482,.69,.691),(.31,.73,.67,.79)),
    ((.73,.56,.953,.721),(.73,.75,.953,.81)),
)


def _fixture_boxes(size, count):
    selected = {1:(0,),2:(0,4),3:(0,2,4),4:(0,2,3,4),5:(0,1,2,4,5),6:tuple(range(6))}[count]
    def px(box):
        return tuple(round(v*size[i%2]) for i,v in enumerate(box))
    return [(px(RACE_FIXTURES[i][0]),px(RACE_FIXTURES[i][1])) for i in selected]


def _scene_layout(size, count, theme):
    width,height=size
    if not 1<=count<=6:
        raise ValueError("One to six meals per composition")
    # Independently placed foreground props, not rows and columns.
    wide=width>height
    if wide:
        positions={
            1:[(.14,.30,.78,.88)],
            2:[(.07,.30,.49,.84),(.52,.39,.94,.89)],
            3:[(.06,.31,.35,.80),(.37,.40,.67,.89),(.69,.29,.94,.75)],
            4:[(.06,.28,.46,.61),(.51,.32,.94,.59),(.09,.65,.43,.89),(.47,.61,.92,.86)],
            5:[(.06,.27,.35,.62),(.39,.30,.66,.55),(.70,.34,.94,.61),
               (.10,.64,.47,.89),(.51,.63,.91,.89)],
            6:[(.06,.27,.39,.62),(.42,.28,.67,.52),(.70,.34,.94,.61),
               (.08,.65,.30,.89),(.40,.55,.65,.87),(.68,.64,.93,.89)],
        }[count]
    else:
        positions={
            1:[(.08,.31,.91,.88)],
            2:[(.07,.29,.67,.59),(.30,.61,.93,.89)],
            3:[(.07,.29,.57,.60),(.60,.38,.95,.65),(.15,.63,.57,.89)],
            4:[(.06,.29,.56,.56),(.59,.36,.94,.63),(.08,.60,.44,.89),(.47,.65,.93,.89)],
            5:[(.06,.29,.53,.49),(.57,.33,.94,.54),(.07,.53,.47,.70),
               (.50,.57,.94,.74),(.16,.75,.83,.89)],
            6:[(.06,.29,.52,.49),(.56,.33,.94,.51),(.08,.52,.48,.69),
               (.51,.54,.92,.73),(.07,.72,.48,.89),(.52,.75,.94,.89)],
        }[count]
    # On alternate scenes, reflect the lower part horizontally (the top
    # title/hero remains unchanged). Mix the visual sizes and directions.
    if theme in {"kids_space","kids_ocean","kids_dragon"}:
        positions=[(1-x1,y0,1-x0,y1) for x0,y0,x1,y1 in positions]
    return [tuple(round(v*(width if i%2==0 else height)) for i,v in enumerate(box))
            for box in positions]


def _page(menu, size, items, art, theme, page_number, page_count):
    lang = menu.customer.language
    name, challenge, colors = THEMES[theme]
    dark, _, accent = colors
    width, height = size
    illustrated_scene = width > height and theme in SCENE_CROP
    if illustrated_scene:
        with Image.open(theme_art(theme).with_name(f"{theme}_scene.jpg")) as scene:
            scene=scene.crop((0,0,scene.width,round(scene.height*SCENE_CROP[theme])))
            page=scene.convert("RGB").resize(size,Image.Resampling.LANCZOS)
        # Quiet bottom fade so the signature and activity remain readable.
        fade=Image.new("L",(1,height))
        fade.putdata([round(218*max(0,(y/height-.85)/.15)) for y in range(height)])
        page.paste(Image.new("RGB",size,"#0b1320"),(0,0),fade.resize(size))
    else:
        page = _backdrop(art, size, theme, dark, accent)
    draw = ImageDraw.Draw(page)
    m = round(width * .062)
    world = kids_text(lang, name)
    family, highlight, welcome = WORLD_TYPE[theme]
    display_name = getattr(menu, "kids_display_name", None)
    personal = display_name or kids_text(lang, ("Твоє меню", "Твоё меню", "Your menu"))
    text_right = round(width * (.62 if width > height else .59))
    # Soft left-side light falloff protects the personal title while leaving
    # the character and surrounding illustration unobscured.
    shade = Image.new("L", (140, 100))
    shade.putdata([
        round(215 * max(0., 1 - x / 112) ** .75 * max(0., min(1., (27-y)/8)))
        for y in range(100) for x in range(140)
    ])
    page.paste(Image.new("RGB", size, _mix(dark, .26)), (0,0), shade.resize(size))
    title_end = .064 if illustrated_scene else .072
    name_top, name_end = (.066,.142) if illustrated_scene else (.076,.163)
    welcome_top,welcome_end = (.145,.187) if illustrated_scene else (.168,.224)
    _center(draw, world.upper(), (m, round(height * .024), text_right, round(height * title_end)),
            round(min(width * .033, height * .037)), "#F6F0DB", bold=True, lines=1, complete=True)
    _center(draw, personal, (m, round(height * name_top), text_right, round(height * name_end)),
            round(min(width * .104, height * .093)), highlight, bold=True, family=family, complete=True)
    _center(draw, kids_text(lang, welcome), (m, round(height * welcome_top), text_right, round(height * welcome_end)),
            round(min(width * .029, height * .029)), "#FFF3D9", bold=True, complete=True)

    if illustrated_scene:
        slots=(_fixture_boxes(size,len(items)) if theme=="kids_race" else
               landscape_fixtures(theme,size,len(items)))
    else:
        boxes=_scene_layout(size,len(items),theme)
        slots=[_world_stage(page,theme,box) for box in boxes]
    for item,(food_box,_) in zip(items,slots,strict=True):
        with Image.open(item.image_path) as source:
            _food_scene(page,source,food_box)
    for item,(_,label_box) in zip(items,slots,strict=True):
        x0,y0,x1,y1=label_box
        # Shade gently behind the lettering, with transparent edges, not
        # rectangular black strips over the illustrated furniture.
        shade=_edge_fade((x1-x0,y1-y0)).point(lambda v: round(v*.38))
        page.paste(Image.new("RGB",shade.size,"#101a24"),(x0,y0),shade)
        _center(draw,display_dish_title(item.title),label_box,
                round(min((x1-x0)*.08,(y1-y0)*.77)),"#FFF1D7",bold=True,
                family="DejaVuSansCondensed-Bold.ttf",complete=True)
    gap = round(min(size)*.014)
    # The mission is addressed to the recipient on every page, including
    # multi-page menus. Atelier credits remain visibly separate from the child.
    footer = (m, round(height * .905), width - m, round(height * .949))
    footer_text = kids_text(lang, challenge)
    if display_name:
        footer_text = f"{display_name}, {footer_text[:1].lower()}{footer_text[1:]}"
    if page_count > 1:
        footer_text += f"  ·  {page_number}/{page_count}"
    draw.line((m, footer[1], width - m, footer[1]), fill=accent, width=max(3, gap // 8))
    _center(draw, footer_text, footer, round(min(width * .028, height * .027)),
            "#FFF3D9", bold=True, lines=2, complete=True)
    credit = kids_text(lang, ("Створено з любов’ю", "Создано с любовью", "Made with love"))
    _center(draw, f"{credit} · OLGA VOLOSHENKO", (m, round(height * .952), width-m, round(height * .988)),
            round(min(width * .021, height * .023)), highlight, bold=True, lines=1, complete=True)
    return page


def render_kids_pdf(menu, directory: Path, theme: str) -> tuple[Path, Path, Path]:
    fmt = getattr(menu, "output_format", None) or "a3"
    if fmt == "mobile":
        size, paper, margin, per_page, suffix = (1080, 1920), (360, 640), 0, 3, "mobile"
    elif fmt == "a4":
        size, paper, margin, per_page, suffix = (2315, 3342), A4, 7 * mm, 4, "A4_home"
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
    from app.render.kids_comic import COMIC_THEMES, comic_page
    from app.render.kids_game import game_page

    comic_count = (3 if fmt == "mobile" else 1) if theme in COMIC_THEMES else 0
    bonus_count = comic_count or 1
    for i in range(count+bonus_count):
        is_game = i >= count
        rendered = ((comic_page(menu,size,theme,i-count,comic_count) if comic_count else
                     game_page(menu,size,art,theme)) if is_game else
                    _page(menu,size,items[i*per_page:(i+1)*per_page],art,theme,i+1,count))
        with rendered as page:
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
            if i == 0 or i == count:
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
    pdf.save()
    return cover, inside, path
