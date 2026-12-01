"""自然语言条件抽取（规则优先，模型兜底）。

规则覆盖 02 第 3.6 节点名的五类：区域、价格区间、室数、整租/合租、设施。
抽不到的再交给模型；这一步不依赖网络，所以模型挂了也能出结果。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.constants.dicts import (
    NEAR_METRO_MAX_MINUTES,
    REGION_CODE_BY_NAME,
    REGION_NAME_BY_CODE,
)


@dataclass
class Extracted:
    """一次抽取的结果。`conditions` 是可直接并入 context 的字段。"""

    conditions: dict[str, Any] = field(default_factory=dict)
    #: 需要向用户澄清的歧义组，形如 {"group": "region", "items": [...]}
    options: list[dict[str, Any]] = field(default_factory=list)

    def merged(self) -> dict[str, Any]:
        return dict(self.conditions)


#: 商圈/地标 → 所属区域，用于识别「区域与商圈同名」的歧义
DISTRICTS_BY_REGION: dict[str, list[str]] = {
    "沙河口区": ["星海广场", "西安路", "春柳", "黑石礁"],
    "中山区": ["中山广场", "青泥洼桥", "人民路", "老虎滩"],
    "西岗区": ["站北", "香炉礁", "八一路"],
    "甘井子区": ["华南", "泉水", "泡崖"],
}

#: 室数中文数字
_CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6}

#: 设施关键词 → 检索参数
_FACILITY_RULES: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (("电梯",), {"has_elevator": True}),
    (("近地铁", "地铁旁", "地铁附近"), {"near_metro": True}),
]

#: 装修偏好映射到字典 code
_DECORATION_RULES: list[tuple[tuple[str, ...], str]] = [
    (("精装", "精装修"), "fine"),
    (("简装",), "simple"),
    (("豪装",), "luxury"),
    (("毛坯",), "rough"),
]


def _find_region(text: str) -> tuple[str | None, dict[str, Any] | None]:
    """找区域名。返回 (区域编码, 歧义选项)。"""
    for name, code in REGION_CODE_BY_NAME.items():
        short = name.rstrip("区市县")
        # 「沙河口」这类短称也要能命中
        if name in text or (len(short) >= 2 and short in text):
            districts = DISTRICTS_BY_REGION.get(name)
            if districts and any(item in text for item in districts):
                items = [{"label": name, "value": code}] + [
                    {"label": item, "value": f"{code}:{item}"} for item in districts
                ]
                return None, {
                    "group": "region",
                    "items": items,
                }
            return code, None
    return None, None


def _find_price(text: str) -> tuple[int | None, int | None]:
    """找价格区间，返回 (min, max)，单位分。

    支持「3000 以内」「3000 以下」「2000-3000」「2000 到 3000」「3000 以上」。
    """
    # 「2000-3000」「2000 到 3000」「2000~3000」
    pair = re.search(r"(\d{3,6})\s*(?:-|~|到|至)\s*(\d{3,6})\s*(?:元|块|/月)?", text)
    if pair:
        low, high = sorted((int(pair.group(1)), int(pair.group(2))))
        return low * 100, high * 100

    upper = re.search(r"(\d{3,6})\s*(?:元|块)?\s*(?:以内|以下|之内|内)", text)
    if upper:
        return None, int(upper.group(1)) * 100

    lower = re.search(r"(\d{3,6})\s*(?:元|块)?\s*(?:以上|起)", text)
    if lower:
        return int(lower.group(1)) * 100, None

    # 只给一个数又没限定词时，按「不超过」理解
    single = re.search(r"预算\s*(\d{3,6})|(\d{3,6})\s*(?:元|块)(?:/月|每月|每个月)?", text)
    if single:
        value = single.group(1) or single.group(2)
        return None, int(value) * 100
    return None, None


def _find_rooms(text: str) -> int | None:
    pattern = re.search(r"([一二两三四五六])\s*室", text)
    if pattern:
        return _CN_NUM.get(pattern.group(1))
    digits = re.search(r"(\d)\s*室", text)
    if digits:
        return int(digits.group(1))
    if "一居" in text or "单间" in text:
        return 1
    return None


def _find_rent_type(text: str) -> str | None:
    if "合租" in text:
        return "shared"
    if "整租" in text:
        return "whole"
    return None


def _find_facilities(text: str) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for keywords, params in _FACILITY_RULES:
        if any(word in text for word in keywords):
            found.update(params)
    return found


def _find_decoration(text: str) -> str | None:
    for keywords, code in _DECORATION_RULES:
        if any(word in text for word in keywords):
            return code
    return None


def _find_metro_line(text: str) -> str | None:
    matched = re.search(r"(\d{1,2})\s*号线", text)
    if matched:
        return matched.group(1)
    return None


def _find_keyword(text: str) -> str | None:
    """把小区名当关键词；只在不像整句描述时取。"""
    matched = re.search(r"([\u4e00-\u9fa5]{2,8}(?:小区|花园|家园|公寓|苑|府|城))", text)
    if matched:
        return matched.group(1)
    return None


def extract(text: str) -> Extracted:
    """规则抽取。返回可直接并入会话 context 的条件。"""
    result = Extracted()
    conditions = result.conditions

    region_code, ambiguity = _find_region(text)
    if ambiguity is not None:
        result.options.append(ambiguity)
    elif region_code is not None:
        conditions["region"] = region_code

    rent_min, rent_max = _find_price(text)
    if rent_min is not None:
        conditions["rent_min"] = rent_min
    if rent_max is not None:
        conditions["rent_max"] = rent_max

    rooms = _find_rooms(text)
    if rooms is not None:
        conditions["rooms"] = rooms

    rent_type = _find_rent_type(text)
    if rent_type is not None:
        conditions["rent_type"] = rent_type

    conditions.update(_find_facilities(text))

    decoration = _find_decoration(text)
    if decoration is not None:
        conditions["decoration"] = decoration

    metro_line = _find_metro_line(text)
    if metro_line is not None:
        conditions["metro_line"] = metro_line

    keyword = _find_keyword(text)
    if keyword is not None:
        conditions["keyword"] = keyword

    return result


def describe(conditions: dict[str, Any]) -> str:
    """把条件渲染成给用户看的一句话，用于 SSE 的 delta。"""
    parts: list[str] = []
    if region := conditions.get("region"):
        name = REGION_NAME_BY_CODE.get(str(region), str(region))
        parts.append(str(name))
    if rooms := conditions.get("rooms"):
        parts.append(f"{rooms} 室")
    if rent_type := conditions.get("rent_type"):
        parts.append("整租" if rent_type == "whole" else "合租")
    low = conditions.get("rent_min")
    high = conditions.get("rent_max")
    if low and high:
        parts.append(f"{low // 100}-{high // 100} 元")
    elif high:
        parts.append(f"{high // 100} 元以内")
    elif low:
        parts.append(f"{low // 100} 元以上")
    if conditions.get("has_elevator"):
        parts.append("有电梯")
    if conditions.get("near_metro"):
        parts.append(f"步行 {NEAR_METRO_MAX_MINUTES} 分钟内到地铁")
    if metro_line := conditions.get("metro_line"):
        parts.append(f"{metro_line} 号线")
    if keyword := conditions.get("keyword"):
        parts.append(f"「{keyword}」")
    if decoration := conditions.get("decoration"):
        names = {"fine": "精装", "simple": "简装", "luxury": "豪装", "rough": "毛坯"}
        parts.append(names.get(str(decoration), str(decoration)))

    if not parts:
        return "我先按你的描述找找看。"
    return "已记录：" + "、".join(parts) + "。"


def merge_conditions(base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """多轮条件累加：新条件覆盖同名项，其余保留。"""
    merged = dict(base)
    merged.update(incoming)
    return merged
