"""渠道抽象层测试：registry 选择 + Provider 委派。"""
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.channels import get_provider  # noqa: E402
from app.channels.base import CHANNEL_FEISHU, CHANNEL_WECOM  # noqa: E402
from app.channels.feishu_provider import FeishuProvider  # noqa: E402
from app.channels.wecom_provider import (  # noqa: E402
    WeComProvider, _decode_handle, _encode_handle,
)
from app.request_store import APPLY, Request  # noqa: E402


def test_get_provider_feishu():
    assert isinstance(get_provider(CHANNEL_FEISHU), FeishuProvider)


def test_get_provider_wecom():
    assert isinstance(get_provider(CHANNEL_WECOM), WeComProvider)


def test_get_provider_defaults_feishu_on_unknown():
    # 缺省/未知渠道降级飞书（兼容存量无 channel 数据）
    assert isinstance(get_provider(None), FeishuProvider)
    assert isinstance(get_provider("nope"), FeishuProvider)


def test_feishu_oauth_maps_open_id_to_user_id():
    with patch("app.feishu.oauth_exchange_user",
               return_value={"open_id": "ou_x", "name": "张三", "email": "z@x.com"}):
        info = FeishuProvider().oauth_exchange_user("code")
    assert info["user_id"] == "ou_x"
    assert info["name"] == "张三"


def test_wecom_handle_codec():
    h = _encode_handle("zhangsan", "rc_123")
    assert _decode_handle(h) == ("zhangsan", "rc_123")
    # response_code 缺失也能解
    assert _decode_handle("zhangsan|") == ("zhangsan", "")


def test_wecom_push_approval_returns_handle():
    req = Request(user_open_id="ww_li", user_name="李四", type=APPLY,
                  channel=CHANNEL_WECOM,
                  payload={"username": "lisi", "email": "l@x.com", "tier": "pro"})
    with patch("app.wecom.send_template_card", return_value="rc_abc") as send:
        handle = WeComProvider().push_approval("ww_admin", req)
    send.assert_called_once()
    assert _decode_handle(handle) == ("ww_admin", "rc_abc")


def test_wecom_update_card_falls_back_to_resend_when_update_fails():
    req = Request(user_open_id="ww_li", user_name="李四", type=APPLY,
                  channel=CHANNEL_WECOM, payload={"username": "lisi"})
    with patch("app.wecom.update_template_card", side_effect=RuntimeError("expired")), \
         patch("app.wecom.send_template_card", return_value="rc_new") as resend:
        WeComProvider().update_approval_card(
            _encode_handle("ww_admin", "rc_old"), req, "ww_admin", approved=True)
    resend.assert_called_once()  # 降级重发终态卡
