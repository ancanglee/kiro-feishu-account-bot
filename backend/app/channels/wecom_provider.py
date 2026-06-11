"""企业微信渠道 Provider。

包裹 app.wecom（HTTP API）+ app.wecom_cards（模板卡片）。与飞书最大不同：
- 卡片回调走公网 HTTPS（routers/wecom_callback.py），非 WS。
- 卡片更新依赖 response_code（有时效）：「卡片句柄」编码为 "userid|response_code"。
  更新失败时降级为直接给该 userid 重发一张终态卡片（保证结果可见，非阻断）。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app import wecom, wecom_cards
from app.channels.base import CHANNEL_WECOM
from app.config import settings

if TYPE_CHECKING:
    from app.request_store import Request

logger = logging.getLogger(__name__)


def _encode_handle(userid: str, response_code: str) -> str:
    return f"{userid}|{response_code}"


def _decode_handle(handle: str) -> tuple[str, str]:
    userid, _, response_code = handle.partition("|")
    return userid, response_code


class WeComProvider:
    name = CHANNEL_WECOM

    # ---- OAuth ----
    def oauth_authorize_url(self, state: str) -> str:
        return wecom.oauth_authorize_url(state)

    def oauth_exchange_user(self, code: str) -> dict:
        userid = wecom.oauth_get_userid(code)
        detail = wecom.get_user_detail(userid) if userid else {}
        return {
            "user_id": userid,
            "name": detail.get("name", "") or userid,
            "email": detail.get("email", ""),
        }

    # ---- 管理员 ----
    def admin_ids(self) -> set[str]:
        return settings.wecom_admin_id_set()

    # ---- 审批卡片 ----
    def push_approval(self, admin_id: str, req: "Request") -> str:
        card = wecom_cards.build_approval_card(
            req.request_id, req.type, req.user_name, req.payload)
        response_code = wecom.send_template_card(admin_id, card)
        return _encode_handle(admin_id, response_code)

    def update_approval_card(
        self, handle: str, req: "Request", reviewer_name: str,
        *, approved: bool, processing: bool = False, detail: str = "",
    ) -> None:
        userid, response_code = _decode_handle(handle)
        card = wecom_cards.build_status_card(
            req.type, req.user_name, req.payload, reviewer_name,
            processing=processing, approved=approved, detail=detail)
        if response_code:
            try:
                wecom.update_template_card([userid], response_code, card)
                return
            except Exception:
                logger.warning("update_template_card 失败，降级重发终态卡 userid=%s", userid)
        # 降级：response_code 缺失/过期 → 直接重发一张无按钮卡片
        try:
            wecom.send_template_card(userid, card)
        except Exception:
            logger.exception("企业微信卡片更新降级重发也失败 userid=%s", userid)

    def notify_applicant(
        self, user_id: str, req: "Request", *, success: bool,
        sign_in_url: str = "", reason: str = "",
    ) -> None:
        card = wecom_cards.build_user_result_card(
            req.type, req.payload, success=success,
            sign_in_url=sign_in_url, reason=reason)
        wecom.send_template_card(user_id, card)
