from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User
from PIL import Image
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.handlers import menu as flow
from app.config import Settings
from app.database.models import Base, Customer, ItemCategory, Language, MenuStatus
from app.database.repositories import MenuRepository
from app.render.booklet import BookletRenderer, menu_render_snapshot
from app.services.kids_menu import COMIC_WORLD_KEYS, THEMES, clean_display_name, theme_art


def callback(user, data=None, chat_type="private"):
    return CallbackQuery(
        id="t", from_user=User(id=user, is_bot=False, first_name="Parent"), data=data,
        chat_instance="t", message=Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=user, type=chat_type)),
    )


@pytest.mark.asyncio
async def test_kids_flow_names_the_menu_and_never_requests_or_stores_photos(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'kids.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    uid = 51
    async with factory() as session:
        session.add(Customer(telegram_user_id=uid, name="Parent", phone="+380000000000",
                             language=Language.RU, country="UA", city="Kyiv"))
        await session.commit()
    edit, answer, ack = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit)
    monkeypatch.setattr(Message, "answer", answer)
    monkeypatch.setattr(CallbackQuery, "answer", ack)
    state = SimpleNamespace(clear=AsyncMock(), set_state=AsyncMock(), update_data=AsyncMock(), get_data=AsyncMock())
    disabled = Settings(_env_file=None, menu_kids_enabled=False)
    enabled = Settings(_env_file=None, menu_kids_enabled=True)
    await flow.begin_kids_menu(callback(uid, "kids_new:kids_mage"), state, factory, disabled)
    assert ack.await_args.kwargs["show_alert"]
    await flow.begin_kids_menu(callback(uid, "kids_new:themes", "group"), state, factory, enabled)
    assert ack.await_args.kwargs["show_alert"]
    await flow.begin_kids_menu(callback(uid, "kids_new:themes"), state, factory, enabled)
    assert len(edit.await_args.kwargs["reply_markup"].inline_keyboard) == len(THEMES) + 1
    await flow.begin_kids_menu(callback(uid, "kids_new:kids_mage"), state, factory, enabled)
    mid = state.update_data.await_args.kwargs["menu_id"]
    assert "Фото не нужно" in edit.await_args.args[0]
    state.get_data.return_value = {"menu_id": mid, "ui_lang": "ru"}
    name = Message(message_id=2, date=datetime.now(UTC), chat=Chat(id=uid, type="private"),
                   from_user=User(id=uid, is_bot=False, first_name="Parent"), text="Мика")
    await flow.receive_kids_name(name, state, factory)
    assert "Мика" in answer.await_args.args[0]
    await flow.prompt_photo(callback(uid), flow.MenuAction(action="req_cover", menu_id=mid), state, factory)
    assert "отключена" in ack.await_args.args[0]
    async with factory() as session:
        repo = MenuRepository(session)
        menu = await repo.get(mid)
        assert menu.kids_display_name == "Мика" and menu.visual_style == "kids_mage"
        with pytest.raises(ValueError, match="do not accept"):
            await repo.set_photos(mid, cover="not-allowed.jpg")
        with pytest.raises(ValueError, match="Invalid visual"):
            await repo.set_premium_preferences(mid, visual_style="dark")
        await repo.add_item(menu_id=mid, category=ItemCategory.MAIN, position=1, title="Вафли")
        await repo.set_premium_preferences(mid, output_format="mobile")
    await flow.review_or_choose_format(callback(uid), flow.MenuAction(action="review_order", menu_id=mid), factory)
    review = answer.await_args.args[0]
    assert "Школа магии" in review and "Фото не загружаются" in review and "Мика" in review
    confirm = flow.MenuAction.unpack(answer.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data)
    pipeline = SimpleNamespace(settings=enabled, submit=AsyncMock())
    await flow.confirm_generation(callback(uid), confirm, state, factory, pipeline)
    pipeline.submit.assert_awaited_once_with(mid, uid, pending_only=True)
    async with factory() as session:
        result = await MenuRepository(session).get(mid)
        assert result.status == MenuStatus.QUEUED
        assert not result.cover_photo_path and not result.spread_photo_path and not result.portrait_ai_consent
    await engine.dispose()


@pytest.mark.parametrize("theme", THEMES)
def test_all_themes_have_original_art(theme):
    with Image.open(theme_art(theme)) as image:
        assert image.width >= 750 and image.height >= 300
        image.verify()


@pytest.mark.parametrize("theme,fmt,count,aspect", [
    ("kids_space", "a3", 2, 426 / 303),
    ("kids_lab", "a4", 3, 210 / 297),
    ("kids_mage", "mobile", 3, 9 / 16),
])
def test_renders_only_selected_pdf_without_portraits(tmp_path, theme, fmt, count, aspect):
    path = tmp_path / "food.jpg"
    Image.new("RGB", (950, 760), (190, 120, 80)).save(path)
    items = [
        SimpleNamespace(id=i, title="Яблочный сок" if i == 5 else f"Блюдо {i}", meal_slot=None, position=i, image_path=str(path),
                        category=ItemCategory.DRINK if i == 5 else ItemCategory.MAIN)
        for i in range(1, 6)
    ]
    menu = SimpleNamespace(
        id=44, meal_period="full_day", visual_style=theme, output_format=fmt,
        cover_photo_path=None, spread_photo_path=None, kids_display_name="Мика",
        items=items, customer=SimpleNamespace(language="ru", name="Parent"),
    )
    snapshot = menu_render_snapshot(menu)
    files = BookletRenderer(tmp_path).render(snapshot)
    pdf = PdfReader(files.print_pdf)
    assert len(pdf.pages) == count
    assert list(files.print_pdf.parent.glob("*.pdf")) == [files.print_pdf]
    for page in pdf.pages:
        assert float(page.mediabox.width) / float(page.mediabox.height) == pytest.approx(aspect, abs=.001)
    assert files.inside_preview.is_file() and files.outside_preview.is_file()


def test_name_does_not_accept_urls_phone_or_markup():
    assert clean_display_name("  Анна-Марія ") == "Анна-Марія"
    for invalid in ("https://example.org", "+380123456789", "Dima<test>", "x" * 31, " "):
        with pytest.raises(ValueError):
            clean_display_name(invalid)


@pytest.mark.asyncio
async def test_worker_preflight_does_not_restore_detect_or_transmit_kids_portraits(monkeypatch):
    from app.workers import menu_pipeline

    restore = AsyncMock()
    monkeypatch.setattr(menu_pipeline, "restore_missing_menu_photos", restore)
    worker = SimpleNamespace(settings=Settings(_env_file=None, use_mock_images=False))
    menu = SimpleNamespace(visual_style="kids_mage")
    assert await menu_pipeline.MenuPipeline._prepare_menu_inputs(worker, menu, object()) == "kids_mage"
    restore.assert_not_awaited()
    menu.cover_telegram_file_id = "unexpected"
    with pytest.raises(ValueError, match="do not accept personal photos"):
        await menu_pipeline.MenuPipeline._prepare_menu_inputs(worker, menu, object())
    restore.assert_not_awaited()


@pytest.mark.parametrize("lang", ["uk", "ru", "en"])
def test_child_example_has_six_safe_items(lang):
    from app.services.kids_menu import kids_input_example, validate_kids_item
    from app.services.menu_wizard import parse_menu_plan

    text = kids_input_example(lang).split("<pre>")[1].split("</pre>")[0]
    entries = parse_menu_plan(text, language=lang)
    assert len(entries) == 6
    for entry in entries:
        validate_kids_item(entry.title, entry.category)


@pytest.mark.parametrize("title", ["Кава", "Кофе", "Red wine", "Червоне вино",
                                  "Пиво", "Енергетик", "espresso", "чай", "водка"])
@pytest.mark.parametrize("category", [ItemCategory.MAIN, ItemCategory.DRINK])
def test_child_filter_is_not_bypassed_by_category(title, category):
    from app.services.kids_menu import KidsMenuContentError, validate_kids_item

    with pytest.raises(KidsMenuContentError):
        validate_kids_item(title, category)


@pytest.mark.asyncio
async def test_unsafe_child_replacement_keeps_original_dishes(tmp_path):
    from app.services.kids_menu import KidsMenuContentError

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'policy.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        customer = Customer(telegram_user_id=88, name="Parent", phone="+380000000000",
                            language=Language.RU, country="UA", city="Kyiv")
        session.add(customer)
        await session.commit()
        repo = MenuRepository(session)
        child = await repo.create(customer, meal_period="full_day", visual_style="kids_race")
        child_id = child.id
        await repo.add_item(menu_id=child_id, category=ItemCategory.MAIN, position=1, title="Омлет")
        with pytest.raises(KidsMenuContentError):
            await repo.replace_menu_plan(menu_id=child_id, entries=[("dinner", "Вино", ItemCategory.MAIN)])
        with pytest.raises(KidsMenuContentError):
            await repo.replace_category_items(menu_id=child_id, category=ItemCategory.DRINK, titles=["Кофе"])
        assert [i.title for i in (await repo.get(child_id, full=True)).items] == ["Омлет"]
        adult = await repo.create(customer)
        await repo.add_item(menu_id=adult.id, category=ItemCategory.DRINK, position=1, title="Вино")
    await engine.dispose()


def test_six_dishes_fit_one_a3_page(tmp_path):
    path = tmp_path / "food.jpg"
    Image.new("RGB", (600, 600), (210, 150, 70)).save(path)
    menu = SimpleNamespace(
        id=99, meal_period="full_day", visual_style="kids_race", output_format="a3",
        cover_photo_path=None, spread_photo_path=None, kids_display_name="Мика",
        items=[SimpleNamespace(id=i, title=t, category=cat, position=i, image_path=str(path),
                              meal_slot=None) for i, (t, cat) in enumerate([
            ("Омлет", ItemCategory.MAIN), ("Борщ", ItemCategory.SOUP),
            ("Картофель", ItemCategory.MAIN), ("Котлеты", ItemCategory.MAIN),
            ("Какао", ItemCategory.DRINK), ("Яблочный сок", ItemCategory.DRINK),
        ], 1)], customer=SimpleNamespace(language="ru", name="Parent"),
    )
    pdf = BookletRenderer(tmp_path).render(menu_render_snapshot(menu)).print_pdf
    assert len(PdfReader(pdf).pages) == 2


def test_child_recipe_guard_catches_explicit_alcohol_in_cached_details():
    from app.services.kids_menu import kids_recipe_allowed

    assert kids_recipe_allowed({"ingredients": ["Курица", "Картофель", "Вода"], "recipe": "Тушить до готовности"})
    assert not kids_recipe_allowed({"ingredients": ["100 мл красного вина"], "recipe": "Тушить"})
    assert not kids_recipe_allowed({"ingredients": ["Красное вино"], "recipe": "Тушить"})
    assert not kids_recipe_allowed({"ingredients": ["Milk"], "substitutions": ["Coffee"]})


def test_six_a3_food_images_are_prominent(tmp_path, monkeypatch):
    from app.render import kids_menu as renderer

    image = tmp_path / "food.jpg"
    Image.new("RGB", (500, 500), "orange").save(image)
    items = [SimpleNamespace(id=i, title=f"Блюдо {i}", category=ItemCategory.MAIN,
                            position=i, image_path=image) for i in range(6)]
    boxes = []
    monkeypatch.setattr(renderer, "_food_scene", lambda page, source, box: boxes.append(box))
    menu = SimpleNamespace(customer=SimpleNamespace(language="ru"), kids_display_name="Мика")
    with Image.open(theme_art("kids_race")) as art:
        with renderer._page(menu, (1600, 1132), items, art.convert("RGB"), "kids_race", 1, 1):
            pass
    assert len(boxes) == 6
    assert min(min(x1-x0, y1-y0) for x0,y0,x1,y1 in boxes) >= 1600 * .11
    assert max(min(x1-x0, y1-y0) for x0,y0,x1,y1 in boxes) >= 1600 * .17


def test_food_subject_is_not_cropped_into_a_disc():
    from PIL import ImageDraw

    from app.render.kids_menu import _food_scene, _subject_mask

    src = Image.new("RGB", (240, 200), "#d4d0c8")
    draw = ImageDraw.Draw(src)
    # Deliberately non-circular food/plate silhouette including a projecting handle.
    draw.rounded_rectangle((38, 38, 194, 164), radius=14, fill="#613720")
    draw.rectangle((190, 84, 222, 108), fill="#613720")
    mask = _subject_mask(src)
    assert mask is not None
    assert mask.getpixel((15, 15)) < 10
    assert mask.getpixel((207, 96)) > 230
    page = Image.new("RGB", (300, 250), "#16365a")
    _food_scene(page, src, (30, 25, 270, 225))
    assert page.getpixel((35, 30)) == (22, 54, 90)
    assert page.getpixel((237, 121)) != (22, 54, 90)


def test_kids_food_generation_adopts_world_not_neutral_background():
    from app.services.prompt_builder import PromptBuilder

    item = SimpleNamespace(title="Омлет")
    prompts = {theme: PromptBuilder().build_kids(item, theme=theme) for theme in THEMES}
    assert len(set(prompts.values())) == len(THEMES)
    assert "pit-garage" in prompts["kids_race"]
    assert all("entire serving visible" in p and "not a sticker" in p for p in prompts.values())


@pytest.mark.parametrize("size", [(1080, 1920), (1600, 1132)])
def test_kids_header_reserves_right_side_for_hero(tmp_path, monkeypatch, size):
    from app.render import kids_menu as renderer

    image = tmp_path / "food.png"
    Image.new("RGB", (300, 200), "orange").save(image)
    menu = SimpleNamespace(customer=SimpleNamespace(language="ru"), kids_display_name="Микита")
    item = SimpleNamespace(id=1, title="Омлет", category=ItemCategory.MAIN, position=1, image_path=image)
    boxes = []
    monkeypatch.setattr(renderer, "_center", lambda draw, text, box, *args, **kwargs: boxes.append(box))
    for theme in THEMES:
        boxes.clear()
        with Image.open(theme_art(theme)) as art:
            with renderer._page(menu, size, [item], art.convert("RGB"), theme, 1, 1):
                pass
        assert len(boxes) >= 2
        assert max(b[2] for b in boxes[:2]) <= size[0] * .63


@pytest.mark.parametrize("lang", ["ru", "uk", "en"])
def test_personal_title_mission_and_credit_are_separate_and_never_truncated(tmp_path, monkeypatch, lang):
    from app.render import kids_menu as renderer

    image=tmp_path/"food.png"
    Image.new("RGB",(400,300),"orange").save(image)
    item=SimpleNamespace(id=1,title="Омлет",category=ItemCategory.MAIN,position=1,image_path=image)
    name="Анна-Марія" if lang!="en" else "Alexandra"
    menu=SimpleNamespace(customer=SimpleNamespace(language=lang),kids_display_name=name)
    calls=[]
    monkeypatch.setattr(renderer,"_center",lambda draw,text,box,size,color,**kwargs: calls.append((text,box,size,kwargs)))
    assert set(renderer.WORLD_TYPE)==set(THEMES)
    for theme in THEMES:
        calls.clear()
        with Image.open(theme_art(theme)) as art:
            renderer._page(menu,(1080,1920),[item],art.convert("RGB"),theme,1,1).close()
        assert calls[1][0]==name and calls[1][2]>calls[0][2]
        assert calls[1][3]["complete"] and calls[1][3]["family"] == renderer.WORLD_TYPE[theme][0]
        assert calls[-2][0].startswith(name+",") and calls[-2][3]["complete"]
        assert "OLGA VOLOSHENKO" in calls[-1][0] and calls[-1][3]["complete"]
        assert calls[-2][1][3] < calls[-1][1][1]
    menu.kids_display_name=None
    calls.clear()
    with Image.open(theme_art("kids_race")) as art:
        renderer._page(menu,(1600,1132),[item],art.convert("RGB"),"kids_race",1,1).close()
    assert name not in calls[1][0] and calls[1][0]


@pytest.mark.parametrize("theme", THEMES)
def test_world_specific_scene_and_bonus(theme):
    from app.render.kids_comic import COMIC_THEMES
    from app.render.kids_game import GAME_COPY
    from app.render.kids_menu import WORLD_STAGE, _scene_layout, stage_art
    assert (theme in GAME_COPY or theme in COMIC_THEMES) and theme in WORLD_STAGE
    with Image.open(stage_art(theme)) as sprite:
        assert sprite.mode == "RGBA" and sprite.getchannel("A").getextrema()[0] == 0
        assert sprite.width >= 500
    for size,count in [(size,count) for size in ((1600,1132),(1080,1920)) for count in range(1,7)]:
        boxes=_scene_layout(size,count,theme)
        assert len(boxes)==count
        for i,(x0,y0,x1,y1) in enumerate(boxes):
            assert 0<=x0<x1<=size[0] and 0<=y0<y1<=size[1]*.9
            assert all(x1<=a or b<=y0 or c<=x0 or y1<=d
                       for a,d,c,b in boxes[:i])
        if count>2:
            assert len({y0 for _,y0,_,_ in boxes})>2



def test_garage_food_and_drawer_names_fit_actual_fixtures():
    from app.render.kids_menu import _fixture_boxes

    for count in range(1,7):
        boxes = [box for pair in _fixture_boxes((4961,3508),count) for box in pair]
        assert len(boxes)==count*2
        for i,(x0,y0,x1,y1) in enumerate(boxes):
            assert 0<=x0<x1<=4961 and 0<=y0<y1<3508*.9
            assert all(x1<=a or b<=y0 or c<=x0 or y1<=d
                       for a,d,c,b in boxes[:i])


@pytest.mark.parametrize("theme", THEMES)
def test_world_quest_code_and_pattern_are_solvable(theme):
    from app.render.kids_comic import COMIC_THEMES
    from app.render.kids_game import quest_data
    if theme in COMIC_THEMES:
        pytest.skip("Comic worlds use nine illustrated story frames instead")
    key,coded,seq,choices,answer=quest_data(theme,42)
    assert len(key)==4 and len(set(key.values()))==4
    assert len(coded)==4 and all(symbol in key for symbol in coded)
    assert seq[:3]==seq[4:7] and answer==seq[3]
    assert len(set(choices))==3 and answer in choices


def test_transparent_food_trims_empty_border_without_square_or_disc_crop():
    from PIL import ImageDraw

    from app.render.kids_menu import _food_scene

    original=Image.new("RGBA",(1024,1024))
    draw=ImageDraw.Draw(original)
    draw.rounded_rectangle((220,270,790,760),radius=70,fill="#d98b35")
    draw.rectangle((760,440,900,550),fill="#d98b35")
    page=Image.new("RGB",(400,300),"#16283c")
    _food_scene(page,original,(20,20,380,270))
    assert page.getpixel((21,21))==(22,40,60)
    # A wide natural silhouette with a projecting handle survived.
    assert page.getpixel((340,138))!=(22,40,60)


@pytest.mark.parametrize("theme", COMIC_WORLD_KEYS)
@pytest.mark.parametrize("lang",["ru","uk","en"])
def test_nine_personalized_comic_frames(theme,lang):
    from app.render.kids_comic import comic_captions, comic_frames, comic_page

    name="Оля" if lang!="en" else "Olya"
    title,lines=comic_captions(theme,lang,name)
    assert title and len(lines)==9 and all(name in lines[i] for i in (0,4,8))
    frames=comic_frames(theme)
    assert len(frames)==9 and all(f.width>=300 and f.height>=250 for f in frames)
    menu=SimpleNamespace(customer=SimpleNamespace(language=lang),kids_display_name=name)
    comic_page(menu,(1600,1132),theme).close()
    for i in range(3):
        with comic_page(menu,(1080,1920),theme,i,3) as page:
            assert page.size==(1080,1920)


@pytest.mark.parametrize("theme", COMIC_WORLD_KEYS)
def test_mobile_comic_has_nine_frames_over_three_bonus_pages(tmp_path,theme):
    from app.render.kids_menu import render_kids_pdf

    path=tmp_path/"dish.png"
    Image.new("RGB",(512,512),"#ffa055").save(path)
    menu=SimpleNamespace(id=13,output_format="mobile",customer=SimpleNamespace(language="ru"),
        kids_display_name="Оля",items=[SimpleNamespace(id=1,title="Омлет",category=ItemCategory.MAIN,position=1,image_path=path)])
    cover,inside,pdf=render_kids_pdf(menu,tmp_path/"book",theme)
    assert len(PdfReader(pdf).pages)==4 and cover.exists() and inside.exists()


def test_all_scene_fixtures_leave_food_captions_visible():
    from app.render.kids_scene_layout import FIXTURES, landscape_fixtures

    for theme in FIXTURES:
        for count in range(1,7):
            boxes=landscape_fixtures(theme,(1800,1273),count)
            assert len(boxes)==count
            for i,(food,label) in enumerate(boxes):
                for box in (food,label):
                    x0,y0,x1,y1=box
                    assert 0<=x0<x1<=1800 and 0<=y0<y1<1273*.9
                for j,(_,other) in enumerate(boxes):
                    if i==j:
                        continue
                    x0,y0,x1,y1=food
                    a,d,c,b=other
                    assert x1<=a or b<=y0 or c<=x0 or y1<=d


def test_comic_registry_matches_telegram_and_renderer():
    from app.render.kids_comic import COMIC_THEMES
    from app.render.kids_menu import WORLD_STAGE, WORLD_TYPE
    from app.render.kids_scene_layout import FIXTURES
    from app.services.button_icons import KIDS_WORLD_ICONS

    assert set(COMIC_WORLD_KEYS) == set(COMIC_THEMES)
    assert len(COMIC_WORLD_KEYS) == 6
    assert set(THEMES) == set(WORLD_TYPE) == set(WORLD_STAGE) == set(KIDS_WORLD_ICONS)
    assert set(COMIC_WORLD_KEYS) <= set(FIXTURES)
