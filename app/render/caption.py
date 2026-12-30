"""Measured caption wrapping: line breaks never discard characters."""

from __future__ import annotations

import unicodedata


def _clusters(word: str) -> list[str]:
    # Keep combining accents and joined emoji sequences with their base glyph.
    clusters: list[str] = []
    for char in word:
        if clusters and (unicodedata.combining(char) or char in ("\u200d", "\ufe0f") or clusters[-1].endswith("\u200d")):
            clusters[-1] += char
        else:
            clusters.append(char)
    return clusters


def wrap_caption(draw, text: str, font, width: int) -> str | None:
    """Prefer word boundaries; split only a token wider than the whole box."""
    def fits(value):
        left, _, right, _ = draw.textbbox((0, 0), value, font=font)
        return right - left <= width

    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}" if current else word
        if fits(trial):
            current = trial
            continue
        if current:
            lines.append(current)
        current = ""
        if fits(word):
            current = word
            continue
        for cluster in _clusters(word):
            if not fits(cluster):
                return None
            if current and not fits(current + cluster):
                lines.append(current)
                current = cluster
            else:
                current += cluster
    if current:
        lines.append(current)
    return "\n".join(lines)


def caption_layout(draw, text: str, font, width: int, height: int, spacing: int, *, align="left"):
    if width <= 0 or height <= 0:
        return None
    block = wrap_caption(draw, text, font, width)
    if not block:
        return None
    left, top, right, bottom = draw.multiline_textbbox((0, 0), block, font=font, spacing=spacing, align=align)
    if right - left <= width and bottom - top <= height:
        return font, block, spacing
    return None
