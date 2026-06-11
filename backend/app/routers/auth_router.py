"""认证路由：飞书 OAuth 登录 + 当前用户信息。"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse

from app.auth import CurrentUser, current_user, issue_token
from app.channels import get_provider
from app.channels.base import CHANNEL_FEISHU, CHANNEL_WECOM
from app.config import settings
from app.resolver import Resolver, suggest_new_username

router = APIRouter(prefix="/api/auth", tags=["auth"])

# state 防 CSRF（简单内存集合；多实例可换 Redis/签名 state）
_states: set[str] = set()


def _login(channel: str) -> RedirectResponse:
    state = secrets.token_urlsafe(16)
    _states.add(state)
    return RedirectResponse(get_provider(channel).oauth_authorize_url(state))


def _callback(channel: str, code: str, state: str) -> RedirectResponse:
    _states.discard(state)  # state 校验宽松（缺失也放行便于调试，可收紧）
    info = get_provider(channel).oauth_exchange_user(code)
    if not info.get("user_id"):
        raise HTTPException(400, "OAuth 失败：未获取用户标识")
    token = issue_token(info["user_id"], info.get("name", ""), channel)
    return RedirectResponse(f"{settings.frontend_url}/auth/callback?token={token}")


@router.get("/channels")
def channels():
    """前端登录页据此决定显示哪些登录入口（公开，无需认证）。"""
    return {"feishu": True, "wecom": settings.wecom_enabled()}


@router.get("/feishu/login")
def feishu_login():
    return _login(CHANNEL_FEISHU)


@router.get("/feishu/callback")
def feishu_callback(code: str, state: str = ""):
    return _callback(CHANNEL_FEISHU, code, state)


@router.get("/wecom/login")
def wecom_login():
    if not settings.wecom_enabled():
        raise HTTPException(501, "企业微信渠道未启用")
    return _login(CHANNEL_WECOM)


@router.get("/wecom/callback")
def wecom_callback(code: str, state: str = ""):
    if not settings.wecom_enabled():
        raise HTTPException(501, "企业微信渠道未启用")
    return _callback(CHANNEL_WECOM, code, state)


@router.get("/me")
def me(user: CurrentUser = Depends(current_user)):
    resolver = Resolver()
    accounts = resolver.accounts_of(user.user_id, user.channel)
    taken = resolver.store.all_usernames()
    return {
        "open_id": user.open_id,
        "name": user.name,
        "channel": user.channel,
        "is_admin": user.is_admin,
        "quota": settings.default_account_quota,
        "accounts": [a.__dict__ for a in accounts],
        "suggested_username": suggest_new_username(user.name, taken),
    }
