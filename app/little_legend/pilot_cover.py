"""Cover direction for the explicitly scoped, fictional pilot."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.little_legend.router import StoryDraft
    from app.little_legend.story_graph import SceneNode

PILOT_COVER_SCENE_ID = "pilot-cover"


def cover_source(draft: StoryDraft) -> SceneNode:
    if draft.graph is None or not draft.graph.nodes:
        raise PermissionError("Cover needs an approved story plan")
    return min(draft.graph.nodes, key=lambda node: node.order)


def direct_cover(draft: StoryDraft) -> SceneNode:
    source = cover_source(draft)
    hook = " ".join(source.summary.split())[:900]
    return source.model_copy(update={
        "summary": (
            "Portrait front cover for a children's book, not a chapter frame. "
            "Show the fictional hero large, actively stepping into the adventure. "
            "Use the story's most recognizable object from this setup as a visual clue. "
            "Do not reveal the resolution. Put the hero below the upper quarter and leave "
            "that top quarter calm and uncluttered for a typeset title. "
            "Keep faces, hands and clues out of trim and title areas. No lettering. "
            "Opening setup: " + hook
        ),
    })


def typeset_cover(art: bytes, title: str) -> bytes:
    """Render the actual title locally, without sending it to an image model."""
    from io import BytesIO
    from textwrap import wrap

    from PIL import Image, ImageDraw, ImageFont

    with Image.open(BytesIO(art)) as source:
        canvas = source.convert("RGB").convert("RGBA")
    width, height = canvas.size
    if height <= width:
        raise ValueError("Cover must be portrait")
    title = " ".join(title.split()).strip()
    if not title:
        raise ValueError("Cover title is missing")

    band_height = height * 27 // 100
    overlay = Image.new("RGBA", (width, band_height))
    shade = ImageDraw.Draw(overlay)
    for y in range(band_height):
        alpha = 212 - 212 * y // band_height
        shade.line((0, y, width, y), fill=(20, 17, 35, alpha))
    canvas.alpha_composite(overlay)
    draw = ImageDraw.Draw(canvas)

    for font_size in range(width // 10, 14, -2):
        font = ImageFont.truetype("DejaVuSerif-Bold.ttf", font_size)
        max_width = width * 80 // 100
        lines = wrap(title, width=max(5, max_width // max(1, font_size // 2)))
        if not 1 <= len(lines) <= 4:
            continue
        if any(draw.textlength(line, font=font) > max_width for line in lines):
            continue
        step = font_size * 12 // 10
        if step * len(lines) > band_height * 3 // 4:
            continue
        for index, line in enumerate(lines):
            draw.text(
                (width / 2, height * 0.045 + step * index), line,
                font=font, anchor="mt", fill=(255, 247, 224), stroke_width=1,
                stroke_fill=(29, 21, 32),
            )
        out = BytesIO()
        canvas.convert("RGB").save(out, format="JPEG", quality=92, optimize=True)
        return out.getvalue()
    raise ValueError("Cover title does not fit")
