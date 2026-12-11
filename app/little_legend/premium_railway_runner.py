"""Opt-in Railway entrypoint for premium child-photo illustration production.

Run only in a dedicated Railway worker service after privacy disclosure,
private R2, pricing and parental consent have been configured.
"""
from __future__ import annotations

import argparse
import asyncio
import os
from functools import partial

from app.little_legend.art_storage_config import configured_generated_art_store
from app.little_legend.generated_art_store import GeneratedArtS3Settings
from app.little_legend.neon_photo_vault import NeonVaultMetadataRepository
from app.little_legend.neon_premium_photo_consent import (
    NeonPremiumPhotoConsentRepository,
)
from app.little_legend.openai_premium_image_provider import (
    OpenAIPremiumImageProvider,
    OpenAIPremiumImageSettings,
)
from app.little_legend.photo_provider_policy import (
    DEFAULT_PHOTO_MODEL,
    require_verified_openai_photo_project,
)
from app.little_legend.premium_dispatch_store import claim_next_premium_illustration_job
from app.little_legend.premium_photo_consent import configured_premium_photo_disclosure
from app.little_legend.premium_worker_runtime import (
    PremiumWorkerDependencies,
    run_premium_worker_once,
)
from app.little_legend.private_photo_vault import (
    AuthorizedPrivatePhotoVault,
    S3PrivatePhotoStore,
)
from app.little_legend.writer_queue import JobPolicy


def configured_premium_worker() -> PremiumWorkerDependencies:
    """Validate all mandatory configuration before opening any job lease."""
    if os.environ.get("LL_PREMIUM_WORKER_ENABLED") != "true":
        raise RuntimeError("Premium worker is disabled")
    disclosure = configured_premium_photo_disclosure()
    if not disclosure.ready:
        raise RuntimeError("Final photo AI disclosure must be configured")
    if os.environ.get("LL_PREMIUM_PRICING_APPROVED") != "true":
        raise RuntimeError("Premium pricing has not been approved")
    project_id = os.getenv("OPENAI_PROJECT_ID", "")
    model = os.getenv("LL_PREMIUM_IMAGE_MODEL", DEFAULT_PHOTO_MODEL)
    if disclosure.provider.strip().casefold() != "openai":
        raise PermissionError("Photo disclosure must match the OpenAI adapter")
    require_verified_openai_photo_project(project_id=project_id, model=model)
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("OpenAI provider key is not configured")
    names = (
        "LITTLE_LEGEND_S3_ENDPOINT_URL",
        "LITTLE_LEGEND_S3_BUCKET",
        "LITTLE_LEGEND_S3_REGION",
        "LITTLE_LEGEND_S3_ACCESS_KEY_ID",
        "LITTLE_LEGEND_S3_SECRET_ACCESS_KEY",
    )
    values = [os.environ.get(name, "").strip() for name in names]
    settings = GeneratedArtS3Settings(*values)
    vault = AuthorizedPrivatePhotoVault(
        metadata=NeonVaultMetadataRepository(),
        objects=S3PrivatePhotoStore(settings),
    )
    policy = JobPolicy(
        max_attempts=1, lease_seconds=600,
        max_estimated_cost_usd=float(
            os.environ.get("LL_PREMIUM_MAX_JOB_COST_USD", "2.00")
        ),
    )
    return PremiumWorkerDependencies(
        provider=OpenAIPremiumImageProvider(OpenAIPremiumImageSettings(
            api_key=key, project_id=project_id, model=model,
        )),
        store=configured_generated_art_store(),
        references=vault,
        reference_reader=vault,
        policy=policy,
        provider_configured=True,
        private_storage_configured=True,
        price_configured=True,
        photo_consents=NeonPremiumPhotoConsentRepository(),
    )


async def execute_cover(*, owner_id: int, story_id: int) -> bool:
    dependencies = configured_premium_worker()
    return await run_premium_worker_once(
        dependencies=dependencies,
        claim=partial(claim_next_premium_illustration_job, cover_scope=(owner_id, story_id)),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="One private reference-photo cover")
    parser.add_argument("--owner-id", type=int)
    parser.add_argument("--story-id", type=int)
    parser.add_argument("--execute-cover", action="store_true")
    args = parser.parse_args(argv)
    if not args.execute_cover:
        print("Little Legend photo cover: dry-run; no photo read or provider request")
        return 0
    if not args.owner_id or args.owner_id < 1 or not args.story_id or args.story_id < 1:
        parser.error("--execute-cover requires positive --owner-id and --story-id")
    try:
        complete = asyncio.run(execute_cover(owner_id=args.owner_id, story_id=args.story_id))
    except Exception as exc:
        # Never log responses, credentials, paths or identity data.
        print(f"Little Legend photo cover: stopped ({type(exc).__name__})")
        return 1
    print("Little Legend photo cover: saved for review" if complete else "Little Legend photo cover: idle")
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
