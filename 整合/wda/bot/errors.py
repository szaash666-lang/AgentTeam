"""前端 call() 用的错误。"""

from __future__ import annotations


class BotError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def invalid(message: str) -> BotError:
    return BotError("bot/invalid", message)


def missing(message: str) -> BotError:
    return BotError("bot/not-found", message)


def refused(message: str = "这个功能已关闭") -> BotError:
    return BotError("bot/refused", message)
