"""参考价（02 第 3.6 节 `POST /ai/price-reference`）。

口径：
- 按 区域 × 室数 × 面积段 × 租赁类型 分桶，读 `price_stats` 里该分组**最近一天**的行；
- 样本少于 5 条时逐步放宽：先忽略面积段，仍不足再忽略室数，`relaxed_on` 记录放宽项；
- `sample_count` 始终返回**放宽前**的原始样本数；
- `peers` 最多 5 条，只含标题、面积、装修、租金，不带商家信息。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.listing import Listing
from app.repositories import ai_repo, listing_repo
from app.schemas.ai import CopyDraft, PeerOut, PriceRangeOut, PriceResp

#: 少于这个样本数就放宽口径
MIN_SAMPLE = 5
#: peers 上限
PEER_LIMIT = 5
#: 面积段边界（平方米）
_AREA_BUCKETS: tuple[tuple[str, float, float | None], ...] = (
    ("0-50", 0.0, 50.0),
    ("50-70", 50.0, 70.0),
    ("70-90", 70.0, 90.0),
    ("90-120", 90.0, 120.0),
    ("120+", 120.0, None),
)


def area_bucket_for(area: Decimal | float) -> str:
    value = float(area)
    for name, low, high in _AREA_BUCKETS:
        if value >= low and (high is None or value < high):
            return name
    return "120+"


def _peers_for(
    db: Session, target: CopyDraft | Listing, region_code: str, rooms: int
) -> list[PeerOut]:
    """对标房源：优先同区域同室数，不足时放宽到同区域全户型，按面积最接近排序。"""
    area = float(target.area) if target.area is not None else None
    stmt = (
        select(Listing)
        .where(
            Listing.deleted_at.is_(None),
            Listing.status == "online",
            Listing.region_code == region_code,
            Listing.rooms == rooms,
        )
        .limit(200)
    )
    rows = list(db.execute(stmt).scalars())
    if not rows:
        rows = list(
            db.execute(
                select(Listing)
                .where(
                    Listing.deleted_at.is_(None),
                    Listing.status == "online",
                    Listing.region_code == region_code,
                )
                .limit(200)
            ).scalars()
        )
    if area is not None:
        rows.sort(key=lambda item: abs(float(item.area) - area))
    return [
        PeerOut(
            title=item.title,
            area=float(item.area),
            decoration=item.decoration or "",
            rent=item.rent,
        )
        for item in rows[:PEER_LIMIT]
    ]


def _percentile(values: list[int], ratio: float) -> int:
    if not values:
        return 0
    if len(values) == 1:
        return values[0]
    pos = (len(values) - 1) * ratio
    low = int(pos)
    high = min(low + 1, len(values) - 1)
    weight = pos - low
    return int(round(values[low] * (1 - weight) + values[high] * weight))


def _live_region_quantiles(db: Session, region_code: str) -> tuple[dict[str, int], int]:
    """当 price_stats 尚无该区域聚合行时，实时从同区域在架房源计算分位数。"""
    rents = sorted(
        int(r)
        for r in db.execute(
            select(Listing.rent).where(
                Listing.deleted_at.is_(None),
                Listing.status == "online",
                Listing.region_code == region_code,
                Listing.rent > 0,
            )
        ).scalars()
    )
    if not rents:
        return {"p25": 0, "p50": 0, "p75": 0}, 0
    return (
        {
            "p25": _percentile(rents, 0.25),
            "p50": _percentile(rents, 0.50),
            "p75": _percentile(rents, 0.75),
        },
        len(rents),
    )


def _note(relaxed_on: list[str], sample_count: int, effective_count: int) -> str:
    if not relaxed_on:
        return f"基于同区域同户型 {sample_count} 条在架房源统计。"
    parts = []
    if "area_bucket" in relaxed_on:
        parts.append("扩大面积段")
    if "rooms" in relaxed_on:
        parts.append("放宽到同区域全户型")
    if "rent_type" in relaxed_on:
        parts.append("合并整租/合租")
    return (
        f"同口径样本仅 {sample_count} 条，已{'、'.join(parts)}统计（共 {effective_count} 条样本），"
        "结果仅供参考。"
    )


def price_reference(
    db: Session,
    *,
    merchant_id: int,
    listing_id: int | None = None,
    region_code: str | None = None,
    rooms: int | None = None,
    area: Decimal | None = None,
    rent_type: str | None = None,
) -> PriceResp:
    source: CopyDraft | Listing
    if listing_id is not None:
        listing = listing_repo.get(db, listing_id)
        if listing is None:
            raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
        region_code = listing.region_code
        rooms = listing.rooms
        area = listing.area
        rent_type = rent_type or listing.rent_type
        source = listing
    else:
        if region_code is None or rooms is None or area is None:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "参数校验失败",
                {"fields": {"body": "region_code、rooms、area 三项必填"}},
            )
        source = CopyDraft(area=area, rooms=rooms, region_code=region_code)

    rent_type = rent_type or "whole"
    bucket = area_bucket_for(area)

    # 1) 原口径
    exact = ai_repo.latest_stat(
        db, region_code=region_code, rooms=rooms, area_bucket=bucket, rent_type=rent_type
    )
    sample_count = exact.sample_count if exact else 0

    if exact is not None and exact.sample_count >= MIN_SAMPLE:
        return PriceResp(
            range=PriceRangeOut(min=exact.p25, max=exact.p75, median=exact.p50),
            sample_count=exact.sample_count,
            effective_count=exact.sample_count,
            relaxed=False,
            relaxed_on=[],
            peers=_peers_for(db, source, region_code, rooms),
            note=_note([], exact.sample_count, exact.sample_count),
        )

    # 2) 放宽：先忽略面积段
    relaxed_on: list[str] = ["area_bucket"]
    wider = ai_repo.latest_stats_ignoring(
        db, region_code=region_code, rooms=rooms, rent_type=rent_type, ignore_area=True
    )
    total = sum(row.sample_count for row in wider)

    # 3) 仍不足：忽略室数（同区域同租赁方式全户型）
    if total < MIN_SAMPLE:
        relaxed_on.append("rooms")
        wider = ai_repo.latest_stats_ignoring(
            db,
            region_code=region_code,
            rooms=rooms,
            rent_type=rent_type,
            ignore_area=True,
            ignore_rooms=True,
        )
        total = sum(row.sample_count for row in wider)

    # 4) 若该租赁方式在统计表为 0（如该区暂无合租统计行），继续放宽租赁方式至同区域全部统计行
    if total == 0:
        relaxed_on.append("rent_type")
        wider = ai_repo.latest_stats_ignoring(
            db,
            region_code=region_code,
            rooms=rooms,
            rent_type=rent_type,
            ignore_area=True,
            ignore_rooms=True,
            ignore_rent_type=True,
        )
        total = sum(row.sample_count for row in wider)

    if total > 0:
        weighted = _weighted_quantiles(wider)
        return PriceResp(
            range=PriceRangeOut(
                min=weighted["p25"], max=weighted["p75"], median=weighted["p50"]
            ),
            sample_count=sample_count,
            effective_count=total,
            relaxed=True,
            relaxed_on=relaxed_on,
            peers=_peers_for(db, source, region_code, rooms),
            note=_note(relaxed_on, sample_count, total),
        )

    # 5) 兜底：若 price_stats 尚未跑批，实时查同区域在架房源
    live_q, live_count = _live_region_quantiles(db, region_code)
    if live_count > 0:
        return PriceResp(
            range=PriceRangeOut(
                min=live_q["p25"], max=live_q["p75"], median=live_q["p50"]
            ),
            sample_count=sample_count,
            effective_count=live_count,
            relaxed=True,
            relaxed_on=relaxed_on,
            peers=_peers_for(db, source, region_code, rooms),
            note=_note(relaxed_on, sample_count, live_count),
        )

    return PriceResp(
        range=PriceRangeOut(min=0, max=0, median=0),
        sample_count=sample_count,
        effective_count=0,
        relaxed=True,
        relaxed_on=relaxed_on,
        peers=_peers_for(db, source, region_code, rooms),
        note="该区域当前暂无在架房源样本，暂时无法计算参考价区间。",
    )


def _weighted_quantiles(rows: list[Any]) -> dict[str, int]:
    """按各分组样本数加权，得到放宽后的分位值。"""
    if not rows:
        return {"p25": 0, "p50": 0, "p75": 0}
    total = sum(row.sample_count for row in rows) or 1
    return {
        key: int(round(sum(getattr(row, key) * row.sample_count for row in rows) / total))
        for key in ("p25", "p50", "p75")
    }
