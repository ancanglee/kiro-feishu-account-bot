"""企业微信 OpenAPI 客户端：OAuth 登录 + 模板卡片消息收发。

仅封装 HTTP API（access_token / OAuth / 发卡片 / 更新模板卡片）。回调接收与
加解密见 wecom_crypto.py + routers/wecom_callback.py。

API 文档：https://developer.work.weixin.qq.com/document/path/90664
"""
from __future__ import annotations

import logging
import time
import urllib.parse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

BASE = "https://qyapi.weixin.qq.com/cgi-bin"
OAUTH_AUTHORIZE = "https://open.weixin.qq.com/connect/oauth2/authorize"

# access_token 缓存（企业微信有效期 ~7200s）
_token_cache: dict = {"token": "", "exp": 0}


def get_access_token() -> str:
    if _token_cache["token"] and time.time() < _token_cache["exp"] - 60:
        return _token_cache["token"]
    resp = httpx.get(
        f"{BASE}/gettoken",
        params={"corpid": settings.wecom_corp_id, "corpsecret": settings.wecom_secret},
        timeout=10,
    )
    data = resp.json()
    if data.get("errcode") != 0:
        raise RuntimeError(f"获取 access_token 失败: {data}")
    _token_cache["token"] = data["access_token"]
    _token_cache["exp"] = time.time() + data.get("expires_in", 7200)
    return _token_cache["token"]


# ---------------------------------------------------------------------------
# OAuth 登录（企业内网页授权）
# ---------------------------------------------------------------------------

def oauth_authorize_url(state: str) -> str:
    """生成企业微信网页授权跳转 URL。

    snsapi_base：静默授权，仅拿 userid（不弹确认页，企业内浏览器适用）。
    """
    params = {
        "appid": settings.wecom_corp_id,
        "redirect_uri": settings.wecom_redirect_uri,
        "response_type": "code",
        "scope": "snsapi_base",
        "state": state,
        "agentid": settings.wecom_agent_id,
    }
    return f"{OAUTH_AUTHORIZE}?{urllib.parse.urlencode(params)}#wechat_redirect"


def oauth_get_userid(code: str) -> str:
    """用 OAuth code 换企业内 userid。"""
    token = get_access_token()
    resp = httpx.get(
        f"{BASE}/auth/getuserinfo",
        params={"access_token": token, "code": code},
        timeout=10,
    )
    data = resp.json()
    if data.get("errcode") != 0:
        raise RuntimeError(f"OAuth 换 userid 失败: {data}")
    # 企业成员返回 userid；外部联系人返回 external_userid（本系统只服务企业成员）
    return data.get("userid", "")


def get_user_detail(userid: str) -> dict:
    """读成员详情补全 name/email。失败返回空字段（不阻断登录）。"""
    try:
        token = get_access_token()
        resp = httpx.get(
            f"{BASE}/user/get",
            params={"access_token": token, "userid": userid},
            timeout=10,
        )
        data = resp.json()
        if data.get("errcode") != 0:
            logger.warning("读取企业微信成员详情失败 userid=%s: %s", userid, data)
            return {"name": "", "email": ""}
        return {
            "name": data.get("name", ""),
            "email": data.get("biz_mail") or data.get("email", ""),
        }
    except Exception:
        logger.exception("读取企业微信成员详情异常 userid=%s", userid)
        return {"name": "", "email": ""}


# ---------------------------------------------------------------------------
# 模板卡片消息
# ---------------------------------------------------------------------------

def send_template_card(touser: str, template_card: dict) -> str:
    """给指定成员发交互模板卡片。返回 response_code（用于后续更新卡片）。

    注意：企业微信「按钮交互型」卡片的 response_code 在发送响应里返回，用于
    被动更新该卡片；若过期则需在用户点击回调里拿新的 ResponseCode。
    """
    token = get_access_token()
    resp = httpx.post(
        f"{BASE}/message/send",
        params={"access_token": token},
        json={
            "touser": touser,
            "msgtype": "template_card",
            "agentid": int(settings.wecom_agent_id) if settings.wecom_agent_id else 0,
            "template_card": template_card,
        },
        timeout=10,
    )
    data = resp.json()
    if data.get("errcode") != 0:
        raise RuntimeError(f"发送模板卡片失败: {data}")
    return data.get("response_code", "")


def update_template_card(userids: list[str], response_code: str,
                         template_card: dict) -> None:
    """更新已点击的模板卡片（审批后替换为终态卡）。

    依赖点击回调带回的 response_code（有时效/次数限制）。失败仅告警，不抛。
    """
    token = get_access_token()
    resp = httpx.post(
        f"{BASE}/message/update_template_card",
        params={"access_token": token},
        json={
            "userids": userids,
            "agentid": int(settings.wecom_agent_id) if settings.wecom_agent_id else 0,
            "response_code": response_code,
            "template_card": template_card,
        },
        timeout=10,
    )
    data = resp.json()
    if data.get("errcode") != 0:
        logger.warning("更新模板卡片失败 userids=%s: %s", userids, data)
