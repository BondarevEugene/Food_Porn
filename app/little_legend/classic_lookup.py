"""Exact-word classic title recognition and bounded Wikimedia discovery."""
from __future__ import annotations

import asyncio
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

import httpx

from app.little_legend import pilot_intake
from app.little_legend.classic_sources import TALES

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_PLAIN_TITLE = re.compile(r"[^\W\d_][\w\s\-–—.'’ʼ«»„“”(),!?…]*", re.UNICODE)
_QUALIFIER = re.compile(
    r"\s+\((?:сказка|народная сказка|басня|казка|байка|fairy tale|folk tale|fable)\)$", re.I,
)
_TALE_CATEGORY = re.compile(r"сказк|народн.{0,10}казк|казки|басн|байк|fairy tales|folk.?tales|fables", re.I)
_EXCLUDED = re.compile(r"фильм|мультф|мультсер|серіал|сериал|опер[аиы]|балет|film|television|opera|ballet", re.I)
# Only these constant Wikimedia hosts may receive the title query.
_LANGUAGES = {"ru", "uk", "en"}
_USER_AGENT = "LittleLegendTitleLookup/1.0 (https://github.com/BondarevEugene/Food_Porn)"


def words(title: str) -> tuple[str, ...]:
    text = unicodedata.normalize("NFKC", title).casefold().replace("ё", "е")
    # Apostrophes within Ukrainian words are orthographic, not word boundaries.
    text = re.sub(r"(?<=[^\W\d_])['’ʼ](?=[^\W\d_])", "", text)
    return tuple(_WORD.findall(text))


def valid_query(title: str) -> bool:
    text = title.strip().strip("«»\"„“”").strip()
    tokens = words(text)
    return bool(
        2 <= len(text) <= 100 and 1 <= len(tokens) <= 12
        and all(len(token) <= 36 for token in tokens)
        and _PLAIN_TITLE.fullmatch(text) and not any(ch.isdigit() for ch in text)
        and not any(unicodedata.category(ch).startswith("C") for ch in text)
        and not re.search(r"\b(?:https?|www|gmail|telegram)\b", text, re.I)
    )


def _one_typo(a: str, b: str) -> bool:
    """One insertion, deletion, substitution or adjacent transposition."""
    if max(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) != len(b):
        long, short = (a, b) if len(a) > len(b) else (b, a)
        return any(long[:i] + long[i + 1:] == short for i in range(len(long)))
    diff = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
    return len(diff) == 1 or (
        len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]
    )


def title_distance(query: tuple[str, ...], reference: tuple[str, ...]) -> int | None:
    if not query or len(query) != len(reference):
        return None
    changes = [(a, b) for a, b in zip(query, reference, strict=True) if a != b]
    # Short connector words must match; never reorder, omit or add a whole word.
    if len(changes) > (1 if len(query) < 4 else 2) or any(not _one_typo(a, b) for a, b in changes):
        return None
    return len(changes)


@dataclass(frozen=True)
class CatalogueMatch:
    key: str
    distance: int


def catalogue_match(title: str) -> tuple[CatalogueMatch | None, bool]:
    query = words(title)
    found = {}
    for key, (names, _, _) in pilot_intake.CATALOG.items():
        aliases = TALES[key].aliases if key in TALES else (
            ("Hare and Tortoise", "Hare and the Tortoise") if key == "hare" else ("Lion and Mouse", "Lion and the Mouse")
        )
        distances = [x for name in (*names, *aliases) if (x := title_distance(query, words(name))) is not None]
        if distances:
            found[key] = min(distances)
    if not found:
        return None, False
    best = min(found.values())
    winners = [key for key, distance in found.items() if distance == best]
    return (CatalogueMatch(winners[0], best), False) if len(winners) == 1 else (None, True)


@dataclass(frozen=True)
class OnlineTitle:
    title: str
    page_url: str
    identity: str
    distance: int


@dataclass(frozen=True)
class OnlineLookup:
    status: Literal["found", "not_found", "ambiguous", "unavailable"]
    result: OnlineTitle | None = None


def _candidates(data: dict, *, lang: str, query: tuple[str, ...]) -> list[OnlineTitle]:
    found = []
    for item in data.get("query", {}).get("pages", []):
        title = item.get("title")
        page_id = item.get("pageid")
        props = item.get("pageprops", {})
        if (
            type(page_id) is not int or page_id <= 0 or item.get("ns") != 0
            or not isinstance(title, str) or not valid_query(title) or "disambiguation" in props
        ):
            continue
        base_title = _QUALIFIER.sub("", title)
        cats = [cat.get("title", "") for cat in item.get("categories", [])]
        if (
            not any(_TALE_CATEGORY.search(cat) and not _EXCLUDED.search(cat) for cat in cats)
            or title != base_title and _EXCLUDED.search(title[len(base_title):])
            or title == base_title and "(" in title and query != words(title)
        ):
            continue
        if title == base_title and "(" in title and _EXCLUDED.search(title.split("(", 1)[1]):
            continue
        distance = title_distance(query, words(base_title))
        if distance is not None:
            found.append(OnlineTitle(
                title=title, page_url=f"https://{lang}.wikipedia.org/?curid={page_id}",
                identity=props.get("wikibase_item") or f"{lang}:{page_id}", distance=distance,
            ))
    return found


async def _search(client: httpx.AsyncClient, *, lang: str, query: tuple[str, ...]) -> list[OnlineTitle] | None:
    if lang not in _LANGUAGES:
        raise ValueError("Unsupported title language")
    try:
        async with asyncio.timeout(3.0):
            r = await client.get(f"https://{lang}.wikipedia.org/w/api.php", params={
                "action": "query", "format": "json", "formatversion": "2",
                "generator": "search", "gsrsearch": " ".join(query), "gsrnamespace": "0",
                "gsrlimit": "8", "gsrenablerewrites": "1",
                "prop": "categories|pageprops", "cllimit": "100", "clshow": "!hidden",
            })
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict) or "error" in data:
                return None
            return _candidates(data, lang=lang, query=query)
    except (httpx.HTTPError, TimeoutError, ValueError, TypeError, AttributeError):
        return None


async def lookup_online(title: str, *, lang: str) -> OnlineLookup:
    if not valid_query(title):
        return OnlineLookup("not_found")
    query = words(title)
    languages = (
        (lang if lang in {"ru", "uk"} else "ru", "uk" if lang != "uk" else "ru")
        if re.search("[а-яіїєґ]", " ".join(query)) else ("en",)
    )
    try:
        async with httpx.AsyncClient(headers={"User-Agent": _USER_AGENT},
                                     timeout=2.5, follow_redirects=False) as client:
            results = await asyncio.gather(*(_search(client, lang=language, query=query) for language in languages))
    except (ImportError, ValueError):
        return OnlineLookup("unavailable")
    if all(result is None for result in results):
        return OnlineLookup("unavailable")
    matches = [hit for listing in results if listing is not None for hit in listing]
    if not matches:
        return OnlineLookup("unavailable" if any(result is None for result in results) else "not_found")
    best = min(hit.distance for hit in matches)
    strongest = [hit for hit in matches if hit.distance == best]
    if len({hit.identity for hit in strongest}) != 1:
        return OnlineLookup("ambiguous")
    return OnlineLookup("found", strongest[0])
