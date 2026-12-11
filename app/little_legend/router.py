"""Little Legend: owner-scoped story drafts inside the existing Food_Porn app."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    delete,
    insert,
    select,
    update,
)

from app.database.session import async_session_maker, engine
from app.little_legend.blueprint import (
    BookBlueprint,
    print_preflight,
    quick_blueprint,
    visual_consistency_check,
)
from app.little_legend.book_export import IllustratedBookRequest
from app.little_legend.character_identity import (
    IdentityBible,
    identity_review,
    quick_identity_bible,
)
from app.little_legend.client_sketch import ParentSketch, outline_from_sketch
from app.little_legend.commercial_catalog import BookCatalog, BookEdition, crm_book_catalog
from app.little_legend.consent import (
    PHOTO_NOTICE,
    TERMS,
    ConsentDecision,
    ConsentRecord,
    consent_status,
    record_decision,
    withdraw_photo_consent,
)
from app.little_legend.editorial import audit_story
from app.little_legend.editorial_review import EditorialDecision, editorial_preflight
from app.little_legend.gift_package import (
    BookPackage,
    gift_prices,
    package_checkout_allowed,
    test_gift_checkout_enabled,
)
from app.little_legend.hero_contract import (
    audit_hero_presence,
    contract_from_blueprint,
    hero_writing_brief,
    scene_directives,
)
from app.little_legend.illustrated_pdf import render_illustrated_proof
from app.little_legend.image_ai_consent import (
    ImageAIConsent,
    accept_image_ai_consent,
    configured_image_ai_disclosure,
)
from app.little_legend.manuscript_pdf import render_manuscript_proof
from app.little_legend.manuscript_quality import manuscript_quality_report
from app.little_legend.manuscript_repository import (
    ChapterApproval,
    ChapterEdit,
    approve_chapter,
    edit_chapter,
    mutate_owned_manuscript,
    upsert_generated_chapter,
)
from app.little_legend.narrative_design import StoryDesign, design_guidance
from app.little_legend.order_quotes import (
    BookOrderQuote,
    completed_cover_exists,
    create_order_quote,
    order_quotes,
    owned_digital_quote,
)
from app.little_legend.palette_catalog import PaletteCatalog, book_palette_catalog
from app.little_legend.portfolio_cost_summary import get_portfolio_cost_summary
from app.little_legend.portrait_studio import PortraitPlan, portrait_preflight
from app.little_legend.precheckout import BookPrecheckout, preview_book_precheckout
from app.little_legend.print_renderer import render_print_proof
from app.little_legend.privacy_lifecycle import (
    PrivacyLaunchConfig,
    photo_launch_preflight,
    reset_photo_approvals,
)
from app.little_legend.secure_vault import upload_capability
from app.little_legend.sketch_enqueue import enqueue_sketch_chapters
from app.little_legend.sketch_writer_briefs import (
    SketchWritingSettings,
    compose_sketch_chapter_briefs,
)
from app.little_legend.story_cost_summary import get_story_cost_summary
from app.little_legend.story_graph import StoryGraph, build_graph, graph_report
from app.little_legend.story_modes import StoryEntry, brief_outline, entry_preflight
from app.little_legend.story_writer import (
    ChapterDraft,
    StoryManuscript,
    manuscript_review,
)
from app.little_legend.text_ai_consent import (
    TextAIConsent,
    TextAIConsentDecision,
    text_ai_consent_status,
    withdraw_text_ai_consent,
)
from app.little_legend.text_ai_disclosure import (
    accept_server_disclosure,
    configured_text_ai_disclosure,
)
from app.little_legend.vault_registry import vault_summary
from app.miniapp.auth import current_user

router = APIRouter(prefix="/little-legend", tags=["little-legend"])
metadata = MetaData()
stories = Table(
    "little_legend_stories", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner_id", BigInteger, nullable=False, index=True),
    Column("title", String(180), nullable=False),
    Column("hero", String(100), nullable=False),
    Column("data", Text, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

@router.get("/api/palettes", response_model=PaletteCatalog)
async def read_book_palettes() -> PaletteCatalog:
    """Expose all fifteen safe cover styles for a customer-facing selector."""
    return book_palette_catalog()


@router.get("/api/catalog", response_model=BookCatalog)
async def read_book_catalog() -> BookCatalog:
    """Public price display; never claims payment or print availability."""
    return await crm_book_catalog()


DEFAULT_SCENES = [
    "Знакомство с героем", "Необычное событие", "Первый союзник",
    "Тайное послание", "Первая загадка", "Опасная находка",
    "Неожиданный поворот", "Испытание дружбы", "Разгадка тайны",
    "План спасения", "Главное испытание", "Развязка и новая тайна",
]


class StoryDraft(BaseModel):
    entry: StoryEntry = Field(default_factory=StoryEntry)
    title: str = Field(default="Новая история", min_length=1, max_length=180)
    hero: str = Field(default="Оля", min_length=1, max_length=100)
    genre: str = Field(default="Научная фантастика", max_length=100)
    setup: str = Field(default="", max_length=4000)
    mystery: str = Field(default="", max_length=4000)
    ending: str = Field(default="", max_length=4000)
    habits: str = Field(default="", max_length=2000)
    phrases: str = Field(default="", max_length=2000)
    dedication: str = Field(default="", max_length=1000)
    palette: Literal[
        "lavender", "blush", "sage", "champagne", "sky",
        "sunrise", "ocean", "coral", "sunflower", "emerald",
        "midnight", "royal", "forest", "burgundy", "obsidian",
    ] = "lavender"
    city: str = Field(default="", max_length=100)
    scenes: list[str] = Field(default_factory=lambda: list(DEFAULT_SCENES), min_length=1, max_length=40)
    graph: StoryGraph | None = None
    blueprint: BookBlueprint | None = None
    design: StoryDesign = Field(default_factory=StoryDesign)
    identity_bible: IdentityBible | None = None
    consent: ConsentRecord = Field(default_factory=ConsentRecord)
    portrait_plan: PortraitPlan = Field(default_factory=PortraitPlan)
    manuscript: StoryManuscript | None = None
    parent_sketch: ParentSketch | None = None
    outline_approved: bool = False
    text_ai_consent: TextAIConsent = Field(default_factory=TextAIConsent)
    image_ai_consent: ImageAIConsent = Field(default_factory=ImageAIConsent)
    writer_job_ids: dict[str, str] = Field(default_factory=dict)
    editorial_decision: EditorialDecision = Field(default_factory=EditorialDecision)


async def initialize_schema() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: metadata.create_all(sync, checkfirst=True))
        from app.little_legend.writer_queue_store import queue_metadata

        await conn.run_sync(lambda sync: queue_metadata.create_all(sync, checkfirst=True))
        from app.little_legend.illustration_queue_store import illustration_metadata

        await conn.run_sync(lambda sync: illustration_metadata.create_all(sync, checkfirst=True))
        from app.little_legend.ai_cost_ledger import ledger_metadata

        await conn.run_sync(lambda sync: ledger_metadata.create_all(sync, checkfirst=True))


def _owner(user: Annotated[dict, Depends(current_user)]) -> int:
    return int(user["id"])


@router.post("/api/story-modes/preflight")
async def story_mode_preflight(entry: StoryEntry):
    """Validate mode readiness without starting billable generation."""
    return entry_preflight(entry)


@router.post("/api/story-modes/brief/outline")
async def story_mode_brief_outline(entry: StoryEntry):
    """Build an editable, source-only outline; no AI charges."""
    if entry.brief is None:
        raise HTTPException(422, "Brief mode requires a brief")
    return brief_outline(entry.brief)


@router.get("/api/costs/overview")
async def read_portfolio_costs(owner: Annotated[int, Depends(_owner)]):
    """Private portfolio costs; bounded to the owner's 100 newest stories."""
    return await get_portfolio_cost_summary(owner_id=owner)


@router.get("/api/stories/{story_id}/premium-production")
async def premium_production_progress(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Owner-only premium production status; never expose photo or lease data."""
    from app.little_legend.illustration_queue_store import list_owner_illustration_jobs
    from app.little_legend.premium_production_control import audit_premium_batch

    await _owned_draft(story_id, owner)
    jobs = await list_owner_illustration_jobs(
        story_id=story_id, owner_id=owner,
    )
    premium_jobs = [job for job in jobs if job.premium_manifest_fingerprint]
    if not premium_jobs:
        raise HTTPException(404, "Premium production batch not found")
    try:
        return audit_premium_batch(jobs=premium_jobs)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(409, "Premium batch integrity validation failed") from exc


@router.get("/api/stories")
async def list_stories(owner: Annotated[int, Depends(_owner)]):
    async with async_session_maker() as session:
        rows = (await session.execute(
            select(stories.c.id, stories.c.title, stories.c.hero, stories.c.updated_at)
            .where(stories.c.owner_id == owner).order_by(stories.c.id.desc()).limit(100)
        )).mappings().all()
    return [dict(row) for row in rows]


async def insert_story_with_budget(session, draft: StoryDraft, *, owner: int) -> int:
    """Create the story and its budget within the caller's transaction."""
    from app.little_legend.story_budget_provision import (
        configured_book_budget_micro_usd,
        provision_story_budget,
    )

    result = await session.execute(insert(stories).values(
        owner_id=owner, title=draft.title, hero=draft.hero,
        data=draft.model_dump_json(), updated_at=datetime.now(UTC),
    ).returning(stories.c.id))
    story_id = result.scalar_one()
    await provision_story_budget(
        session, story_id=story_id, owner_id=owner,
        limit_micro_usd=configured_book_budget_micro_usd(),
    )
    return story_id


@router.post("/api/stories", status_code=201)
async def create_story(draft: StoryDraft, owner: Annotated[int, Depends(_owner)]):
    async with async_session_maker() as session:
        story_id = await insert_story_with_budget(session, draft, owner=owner)
        await session.commit()
    return {"id": story_id}


class BookPackageSelection(BaseModel):
    package: BookPackage
    dedication: str | None = Field(default=None, max_length=280)
    expected_base_minor: int = Field(gt=0, le=10_000_000)
    expected_surcharge_minor: int = Field(ge=0, le=10_000_000)


@router.get("/api/stories/{story_id}/gift-options")
async def read_book_gift_options(story_id: int, owner: Annotated[int, Depends(_owner)]):
    await _owned_draft(story_id, owner)
    if not package_checkout_allowed(story_id):
        raise HTTPException(409, "sample_book_not_for_sale")
    async with async_session_maker() as session:
        current = await owned_digital_quote(session, story_id=story_id, owner_id=owner)
        if current is not None:
            return {"quote": current, "offers": []}
        if not await completed_cover_exists(session, story_id=story_id, owner_id=owner):
            raise HTTPException(409, "cover_not_ready")
        try:
            base, gift = await gift_prices(session)
        except ValueError as exc:
            raise HTTPException(409, "price_not_configured") from exc
    offers = []
    if base is not None:
        offers.append({
            "package": BookPackage.STANDARD, "base_price_minor": base,
            "gift_surcharge_minor": 0, "price_minor": base, "currency": "UAH",
        })
    if gift is not None:
        offers.append({
            "package": BookPackage.GIFT, "base_price_minor": gift.base_minor,
            "gift_surcharge_minor": gift.surcharge_minor,
            "price_minor": gift.total_minor, "currency": "UAH",
        })
    return {"quote": None, "offers": offers}


@router.post("/api/stories/{story_id}/order-quotes/{edition}", response_model=BookOrderQuote)
async def create_book_order_quote(
    story_id: int, edition: BookEdition,
    owner: Annotated[int, Depends(_owner)],
    selection: BookPackageSelection | None = None,
) -> BookOrderQuote:
    """Freeze CRM price for an owned story; no charge or generation starts."""
    await _owned_draft(story_id, owner)
    try:
        if selection is None:
            return await create_order_quote(owner_id=owner, story_id=story_id, edition=edition)
        return await create_order_quote(
            owner_id=owner, story_id=story_id, edition=edition, require_cover=True,
            **selection.model_dump(),
        )
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/order-quotes/{quote_id}/checkout")
async def start_book_checkout(
    quote_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Issue hosted checkout only for an owned immutable digital quote."""
    from app.config import get_settings
    from app.services.wayforpay import WayForPayError, WayForPayService

    if quote_id <= 0:
        raise HTTPException(404, "Quote not found")
    async with async_session_maker() as session:
        quote = (await session.execute(
            select(order_quotes).where(
                order_quotes.c.id == quote_id,
                order_quotes.c.owner_id == owner,
            ).with_for_update()
        )).mappings().one_or_none()
        if quote is None:
            raise HTTPException(404, "Quote not found")
        if quote["edition"] != "digital" or quote["status"] != "quoted":
            raise HTTPException(409, "Edition is not payable")
        settings = get_settings()
        if quote["package"] == BookPackage.GIFT and not test_gift_checkout_enabled(settings):
            raise HTTPException(409, "Gift checkout is limited to the test merchant")
        service = WayForPayService(settings)
        try:
            payment, url = await service.create_checkout(
                session,
                telegram_user_id=owner,
                product="little_legend",
                reference_id=quote_id,
                description="Little Legend digital book",
                amount_override=Decimal(quote["price_minor"]) / 100,
            )
        except WayForPayError as exc:
            raise HTTPException(409, str(exc)) from exc
        await session.commit()
    return {"payment_id": payment.id, "checkout_url": url, "status": payment.status}


@router.get("/api/order-quotes/{quote_id}/journey")
async def read_paid_book_journey(
    quote_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Parent-safe, no-store status of the paid story production journey."""
    from app.little_legend.production_journey import inspect_paid_journey

    view = await inspect_paid_journey(quote_id=quote_id, owner_id=owner)
    if view is None:
        raise HTTPException(404, "Quote not found")
    return Response(
        content=view.model_dump_json(),
        media_type="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/order-quotes/{quote_id}/release-readiness")
async def read_paid_release_readiness(
    quote_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Read-only release blockers, owner-scoped and free of private story text."""
    from app.little_legend.release_readiness import inspect_paid_release

    report = await inspect_paid_release(quote_id=quote_id, owner_id=owner)
    if report is None:
        raise HTTPException(404, "Quote not found")
    return Response(
        content=report.model_dump_json(),
        media_type="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/production/dashboard")
async def read_owner_production_dashboard(
    owner: Annotated[int, Depends(_owner)], limit: int = 50,
):
    """Private read-only production overview; never expose global counters."""
    from app.little_legend.owner_production_dashboard import inspect_owner_dashboard

    if not 1 <= limit <= 100:
        raise HTTPException(422, "Limit must be between 1 and 100")
    report = await inspect_owner_dashboard(owner_id=owner, limit=limit)
    return Response(
        content=report.model_dump_json(),
        media_type="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/order-quotes/{quote_id}/production-operations")
async def read_production_operations(
    quote_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Authenticated read-only recovery dashboard for a paid book."""
    from app.little_legend.production_operations import inspect_production_operations

    async with async_session_maker() as session:
        view = await inspect_production_operations(
            session, quote_id=quote_id, owner_id=owner,
        )
    if view is None:
        raise HTTPException(404, "Production job not found")
    return Response(
        content=view.model_dump_json(),
        media_type="application/json",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/order-quotes/{quote_id}/status")
async def read_book_payment_status(
    quote_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Read server-verified payment state without trusting a return URL."""
    from app.little_legend.payment_entitlement import has_verified_entitlement

    if quote_id <= 0:
        raise HTTPException(404, "Quote not found")
    async with async_session_maker() as session:
        quote = (await session.execute(
            select(order_quotes).where(
                order_quotes.c.id == quote_id,
                order_quotes.c.owner_id == owner,
            )
        )).mappings().one_or_none()
        if quote is None:
            raise HTTPException(404, "Quote not found")
        verified = await has_verified_entitlement(
            session, quote_id=quote_id, owner_id=owner
        )
    from app.little_legend.fulfillment_queue import fulfillment_jobs

    async with async_session_maker() as session:
        job = (await session.execute(
            select(
                fulfillment_jobs.c.status,
                fulfillment_jobs.c.delivered_at,
                fulfillment_jobs.c.delivery_started_at,
            ).where(
                fulfillment_jobs.c.quote_id == quote_id,
                fulfillment_jobs.c.owner_id == owner,
            )
        )).mappings().one_or_none()
    return {
        "quote_id": quote_id,
        "story_id": quote["story_id"],
        "edition": quote["edition"],
        "payment_status": "paid" if verified else "awaiting_confirmation",
        "payment_verified": verified,
        "production_status": job["status"] if job else "not_queued",
        "delivery_status": (
            "delivered" if job and job["delivered_at"]
            else "reconciliation_required" if job and job["delivery_started_at"]
            else "not_started"
        ),
    }


@router.get("/api/order-quotes/{quote_id}/diagnostics")
async def read_paid_book_diagnostics(
    quote_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Read-only, owner-scoped PDF diagnosis; no payments or regeneration."""
    import asyncio

    from app.little_legend.fulfillment_queue import fulfillment_jobs
    from app.little_legend.paid_book_storage import PaidBookStore
    from app.little_legend.payment_entitlement import has_verified_entitlement
    from app.little_legend.stored_paid_diagnostics import diagnose_stored_paid_pdf

    if quote_id <= 0:
        raise HTTPException(404, "Paid book not found")
    async with async_session_maker() as session:
        verified = await has_verified_entitlement(
            session, quote_id=quote_id, owner_id=owner,
        )
        if not verified:
            raise HTTPException(404, "Paid book not found")
        row = (await session.execute(
            select(fulfillment_jobs.c.asset_key, fulfillment_jobs.c.status)
            .where(
                fulfillment_jobs.c.quote_id == quote_id,
                fulfillment_jobs.c.owner_id == owner,
            )
        )).mappings().one_or_none()
    if row is None or row["status"] != "ready" or not row["asset_key"]:
        return {"quote_id": quote_id, "status": "not_ready", "issue_codes": []}
    try:
        pdf = await asyncio.to_thread(PaidBookStore().get, key=row["asset_key"])
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(503, "Private book storage unavailable") from exc
    result = diagnose_stored_paid_pdf(pdf)
    return {"quote_id": quote_id, **result.model_dump(mode="json")}


@router.get("/api/order-quotes/{quote_id}/book.pdf")
async def download_paid_book(
    quote_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Private re-download of a paid, completed book from durable S3 storage."""
    import asyncio

    from app.little_legend.fulfillment_queue import fulfillment_jobs
    from app.little_legend.paid_book_storage import PaidBookStore
    from app.little_legend.payment_entitlement import has_verified_entitlement

    async with async_session_maker() as session:
        verified = await has_verified_entitlement(
            session, quote_id=quote_id, owner_id=owner
        )
        if not verified:
            raise HTTPException(404, "Paid book not found")
        row = (await session.execute(
            select(fulfillment_jobs.c.asset_key, fulfillment_jobs.c.status)
            .where(
                fulfillment_jobs.c.quote_id == quote_id,
                fulfillment_jobs.c.owner_id == owner,
            )
        )).mappings().one_or_none()
    if row is None or not row["asset_key"] or row["status"] != "ready":
        raise HTTPException(409, "Book is not ready")
    try:
        data = await asyncio.to_thread(PaidBookStore().get, key=row["asset_key"])
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(503, "Private book storage unavailable") from exc
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="little-legend-book.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/stories/{story_id}/precheckout/{edition}", response_model=BookPrecheckout)
async def read_book_precheckout(
    story_id: int, edition: BookEdition,
    owner: Annotated[int, Depends(_owner)],
) -> BookPrecheckout:
    """Owner-only quote preview. Never creates a payment or generation job."""
    await _owned_draft(story_id, owner)
    return await preview_book_precheckout(story_id=story_id, edition=edition)


@router.get("/api/stories/{story_id}/costs")
async def read_story_costs(story_id: int, owner: Annotated[int, Depends(_owner)]):
    """Owner-only financial view; no manuscripts or child data are returned."""
    if story_id <= 0:
        raise HTTPException(404, "Story not found")
    async with async_session_maker() as session:
        exists = (await session.execute(
            select(stories.c.id).where(
                stories.c.id == story_id, stories.c.owner_id == owner
            )
        )).scalar_one_or_none()
    if exists is None:
        raise HTTPException(404, "Story not found")
    return await get_story_cost_summary(owner_id=owner, story_id=story_id)


@router.get("/api/stories/{story_id}")
async def read_story(story_id: int, owner: Annotated[int, Depends(_owner)]):
    async with async_session_maker() as session:
        row = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner
        ))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Story not found")
    return json.loads(row)


@router.put("/api/stories/{story_id}")
async def save_story(story_id: int, draft: StoryDraft, owner: Annotated[int, Depends(_owner)]):
    async with async_session_maker() as session:
        current = (await session.execute(
            select(stories.c.data).where(
                stories.c.id == story_id, stories.c.owner_id == owner
            ).with_for_update()
        )).scalar_one_or_none()
        if current is None:
            raise HTTPException(404, "Story not found")
        previous = StoryDraft.model_validate_json(current)
        # Older clients submit only basic fields. Preserve independent graph
        # and character settings rather than silently deleting their work.
        if "graph" not in draft.model_fields_set:
            draft.graph = previous.graph
            if draft.graph is not None:
                ordered = sorted(draft.graph.nodes, key=lambda node: node.order)
                if draft.scenes != previous.scenes:
                    for node, summary in zip(ordered, draft.scenes, strict=False):
                        node.summary = summary
        if "blueprint" not in draft.model_fields_set:
            draft.blueprint = previous.blueprint
        if "design" not in draft.model_fields_set:
            draft.design = previous.design
        if "palette" not in draft.model_fields_set:
            draft.palette = previous.palette
        if "identity_bible" not in draft.model_fields_set:
            draft.identity_bible = previous.identity_bible
        if previous.manuscript is not None and draft.hero != previous.hero:
            raise HTTPException(409, "Cannot change the hero of an existing manuscript")
        draft.text_ai_consent = previous.text_ai_consent
        draft.image_ai_consent = previous.image_ai_consent
        draft.outline_approved = previous.outline_approved
        if "parent_sketch" not in draft.model_fields_set:
            draft.parent_sketch = previous.parent_sketch
        elif draft.parent_sketch != previous.parent_sketch:
            raise HTTPException(409, "Use the parent sketch endpoint")
        if "writer_job_ids" not in draft.model_fields_set:
            draft.writer_job_ids = previous.writer_job_ids
        elif draft.writer_job_ids != previous.writer_job_ids:
            raise HTTPException(409, "Writer checkpoints are managed internally")
        if "editorial_decision" not in draft.model_fields_set:
            draft.editorial_decision = previous.editorial_decision
        elif draft.editorial_decision != previous.editorial_decision:
            raise HTTPException(409, "Use the editorial review endpoint")
        if "manuscript" not in draft.model_fields_set:
            draft.manuscript = previous.manuscript
        elif draft.manuscript != previous.manuscript:
            raise HTTPException(409, "Use chapter editor to modify the manuscript")
        # Consent is never overwritten by a generic story editor payload.
        draft.consent = previous.consent
        if "portrait_plan" not in draft.model_fields_set:
            draft.portrait_plan = previous.portrait_plan
        result = await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner
        ).values(title=draft.title, hero=draft.hero, data=draft.model_dump_json(),
                 updated_at=datetime.now(UTC)))
        await session.commit()
    if result.rowcount == 0:
        raise HTTPException(404, "Story not found")
    return {"saved": True}


@router.delete("/api/stories/{story_id}")
async def remove_story(story_id: int, owner: Annotated[int, Depends(_owner)]):
    async with async_session_maker() as session:
        result = await session.execute(delete(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner
        ))
        await session.commit()
    if result.rowcount == 0:
        raise HTTPException(404, "Story not found")
    return {"deleted": True}





async def _owned_draft(story_id: int, owner: int) -> StoryDraft:
    async with async_session_maker() as session:
        raw = (await session.execute(
            select(stories.c.data).where(
                stories.c.id == story_id, stories.c.owner_id == owner
            )
        )).scalar_one_or_none()
    if raw is None:
        raise HTTPException(404, "Story not found")
    return StoryDraft.model_validate_json(raw)






@router.post("/api/stories/{story_id}/sketch/preview")
async def preview_parent_sketch(
    story_id: int, sketch: ParentSketch,
    owner: Annotated[int, Depends(_owner)],
    chapter_count: int = 12,
):
    """Preview an editable story plan without modifying the manuscript."""
    await _owned_draft(story_id, owner)
    try:
        outline = outline_from_sketch(sketch, chapter_count=chapter_count)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return outline.model_dump(mode="json")


@router.put("/api/stories/{story_id}/sketch")
async def save_parent_sketch(
    story_id: int, sketch: ParentSketch,
    owner: Annotated[int, Depends(_owner)],
    chapter_count: int = 12,
):
    """Atomically store parent source and outline; never replace written chapters."""
    try:
        outline = outline_from_sketch(sketch, chapter_count=chapter_count)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    async with async_session_maker() as session:
        raw = (await session.execute(
            select(stories.c.data).where(
                stories.c.id == story_id, stories.c.owner_id == owner,
            ).with_for_update()
        )).scalar_one_or_none()
        if raw is None:
            raise HTTPException(404, "Story not found")
        draft = StoryDraft.model_validate_json(raw)
        if draft.manuscript is not None and draft.manuscript.chapters:
            raise HTTPException(409, "Approve or archive the existing manuscript first")
        if draft.writer_job_ids:
            raise HTTPException(409, "Story has writer checkpoints")
        # The optional child choice is write-once, through the owner Telegram action.
        sketch.child_plot_choice = (
            draft.parent_sketch.child_plot_choice if draft.parent_sketch is not None else None
        )
        draft.parent_sketch = sketch
        draft.outline_approved = False
        draft.graph = outline.graph
        draft.scenes = [node.summary or node.goal for node in outline.graph.nodes]
        draft.design = outline.design
        draft.setup = sketch.premise
        draft.mystery = sketch.challenge
        draft.ending = sketch.ending
        draft.editorial_decision = EditorialDecision()
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    return {"saved": True, "outline": outline.model_dump(mode="json")}





@router.post("/api/stories/{story_id}/sketch/approve")
async def approve_sketch_outline(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Parent explicitly approves the current outline before queuing."""
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            raise HTTPException(404, "Story not found")
        draft = StoryDraft.model_validate_json(raw)
        if draft.parent_sketch is None or draft.graph is None:
            raise HTTPException(409, "Create a parent-sourced outline first")
        draft.outline_approved = True
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    return {"outline_approved": True}


@router.post("/api/stories/{story_id}/sketch/queue")
async def queue_sketch_story(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Queue approved chapters; no AI provider calls occur in this route."""
    ids = await enqueue_sketch_chapters(story_id=story_id, owner_id=owner)
    return {"job_ids": ids, "queued": len(ids), "generation_started": False}

@router.get("/api/stories/{story_id}/sketch/writer-preview")
async def preview_sketch_writer(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Review per-chapter writing context; never calls an AI provider."""
    draft = await _owned_draft(story_id, owner)
    if draft.parent_sketch is None:
        raise HTTPException(409, "Parent sketch is missing")
    blueprint = draft.blueprint or quick_blueprint(draft.hero)
    try:
        contract = contract_from_blueprint(blueprint, draft.hero)
        briefs = compose_sketch_chapter_briefs(
            sketch=draft.parent_sketch,
            graph=draft.graph or build_graph(draft.scenes),
            contract=contract, blueprint=blueprint,
            design=draft.design, settings=SketchWritingSettings(require_parent_outline_approval=False),
            outline_approved=False, existing=draft.manuscript,
        )
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"chapters": briefs, "ai_generated": False}

@router.get("/api/stories/{story_id}/hero-contract")
async def read_hero_contract(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Owner-scoped canonical hero facts and scene-writing directives."""
    draft = await _owned_draft(story_id, owner)
    blueprint = draft.blueprint or quick_blueprint(draft.hero)
    hero_profile = next(
        (item for item in blueprint.characters if item.role == "hero"), None
    )
    if hero_profile is None or hero_profile.name != draft.hero:
        raise HTTPException(422, "Hero profile must match story hero")
    # Older story forms stored habits and phrases outside the blueprint.
    # Preserve these user-authored facts without overwriting richer settings.
    blueprint = blueprint.model_copy(deep=True)
    hero_profile = next(item for item in blueprint.characters if item.role == "hero")
    if not hero_profile.mannerisms.strip() and draft.habits.strip():
        hero_profile.mannerisms = draft.habits
    if not hero_profile.favorite_phrases.strip() and draft.phrases.strip():
        hero_profile.favorite_phrases = draft.phrases
    contract = contract_from_blueprint(blueprint, draft.hero)
    graph = draft.graph or build_graph(draft.scenes)
    return {
        "contract": contract.model_dump(mode="json"),
        "writing_brief": hero_writing_brief(contract, blueprint),
        "scene_directives": scene_directives(contract, graph),
        "audit": audit_hero_presence(contract, {}, graph),
        "ai_generated": False,
    }





@router.get("/api/stories/{story_id}/art-readiness")
async def read_art_readiness(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Read-only illustration readiness; never dispatch paid AI calls."""
    from app.little_legend.art_preflight import inspect_book_art

    draft = await _owned_draft(story_id, owner)
    report = inspect_book_art(draft)
    return report.model_dump(mode="json")


@router.get("/api/stories/{story_id}/manuscript-quality")
async def read_manuscript_quality(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Owner-only aggregate diagnostics without exposing prose."""
    draft = await _owned_draft(story_id, owner)
    graph = draft.graph or build_graph(draft.scenes)
    return manuscript_quality_report(graph, draft.manuscript)


@router.get("/api/stories/{story_id}/editorial-review")
async def read_editorial_review(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    if draft.manuscript is None:
        raise HTTPException(409, "Manuscript is not created")
    blueprint = draft.blueprint or quick_blueprint(draft.hero)
    try:
        contract = contract_from_blueprint(blueprint, draft.hero)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    graph = draft.graph or build_graph(draft.scenes)
    return editorial_preflight(
        draft.manuscript, graph, contract, draft.editorial_decision,
    )


@router.put("/api/stories/{story_id}/editorial-review")
async def save_editorial_review(
    story_id: int, decision: EditorialDecision,
    owner: Annotated[int, Depends(_owner)],
):
    def transform(manuscript, draft):
        if not manuscript.chapters:
            raise ValueError("Write the manuscript before editorial review")
        draft.editorial_decision = decision
        return manuscript

    await mutate_owned_manuscript(
        story_id=story_id, owner_id=owner, transform=transform,
    )
    return await read_editorial_review(story_id, owner)

@router.get("/api/stories/{story_id}/manuscript")
async def read_manuscript(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    manuscript = draft.manuscript or StoryManuscript(hero_name=draft.hero)
    graph = draft.graph or build_graph(draft.scenes)
    return {
        "manuscript": manuscript.model_dump(mode="json"),
        "review": manuscript_review(manuscript, graph),
    }




@router.post("/api/stories/{story_id}/manuscript/{scene_id}/draft")
async def create_manuscript_chapter_draft(
    story_id: int, scene_id: str, edit: ChapterEdit,
    owner: Annotated[int, Depends(_owner)],
):
    """Create an initial chapter; later edits use the revision-safe PUT."""
    def transform(manuscript, draft):
        graph = draft.graph or build_graph(draft.scenes)
        if scene_id not in {node.id for node in graph.nodes}:
            raise ValueError("Unknown story scene")
        if any(chapter.scene_id == scene_id for chapter in manuscript.chapters):
            raise PermissionError("Chapter already exists; use the chapter editor")
        return upsert_generated_chapter(
            manuscript, ChapterDraft(scene_id=scene_id, text=edit.text, notes=edit.notes),
        )

    manuscript = await mutate_owned_manuscript(
        story_id=story_id, owner_id=owner, transform=transform,
    )
    return {"saved": True, "manuscript": manuscript.model_dump(mode="json")}

@router.put("/api/stories/{story_id}/manuscript/{scene_id}")
async def edit_manuscript_chapter(
    story_id: int, scene_id: str, edit: ChapterEdit,
    owner: Annotated[int, Depends(_owner)],
):
    def transform(manuscript, draft):
        graph = draft.graph or build_graph(draft.scenes)
        if scene_id not in {node.id for node in graph.nodes}:
            raise ValueError("Unknown story scene")
        return edit_chapter(manuscript, scene_id, edit)

    manuscript = await mutate_owned_manuscript(
        story_id=story_id, owner_id=owner, transform=transform,
    )
    return {"saved": True, "manuscript": manuscript.model_dump(mode="json")}


@router.post("/api/stories/{story_id}/manuscript/{scene_id}/approval")
async def set_manuscript_chapter_approval(
    story_id: int, scene_id: str, decision: ChapterApproval,
    owner: Annotated[int, Depends(_owner)],
):
    def transform(manuscript, draft):
        graph = draft.graph or build_graph(draft.scenes)
        if scene_id not in {node.id for node in graph.nodes}:
            raise ValueError("Unknown story scene")
        return approve_chapter(manuscript, scene_id, decision.approved)

    manuscript = await mutate_owned_manuscript(
        story_id=story_id, owner_id=owner, transform=transform,
    )
    return {"saved": True, "manuscript": manuscript.model_dump(mode="json")}





@router.get("/api/stories/{story_id}/text-ai-disclosure")
async def read_text_ai_disclosure(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Show only the actual deployment-owned AI processor disclosure."""
    await _owned_draft(story_id, owner)
    disclosure = configured_text_ai_disclosure()
    return {
        "available": disclosure.ready,
        "provider": disclosure.provider if disclosure.ready else None,
        "notice": disclosure.notice() if disclosure.ready else None,
    }


@router.post("/api/stories/{story_id}/text-ai-consent")
async def grant_text_ai_consent(
    story_id: int, decision: TextAIConsentDecision,
    owner: Annotated[int, Depends(_owner)],
):
    """Store a deliberate opt-in, only when the operator disclosed a provider."""
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            raise HTTPException(404, "Story not found")
        draft = StoryDraft.model_validate_json(raw)
        terms_accepted = (
            draft.consent.terms_accepted_at is not None
            and draft.consent.parental_authority_declared
            and draft.consent.version == consent_status(draft.consent)["version"]
        )
        try:
            draft.text_ai_consent = accept_server_disclosure(
                decision=decision, terms_accepted=terms_accepted,
                disclosure=configured_text_ai_disclosure(),
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    return text_ai_consent_status(draft.text_ai_consent)

@router.get("/api/stories/{story_id}/text-ai-consent")
async def read_text_ai_consent(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    return text_ai_consent_status(draft.text_ai_consent)


@router.post("/api/stories/{story_id}/text-ai-consent/withdraw")
async def revoke_text_ai_consent(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Revoke authorization; a future worker must recheck before every call."""
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            raise HTTPException(404, "Story not found")
        draft = StoryDraft.model_validate_json(raw)
        draft.text_ai_consent = withdraw_text_ai_consent(draft.text_ai_consent)
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    return text_ai_consent_status(draft.text_ai_consent)

@router.get("/api/stories/{story_id}/consent")
async def read_consent(story_id: int, owner: Annotated[int, Depends(_owner)]):
    draft = await _owned_draft(story_id, owner)
    return {
        "terms": TERMS,
        "photo_notice": PHOTO_NOTICE,
        "status": consent_status(draft.consent),
    }


@router.post("/api/stories/{story_id}/consent")
async def accept_consent(
    story_id: int, decision: ConsentDecision,
    owner: Annotated[int, Depends(_owner)],
):
    async with async_session_maker() as session:
        row = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner
        ).with_for_update())).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, "Story not found")
        current = StoryDraft.model_validate_json(row)
        try:
            updated = record_decision(current.consent, decision)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        current.consent = updated
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner
        ).values(data=current.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    return {"status": consent_status(updated)}


@router.post("/api/stories/{story_id}/consent/withdraw")
async def withdraw_consent(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    async with async_session_maker() as session:
        row = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner
        ).with_for_update())).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, "Story not found")
        current = StoryDraft.model_validate_json(row)
        current.consent = withdraw_photo_consent(current.consent)
        current.identity_bible, current.portrait_plan, _events = reset_photo_approvals(
            current.identity_bible, current.portrait_plan
        )
        from app.little_legend.vault_registry import request_story_asset_erasure

        queued_for_erasure = await request_story_asset_erasure(
            session, owner_id=owner, story_id=story_id,
        )
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner
        ).values(data=current.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    return {
        "status": consent_status(current.consent),
        "private_assets_queued_for_erasure": queued_for_erasure,
        "physical_erasure_confirmed": False,
    }


@router.get("/api/stories/{story_id}/vault-summary")
async def read_vault_summary(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    await _owned_draft(story_id, owner)
    async with async_session_maker() as session:
        counts = await vault_summary(session, owner_id=owner, story_id=story_id)
    return {"counts": counts, "media_upload_enabled": False}


@router.get("/api/stories/{story_id}/photo-vault")
async def photo_vault_status(story_id: int, owner: Annotated[int, Depends(_owner)]):
    # Always verify the story owner before revealing even feature status.
    await _owned_draft(story_id, owner)
    return upload_capability()


@router.get("/api/stories/{story_id}/photo-consent")
async def get_story_photo_consent(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Read the current, server-defined notice before any private photo upload."""
    from app.little_legend.neon_premium_photo_consent import NeonPremiumPhotoConsentRepository
    from app.little_legend.premium_photo_consent import (
        configured_premium_photo_disclosure,
        premium_photo_consent_allows_transfer,
    )

    await _owned_draft(story_id, owner)
    disclosure = configured_premium_photo_disclosure()
    consent = await NeonPremiumPhotoConsentRepository().get_photo_consent(
        owner_id=owner, story_id=story_id,
    )
    return {
        "available": disclosure.ready,
        "active": premium_photo_consent_allows_transfer(consent, disclosure),
        "notice": disclosure.notice() if disclosure.ready else "",
    }


class PhotoConsentConfirmation(BaseModel):
    parent_authorized: bool = False
    accepted_notice: str = Field(max_length=4000)


@router.post("/api/stories/{story_id}/photo-consent")
async def accept_story_photo_consent(
    story_id: int, decision: PhotoConsentConfirmation,
    owner: Annotated[int, Depends(_owner)],
):
    """Persist separate explicit consent, never reuse the generic story terms."""
    from app.little_legend.neon_premium_photo_consent import NeonPremiumPhotoConsentRepository
    from app.little_legend.premium_photo_consent import (
        accept_premium_photo_consent,
        configured_premium_photo_disclosure,
    )

    await _owned_draft(story_id, owner)
    disclosure = configured_premium_photo_disclosure()
    if not disclosure.ready:
        raise HTTPException(503, "Photo consent disclosure is not configured")
    try:
        consent = accept_premium_photo_consent(
            provider=disclosure.provider,
            notice=decision.accepted_notice,
            parent_authorized=decision.parent_authorized,
            disclosure=disclosure,
        )
        await NeonPremiumPhotoConsentRepository().accept(
            owner_id=owner, story_id=story_id, consent=consent,
        )
    except PermissionError as exc:
        raise HTTPException(403, "Explicit parental consent required") from exc
    return {"active": True}


@router.delete("/api/stories/{story_id}/photo-consent")
async def revoke_story_photo_consent(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Revoke consent and queue owned R2 assets for deletion in Neon."""
    from app.little_legend.neon_premium_photo_consent import NeonPremiumPhotoConsentRepository

    await _owned_draft(story_id, owner)
    try:
        await NeonPremiumPhotoConsentRepository().withdraw(
            owner_id=owner, story_id=story_id,
        )
    except PermissionError as exc:
        raise HTTPException(404, "Active photo consent not found") from exc
    return {"active": False, "deletion_queued": True}


@router.get("/api/stories/{story_id}/photos")
async def list_story_photos(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Return private photo references only, never image bytes or R2 object keys."""
    from app.little_legend.neon_photo_vault import NeonVaultMetadataRepository

    await _owned_draft(story_id, owner)
    ids = await NeonVaultMetadataRepository().list_stored_reference_ids(
        owner_id=owner, story_id=story_id,
    )
    return {"count": len(ids), "photos": [{"asset_id": asset_id} for asset_id in ids]}


@router.post("/api/stories/{story_id}/photos", status_code=201)
async def upload_story_photo(
    story_id: int, request: Request,
    owner: Annotated[int, Depends(_owner)],
):
    """Private R2 photo upload using the existing verified premium-consent gate."""
    from app.bot.handlers.little_legend_photo import store_settings_from_environment
    from app.little_legend.neon_photo_vault import NeonVaultMetadataRepository
    from app.little_legend.neon_premium_photo_consent import NeonPremiumPhotoConsentRepository
    from app.little_legend.premium_photo_intake import upload_consented_child_photo
    from app.little_legend.private_photo_vault import (
        AuthorizedPrivatePhotoVault,
        S3PrivatePhotoStore,
    )
    from app.little_legend.secure_vault import MAX_UPLOAD_BYTES

    await _owned_draft(story_id, owner)
    if request.headers.get("content-type", "").split(";")[0].strip() not in {
        "image/jpeg", "image/png", "image/webp",
    }:
        raise HTTPException(415, "JPEG, PNG or WebP required")
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError as exc:
        raise HTTPException(400, "Invalid Content-Length") from exc
    if declared > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Photo exceeds 12 MiB")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Photo exceeds 12 MiB")
    if not raw:
        raise HTTPException(422, "Empty photo")
    try:
        vault = AuthorizedPrivatePhotoVault(
            metadata=NeonVaultMetadataRepository(),
            objects=S3PrivatePhotoStore(store_settings_from_environment()),
        )
        asset = await upload_consented_child_photo(
            owner_id=owner, story_id=story_id, data=bytes(raw),
            vault=vault, consents=NeonPremiumPhotoConsentRepository(),
        )
    except PermissionError as exc:
        raise HTTPException(403, "Active parental photo consent required") from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid image file") from exc
    return {"asset_id": asset.asset_id, "state": asset.state.value}


@router.get("/api/stories/{story_id}/privacy-readiness")
async def read_privacy_readiness(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    bible = draft.identity_bible or quick_identity_bible(
        draft.blueprint or quick_blueprint(draft.hero), draft.hero
    )
    return {
        "consent": consent_status(draft.consent),
        "portrait": portrait_preflight(draft.portrait_plan, bible, draft.consent),
        "launch": photo_launch_preflight(PrivacyLaunchConfig()),
    }


@router.get("/api/stories/{story_id}/portrait")
async def read_portrait(story_id: int, owner: Annotated[int, Depends(_owner)]):
    draft = await _owned_draft(story_id, owner)
    bible = draft.identity_bible or quick_identity_bible(
        draft.blueprint or quick_blueprint(draft.hero), draft.hero
    )
    return {
        "plan": draft.portrait_plan.model_dump(),
        "preflight": portrait_preflight(draft.portrait_plan, bible, draft.consent),
    }


@router.put("/api/stories/{story_id}/portrait")
async def save_portrait(
    story_id: int, plan: PortraitPlan,
    owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    draft.portrait_plan = plan
    await save_story(story_id, draft, owner)
    bible = draft.identity_bible or quick_identity_bible(
        draft.blueprint or quick_blueprint(draft.hero), draft.hero
    )
    return {
        "saved": True,
        "preflight": portrait_preflight(plan, bible, draft.consent),
    }


@router.get("/api/stories/{story_id}/identity")
async def read_identity(story_id: int, owner: Annotated[int, Depends(_owner)]):
    draft = await _owned_draft(story_id, owner)
    blueprint = draft.blueprint or quick_blueprint(draft.hero)
    bible = draft.identity_bible or quick_identity_bible(blueprint, draft.hero)
    graph = draft.graph or build_graph(draft.scenes)
    return {"identity": bible.model_dump(), "review": identity_review(bible, graph)}


@router.put("/api/stories/{story_id}/identity")
async def save_identity(
    story_id: int, bible: IdentityBible, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    if bible.hero_name != draft.hero:
        raise HTTPException(422, "Hero name must match story hero")
    draft.identity_bible = bible
    await save_story(story_id, draft, owner)
    graph = draft.graph or build_graph(draft.scenes)
    return {"saved": True, "review": identity_review(bible, graph)}


@router.get("/api/stories/{story_id}/design")
async def read_design(story_id: int, owner: Annotated[int, Depends(_owner)]):
    draft = await _owned_draft(story_id, owner)
    graph = draft.graph or build_graph(draft.scenes)
    blueprint = draft.blueprint or quick_blueprint(draft.hero)
    return {
        "design": draft.design.model_dump(),
        "guidance": design_guidance(graph, draft.design, blueprint),
    }


@router.put("/api/stories/{story_id}/design")
async def save_design(
    story_id: int, design: StoryDesign, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    draft.design = design
    await save_story(story_id, draft, owner)
    return {"saved": True}


@router.get("/api/stories/{story_id}/blueprint")
async def read_blueprint(story_id: int, owner: Annotated[int, Depends(_owner)]):
    draft = await _owned_draft(story_id, owner)
    blueprint = draft.blueprint or quick_blueprint(draft.hero)
    return {
        "blueprint": blueprint.model_dump(),
        "visual_check": visual_consistency_check(blueprint),
        "preflight": print_preflight(blueprint.publishing),
    }


@router.put("/api/stories/{story_id}/blueprint")
async def save_blueprint(
    story_id: int, blueprint: BookBlueprint,
    owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    draft.blueprint = blueprint
    await save_story(story_id, draft, owner)
    return {
        "saved": True,
        "visual_check": visual_consistency_check(blueprint),
        "preflight": print_preflight(blueprint.publishing),
    }


@router.get("/api/stories/{story_id}/graph")
async def story_graph(story_id: int, owner: Annotated[int, Depends(_owner)]):
    draft = await _owned_draft(story_id, owner)
    graph = draft.graph or build_graph(draft.scenes)
    return {"graph": graph.model_dump(), "report": graph_report(graph),
            "editorial": audit_story(graph).model_dump()}


@router.put("/api/stories/{story_id}/graph")
async def save_story_graph(
    story_id: int, graph: StoryGraph, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    draft.graph = graph
    draft.scenes = [
        node.summary for node in sorted(graph.nodes, key=lambda n: n.order)
    ]
    await save_story(story_id, draft, owner)
    return {"saved": True, "report": graph_report(graph),
            "editorial": audit_story(graph).model_dump()}


class ImageAIConsentDecision(BaseModel):
    provider: str
    notice: str
    accept: bool = False


@router.get("/api/stories/{story_id}/image-ai-consent")
async def image_ai_consent_status(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    draft = await _owned_draft(story_id, owner)
    disclosure = configured_image_ai_disclosure()
    return {
        "enabled": disclosure.ready,
        "provider": disclosure.provider if disclosure.ready else "",
        "notice": disclosure.notice() if disclosure.ready else "",
        "active": draft.image_ai_consent.active,
    }


@router.post("/api/stories/{story_id}/image-ai-consent")
async def set_image_ai_consent(
    story_id: int, decision: ImageAIConsentDecision,
    owner: Annotated[int, Depends(_owner)],
):
    disclosure = configured_image_ai_disclosure()
    async with async_session_maker() as session:
        raw = (await session.execute(select(stories.c.data).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).with_for_update())).scalar_one_or_none()
        if raw is None:
            raise HTTPException(404, "Story not found")
        draft = StoryDraft.model_validate_json(raw)
        if not decision.accept:
            draft.image_ai_consent = ImageAIConsent()
        else:
            try:
                draft.image_ai_consent = accept_image_ai_consent(
                    provider=decision.provider, notice=decision.notice,
                    terms_accepted=draft.consent.terms_accepted,
                    disclosure=disclosure,
                )
            except (ValueError, PermissionError) as exc:
                raise HTTPException(403, str(exc)) from exc
        await session.execute(update(stories).where(
            stories.c.id == story_id, stories.c.owner_id == owner,
        ).values(data=draft.model_dump_json(), updated_at=datetime.now(UTC)))
        await session.commit()
    return {"active": draft.image_ai_consent.active}


class IllustrationBatchRequest(BaseModel):
    estimated_cost_usd_per_scene: float = Field(default=0.05, gt=0, le=1)


@router.get("/api/stories/{story_id}/illustrations/preflight")
async def story_illustration_preflight(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Preview illustration blockers without queueing or charging."""
    from app.little_legend.art_preflight import inspect_book_art

    draft = await _owned_draft(story_id, owner)
    return inspect_book_art(draft)


@router.post("/api/stories/{story_id}/illustrations/queue")
async def queue_story_illustrations(
    story_id: int, request: IllustrationBatchRequest,
    owner: Annotated[int, Depends(_owner)],
):
    """Queue an approved book without making a billable AI call."""
    from app.little_legend.illustration_queue_store import enqueue_illustration_jobs

    draft = await _owned_draft(story_id, owner)
    if draft.graph is None:
        raise HTTPException(409, "Story graph is required")
    try:
        ids = await enqueue_illustration_jobs(
            story_id=story_id, owner_id=owner,
            scene_ids=[node.id for node in draft.graph.nodes],
            estimated_cost_usd=request.estimated_cost_usd_per_scene,
        )
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"status": "queued", "job_count": len(ids)}


@router.get("/api/stories/{story_id}/production-overview")
async def story_production_overview(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """One owner-scoped production dashboard without triggering paid AI calls."""
    from app.little_legend.illustration_queue_store import list_owner_illustration_jobs
    from app.little_legend.neon_photo_vault import NeonVaultMetadataRepository

    draft = await _owned_draft(story_id, owner)
    photos = await NeonVaultMetadataRepository().list_stored_reference_ids(
        owner_id=owner, story_id=story_id,
    )
    jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner)
    from app.little_legend.writer_queue import JobStatus

    expected = {node.id for node in draft.graph.nodes} if draft.graph else set()
    standard_jobs = bool(expected) and len(jobs) == len(expected) and (
        {job.scene_id for job in jobs} == expected
    ) and all(not job.premium_manifest_fingerprint for job in jobs)
    all_complete = standard_jobs and all(
        job.status == JobStatus.COMPLETED for job in jobs
    )
    premium_batch = any(job.premium_manifest_fingerprint for job in jobs)
    from app.little_legend.premium_production_status import premium_production_status

    premium_progress = premium_production_status(jobs)
    premium_ready = False
    if premium_batch and draft.graph is not None and draft.manuscript is not None:
        from app.little_legend.premium_book_pdf import validate_premium_book_jobs

        try:
            validate_premium_book_jobs(
                owner_id=owner, story_id=story_id,
                graph=draft.graph, manuscript=draft.manuscript, jobs=jobs,
            )
            premium_ready = True
        except (PermissionError, ValueError):
            pass
    counts = {}
    for job in jobs:
        key = job.status.value
        counts[key] = counts.get(key, 0) + 1
    return {
        "story_id": story_id,
        "has_graph": draft.graph is not None,
        "has_manuscript": draft.manuscript is not None,
        "photo_count": len(photos),
        "illustration_total": len(jobs),
        "illustration_status_counts": counts,
        "all_illustrations_complete": bool(jobs) and all(
            job.status == JobStatus.COMPLETED for job in jobs
        ),
        "premium_batch": premium_batch,
        "premium_progress": premium_progress,
        "pdf_ready": premium_ready if premium_batch else (
            all_complete and draft.manuscript is not None
        ),
        "pdf_blocker": (
            "Complete all premium cover and chapter illustrations"
            if premium_batch and not premium_ready else
            "Complete one approved standard illustration per story scene"
            if not premium_batch and not all_complete else ""
        ),
        "pdf_path": (
            f"/little-legend/api/stories/{story_id}/illustrations/premium-book.pdf"
            if premium_batch else
            f"/little-legend/api/stories/{story_id}/illustrations/book.pdf"
        ),
    }


class PremiumAutoQueueRequest(BaseModel):
    genre: Literal[
        "epic_fantasy", "fairy_tale", "adventure", "detective", "science_fiction",
    ]
    image_unit_cost_usd: str = "0.05"
    max_budget_usd: str = "5.00"


@router.post("/api/stories/{story_id}/illustrations/premium-auto-queue")
async def auto_queue_premium_illustrations(
    story_id: int, request: PremiumAutoQueueRequest,
    owner: Annotated[int, Depends(_owner)],
):
    """Build a premium plan from the approved manuscript and private photos."""
    from app.little_legend.likeness_review import likeness_enabled

    if likeness_enabled():
        raise HTTPException(409, "Start the cover preview in your Telegram book")
    from app.little_legend.art_preflight import require_book_art_ready
    from app.little_legend.illustration_queue_store import enqueue_premium_illustration_jobs
    from app.little_legend.neon_photo_vault import NeonVaultMetadataRepository
    from app.little_legend.neon_premium_photo_consent import NeonPremiumPhotoConsentRepository
    from app.little_legend.premium_batch_manifest import build_premium_batch_manifest
    from app.little_legend.premium_photo_consent import (
        configured_premium_photo_disclosure,
        premium_photo_consent_allows_transfer,
    )
    from app.little_legend.premium_visual_contract import BookGenre, build_visual_plan

    draft = await _owned_draft(story_id, owner)
    try:
        require_book_art_ready(draft)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    consent = await NeonPremiumPhotoConsentRepository().get_photo_consent(
        owner_id=owner, story_id=story_id,
    )
    if not premium_photo_consent_allows_transfer(
        consent, configured_premium_photo_disclosure(),
    ):
        raise HTTPException(403, "Current parental photo AI consent required")
    refs = await NeonVaultMetadataRepository().list_stored_reference_ids(
        owner_id=owner, story_id=story_id,
    )
    if not refs:
        raise HTTPException(409, "Upload a private reference photo first")
    graph = draft.graph
    manuscript = draft.manuscript
    if graph is None or manuscript is None:
        raise HTTPException(409, "Approved graph and manuscript required")
    ordered = sorted(graph.nodes, key=lambda node: node.order)
    chapters = {chapter.scene_id: chapter for chapter in manuscript.chapters}
    moments = [
        (
            f"{node.summary.strip()} — establishing scene and environment",
            f"{node.summary.strip()} — character action and emotional close-up",
        )
        for node in ordered
    ]
    try:
        plan = build_visual_plan(
            genre=BookGenre(request.genre),
            reference_ids=refs,
            chapter_moments=moments,
        )
        manifest = build_premium_batch_manifest(
            owner_id=owner, story_id=story_id, plan=plan,
            chapter_revisions=[chapters[node.id].revision for node in ordered],
            image_unit_cost_usd=request.image_unit_cost_usd,
            max_budget_usd=request.max_budget_usd,
        )
        ids = await enqueue_premium_illustration_jobs(
            manifest=manifest, plan=plan,
        )
    except (PermissionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {
        "status": "queued", "premium": True,
        "job_count": len(ids), "estimated_micro_usd": manifest.total_estimated_micro_usd,
    }


class PremiumBatchQueueRequest(BaseModel):
    manifest: dict
    plan: dict


@router.post("/api/stories/{story_id}/illustrations/premium-queue")
async def queue_premium_story_illustrations(
    story_id: int, request: PremiumBatchQueueRequest,
    owner: Annotated[int, Depends(_owner)],
):
    """Queue validated photo-aware work for the dedicated premium Railway worker."""
    from app.little_legend.likeness_review import likeness_enabled

    if likeness_enabled():
        raise HTTPException(409, "Start the cover preview in your Telegram book")
    from app.little_legend.illustration_queue_store import enqueue_premium_illustration_jobs
    from app.little_legend.neon_photo_vault import NeonVaultMetadataRepository
    from app.little_legend.neon_premium_photo_consent import NeonPremiumPhotoConsentRepository
    from app.little_legend.premium_batch_manifest import PremiumBatchManifest
    from app.little_legend.premium_photo_consent import (
        configured_premium_photo_disclosure,
        premium_photo_consent_allows_transfer,
    )
    from app.little_legend.premium_visual_contract import BookVisualPlan

    await _owned_draft(story_id, owner)
    manifest = PremiumBatchManifest.model_validate(request.manifest)
    plan = BookVisualPlan.model_validate(request.plan)
    if manifest.owner_id != owner or manifest.story_id != story_id:
        raise HTTPException(403, "Premium batch ownership mismatch")
    consent = await NeonPremiumPhotoConsentRepository().get_photo_consent(
        owner_id=owner, story_id=story_id,
    )
    if not premium_photo_consent_allows_transfer(
        consent, configured_premium_photo_disclosure(),
    ):
        raise HTTPException(403, "Current parental photo AI consent required")
    refs = {item.reference_id for item in manifest.requests}
    live = set(await NeonVaultMetadataRepository().list_stored_reference_ids(
        owner_id=owner, story_id=story_id,
    ))
    if not refs or not refs.issubset(live):
        raise HTTPException(409, "Premium batch contains missing or expired photos")
    try:
        ids = await enqueue_premium_illustration_jobs(manifest=manifest, plan=plan)
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"status": "queued", "job_count": len(ids), "premium": True}


@router.get("/api/stories/{story_id}/illustrations/status")
async def story_illustration_status(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    from app.little_legend.illustration_queue_store import list_owner_illustration_jobs

    try:
        jobs = await list_owner_illustration_jobs(
            story_id=story_id, owner_id=owner,
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "total": len(jobs),
        "jobs": [
            {
                "scene_id": job.scene_id,
                "status": job.status.value,
                "attempt": job.attempt,
                "requires_reconciliation": (
                    job.provider_dispatched_at is not None
                    and job.status.value not in {"completed", "failed", "cancelled"}
                ),
            }
            for job in jobs
        ],
    }


@router.get("/api/stories/{story_id}/illustrations/auto-delivery")
async def read_premium_auto_delivery(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Read only this owner's automatic delivery status."""
    from app.little_legend.auto_delivery_worker import get_auto_delivery_status

    try:
        return await get_auto_delivery_status(owner_id=owner, story_id=story_id)
    except PermissionError as exc:
        raise HTTPException(404, "Story not found") from exc


@router.post("/api/stories/{story_id}/illustrations/auto-delivery")
async def enable_premium_auto_delivery(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Explicit owner opt-in for delivery when premium PDF is ready."""
    from app.little_legend.auto_delivery_worker import opt_in_auto_delivery

    try:
        return await opt_in_auto_delivery(owner_id=owner, story_id=story_id)
    except PermissionError as exc:
        raise HTTPException(403, "Story does not belong to this owner") from exc


@router.post("/api/stories/{story_id}/illustrations/send-premium-book")
async def send_premium_book_to_telegram(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Owner explicitly requests one private Telegram PDF delivery."""
    from app.little_legend.telegram_book_delivery import deliver_owned_book_once

    pdf_response = await download_premium_illustrated_book(story_id, owner)
    try:
        result = await deliver_owned_book_once(
            owner_id=owner, story_id=story_id, pdf=pdf_response.body,
        )
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        # A timeout may mean Telegram delivered the PDF. Do not auto-retry.
        raise HTTPException(
            409, "Delivery outcome is uncertain; check Telegram before retrying",
        ) from exc
    return result


@router.get("/api/stories/{story_id}/illustrations/premium-book.pdf")
async def download_premium_illustrated_book(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Download an owner-scoped complete premium proof with its own cover."""
    import asyncio

    from app.little_legend.art_storage_config import configured_generated_art_store
    from app.little_legend.illustration_queue_store import list_owner_illustration_jobs
    from app.little_legend.premium_book_pdf import (
        assemble_premium_book_pdf,
        validate_premium_book_jobs,
    )

    draft = await _owned_draft(story_id, owner)
    if draft.graph is None or draft.manuscript is None:
        raise HTTPException(409, "Approved manuscript is required")
    jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner)
    if any(job.likeness_review for job in jobs):
        from app.little_legend.likeness_flow import live_photo_references
        from app.little_legend.premium_job_context import restore_premium_job_context

        try:
            refs = await live_photo_references(story_id=story_id, owner_id=owner)
            if restore_premium_job_context(jobs[0]).plan.cover_reference_id not in refs:
                raise PermissionError("Photo consent or source is no longer active")
        except (PermissionError, ValueError) as exc:
            raise HTTPException(409, "Current portrait permission is required") from exc
    try:
        validate_premium_book_jobs(
            owner_id=owner, story_id=story_id,
            graph=draft.graph, manuscript=draft.manuscript, jobs=jobs,
        )
    except (PermissionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        store = configured_generated_art_store()
    except ValueError as exc:
        raise HTTPException(503, "Private illustration storage is unavailable") from exc
    try:
        pdf = await asyncio.to_thread(
            assemble_premium_book_pdf,
            store=store, owner_id=owner, story_id=story_id,
            title=draft.title, dedication=draft.dedication,
            graph=draft.graph, manuscript=draft.manuscript, jobs=jobs,
        )
    except (PermissionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(
        content=pdf, media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="little-legend-premium.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/stories/{story_id}/illustrations/book.pdf")
async def download_stored_illustrated_book(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Deliver a private editorial PDF only after all scene jobs complete."""
    import asyncio
    import os

    from app.little_legend.generated_art_store import (
        GeneratedArtS3Settings,
        S3GeneratedArtStore,
    )
    from app.little_legend.illustration_queue_store import list_owner_illustration_jobs
    from app.little_legend.stored_book_proof import assemble_stored_book_proof

    draft = await _owned_draft(story_id, owner)
    if draft.graph is None or draft.manuscript is None:
        raise HTTPException(409, "Complete manuscript is required")
    jobs = await list_owner_illustration_jobs(story_id=story_id, owner_id=owner)
    # Fail before loading any private object or credentials for incomplete jobs.
    from app.little_legend.writer_queue import JobStatus

    if any(job.premium_manifest_fingerprint for job in jobs):
        raise HTTPException(
            409, "Premium illustrations require a dedicated PDF assembler",
        )
    if not jobs or any(job.status != JobStatus.COMPLETED for job in jobs):
        raise HTTPException(409, "Illustrations are not all completed")
    try:
        settings = GeneratedArtS3Settings(
            endpoint_url=os.getenv("LITTLE_LEGEND_ART_S3_ENDPOINT", ""),
            bucket=os.getenv("LITTLE_LEGEND_ART_S3_BUCKET", ""),
            region=os.getenv("LITTLE_LEGEND_ART_S3_REGION", ""),
            access_key_id=os.getenv("LITTLE_LEGEND_ART_S3_ACCESS_KEY", ""),
            secret_access_key=os.getenv("LITTLE_LEGEND_ART_S3_SECRET_KEY", ""),
        )
    except ValueError as exc:
        raise HTTPException(503, "Private illustration storage is unavailable") from exc
    try:
        data = await asyncio.to_thread(
            assemble_stored_book_proof,
            store=S3GeneratedArtStore(settings),
            owner_id=owner, story_id=story_id,
            title=draft.title, dedication=draft.dedication,
            graph=draft.graph, manuscript=draft.manuscript, jobs=jobs,
        )
    except (PermissionError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(
        content=data, media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="little-legend-book.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/stories/{story_id}/manuscript.pdf")
async def download_manuscript_pdf(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Private editorial PDF of actual saved prose, not the scene outline."""
    draft = await _owned_draft(story_id, owner)
    if draft.manuscript is None:
        raise HTTPException(409, "Manuscript is not created")
    graph = draft.graph or build_graph(draft.scenes)
    try:
        data = render_manuscript_proof(
            title=draft.title, dedication=draft.dedication,
            graph=graph, manuscript=draft.manuscript,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(
        content=data, media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="little-legend-manuscript.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/api/stories/{story_id}/illustrated.pdf")
async def download_illustrated_book(
    story_id: int,
    payload: IllustratedBookRequest,
    owner: Annotated[int, Depends(_owner)],
):
    """Render an owner-scoped illustrated A5 PDF without persisting image bytes."""
    draft = await _owned_draft(story_id, owner)
    if draft.manuscript is None:
        raise HTTPException(409, "Manuscript is not created")
    graph = draft.graph or build_graph(draft.scenes)
    try:
        data = render_illustrated_proof(
            title=draft.title,
            dedication=draft.dedication,
            graph=graph,
            manuscript=draft.manuscript,
            illustrations=payload.decoded_images(),
            approved_scene_ids=payload.approved_scene_ids,
        )
    except (ValueError, PermissionError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="little-legend-illustrated.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/stories/{story_id}/proof.pdf")
async def story_proof(story_id: int, owner: Annotated[int, Depends(_owner)]):
    draft = await _owned_draft(story_id, owner)
    graph = draft.graph or build_graph(draft.scenes)
    data = render_print_proof(
        title=draft.title, hero=draft.hero, dedication=draft.dedication,
        city=draft.city, graph=graph,
    )
    return Response(
        content=data, media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="little-legend-proof.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/release-control", response_class=HTMLResponse)
async def release_control_center():
    """Public HTML shell; all book data requires signed Telegram auth."""
    from app.little_legend.release_control_center import RELEASE_CONTROL_HTML

    return HTMLResponse(
        RELEASE_CONTROL_HTML,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("", response_class=HTMLResponse)
async def studio():
    # The shell is public; all user data endpoints require signed Telegram initData.
    return HTMLResponse(STUDIO_HTML, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


STUDIO_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Little Legend · Story Director</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{font-family:system-ui,sans-serif;color:#23314a;background:#f5f6fc}
*{box-sizing:border-box}body{margin:0 auto;max-width:760px;padding:18px}
header{display:flex;justify-content:space-between;align-items:center}
h1{font-size:25px;margin:12px 0}h2{font-size:19px}
.card{background:white;border:1px solid #dce0ed;border-radius:17px;padding:17px;margin:12px 0}
label{display:block;font-size:13px;font-weight:600;margin:12px 0 5px}
input,textarea,select{width:100%;padding:12px;border:1px solid #cbd2e4;border-radius:10px;font:inherit}
textarea{min-height:76px;resize:vertical}
button{border:0;border-radius:11px;padding:12px 15px;background:#545ac7;color:white;font:inherit;cursor:pointer}
button.secondary{background:#e9ebfa;color:#323b80}
nav{display:flex;gap:7px;flex-wrap:wrap;margin:14px 0}
nav button{flex:1} .graph-node{border-left:4px solid #545ac7;padding:12px;margin:10px 0;background:#f0f1fc;border-radius:8px}.graph-arrow{text-align:center;color:#545ac7;font-weight:bold}.hidden{display:none}.scene{display:flex;align-items:center;gap:8px;margin:9px 0}
.scene span{min-width:25px;color:#626d85}.scene textarea{min-height:58px}
.note{font-size:13px;color:#677187}.error{color:#ad263a}

:root{--ink:#293149;--muted:#6b7492;--line:#e4e8f4;--shadow:0 14px 38px rgba(62,67,123,.08)}
body{background:radial-gradient(ellipse at top left,#e8efff 0,transparent 48%),linear-gradient(150deg,#f9f7ff,#f4f8ff);color:var(--ink);padding:18px 16px 110px;min-height:100vh}
header{background:rgba(255,255,255,.78);border:1px solid var(--line);border-radius:16px;padding:14px 16px;box-shadow:var(--shadow)}
h1{font-family:Georgia,serif;font-size:clamp(27px,6vw,37px);letter-spacing:-.6px;line-height:1.15;margin:25px 0 10px}
h2{font-family:Georgia,serif;font-size:22px;margin:0 0 12px}
.card{border-color:var(--line);box-shadow:var(--shadow);padding:21px;border-radius:20px}
input,textarea,select{background:#fcfdff;border:1px solid #d8dff0;outline:none}
input:focus,textarea:focus,select:focus{border-color:#8982d4;box-shadow:0 0 0 3px #e9e5ff}
button{background:linear-gradient(130deg,#6253b7,#516fc2);font-weight:650}
button:active{transform:scale(.98)}
button.secondary{background:#e9ecfb;color:#3e478b}
nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
nav button{font-size:13px;padding:12px 8px}
.hero-lead{color:var(--muted);line-height:1.6;max-width:520px}
.graph-node{border-left:4px solid #8571ca;background:#f8f8ff}
.note{line-height:1.55}
.consent-kicker{font-size:11px;letter-spacing:.13em;font-weight:800;color:#6553a9;margin-bottom:12px}
.consent-steps{display:flex;gap:8px;flex-wrap:wrap;margin:18px 0}
.consent-steps span{border-radius:50px;background:#f0f1f9;padding:9px 11px;font-size:11px;color:#69738d}
.consent-steps span.active{background:#6253b7;color:#fff}
.consent-promise{padding:17px;border:1px solid #c9d9d1;background:#f2faf6;border-radius:16px;line-height:1.6}
.consent-promise p{font-size:13px;margin-bottom:0}
.consent-details{border-bottom:1px solid var(--line);padding:15px 0}
.consent-details summary{cursor:pointer;font-weight:700}
.consent-check{display:flex;align-items:flex-start;gap:11px;font-size:13px;line-height:1.6;padding:12px 0}
.consent-check input{width:19px;height:19px;flex:none;margin:1px 0;accent-color:#6253b7}
#consentContinue{width:100%;margin:14px 0}
button:disabled{opacity:.5;cursor:not-allowed}
.photo-slots{display:grid;gap:12px;margin:20px 0}
.photo-slot{border:2px dashed #c9cde4;border-radius:16px;padding:21px;background:#fafaff}
.photo-slot p{font-size:13px;color:#69738d}
.photo-slot span{font-size:12px;color:#a04d5b;font-weight:700}
@media(min-width:600px){.photo-slots{grid-template-columns:1fr 1fr}}
@media(min-width:640px){nav{grid-template-columns:repeat(3,minmax(0,1fr))}}
</style></head><body>
<header><strong>✦ LITTLE LEGEND</strong><span>Story Director</span></header>
<h1>История, в которой ваш ребёнок — герой</h1>
<p class="hero-lead">Придумайте приключение за пару минут или станьте режиссёром каждой сцены. Личные детали необязательны.</p>
<div id="authError" class="error hidden" role="alert">Не удалось подтвердить вход. Закройте студию и откройте её заново кнопкой в Telegram-боте. Если ошибка повторяется, обратитесь в поддержку; ваши данные не отправлены.</div>
<div id="workspace" class="hidden">
<nav><a href="/little-legend/release-control" style="display:inline-block;padding:12px 16px;background:#545ac7;color:white;border-radius:12px;text-decoration:none;font-weight:700">✦ Контроль выпуска</a><button class="secondary" onclick="tab('idea')">01 · Идея</button><button class="secondary" onclick="tab('hero')">02 · Герой</button><button class="secondary" onclick="openDesign()">03 · Драматургия</button><button class="secondary" onclick="tab('scenes')">04 · Сцены</button><button class="secondary" onclick="openPrivacy()">Безопасность</button><button class="secondary" onclick="openPortrait()">Портрет</button><button class="secondary" onclick="openConsent()">05 · Согласие и фото</button><button class="secondary" onclick="openManuscriptQuality()">✦ Качество книги</button><button class="secondary" onclick="openArtReadiness()">✦ Иллюстрации</button><button class="secondary" onclick="openIdentity()">06 · Внешность</button><button class="secondary" onclick="openDirector()">07 · Стиль</button><button class="secondary" onclick="tab('edition')">08 · Издание</button></nav>
<section id="idea" class="card">
<h2>Ваша история</h2>
<label>Название</label><input id="title" maxlength="180">
<label>Жанр</label><select id="genre"><option>Научная фантастика</option><option>Фэнтези</option><option>Детектив</option><option>Приключения</option><option>Сказка на ночь</option></select>
<label>Завязка</label><textarea id="setup" maxlength="4000"></textarea>
<label>Интрига</label><textarea id="mystery" maxlength="4000"></textarea>
<label>Развязка</label><textarea id="ending" maxlength="4000"></textarea>
</section>
<section id="hero" class="card hidden"><h2>Главный герой</h2>
<label>Имя ребёнка</label><input id="heroName" maxlength="100">
<label>Привычки (необязательно)</label><textarea id="habits" maxlength="2000"></textarea>
<label>Любимые выражения (необязательно)</label><textarea id="phrases" maxlength="2000"></textarea>
<p class="note">Загрузка детских фотографий будет включена после добавления согласия родителей и защищённого хранилища.</p></section>
<section id="scenes" class="card hidden"><h2>Режиссёрская раскадровка</h2><p class="note">Изменяйте поворот в любой сцене. Автоматическая генерация графа появится на следующем этапе.</p><div id="sceneList"></div></section>
<section id="privacy" class="card hidden"><h2>Проверка безопасности · Little Legend</h2>
<p class="note">Это контроль готовности, а не подтверждение запуска обработки фотографий.</p>
<button onclick="openPrivacy()">Обновить проверку</button>
<p id="privacyStatus" class="note" role="status"></p>
<div id="privacyChecks" class="note"></div>
</section>
<section id="portrait" class="card hidden"><h2>Эталонный портрет · подготовка</h2>
<p class="note">Настройте будущий портрет. Загрузка фото и генерация пока отключены — изображения ребёнка не передаются.</p>
<label>Режим</label><select id="portraitMode" onchange="portraitModeChanged()"><option value="quick">Быстро</option><option value="director">Подробно</option></select>
<label>Стиль иллюстраций</label><input id="portraitStyle" maxlength="120" value="storybook">
<label>Одежда</label><input id="portraitOutfit" maxlength="250">
<div id="portraitAdvanced" class="hidden">
<label>Выражение лица</label><input id="portraitExpression" maxlength="120">
<label>Фон</label><input id="portraitBackground" maxlength="150">
<label>Кадрирование</label><select id="portraitFraming"><option value="head-and-shoulders">Плечевой портрет</option><option value="half-body">По пояс</option><option value="full-body">В полный рост</option></select>
<label>Освещение</label><input id="portraitLighting" maxlength="120">
<label>Чего избегать (каждое с новой строки)</label><textarea id="portraitAvoid"></textarea>
</div>
<label><input id="portraitApproved" type="checkbox" style="width:auto"> Я проверил(а) текстовые настройки портрета</label>
<button onclick="savePortrait()">Сохранить настройки</button><p id="portraitStatus" class="note" role="status"></p>
</section>
<section id="artReadiness" class="card hidden">
<h2>✦ Художественная подготовка</h2>
<p class="note">Проверка всех сцен и согласованности героя перед запуском платной генерации. Проверка ничего не генерирует и не списывает средства.</p>
<div id="artReadinessSummary" role="status" class="note"></div>
<div id="artReadinessBlockers"></div>
<div id="artReadinessScenes"></div>
<button class="secondary" onclick="openIdentity()">Проверить внешность героя →</button>
<button class="secondary" onclick="openManuscriptQuality()">К редакторскому контролю →</button>
</section>
<section id="manuscriptQuality" class="card hidden"><h2>✦ Редакторский контроль книги</h2><p class="note">Автоматическая проверка структуры и полноты. Ручная редактура обязательна.</p><div id="qualitySummary" role="status" class="note"></div><div id="qualityScenes"></div><button class="secondary" onclick="tab('scenes')">К сценам →</button></section>
<section id="consent" class="card hidden" aria-labelledby="consentHeading">
<div class="consent-kicker">✦ LITTLE LEGEND / ЗАЩИТА ДЕТСКИХ ДАННЫХ</div>
<h2 id="consentHeading">Фотографии ребёнка — только для вашей книги</h2>
<p class="note">Прежде чем перейти к конструктору, ознакомьтесь с условиями. Это отдельный этап, а не разрешение на автоматическую загрузку.</p>
<div class="consent-steps"><span class="active">01 · Условия</span><span>02 · Конструктор</span><span>03 · Проверка</span></div>
<div class="consent-promise"><strong>Как мы обращаемся с фотографиями</strong><p>Не продаём, не публикуем и не используем для рекламы или других заказов. Для создания книги может потребоваться временное защищённое хранение и обработка у указанных технических подрядчиков. Условия и сроки удаления должны быть раскрыты до запуска функции.</p></div>
<details class="consent-details"><summary>Полные условия использования</summary><p class="note" id="consentTerms"></p></details>
<details class="consent-details"><summary>Отдельное уведомление о фотографиях</summary><p class="note" id="consentPhotoNotice"></p></details>
<p class="note" id="consentVersion"></p>
<label class="consent-check"><input id="consentParentCheck" type="checkbox"> Я совершеннолетний родитель или законный представитель ребёнка и вправе предоставлять материалы.</label>
<label class="consent-check"><input id="consentTermsCheck" type="checkbox"> Я прочитал(а) и принимаю условия использования.</label>
<label class="consent-check"><input id="consentPhotoCheck" type="checkbox" disabled> Я отдельно согласен(на) на обработку фотографий только для создания заказанной книги. Сейчас функция недоступна до публикации окончательной политики.</label>
<button id="consentContinue" onclick="acceptConsent()" disabled>Подтвердить и продолжить →</button>
<button class="secondary" onclick="openPhotoConstructor()">Конструктор загрузки фотографий</button>
<button class="secondary" onclick="withdrawConsent()">Отозвать согласие на фотографии</button>
<p id="consentStatus" class="note" role="status" aria-live="polite"></p>
</section>
<section id="photoConstructor" class="card hidden" aria-labelledby="photoConstructorHeading">
<div class="consent-kicker">✦ LITTLE LEGEND / ПОРТРЕТ ГЕРОЯ</div>
<h2 id="photoConstructorHeading">Конструктор фотографий</h2>
<div class="consent-steps"><span>01 · Условия</span><span class="active">02 · Конструктор</span><span>03 · Проверка</span></div>
<p class="note">Загрузка в приватное R2-хранилище. Для фотографий ребёнка требуется отдельное согласие родителя. Файлы не публикуются.</p>
<div class="photo-slots"><div class="photo-slot"><strong>01 · Портрет</strong><p>Чёткое лицо, ровный свет, без других людей.</p><span>Приватное хранение</span></div><div class="photo-slot"><strong>02 · Дополнительный ракурс</strong><p>Необязательно. Помогает сохранить внешность героя.</p><span>Приватное хранение</span></div></div>
<div id="photoConsentNotice" class="note" role="status"></div><label><input id="photoParentConsent" type="checkbox"> Я родитель или законный представитель ребёнка и даю отдельное согласие на описанную обработку фотографий</label><button type="button" class="secondary" onclick="confirmPhotoConsent()">Подтвердить согласие на фото</button><button type="button" class="secondary" onclick="revokePhotoConsent()">Отозвать согласие на фото</button><label for="photoUploadInput">Выберите фотографию (JPEG, PNG или WebP, до 12 МБ)</label><input id="photoUploadInput" type="file" accept="image/jpeg,image/png,image/webp"><button type="button" onclick="uploadPhoto()">Загрузить фото приватно</button><p id="photoConstructorStatus" class="note" role="status"></p><div id="photoLibraryStatus" class="note" role="status"></div><div id="productionOverviewStatus" class="note" role="status"></div><label for="premiumGenre">Жанр иллюстраций</label><select id="premiumGenre"><option value="fairy_tale">Сказка</option><option value="adventure">Приключения</option><option value="epic_fantasy">Фэнтези</option><option value="detective">Детектив</option><option value="science_fiction">Научная фантастика</option></select><button type="button" onclick="startPremiumProduction()">Запустить персонализированные иллюстрации</button><button type="button" class="secondary" onclick="refreshProductionOverview()">Проверить готовность книги</button><button type="button" class="secondary" onclick="downloadCompletedBook()">Скачать готовую PDF-книгу</button><button type="button" class="secondary" onclick="sendCompletedBookToTelegram()">Отправить премиальную книгу в Telegram</button><button type="button" class="secondary" onclick="enableAutoBookDelivery()">Отправить книгу автоматически, когда будет готова</button><button type="button" class="secondary" onclick="refreshPhotoLibrary()">Обновить список загруженных фото</button>
<button class="secondary" onclick="openConsent()">← К условиям</button>
<button onclick="openIdentity()">Продолжить без фото →</button>
</section>
<section id="identity" class="card hidden"><h2>Визуальная библия героя</h2>
<p class="note">Зафиксируйте внешность ребёнка. При наличии согласия фотографии сохраняются приватно.</p>
<label>Режим</label><select id="identityMode" onchange="identityMode()"><option value="quick">Быстро</option><option value="director">Подробно</option></select>
<label>Волосы</label><input id="identityHair" maxlength="200">
<label>Глаза</label><input id="identityEyes" maxlength="200">
<div id="identityAdvanced" class="hidden">
<label>Черты лица</label><textarea id="identityFace" maxlength="300"></textarea>
<label>Пропорции</label><textarea id="identityProportions" maxlength="300"></textarea>
<label>Неизменные приметы (каждая с новой строки)</label><textarea id="identityFixed"></textarea>
<label>Что нельзя менять (каждое с новой строки)</label><textarea id="identityForbidden"></textarea>
</div>
<label><input id="identityReviewed" type="checkbox" style="width:auto"> Я проверил(а) описание внешности</label>
<p class="note">Это не согласие на обработку фото. Фотофункции будут доступны только после отдельного защищённого процесса согласия.</p>
<button class="secondary" onclick="saveIdentity()">Сохранить внешность</button><p id="identityStatus" class="note"></p></section>
<section id="design" class="card hidden"><h2>Душа вашей истории</h2>
<p class="note">Быстро: можно пропустить. Подробно: задайте эмоциональную арку героя.</p>
<label>Режим драматургии</label><select id="designMode" onchange="designMode()"><option value="quick">Быстро</option><option value="director">Подробно</option></select>
<div id="designAdvanced" class="hidden">
<label>Желание героя</label><textarea id="desire" maxlength="1000"></textarea>
<label>Чему он научится</label><textarea id="need" maxlength="1000"></textarea>
<label>Что поставлено на карту</label><textarea id="stakes" maxlength="1000"></textarea>
<label>Решающий выбор героя</label><textarea id="decisive_choice" maxlength="1000"></textarea>
<label>Как он изменится</label><textarea id="transformation" maxlength="1000"></textarea>
<label>Главная тема</label><input id="theme" maxlength="300">
<label>Повторяющийся символ</label><input id="recurring_symbol" maxlength="300">
<label>Чего не должно быть в истории</label><textarea id="emotional_safety_note" maxlength="600"></textarea>
</div>
<button class="secondary" onclick="saveDesign()">Сохранить драматургию</button><p id="designStatus" class="note"></p>
<p id="designTips" class="note"></p>
</section>
<section id="graph" class="card hidden"><h2>Story Graph · причинно-следственная карта</h2><p class="note">Это линейный каркас сюжета. Для изменения содержания редактируйте сцены, затем сохраняйте черновик.</p><div id="graphList"></div><p id="graphReport" class="note"></p><button onclick="saveGraph()">Сохранить режиссуру</button> <button class="secondary" onclick="showGraph()">Обновить карту</button><p id="graphStatus" class="note"></p></section>
<section id="director" class="card hidden"><h2>Настройки истории</h2>
<p class="note">Быстрый режим — минимум действий. Подробный — управление творческими параметрами.</p>
<label>Режим</label><select id="creativeMode" onchange="directorMode()"><option value="quick">Быстро</option><option value="director">Подробно</option></select>
<label>Возраст (необязательно)</label><input id="childAge" type="number" min="0" max="17">
<div id="advancedControls" class="hidden">
<label>Тон</label><select id="tone"><option value="balanced">Приключенческий</option><option value="gentle">Мягкий</option><option value="epic">Эпический</option></select>
<label>Свобода AI</label><select id="freedom"><option value="balanced">Сбалансированная</option><option value="strict">Строго по замыслу</option><option value="creative">Творческая</option></select>
<label>Объём</label><select id="length"><option value="standard">Стандартный</option><option value="short">Короткий</option><option value="long">Длинный</option></select>
<label>Стиль рисунков</label><select id="artStyle"><option value="storybook">Книжный</option><option value="watercolor">Акварель</option><option value="cinematic">Кинематографический</option><option value="pencil">Карандаш</option><option value="gouache">Гуашь</option></select>
<label>Описание внешности ребёнка</label><textarea id="appearance" maxlength="1200"></textarea>
<label>Неизменные визуальные приметы</label><textarea id="visualNotes" maxlength="1200"></textarea>
</div>
<p class="note">Фотографии пока не принимаются. Для фотопохожести потребуются согласие родителя и утверждение контрольного портрета.</p>
<button class="secondary" onclick="saveDirector()">Сохранить настройки</button><p id="directorStatus" class="note"></p>
</section>
<section id="edition" class="card hidden"><h2>Персональное издание</h2>
<label>Посвящение</label><textarea id="dedication" maxlength="1000"></textarea>
<label>Город выпуска</label><input id="city" maxlength="100">
<p class="note">Авторство, год и номер экземпляра будут оформлены в финальном PDF.</p>
<h3>Иллюстрированная книга · редакционный PDF</h3>
<p class="note">После создания и проверки текста выберите по одному собственному изображению для каждой сцены, в порядке глав. Изображения не сохраняются на сервере. Это редакционный PDF, не типографский оригинал. Не загружайте фотографии ребёнка.</p>
<label>Иллюстрации JPEG/PNG, по порядку сцен</label>
<input id="bookImages" type="file" accept="image/png,image/jpeg" multiple>
<label><input id="bookImagesApproved" type="checkbox" style="width:auto"> Я имею право использовать эти иллюстрации и проверил(а) их соответствие сценам</label>
<button onclick="downloadIllustratedBook()">Скачать книгу с иллюстрациями</button>
<p id="bookExportStatus" class="note" role="status"></p>
</section>
<div class="card"><button class="secondary" onclick="openDirector()">Настройки</button> <button class="secondary" onclick="showGraph()">Посмотреть граф</button> <button class="secondary" onclick="proof()">PDF-макет A5</button><p class="note">PDF содержит план сцен, а не готовую книгу для печати.</p><button onclick="save()">Сохранить черновик</button> <button class="secondary" onclick="fresh()">Новая книга</button><p id="status" class="note"></p></div>
<div class="card"><h2>Мои книги</h2><div id="books"></div></div>
</div>
<script>
const tg=window.Telegram?.WebApp;tg?.ready();tg?.expand();
const auth=tg?.initData || '';let storyId=null;let activeGraph=null;let saving=false;
const fields=['title','genre','setup','mystery','ending','habits','phrases','dedication','city'];
const defaults=['Знакомство с героем','Необычное событие','Первый союзник','Тайное послание','Первая загадка','Опасная находка','Неожиданный поворот','Испытание дружбы','Разгадка тайны','План спасения','Главное испытание','Развязка и новая тайна'];
const $=id=>document.getElementById(id);
function tab(id){['idea','hero','scenes','edition','graph','director','design','identity','artReadiness','manuscriptQuality','consent','photoConstructor','portrait','privacy'].forEach(x=>$(x).classList.toggle('hidden',x!==id))}
function drawScenes(items){$('sceneList').replaceChildren();items.forEach((value,i)=>{let row=document.createElement('div');row.className='scene';let n=document.createElement('span');n.textContent=i+1;let t=document.createElement('textarea');t.maxLength=4000;t.value=value;t.dataset.scene=i;row.append(n,t);$('sceneList').append(row)})}
function collect(){let obj={};fields.forEach(k=>obj[k]=$(k).value);obj.hero=$('heroName').value;obj.scenes=[...document.querySelectorAll('[data-scene]')].map(x=>x.value);return obj}
function fill(data){fields.forEach(k=>$(k).value=data[k]||'');$('heroName').value=data.hero||'Оля';drawScenes(data.scenes||defaults)}
function authRejected(){ $('authError').classList.remove('hidden'); $('workspace').classList.add('hidden'); }
async function api(path,method='GET',data){
 if(!auth){authRejected();throw Error('Откройте студию заново через Telegram-бота')}
 let r;
 try{r=await fetch('/little-legend/api'+path,{method,headers:{Authorization:'tma '+auth,'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data),cache:'no-store'})}
 catch(e){throw Error('Нет соединения с сервером. Проверьте интернет и повторите действие')}
 if(r.status===401){authRejected();throw Error('Сессия Telegram не подтверждена. Закройте студию и откройте заново через бота')}
 if(!r.ok){throw Error('Сервер вернул HTTP '+r.status)}
 return r.json()
}
async function load(){let books=await api('/stories');$('books').replaceChildren();books.forEach(b=>{let button=document.createElement('button');button.className='secondary';button.style.margin='4px';button.textContent=b.title+' · '+b.hero;button.onclick=async()=>{try{fill(await api('/stories/'+b.id));storyId=b.id;$('status').textContent='Черновик открыт'}catch(e){$('status').textContent=e.message}};$('books').append(button)})}
async function save(){
 if(saving)return;
 saving=true;
 try{
  let data=collect();
  if(!data.title.trim()||!data.hero.trim())throw Error('Укажите название и имя героя');
  $('status').textContent='Сохраняем черновик…';
  const result=await api(storyId?'/stories/'+storyId:'/stories',storyId?'PUT':'POST',data);
  storyId=storyId||result.id;
  $('status').textContent='Черновик сохранён';
  try{await load()}catch(e){$('status').textContent='Черновик сохранён, но список книг не обновился: '+e.message}
 }catch(e){$('status').textContent='Ошибка сохранения: '+e.message}
 finally{saving=false}
}
async function showGraph(){try{
if(!storyId){$('status').textContent='Сначала сохраните книгу';return}
const result=await api('/stories/'+storyId+'/graph');activeGraph=result.graph;
$('graphList').replaceChildren();
activeGraph.nodes.forEach((node,i)=>{
const card=document.createElement('div');card.className='graph-node';
const title=document.createElement('strong');title.textContent='Акт '+node.act+' · Сцена '+node.order;
card.append(title);
const fields=[['title','Название'],['summary','Что происходит'],['goal','Цель'],['conflict','Препятствие'],['consequence','Последствие'],['illustration_prompt','Идея иллюстрации']];
fields.forEach(([key,label])=>{
const caption=document.createElement('label');caption.textContent=label;
const input=document.createElement(key==='title'?'input':'textarea');
input.value=node[key]||'';input.maxLength=key==='summary'?4000:key==='illustration_prompt'?2000:key==='title'?160:1000;
input.addEventListener('input',()=>{node[key]=input.value});
card.append(caption,input);
});
const lockLabel=document.createElement('label');lockLabel.textContent='Защитить эту сцену от автоматических изменений ';
const lock=document.createElement('input');lock.type='checkbox';lock.checked=node.locked;lock.style.width='auto';lock.addEventListener('change',()=>{node.locked=lock.checked});lockLabel.append(lock);card.append(lockLabel);
$('graphList').append(card);
if(i<activeGraph.nodes.length-1){const arrow=document.createElement('div');arrow.className='graph-arrow';arrow.textContent='↓';$('graphList').append(arrow)}
});
const audit=result.editorial;
$('graphReport').textContent='Редакторский индекс: '+audit.score+'/100 · Замечаний: '+audit.issues.length+' · '+audit.issues.slice(0,3).map(x=>x.message).join('; ');
tab('graph')
}catch(e){$('status').textContent=e.message}}
async function saveGraph(){try{
if(!storyId||!activeGraph)throw Error('Сначала откройте граф');
const result=await api('/stories/'+storyId+'/graph','PUT',activeGraph);
drawScenes(activeGraph.nodes.slice().sort((a,b)=>a.order-b.order).map(x=>x.summary));
$('graphStatus').textContent='Сохранено · редакторский индекс '+result.editorial.score+'/100';
}catch(e){$('graphStatus').textContent='Ошибка: '+e.message}}
async function downloadIllustratedBook(){
 const status=$('bookExportStatus');status.textContent='Проверка книги…';
 try{
  if(!storyId)throw Error('Сначала сохраните книгу');
  if(!$('bookImagesApproved').checked)throw Error('Подтвердите права и проверку иллюстраций');
  const story=await api('/stories/'+storyId);
  const scenes=(story.graph?.nodes||story.scenes.map((_,i)=>({id:'scene_'+(i+1),order:i+1}))).slice().sort((a,b)=>a.order-b.order);
  const files=[...$('bookImages').files];
  if(files.length!==scenes.length)throw Error('Нужно '+scenes.length+' изображений, выбрано '+files.length);
  const illustrations={};
  for(let i=0;i<files.length;i++){
   const file=files[i];
   if(!['image/png','image/jpeg'].includes(file.type)||file.size>12*1024*1024||file.size===0)throw Error('Недопустимый формат или размер файла '+(i+1));
   const bytes=new Uint8Array(await file.arrayBuffer());
   let binary='';for(let offset=0;offset<bytes.length;offset+=8192){binary+=String.fromCharCode(...bytes.subarray(offset,offset+8192))}
   illustrations[scenes[i].id]=btoa(binary);
  }
  const r=await fetch('/little-legend/api/stories/'+storyId+'/illustrated.pdf',{
   method:'POST',headers:{Authorization:'tma '+auth,'Content-Type':'application/json'},
   body:JSON.stringify({illustrations,approved_scene_ids:scenes.map(x=>x.id)})
  });
  if(!r.ok){let detail=await r.json().catch(()=>({}));throw Error(detail.detail||'PDF HTTP '+r.status)}
  const blob=await r.blob();const url=URL.createObjectURL(blob);
  const link=document.createElement('a');link.href=url;link.download='little-legend-illustrated.pdf';link.click();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
  status.textContent='Редакционная книга скачана';
 }catch(e){status.textContent='Ошибка: '+e.message}
}
async function proof(){try{if(!storyId){$('status').textContent='Сначала сохраните книгу';return}const r=await fetch('/little-legend/api/stories/'+storyId+'/proof.pdf',{headers:{Authorization:'tma '+auth}});if(!r.ok)throw Error('PDF HTTP '+r.status);const blob=await r.blob();const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='little-legend-proof.pdf';a.click();setTimeout(()=>URL.revokeObjectURL(url),60000)}catch(e){$('status').textContent=e.message}}
async function openPrivacy(){tab('privacy');if(!storyId){$('privacyStatus').textContent='Сначала сохраните книгу';return}try{const x=await api('/stories/'+storyId+'/privacy-readiness');$('privacyStatus').textContent=x.launch.photo_upload_enabled?'Фото доступны':'Фото недоступны: безопасность и юридические условия ещё не подтверждены';const c=$('privacyChecks');c.replaceChildren();Object.entries(x.launch.checks).forEach(([key,ok])=>{const line=document.createElement('p');line.textContent=(ok?'✓ ':'○ ')+key.replaceAll('_',' ');c.append(line)});x.portrait.blockers.forEach(reason=>{const line=document.createElement('p');line.textContent='• '+reason;c.append(line)})}catch(e){$('privacyStatus').textContent='Ошибка: '+e.message}}
let portraitDraft=null;
function portraitModeChanged(){$('portraitAdvanced').classList.toggle('hidden',$('portraitMode').value!=='director')}
async function openPortrait(){tab('portrait');if(!storyId){$('portraitStatus').textContent='Сначала сохраните книгу';return}try{const x=await api('/stories/'+storyId+'/portrait');portraitDraft=x.plan;const p=x.plan;$('portraitMode').value=p.mode;$('portraitStyle').value=p.style;$('portraitOutfit').value=p.preferred_outfit;$('portraitExpression').value=p.expression;$('portraitBackground').value=p.background;$('portraitFraming').value=p.framing;$('portraitLighting').value=p.lighting;$('portraitAvoid').value=p.avoid.join(String.fromCharCode(10));$('portraitApproved').checked=p.parent_description_approved;portraitModeChanged();$('portraitStatus').textContent=x.preflight.blockers.join(' · ')}catch(e){$('portraitStatus').textContent='Ошибка: '+e.message}}
async function savePortrait(){try{if(!storyId)throw Error('Сначала сохраните книгу');const p={mode:$('portraitMode').value,style:$('portraitStyle').value,preferred_outfit:$('portraitOutfit').value,expression:$('portraitExpression').value,background:$('portraitBackground').value,framing:$('portraitFraming').value,lighting:$('portraitLighting').value,avoid:$('portraitAvoid').value.split(String.fromCharCode(10)).map(x=>x.trim()).filter(Boolean).slice(0,12),parent_description_approved:$('portraitApproved').checked,reference_photo_reviewed:false};const x=await api('/stories/'+storyId+'/portrait','PUT',p);$('portraitStatus').textContent='Настройки сохранены. '+x.preflight.blockers.join(' · ')}catch(e){$('portraitStatus').textContent='Ошибка: '+e.message}}
function consentChecksChanged(){$('consentContinue').disabled=!($('consentTermsCheck').checked&&$('consentParentCheck').checked)}
$('consentTermsCheck').addEventListener('change',consentChecksChanged);
$('consentParentCheck').addEventListener('change',consentChecksChanged);
const qualityLabels={CHAPTER_MISSING:'Глава отсутствует',CHAPTER_TOO_SHORT:'Слишком короткая глава',CHAPTER_TOO_LONG:'Слишком длинная глава',SENTENCE_VARIETY_REVIEW:'Проверьте предложения',PARAGRAPH_STRUCTURE_REVIEW:'Добавьте абзацы',CHAPTER_NOT_APPROVED:'Глава не утверждена',REPEATED_CHAPTER_OPENING:'Повторяется начало',PARENT_APPROVAL_REQUIRED:'Нужно утверждение родителя',UNEXPECTED_CHAPTER:'Лишняя глава'};
async function openArtReadiness(){tab('artReadiness');$('artReadinessScenes').replaceChildren();$('artReadinessBlockers').replaceChildren();if(!storyId){$('artReadinessSummary').textContent='Сначала сохраните книгу';return}try{const report=await api('/stories/'+storyId+'/art-readiness');$('artReadinessSummary').textContent='Сцен готово: '+report.scenes_ready+'/'+report.scenes_total+' · '+(report.ready?'Можно передавать на ручную проверку перед генерацией':'Есть блокирующие замечания');report.blockers.forEach(message=>{const line=document.createElement('p');line.className='note error';line.textContent='• '+message;$('artReadinessBlockers').append(line)});report.scenes.forEach(scene=>{const card=document.createElement('div');card.className='graph-node';const heading=document.createElement('strong');heading.textContent='Сцена '+scene.order+' · '+(scene.ready?'Подготовлена':'Требует внимания');card.append(heading);const details=document.createElement('p');details.className='note';details.textContent=scene.blockers.length?scene.blockers.join(' · '):'Описание проверено · '+scene.prompt_chars+' символов';card.append(details);$('artReadinessScenes').append(card)})}catch(e){$('artReadinessSummary').textContent='Ошибка проверки: '+e.message}}
async function openManuscriptQuality(){tab('manuscriptQuality');$('qualityScenes').replaceChildren();if(!storyId){$('qualitySummary').textContent='Сначала сохраните книгу';return}try{const report=await api('/stories/'+storyId+'/manuscript-quality');$('qualitySummary').textContent='Сцен: '+report.completed_scenes+'/'+report.scene_count+' · Слов: '+report.total_words+' · '+(report.ready_for_editorial_human_review?'Готово к ручной редактуре':'Есть замечания');report.scenes.forEach(scene=>{const card=document.createElement('div');card.className='graph-node';const title=document.createElement('strong');title.textContent='Сцена '+scene.order+' · '+scene.word_count+' слов';card.append(title);const note=document.createElement('p');note.className='note';note.textContent=scene.codes.length?scene.codes.map(code=>qualityLabels[code]||code).join(' · '):'Замечаний нет';card.append(note);$('qualityScenes').append(card)})}catch(e){$('qualitySummary').textContent='Ошибка проверки: '+e.message}}
async function openConsent(){tab('consent');$('consentContinue').disabled=true;$('consentTermsCheck').checked=false;$('consentParentCheck').checked=false;$('consentPhotoCheck').checked=false;if(!storyId){$('consentStatus').textContent='Сначала сохраните книгу';return}try{const x=await api('/stories/'+storyId+'/consent');$('consentTerms').textContent=x.terms;$('consentPhotoNotice').textContent=x.photo_notice;$('consentVersion').textContent='Версия условий: '+x.status.version;$('consentStatus').textContent=x.status.terms_accepted?'Условия ранее приняты. Для перехода подтвердите их повторно.':'Прочитайте условия и подтвердите два обязательных пункта.'}catch(e){$('consentStatus').textContent='Ошибка: '+e.message}}
async function openPhotoConstructor(){tab('photoConstructor');if(!storyId){$('photoConstructorStatus').textContent='Сначала сохраните книгу';return}try{const x=await api('/stories/'+storyId+'/consent');if(!x.status.terms_accepted){$('photoConstructorStatus').textContent='Сначала примите условия и подтвердите статус родителя.';tab('consent');return}await refreshPhotoConsent();await refreshPhotoLibrary()}catch(e){$('photoConstructorStatus').textContent='Ошибка: '+e.message}}
let currentPhotoNotice='';
async function refreshPhotoConsent(){
 const result=await api('/stories/'+storyId+'/photo-consent');
 currentPhotoNotice=result.notice||'';
 $('photoConsentNotice').textContent=result.available?(result.active?'Согласие на фотографии подтверждено. Можно загружать фото.':result.notice):'Загрузка недоступна: администратор ещё не настроил уведомление об обработке фото.';
 $('photoConstructorStatus').textContent=result.active?'Готово к загрузке':'Для загрузки сначала подтвердите отдельное согласие.';
}
async function confirmPhotoConsent(){
 const status=$('photoConstructorStatus');
 if(!storyId||!currentPhotoNotice){status.textContent='Уведомление о фотографиях пока недоступно';return}
 if(!$('photoParentConsent').checked){status.textContent='Подтвердите полномочия родителя и согласие';return}
 try{
  await api('/stories/'+storyId+'/photo-consent','POST',{parent_authorized:true,accepted_notice:currentPhotoNotice});
  await refreshPhotoConsent();
 }catch(e){status.textContent='Не удалось сохранить согласие: '+e.message}
}
async function revokePhotoConsent(){
 const status=$('photoConstructorStatus');
 if(!storyId)return;
 try{
  await api('/stories/'+storyId+'/photo-consent','DELETE');
  $('photoParentConsent').checked=false;
  await refreshPhotoConsent();
  status.textContent='Согласие отозвано. Фото поставлены в очередь удаления.';
 }catch(e){status.textContent='Ошибка отзыва: '+e.message}
}
async function startPremiumProduction(){
 const status=$('productionOverviewStatus');
 if(!storyId){status.textContent='Сначала сохраните книгу';return}
 status.textContent='Проверяем рукопись, согласия, фотографии и бюджет…';
 try{
  const result=await api('/stories/'+storyId+'/illustrations/premium-auto-queue','POST',{
   genre:$('premiumGenre').value
  });
  status.textContent='В очередь поставлено '+result.job_count+' персонализированных иллюстраций. Ожидайте завершения фоновой обработки.';
 }catch(e){status.textContent='Запуск невозможен: '+e.message}
}
async function refreshProductionOverview(){
 if(!storyId)return;
 const result=await api('/stories/'+storyId+'/production-overview');
 const summary=result.illustration_status_counts;
 $('productionOverviewStatus').textContent='Сценарий: '+(result.has_graph?'готов':'не готов')
  +' · Рукопись: '+(result.has_manuscript?'готова':'не готова')
  +' · Фото: '+result.photo_count
  +' · Иллюстрации: '+JSON.stringify(summary)
  +(result.premium_batch?' · '+result.premium_progress.message+' ('+result.premium_progress.completed+'/'+result.premium_progress.total+')':'')
  +(result.pdf_ready?' · PDF можно скачать':' · PDF пока не готова: '+result.pdf_blocker);
 return result;
}
async function enableAutoBookDelivery(){
 try{
  if(!storyId)throw Error('Сначала сохраните книгу');
  const result=await api('/stories/'+storyId+'/illustrations/auto-delivery','POST');
  $('productionOverviewStatus').textContent=result.status==='reserved'
   ?'Автоматическая доставка включена. Книга придёт в этот Telegram после завершения.'
   :'Доставка уже зарегистрирована: '+result.status;
 }catch(e){$('productionOverviewStatus').textContent='Автодоставка: '+e.message}
}
async function sendCompletedBookToTelegram(){
 try{
  const result=await refreshProductionOverview();
  if(!result.premium_batch||!result.pdf_ready)
   throw Error(result.pdf_blocker||'Премиальная книга ещё не готова');
  const sent=await api('/stories/'+storyId+'/illustrations/send-premium-book','POST');
  $('productionOverviewStatus').textContent=sent.status==='confirmed'
   ?'Книга отправлена в ваш Telegram'
   :'Отправка уже зарегистрирована: '+sent.status+'. Проверьте Telegram';
 }catch(e){$('productionOverviewStatus').textContent='Доставка: '+e.message}
}
async function downloadCompletedBook(){
 try{
  const result=await refreshProductionOverview();
  if(!result.pdf_ready)throw Error(result.pdf_blocker||'PDF пока не готова');
  const r=await fetch(result.pdf_path,{headers:{Authorization:'tma '+auth},cache:'no-store'});
  if(r.status===401){authRejected();throw Error('Повторно откройте студию через Telegram')}
  if(!r.ok)throw Error('PDF пока недоступна: HTTP '+r.status);
  const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');
  a.href=url;a.download='little-legend-book.pdf';a.click();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
 }catch(e){$('productionOverviewStatus').textContent='Ошибка: '+e.message}
}
async function refreshPhotoLibrary(){
 if(!storyId)return;
 const result=await api('/stories/'+storyId+'/photos');
 const count=result.count||0;
 $('photoLibraryStatus').textContent=count
  ?'Сохранено фотографий: '+count+'. Приватные идентификаторы: '+result.photos.map(p=>p.asset_id).join(', ')
  :'Загруженных фотографий пока нет.';
}
async function uploadPhoto(){
 const status=$('photoConstructorStatus'),file=$('photoUploadInput').files[0];
 if(!storyId){status.textContent='Сначала сохраните книгу';return}
 if(!file){status.textContent='Выберите фотографию';return}
 if(!['image/jpeg','image/png','image/webp'].includes(file.type)||file.size>12*1024*1024){status.textContent='Допустимы JPEG, PNG и WebP до 12 МБ';return}
 if(!auth){authRejected();return}
 status.textContent='Загружаем приватно…';
 try{
  const r=await fetch('/little-legend/api/stories/'+storyId+'/photos',{method:'POST',headers:{Authorization:'tma '+auth,'Content-Type':file.type},body:file,cache:'no-store'});
  if(r.status===401){authRejected();throw Error('Повторно откройте студию через Telegram')}
  if(r.status===403)throw Error('Сначала подтвердите отдельное согласие на фото в конструкторе');
  if(!r.ok)throw Error('Не удалось загрузить фото (HTTP '+r.status+')');
  const result=await r.json();
  status.textContent='Фото сохранено приватно. Код: '+result.asset_id;
  await refreshPhotoLibrary();
  $('photoUploadInput').value='';
 }catch(e){status.textContent=e.message}
}
async function acceptConsent(){try{if(!storyId)throw Error('Сначала сохраните книгу');if(!$('consentTermsCheck').checked||!$('consentParentCheck').checked)throw Error('Подтвердите оба обязательных пункта');const decision={accept_terms:true,declare_parental_authority:true,consent_to_child_photos:false};const x=await api('/stories/'+storyId+'/consent','POST',decision);if(!x.status.terms_accepted)throw Error('Согласие не подтверждено сервером');$('consentStatus').textContent='Условия сохранены. Открываем безопасный конструктор.';await openPhotoConstructor()}catch(e){$('consentStatus').textContent='Ошибка: '+e.message}}
async function withdrawConsent(){try{if(!storyId)throw Error('Сначала сохраните книгу');const result=await api('/stories/'+storyId+'/consent/withdraw','POST',{});$('consentPhotoCheck').checked=false;$('consentStatus').textContent='Согласие отозвано. Приватных файлов поставлено на удаление: '+result.private_assets_queued_for_erasure+'. Физическое удаление ещё не подтверждено.'}catch(e){$('consentStatus').textContent='Ошибка: '+e.message}}
let activeIdentity=null;
function identityMode(){$('identityAdvanced').classList.toggle('hidden',$('identityMode').value!=='director')}
function identityLines(id){return $(id).value.split(String.fromCharCode(10)).map(x=>x.trim()).filter(Boolean).slice(0,12)}
async function openIdentity(){tab('identity');if(!storyId){$('identityStatus').textContent='Сначала сохраните книгу';return}try{const result=await api('/stories/'+storyId+'/identity');activeIdentity=result.identity;const x=activeIdentity.identity;$('identityMode').value=x.mode;$('identityHair').value=x.hair;$('identityEyes').value=x.eyes;$('identityFace').value=x.face;$('identityProportions').value=x.proportions;$('identityFixed').value=x.fixed_details.join(String.fromCharCode(10));$('identityForbidden').value=x.forbidden_changes.join(String.fromCharCode(10));$('identityReviewed').checked=x.parent_reviewed_description;identityMode();$('identityStatus').textContent=result.review.warnings.join(' · ')}catch(e){$('identityStatus').textContent=e.message}}
async function saveIdentity(){try{if(!storyId||!activeIdentity)throw Error('Сначала откройте настройки');const x=activeIdentity.identity;x.mode=$('identityMode').value;x.hair=$('identityHair').value;x.eyes=$('identityEyes').value;x.face=$('identityFace').value;x.proportions=$('identityProportions').value;x.fixed_details=identityLines('identityFixed');x.forbidden_changes=identityLines('identityForbidden');x.parent_reviewed_description=$('identityReviewed').checked;const result=await api('/stories/'+storyId+'/identity','PUT',activeIdentity);$('identityStatus').textContent='Сохранено. '+result.review.warnings.join(' · ')}catch(e){$('identityStatus').textContent='Ошибка: '+e.message}}
const designKeys=['desire','need','stakes','decisive_choice','transformation','theme','recurring_symbol','emotional_safety_note'];
function designMode(){$('designAdvanced').classList.toggle('hidden',$('designMode').value!=='director')}
async function openDesign(){tab('design');if(!storyId){$('designStatus').textContent='Сначала сохраните черновик';return}try{const result=await api('/stories/'+storyId+'/design');designKeys.forEach(k=>$(k).value=result.design[k]||'');$('designMode').value=designKeys.some(k=>result.design[k])?'director':'quick';designMode();$('designTips').textContent=result.guidance.audience_guidance+' · '+result.guidance.missing_arc_elements.length+' элементов арки ещё не заполнены'}catch(e){$('designStatus').textContent=e.message}}
async function saveDesign(){try{if(!storyId)throw Error('Сначала сохраните черновик');const data={};designKeys.forEach(k=>data[k]=$(k).value);await api('/stories/'+storyId+'/design','PUT',data);$('designStatus').textContent='Драматургия сохранена'}catch(e){$('designStatus').textContent=e.message}}
function directorMode(){$('advancedControls').classList.toggle('hidden',$('creativeMode').value!=='director')}
async function openDirector(){tab('director');if(!storyId)return;try{let b=(await api('/stories/'+storyId+'/blueprint')).blueprint;$('creativeMode').value=b.controls.mode;$('childAge').value=b.controls.age??'';$('tone').value=b.controls.tone;$('freedom').value=b.controls.creative_freedom;$('length').value=b.controls.story_length;$('artStyle').value=b.controls.illustration_style;$('appearance').value=b.characters[0]?.appearance||'';$('visualNotes').value=b.characters[0]?.visual_identity_notes||'';directorMode()}catch(e){$('directorStatus').textContent=e.message}}
async function saveDirector(){try{if(!storyId)throw Error('Сначала сохраните книгу');let b=(await api('/stories/'+storyId+'/blueprint')).blueprint;b.controls.mode=$('creativeMode').value;b.controls.age=$('childAge').value===''?null:Number($('childAge').value);b.controls.tone=$('tone').value;b.controls.creative_freedom=$('freedom').value;b.controls.story_length=$('length').value;b.controls.illustration_style=$('artStyle').value;if(!b.characters.length)b.characters=[{name:$('heroName').value,role:'hero'}];b.characters[0].appearance=$('appearance').value;b.characters[0].visual_identity_notes=$('visualNotes').value;await api('/stories/'+storyId+'/blueprint','PUT',b);$('directorStatus').textContent='Настройки сохранены'}catch(e){$('directorStatus').textContent=e.message}}
function fresh(){storyId=null;fill({title:'Новая история',hero:'Оля',genre:'Научная фантастика',scenes:defaults});$('status').textContent='Новый черновик — сохраните его'}
fresh();if(auth){$('workspace').classList.remove('hidden');load().catch(e=>$('status').textContent='Не удалось загрузить книги: '+e.message)}else{authRejected()}
</script></body></html>"""


@router.get("/api/stories/{story_id}/production-readiness")
async def read_production_readiness(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Show private, actionable production blockers without exposing child text."""
    from app.little_legend.owned_production import load_owned_production

    try:
        production = await load_owned_production(owner_id=owner, story_id=story_id)
    except PermissionError as exc:
        raise HTTPException(404, "Story production not found") from exc
    return production.readiness().model_dump(mode="json")


@router.get("/api/stories/{story_id}/release-status")
async def read_release_status(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Owner-only delivery state, with no PDF bytes or child manuscript."""
    from app.little_legend.release_manifest_store import get_release_manifest

    await _owned_draft(story_id, owner)
    manifest = await get_release_manifest(owner_id=owner, story_id=story_id)
    if manifest is None:
        return {"status": "not_sealed", "story_id": story_id}
    return {
        "story_id": story_id,
        "status": manifest.status.value,
        "telegram_message_id": manifest.telegram_message_id,
    }


@router.get("/api/stories/{story_id}/delivery-diagnosis")
async def read_delivery_diagnosis(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Owner-only read-only reconciliation; never dispatches Telegram messages."""
    from app.little_legend.delivery_reconciliation import diagnose_delivery

    await _owned_draft(story_id, owner)
    try:
        result = await diagnose_delivery(owner_id=owner, story_id=story_id)
    except PermissionError as exc:
        raise HTTPException(404, "Release not found") from exc
    return {
        "story_id": result.story_id,
        "action": result.action.value,
        "effect_status": result.effect_status.value if result.effect_status else None,
        "manifest_status": result.manifest_status.value if result.manifest_status else None,
        "telegram_message_id": result.telegram_message_id,
    }


@router.post("/api/stories/{story_id}/delivery-reconcile")
async def reconcile_confirmed_delivery(
    story_id: int, owner: Annotated[int, Depends(_owner)],
):
    """Repair a confirmed Neon projection only; never send or retry a PDF."""
    from app.little_legend.delivery_reconciliation import repair_confirmed_projection

    await _owned_draft(story_id, owner)
    try:
        result = await repair_confirmed_projection(owner_id=owner, story_id=story_id)
    except PermissionError as exc:
        raise HTTPException(404, "Release not found") from exc
    return {
        "story_id": result.story_id,
        "action": result.action.value,
        "effect_status": result.effect_status.value if result.effect_status else None,
        "manifest_status": result.manifest_status.value if result.manifest_status else None,
        "telegram_message_id": result.telegram_message_id,
    }
