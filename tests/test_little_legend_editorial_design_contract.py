"""Check the actual PDF hierarchy and editorial proof disclosure."""
from io import BytesIO

from PIL import Image
from pypdf import PdfReader

from app.little_legend import illustrated_pdf
from app.little_legend.story_graph import build_graph
from app.little_legend.story_writer import ChapterDraft, StoryManuscript


def _proof():
    graph = build_graph(["Звёздный сад"])
    scene = graph.nodes[0].id
    picture = BytesIO()
    Image.new("RGB",(700,700),"#eddcaa").save(picture,"PNG")
    return PdfReader(BytesIO(illustrated_pdf.render_illustrated_proof(
        title="Звёздный сад",dedication="Для Марты",graph=graph,
        manuscript=StoryManuscript(hero_name="Марта",parent_approved=True,chapters=[
            ChapterDraft(scene_id=scene,text="Марта увидела свет.",approved=True)
        ]),illustrations={scene:picture.getvalue()},approved_scene_ids={scene},
        edition="editorial_proof",palette="forest",
    )))


def test_editorial_layout_retains_proof_disclosure() -> None:
    reader=_proof()
    text="\n".join(page.extract_text() for page in reader.pages)
    assert "EDITORIAL PROOF" in text
    assert "НЕ ДЛЯ ТИПОГРАФИИ" in text


def test_editorial_layout_has_typographic_hierarchy() -> None:
    reader=_proof()
    def size(page,needle):
        runs=[]
        page.extract_text(visitor_text=lambda text,cm,tm,font,size: runs.append((text,size)))
        return max(fontsize for text,fontsize in runs if needle in text)
    assert size(reader.pages[0],"Звёздный сад") >= 22
    assert size(reader.pages[0],"Звёздный сад") > size(reader.pages[2],"Сцена 1")
    assert size(reader.pages[2],"Сцена 1") > size(reader.pages[2],"Марта увидела свет.") >= 10
