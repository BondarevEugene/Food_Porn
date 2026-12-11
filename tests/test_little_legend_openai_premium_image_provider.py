"""OpenAI premium image adapter sends an actual photo and handles receipts."""
import base64
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from app.little_legend.openai_premium_image_provider import (
    OpenAIPremiumImageProvider,
    OpenAIPremiumImageSettings,
)
from app.little_legend.premium_batch_manifest import PremiumArtRequest
from app.little_legend.premium_private_reference import PrivatePremiumReference
from app.little_legend.premium_visual_contract import BookGenre, build_visual_plan


def _request():
    return PremiumArtRequest(
        moment_id="premium-cover", chapter_index=0,
        reference_id="photo-1", scene_description="Magical forest",
        costume_direction="Green cloak", background_direction="Ancient trees",
        expected_revision=1, estimated_micro_usd=50000,
    )


def _plan():
    return build_visual_plan(
        genre=BookGenre.FAIRY_TALE,
        reference_ids=["photo-1", "photo-2"],
        chapter_moments=[("Forest", "Castle")],
    )


@pytest.fixture
def reviewed_project(monkeypatch):
    project_id = "proj_SyntheticOnly"
    monkeypatch.setenv("OPENAI_PROJECT_ID", project_id)
    monkeypatch.setenv("LL_PHOTO_ZDR_REVIEWED_PROJECT_ID", project_id)
    monkeypatch.setenv("LL_PHOTO_ZDR_REVIEWED_MODEL", "gpt-image-2.6-sunburst")
    return project_id


def _synthetic_portrait() -> bytes:
    image = Image.new("RGB", (120, 160), "#9bcadc")
    draw = ImageDraw.Draw(image)
    draw.ellipse((30, 20, 90, 90), fill="#e8b185")
    draw.ellipse((42, 49, 48, 55), fill="#191919")
    draw.ellipse((70, 49, 76, 55), fill="#191919")
    draw.rectangle((40, 91, 80, 139), fill="#215c48")
    output = BytesIO()
    image.save(output, format="JPEG")
    return output.getvalue()


@pytest.mark.asyncio
async def test_provider_uses_photo_in_multipart_request(monkeypatch, reviewed_project):
    from app.little_legend import openai_premium_image_provider as module

    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "data": [{
                    "b64_json": base64.b64encode(b"image-result").decode(),
                }],
            }

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, *, headers, data, files):
            calls.append((url, headers, data, files))
            return Response()

    monkeypatch.setattr(module.httpx, "AsyncClient", Client)
    provider = OpenAIPremiumImageProvider(
        OpenAIPremiumImageSettings(api_key="test-key", project_id=reviewed_project),
    )
    result = await provider.generate_premium_image(
        request=_request(), plan=_plan(),
        reference=PrivatePremiumReference(
            reference_id="photo-1", image_jpeg=_synthetic_portrait(),
        ),
    )
    assert result.image == b"image-result"
    assert calls[0][0].endswith("/images/edits")
    assert calls[0][3]["image"][1].startswith(bytes((255, 216, 255)))
    assert "Magical forest" in calls[0][2]["prompt"]
    assert calls[0][1]["OpenAI-Project"] == reviewed_project
    assert calls[0][2]["model"] == "gpt-image-2.6-sunburst"
    assert calls[0][2]["size"] == "1024x1536"
    assert calls[0][2]["quality"] == "high"


@pytest.mark.asyncio
async def test_provider_blocks_wrong_photo_without_http(reviewed_project):
    provider = OpenAIPremiumImageProvider(
        OpenAIPremiumImageSettings(api_key="test-key", project_id=reviewed_project),
    )
    with pytest.raises(PermissionError):
        await provider.generate_premium_image(
            request=_request(), plan=_plan(),
            reference=PrivatePremiumReference(
                reference_id="wrong", image_jpeg=bytes((255, 216, 255)),
            ),
        )



@pytest.mark.asyncio
@pytest.mark.parametrize("expected_model,expected_project", [
    ("gpt-image-2.6-sunburst", "proj_Different"),
    ("gpt-image-2", "proj_SyntheticOnly"),
])
async def test_unverified_or_ineligible_project_never_opens_http(
    monkeypatch, reviewed_project, expected_model, expected_project,
):
    from unittest.mock import MagicMock

    from app.little_legend import openai_premium_image_provider as module

    mock = MagicMock(side_effect=AssertionError("No network may be opened"))
    monkeypatch.setattr(module.httpx, "AsyncClient", mock)
    monkeypatch.setenv("LL_PHOTO_ZDR_REVIEWED_PROJECT_ID", expected_project)
    monkeypatch.setenv("LL_PHOTO_ZDR_REVIEWED_MODEL", expected_model)
    provider = OpenAIPremiumImageProvider(OpenAIPremiumImageSettings(
        api_key="test-key", project_id=reviewed_project, model=expected_model,
    ))
    with pytest.raises(PermissionError, match="Zero Data Retention"):
        await provider.generate_premium_image(
            request=_request(), plan=_plan(),
            reference=PrivatePremiumReference(
                reference_id="photo-1", image_jpeg=_synthetic_portrait(),
            ),
        )
    mock.assert_not_called()
