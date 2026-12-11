"""Persistent price snapshot. A quote is NEVER a payment entitlement."""
from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field, computed_field
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import async_session_maker
from app.little_legend.commercial_catalog import BookEdition
from app.little_legend.gift_package import (
    BookPackage,
    approved_cover_preview_job,
    gift_prices,
    normalized_dedication,
    package_checkout_allowed,
)

metadata = MetaData()
order_quotes = Table(
    "little_legend_order_quotes", metadata,
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True),
    Column("story_id", Integer, ForeignKey("little_legend_stories.id", ondelete="CASCADE"), nullable=False),
    Column("owner_id", BigInteger, nullable=False),
    Column("edition", String(16), nullable=False),
    Column("currency", String(3), nullable=False),
    Column("price_minor", BigInteger, nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("package", String(16), nullable=False, server_default="standard"),
    Column("gift_surcharge_minor", BigInteger, nullable=False, server_default="0"),
    Column("dedication", String(280), nullable=True),
    UniqueConstraint("story_id", "edition", name="uq_ll_quote_story_edition"),
)


class BookOrderQuote(BaseModel):
    id: int = Field(gt=0)
    story_id: int = Field(gt=0)
    owner_id: int = Field(gt=0)
    edition: BookEdition
    currency: str = "UAH"
    price_minor: int = Field(gt=0)
    package: BookPackage = BookPackage.STANDARD
    gift_surcharge_minor: int = Field(default=0, ge=0)
    status: str = "quoted"
    payment_enabled: bool = False
    production_enabled: bool = False
    created_at: datetime

    @computed_field
    @property
    def base_price_minor(self) -> int:
        return self.price_minor - self.gift_surcharge_minor


def _digital_quote_statement(*, story_id: int, owner_id: int):
    return select(order_quotes).where(
        order_quotes.c.story_id == story_id,
        order_quotes.c.owner_id == owner_id,
        order_quotes.c.edition == BookEdition.DIGITAL.value,
    )


async def owned_digital_quote(
    session: AsyncSession, *, story_id: int, owner_id: int,
) -> BookOrderQuote | None:
    row = (await session.execute(_digital_quote_statement(
        story_id=story_id, owner_id=owner_id,
    ))).mappings().one_or_none()
    return BookOrderQuote.model_validate(row) if row is not None else None


async def completed_cover_exists(session: AsyncSession, *, story_id: int, owner_id: int) -> bool:
    from app.little_legend.illustration_queue_store import IllustrationJob, illustration_jobs
    from app.little_legend.router import StoryDraft, stories

    draft = await session.scalar(select(stories.c.data).where(
        stories.c.id == story_id, stories.c.owner_id == owner_id,
    ))
    if draft is None:
        return False
    jobs = (await session.execute(select(illustration_jobs.c.payload).where(
        illustration_jobs.c.story_id == story_id, illustration_jobs.c.owner_id == owner_id,
    ).limit(42))).scalars().all()
    if len(jobs) >= 42:
        return False
    return approved_cover_preview_job(
        StoryDraft.model_validate_json(draft),
        [IllustrationJob.model_validate_json(raw) for raw in jobs],
        story_id=story_id, owner_id=owner_id,
    ) is not None


async def create_order_quote(
    *,
    owner_id: int,
    story_id: int,
    edition: BookEdition,
    package: BookPackage = BookPackage.STANDARD,
    dedication: str | None = None,
    expected_base_minor: int | None = None,
    expected_surcharge_minor: int | None = None,
    require_cover: bool = False,
) -> BookOrderQuote:
    """Freeze one package and one total per book; retries cannot silently reprice it."""
    if not 0 < owner_id <= 9223372036854775807 or not 0 < story_id <= 2147483647:
        raise ValueError("Invalid owner or story")
    if edition != BookEdition.DIGITAL:
        raise PermissionError("print_production_not_certified")
    if (require_cover or package == BookPackage.GIFT) and not package_checkout_allowed(story_id):
        raise PermissionError("sample_book_not_for_sale")
    if package == BookPackage.GIFT:
        dedication = normalized_dedication(dedication or "")
        if expected_base_minor is None or expected_surcharge_minor is None:
            raise PermissionError("confirm_gift_price")
    elif dedication is not None:
        raise ValueError("invalid_gift_dedication")
    from app.little_legend.router import stories

    async with async_session_maker() as session:
        owned = (await session.execute(select(stories.c.id).where(
            stories.c.id == story_id, stories.c.owner_id == owner_id,
        ).with_for_update())).scalar_one_or_none()
        if owned is None:
            raise PermissionError("Story not found")
        statement = _digital_quote_statement(story_id=story_id, owner_id=owner_id)
        row = (await session.execute(statement)).mappings().one_or_none()
        if row is not None:
            if row["package"] != package.value or row["dedication"] != dedication:
                raise PermissionError("book_package_already_frozen")
            return BookOrderQuote.model_validate(row)
        if (require_cover or package == BookPackage.GIFT) and not await completed_cover_exists(
            session, story_id=story_id, owner_id=owner_id,
        ):
            raise PermissionError("cover_not_ready")
        base, gift = await gift_prices(session)
        if base is None or (package == BookPackage.GIFT and gift is None):
            raise PermissionError("price_not_configured")
        surcharge = gift.surcharge_minor if package == BookPackage.GIFT and gift is not None else 0
        if (
            (expected_base_minor is not None and expected_base_minor != base)
            or (expected_surcharge_minor is not None and expected_surcharge_minor != surcharge)
        ):
            raise PermissionError("book_price_changed")
        await session.execute(pg_insert(order_quotes).values(
            story_id=story_id, owner_id=owner_id,
            edition=edition.value, currency="UAH",
            price_minor=base + surcharge, status="quoted",
            package=package.value, gift_surcharge_minor=surcharge, dedication=dedication,
            created_at=datetime.now(UTC),
        ).on_conflict_do_nothing(index_elements=("story_id", "edition")))
        row = (await session.execute(statement)).mappings().one()
        if row["package"] != package.value or row["dedication"] != dedication:
            raise PermissionError("book_package_already_frozen")
        await session.commit()
        return BookOrderQuote.model_validate(row)
