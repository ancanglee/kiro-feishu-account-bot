"""JWT 认证与依赖。

平台 OAuth 回调后签发 JWT（载 user_id/name/channel），前端持 Bearer 调 API。
管理员判定按来源平台的 Provider.admin_ids()（飞书 admin_open_ids / 企业微信 admin_userids）。
"""
from __future__ import annotations

import time

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.channels.base import CHANNEL_FEISHU
from app.config import settings

_ALGO = "HS256"
_TTL = 7 * 24 * 3600  # 7 天

_bearer = HTTPBearer(auto_error=False)


def issue_token(user_id: str, name: str, channel: str = CHANNEL_FEISHU) -> str:
    payload = {"sub": user_id, "name": name, "ch": channel,
               "iat": int(time.time()), "exp": int(time.time()) + _TTL}
    return jwt.encode(payload, settings.jwt_secret, algorithm=_ALGO)


def _decode(token: str) -> dict:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[_ALGO])
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, f"无效 token: {exc}")


class CurrentUser:
    def __init__(self, user_id: str, name: str, channel: str = CHANNEL_FEISHU):
        self.user_id = user_id
        self.open_id = user_id  # 历史别名：现有代码大量按 .open_id 读取，保留以零改动
        self.name = name
        self.channel = channel
        from app.channels import get_provider
        self.is_admin = user_id in get_provider(channel).admin_ids()


def current_user(cred: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> CurrentUser:
    if cred is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少认证")
    data = _decode(cred.credentials)
    return CurrentUser(user_id=data["sub"], name=data.get("name", ""),
                       channel=data.get("ch", CHANNEL_FEISHU))


def require_admin(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "需要管理员权限")
    return user
