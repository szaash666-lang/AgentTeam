"""本地 MCP 的并发首次连接、子进程环境与模型工具名回归。不需要外网或密钥。"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def check(tmp: Path) -> None:
    from wda import mcp
    from wda.ai.client import AIClient

    server = tmp / "server.py"
    server.write_text(
        "import os\n"
        "from wda.mcp_demo_server import app\n"
        "@app.tool()\n"
        "def environment() -> str:\n"
        "    return 'ok' if (os.getenv('MCP_TEST_CONFIGURED') == '1' "
        "and 'MCP_TEST_PARENT_ONLY' not in os.environ) else 'unexpected'\n"
        "app.run(transport='stdio')\n",
        encoding="utf-8",
    )
    cfg = mcp.MCPServerConfig(
        name="自检", command=sys.executable, args=[str(server)],
        env={"MCP_TEST_CONFIGURED": "1", "PYTHONPATH": str(ROOT)},
    )
    from wda.config import AppConfig

    config = AppConfig()
    config.mcp.servers[cfg.name] = {"command": cfg.command, "args": cfg.args, "env": cfg.env}
    manager = mcp.MCPManager()
    with (patch("wda.config.get_config", return_value=config),
          patch.dict(os.environ, {"MCP_TEST_PARENT_ONLY": "1"}),
          patch.object(mcp, "MANIFEST_PATH", tmp / "manifest.json"),
          patch.object(mcp, "_MANAGER", manager),
          patch.object(mcp, "_ServerHost", wraps=mcp._ServerHost) as hosts):
        try:
            name = "mcp__自检__environment"
            calls = await asyncio.gather(*(manager.call(name, {}) for _ in range(3)))
            assert calls == [(True, "ok")] * 3, calls
            assert hosts.call_count == 1
            tools, error = await manager.discover(cfg.name)
            assert not error, error
            schemas = [tool.to_schema() for tool in tools]
            local_name = "mcp__自检__echo"
            client = AIClient()
            client._stream_ok = False
            history = [{"role": "assistant", "content": "", "tool_calls": [{
                "id": "first", "type": "function", "function": {"name": local_name, "arguments": "{}"},
            }]}, {"role": "tool", "tool_call_id": "first", "name": local_name, "content": "ok"}]

            async def provider(payload):
                names = [tool["function"]["name"] for tool in payload["tools"]]
                assert len(set(names)) == len(names)
                assert all(re.fullmatch("[a-zA-Z0-9_-]{1,64}", name) for name in names)
                alias = payload["messages"][0]["tool_calls"][0]["function"]["name"]
                assert alias in names and payload["messages"][1]["name"] == alias
                return {"choices": [{"message": {"content": "", "tool_calls": [{
                    "id": "second", "type": "function",
                    "function": {"name": alias, "arguments": '{"text":"roundtrip"}'},
                }]}}]}

            with patch.object(client, "_post_with_retry", side_effect=provider):
                result = await client._call(history, model="gpt-4o", tools=schemas, json_mode=False,
                                            temperature=0.1, max_tokens=100, warnings=[])
            call = result.tool_calls[0]
            assert history[0]["tool_calls"][0]["function"]["name"] == call["name"] == local_name
            assert await manager.call(call["name"], call["args"]) == (True, "echo: roundtrip")
            host = manager._hosts[cfg.name]
            await asyncio.to_thread(mcp._stop_hosts)
            assert not host.alive
        finally:
            await manager.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        with patch.dict(os.environ, {"WDA_STORAGE_ROOT": directory}):
            asyncio.run(check(Path(directory)))
    print("PASS MCP 并发首次调用、环境隔离、工具名往返和关闭")
