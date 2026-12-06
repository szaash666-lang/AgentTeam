"""本地密钥的对称加密。

为什么单独一个模块
------------------
界面里要存两类凭据：通用密钥（``数据/界面/secrets.json``）和知乎的
Access Secret（``数据/界面/zhihu.json``）。两处都用同一把 Fernet 密钥，
所以密钥的读写只能有一份实现 —— 否则「换个模块就读不出来」这种问题
会在很久以后才暴露。

密钥文件固定是 ``数据/界面/密钥.key``。删除或替换它，已存的密文就解不开；
调用方要按「解不开」处理，而不是当成「没配置」。
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from .bot.store import DIR

#: Fernet 密钥文件；首次使用时生成。
KEY_PATH = DIR / "密钥.key"


def fernet() -> Fernet:
    """拿到加解密器。缺密钥文件时生成一个。"""
    KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
    if KEY_PATH.is_file():
        return Fernet(KEY_PATH.read_bytes().strip())
    key = Fernet.generate_key()
    KEY_PATH.write_bytes(key)
    return Fernet(key)


def encrypt(text: str) -> str:
    """明文 → 密文字符串（ASCII，可直接进 JSON）。"""
    return fernet().encrypt(str(text or "").encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    """密文 → 明文。解不开时抛 ``InvalidToken``，由调用方决定怎么提示。"""
    return fernet().decrypt(str(token or "").encode("ascii")).decode("utf-8")


__all__ = ["KEY_PATH", "fernet", "encrypt", "decrypt", "InvalidToken"]
