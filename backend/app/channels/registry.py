"""Provider 注册表：channel 标识 -> ChannelProvider 实例。

按 settings 是否配置决定可用 Provider：
- 飞书 Provider 始终注册（即便未配凭证，注册无副作用；真正发卡时才会用到凭证）。
- 企业微信 Provider 仅在 settings.wecom_enabled() 时注册（老部署零影响）。

Provider 是无状态单例，进程内缓存。
"""
from __future__ import annotations

import logging

from app.channels.base import CHANNEL_FEISHU, CHANNEL_WECOM, ChannelProvider
from app.config import settings

logger = logging.getLogger(__name__)

_cache: dict[str, ChannelProvider] = {}


def _build(channel: str) -> ChannelProvider:
    if channel == CHANNEL_FEISHU:
        from app.channels.feishu_provider import FeishuProvider
        return FeishuProvider()
    if channel == CHANNEL_WECOM:
        from app.channels.wecom_provider import WeComProvider
        return WeComProvider()
    raise ValueError(f"未知渠道: {channel}")


def get_provider(channel: str | None) -> ChannelProvider:
    """取渠道 Provider。channel 缺省/未知时降级为飞书（兼容存量无 channel 数据）。"""
    ch = channel or CHANNEL_FEISHU
    if ch not in _cache:
        try:
            _cache[ch] = _build(ch)
        except Exception:
            logger.exception("构建 Provider 失败，降级飞书: channel=%s", ch)
            if CHANNEL_FEISHU not in _cache:
                _cache[CHANNEL_FEISHU] = _build(CHANNEL_FEISHU)
            return _cache[CHANNEL_FEISHU]
    return _cache[ch]


def all_providers() -> list[ChannelProvider]:
    """当前启用的全部 Provider（飞书 + 视配置的企业微信）。"""
    providers = [get_provider(CHANNEL_FEISHU)]
    if settings.wecom_enabled():
        providers.append(get_provider(CHANNEL_WECOM))
    return providers
