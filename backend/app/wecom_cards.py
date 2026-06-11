"""企业微信模板卡片（template_card）模板。

与飞书卡片（cards.py）对应，但结构是企业微信 template_card：
- 待审批：button_interaction 型，button_list 的 key 编码为 "action:request_id"
  （企业微信回调只回传 EventKey 字符串，不像飞书是 value dict）
- 处理中/终态：text_notice 型（无按钮）
- 申请人结果通知：text_notice 型

文案对齐 cards.py 的 TYPE_LABEL / TIER_LABEL。
"""
from __future__ import annotations

from app.cards import TIER_LABEL, TYPE_LABEL


def _horizontal(req_type: str, applicant: str, payload: dict) -> list[dict]:
    rows = [
        {"keyname": "申请人", "value": applicant},
        {"keyname": "类型", "value": TYPE_LABEL.get(req_type, req_type)},
    ]
    if req_type == "apply":
        rows += [
            {"keyname": "用户名", "value": payload.get("username", "")},
            {"keyname": "邮箱", "value": payload.get("email", "")},
            {"keyname": "分组", "value": payload.get("group", "")},
            {"keyname": "套餐",
             "value": TIER_LABEL.get(payload.get("tier", ""), payload.get("tier", ""))},
        ]
    elif req_type == "upgrade":
        rows += [
            {"keyname": "用户名", "value": payload.get("username", "")},
            {"keyname": "目标套餐",
             "value": TIER_LABEL.get(payload.get("target_tier", ""),
                                     payload.get("target_tier", ""))},
        ]
    elif req_type == "quota_increase":
        rows.append({"keyname": "申请配额", "value": str(payload.get("requested_quota", ""))})
    return rows


def build_approval_card(request_id: str, req_type: str, applicant: str,
                        payload: dict) -> dict:
    """待审批卡片（button_interaction，含通过/拒绝按钮）。

    button.key = "approve:<request_id>" / "reject:<request_id>"，回调按 ":" 拆解。
    task_id 用 request_id 保证同一申请的卡片可被 update_template_card 定位。
    """
    return {
        "card_type": "button_interaction",
        "main_title": {
            "title": f"Kiro 申请待审批 · {TYPE_LABEL.get(req_type, req_type)}",
            "desc": "请审批以下账号申请",
        },
        "horizontal_content_list": _horizontal(req_type, applicant, payload),
        "button_list": [
            {"text": "✅ 通过", "style": 1, "key": f"approve:{request_id}"},
            {"text": "❌ 拒绝", "style": 3, "key": f"reject:{request_id}"},
        ],
        "task_id": request_id,
    }


def build_status_card(req_type: str, applicant: str, payload: dict, reviewer: str,
                      *, processing: bool = False, approved: bool = False,
                      detail: str = "") -> dict:
    """处理中 / 终态卡片（text_notice，无按钮），用于替换审批卡片。"""
    if processing:
        title = f"⏳ 处理中 · {TYPE_LABEL.get(req_type, req_type)}"
        sub = f"审批人：{reviewer} · 正在执行开通…"
    else:
        icon = "✅ 已通过" if approved else "❌ 已拒绝"
        title = f"{icon} · {TYPE_LABEL.get(req_type, req_type)}"
        sub = f"审批人：{reviewer}"
        if detail:
            sub += f" · {detail}"
    return {
        "card_type": "text_notice",
        "main_title": {"title": title, "desc": ""},
        "horizontal_content_list": _horizontal(req_type, applicant, payload),
        "sub_title_text": sub,
    }


def build_user_result_card(req_type: str, payload: dict, *, success: bool,
                           sign_in_url: str = "", reason: str = "") -> dict:
    """通知申请人结果（text_notice）。"""
    label = TYPE_LABEL.get(req_type, req_type)
    if success:
        title = "✅ 申请已通过"
        rows = [{"keyname": "结果", "value": f"「{label}」已通过"}]
        if req_type == "apply":
            rows.append({"keyname": "用户名", "value": payload.get("username", "")})
            if sign_in_url:
                rows.append({"keyname": "登录地址", "value": sign_in_url})
        sub = "请查收邮箱中的密码设置邮件。" if req_type == "apply" else ""
    else:
        title = "❌ 申请未通过"
        rows = [{"keyname": "结果", "value": f"「{label}」未通过"}]
        if reason:
            rows.append({"keyname": "原因", "value": reason})
        sub = ""
    return {
        "card_type": "text_notice",
        "main_title": {"title": title, "desc": ""},
        "horizontal_content_list": rows,
        "sub_title_text": sub,
    }
