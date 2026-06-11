"""企业微信回调消息加解密（WXBizMsgCrypt）。

企业微信自建应用的回调（含交互卡片按钮事件）需公网 HTTPS 接收，消息体经
AES-256-CBC 加密并带签名。本模块实现官方协议（与微信公众平台一致）：

- AESKey = base64decode(EncodingAESKey + "=")（43 位补成 44 位 base64）
- IV = AESKey[:16]
- 明文结构：random(16B) + msg_len(4B, big-endian) + msg + receiveid(corpid)
- 填充：PKCS7，块大小 32
- 签名：sha1(sorted([token, timestamp, nonce, encrypt]) 拼接)

参考企业微信官方 Python 样例 WXBizMsgCrypt3。仅依赖 pycryptodome。
"""
from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct
import xml.etree.ElementTree as ET

from Crypto.Cipher import AES


class WeComCryptoError(Exception):
    """加解密/验签失败。"""


def _sha1_signature(token: str, timestamp: str, nonce: str, encrypt: str) -> str:
    items = sorted([token, timestamp, nonce, encrypt])
    return hashlib.sha1("".join(items).encode("utf-8")).hexdigest()


class _PKCS7:
    """PKCS7 填充，块大小 32（企业微信约定）。"""
    block_size = 32

    @classmethod
    def encode(cls, text: bytes) -> bytes:
        amount = cls.block_size - (len(text) % cls.block_size)
        if amount == 0:
            amount = cls.block_size
        return text + bytes([amount]) * amount

    @classmethod
    def decode(cls, decrypted: bytes) -> bytes:
        pad = decrypted[-1]
        if pad < 1 or pad > cls.block_size:
            pad = 0
        return decrypted[:-pad] if pad else decrypted


class WXBizMsgCrypt:
    """企业微信回调消息加解密器。

    receive_id 对自建应用回调为 corp_id。
    """

    def __init__(self, token: str, encoding_aes_key: str, receive_id: str):
        self.token = token
        self.receive_id = receive_id
        try:
            self.aes_key = base64.b64decode(encoding_aes_key + "=")
        except Exception as e:  # noqa: BLE001
            raise WeComCryptoError(f"非法 EncodingAESKey: {e}")
        if len(self.aes_key) != 32:
            raise WeComCryptoError("EncodingAESKey 解码后必须为 32 字节")
        self.iv = self.aes_key[:16]

    # ---- URL 验证（GET）----
    def verify_url(self, msg_signature: str, timestamp: str, nonce: str,
                   echostr: str) -> str:
        """企业微信后台保存回调 URL 时的验证：解出明文 echostr 原样返回。"""
        if _sha1_signature(self.token, timestamp, nonce, echostr) != msg_signature:
            raise WeComCryptoError("URL 验证签名不匹配")
        return self._decrypt(echostr)

    # ---- 解密回调体（POST）----
    def decrypt_msg(self, post_body: str, msg_signature: str, timestamp: str,
                    nonce: str) -> str:
        """校验签名并解密 POST 的 XML 回调体，返回明文 XML（业务消息）。"""
        try:
            root = ET.fromstring(post_body)
            encrypt = root.find("Encrypt").text
        except Exception as e:  # noqa: BLE001
            raise WeComCryptoError(f"解析回调 XML 失败: {e}")
        if _sha1_signature(self.token, timestamp, nonce, encrypt) != msg_signature:
            raise WeComCryptoError("回调消息签名不匹配")
        return self._decrypt(encrypt)

    # ---- 加密回复体 ----
    def encrypt_msg(self, reply_msg: str, nonce: str, timestamp: str) -> str:
        """加密被动回复明文，返回可直接响应给企业微信的 XML。"""
        encrypt = self._encrypt(reply_msg)
        signature = _sha1_signature(self.token, timestamp, nonce, encrypt)
        return (
            "<xml>"
            f"<Encrypt><![CDATA[{encrypt}]]></Encrypt>"
            f"<MsgSignature><![CDATA[{signature}]]></MsgSignature>"
            f"<TimeStamp>{timestamp}</TimeStamp>"
            f"<Nonce><![CDATA[{nonce}]]></Nonce>"
            "</xml>"
        )

    # ---- 内部 ----
    def _encrypt(self, text: str) -> str:
        raw = (
            os.urandom(16)
            + struct.pack("!I", len(text.encode("utf-8")))
            + text.encode("utf-8")
            + self.receive_id.encode("utf-8")
        )
        padded = _PKCS7.encode(raw)
        cipher = AES.new(self.aes_key, AES.MODE_CBC, self.iv)
        return base64.b64encode(cipher.encrypt(padded)).decode("utf-8")

    def _decrypt(self, encrypt: str) -> str:
        cipher = AES.new(self.aes_key, AES.MODE_CBC, self.iv)
        try:
            plain = _PKCS7.decode(cipher.decrypt(base64.b64decode(encrypt)))
        except Exception as e:  # noqa: BLE001
            raise WeComCryptoError(f"AES 解密失败: {e}")
        # 去 16B 随机前缀，读 4B 长度，截出 msg，尾部为 receive_id
        content = plain[16:]
        msg_len = socket.ntohl(struct.unpack("I", content[:4])[0])
        msg = content[4:4 + msg_len].decode("utf-8")
        recv_id = content[4 + msg_len:].decode("utf-8")
        if self.receive_id and recv_id != self.receive_id:
            raise WeComCryptoError("receive_id（corpid）校验不匹配")
        return msg
