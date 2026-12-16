import pytest

from app.services.portrait_review import PortraitReview, appearance_prompt


def test_review_keeps_previous_variants():
    review = PortraitReview(included_revisions=1)
    review.record("cover", "c1")
    review.record("spread", "s1")
    review.begin_revision("cover")
    review.record("cover", "c2")
    review.select("cover", "c1")
    with pytest.raises(ValueError):
        review.begin_revision("spread")
    assert review.approve() == {"cover": "c1", "spread": "s1"}
    assert review.variants["cover"] == ["c1", "c2"]


def test_pending_revision_blocks_approval():
    review = PortraitReview()
    review.record("cover", "c1")
    with pytest.raises(ValueError):
        review.approve()
    review.record("spread", "s1")
    review.begin_revision("spread")
    with pytest.raises(ValueError):
        review.approve()
    with pytest.raises(ValueError):
        review.begin_revision("cover")


def test_appearance_validation():
    assert "evening" in appearance_prompt(makeup="evening")
    with pytest.raises(ValueError):
        appearance_prompt(makeup="invalid")
