"""多轮找房对话（02 第 3.6 节 `POST /ai/chat`）。

事件顺序固定：`delta` → `conditions` →（可选 `options`）→（可选 `cards`）→ `done`。
模型不可用时：先推 `error`，再推规则抽取得到的 `conditions` 与 `cards`，最后 `done`——
**连接不会挂住，规则结果也不会丢**（03 的 REQ-AI-07）。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.repositories import ai_repo
from app.schemas.ai import ChatReq
from app.services import ai_client, ai_rules, listing_service, search_service

#: 候选卡片最多几张
MAX_CARDS = 4


@dataclass
class ChatOutcome:
    """一次对话的处理结果，供 SSE 生成器逐段吐出。"""

    session_id: int
    message_id: int
    text: str
    conditions: dict[str, Any]
    options: list[dict[str, Any]] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)
    degraded: bool = False
    error: dict[str, str] | None = None


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _conditions_to_filters(conditions: dict[str, Any]) -> search_service.SearchFilters:
    return search_service.SearchFilters(
        keyword=conditions.get("keyword"),
        region=conditions.get("region"),
        metro_line=conditions.get("metro_line"),
        rent_min=conditions.get("rent_min"),
        rent_max=conditions.get("rent_max"),
        rooms=str(conditions["rooms"]) if conditions.get("rooms") else None,
        rent_type=conditions.get("rent_type"),
        house_type=conditions.get("house_type"),
        orientation=conditions.get("orientation"),
        has_elevator=conditions.get("has_elevator"),
        near_metro=conditions.get("near_metro"),
    )


def _cards_for(db: Session, conditions: dict[str, Any]) -> list[dict[str, Any]]:
    if not conditions:
        return []
    page = listing_service.list_listings(
        db, _conditions_to_filters(conditions), sort="composite", limit=MAX_CARDS
    )
    return [item.model_dump() for item in page.items]


def ensure_session(db: Session, user_id: int, payload: ChatReq) -> None:
    """建流前的前置校验：会话不存在或不属于本人时抛 404。

    必须在 StreamingResponse 开始之前调用，否则状态码已经发出去了。
    """
    if payload.session_id is None:
        return
    session = ai_repo.get_session(db, payload.session_id)
    if session is None or session.user_id != user_id:
        raise AppError(ErrorCode.AI_SESSION_NOT_FOUND, "会话不存在")
    if session.scene != payload.scene:
        raise AppError(
            ErrorCode.AI_SESSION_NOT_FOUND,
            "会话场景不一致",
            {"scene": session.scene},
        )


def _resolve_session(db: Session, user_id: int, payload: ChatReq):
    session: Any
    if payload.session_id is None:
        session = ai_repo.create_session(db, user_id, payload.scene, {})
        return session, {}
    session = ai_repo.get_session(db, payload.session_id)
    if session is None or session.user_id != user_id:
        raise AppError(ErrorCode.AI_SESSION_NOT_FOUND, "会话不存在")
    if session.scene != payload.scene:
        raise AppError(
            ErrorCode.AI_SESSION_NOT_FOUND,
            "会话场景不一致",
            {"scene": session.scene},
        )
    return session, dict(session.context or {})


def _apply_option_choice(message: str, context: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """用户在澄清选项里点了一条（形如 `region=210204:星海广场`）时直接采用。"""
    text = message.strip()
    if not text.startswith("region="):
        return {}, False
    value = text.split("=", 1)[1].strip()
    code = value.split(":", 1)[0]
    return {"region": code}, True


def prepare(db: Session, user_id: int, payload: ChatReq) -> ChatOutcome:
    """落库用户消息、抽条件、检索候选，返回待推送的结果。

    模型调用放在 SSE 生成器里，这样 delta 能真正边生成边推。
    """
    session, context = _resolve_session(db, user_id, payload)

    ai_repo.add_message(
        db, session_id=session.id, role="user", content=payload.message, payload={}
    )
    db.flush()

    chosen, is_choice = _apply_option_choice(payload.message, context)
    if is_choice:
        merged = ai_rules.merge_conditions(context, chosen)
        extracted = ai_rules.Extracted(conditions={})
    else:
        extracted = ai_rules.extract(payload.message)
        merged = ai_rules.merge_conditions(context, extracted.conditions)

    ai_repo.update_context(db, session, merged)
    cards = _cards_for(db, merged)

    return ChatOutcome(
        session_id=session.id,
        message_id=0,  # 落库后再回填
        text=ai_rules.describe(merged),
        conditions=merged,
        options=extracted.options,
        cards=cards,
    )


def stream(db: Session, user_id: int, payload: ChatReq) -> Iterator[str]:
    """SSE 生成器。顺序固定，且任何异常都能收敛到 `done`。"""
    try:
        outcome = prepare(db, user_id, payload)
    except AppError:
        # 建流前的错误按 02 约定用 HTTP 状态返回，不走流
        raise

    # 1. delta：优先让模型流式说，失败就降级
    degraded = False
    error_payload: dict[str, str] | None = None
    delivered: list[str] = []

    if ai_client.enabled():
        try:
            for piece in ai_client.stream_chat(_chat_messages(db, outcome, payload)):
                delivered.append(piece)
                yield _sse("delta", {"text": piece})
        except ai_client.AiUpstreamError as exc:
            degraded = True
            error_payload = {
                "code": ErrorCode.AI_UPSTREAM_UNAVAILABLE.value,
                "message": f"智能回答暂不可用，已改用条件筛选（{exc}）",
            }
    else:
        degraded = True
        error_payload = {
            "code": ErrorCode.AI_UPSTREAM_UNAVAILABLE.value,
            "message": "智能回答暂不可用，已改用条件筛选",
        }

    if not delivered:
        # 降级或模型没吐字时，用规则生成的说明兜底，保证 delta 一定存在
        fallback = outcome.text
        delivered.append(fallback)
        yield _sse("delta", {"text": fallback})

    # 2. error：降级时先告知，再继续给结构化结果
    if error_payload is not None:
        yield _sse("error", error_payload)

    # 3. conditions
    yield _sse("conditions", outcome.conditions)

    # 4. options（有歧义时）
    for group in outcome.options:
        yield _sse("options", group)

    # 5. cards
    if outcome.cards:
        yield _sse("cards", {"items": outcome.cards})

    # 6. done：落库助手消息后回传 id
    assistant = ai_repo.add_message(
        db,
        session_id=outcome.session_id,
        role="assistant",
        content="".join(delivered),
        payload={
            "conditions": outcome.conditions,
            "options": outcome.options,
            "cards": outcome.cards,
            "degraded": degraded,
        },
    )
    db.commit()
    yield _sse("done", {"session_id": outcome.session_id, "message_id": assistant.id})


def _chat_messages(db: Session, outcome: ChatOutcome, payload: ChatReq) -> list[dict[str, str]]:
    """把历史与当前条件拼成模型输入。"""
    history: list[dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "你是租房平台的找房助手，用简洁中文回答。"
                "已知筛选条件：" + json.dumps(outcome.conditions, ensure_ascii=False)
            ),
        }
    ]
    rows = ai_repo.messages_of(db, outcome.session_id)[-6:]
    for row in rows:
        history.append({"role": row.role, "content": row.content})
    return history


def messages(db: Session, session_id: int, user_id: int) -> list[dict[str, Any]]:
    session = ai_repo.get_session(db, session_id)
    if session is None or session.user_id != user_id:
        raise AppError(ErrorCode.AI_SESSION_NOT_FOUND, "会话不存在")
    return [
        {
            "id": item.id,
            "role": item.role,
            "content": item.content,
            "payload": item.payload,
            "created_at": item.created_at.isoformat() if item.created_at else "",
        }
        for item in ai_repo.messages_of(db, session_id)
    ]


def llm_ready() -> bool:
    return bool(settings.LLM_BASE_URL and settings.LLM_API_KEY and settings.LLM_MODEL)
