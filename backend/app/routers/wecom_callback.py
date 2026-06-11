"""企业微信回调路由：URL 验证（GET）+ 卡片审批事件（POST）。

与飞书 WS 不同：企业微信服务器 POST 加密 XML 到本路由（需公网 HTTPS）。
- GET：企业微信后台保存回调 URL 时的验证，解出 echostr 明文原样返回。
- POST：解密 XML → 若为 template_card_event 卡片按钮事件 → 校验管理员 →
  claim_approve/reject → 即时把卡片更新为「处理中/终态」→ 后台线程跑开通 + 通知。

企业微信回调有 ~5s 超时，故开通在后台线程执行（同飞书 WS 模式）。
"""
from __future__ import annotations

import logging
import threading
import xml.etree.ElementTree as ET

from fastapi import APIRouter, HTTPException, Request, Response

from app.approval import ApprovalService
from app.channels.wecom_provider import _encode_handle
from app.config import settings
from app.request_store import APPROVED, EXECUTED, PENDING

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/wecom", tags=["wecom"])


def _crypto():
    from app.wecom_crypto import WXBizMsgCrypt
    return WXBizMsgCrypt(settings.wecom_token, settings.wecom_encoding_aes_key,
                         settings.wecom_corp_id)


def _run_execution(request_id: str, reviewer_name: str) -> None:
    """后台线程：执行已 approved 的申请 + 通知（按 channel 回企业微信）。"""
    try:
        svc = ApprovalService()
        req = svc.execute_approved(request_id)
        if req:
            svc.notify_after_execution(req, reviewer_name)
    except Exception:
        logger.exception("企业微信后台执行审批失败: %s", request_id)


@router.get("/callback")
def verify(msg_signature: str, timestamp: str, nonce: str, echostr: str):
    """企业微信后台「保存回调 URL」时的验证。"""
    if not settings.wecom_enabled():
        raise HTTPException(501, "企业微信渠道未启用")
    try:
        plain = _crypto().verify_url(msg_signature, timestamp, nonce, echostr)
    except Exception as e:  # noqa: BLE001
        logger.warning("企业微信 URL 验证失败: %s", e)
        raise HTTPException(400, "URL 验证失败")
    return Response(content=plain, media_type="text/plain")


@router.post("/callback")
async def callback(request: Request, msg_signature: str, timestamp: str, nonce: str):
    """接收卡片按钮事件，分发到审批逻辑。必须 ~5s 内返回。"""
    if not settings.wecom_enabled():
        raise HTTPException(501, "企业微信渠道未启用")
    body = (await request.body()).decode("utf-8")
    try:
        plain = _crypto().decrypt_msg(body, msg_signature, timestamp, nonce)
    except Exception as e:  # noqa: BLE001
        logger.warning("企业微信回调解密失败: %s", e)
        raise HTTPException(400, "解密失败")

    try:
        root = ET.fromstring(plain)
    except Exception:  # noqa: BLE001
        return Response(content="", media_type="text/plain")

    event = (root.findtext("Event") or "").strip()
    if event != "template_card_event":
        # 其它事件（关注/进入应用等）暂不处理，回空串即可
        return Response(content="", media_type="text/plain")

    userid = root.findtext("FromUserName") or ""
    event_key = root.findtext("EventKey") or ""
    response_code = root.findtext("ResponseCode") or ""
    action, _, request_id = event_key.partition(":")

    _handle_card_action(userid, action, request_id, response_code)
    # 卡片更新已在 _handle_card_action 内完成；回空串结束本次回调
    return Response(content="", media_type="text/plain")


def _handle_card_action(userid: str, action: str, request_id: str,
                        response_code: str) -> None:
    """企业微信卡片按钮事件处理（与 feishu_ws.handle_card_action 等价）。"""
    if userid not in settings.wecom_admin_id_set():
        logger.warning("非企业微信管理员尝试审批: %s", userid)
        return
    if action not in ("approve", "reject") or not request_id:
        return

    svc = ApprovalService()
    req = svc.requests.get(request_id)
    if not req or req.status != PENDING:
        return

    reviewer_name = userid  # 简化：用 userid 作展示名（可后续查通讯录）
    # 用点击回调带回的新 response_code 覆盖卡片句柄（比 push 时的更可靠，且 response_code
    # 通常一次性，故不发「处理中」中间态，由后台执行后一次性更新为终态）。
    handle = _encode_handle(userid, response_code)

    if action == "approve":
        if not svc.claim_approve(request_id, userid):
            return
        svc.requests.update_fields(request_id, notify_message_ids=[handle])
        threading.Thread(target=_run_execution, args=(request_id, reviewer_name),
                         daemon=True).start()
    else:  # reject
        if not svc.claim_reject(request_id, userid):
            return
        rejected = svc.requests.get(request_id) or req
        rejected.notify_message_ids = [handle]
        svc.notify_after_execution(rejected, reviewer_name)
