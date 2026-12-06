"""商家文案候选（02 第 3.6 节 `POST /ai/copy`）。

流程：用已填字段拼提示 → 模型生成 → **逐条事实校验**：
候选里出现的「小区名、地铁、面积、租金、楼层」等事实，必须能在已填字段里找到对应，
否则该条 `valid = false`，`violations` 写明越界的具体事实。

模型不可用时直接 503 `AI_UPSTREAM_UNAVAILABLE`，由前端决定是否重试。
"""

from __future__ import annotations

import re
from typing import Any

from app.constants.dicts import (
    DECORATIONS,
    HOUSE_TYPES,
    ORIENTATIONS,
    REGION_NAME_BY_CODE,
    RENT_TYPES,
)
from app.core.errors import AppError, ErrorCode
from app.repositories import listing_repo
from app.schemas.ai import CopyCandidate, CopyDraft, CopyReq, CopyResp
from app.services import ai_client

#: 一次返回几条候选
CANDIDATE_COUNT = 3

#: 校验时关注的事实字段与它们的展示名
_FACT_LABELS: dict[str, str] = {
    "community": "小区",
    "metro_line": "地铁",
    "area": "面积",
    "rent": "租金",
    "floor": "楼层",
    "orientation": "朝向",
    "decoration": "装修",
    "parking": "车位",
}

_DECORATION_CODE_TO_NAME = {item.code: item.name for item in DECORATIONS}
_DECORATION_WORD_TO_CODE = {item.name: item.code for item in DECORATIONS}
_ORIENTATION_CODE_TO_NAME = {item.code: item.name for item in ORIENTATIONS}
_HOUSE_TYPE_CODE_TO_NAME = {item.code: item.name for item in HOUSE_TYPES}
_RENT_TYPE_CODE_TO_NAME = {item.code: item.name for item in RENT_TYPES}


def _draft_from_listing(db, listing_id: int) -> CopyDraft:
    listing = listing_repo.get(db, listing_id)
    if listing is None:
        raise AppError(ErrorCode.LISTING_NOT_FOUND, "房源不存在")
    return CopyDraft(
        title=listing.title,
        description=listing.description,
        region_code=listing.region_code,
        community=listing.community,
        address=listing.address,
        metro_line=listing.metro_line,
        walk_minutes=listing.walk_minutes,
        rooms=listing.rooms,
        halls=listing.halls,
        baths=listing.baths,
        area=listing.area,
        floor=listing.floor,
        total_floor=listing.total_floor,
        orientation=listing.orientation,
        decoration=listing.decoration,
        house_type=listing.house_type,
        rent_type=listing.rent_type,
        has_elevator=listing.has_elevator,
        rent=listing.rent,
        deposit=listing.deposit,
        parking=listing.parking,
    )


#: 大连常见小区名片段，用来识别候选里凭空出现的地名。
#: 不追求穷尽：命中这些片段且草稿没填小区，就判为越界，宁可严一点。
_COMMUNITY_HINTS = (
    "星海人家",
    "星海广场",
    "万科",
    "华润",
    "碧桂园",
    "鲁能",
    "中海",
    "远洋",
    "胜利广场",
    "人民广场",
)


def _looks_like_community_name(text: str) -> bool:
    return any(hint in text for hint in _COMMUNITY_HINTS)


def _facts_of(draft: CopyDraft) -> dict[str, Any]:
    return {
        "community": draft.community,
        "metro_line": draft.metro_line,
        "area": draft.area,
        "rent": draft.rent,
        "floor": draft.floor,
        "orientation": draft.orientation,
        "decoration": draft.decoration,
        "parking": draft.parking,
    }


def _filled(draft: CopyDraft) -> dict[str, Any]:
    """只取已填字段，提示词与校验都以它为准。"""
    return {key: value for key, value in _facts_of(draft).items() if value not in (None, "")}


def _format_fact_for_prompt(key: str, value: Any, draft: CopyDraft) -> str:
    if key == "rent":
        yuan = int(round(int(value) / 100))
        return f"月租金：{yuan} 元/月"
    if key == "area":
        val = float(value)
        area_str = f"{int(val)}" if val.is_integer() else f"{val:g}"
        return f"面积：{area_str} 平方米"
    if key == "metro_line":
        line_str = f"地铁{value}号线" if not str(value).startswith("地铁") else str(value)
        if draft.walk_minutes:
            line_str += f"（步行约 {draft.walk_minutes} 分钟）"
        return f"地铁：{line_str}"
    if key == "floor":
        if draft.total_floor:
            return f"楼层：第 {value} 层（共 {draft.total_floor} 层）"
        return f"楼层：第 {value} 层"
    if key == "orientation":
        return f"朝向：{_ORIENTATION_CODE_TO_NAME.get(str(value), str(value))}"
    if key == "decoration":
        return f"装修：{_DECORATION_CODE_TO_NAME.get(str(value), str(value))}"
    return f"{_FACT_LABELS.get(key, key)}：{value}"


def _prompt(draft: CopyDraft, field: str) -> list[dict[str, str]]:
    filled = _filled(draft)
    lines: list[str] = []
    if region := REGION_NAME_BY_CODE.get(draft.region_code or ""):
        lines.append(f"区域：{region}")
    if draft.rent_type:
        lines.append(f"租赁方式：{_RENT_TYPE_CODE_TO_NAME.get(draft.rent_type, draft.rent_type)}")
    if draft.house_type:
        ht_name = _HOUSE_TYPE_CODE_TO_NAME.get(draft.house_type, draft.house_type)
        lines.append(f"房屋类型：{ht_name}")
    if draft.rooms:
        layout = f"{draft.rooms} 室"
        if draft.halls is not None:
            layout += f" {draft.halls} 厅"
        if draft.baths is not None:
            layout += f" {draft.baths} 卫"
        lines.append(f"户型：{layout}")
    if draft.has_elevator:
        lines.append("电梯：有电梯")
    for key, value in filled.items():
        lines.append(_format_fact_for_prompt(key, value, draft))

    instruction = (
        "你是租房平台的文案助手。只使用下面这些已知信息写标题，"
        "不要编造未提供的任何事实（小区名、地铁、楼层、面积、租金、学区、宠物等都不能凭空添加）。"
        "注意租金单位已是人民币元/月，请原样引用。"
        f"输出 {CANDIDATE_COUNT} 条，每行一条，不要编号，不要解释。"
        if field == "title"
        else "你是租房平台的文案助手。只使用下面这些已知信息写房源描述，"
        "不要编造未提供的任何事实（未填的小区名、地铁、学区、宠物等严禁出现）。"
        "注意已知信息中的月租金单位已是人民币「元/月」，请直接按该元数表述，切勿乘以或除以 100。"
        f"输出 {CANDIDATE_COUNT} 条，每条一段，用空行分隔，不要编号。"
    )
    return [
        {"role": "system", "content": instruction},
        {"role": "user", "content": "已知信息：\n" + "\n".join(lines)},
    ]


def _split_candidates(raw: str) -> list[str]:
    """把模型输出拆成候选列表，去掉编号与空行。"""
    blocks = re.split(r"\n\s*\n", raw.strip())
    if len(blocks) < CANDIDATE_COUNT:
        blocks = [line for line in raw.splitlines() if line.strip()]
    cleaned: list[str] = []
    for block in blocks:
        text = re.sub(r"^\s*(?:\d+[.、)]|[-*])\s*", "", block.strip())
        if text:
            cleaned.append(text)
    return cleaned[:CANDIDATE_COUNT]


def _violations(text: str, draft: CopyDraft) -> list[str]:
    """校验候选里出现的事实是否都有出处。返回越界事实的中文名。"""
    problems: list[str] = []
    filled = _filled(draft)

    # 小区名：候选里出现带后缀的地名（某某小区/花园/家园/苑/府/城），
    # 或出现一段与草稿小区名不符的中文地名前缀 → 越界。
    # 只看有没有「小区」两个字不够：像「星海人家」这种名字并不带后缀。
    community = filled.get("community")
    suffixed = re.search(r"([\u4e00-\u9fa5]{2,8}(?:小区|花园|家园|苑|府|城))", text)
    if suffixed and not community:
        problems.append("小区")
    elif community and re.search(r"([\u4e00-\u9fa5]{2,8}(?:小区|花园|家园))", text):
        mentioned_name = re.search(r"([\u4e00-\u9fa5]{2,8}(?:小区|花园|家园))", text)
        if mentioned_name and mentioned_name.group(1) != str(community):
            problems.append("小区")
    elif not community and _looks_like_community_name(text):
        problems.append("小区")

    # 地铁：提到「N 号线」但草稿没填或不是同一条
    metro = re.search(r"(\d{1,2})\s*号线", text)
    if metro and str(filled.get("metro_line") or "") != metro.group(1):
        problems.append("地铁")

    # 楼层：提到「N 楼/层」但草稿没填或数值不符（允许所在层与总楼层）
    floor_mentions = re.findall(r"(\d{1,3})\s*(?:楼|层)", text)
    if floor_mentions:
        allowed_floors = {
            str(v) for v in (filled.get("floor"), draft.total_floor) if v is not None
        }
        if not allowed_floors or any(m not in allowed_floors for m in floor_mentions):
            problems.append("楼层")

    # 面积：提到「N 平/平方米」但与草稿面积不符
    area = re.search(r"(\d{1,4}(?:\.\d)?)\s*(?:平|平方米|平米|㎡)", text)
    if area:
        draft_area = filled.get("area")
        if draft_area is None or abs(float(draft_area) - float(area.group(1))) > 0.05:
            problems.append("面积")

    # 租金：提到「N 元」但与草稿月租不符（草稿以「分」存）
    rent = re.search(r"(\d{2,6})\s*元", text)
    if rent:
        draft_rent = filled.get("rent")
        if draft_rent is None or int(round(int(draft_rent) / 100)) != int(rent.group(1)):
            problems.append("租金")

    # 装修：提到精装/简装等但与草稿不符
    draft_dec = filled.get("decoration")
    draft_dec_code = _DECORATION_WORD_TO_CODE.get(str(draft_dec), str(draft_dec or ""))
    for word, code in _DECORATION_WORD_TO_CODE.items():
        if word in text and draft_dec_code != code:
            problems.append("装修")
            break

    return problems


def _merge_draft(base: CopyDraft, override: CopyDraft) -> CopyDraft:
    merged = base.model_dump()
    for key in override.model_fields_set:
        merged[key] = getattr(override, key)
    return CopyDraft(**merged)


def generate(db, merchant_id: int, payload: CopyReq) -> CopyResp:
    draft: CopyDraft | None
    if payload.listing_id is not None and payload.draft is not None:
        draft = _merge_draft(_draft_from_listing(db, payload.listing_id), payload.draft)
    elif payload.listing_id is not None:
        draft = _draft_from_listing(db, payload.listing_id)
    else:
        draft = payload.draft
    if draft is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, "缺少房源信息")

    # 面积是报价与文案的核心事实，缺它不请求模型（03 的用例要求 422）
    if draft.area is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "参数校验失败",
            {"fields": {"draft.area": "面积必填，否则无法生成可信文案"}},
        )

    try:
        raw = ai_client.complete(_prompt(draft, payload.field))
    except ai_client.AiUpstreamError as exc:
        raise AppError(
            ErrorCode.AI_UPSTREAM_UNAVAILABLE,
            "智能文案暂不可用，请稍后重试",
            {"reason": str(exc)},
        ) from exc

    texts = _split_candidates(raw)
    while len(texts) < CANDIDATE_COUNT:
        # 模型偶尔少给，用已有首条补齐，避免前端渲染塌陷
        texts.append(texts[0] if texts else "")

    candidates = []
    for text in texts[:CANDIDATE_COUNT]:
        violations = _violations(text, draft)
        candidates.append(
            CopyCandidate(text=text, valid=not violations, violations=violations)
        )
    return CopyResp(candidates=candidates)
