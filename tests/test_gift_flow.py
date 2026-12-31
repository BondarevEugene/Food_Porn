"""Verify that the customer's five goals drive both the bot and the image plan."""
import json
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app.bot.handlers import wallpaper
from app.bot.states.wallpaper import WallpaperStates
from app.config import Settings
from app.services.gift_pricing import checkout_price_uah, image_cost_usd
from app.services.goal_story import GoalScenePlanner
from app.services.replicate_vision_board import ImageSafetyError


@pytest.fixture(autouse=True)
def isolate_gift_planner_database(monkeypatch):
    from app.services import goal_story

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def fake_log_openai_response(*args, **kwargs):
        return None

    monkeypatch.setattr(
        goal_story,
        "async_session_maker",
        lambda: FakeSession(),
    )

    monkeypatch.setattr(
        goal_story,
        "log_openai_response",
        fake_log_openai_response,
    )


GOALS = ["Здоровье", "Путешествие", "Свой дом", "Успешный бизнес", "Любовь"]


class FakeState:
    def __init__(self, **data):
        self.data = data
        self.state = None

    async def get_data(self):
        return self.data

    async def get_state(self):
        return self.state.state if self.state is not None else None

    async def update_data(self, **values):
        self.data.update(values)

    async def set_state(self, value):
        self.state = value

    async def clear(self):
        self.data.clear()
        self.state = None


def make_photo(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (440, 540), "#bd9174").save(path)


def fake_message(user_id=42):
    notice = SimpleNamespace(delete=AsyncMock())
    return SimpleNamespace(from_user=SimpleNamespace(id=user_id),
        answer=AsyncMock(return_value=notice), answer_photo=AsyncMock(),
        answer_document=AsyncMock())


@pytest.mark.asyncio
async def test_optional_style_selection_updates_render_job(tmp_path):
    state = FakeState(lang="ru", style="dark", render_job={"id": "old"})
    await state.set_state(WallpaperStates.waiting_for_goals)
    callback = SimpleNamespace(data="gift_style:color", answer=AsyncMock(),
                               from_user=SimpleNamespace(id=42),
                               message=SimpleNamespace(edit_reply_markup=AsyncMock()))
    await wallpaper.select_gift_style(callback, state)
    assert state.data["style"] == "color"
    assert state.data["render_job"] is None
    assert "цветную" in callback.answer.await_args.args[0]
    keyboard = callback.message.edit_reply_markup.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[2][0].text.startswith("✓ ")


def test_gift_image_model_has_its_own_quality_settings():
    settings = Settings(_env_file=None)
    assert settings.wallpaper_image_model == "gpt-image-2.5-sunburst"
    assert settings.wallpaper_image_quality == "xhigh"


@pytest.mark.asyncio
async def test_planner_matches_unordered_photos_to_customer_goals(tmp_path):
    photos = [tmp_path / f"{i}.jpg" for i in range(5)]
    for p in photos:
        make_photo(p)

    class Completions:
        request = None

        async def create(self, **kwargs):
            self.request = kwargs["messages"][-1]["content"]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "assignments": [4, 1, 3, 2, 0],
                "scenes": [f"person in scene {n}" for n in range(5)],
            })))], usage=SimpleNamespace(prompt_tokens=2150, completion_tokens=180))

    completions = Completions()
    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    plan = await GoalScenePlanner(Settings(_env_file=None), client=fake_client).plan(
        photos=photos, goals=GOALS, lang="ru")
    assert list(plan.assignments) == [4, 1, 3, 2, 0]
    assert json.loads(completions.request[0]["text"])["customer_goals_in_order"] == GOALS
    assert sum(part["type"] == "image_url" for part in completions.request) == 5
    assert plan.ai_cost_usd == Decimal("0.0004305")


@pytest.mark.asyncio
async def test_planner_repairs_incomplete_pairing_but_rejects_missing_goals(tmp_path):
    photos = [tmp_path / f"{i}.jpg" for i in range(5)]
    for p in photos:
        make_photo(p)

    class Completions:
        async def create(self, **kwargs):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "assignments": [0, 0, 1, 2, 3], "scenes": ["scene"] * 5,
            })))], usage=SimpleNamespace(prompt_tokens=200, completion_tokens=100))

    planner = GoalScenePlanner(Settings(_env_file=None), client=SimpleNamespace(
        chat=SimpleNamespace(completions=Completions())))
    with pytest.raises(ValueError):
        await planner.plan(photos=photos, goals=GOALS[:4])
    plan = await planner.plan(photos=photos, goals=GOALS)
    assert len(plan.assignments) == len(GOALS)
    assert set(plan.assignments) == set(range(len(photos)))
    with pytest.raises(ValueError):
        wallpaper.parse_five_goals("One\nTwo\nThree\nFour")
    assert wallpaper.parse_five_goals("\n".join(f"{i}. {goal}" for i, goal in enumerate(GOALS, 1))) == GOALS


def test_goals_can_be_full_sentences_without_artificial_caption_limit():
    goals = [
        "Хочу провести лето у моря вместе с семьёй и каждое утро встречать рассвет на берегу",
        "Мечтаю построить уютный дом с садом и большой верандой, где мы будем собираться вместе",
        "Открыть своё дело, которое приносит пользу людям и позволяет чаще быть рядом с близкими",
        "Больше путешествовать, узнавать новые места и сохранять тёплые воспоминания о каждом дне",
        "Заботиться друг о друге и проводить больше времени вместе, даже когда жизнь становится насыщенной",
    ]
    assert all(len(goal) > 42 for goal in goals)
    assert wallpaper.parse_five_goals("\n".join(goals)) == goals


@pytest.mark.asyncio
async def test_seven_photos_and_nine_wishes_reach_scene_planner(tmp_path):
    goals = [f"Wish {index}" for index in range(1, 10)]
    photos = [tmp_path / f"photo_{index}.jpg" for index in range(7)]
    for photo in photos:
        make_photo(photo)

    class Completions:
        request = None

        async def create(self, **kwargs):
            self.request = kwargs["messages"][-1]["content"]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "assignments": [6, 0, 1, 2, 3, 4, 5, 6, 0],
                "scenes": [f"photographic scene {n}" for n in range(9)],
            })))], usage=SimpleNamespace(prompt_tokens=500, completion_tokens=400))

    completions = Completions()
    planner = GoalScenePlanner(Settings(_env_file=None), client=SimpleNamespace(
        chat=SimpleNamespace(completions=completions)))
    plan = await planner.plan(photos=photos, goals=goals, lang="ru")
    assert len(plan.assignments) == len(plan.scenes) == 9
    assert set(plan.assignments) == set(range(7))
    assert sum(part["type"] == "image_url" for part in completions.request) == 7
    assert json.loads(completions.request[0]["text"])["customer_goals_in_order"] == goals
    assert wallpaper.parse_five_goals("\n".join(f"{n}. {goal}" for n, goal in enumerate(goals, 1))) == goals
    with pytest.raises(ValueError):
        wallpaper.parse_five_goals("\n".join(goals + ["Wish 10"]))


def test_pairing_covers_all_uploaded_photos():
    from app.services.goal_story import valid_photo_pairing

    assert valid_photo_pairing([0, 1, 1, 0, 1], 2)
    assert valid_photo_pairing([0, 1, 2, 3, 4], 7)
    assert valid_photo_pairing([0, 1, 2, 3, 4, 5, 6, 6, 0], 7, 9)
    assert not valid_photo_pairing([0, 0, 1, 2, 3], 7)
    assert not valid_photo_pairing([0, 1, 2, 3, 4, 5, 6, 6, True], 7, 9)


@pytest.mark.asyncio
async def test_five_photo_album_waits_for_required_goals(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    stream = BytesIO()
    Image.new("RGB", (440, 540), "#b29173").save(stream, "JPEG")
    jpeg = stream.getvalue()

    class Bot:
        async def get_file(self, file_id):
            return file_id

        async def download(self, file_id, destination):
            destination.write(jpeg)

    state = FakeState(lang="ru")
    generated = []

    async def fake_generate(message, state, settings, session_factory):
        generated.append((state.data["goals"], [p.name for p in wallpaper.upload_paths(settings, 42)]))

    monkeypatch.setattr(wallpaper, "generate_wallpapers", fake_generate)
    await state.set_state(WallpaperStates.waiting_for_five_photos)
    for message_id in (103, 105, 101, 104, 102):
        photo = SimpleNamespace(file_id=str(message_id), file_size=len(jpeg))
        message = SimpleNamespace(message_id=message_id, photo=[photo], document=None,
            caption=None, from_user=SimpleNamespace(id=42), bot=Bot(), answer=AsyncMock())
        await wallpaper.collect_five_photos(message, state, settings, None)
    assert state.state == WallpaperStates.waiting_for_five_photos
    assert generated == []
    callback = SimpleNamespace(from_user=SimpleNamespace(id=42), message=fake_message(), answer=AsyncMock())
    await wallpaper.finish_gift_photos(callback, state, settings, None)
    assert state.state == WallpaperStates.waiting_for_product
    keyboard = callback.message.answer.await_args.kwargs["reply_markup"]
    assert {button.callback_data for row in keyboard.inline_keyboard for button in row} == {
        "gift_product:collage", "gift_back_to_photos", "back_to_products"
    }
    callback.data = "gift_product:collage"
    await wallpaper.select_gift_product(callback, state)
    assert state.state == WallpaperStates.waiting_for_goals
    assert state.data["gift_product"] == "collage"
    submitted = SimpleNamespace(text="\n".join(GOALS), from_user=callback.from_user, answer=AsyncMock())
    await wallpaper.collect_goals(submitted, state, settings, None)
    assert generated == []
    markup = submitted.answer.await_args.kwargs["reply_markup"]
    actions = [row[0].callback_data for row in markup.inline_keyboard]
    assert actions.index("gift_continue_goals") == 3
    assert "➡️ Далее" in markup.inline_keyboard[3][0].text
    callback.message.model_copy = lambda **kwargs: submitted
    await wallpaper.continue_gift_goals(callback, state, settings, None)
    assert generated == [(GOALS, [f"photo_{n}.jpg" for n in range(101, 106)])]


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 6, 7])
async def test_album_accepts_one_to_seven_photos(tmp_path, monkeypatch, count):
    settings = Settings(_env_file=None, storage_root=tmp_path, wayforpay_video_story_price_uah=Decimal("49.00"))
    stream = BytesIO()
    Image.new("RGB", (440, 540), "#b29173").save(stream, "JPEG")
    jpeg = stream.getvalue()

    class Bot:
        async def get_file(self, file_id):
            return file_id

        async def download(self, file_id, destination):
            destination.write(jpeg)

    state = FakeState(lang="ru")
    await state.set_state(WallpaperStates.waiting_for_five_photos)
    for message_id in range(100, 100 + count):
        message = SimpleNamespace(message_id=message_id,
            photo=[SimpleNamespace(file_id=str(message_id), file_size=len(jpeg))],
            document=None, caption=None, from_user=SimpleNamespace(id=42), bot=Bot(),
            answer=AsyncMock())
        await wallpaper.collect_five_photos(message, state, settings, None)
    assert len(wallpaper.upload_paths(settings, 42)) == count
    assert state.state == WallpaperStates.waiting_for_five_photos
    callback = SimpleNamespace(from_user=SimpleNamespace(id=42), message=fake_message(), answer=AsyncMock())
    await wallpaper.finish_gift_photos(callback, state, settings, None)
    assert state.state == WallpaperStates.waiting_for_product
    keyboard = callback.message.answer.await_args.kwargs["reply_markup"]
    assert {button.callback_data for row in keyboard.inline_keyboard for button in row} == {
        "gift_product:collage", "gift_product:video", "gift_product:both", "gift_back_to_photos", "back_to_products"
    }
    callback.data = "gift_product:both"
    configured = settings.model_copy(update={"wayforpay_video_story_price_uah": Decimal("49.00")})
    await wallpaper.select_gift_product(callback, state, settings=configured)
    assert state.state == WallpaperStates.waiting_for_goals
    assert state.data["gift_product"] == "both"


@pytest.mark.asyncio
async def test_eighth_photo_is_not_saved(tmp_path):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    folder = settings.uploads_dir / "wallpapers" / "42"
    for index in range(7):
        make_photo(folder / f"photo_{index}.jpg")
    state = FakeState(lang="ru")
    message = SimpleNamespace(from_user=SimpleNamespace(id=42), answer=AsyncMock())
    await wallpaper.collect_five_photos(message, state, settings, None)
    assert len(wallpaper.upload_paths(settings, 42)) == 7


@pytest.mark.asyncio
async def test_one_photo_also_requires_goals_and_supports_caption(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    stream = BytesIO()
    Image.new("RGB", (440, 540), "#bd9174").save(stream, "JPEG")

    class Bot:
        async def get_file(self, file_id):
            return file_id

        async def download(self, file_id, destination):
            destination.write(stream.getvalue())

    generated = []

    async def fake_generate(message, state, settings, session_factory):
        generated.append(state.data["goals"])

    monkeypatch.setattr(wallpaper, "generate_wallpapers", fake_generate)
    state = FakeState(lang="ru")
    await state.set_state(WallpaperStates.waiting_for_photo)
    for index, caption in enumerate((None, "\n".join(GOALS)), start=1):
        message = SimpleNamespace(message_id=index, caption=caption, photo=[SimpleNamespace(file_id="p", file_size=100)],
            document=None, from_user=SimpleNamespace(id=42), bot=Bot(), answer=AsyncMock())
        await wallpaper.collect_photo(message, state, settings, None)
        assert state.state == WallpaperStates.waiting_for_five_photos
        assert generated == []
        keyboard = message.answer.await_args.kwargs["reply_markup"]
        assert {button.callback_data for row in keyboard.inline_keyboard for button in row} == {
            "gift_photos_done", "back_to_products"
        }
    assert state.data["goals"] == GOALS
    assert len(wallpaper.upload_paths(settings, 42)) == 2
    callback = SimpleNamespace(from_user=SimpleNamespace(id=42), message=fake_message(), answer=AsyncMock())
    await wallpaper.finish_gift_photos(callback, state, settings, None)
    assert state.state == WallpaperStates.waiting_for_product


@pytest.mark.asyncio
@pytest.mark.parametrize("public_free", [False, True])
async def test_generates_five_scenes_and_delivers_exact_customer_goals(tmp_path, monkeypatch, public_free):
    settings = Settings(_env_file=None, storage_root=tmp_path,
                        public_free_generation_enabled=public_free,
                        free_generation_telegram_ids=() if public_free else (42,))
    folder = settings.uploads_dir / "wallpapers" / "42"
    for n in range(101, 106):
        make_photo(folder / f"photo_{n}.jpg")

    class Planner:
        def __init__(self, settings):
            pass

        async def plan(self, *, photos, goals, lang):
            assert list(goals) == GOALS and [p.name for p in photos] == [f"photo_{n}.jpg" for n in range(101, 106)]
            return SimpleNamespace(assignments=(4, 1, 3, 2, 0),
                scenes=("sea", "sun", "house", "office", "garden"), ai_cost_usd=Decimal("0.02"))

    delivered = []

    class Renderer:
        def __init__(self, *, output_dir, model, quality):
            self.output_dir = output_dir
            self.total_cost_usd = Decimal("0.40")
            assert model == "gpt-image-2.5-sunburst" and quality == "xhigh"

        async def generate_goal_story(self, **kwargs):
            delivered.append(kwargs)
            self.output_dir.mkdir(parents=True, exist_ok=True)
            files = {}
            for key in ("mobile", "desktop"):
                file = self.output_dir / f"{key}.png"
                Image.new("RGB", (540, 960), "#bd9174").save(file)
                files[key] = file
            return files

    monkeypatch.setattr(wallpaper, "GoalScenePlanner", Planner)
    monkeypatch.setattr(wallpaper, "ReplicateVisionBoardRenderer", Renderer)
    monkeypatch.setattr(wallpaper, "PaymentService", lambda _settings: SimpleNamespace(portmone_ready=False))
    message = fake_message()
    await wallpaper.generate_wallpapers(message, FakeState(lang="ru", goals=GOALS), settings, None)
    assert len(delivered) == 1
    assert delivered[0]["goals"] == GOALS and delivered[0]["assignments"] == [4, 1, 3, 2, 0]
    assert delivered[0]["style"] == "dark"
    assert message.answer_photo.await_count == (1 if public_free else 2)
    assert message.answer_document.await_count == 2
    assert not any(folder.iterdir())


@pytest.mark.asyncio
async def test_payment_uses_actual_five_scene_usage_plus_five_percent(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path, usd_exchange_rate=40,
                        gift_price_stars=7)
    make_photo(settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg")

    class Planner:
        def __init__(self, settings):
            pass

        async def plan(self, **kwargs):
            return SimpleNamespace(assignments=(0,)*5, scenes=("a",)*5, ai_cost_usd=Decimal("0.01"))

    class Renderer:
        total_cost_usd = Decimal("0.40")

        def __init__(self, *, output_dir, model, quality):
            self.output_dir = output_dir

        async def generate_goal_story(self, **kwargs):
            self.output_dir.mkdir(parents=True, exist_ok=True)
            files = {}
            for key in ("mobile", "desktop"):
                file = self.output_dir / f"{key}.png"
                Image.new("RGB", (540, 960), "#bd9174").save(file)
                files[key] = file
            return files

    amounts = []

    class Repo:
        def __init__(self, session):
            pass

        async def create(self, **kwargs):
            amounts.append(kwargs["amount"])
            assert kwargs["stars_amount"] == 7
            return SimpleNamespace(id=7, stars_amount=7)

    class SessionFactory:
        def __call__(self):
            return self
        async def __aenter__(self):
            return object()
        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(wallpaper, "GoalScenePlanner", Planner)
    monkeypatch.setattr(wallpaper, "ReplicateVisionBoardRenderer", Renderer)
    monkeypatch.setattr(wallpaper, "WallpaperOrderRepository", Repo)
    attribute = AsyncMock()
    monkeypatch.setattr(wallpaper, "attribute_collage_for_payment", attribute)
    message = fake_message()
    message.bot = SimpleNamespace(create_invoice_link=AsyncMock(return_value="https://t.me/invoice"))
    await wallpaper.generate_wallpapers(message, FakeState(lang="ru", goals=GOALS), settings, SessionFactory())
    assert amounts == [Decimal("17.22")]
    attribute.assert_awaited_once()
    assert attribute.await_args.args[1].id == 7
    assert message.bot.create_invoice_link.await_args.kwargs["currency"] == "XTR"
    usage = SimpleNamespace(input_tokens_details=SimpleNamespace(text_tokens=200, image_tokens=2500),
        output_tokens_details=SimpleNamespace(image_tokens=6240, text_tokens=0), output_tokens=6240)
    assert checkout_price_uah(Decimal("0.01") + image_cost_usd(usage, "gpt-image-1.5"), 40) > 0


@pytest.mark.asyncio
async def test_safety_error_explains_retry_and_reuses_scene_plan(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path, admin_telegram_ids=(42,))
    make_photo(settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg")
    plans = []
    render_dirs = []

    class Planner:
        def __init__(self, settings):
            pass

        async def plan(self, **kwargs):
            plans.append(kwargs)
            return SimpleNamespace(assignments=(0,)*5, scenes=("safe day",)*5,
                                   ai_cost_usd=Decimal("0.01"))

    class Renderer:
        total_cost_usd = Decimal("0.4")

        def __init__(self, *, output_dir, model, quality):
            self.output_dir = output_dir
            render_dirs.append(output_dir)

        async def generate_goal_story(self, **options):
            if len(render_dirs) == 1:
                raise ImageSafetyError(2, "output")
            self.output_dir.mkdir(parents=True, exist_ok=True)
            files = {}
            for name in ("mobile", "desktop"):
                path = self.output_dir / f"{name}.png"
                Image.new("RGB", (540, 960), "#bd9174").save(path)
                files[name] = path
            return files

    monkeypatch.setattr(wallpaper, "GoalScenePlanner", Planner)
    monkeypatch.setattr(wallpaper, "ReplicateVisionBoardRenderer", Renderer)
    monkeypatch.setattr(wallpaper, "PaymentService", lambda _settings: SimpleNamespace(portmone_ready=False))
    state = FakeState(lang="ru", goals=GOALS)
    message = fake_message()
    await wallpaper.generate_wallpapers(message, state, settings, None)
    assert state.state == WallpaperStates.waiting_for_goals
    assert "Готовые сцены сохранены" in message.answer.await_args.args[0]
    assert len(plans) == 1
    assert len(render_dirs) == 1
    submitted = SimpleNamespace(text="\n".join(GOALS),
                                from_user=message.from_user, answer=message.answer,
                                answer_photo=message.answer_photo, answer_document=message.answer_document)
    await wallpaper.collect_goals(submitted, state, settings, None)
    assert len(render_dirs) == 1
    callback = SimpleNamespace(from_user=message.from_user, answer=AsyncMock(),
                               message=SimpleNamespace(model_copy=lambda **kwargs: submitted))
    await wallpaper.continue_gift_goals(callback, state, settings, None)
    assert len(plans) == 1
    assert render_dirs == [render_dirs[0], render_dirs[0]]
    assert message.answer_document.await_count == 2


@pytest.mark.asyncio
async def test_input_block_keeps_goals_and_rejects_identical_retry(tmp_path, monkeypatch):
    settings = Settings(_env_file=None, storage_root=tmp_path, free_generation_telegram_ids=(42,))
    photo = settings.uploads_dir / "wallpapers" / "42" / "portrait.jpg"
    make_photo(photo)
    count = 0

    class Planner:
        def __init__(self, settings):
            pass

        async def plan(self, **kwargs):
            return SimpleNamespace(assignments=(0,) * 5, scenes=("safe scene",) * 5,
                                   ai_cost_usd=Decimal("0.01"))

    class Renderer:
        def __init__(self, **kwargs):
            pass

        async def generate_goal_story(self, **kwargs):
            nonlocal count
            count += 1
            raise ImageSafetyError(6, "input", categories=("sexual",), request_id="req_example")

    monkeypatch.setattr(wallpaper, "GoalScenePlanner", Planner)
    monkeypatch.setattr(wallpaper, "ReplicateVisionBoardRenderer", Renderer)
    monkeypatch.setattr(wallpaper, "PaymentService", lambda _settings: SimpleNamespace(portmone_ready=False))
    state = FakeState(lang="ru", goals=GOALS, style="dark")
    message = fake_message()
    await wallpaper.generate_wallpapers(message, state, settings, None)
    assert state.state == WallpaperStates.waiting_for_goals
    assert state.data["goals"] == GOALS and state.data["blocked_input"] is True
    assert photo.exists()
    assert count == 1
    keyboard = message.answer.await_args.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][0].callback_data == "gift_safety_one_photo"
    assert "сохранены" in message.answer.await_args.args[0]

    await wallpaper.collect_goals(SimpleNamespace(text="\n".join(GOALS), from_user=message.from_user,
                                  answer=message.answer), state, settings, None)
    assert count == 1
    assert state.state == WallpaperStates.waiting_for_goals


@pytest.mark.asyncio
async def test_input_block_can_request_one_new_photo_without_retyping_goals(tmp_path):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    folder = settings.uploads_dir / "wallpapers" / "42"
    for n in range(5):
        make_photo(folder / f"photo_{n}.jpg")
    state = FakeState(lang="ru", goals=GOALS, style="light", blocked_input=True,
                      render_job={"id": "old"})
    await state.set_state(WallpaperStates.waiting_for_goals)
    callback = SimpleNamespace(data="gift_safety_one_photo", from_user=SimpleNamespace(id=42),
                               message=SimpleNamespace(answer=AsyncMock()), answer=AsyncMock())
    await wallpaper.recover_blocked_gift(callback, state, settings)
    assert state.state == WallpaperStates.waiting_for_photo
    assert state.data["goals"] == GOALS and state.data["style"] == "light"
    assert state.data["render_job"] is None and state.data["blocked_input"] is False
    assert not wallpaper.upload_paths(settings, 42)
    assert "другое фото" in callback.message.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_resume_keeps_saved_uploads_after_memory_state_was_lost(tmp_path):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    folder = settings.uploads_dir / "wallpapers" / "42"
    for n in range(5):
        make_photo(folder / f"photo_{n}.jpg")
    state = FakeState()
    message = SimpleNamespace(from_user=SimpleNamespace(id=42, language_code="ru"),
                              answer=AsyncMock())
    await wallpaper.resume_saved_photos(message, state, settings)
    assert state.state == WallpaperStates.waiting_for_product
    assert state.data["lang"] == "ru"
    assert len(wallpaper.upload_paths(settings, 42)) == 5
    assert "Сохранено 5 фото" in message.answer.await_args.args[0]


def test_photo_upload_status_is_compact_and_localized():
    from app.bot.handlers.wallpaper import photo_upload_status

    assert "Фото · 2/7" in photo_upload_status("ru", 2)
    assert "Добавьте ещё фото" in photo_upload_status("ru", 2)
    assert "Далее" in photo_upload_status("ru", 7)
    assert "Photos · 3/7" in photo_upload_status("en", 3)
    assert "▰▱▱▱  Крок 1/4" in photo_upload_status("uk", 1)


@pytest.mark.asyncio
async def test_second_photo_updates_existing_progress_message(tmp_path):
    settings = Settings(_env_file=None, storage_root=tmp_path)
    image = BytesIO()
    Image.new("RGB", (300, 420), "#ad996d").save(image, "JPEG")

    class Bot:
        def __init__(self):
            self.edit_message_text = AsyncMock()

        async def get_file(self, file_id):
            return file_id

        async def download(self, source, destination):
            destination.write(image.getvalue())

    bot = Bot()
    state = FakeState(lang="ru")
    await state.set_state(WallpaperStates.waiting_for_five_photos)

    for index in (1, 2):
        msg = SimpleNamespace(
            message_id=index, photo=[SimpleNamespace(file_id=str(index), file_size=15000)],
            document=None, caption=None,
            from_user=SimpleNamespace(id=42),
            chat=SimpleNamespace(id=42),
            bot=bot,
            answer=AsyncMock(return_value=SimpleNamespace(message_id=900)),
        )
        await wallpaper.collect_five_photos(msg, state, settings, None)
        if index == 1:
            msg.answer.assert_awaited_once()
            assert state.data["gift_upload_status_message_id"] == 900
        else:
            msg.answer.assert_not_awaited()
    bot.edit_message_text.assert_awaited_once()
    assert "Фото · 2/7" in bot.edit_message_text.await_args.kwargs["text"]
