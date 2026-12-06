"""知乎配置的几个端点：状态、保存、清除、验证。

放在独立模块而不是塞进 handlers.py：这一组只服务设置页，
和对话/群聊那些业务无关。channel.py 里 import 一次即完成登记。
"""

from __future__ import annotations

import os

from .errors import invalid
from .handlers import endpoint, _body


def _status() -> dict:
    """当前状态。刻意不含明文 secret。"""
    from .. import zhihu_cli, zhihu_store

    state = zhihu_store.read_state()
    exe = zhihu_cli.locate()
    return {
        "installed": exe is not None,
        "binary": str(exe) if exe else "",
        "configured": bool(state["configured"]),
        "unreadable": bool(state["unreadable"]),
        "savedAt": int(state["savedAt"] or 0),
        "tail": str(state["tail"] or ""),
        # 终端环境变量里有没有另一份，界面要能说明「来源是哪个」
        "environmentSet": bool(os.environ.get("ZHIHU_ACCESS_SECRET", "").strip()),
    }


@endpoint("zhihu-status")
def zhihu_status(_payload: dict) -> dict:
    return _status()


@endpoint("zhihu-secret-save")
def zhihu_secret_save(payload: dict) -> dict:
    from .. import zhihu_cli, zhihu_store

    value = str(_body(payload).get("secret") or "").strip()
    if not value:
        raise invalid("Access Secret 不能为空")
    zhihu_store.save_secret(value)
    # 保存后立刻验证一次：用户点「保存并测试」就是想要这个结果
    ok, message = zhihu_cli.verify()
    return {"ok": True, "verified": ok, "message": message, "status": _status()}


@endpoint("zhihu-secret-clear")
def zhihu_secret_clear(_payload: dict) -> dict:
    from .. import zhihu_store

    zhihu_store.clear_secret()
    return {"ok": True, "status": _status()}


@endpoint("zhihu-verify")
def zhihu_verify(_payload: dict) -> dict:
    from .. import zhihu_cli

    ok, message = zhihu_cli.verify()
    return {"ok": True, "verified": ok, "message": message, "status": _status()}


@endpoint("zhihu-install")
def zhihu_install_endpoint(_payload: dict) -> dict:
    """下载并安装官方 CLI。失败原因原样带回，不抛 500。"""
    from .. import zhihu_install

    ok, message = zhihu_install.ensure()
    return {"ok": True, "installed": ok, "message": message, "status": _status()}
