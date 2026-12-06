"""M5 契约：AI 对话 SSE、条件抽取、候选卡片、参考价、文案、降级（02 第 3.6 节）。

模型调用一律 monkeypatch 掉，测试不依赖外网；降级路径通过让 client 抛错来验。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

import pytest
from app.services import ai_client

from tests.factories import make_listing

pytestmark = [pytest.mark.db, pytest.mark.redis]


# ------------------------------------------------------------------ 工具


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """把 SSE 文本解析成 [(event, data), ...]。"""
    events: list[tuple[str, dict]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data = json.loads(line[len("data:") :].strip())
        if name:
            events.append((name, data))
    return events


def event_names(events: list[tuple[str, dict]]) -> list[str]:
    return [name for name, _ in events]


@pytest.fixture()
def llm_stub(monkeypatch):
    """默认让模型可用，吐一段固定文本。"""

    def _fake_stream(_messages):
        yield "我按你的条件"
        yield "筛了几套。"

    monkeypatch.setattr(ai_client, "enabled", lambda: True)
    monkeypatch.setattr(ai_client, "stream_chat", _fake_stream)
    return _fake_stream


@pytest.fixture()
def llm_down(monkeypatch):
    """模型不可用：调用即抛 AiUpstreamError。"""

    def _boom(_messages):
        raise ai_client.AiUpstreamError("连接被拒绝")
        yield  # pragma: no cover

    monkeypatch.setattr(ai_client, "enabled", lambda: True)
    monkeypatch.setattr(ai_client, "stream_chat", _boom)


@pytest.fixture()
def llm_disabled(monkeypatch):
    monkeypatch.setattr(ai_client, "enabled", lambda: False)


def chat(client, headers, message: str, **extra):
    payload = {"scene": "find_house", "message": message, **extra}
    resp = client.post("/api/v1/ai/chat", headers=headers, json=payload)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    return resp.text


# ------------------------------------------------------------------ 对话与 SSE


def test_chat_returns_sse_with_delta_and_done(
    client, db_session, tenant_headers, llm_stub
) -> None:
    body = chat(client, tenant_headers, "沙河口 两室 3000 以内 有电梯")
    events = parse_sse(body)
    names = event_names(events)

    assert "delta" in names
    assert "done" in names
    assert names.index("delta") < names.index("done")
    assert names[-1] == "done"


def test_chat_event_order_is_fixed(client, db_session, tenant_headers, llm_stub) -> None:
    """delta → conditions → options → cards → done 的相对顺序不能乱。"""
    body = chat(client, tenant_headers, "沙河口星海广场 两室 3000 以内")
    names = event_names(parse_sse(body))

    order = ["delta", "conditions", "options", "cards", "done"]
    positions = [names.index(item) for item in order if item in names]
    assert positions == sorted(positions), names


def test_chat_creates_session_when_id_absent(
    client, db_session, tenant_headers, llm_stub
) -> None:
    events = parse_sse(chat(client, tenant_headers, "两室 3000 以内"))
    done = dict(events)["done"]
    assert done["session_id"] > 0
    assert done["message_id"] > 0


def test_multi_turn_accumulates_conditions(
    client, db_session, tenant_headers, llm_stub
) -> None:
    first = parse_sse(chat(client, tenant_headers, "沙河口 两室 3000 以内 有电梯"))
    conditions = dict(first)["conditions"]
    assert conditions["region"] == "210204"
    assert conditions["rooms"] == 2
    assert conditions["rent_max"] == 300000
    assert conditions["has_elevator"] is True

    session_id = dict(first)["done"]["session_id"]
    second = parse_sse(
        chat(client, tenant_headers, "最好近地铁", session_id=session_id)
    )
    merged = dict(second)["conditions"]
    # 前四个条件仍在
    assert merged["region"] == "210204"
    assert merged["rooms"] == 2
    assert merged["rent_max"] == 300000
    assert merged["has_elevator"] is True
    assert merged["near_metro"] is True


def test_three_rounds_six_messages(client, db_session, tenant_headers, llm_stub) -> None:
    first = parse_sse(chat(client, tenant_headers, "沙河口两室"))
    session_id = dict(first)["done"]["session_id"]

    chat(client, tenant_headers, "3000 以内", session_id=session_id)
    chat(client, tenant_headers, "要有电梯", session_id=session_id)

    resp = client.get(
        f"/api/v1/ai/sessions/{session_id}/messages", headers=tenant_headers
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 6
    assert [item["role"] for item in items] == [
        "user",
        "assistant",
        "user",
        "assistant",
        "user",
        "assistant",
    ]


def test_messages_are_time_ordered(client, db_session, tenant_headers, llm_stub) -> None:
    first = parse_sse(chat(client, tenant_headers, "两室"))
    session_id = dict(first)["done"]["session_id"]
    chat(client, tenant_headers, "三室", session_id=session_id)

    items = client.get(
        f"/api/v1/ai/sessions/{session_id}/messages", headers=tenant_headers
    ).json()["items"]
    assert items[0]["content"] == "两室"
    assert items[2]["content"] == "三室"


def test_messages_of_other_user_404(
    client, db_session, tenant_headers, make_user, redis_ready, llm_stub
) -> None:
    first = parse_sse(chat(client, tenant_headers, "两室"))
    session_id = dict(first)["done"]["session_id"]

    other = make_user("tenant")
    login = client.post(
        "/api/v1/auth/login",
        json={"account": other.account, "password": "Passw0rd123", "role": "tenant"},
    ).json()
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    resp = client.get(f"/api/v1/ai/sessions/{session_id}/messages", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == "AI_SESSION_NOT_FOUND"


def test_unknown_session_returns_404(client, db_session, tenant_headers, llm_stub) -> None:
    resp = client.post(
        "/api/v1/ai/chat",
        headers=tenant_headers,
        json={"scene": "find_house", "message": "两室", "session_id": 999999},
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "AI_SESSION_NOT_FOUND"


def test_chat_requires_login(client) -> None:
    resp = client.post(
        "/api/v1/ai/chat", json={"scene": "find_house", "message": "两室"}
    )
    assert resp.status_code == 401


# ------------------------------------------------------------------ 歧义与候选卡


def test_ambiguity_pushes_options(client, db_session, tenant_headers, llm_stub) -> None:
    events = parse_sse(chat(client, tenant_headers, "沙河口星海广场附近"))
    names = event_names(events)
    assert "options" in names

    options = dict(events)["options"]
    labels = [item["label"] for item in options["items"]]
    assert any("沙河口区" in label for label in labels)


def test_option_choice_sets_region(
    client, db_session, tenant_headers, llm_stub
) -> None:
    first = parse_sse(chat(client, tenant_headers, "沙河口星海广场附近"))
    session_id = dict(first)["done"]["session_id"]

    second = parse_sse(
        chat(client, tenant_headers, "region=210204", session_id=session_id)
    )
    conditions = dict(second)["conditions"]
    assert conditions["region"] == "210204"


def test_cards_returned_when_match(
    client, db_session, merchant, tenant_headers, llm_stub
) -> None:
    for index in range(6):
        make_listing(
            db_session,
            merchant.id,
            status="online",
            title=f"候选{index}",
            rooms=2,
            rent=200000 + index * 10000,
        )

    events = parse_sse(chat(client, tenant_headers, "两室 3000 以内"))
    names = event_names(events)
    assert "cards" in names

    cards = dict(events)["cards"]["items"]
    assert 1 <= len(cards) <= 4
    for card in cards:
        assert {"id", "title", "rent", "cover"} <= set(card)


def test_card_ids_are_online_listings(
    client, db_session, merchant, tenant_headers, llm_stub
) -> None:
    listing = make_listing(db_session, merchant.id, status="online", rooms=2)
    events = parse_sse(chat(client, tenant_headers, "两室"))
    cards = dict(events)["cards"]["items"]
    ids = [card["id"] for card in cards]
    assert listing.id in ids

    detail = client.get(f"/api/v1/listings/{listing.id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "online"


def test_no_cards_when_no_conditions(
    client, db_session, tenant_headers, llm_stub
) -> None:
    events = parse_sse(chat(client, tenant_headers, "你好"))
    assert "cards" not in event_names(events) or not dict(events)["cards"]["items"]


# ------------------------------------------------------------------ 降级


def test_degraded_emits_error_then_done(client, db_session, tenant_headers, llm_down) -> None:
    body = chat(client, tenant_headers, "沙河口 两室 3000 以内")
    events = parse_sse(body)
    names = event_names(events)

    assert "error" in names
    assert names[-1] == "done"
    assert names.index("error") < names.index("done")
    assert dict(events)["error"]["code"] == "AI_UPSTREAM_UNAVAILABLE"


def test_degraded_still_returns_rule_conditions(
    client, db_session, tenant_headers, llm_down
) -> None:
    events = parse_sse(chat(client, tenant_headers, "沙河口 两室 3000 以内 有电梯"))
    conditions = dict(events)["conditions"]
    assert conditions["region"] == "210204"
    assert conditions["rooms"] == 2
    assert conditions["rent_max"] == 300000
    assert conditions["has_elevator"] is True


def test_degraded_messages_persisted(
    client, db_session, tenant_headers, llm_down
) -> None:
    events = parse_sse(chat(client, tenant_headers, "两室 3000 以内"))
    session_id = dict(events)["done"]["session_id"]

    items = client.get(
        f"/api/v1/ai/sessions/{session_id}/messages", headers=tenant_headers
    ).json()["items"]
    assert len(items) == 2
    assert items[1]["payload"]["degraded"] is True


def test_llm_disabled_also_degrades(
    client, db_session, tenant_headers, llm_disabled
) -> None:
    events = parse_sse(chat(client, tenant_headers, "两室"))
    names = event_names(events)
    assert "error" in names and names[-1] == "done"


# ------------------------------------------------------------------ 参考价


def _seed_stats(db_session, *, region="210204", rooms=2, bucket="70-90", rent_type="whole"):
    from app.repositories import ai_repo

    return ai_repo.upsert_stat(
        db_session,
        region_code=region,
        rooms=rooms,
        area_bucket=bucket,
        rent_type=rent_type,
        stat_date=date.today(),
        sample_count=12,
        p25=260000,
        p50=300000,
        p75=340000,
    )


def test_price_reference_with_enough_samples(
    client, db_session, merchant_headers
) -> None:
    _seed_stats(db_session)
    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210204", "rooms": 2, "area": 80},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["relaxed"] is False
    assert body["range"]["min"] <= body["range"]["median"] <= body["range"]["max"]
    assert body["sample_count"] == 12


def test_price_reference_relaxes_when_few_samples(
    client, db_session, merchant_headers
) -> None:
    _seed_stats(db_session, rooms=2)
    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210204", "rooms": 3, "area": 60},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["relaxed"] is True
    assert "rooms" in body["relaxed_on"]
    assert "放宽" in body["note"]


def test_price_reference_empty_table_returns_relaxed(
    client, db_session, merchant_headers
) -> None:
    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210202", "rooms": 2, "area": 80},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["relaxed"] is True
    assert body["sample_count"] == 0
    assert body["note"]


def test_price_reference_peers_have_no_merchant_info(
    client, db_session, merchant, merchant_headers
) -> None:
    for _ in range(7):
        make_listing(db_session, merchant.id, status="online", area=Decimal("80.0"))

    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210204", "rooms": 2, "area": 80},
    )
    peers = resp.json()["peers"]
    assert len(peers) <= 5
    for peer in peers:
        assert set(peer) == {"title", "area", "decoration", "rent"}


def test_price_reference_by_listing_id(
    client, db_session, merchant, merchant_headers
) -> None:
    listing = make_listing(db_session, merchant.id, status="online")
    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"listing_id": listing.id},
    )
    assert resp.status_code == 200
    assert "range" in resp.json()


def test_price_reference_requires_three_fields(
    client, db_session, merchant_headers
) -> None:
    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210204", "rooms": 2},
    )
    assert resp.status_code == 422


def test_price_reference_merchant_only(client, db_session, tenant_headers) -> None:
    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=tenant_headers,
        json={"region_code": "210204", "rooms": 2, "area": 80},
    )
    assert resp.status_code == 403


def test_price_reference_reads_latest_stat_date(
    client, db_session, merchant_headers
) -> None:
    """同分组有两天数据时，取 stat_date 最近的一行。"""
    from app.repositories import ai_repo

    ai_repo.upsert_stat(
        db_session,
        region_code="210204",
        rooms=2,
        area_bucket="70-90",
        rent_type="whole",
        stat_date=date.today() - timedelta(days=5),
        sample_count=20,
        p25=100000,
        p50=120000,
        p75=140000,
    )
    ai_repo.upsert_stat(
        db_session,
        region_code="210204",
        rooms=2,
        area_bucket="70-90",
        rent_type="whole",
        stat_date=date.today(),
        sample_count=30,
        p25=260000,
        p50=300000,
        p75=340000,
    )
    db_session.flush()

    body = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210204", "rooms": 2, "area": 80},
    ).json()
    assert body["range"]["median"] == 300000
    assert body["sample_count"] == 30


# ------------------------------------------------------------------ 文案候选


@pytest.fixture()
def llm_complete(monkeypatch):
    def _fake(_messages):
        return (
            "沙河口精装两室整租\n\n"
            "南向采光，家电齐全。\n\n"
            "拎包入住，随时看房。"
        )

    monkeypatch.setattr(ai_client, "complete", _fake)
    return _fake


def test_copy_returns_three_candidates(
    client, db_session, merchant_headers, llm_complete
) -> None:
    resp = client.post(
        "/api/v1/ai/copy",
        headers=merchant_headers,
        json={
            "field": "title",
            "draft": {
                "region_code": "210204",
                "area": 80,
                "rooms": 2,
                "rent": 300000,
                "decoration": "fine",
            },
        },
    )
    assert resp.status_code == 200, resp.text
    candidates = resp.json()["candidates"]
    assert len(candidates) == 3
    for item in candidates:
        assert set(item) == {"text", "valid", "violations"}


def test_copy_requires_area(client, db_session, merchant_headers, llm_complete) -> None:
    """面积缺失时直接 422，不请求模型。"""
    resp = client.post(
        "/api/v1/ai/copy",
        headers=merchant_headers,
        json={"field": "title", "draft": {"region_code": "210204", "rooms": 2}},
    )
    assert resp.status_code == 422


def test_copy_flags_community_not_filled(
    client, db_session, merchant_headers, monkeypatch
) -> None:
    """房源未填小区时，候选出现小区名应判 valid=false，violations 含「小区」。"""

    def _fake(_messages):
        return "星海人家精装两室\n\n沙河口两室整租\n\n采光好的两室"

    monkeypatch.setattr(ai_client, "complete", _fake)

    resp = client.post(
        "/api/v1/ai/copy",
        headers=merchant_headers,
        json={"field": "title", "draft": {"region_code": "210204", "area": 80, "rooms": 2}},
    )
    candidates = resp.json()["candidates"]
    first = candidates[0]
    assert first["valid"] is False
    assert "小区" in first["violations"]

    ok = [item for item in candidates if item["valid"]]
    assert ok, "至少应有一条不越界的候选"


def test_copy_llm_down_returns_503(client, db_session, merchant_headers, monkeypatch) -> None:
    def _boom(_messages):
        raise ai_client.AiUpstreamError("连接被拒绝")

    monkeypatch.setattr(ai_client, "complete", _boom)
    resp = client.post(
        "/api/v1/ai/copy",
        headers=merchant_headers,
        json={"field": "title", "draft": {"area": 80, "rooms": 2}},
    )
    assert resp.status_code == 503
    assert resp.json()["code"] == "AI_UPSTREAM_UNAVAILABLE"


def test_copy_merchant_only(client, db_session, tenant_headers) -> None:
    resp = client.post(
        "/api/v1/ai/copy",
        headers=tenant_headers,
        json={"field": "title", "draft": {"area": 80}},
    )
    assert resp.status_code == 403


def test_copy_formats_rent_in_yuan_and_merges_draft_over_listing(
    client, db_session, merchant, merchant_headers, monkeypatch
) -> None:
    """月租以分存储但传给模型应换算为元，且同时传 listing_id + draft 时以 draft 新填值为准。"""
    listing = make_listing(
        db_session,
        merchant.id,
        status="draft",
        rent=50000,
        decoration="rough",
        area=Decimal("6.0"),
        rooms=1,
    )
    captured: list[list[dict[str, str]]] = []

    def _fake(messages):
        captured.append(messages)
        return (
            "金州区6平方米精装单间，月租500元，拎包入住。\n\n"
            "6平精装一室，月租金500元，5层采光充足。\n\n"
            "精装合租单间6平方米，500元每月。"
        )

    monkeypatch.setattr(ai_client, "complete", _fake)
    resp = client.post(
        "/api/v1/ai/copy",
        headers=merchant_headers,
        json={
            "listing_id": listing.id,
            "field": "description",
            "draft": {
                "region_code": "210213",
                "area": 6,
                "rooms": 1,
                "floor": 5,
                "total_floor": 7,
                "rent": 50000,
                "decoration": "fine",
                "rent_type": "shared",
            },
        },
    )
    assert resp.status_code == 200, resp.text
    user_prompt = captured[0][1]["content"]
    assert "500 元/月" in user_prompt
    assert "50000" not in user_prompt
    assert "装修：精装" in user_prompt
    assert "毛坯" not in user_prompt
    candidates = resp.json()["candidates"]
    assert all(c["valid"] for c in candidates), candidates


def test_price_reference_relaxes_rent_type_when_shared_stats_absent(
    client, db_session, merchant_headers
) -> None:
    """某区域仅有整租统计行而查询合租时，应继续放宽 rent_type 返回同区域真实区间而非 0。"""
    _seed_stats(db_session, region="210213", rooms=2, bucket="70-90", rent_type="whole")
    resp = client.post(
        "/api/v1/ai/price-reference",
        headers=merchant_headers,
        json={"region_code": "210213", "rooms": 1, "area": 6, "rent_type": "shared"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["relaxed"] is True
    assert "rent_type" in body["relaxed_on"]
    assert body["range"]["median"] == 300000
    assert body["effective_count"] == 12
