"""飞书渠道 Provider。

包裹现有 app.feishu（HTTP API）+ app.cards（卡片模板）。飞书的 WebSocket 长连接
（feishu_ws.py）与 HTTP 行为完全不变，本类只是把它们收敛到统一接口。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app import cards, feishu
from app.channels.base import CHANNEL_FEISHU
from app.config import settings

if TYPE_CHECKING:
    from app.request_store import Request

logger = logging.getLogger(__name__)


class FeishuProvider:
    name = CHANNEL_FEISHU

    # ---- OAuth ----
    def oauth_authorize_url(self, state: str) -> str:
        return feishu.oauth_authorize_url(state)

    def oauth_exchange_user(self, code: str) -> dict:
        info = feishu.oauth_exchange_user(code)
        # 统一字段：open_id -> user_id（保留原始字段供需要者）
        return {
            "user_id": info.get("open_id", ""),
            "name": info.get("name", ""),
            "email": info.get("email", ""),
            "open_id": info.get("open_id", ""),
            "union_id": info.get("union_id", ""),
            "avatar_url": info.get("avatar_url", ""),
        }

    # ---- 管理员 ----
    def admin_ids(self) -> set[str]:
        return settings.admin_id_set()

    # ---- 审批卡片 ----
    def push_approval(self, admin_id: str, req: "Request") -> str:
        card = cards.build_approval_card(
            req.request_id, req.type, req.user_name, req.payload)
        return feishu.send_card(admin_id, card)

    def update_approval_card(
        self, handle: str, req: "Request", reviewer_name: str,
        *, approved: bool, processing: bool = False, detail: str = "",
    ) -> None:
        if processing:
            card = cards.build_processing_card(
                req.type, req.user_name, req.payload, reviewer_name)
        else:
            card = cards.build_final_card(
                req.type, req.user_name, req.payload, reviewer_name,
                approved=approved, detail=detail)
        feishu.update_card(handle, card)

    def notify_applicant(
        self, user_id: str, req: "Request", *, success: bool,
        sign_in_url: str = "", reason: str = "",
    ) -> None:
        card = cards.build_user_result_card(
            req.type, req.payload, success=success,
            sign_in_url=sign_in_url, reason=reason)
        feishu.send_card(user_id, card)
