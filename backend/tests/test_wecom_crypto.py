"""企业微信回调加解密测试。

无官方公开测试向量可直接断言密文（随机前缀使密文不定），故以 round-trip +
篡改检测 + receive_id 校验为主，覆盖关键正确性路径。
"""
import base64
import os
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.wecom_crypto import WXBizMsgCrypt, WeComCryptoError, _sha1_signature  # noqa: E402

TOKEN = "QDG6eK"
AES_KEY = base64.b64encode(os.urandom(32)).decode()[:43]  # 43 位
CORP = "ww1234567890"


def _crypt(receive_id=CORP):
    return WXBizMsgCrypt(TOKEN, AES_KEY, receive_id)


def test_encrypt_decrypt_roundtrip():
    c = _crypt()
    plain = "<xml><Event>template_card_event</Event><EventKey>approve:abc123</EventKey></xml>"
    enc_xml = c.encrypt_msg(plain, "nonce1", "1700000000")
    root = ET.fromstring(enc_xml)
    encrypt = root.find("Encrypt").text
    sig = root.find("MsgSignature").text
    post = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
    assert c.decrypt_msg(post, sig, "1700000000", "nonce1") == plain


def test_verify_url():
    c = _crypt()
    plain = "echo-plaintext"
    enc_xml = c.encrypt_msg(plain, "n", "1700000000")
    encrypt = ET.fromstring(enc_xml).find("Encrypt").text
    sig = _sha1_signature(TOKEN, "1700000000", "n", encrypt)
    assert c.verify_url(sig, "1700000000", "n", encrypt) == plain


def test_bad_signature_rejected():
    c = _crypt()
    enc_xml = c.encrypt_msg("<xml/>", "n", "1700000000")
    encrypt = ET.fromstring(enc_xml).find("Encrypt").text
    post = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
    with pytest.raises(WeComCryptoError):
        c.decrypt_msg(post, "deadbeef", "1700000000", "n")


def test_wrong_receive_id_rejected():
    sender = _crypt(CORP)
    enc_xml = sender.encrypt_msg("<xml/>", "n", "1700000000")
    encrypt = ET.fromstring(enc_xml).find("Encrypt").text
    sig = ET.fromstring(enc_xml).find("MsgSignature").text
    post = f"<xml><Encrypt><![CDATA[{encrypt}]]></Encrypt></xml>"
    # 另一个 corpid 解密同一密文 → receive_id 校验失败
    other = WXBizMsgCrypt(TOKEN, AES_KEY, "ww_other_corp")
    with pytest.raises(WeComCryptoError):
        other.decrypt_msg(post, sig, "1700000000", "n")


def test_invalid_aes_key():
    with pytest.raises(WeComCryptoError):
        WXBizMsgCrypt(TOKEN, "tooshort", CORP)
