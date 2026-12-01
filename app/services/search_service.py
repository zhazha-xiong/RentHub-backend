"""检索服务：筛选、排序、游标分页（02 第 3.2 节）。

综合排序四分量按 02 的公式算：
- fresh：`1 - min(距今天数, 30) / 30`
- price_fit：`1 - (rent - min) / (max - min)`，结果集价格全相同时取 0.5 防除零
- merchant：资质 approved 且账号未禁用取 1，否则 0
- completeness：已填关键字段数 / 12

排序键 `(score, id)`，同分按 id 降序，游标编码这两项。
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from app.constants.dicts import (
    COMPLETENESS_FIELD_COUNT,
    COMPLETENESS_FIELDS,
    NEAR_METRO_MAX_MINUTES,
)
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.listing import Listing
from app.models.user import User

MAX_LIMIT = 50
DEFAULT_LIMIT = 20
SCORE_PRECISION = 6


@dataclass(frozen=True)
class SortKey:
    """游标里编码的排序键。"""

    primary: float | int | str
    id: int

    def encode(self) -> str:
        raw = json.dumps({"p": self.primary, "i": self.id}, separators=(",", ":"))
        return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    @staticmethod
    def decode(cursor: str) -> SortKey:
        try:
            padded = cursor + "=" * (-len(cursor) % 4)
            data = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
            return SortKey(primary=data["p"], id=int(data["i"]))
        except Exception as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "游标不合法", {"fields": {"cursor": "无法解析"}}
            ) from exc


@dataclass(frozen=True)
class SearchFilters:
    keyword: str | None = None
    region: str | None = None
    metro_line: str | None = None
    rent_min: int | None = None
    rent_max: int | None = None
    rooms: str | None = None
    rent_type: str | None = None
    house_type: str | None = None
    orientation: str | None = None
    has_elevator: bool | None = None
    near_metro: bool | None = None


# ------------------------------------------------------------------ 归一分量


def _freshness(published_at: datetime | None, now: datetime) -> float:
    if published_at is None:
        return 0.0
    days = max((now - published_at).total_seconds() / 86400.0, 0.0)
    return 1.0 - min(days, 30.0) / 30.0


def _price_fit(rent: int, rent_min: int, rent_max: int) -> float:
    if rent_max <= rent_min:
        # 结果集价格全相同，取中间值，避免除零后整列塌成 0 或 1
        return 0.5
    return 1.0 - (rent - rent_min) / (rent_max - rent_min)


def _merchant_trust(status: str | None, verification: str | None) -> float:
    return 1.0 if verification == "approved" and status == "active" else 0.0


def _completeness(listing: Listing) -> float:
    filled = 0
    for field in COMPLETENESS_FIELDS:
        value = getattr(listing, field, None)
        if value is None:
            continue
        if field == "description":
            if len(str(value).strip()) >= 30:
                filled += 1
            continue
        if isinstance(value, str) and not value.strip():
            continue
        filled += 1
    return filled / COMPLETENESS_FIELD_COUNT


def _popularity(listing: Listing, cap: int | None = None) -> float:
    """收藏热度：min(favorite_count, cap) / cap，封顶防止单条爆款压平整页。"""
    limit = cap if cap is not None else settings.COMPOSITE_POPULARITY_CAP
    if limit <= 0:
        return 0.0
    count = max(int(listing.favorite_count or 0), 0)
    return min(count, limit) / limit


def composite_scores(
    listings: list[Listing],
    verification: dict[int, str],
    user_status: dict[int, str],
    now: datetime | None = None,
) -> dict[int, float]:
    """一次算完整页的综合分。价格分量依赖本次结果集的极值，必须整页一次算。"""
    now = now or datetime.now(UTC)
    if not listings:
        return {}
    rents = [item.rent for item in listings]
    rent_min, rent_max = min(rents), max(rents)

    weights = (
        settings.COMPOSITE_WEIGHT_FRESH,
        settings.COMPOSITE_WEIGHT_PRICE,
        settings.COMPOSITE_WEIGHT_TRUST,
        settings.COMPOSITE_WEIGHT_TEXT,
        settings.COMPOSITE_WEIGHT_POPULARITY,
    )
    scores: dict[int, float] = {}
    for item in listings:
        trust = _merchant_trust(
            user_status.get(item.merchant_id), verification.get(item.merchant_id)
        )
        score = (
            weights[0] * _freshness(item.published_at, now)
            + weights[1] * _price_fit(item.rent, rent_min, rent_max)
            + weights[2] * trust
            + weights[3] * _completeness(item)
            + weights[4] * _popularity(item)
        )
        scores[item.id] = round(score, SCORE_PRECISION)
    return scores


# ------------------------------------------------------------------ 查询构造


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def base_query(filters: SearchFilters) -> Select[tuple[Listing]]:
    """只出 online 且未删除的房源。"""
    stmt = select(Listing).where(Listing.deleted_at.is_(None), Listing.status == "online")

    if filters.keyword:
        pattern = f"%{_escape_like(filters.keyword)}%"
        stmt = stmt.where(
            or_(Listing.title.ilike(pattern), Listing.community.ilike(pattern))
        )
    # region 与 metro_line 同时传以 region 为准
    if filters.region:
        codes = [item.strip() for item in filters.region.split(",") if item.strip()]
        if codes:
            stmt = stmt.where(Listing.region_code.in_(codes))
    elif filters.metro_line:
        stmt = stmt.where(Listing.metro_line == filters.metro_line)

    if filters.rent_min is not None:
        stmt = stmt.where(Listing.rent >= filters.rent_min)
    if filters.rent_max is not None:
        stmt = stmt.where(Listing.rent <= filters.rent_max)
    if filters.rooms:
        rooms = [item.strip() for item in filters.rooms.split(",") if item.strip()]
        clauses = []
        for item in rooms:
            if item == "5":
                clauses.append(Listing.rooms >= 5)
            elif item.isdigit():
                clauses.append(Listing.rooms == int(item))
        if clauses:
            stmt = stmt.where(or_(*clauses))
    if filters.rent_type:
        stmt = stmt.where(Listing.rent_type == filters.rent_type)
    if filters.house_type:
        stmt = stmt.where(Listing.house_type == filters.house_type)
    if filters.orientation:
        stmt = stmt.where(Listing.orientation == filters.orientation)
    if filters.has_elevator is not None:
        stmt = stmt.where(Listing.has_elevator.is_(filters.has_elevator))
    if filters.near_metro:
        stmt = stmt.where(
            Listing.metro_line.is_not(None),
            Listing.walk_minutes.is_not(None),
            Listing.walk_minutes <= NEAR_METRO_MAX_MINUTES,
        )
    return stmt


def verification_map(db: Session, merchant_ids: list[int]) -> dict[int, Any]:
    """商家资质状态；M4 之前资质表不存在，统一返回 not_submitted。"""
    if not merchant_ids:
        return {}
    from app.services.qualification_service import statuses_for_users

    return statuses_for_users(db, merchant_ids)


def user_status_map(db: Session, merchant_ids: list[int]) -> dict[int, str]:
    if not merchant_ids:
        return {}
    rows = db.execute(
        select(User.id, User.status).where(User.id.in_(merchant_ids))
    ).all()
    return {int(row[0]): str(row[1]) for row in rows}


def _apply_cursor(
    stmt: Select[tuple[Listing]], sort: str, cursor: SortKey
) -> Select[tuple[Listing]]:
    """游标条件：排序键之后的行。同分按 id 降序，故条件为 (key < p) or (key = p and id < i)。"""
    if sort == "latest":
        return stmt.where(
            or_(
                Listing.published_at < cursor.primary,
                and_(
                    Listing.published_at == cursor.primary,
                    Listing.id < cursor.id,
                ),
            )
        )
    if sort == "price_asc":
        return stmt.where(
            or_(
                Listing.rent > cursor.primary,
                and_(Listing.rent == cursor.primary, Listing.id < cursor.id),
            )
        )
    if sort == "price_desc":
        return stmt.where(
            or_(
                Listing.rent < cursor.primary,
                and_(Listing.rent == cursor.primary, Listing.id < cursor.id),
            )
        )
    # composite 的分在 Python 侧算，游标过滤在算完分之后做
    return stmt


def _order_by(stmt: Select[tuple[Listing]], sort: str) -> Select[tuple[Listing]]:
    if sort == "latest":
        return stmt.order_by(Listing.published_at.desc().nulls_last(), Listing.id.desc())
    if sort == "price_asc":
        return stmt.order_by(Listing.rent.asc(), Listing.id.desc())
    if sort == "price_desc":
        return stmt.order_by(Listing.rent.desc(), Listing.id.desc())
    return stmt.order_by(Listing.id.desc())


def count_matching(db: Session, filters: SearchFilters) -> int:
    subquery = base_query(filters).with_only_columns(Listing.id).subquery()
    return int(db.execute(select(func.count()).select_from(subquery)).scalar_one())


@dataclass
class SearchResult:
    listings: list[Listing]
    scores: dict[int, float]
    next_cursor: str | None
    total: int


def search(
    db: Session,
    filters: SearchFilters,
    *,
    sort: str = "composite",
    limit: int = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> SearchResult:
    limit = max(1, min(limit, MAX_LIMIT))
    decoded = SortKey.decode(cursor) if cursor else None

    if sort == "composite":
        return _search_composite(db, filters, limit, decoded)

    stmt = base_query(filters)
    total = count_matching(db, filters)
    if decoded is not None:
        cursor_primary: Any = (
            _parse_datetime(decoded.primary)
            if sort == "latest"
            else int(decoded.primary)
        )
        stmt = _apply_cursor(stmt, sort, SortKey(cursor_primary, decoded.id))
    stmt = _order_by(stmt, sort).limit(limit + 1)
    rows = list(db.execute(stmt).scalars())

    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        tail = rows[-1]
        if sort == "latest":
            published = tail.published_at
            primary: float | int | str = (
                published.isoformat() if published is not None else ""
            )
        else:
            primary = tail.rent
        next_cursor = SortKey(primary=primary, id=tail.id).encode()

    merchants = [item.merchant_id for item in rows]
    scores = composite_scores(
        rows, verification_map(db, merchants), user_status_map(db, merchants)
    )
    return SearchResult(listings=rows, scores=scores, next_cursor=next_cursor, total=total)


def _parse_datetime(value: Any) -> datetime:
    from datetime import datetime as _dt

    if isinstance(value, _dt):
        return value
    return _dt.fromisoformat(str(value))


def _search_composite(
    db: Session,
    filters: SearchFilters,
    limit: int,
    decoded: SortKey | None,
) -> SearchResult:
    """综合排序：先按筛选条件取全集算分排序，再按游标切片。

    结果集规模受筛选条件约束，取全集算分是为了让 price_fit 的极值口径稳定——
    分页时若只拿当前页算极值，同一房源在不同页会得到不同分数，翻页必然重复或遗漏。
    """
    stmt = base_query(filters)
    total = count_matching(db, filters)
    rows = list(db.execute(stmt).scalars())

    merchant_ids = [item.merchant_id for item in rows]
    scored = composite_scores(
        rows, verification_map(db, merchant_ids), user_status_map(db, merchant_ids)
    )
    rows.sort(key=lambda item: (-scored[item.id], -item.id))

    cursor_primary = None
    cursor_id = None
    if decoded is not None:
        cursor_primary = float(decoded.primary)
        cursor_id = decoded.id

    start = 0
    if cursor_primary is not None and cursor_id is not None:
        for index, item in enumerate(rows):
            score = scored[item.id]
            if score < cursor_primary or (score == cursor_primary and item.id < cursor_id):
                start = index
                break
        else:
            start = len(rows)

    window = rows[start : start + limit + 1]
    next_cursor = None
    if len(window) > limit:
        window = window[:limit]
        tail = window[-1]
        next_cursor = SortKey(primary=scored[tail.id], id=tail.id).encode()

    return SearchResult(
        listings=window,
        scores={item.id: scored[item.id] for item in window},
        next_cursor=next_cursor,
        total=total,
    )
