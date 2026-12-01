"""房源（`listings`，02 第 2.2.5 节）与图片、收藏。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Listing(Base):
    __tablename__ = "listings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    merchant_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    region_code: Mapped[str] = mapped_column(String(16), nullable=False)
    community: Mapped[str | None] = mapped_column(String(64))
    address: Mapped[str] = mapped_column(String(128), nullable=False)
    metro_line: Mapped[str | None] = mapped_column(String(16))
    walk_minutes: Mapped[int | None] = mapped_column(SmallInteger)
    rooms: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    halls: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    baths: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    area: Mapped[Decimal] = mapped_column(Numeric(6, 1), nullable=False)
    floor: Mapped[int | None] = mapped_column(SmallInteger)
    total_floor: Mapped[int | None] = mapped_column(SmallInteger)
    orientation: Mapped[str | None] = mapped_column(String(16))
    decoration: Mapped[str | None] = mapped_column(String(16))
    house_type: Mapped[str | None] = mapped_column(String(16))
    rent_type: Mapped[str] = mapped_column(String(16), nullable=False)
    has_elevator: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    facilities: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    rent: Mapped[int] = mapped_column(Integer, nullable=False)
    deposit: Mapped[int] = mapped_column(Integer, nullable=False)
    service_fee_rate: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, default=Decimal("0.050")
    )
    available_date: Mapped[date] = mapped_column(Date, nullable=False)
    min_lease_months: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=6)
    payment_method: Mapped[str | None] = mapped_column(String(16))
    viewing_method: Mapped[str | None] = mapped_column(String(16))
    parking: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    view_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    favorite_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ListingImage(Base):
    __tablename__ = "listing_images"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("listings.id"), nullable=False
    )
    object_key: Mapped[str] = mapped_column(String(255), nullable=False)
    sort: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    is_cover: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )


class Favorite(Base):
    __tablename__ = "favorites"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), primary_key=True
    )
    listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("listings.id"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.current_timestamp()
    )
