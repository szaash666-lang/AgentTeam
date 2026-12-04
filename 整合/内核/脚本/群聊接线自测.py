"""离线检查群聊 HTTP 派发、同一轮的回复落盘和旧版房间迁移。"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def check() -> None:
    from wda.adapters.local_ws import LocalWSAdapter
    from wda.app import Agent
    from wda.bus import MessageBus
    from wda.config import AppConfig
    from wda.groups import DIR, get_room
    from wda.schemas import OutboundMessage
    from wda.session import get_sessions

    cfg = AppConfig()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        cfg.web.port = sock.getsockname()[1]
    bus = MessageBus()
    adapter = LocalWSAdapter(bus, cfg)
    bus.register_outbound("local", adapter.send)

    async def fake_model(msg):
        for kind, text in [("ack", "收到"), ("reply", "同一句回复"), ("reply", "同一句回复")]:
            await bus.send(OutboundMessage(channel=msg.channel, to=msg.sender, text=text, kind=kind, reply_to=msg.id))

    await adapter.start()
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{cfg.web.port}", trust_env=False) as client:
            async def post(action, **body):
                return await client.post("/api/groups/" + action, json=body)

            room = (await post("create", name="研发", members=["qa"])).raise_for_status().json()["room"]
            rid = room["id"]
            assert (await post("delete", id=rid + "?")).status_code == 404
            assert get_room(rid) is not None
            disk = DIR / (rid + ".json")
            staff = {"items": [
                {"id": "qa", "name": "测试", "enabled": True},
                {"id": "engineer", "name": "工程师", "enabled": True},
            ]}
            with patch("wda.device_skills.employee_snapshot", return_value=staff):
                offline = await post("message", id=rid, text="@主管 请帮忙")
                assert offline.status_code == 503 and not get_room(rid)["messages"]
                plain = await post("message", id=rid, text="@工程师 记录想法")
                assert plain.raise_for_status().json()["dispatched"] is False
                adapter._agent_ref = SimpleNamespace(_run_message=fake_model)
                results = await asyncio.gather(post("message", id=rid, text="@qa 请测试"),
                                               post("message", id=rid, text="@主管 验收"))
            replies = [r.raise_for_status().json() for r in results]
            assert all(r["dispatched"] for r in replies)
            assert len({r["session_key"] for r in replies}) == 1
            session = get_sessions().find(replies[0]["session_key"])
            assert len(get_sessions().all()) == 1
            for _ in replies:
                await Agent._process_message(adapter._agent_ref, await bus.next_inbound())
            before = disk.stat().st_mtime_ns
            detail = (await client.get("/api/groups/detail", params={"id": rid})).raise_for_status().json()["room"]
            posted = [m for m in detail["messages"] if m["role"] == "assistant"]
            assert [m["text"] for m in posted] == ["同一句回复", "同一句回复"]
            assert {m["reply_to"] for m in posted} == {r["turn_id"] for r in replies}
            assert before == disk.stat().st_mtime_ns

            detail["reply_count"] = 2
            detail["messages"][-1]["text"] = "旧回复"
            session.add_assistant("旧回复")
            session.add_assistant("迁移时的回复")
            disk.write_text(json.dumps(detail), encoding="utf-8")
            migrated = (await client.get("/api/groups/detail", params={"id": rid})).raise_for_status().json()["room"]
            assert "reply_count" not in migrated
            assert migrated["messages"][-1]["text"] == "迁移时的回复"
            assert len(migrated["messages"]) == len(detail["messages"]) + 1
            before = disk.stat().st_mtime_ns
            (await client.get("/api/groups/detail", params={"id": rid})).raise_for_status()
            assert before == disk.stat().st_mtime_ns

            upload = await client.post("/api/upload?uid=sender", json={
                "stage": "document", "name": "sample.csv", "data_b64": "YSxiCg==",
            })
            token = upload.raise_for_status().json()["id"]
            before = len(get_room(rid)["messages"])
            denied = await post("message", id=rid, text="@主管 核对", files=[token], uid="other")
            assert denied.status_code == 400 and bus.pending() == 0
            assert len(get_room(rid)["messages"]) == before
            posted = (await post("message", id=rid, text="", files=[token], uid="sender")).raise_for_status().json()
            assert posted["dispatched"] is False and bus.pending() == 0
            assert posted["room"]["messages"][-1]["attachments"] == [
                {"kind": "document", "name": "sample.csv", "size": 4}]
            sent = (await post("message", id=rid, text="@主管 核对", files=[token], uid="sender")).raise_for_status().json()
            msg = await asyncio.wait_for(bus.next_inbound(), timeout=2)
            assert msg.session_key == sent["session_key"] and Path(msg.attachments[0].path).read_bytes() == b"a,b\n"
    finally:
        await adapter.stop()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="agentteam-groups-") as data_root:
        os.environ["WDA_STORAGE_ROOT"] = data_root
        asyncio.run(check())
    print("PASS 群聊派发、原生回复和旧数据迁移")
