"""Fail closed for child reference-image transfer from a live worker."""
from __future__ import annotations

import os
import re

PHOTO_EDITS_ZDR_MODELS = frozenset({"gpt-image-2.6-sunburst", "gpt-image-2.6-flare"})
DEFAULT_PHOTO_MODEL = "gpt-image-2.6-sunburst"


def require_verified_openai_photo_project(*, project_id: str, model: str) -> None:
    """Require operator evidence bound to the exact project and edits model.

    This is not a provider attestation. The deployment owner must verify the
    project's actual Zero Data Retention setting before recording the review.
    """
    if (
        not re.fullmatch(r"proj_[A-Za-z0-9]+", project_id)
        or os.getenv("OPENAI_PROJECT_ID") != project_id
        or os.getenv("LL_PHOTO_ZDR_REVIEWED_PROJECT_ID") != project_id
        or model not in PHOTO_EDITS_ZDR_MODELS
        or os.getenv("LL_PHOTO_ZDR_REVIEWED_MODEL") != model
    ):
        raise PermissionError("Verified Zero Data Retention for this image-edit project is required")
