"""M5 单元测试：规则抽取（本地可跑，不依赖模型与数据库）。"""

from __future__ import annotations

import pytest
from app.services import ai_rules


def test_extract_region_and_rooms_and_price():
    """"沙河口 两室 3000 以内 有电梯" 应推出多个条件。"""
    result = ai_rules.extract("沙河口 两室 3000 以内 有电梯")
    conditions = result.conditions
    assert conditions["region"] == "210204"
    assert conditions["rooms"] == 2
    assert conditions["rent_max"] == 300000
    assert conditions["has_elevator"] is True


def test_extract_price_range():
    result = ai_rules.extract("预算 2000-3000 元")
    assert result.conditions["rent_min"] == 200000
    assert result.conditions["rent_max"] == 300000


def test_extract_price_above():
    result = ai_rules.extract("4000 以上")
    assert result.conditions["rent_min"] == 400000
    assert "rent_max" not in result.conditions


def test_extract_rent_type():
    assert ai_rules.extract("想要合租").conditions["rent_type"] == "shared"
    assert ai_rules.extract("要整租").conditions["rent_type"] == "whole"


def test_extract_near_metro():
    result = ai_rules.extract("最好近地铁")
    assert result.conditions["near_metro"] is True


def test_extract_decoration():
    assert ai_rules.extract("要精装的").conditions["decoration"] == "fine"


def test_extract_metro_line():
    assert ai_rules.extract("地铁2号线沿线").conditions["metro_line"] == "2"


def test_extract_community_keyword():
    result = ai_rules.extract("星海人家小区")
    assert result.conditions["keyword"] == "星海人家小区"


def test_ambiguity_region_with_district():
    """"沙河口"+商圈词时推 options，且不直接定区域。"""
    result = ai_rules.extract("沙河口星海广场附近")
    assert result.options, "应推 options 事件"
    group = result.options[0]
    assert group["group"] == "region"
    labels = [item["label"] for item in group["items"]]
    assert "沙河口区" in labels
    assert any("星海广场" in label for label in labels)
    assert "region" not in result.conditions


def test_plain_region_no_options():
    result = ai_rules.extract("沙河口")
    assert not result.options
    assert result.conditions["region"] == "210204"


def test_no_conditions_returns_empty():
    result = ai_rules.extract("你好")
    assert result.conditions == {}
    assert result.options == []


def test_merge_conditions_accumulates():
    """第二轮追加「近地铁」，前四个条件不丢。"""
    first = ai_rules.extract("沙河口 两室 3000 以内 有电梯").conditions
    second = ai_rules.extract("最好近地铁").conditions
    merged = ai_rules.merge_conditions(first, second)

    assert merged["region"] == "210204"
    assert merged["rooms"] == 2
    assert merged["rent_max"] == 300000
    assert merged["has_elevator"] is True
    assert merged["near_metro"] is True


def test_merge_overrides_same_key():
    merged = ai_rules.merge_conditions({"rent_max": 300000}, {"rent_max": 500000})
    assert merged["rent_max"] == 500000


def test_describe_mentions_recorded_conditions():
    conditions = ai_rules.extract("沙河口 两室 3000 以内 有电梯").conditions
    text = ai_rules.describe(conditions)
    assert "沙河口" in text
    assert "2 室" in text
    assert "电梯" in text


def test_describe_empty_gives_fallback():
    assert ai_rules.describe({}).startswith("我先按你的描述")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("一居室", 1),
        ("3室1厅", 3),
        ("五室", 5),
    ],
)
def test_rooms_variants(text, expected):
    assert ai_rules.extract(text).conditions["rooms"] == expected
