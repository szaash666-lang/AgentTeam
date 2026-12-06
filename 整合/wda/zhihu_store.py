"""知乎 Access Secret 的本地加密存储。

为什么存在这里而不是系统凭据库
------------------------------
官方 zhihu-cli 支持 Windows 凭据库，但（1）依赖系统组件是否可用，
（2）界面就无法准确回答「配没配」。存进项目自己的加密文件后，
状态判断与清除都变得确定。

与 CLI 的关系
-------------
``zhihu_cli._run()`` 会在子进程环境里注入这里读出的明文，CLI 侧仍然按
「环境变量优先」的规则工作，不需要它去认我们的文件格式。

解不开时怎么办
--------------
``数据/界面/密钥.key`` 被删或被换过，已存密文就再也解不开。
这种情况**不等于没配置** —— ``load_secret()`` 返回空串，另外用
``read_state()`` 让界面能看到「已保存但无法解密」，提示用户清除重填，
而不是静默当成未配置。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from . import secure_store
from .bot.store import DIR

#: 知乎凭据文件（加密形态）。
PATH = DIR / "zhihu.json"


def _read_raw() -> dict[str, Any]:
    try:
        if PATH.is_file():
            data = json.loads(PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return {}


def _write_raw(data: dict[str, Any]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = PATH.with_suffix(f".{time.time_ns()}.tmp")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(PATH)
    finally:
        temporary.unlink(missing_ok=True)


def save_secret(value: str) -> None:
    """保存 Access Secret（加密）。空值等价于清除。"""
    clean = str(value or "").strip()
    if not clean:
        clear_secret()
        return
    data = _read_raw()
    data["access_secret"] = secure_store.encrypt(clean)
    data["saved_at"] = time.time()
    # 只留长度与尾巴，界面能显示「已保存（…abcd）」而不暴露全文
    data["tail"] = clean[-4:] if len(clean) >= 4 else ""
    _write_raw(data)


def load_secret() -> str:
    """读出明文；没有或解不开都返回空串。"""
    data = _read_raw()
    token = str(data.get("access_secret") or "")
    if not token:
        return ""
    try:
        return secure_store.decrypt(token)
    except Exception:  # noqa: BLE001 - 密钥换了就解不开，按空处理
        import logging

        logging.getLogger("zhihu_store").warning(
            "知乎 Access Secret 解不开（密钥文件可能已更换）：%s", PATH
        )
        return ""


def has_secret() -> bool:
    return bool(load_secret())


def clear_secret() -> None:
    """清除凭据。文件里没有别的字段时直接删文件。"""
    data = _read_raw()
    for key in ("access_secret", "saved_at", "tail"):
        data.pop(key, None)
    if data:
        _write_raw(data)
    else:
        try:
            PATH.unlink(missing_ok=True)
        except OSError:
            pass


def read_state() -> dict[str, Any]:
    """给界面用的状态：是否已存、保存时间、尾 4 位、是否解不开。"""
    data = _read_raw()
    token = str(data.get("access_secret") or "")
    configured = bool(token)
    readable = True
    if configured:
        try:
            secure_store.decrypt(token)
        except Exception:  # noqa: BLE001
            readable = False
    return {
        "configured": configured and readable,
        "unreadable": configured and not readable,
        "savedAt": int(float(data.get("saved_at") or 0) * 1000) if configured else 0,
        "tail": str(data.get("tail") or "") if readable else "",
    }


__all__ = ["PATH", "save_secret", "load_secret", "has_secret", "clear_secret", "read_state"]
