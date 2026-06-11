"""企业微信端到端：登录 → 申请 → 回调审批 → 执行 → 写映射（platform=wecom）。

绕过真实加解密与 HTTP：patch wecom_callback._crypto（解密直接吐明文 XML）、
patch app.wecom.*（OAuth/发卡/更新卡），patch provisioner.provision。
"""
import os
import sys
import time
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import settings  # noqa: E402

REGION = settings.aws_region
MAP_TABLE = settings.mapping_table_name
REQ_TABLE = f"{settings.mapping_table_name}-requests"
GSI = settings.mapping_gsi_name
PLATFORM_GSI = settings.mapping_platform_gsi_name

WECOM_ADMIN = "ww_admin"
WECOM_USER = "ww_user"


@pytest.fixture
def client(monkeypatch):
    # 配齐企业微信凭证 → wecom_enabled() 为真
    monkeypatch.setattr(settings, "wecom_corp_id", "wwcorp")
    monkeypatch.setattr(settings, "wecom_agent_id", "1000002")
    monkeypatch.setattr(settings, "wecom_secret", "secret")
    monkeypatch.setattr(settings, "wecom_token", "tok")
    monkeypatch.setattr(settings, "wecom_encoding_aes_key", "x" * 43)
    monkeypatch.setattr(settings, "wecom_admin_userids", WECOM_ADMIN)
    monkeypatch.setattr(settings, "jwt_secret", "test-secret")
    # registry 可能已缓存 Provider，清掉避免跨用例串味
    from app.channels import registry
    registry._cache.clear()

    with mock_aws():
        ddb = boto3.client("dynamodb", region_name=REGION)
        ddb.create_table(
            TableName=MAP_TABLE, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "kiro_user_id", "AttributeType": "S"},
                {"AttributeName": "feishu_open_id", "AttributeType": "S"},
                {"AttributeName": "platform_user_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "kiro_user_id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[
                {"IndexName": GSI,
                 "KeySchema": [{"AttributeName": "feishu_open_id", "KeyType": "HASH"}],
                 "Projection": {"ProjectionType": "ALL"}},
                {"IndexName": PLATFORM_GSI,
                 "KeySchema": [{"AttributeName": "platform_user_id", "KeyType": "HASH"}],
                 "Projection": {"ProjectionType": "ALL"}}])
        ddb.create_table(
            TableName=REQ_TABLE, BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "request_id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "request_id", "KeyType": "HASH"}])
        from fastapi.testclient import TestClient
        from app.main import app
        yield TestClient(app)
    registry._cache.clear()


def _auth(user_id, name):
    from app.auth import issue_token
    from app.channels.base import CHANNEL_WECOM
    return {"Authorization": f"Bearer {issue_token(user_id, name, CHANNEL_WECOM)}"}


def test_channels_endpoint_reports_wecom_enabled(client):
    assert client.get("/api/auth/channels").json() == {"feishu": True, "wecom": True}


def test_wecom_full_flow(client):
    """企业微信申请 → 回调通过 → 执行 → 映射 platform=wecom。"""
    # 1. 企业微信用户申请（发卡 mock）
    with patch("app.wecom.send_template_card", return_value="rc_push"):
        r = client.post("/api/requests/apply", headers=_auth(WECOM_USER, "王五"), json={
            "username": "wangwu", "email": "ww@x.com", "tier": "pro"})
    assert r.status_code == 200, r.text
    rid = r.json()["request_id"]

    # 申请落库 channel=wecom
    from app.request_store import RequestStore
    assert RequestStore().get(rid).channel == "wecom"

    # 2. 模拟企业微信卡片回调（管理员点「通过」）。绕过加解密：假 crypto 直吐明文 XML。
    plain_xml = (
        "<xml><Event>template_card_event</Event>"
        f"<FromUserName>{WECOM_ADMIN}</FromUserName>"
        f"<EventKey>approve:{rid}</EventKey>"
        "<ResponseCode>rc_click</ResponseCode></xml>"
    )
    fake_crypto = MagicMock()
    fake_crypto.decrypt_msg.return_value = plain_xml
    fake = MagicMock(success=True, user_id="ww-uid-1",
                     steps_succeeded=["user_created", "subscription_created"])
    with patch("app.routers.wecom_callback._crypto", return_value=fake_crypto), \
         patch("app.approval.provisioner.provision", return_value=fake), \
         patch("app.wecom.update_template_card"), \
         patch("app.wecom.send_template_card", return_value="rc_x"):
        resp = client.post("/api/wecom/callback",
                           params={"msg_signature": "s", "timestamp": "1", "nonce": "n"},
                           content=b"<xml>encrypted</xml>")
        assert resp.status_code == 200
        # 等后台线程执行完
        from app.request_store import RequestStore as RS
        for _ in range(50):
            if RS().get(rid).status == "executed":
                break
            time.sleep(0.05)

    req = RequestStore().get(rid)
    assert req.status == "executed"

    # 3. 映射按 wecom 平台写入，可被企业微信用户反查
    me = client.get("/api/auth/me", headers=_auth(WECOM_USER, "王五")).json()
    assert me["channel"] == "wecom"
    assert len(me["accounts"]) == 1
    acct = me["accounts"][0]
    assert acct["kiro_user_id"] == "ww-uid-1"
    assert acct["platform"] == "wecom"
    assert acct["platform_user_id"] == WECOM_USER
    assert acct["account_role"] == "primary"


def test_wecom_callback_rejects_non_admin(client):
    """非企业微信管理员点按钮 → 申请保持 pending。"""
    with patch("app.wecom.send_template_card", return_value="rc_push"):
        rid = client.post("/api/requests/apply", headers=_auth(WECOM_USER, "王五"),
                          json={"username": "wangwu", "email": "ww@x.com",
                                "tier": "pro"}).json()["request_id"]
    plain_xml = (
        "<xml><Event>template_card_event</Event>"
        "<FromUserName>ww_outsider</FromUserName>"
        f"<EventKey>approve:{rid}</EventKey>"
        "<ResponseCode>rc</ResponseCode></xml>"
    )
    fake_crypto = MagicMock()
    fake_crypto.decrypt_msg.return_value = plain_xml
    with patch("app.routers.wecom_callback._crypto", return_value=fake_crypto):
        client.post("/api/wecom/callback",
                    params={"msg_signature": "s", "timestamp": "1", "nonce": "n"},
                    content=b"<xml>e</xml>")
    from app.request_store import RequestStore
    assert RequestStore().get(rid).status == "pending"
