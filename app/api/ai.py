"""AI 服务路由（02 第 3.6 节）。只做参数校验与编排。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.core.deps import CurrentUser, DbDep, require_role
from app.schemas.ai import (
    ChatMessagesPage,
    ChatReq,
    CopyReq,
    CopyResp,
    PriceReq,
    PriceResp,
)
from app.services import ai_copy, ai_price, ai_service

router = APIRouter(prefix="/ai", tags=["ai"])


@router.post("/chat", summary="多轮找房对话（SSE）")
def chat(db: DbDep, user: CurrentUser, payload: ChatReq) -> StreamingResponse:
    # 建流前的错误必须在这里抛，才能返回 404；
    # 一旦 StreamingResponse 开始发送，业务异常就无法再转成状态码
    ai_service.ensure_session(db, int(user.id), payload)  # type: ignore[attr-defined]
    return StreamingResponse(
        ai_service.stream(db, int(user.id), payload),  # type: ignore[attr-defined]
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get(
    "/sessions/{session_id}/messages",
    response_model=ChatMessagesPage,
    summary="会话消息（时间正序）",
)
def session_messages(
    db: DbDep, user: CurrentUser, session_id: int
) -> ChatMessagesPage:
    items = ai_service.messages(db, session_id, int(user.id))  # type: ignore[attr-defined]
    return ChatMessagesPage(items=items)


@router.post(
    "/price-reference",
    response_model=PriceResp,
    summary="参考价（商家）",
    dependencies=[Depends(require_role("merchant"))],
)
def price_reference(
    db: DbDep,
    user: CurrentUser,
    payload: PriceReq,
) -> PriceResp:
    return ai_price.price_reference(
        db,
        merchant_id=int(user.id),  # type: ignore[attr-defined]
        listing_id=payload.listing_id,
        region_code=payload.region_code,
        rooms=payload.rooms,
        area=payload.area,
        rent_type=payload.rent_type,
    )


@router.post(
    "/copy",
    response_model=CopyResp,
    summary="文案候选（商家）",
    dependencies=[Depends(require_role("merchant"))],
)
def copy_generate(db: DbDep, user: CurrentUser, payload: CopyReq) -> CopyResp:
    return ai_copy.generate(db, int(user.id), payload)  # type: ignore[attr-defined]
