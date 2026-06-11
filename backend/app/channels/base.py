"""渠道 Provider 接口定义。

设计原则：
- Provider 接收**语义对象 Request**（而非渲染好的平台 JSON），把卡片结构差异
  完全封进各实现内部。调用方（approval / request_router）只认 Request + 句柄。
- 「卡片句柄」是一个平台自定义的不透明字符串，由 push_approval 返回、回传给
  update_approval_card 用。飞书是 message_id；企业微信是 "userid|response_code"。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from app.request_store import Request

# 渠道标识常量（= JWT 的 ch、Request.channel、AccountMapping.platform 取值）
CHANNEL_FEISHU = "feishu"
CHANNEL_WECOM = "wecom"


@runtime_checkable
class ChannelProvider(Protocol):
    """一个 IM 平台的统一适配接口。"""

    name: str  # 渠道标识，等于 CHANNEL_* 之一

    # ---- OAuth 登录 ----
    def oauth_authorize_url(self, state: str) -> str:
        """生成平台 OAuth 授权跳转 URL。"""
        ...

    def oauth_exchange_user(self, code: str) -> dict:
        """用 OAuth code 换用户信息。统一返回 {"user_id","name","email",...}。

        user_id 是该平台的稳定用户标识（飞书 open_id / 企业微信 userid）。
        """
        ...

    # ---- 管理员 ----
    def admin_ids(self) -> set[str]:
        """本平台管理员的 user_id 集合（决定审批卡片推给谁、谁能审批）。"""
        ...

    # ---- 审批卡片 ----
    def push_approval(self, admin_id: str, req: "Request") -> str:
        """给某管理员推审批卡片。返回平台「卡片句柄」（供后续更新卡片）。"""
        ...

    def update_approval_card(
        self, handle: str, req: "Request", reviewer_name: str,
        *, approved: bool, processing: bool = False, detail: str = "",
    ) -> None:
        """更新已推出的审批卡片为处理中 / 终态（通过/拒绝）。失败应吞掉不抛。"""
        ...

    def notify_applicant(
        self, user_id: str, req: "Request", *, success: bool,
        sign_in_url: str = "", reason: str = "",
    ) -> None:
        """把审批结果通知申请人。失败应吞掉不抛。"""
        ...
