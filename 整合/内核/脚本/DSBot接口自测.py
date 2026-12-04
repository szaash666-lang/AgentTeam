"""Run the integrated DS Bot RPC through HTTP with isolated native storage."""
from __future__ import annotations

import asyncio
import os
import socket
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def verify() -> None:
    from wda import config
    from wda.adapters.local_ws import LocalWSAdapter
    from wda.app import Agent
    from wda.session import SessionManager

    cfg = config.AppConfig()
    cfg.identity.primary_uid = ""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        cfg.web.port = sock.getsockname()[1]

    with patch.object(config, "_config", cfg):
        agent = Agent()
        adapter = LocalWSAdapter(agent.bus, cfg)
        adapter._agent_ref = agent
        agent.bus.register_outbound("local", adapter.send)
        await adapter.start()
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{cfg.web.port}", trust_env=False) as client:
                await check_sessions(agent, client)
                # Restore from disk with a fresh manager as a new process would.
                with patch("wda.session._manager", SessionManager()):
                    final = await rpc(client, "state")
                    chief = next(bot for bot in final["value"]["bots"] if bot["id"] == "chief")
                    assert chief["parts"] and chief["sessionId"] not in chief["parts"]
        finally:
            await adapter.stop()


async def rpc(client, endpoint, payload=None, uid="local-rpc-A"):
    headers = {"Cookie": "wda_ui_uid=" + uid} if uid else {}
    response = await client.post("/api/bot", json={"endpoint": endpoint, "payload": payload}, headers=headers)
    return response.raise_for_status().json()


async def check_sessions(agent, client):
    assert not (await rpc(client, "state", uid=""))["ok"]
    state = (await rpc(client, "state"))["value"]
    ids = {bot["id"]: bot["sessionId"] for bot in state["bots"]}
    assert len(ids) > 1 and state["mainBotId"] == "chief"
    assert (await rpc(client, "state", {"since": state["revision"]}))["value"]["unchanged"]
    employee = next(eid for eid in ids if eid != "chief")
    old = ids["chief"]
    send = {"sessionId": old, "text": "帮助"}
    assert not (await rpc(client, "send", send, uid="local-rpc-B"))["ok"]
    assert (await rpc(client, "send", send))["value"]
    first = await asyncio.wait_for(agent.bus.next_inbound(), 1)
    await agent._run_message(first)

    rollover = {"botId": "chief", "sessionId": old}
    assert not (await rpc(client, "new-part", rollover, uid="local-rpc-B"))["ok"]
    assert not (await rpc(client, "new-part", {**rollover, "botId": employee}))["ok"]
    concurrent = await asyncio.gather(*(rpc(client, "new-part", rollover) for _ in range(2)))
    assert sum(reply["ok"] for reply in concurrent) == 1
    next_id = next(reply["value"]["sessionId"] for reply in concurrent if reply["ok"])
    chief = next(b for b in (await rpc(client, "state"))["value"]["bots"] if b["id"] == "chief")
    assert chief["sessionId"] == next_id and chief["parts"] == [old] and chief["cleanParts"] == [old]
    assert not (await rpc(client, "chat", {"botId": employee}))["value"]["items"]
    assert not (await rpc(client, "chat", {"botId": "chief"}))["value"]["items"]
    earlier = (await rpc(client, "earlier", {"sessionId": next_id}))["value"]["items"]
    assert [m["kind"] for m in earlier] == ["user", "bot"] and earlier[0]["text"] == "帮助"
    assert not (await rpc(client, "send", send))["ok"]
    assert not (await rpc(client, "earlier", {"sessionId": next_id}, uid="local-rpc-B"))["ok"]

    # Hold one employee turn without a remote model; exercise real turn registration and cancellation.
    assert (await rpc(client, "send", {"sessionId": ids[employee], "text": "等待"}))["value"]
    msg = await asyncio.wait_for(agent.bus.next_inbound(), 1)
    assert msg.raw["meta"]["employee_id"] == employee
    entered = asyncio.Event()

    async def hold(_msg):
        entered.set()
        await asyncio.Event().wait()

    with patch.object(agent, "_handle", hold):
        task = asyncio.create_task(agent._run_message(msg))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert not (await rpc(client, "new-part", {"botId": employee, "sessionId": ids[employee]}))["ok"]
            assert not (await rpc(client, "stop-chat", {"botId": "chief"}))["value"]
            assert (await rpc(client, "stop-chat", {"botId": employee}))["value"]
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="agentteam-ds-rpc-") as root:
        os.environ.update(WDA_STORAGE_ROOT=root, WDA_SELFTEST="1")
        asyncio.run(verify())
    print("PASS DS Bot HTTP：会话归属、发送、换段、并发重试、历史、重启及停止")
