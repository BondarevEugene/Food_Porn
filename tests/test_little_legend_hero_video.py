"""Closed pilot acceptance; real media when CPU tools are available."""
import json
import shutil
import subprocess
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram.types import Message
from PIL import Image, ImageDraw

from app.bot.handlers import little_legend_hero_video as ui
from app.little_legend import hero_video as video
from app.little_legend.production_effect_ledger import EffectStatus

SCRIPT = (
    "Когда красный поезд потерял дорогу, я сначала захотел бежать за ним один. "
    "Потом вспомнил, что у друзей бывает собственный сигнал. Я дважды стукнул по старой двери. "
    "Из темноты ответили два тихих стука. Мы нашли друг друга и заметили огонёк станции. "
    "Тогда я понял, что просить помощи не стыдно. Смелость не значит, что тебе никогда не страшно. "
    "Иногда смелость — это всего лишь первый тихий вопрос: ты можешь пойти рядом со мной? "
    "Если когда-нибудь тебе покажется, что выхода нет, вспомни наш поезд. Иногда достаточно "
    "подождать, прислушаться и найти того, кто ответит тебе своими двумя стуками. "
    "А если друг попросит тебя о помощи, ответь ему первым. Красный поезд напоминает мне об этом каждый раз, "
    "когда я вижу, как станционный фонарь загорается в сумерках."
)


def test_closed_to_everyone_except_exact_configured_pilot(monkeypatch):
    monkeypatch.setattr(video.shutil, "which", lambda command: command)
    monkeypatch.setenv("LL_HERO_VIDEO_FICTIONAL_PILOT", "true")
    monkeypatch.setenv("LL_HERO_VIDEO_OWNER_ID", "9")
    monkeypatch.setenv("LL_HERO_VIDEO_STORY_ID", "2")
    monkeypatch.setenv("LL_HERO_VIDEO_ART_SHA256", "a" * 64)
    monkeypatch.setenv("APP_ENV", "production")
    assert ui.video_button(owner_id=9, story_id=2) is None
    monkeypatch.setenv("APP_ENV", "pilot")
    assert ui.video_button(owner_id=9, story_id=3) is None
    assert ui.video_button(owner_id=8, story_id=2) is None
    assert ui.video_button(owner_id=9, story_id=2).callback_data == "llvid:2"
    monkeypatch.delenv("LL_HERO_VIDEO_FICTIONAL_PILOT")
    assert ui.video_button(owner_id=9, story_id=2) is None


@pytest.mark.parametrize("text", ["", "1234", r"{{\pos(0,0)}}", "слово\x00", "<speak>Hello</speak>", "x" * 1001])
def test_script_is_only_bounded_plain_text(text):
    with pytest.raises(ValueError):
        video.normalize_script(text)


def _synthetic_art() -> bytes:
    picture = Image.new("RGB", (480, 720), "#27354d")
    d = ImageDraw.Draw(picture)
    d.rounded_rectangle((89, 287, 390, 632), radius=71, fill="#c94d56")
    d.ellipse((125, 99, 355, 345), fill="#f0bb78")
    d.ellipse((184, 189, 229, 235), fill="#283f4a")
    d.ellipse((250, 189, 295, 235), fill="#283f4a")
    d.arc((207, 219, 275, 274), start=8, end=175, fill="#542b30", width=9)
    art = BytesIO()
    picture.save(art, "JPEG")
    return art.getvalue()


@pytest.mark.skipif(
    not all(shutil.which(name) for name in ("ffmpeg", "ffprobe", "espeak-ng")),
    reason="Offline media binaries not installed",
)
def test_render_real_cpu_motion_voice_subtitles(tmp_path):
    sample = video.voice_preview(SCRIPT, language="ru", voice="boy")
    girl = video.voice_preview(SCRIPT, language="ru", voice="girl")
    assert len(sample) > 2000 and sample != girl
    rendered = video.render_hero_video(_synthetic_art(), text=SCRIPT, language="ru", voice="boy")
    path = tmp_path / "hero.mp4"
    path.write_bytes(rendered)
    meta = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path),
    ]))
    assert 45 <= float(meta["format"]["duration"]) <= 60
    assert {stream["codec_name"] for stream in meta["streams"]} == {"h264", "aac"}
    v = next(stream for stream in meta["streams"] if stream["codec_type"] == "video")
    assert (v["width"], v["height"]) == (540, 960)

    def frame(seconds):
        return subprocess.check_output([
            "ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(path),
            "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-",
        ])

    a = Image.open(BytesIO(frame(3))).convert("RGB")
    b = Image.open(BytesIO(frame(17))).convert("RGB")
    # Different framing / captions, plus white caption ink in the bottom safe area.
    assert a.crop((0, 0, 540, 800)).tobytes() != b.crop((0, 0, 540, 800)).tobytes()
    subtitle_pixels = a.crop((10, 800, 530, 940)).tobytes()
    assert any(min(subtitle_pixels[i:i + 3]) >= 245 for i in range(0, len(subtitle_pixels), 3))


def _message():
    msg = Mock(spec=Message)
    msg.chat = SimpleNamespace(type="private", id=9)
    msg.from_user = SimpleNamespace(id=9, language_code="ru")
    msg.answer = AsyncMock(return_value=SimpleNamespace(message_id=99))
    msg.answer_audio = AsyncMock()
    msg.answer_video = AsyncMock(return_value=SimpleNamespace(message_id=888))
    return msg


def _callback(msg, data, *, owner=9):
    return SimpleNamespace(message=msg, from_user=SimpleNamespace(id=owner), data=data, answer=AsyncMock())


@pytest.mark.asyncio
async def test_approved_preview_sends_once_and_no_cross_chat_actions(monkeypatch):
    monkeypatch.setattr(ui, "_sessions", {})
    monkeypatch.setattr(ui, "configured_for", lambda **kw: kw == {"owner_id": 9, "story_id": 2})
    scene = AsyncMock(return_value=video.Scene(b"approved illustration", "released"))
    monkeypatch.setattr(ui, "load_scene", scene)
    monkeypatch.setattr(ui, "get_effect", AsyncMock(return_value=None))
    monkeypatch.setattr(ui, "voice_preview", lambda *a, **kw: b"mp3")
    render = Mock(return_value=b"mp4")
    monkeypatch.setattr(ui, "render_hero_video", render)

    async def send_once(identity, send):
        assert identity["owner_id"] == 9 and identity["story_id"] == 2
        assert await send() == 888
        return EffectStatus.CONFIRMED

    monkeypatch.setattr(ui, "dispatch_hero_video", send_once)
    msg = _message()
    await ui.open_hero_video(_callback(msg, "llvid:2", owner=8))
    scene.assert_not_called()
    await ui.open_hero_video(_callback(msg, "llvid:2"))
    token1 = ui._sessions[9].nonce
    await ui.confirm_video(_callback(msg, f"llvidok:{token1}"))
    render.assert_not_called()
    msg.text = SCRIPT
    msg.reply_to_message = SimpleNamespace(message_id=90)
    assert not ui._is_expected_reply(msg)
    msg.reply_to_message.message_id = 99
    assert ui._is_expected_reply(msg)
    await ui.receive_hero_words(msg)
    token2 = ui._sessions[9].nonce
    await ui.choose_video_voice(_callback(msg, f"llvidvoice:boy:{token2}"))
    msg.answer_audio.assert_awaited_once()
    token3 = ui._sessions[9].nonce
    await ui.confirm_video(_callback(msg, f"llvidok:{token2}"))
    render.assert_not_called()
    await ui.confirm_video(_callback(msg, f"llvidok:{token3}"))
    await ui.confirm_video(_callback(msg, f"llvidok:{token3}"))
    render.assert_called_once_with(
        b"approved illustration", text=SCRIPT, language="ru", voice="boy",
    )
    msg.answer_video.assert_awaited_once()
