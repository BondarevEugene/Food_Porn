"""Shared definition of the pilot-only customer route."""
import os


def linear_pilot(story_id: int) -> bool:
    # Preserve the operator-configured preview/PDF workflow for the sample book.
    return os.getenv("APP_ENV") == "pilot" and os.getenv("LL_PILOT_COVER_STORY_ID") != str(story_id)
