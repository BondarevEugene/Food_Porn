"""A5 editorial proof combining full prose with explicitly approved images.

Images are supplied in memory by a trusted caller; this module never fetches
URLs, uploads photos, stores files or calls an image generation provider.
"""
from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A5
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    HRFlowable,
    Image,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
)

from app.little_legend.print_renderer import _font
from app.little_legend.story_graph import StoryGraph
from app.little_legend.story_writer import StoryManuscript

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000

# Exactly five light, five vivid and five dark cover directions.
# Tuple: cover background, primary accent, secondary accent, cover title, ornament.
PALETTE_GROUPS = {
    "light": ("lavender", "blush", "sage", "champagne", "sky"),
    "vivid": ("sunrise", "ocean", "coral", "sunflower", "emerald"),
    "dark": ("midnight", "royal", "forest", "burgundy", "obsidian"),
}

EDITION_PALETTES = {
    # Light: soft, airy paper tones.
    "lavender": ("#D9C6F3", "#A88AE0", "#E9D8FF", "#34234F", "#8964C7"),
    "blush": ("#F5C5D8", "#EB83AB", "#FFE1EB", "#59233E", "#D85D91"),
    "sage": ("#C5DDB3", "#8CB86D", "#E5F2CF", "#2D4B32", "#74A653"),
    "champagne": ("#EAD4A5", "#CBA56C", "#F8E7C1", "#59402A", "#B48A50"),
    "sky": ("#B7DDF8", "#6FB5EA", "#DDF1FF", "#234969", "#4E9AD3"),
    # Vivid: saturated and cheerful.
    "sunrise": ("#FFB36B", "#F97358", "#FFD66D", "#49253D", "#E55D52"),
    "ocean": ("#21B6C8", "#087DA3", "#76E1D5", "#073D56", "#087F9C"),
    "coral": ("#FF7C86", "#EF436C", "#FFC168", "#542640", "#D83F67"),
    "sunflower": ("#FFD54D", "#FF983E", "#FFE98A", "#533A24", "#E9A51B"),
    "emerald": ("#36C99A", "#098C82", "#A2E9AD", "#124A43", "#168D70"),
    # Dark: genuine deep backgrounds, luminous accents and light cover type.
    "midnight": ("#171D3D", "#5654A6", "#354B83", "#FFF5E9", "#A4A5E8"),
    "royal": ("#292052", "#6B4DB1", "#443475", "#F8EDFF", "#BFA4F2"),
    "forest": ("#122E2A", "#286955", "#1D4A3C", "#FFF4DE", "#8DCAA7"),
    "burgundy": ("#401D34", "#8A365F", "#61304C", "#FFF1E9", "#D99AB9"),
    "obsidian": ("#1B2530", "#425A6E", "#2B3B4C", "#F7F0DE", "#B2C7D5"),
}



def _validated_image(raw: bytes) -> Image:
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Illustration bytes are missing or oversized")
    try:
        with PILImage.open(BytesIO(raw)) as picture:
            if picture.format not in {"JPEG", "PNG"}:
                raise ValueError("Only JPEG and PNG illustrations are supported")
            width, height = picture.size
            if width < 300 or height < 300 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError("Illustration dimensions are unsupported")
            picture.verify()
    except (OSError, SyntaxError) as exc:
        raise ValueError("Invalid illustration image") from exc
    available_width = A5[0] - 94
    available_height = 285
    scale = min(available_width / width, available_height / height)
    return Image(BytesIO(raw), width=width * scale, height=height * scale)


def _book_paragraphs(text: str) -> list[str]:
    """Preserve author paragraphs and normalize excessively long raw lines.

    This prevents a chapter supplied as a single giant line from becoming an
    unbreakable flowable, without altering punctuation or dropping content.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    result: list[str] = []
    for block in normalized.split("\n"):
        block = block.strip()
        if block:
            result.append(block)
    return result


_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n+")
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?…])\s+")


def _editorial_paragraphs(text: str, *, max_chars: int = 650) -> list[str]:
    """Break oversized blocks at sentence boundaries without dropping prose."""
    if max_chars < 100:
        raise ValueError("Paragraph limit must be at least 100 characters")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    output: list[str] = []
    for block in _PARAGRAPH_BREAK.split(normalized):
        for line in block.split("\n"):
            line = line.strip()
            if not line:
                continue
            if len(line) <= max_chars:
                output.append(line)
                continue
            sentences = _SENTENCE_BOUNDARY.split(line)
            current = ""
            for sentence in sentences:
                if current and len(current) + 1 + len(sentence) > max_chars:
                    output.append(current)
                    current = sentence
                else:
                    current = (current + " " + sentence).strip()
            if current:
                output.append(current)
    return output


def _book_font(*, bold: bool = False) -> str:
    """Use an actual Cyrillic serif instead of the UI sans on supported hosts."""
    name = "LittleLegendSerifBold" if bold else "LittleLegendSerif"
    files = (
        Path("/usr/share/fonts/truetype/dejavu") / ("DejaVuSerif-Bold.ttf" if bold else "DejaVuSerif.ttf"),
        Path("C:/Windows/Fonts") / ("georgiab.ttf" if bold else "georgia.ttf"),
    )
    if name in pdfmetrics.getRegisteredFontNames():
        return name
    for path in files:
        if path.is_file():
            pdfmetrics.registerFont(TTFont(name, str(path)))
            return name
    return _font()


def _blend(first, second, fraction):
    return colors.Color(*(a*(1-fraction)+b*fraction for a,b in
                          zip(first.rgb(),second.rgb(),strict=True)))


def _cover_text(canvas, text, *, y_top, y_bottom, x, width, font, color, maximum):
    """Fit complete text in a dedicated safe zone, never over the cover art."""
    for size in range(maximum, 9, -1):
        style = ParagraphStyle("CoverSafe",fontName=font,fontSize=size,leading=size*1.19,
                               alignment=TA_CENTER,textColor=color,splitLongWords=1)
        block=Paragraph(escape(text),style)
        _, height=block.wrap(width,y_top-y_bottom)
        if height <= y_top-y_bottom:
            block.drawOn(canvas,x,y_bottom+(y_top-y_bottom-height)/2)
            return
    raise ValueError("Cover title cannot fit the safe text area")


def render_illustrated_proof(
    *, title: str, dedication: str, graph: StoryGraph,
    manuscript: StoryManuscript, illustrations: dict[str, bytes],
    approved_scene_ids: set[str],
    edition: str = "editorial_proof",
    palette: str = "lavender",
) -> bytes:
    """Render all chapters and approved images; fail closed on mismatches."""
    if edition not in {"editorial_proof", "digital"}:
        raise ValueError("Unsupported book edition")
    if palette not in EDITION_PALETTES:
        raise ValueError("Unsupported book palette")
    paper, accent, secondary, ink, ornament = EDITION_PALETTES[palette]
    accent_color = colors.HexColor(ornament)
    if not title.strip() or not manuscript.hero_name.strip():
        raise ValueError("Title and hero are required")
    nodes = sorted(graph.nodes, key=lambda item: item.order)
    expected = {node.id for node in nodes}
    chapters = {chapter.scene_id: chapter for chapter in manuscript.chapters}
    if (not expected or len(expected) != len(nodes)
            or len(chapters) != len(manuscript.chapters)
            or set(chapters) != expected):
        raise ValueError("Complete manuscript with unique scenes is required")
    if not manuscript.parent_approved or any(
        not chapter.approved for chapter in chapters.values()
    ):
        raise PermissionError("Approved manuscript is required")
    if set(illustrations) != expected or approved_scene_ids != expected:
        raise PermissionError("Every scene illustration requires explicit approval")
    # Validate all image bytes before producing any PDF pages.
    images = {scene_id: _validated_image(raw) for scene_id, raw in illustrations.items()}
    cover_bytes = illustrations[nodes[0].id]
    font = _book_font()
    display_font = _book_font(bold=True)
    interior_ink = colors.HexColor("#30394C")
    interior_paper = _blend(colors.HexColor("#FFF9EF"), colors.HexColor(paper), .07)
    interior_ornament = _blend(interior_ink, accent_color, .32)
    output = BytesIO()
    width, height = A5
    doc = BaseDocTemplate(
        output, pagesize=A5, leftMargin=48, rightMargin=46,
        topMargin=52, bottomMargin=52, title=title,
        author="Little Legend · personalized illustrated story",
    )
    frame = Frame(48, 52, width - 94, height - 104, showBoundary=0)

    def page(canvas, document):
        canvas.saveState()
        if document.page == 1:
            canvas.setFillColor(colors.HexColor(paper))
            canvas.rect(0, 0, width, height, fill=1, stroke=0)
            # A bookbinding-like frame, not decorative circles competing with
            # the personal title. The title and image each own a measured zone.
            canvas.setStrokeColor(colors.HexColor(ornament))
            canvas.setLineWidth(1.7)
            canvas.roundRect(22, 22, width-44, height-44, 10, fill=0, stroke=1)
            canvas.setStrokeColor(colors.HexColor(ink))
            canvas.setLineWidth(.55)
            canvas.roundRect(29, 29, width-58, height-58, 7, fill=0, stroke=1)
            canvas.setFont(font, 9)
            canvas.setFillColor(colors.HexColor(ink))
            canvas.drawCentredString(width/2,height-57,"L I T T L E   L E G E N D")
            _cover_text(canvas,title,y_top=height-76,y_bottom=height-201,x=48,width=width-94,
                        font=display_font,color=colors.HexColor(ink),maximum=30)
            _cover_text(canvas,manuscript.hero_name,y_top=height-209,y_bottom=height-264,
                        x=48,width=width-94,font=font,color=colors.HexColor(ink),maximum=21)
            canvas.setStrokeColor(accent_color)
            canvas.line(72,height-271,width-72,height-271)
            # The approved first-scene artwork anchors the actual cover;
            # never substitute unapproved/generated media.
            with PILImage.open(BytesIO(cover_bytes)) as cover:
                iw, ih = cover.size
            art_width, art_height = width - 94, 210
            scale = min(art_width / iw, art_height / ih)
            draw_width, draw_height = iw * scale, ih * scale
            canvas.drawImage(
                ImageReader(BytesIO(cover_bytes)),
                (width - draw_width) / 2,
                95 + (art_height - draw_height) / 2,
                width=draw_width, height=draw_height,
                preserveAspectRatio=True, mask="auto",
            )
            canvas.setFont(font, 9)
            canvas.setFillColor(colors.HexColor(ink))
            canvas.drawCentredString(width/2,64,"A PERSONALIZED ILLUSTRATED STORY")
            if edition == "editorial_proof":
                canvas.setFont(font,8)
                canvas.drawCentredString(width/2,49,"РЕДАКЦИОННЫЙ МАКЕТ · НЕ ДЛЯ ТИПОГРАФИИ")
                canvas.drawRightString(width-46,height-34,"EDITORIAL PROOF")
            canvas.restoreState()
            return
        elif edition == "digital":
            canvas.setFillColor(interior_paper)
            canvas.rect(0, 0, width, height, fill=1, stroke=0)
            canvas.setFillColor(colors.HexColor(accent))
            canvas.circle(width - 22, height - 21, 31, fill=1, stroke=0)
            canvas.setFillColor(colors.HexColor(secondary))
            canvas.circle(18, 21, 27, fill=1, stroke=0)
        canvas.setStrokeColor(accent_color if document.page == 1 else interior_ornament)
        canvas.setLineWidth(0.55)
        canvas.line(48, height - 39, width - 46, height - 39)
        canvas.line(48, 40, width - 46, 40)
        canvas.setFont(font, 7)
        canvas.setFillColor(colors.HexColor(ink) if document.page == 1 else interior_ink)
        canvas.drawString(48, height - 29, "L I T T L E   L E G E N D")
        if edition == "editorial_proof":
            canvas.drawRightString(width - 46, height - 29, "EDITORIAL PROOF")
        canvas.drawCentredString(width / 2, 27, f"— {document.page} —")
        canvas.restoreState()

    doc.addPageTemplates(PageTemplate(id="book", frames=[frame], onPage=page))
    title_style = ParagraphStyle(
        "InteriorTitle", fontName=display_font, fontSize=22, leading=30,
        textColor=interior_ink, alignment=TA_CENTER, spaceAfter=22,
    )
    heading = ParagraphStyle(
        "Chapter", fontName=display_font, fontSize=16, leading=24,
        textColor=colors.HexColor("#30394C"),
        alignment=TA_LEFT, spaceAfter=15, keepWithNext=True,
    )
    digital_heading = ParagraphStyle(
        "DigitalChapter", parent=heading, fontSize=17, leading=26,
    )
    body = ParagraphStyle(
        "Body", fontName=font, fontSize=11, leading=18.5,
        textColor=colors.HexColor("#30394C"),
        alignment=TA_JUSTIFY if edition == "digital" else TA_LEFT,
        firstLineIndent=13 if edition == "digital" else 0,
        splitLongWords=1,
        spaceAfter=13, allowWidows=0, allowOrphans=0,
    )
    chapter_label = ParagraphStyle(
        "ChapterLabel", fontName=font, fontSize=8, leading=13,
        textColor=interior_ornament, spaceAfter=8,
    )
    note = ParagraphStyle(
        "Note", parent=body, fontSize=8, leading=13,
        textColor=colors.HexColor("#657089"),
    )
    flow = [
        Spacer(1, 1), PageBreak(),
        Spacer(1, 48), Paragraph("Посвящение", title_style),
        Paragraph(escape(dedication or "Эта история — для тебя."), body),
        PageBreak(),
    ]
    frame_width = width - 94 - 12
    frame_height = height - 104 - 12

    def measured(block):
        return (block.wrap(frame_width, frame_height)[1]
                + block.getSpaceBefore() + block.getSpaceAfter())

    for node in nodes:
        opening = len(flow)
        if edition == "digital":
            flow.append(Spacer(1, 14))
            flow.append(Paragraph(
                f"Глава {node.order:02d}  ·  LITTLE LEGEND", chapter_label,
            ))
            flow.append(Paragraph(escape(node.title), digital_heading))
            flow.append(HRFlowable(width="28%", thickness=1.1, color=accent_color,
                                   hAlign="LEFT", spaceAfter=12))
        else:
            flow.append(Paragraph(
                f"ГЛАВА {node.order:02d} · LITTLE LEGEND", chapter_label,
            ))
            flow.append(Paragraph(escape(node.title), heading))
            flow.append(HRFlowable(width="28%", thickness=1.1, color=accent_color,
                                   hAlign="LEFT", spaceAfter=12))
        prose = [Paragraph(escape(paragraph), body)
                 for paragraph in _editorial_paragraphs(chapters[node.id].text)]
        image = images[node.id]
        # Fit moderately short scenes on one illustrated page where possible.
        # Larger chapters retain full-size calibrated art and flow naturally.
        occupied = sum(measured(block) for block in [*flow[opening:], *prose]) + 20
        available_art = frame_height - occupied - 8
        if 120 <= available_art < image.drawHeight:
            ratio = available_art / image.drawHeight
            image.drawHeight *= ratio
            image.drawWidth *= ratio
        flow.append(image)
        flow.append(Spacer(1, 20))
        flow.extend(prose)
        flow.append(PageBreak())
    if edition == "editorial_proof":
        flow.extend([
        Paragraph("Редакторская информация", title_style),
        Paragraph(
            "Иллюстрации и текст размещены для проверки композиции. "
            "Цветовой профиль, вылеты, переплёт и печатная подготовка "
            "не подтверждены.", note,
        ),
        ])
    elif flow and isinstance(flow[-1], PageBreak):
        flow.pop()
    doc.build(flow)
    return output.getvalue()
