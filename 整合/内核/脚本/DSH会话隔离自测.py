"""用内存中的 ACP 对端检查聊天隔离、失败回退和工具路由。"""
import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wda.app import Agent
from wda.router import route_by_rules
from wda.schemas import InboundMessage


class LocalClient:
    def __init__(self, *, on_update, **kwargs):
        self.update = on_update
        self.status = SimpleNamespace(ok=True)
        self.history = []
        self.stopped = False

    async def start(self):
        return self.status

    async def new_session(self, cwd):
        return "local"

    async def prompt(self, session_id, text, *, timeout):
        self.history.append(text)
        await asyncio.sleep(0)
        if text == "失败":
            raise RuntimeError("fixture error")
        for kind, content in [("agent_thought_chunk", text), ("agent_message_chunk", "/".join(self.history))]:
            self.update({"method": "session/update", "params": {
                "sessionId": session_id, "update": {"sessionUpdate": kind, "content": {"text": content}}
            }})
        return {"stopReason": "end_turn"}

    async def stop(self):
        self.stopped = True


class DSHSessions(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_conversations_and_clear(self):
        agent = Agent()
        agent.cfg = SimpleNamespace(ai=SimpleNamespace(provider="deepseek", api_key="fixture"))
        thoughts = {}

        async def ask(session, text):
            thoughts[text] = {}
            msg = InboundMessage(channel="local", sender="u", session_id=session)
            return await agent._chat_via_dsh(msg, text, thoughts[text], [])

        with patch("wda.kernel_dsh.DSHClient", LocalClient):
            try:
                replies = await asyncio.gather(ask("left", "A"), ask("right", "B"), ask("left", "C"))
                self.assertEqual([r[1] for r in replies], ["A", "B", "A/C"])
                self.assertEqual({k: v["reasoning"] for k, v in thoughts.items()}, {k: k for k in thoughts})
                old = agent._dsh_backends["local:left"]._client
                await agent._close_dsh_sessions("local:left")
                self.assertTrue(old.stopped)
                self.assertEqual((await ask("left", "D"))[1], "D")
                self.assertEqual((await ask("right", "E"))[1], "B/E")
                ok, _, reason = await ask("right", "失败")
                self.assertFalse(ok)
                self.assertIn("fixture error", reason)
            finally:
                await agent._close_dsh_sessions()

    def test_console_tool_routes(self):
        for text in ["请用 knowledge.search 检索当前空间资料库：安装",
                     "请用 research.search_papers 检索论文：测量",
                     "请用 research.fetch_page 读取这个公开 HTTPS 网页：",
                     "调用 mcp__reader__list 列出条目"]:
            self.assertTrue(route_by_rules(text).native_tools, text)
        self.assertFalse(route_by_rules("你好").native_tools)


if __name__ == "__main__":
    unittest.main()
