"""渠道抽象层。

把「OAuth 登录 / 发审批卡 / 更新卡 / 通知申请人 / 管理员集合」等平台相关操作
收敛到统一的 ChannelProvider 接口。飞书、企业微信各实现一份，核心业务
（approval / provisioner / request_store）保持平台无关。

入口：channels.get_provider(channel) -> ChannelProvider。
"""
from app.channels.base import CHANNEL_FEISHU, CHANNEL_WECOM, ChannelProvider
from app.channels.registry import all_providers, get_provider

__all__ = [
    "ChannelProvider",
    "CHANNEL_FEISHU",
    "CHANNEL_WECOM",
    "get_provider",
    "all_providers",
]
