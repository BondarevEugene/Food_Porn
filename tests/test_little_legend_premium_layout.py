"""Premium Little Legend digital book: palette and delivery contract."""
from io import BytesIO

import pytest
from PIL import Image as PILImage
from pypdf import PdfReader

from app.little_legend.digital_delivery_gate import validate_paid_digital_pdf
from app.little_legend.illustrated_pdf import (
    EDITION_PALETTES,
    PALETTE_GROUPS,
    render_illustrated_proof,
)
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript


@pytest.mark.parametrize("palette", sorted(EDITION_PALETTES))
def test_premium_palette_preserves_delivery_contract(palette: str) -> None:
    graph = build_graph(["Звёздный сад"])
    manuscript = StoryManuscript(
        hero_name="Марта", parent_approved=True,
        chapters=[ChapterDraft(
            scene_id="scene_1", text="Марта увидела звёздный сад.",
            approved=True,
        )],
    )
    image = BytesIO()
    PILImage.new("RGB", (700, 700), "white").save(image, format="PNG")
    pdf = render_illustrated_proof(
        title="Марта и сад", dedication="Для Марты",
        graph=graph, manuscript=manuscript,
        illustrations={"scene_1": image.getvalue()},
        approved_scene_ids={"scene_1"},
        edition="digital", palette=palette,
    )
    validate_paid_digital_pdf(pdf, expected_scenes=1)
    text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)
    assert "Сцена 1" in text
    assert "Марта увидела звёздный сад." in text
    assert "EDITORIAL PROOF" not in text


def test_unknown_palette_is_rejected_before_rendering() -> None:
    with pytest.raises(ValueError, match="palette"):
        render_illustrated_proof(
            title="Test", dedication="", graph=build_graph(["Scene"]),
            manuscript=StoryManuscript(hero_name="Hero", chapters=[]),
            illustrations={}, approved_scene_ids=set(),
            edition="digital", palette="not-a-palette",
        )


def test_collection_has_fifteen_unique_accessible_color_sets() -> None:
    assert len(EDITION_PALETTES) == 15
    assert len(set(EDITION_PALETTES.values())) == 15
    for colors in EDITION_PALETTES.values():
        assert len(colors) == 5
        assert all(len(color) == 7 and color.startswith("#") for color in colors)


def test_palette_groups_are_exactly_five_each() -> None:
    assert set(PALETTE_GROUPS) == {"light", "vivid", "dark"}
    assert all(len(group) == 5 for group in PALETTE_GROUPS.values())
    assert {name for group in PALETTE_GROUPS.values() for name in group} == set(
        EDITION_PALETTES
    )
    for name in PALETTE_GROUPS["dark"]:
        background = EDITION_PALETTES[name][0]
        assert max(int(background[index:index + 2], 16) for index in (1, 3, 5)) < 90


@pytest.mark.parametrize("palette", ["forest", "midnight", "sunflower", "champagne"])
def test_maximum_cover_text_stays_entirely_on_cover_and_dedication_remains_readable(palette):
    graph = build_graph(["Сад"])
    title = ("Тайна волшебного замка у далёких звёзд " * 5).strip()[:180]
    hero = ("Марта " + "Александровна " * 7).strip()[:100]
    manuscript = StoryManuscript(hero_name=hero,parent_approved=True,chapters=[
        ChapterDraft(scene_id=graph.nodes[0].id,text="Марта нашла ключ от сада.",approved=True)
    ])
    image=BytesIO()
    PILImage.new("RGB",(900,1200),"#e0bf8e").save(image,"PNG")
    pdf=render_illustrated_proof(title=title,dedication="Только для тебя",
        graph=graph,manuscript=manuscript,illustrations={graph.nodes[0].id:image.getvalue()},
        approved_scene_ids={graph.nodes[0].id},edition="digital",palette=palette)
    reader=PdfReader(BytesIO(pdf))
    assert len(reader.pages)==3
    first=" ".join(reader.pages[0].extract_text().split())
    assert title in first and hero in first
    assert "Посвящение" in reader.pages[1].extract_text()
    assert "Только для тебя" in reader.pages[1].extract_text()
    assert "Марта нашла ключ от сада." in reader.pages[2].extract_text()
    validate_paid_digital_pdf(pdf,expected_scenes=1)


def test_short_illustrated_chapter_does_not_strand_final_paragraph_on_empty_page():
    text = ("София подняла глаза от книги. В высоком окне горели маленькие звёзды, "
            "хотя на улице ещё сияло солнце. На столе лежала карта, которой прежде не было. "
            "Сова в зелёной мантии тихонько пододвинула её к девочке.\n\n"
            "— Не торопись, — сказала сова. — Сначала подумай, куда хочешь попасть.\n\n"
            "София провела пальцем по золотой линии. Она поняла, что самое интересное "
            "приключение начинается не с волшебства, а с любопытства.")
    graph=build_graph(["Легенда совы"])
    scene=graph.nodes[0].id
    manuscript=StoryManuscript(hero_name="София",parent_approved=True,chapters=[
        ChapterDraft(scene_id=scene,text=text,approved=True)
    ])
    image=BytesIO()
    PILImage.new("RGB",(1200,675),"#dda877").save(image,"PNG")
    pdf=render_illustrated_proof(title="София и звёздная карта",dedication="Для Софии",
        graph=graph,manuscript=manuscript,illustrations={scene:image.getvalue()},
        approved_scene_ids={scene},edition="digital",palette="forest")
    reader=PdfReader(BytesIO(pdf))
    assert len(reader.pages)==3
    assert "любопытства." in reader.pages[2].extract_text()
    validate_paid_digital_pdf(pdf,expected_scenes=1)
