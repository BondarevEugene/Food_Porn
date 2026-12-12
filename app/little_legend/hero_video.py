"""Closed pilot: one narrated scene from existing artwork; no generative provider."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import subprocess
import textwrap
import unicodedata
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from hmac import compare_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from app.little_legend.book_delivery import DeliveryStatus
from app.little_legend.generated_art_store import illustration_key, validate_generated_art
from app.little_legend.pilot_cover import PILOT_COVER_SCENE_ID
from app.little_legend.production_effect_ledger import (
    EffectKind,
    EffectStatus,
    get_effect,
    request_fingerprint,
    reserve_effect,
    transition_effect,
)
from app.little_legend.writer_queue import JobStatus

log = logging.getLogger(__name__)
MIN_SECONDS = 45
MAX_SECONDS = 60
MAX_TEXT = 1000
MAX_VIDEO_BYTES = 20 * 1024 * 1024
# Cartoon voice presets, not named people or recordings. Language is selected separately.
VOICES = {"boy": "m3", "girl": "f3", "man": "m2", "woman": "f2"}
LANGUAGES = {"ru", "uk", "en"}


def configured_for(*, owner_id: int, story_id: int) -> bool:
    return (
        owner_id > 0 and story_id > 0
        and os.getenv("APP_ENV") == "pilot"
        and os.getenv("LL_HERO_VIDEO_FICTIONAL_PILOT") == "true"
        and os.getenv("LL_HERO_VIDEO_OWNER_ID") == str(owner_id)
        and os.getenv("LL_HERO_VIDEO_STORY_ID") == str(story_id)
        and re.fullmatch(r"[0-9a-f]{64}", os.getenv("LL_HERO_VIDEO_ART_SHA256", "")) is not None
        and shutil.which("espeak-ng") is not None
        and shutil.which("ffmpeg") is not None
    )


@dataclass(frozen=True)
class Scene:
    art: bytes
    release_id: str


async def load_scene(*, owner_id: int, story_id: int) -> Scene:
    """Require confirmed PDF delivery. Read only the pinned generated illustration."""
    if not configured_for(owner_id=owner_id, story_id=story_id):
        raise PermissionError("Video is not available for this book")
    from app.little_legend.art_storage_config import configured_generated_art_store
    from app.little_legend.book_release import manuscript_fingerprint
    from app.little_legend.illustration_queue_store import list_owner_illustration_jobs
    from app.little_legend.pilot_pdf import approved_pilot_pdf_assets
    from app.little_legend.pilot_pdf_delivery import get_pilot_delivery
    from app.little_legend.release_manifest_store import get_release_manifest
    from app.little_legend.router import _owned_draft

    draft = await _owned_draft(story_id, owner_id)
    if not draft.graph or not draft.graph.nodes or not draft.manuscript or not draft.manuscript.parent_approved:
        raise PermissionError("An approved book is required")
    first = min(draft.graph.nodes, key=lambda node: node.order)
    chapter = next((c for c in draft.manuscript.chapters if c.scene_id == first.id and c.approved), None)
    if chapter is None:
        raise PermissionError("The opening chapter must be approved")

    jobs = await list_owner_illustration_jobs(owner_id=owner_id, story_id=story_id)
    manifest = await get_release_manifest(owner_id=owner_id, story_id=story_id)
    if manifest and manifest.status == DeliveryStatus.SENT and manifest.telegram_message_id:
        try:
            revision = manuscript_fingerprint(graph=draft.graph, manuscript=draft.manuscript, jobs=jobs)
        except KeyError as exc:
            raise PermissionError("Book artwork is incomplete") from exc
        if not compare_digest(revision, manifest.revision_fingerprint):
            raise PermissionError("Book artwork differs from the delivered edition")
        scene_id = first.id  # Standard books use the approved opening artwork.
        release_id = manifest.pdf_sha256
    else:
        pilot = await get_pilot_delivery(owner_id=owner_id, story_id=story_id)
        if pilot is None or pilot.status != EffectStatus.CONFIRMED or not pilot.provider_reference:
            raise PermissionError("No confirmed PDF delivery")
        scene_id = PILOT_COVER_SCENE_ID
        release_id = pilot.effect_key
        approved_pilot_pdf_assets(draft, owner_id=owner_id, story_id=story_id, jobs=jobs)
    # Never use premium/likeness jobs in the initial fictional-only experiment.
    matches = [
        job for job in jobs if (job.owner_id, job.story_id) == (owner_id, story_id)
        and job.scene_id == scene_id and job.status == JobStatus.COMPLETED
        and job.expected_revision == chapter.revision and not job.likeness_review
        and job.premium_manifest_fingerprint is None
    ]
    if len(matches) != 1:
        raise PermissionError("Current approved artwork is missing")
    store = configured_generated_art_store()
    key = illustration_key(owner_id=owner_id, story_id=story_id, job_id=matches[0].job_id)
    raw = await asyncio.to_thread(store.get, key=key)
    validate_generated_art(raw)
    if not compare_digest(hashlib.sha256(raw).hexdigest(), os.environ["LL_HERO_VIDEO_ART_SHA256"]):
        raise PermissionError("Artwork differs from the reviewed pilot image")
    return Scene(raw, release_id)


def normalize_script(text: str) -> str:
    text = " ".join(text.split())
    if not 1 <= len(text) <= MAX_TEXT or any(
        unicodedata.category(c).startswith("C") or c in "{}<>\\" for c in text
    ):
        raise ValueError("Invalid script characters or length")
    if not any(c.isalpha() for c in text) or any(len(word) > 30 for word in text.split()):
        raise ValueError("Invalid line or word length")
    return text


def caption_phrases(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.!?…;])\s+", normalize_script(text))
    return [
        line
        for sentence in sentences
        for line in textwrap.wrap(sentence, width=69, break_long_words=False, break_on_hyphens=False)
    ]


def _run(argv: list[str], *, timeout: int, data: bytes | None = None, directory: Path) -> None:
    # No shell, no user-controlled paths or filter expressions, no network URLs.
    subprocess.run(
        argv, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd=directory, timeout=timeout, check=True,
    )


def _voice_arg(language: str, voice: str) -> str:
    if language not in LANGUAGES or voice not in VOICES:
        raise ValueError("Unknown stock voice / language")
    return f"{language}+{VOICES[voice]}"


def _speak(text: str, *, selector: str, target: str, directory: Path) -> None:
    _run(["espeak-ng", "-b", "1", "-v", selector, "-s", "145", "-w", target, "--stdin"],
         data=text.encode(), directory=directory, timeout=10)


def _timecode(seconds: float) -> str:
    centis = round(seconds * 100)
    seconds, centis = divmod(centis, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{centis:02}"


def _make_mix(directory: Path, *, text: str, selector: str) -> float:
    captions: list[str] = []
    cursor = 0
    mime = None
    with wave.open(str(directory / "voice.wav"), "wb") as target:
        for phrase in caption_phrases(text):
            _speak(phrase, selector=selector, target="phrase.wav", directory=directory)
            with wave.open(str(directory / "phrase.wav"), "rb") as part:
                fmt = (part.getnchannels(), part.getsampwidth(), part.getframerate())
                if fmt[0:2] != (1, 2) or not 8_000 <= fmt[2] <= 48_000 or (mime and mime != fmt):
                    raise ValueError("Unexpected voice format")
                if mime is None:
                    mime = fmt
                    target.setnchannels(fmt[0])
                    target.setsampwidth(fmt[1])
                    target.setframerate(fmt[2])
                rate = fmt[2]
                start = cursor / rate
                cursor += part.getnframes()
                end = cursor / rate
                if end > MAX_SECONDS - 0.5:
                    raise ValueError("Voice text exceeds 60 seconds")
                target.writeframesraw(part.readframes(part.getnframes()))
            line = r"\N".join(textwrap.wrap(phrase, width=35, break_long_words=False))
            captions.append(f"Dialogue: 0,{_timecode(start)},{_timecode(end)},Default,,0,0,0,,{line}")
        if mime is None:
            raise ValueError("Voice has no samples")
        seconds = cursor / mime[2]
        if seconds < MIN_SECONDS - 0.5:
            raise ValueError("Voice text is shorter than 45 seconds")
        target.writeframes(b"\x00\x00" * (mime[2] // 2))

    (directory / "subtitles.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 540\nPlayResY: 960\nWrapStyle: 2\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,25,&H00FFFFFF,&H00FFFFFF,&H00212030,&H88212030,"
        "-1,0,0,0,100,100,0,0,3,5,0,2,30,30,47,1\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        + "\n".join(captions) + "\n", encoding="utf-8",
    )
    return seconds + 0.5


def voice_preview(text: str, *, language: str, voice: str) -> bytes:
    selector = _voice_arg(language, voice)
    with TemporaryDirectory(prefix="ll-hero-voice-") as root:
        directory = Path(root)
        _speak(caption_phrases(text)[0], selector=selector, target="clip.wav", directory=directory)
        _run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", "clip.wav", "-t", "8",
              "-map_metadata", "-1", "-codec:a", "libmp3lame", "-b:a", "64k", "sample.mp3"],
             directory=directory, timeout=20)
        return _read_media(directory / "sample.mp3", maximum=200_000)


def _read_media(path: Path, *, maximum: int) -> bytes:
    if not 128 < path.stat().st_size <= maximum:
        raise ValueError("Export exceeds media file limit")
    return path.read_bytes()


def render_hero_video(art: bytes, *, text: str, language: str, voice: str) -> bytes:
    """Motion-storybook animation: preserve illustration identity, no face inference."""
    from io import BytesIO

    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    validate_generated_art(art)
    selector = _voice_arg(language, voice)
    with TemporaryDirectory(prefix="ll-hero-video-") as root:
        directory = Path(root)
        with Image.open(BytesIO(art), formats=["JPEG"]) as source:
            if source.width * source.height > 16_000_000:
                raise ValueError("Artwork dimensions exceed pilot limit")
            canvas_size = (1080, 1920)
            base = source.convert("RGB")
            scene = ImageEnhance.Brightness(
                ImageOps.fit(base, canvas_size).filter(ImageFilter.GaussianBlur(55))
            ).enhance(0.45)
            front = ImageOps.contain(base, (996, 1660), Image.Resampling.LANCZOS)
            scene.paste(front, ((1080 - front.width) // 2, (1780 - front.height) // 2))
            scene.save(directory / "scene.png")
        duration = _make_mix(directory, text=text, selector=selector)
        # Gentle center push-in; a vertical matte keeps the entire artwork in frame.
        motion = (
            "zoompan=z='1.01+0.025*(1-cos(on/240))':"
            "x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1440:s=540x960:fps=24,"
            "ass=subtitles.ass,format=yuv420p"
        )
        _run([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file",
            "-i", "scene.png", "-protocol_whitelist", "file", "-i", "voice.wav", "-t",
            f"{min(MAX_SECONDS, duration):.3f}", "-vf", motion, "-map_metadata", "-1",
            "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", "hero.mp4",
        ], directory=directory, timeout=95)
        mp4 = _read_media(directory / "hero.mp4", maximum=MAX_VIDEO_BYTES)
        if mp4[4:8] != b"ftyp":
            raise ValueError("An MP4 was not produced")
        return mp4


def delivery_identity(*, owner_id: int, story_id: int, release_id: str) -> dict:
    # One optional video per released pilot edition; ambiguous sends never auto-retry.
    digest = request_fingerprint({"art": "hero-video-v1", "owner": owner_id,
                                  "story": story_id, "release": release_id})
    return dict(
        effect_key=f"llherovideo:{digest}", kind=EffectKind.TELEGRAM_HERO_VIDEO,
        owner_id=owner_id, story_id=story_id, request_sha256=digest,
    )


async def dispatch_hero_video(identity: dict, send: Callable[[], Awaitable[int]]) -> EffectStatus:
    effect, _ = await reserve_effect(**identity)
    if effect.status != EffectStatus.RESERVED:
        return effect.status
    key = {name: identity[name] for name in ("effect_key", "owner_id", "story_id")}
    try:
        await transition_effect(**key, expected_status=EffectStatus.RESERVED, next_status=EffectStatus.DISPATCHED)
    except PermissionError:
        existing = await get_effect(**identity)
        return existing.status if existing else EffectStatus.UNCERTAIN
    try:
        receipt = await send()
        if type(receipt) is not int or receipt <= 0:
            raise ValueError("Missing Telegram video receipt")
    except Exception as exc:
        log.warning("hero_video_dispatch_unconfirmed error=%s", type(exc).__name__)
        receipt = None
    try:
        await transition_effect(
            **key, expected_status=EffectStatus.DISPATCHED,
            next_status=EffectStatus.CONFIRMED if receipt is not None else EffectStatus.UNCERTAIN,
            provider_reference=str(receipt) if receipt is not None else None,
        )
    except Exception as exc:
        log.warning("hero_video_receipt_unconfirmed error=%s", type(exc).__name__)
        return EffectStatus.UNCERTAIN
    return EffectStatus.CONFIRMED if receipt is not None else EffectStatus.UNCERTAIN
