"""Translate the DS Bot group endpoints to AgentTeam's existing room store."""

from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs, urlsplit

from . import groups
from .device_skills import employee_snapshot

ROOM_ENDPOINTS = frozenset({
    "create-room", "update-room", "delete-room", "room-chat", "group-rows",
    "group-search", "room-progress",
})
_MENTION_HELP = "在群消息中 @主管 或 @群成员 以发起任务。"


def ds_room(room: dict) -> dict:
    """The roster and the transcript must expose the same stable room/session id."""
    messages = room.get("messages") or []
    last = messages[-1] if messages else {}
    return {
        "id": room["id"], "sessionId": room["id"], "name": room["name"],
        "named": True, "members": room["members"], "admin": "chief", "mode": "mentions",
        "notice": _MENTION_HELP, "parts": [], "ownParts": [],
        "createdAt": int(room.get("created_at", 0) * 1000),
        "lastAt": int((last.get("at") or room.get("updated_at", 0)) * 1000),
        "preview": last.get("text", "")[:160],
    }


def _member_ids(value) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(i, str) or not i for i in value):
        raise ValueError("成员必须是员工编号列表")
    return list(dict.fromkeys(value))


def _save_room(payload: dict, *, creating: bool) -> dict:
    allowed = {"members", "name", "admin", "greet"} if creating else {"id", "name", "members", "add", "remove", "admin"}
    unsupported = set(payload) - allowed
    if unsupported:
        raise ValueError("内核暂不支持这些群设置：" + "、".join(sorted(unsupported)))
    if "admin" in payload and payload["admin"] != "chief":
        raise ValueError("AgentTeam 的群管理员是主管，请选择主管后继续。")
    name = payload.get("name")
    if name is not None and (not isinstance(name, str) or len(name.strip()) > 80):
        raise ValueError("群名最多 80 个字符")
    replacements = _member_ids(payload["members"]) if "members" in payload else None
    add = _member_ids(payload.get("add", []))
    remove = _member_ids(payload.get("remove", []))
    if "chief" in remove or set(add) & set(remove) or (replacements is not None and (add or remove)):
        raise ValueError("群成员变更冲突；主管必须保留在群中。")
    roster = employee_snapshot() if creating or replacements is not None or add or name == "" else {}
    if roster.get("ok") is False:
        raise ValueError(roster.get("detail") or "无法读取员工列表")
    names = {i["id"]: i["name"] for i in roster.get("items", []) if i.get("enabled") and i.get("valid")}
    names["chief"] = "主管"
    with groups._LOCK:
        original = None if creating else groups.room_detail(groups.validate_room_id(payload.get("id")))
        if original is None and not creating:
            raise ValueError("没有这个群聊")
        before = original["members"] if original else []
        members = list(replacements if replacements is not None else before)
        members = list(dict.fromkeys(["chief", *(m for m in members + add if m not in remove)]))
        if len(members) > 24 or any(m not in names and m not in before for m in members):
            raise ValueError("请选用已启用的员工，每个群聊最多 24 名成员。")
        if (name is not None and not name.strip()) or (creating and not name):
            name = "、".join(names.get(m, m) for m in members)[:80]
        if creating:
            return ds_room(groups.create_room(name, members))
        room = groups.update_room(original["id"], name=name, members=members)
        changes = []
        if room["name"] != original["name"]:
            changes.append("已更新群名")
        if members != before:
            changes.append("已更新群成员")
        return {"room": ds_room(room), "changes": changes}


def _row(message: dict) -> dict:
    at = message.get("at", 0)
    row = {"text": message.get("text", ""), "time": int(at * 1000)}
    if message.get("role") == "user":
        row["kind"] = "user"
        if message.get("attachments"):
            row["fileRefs"] = [{"name": item["name"], "bytes": item["size"]}
                               for item in message["attachments"]]
    else:
        row.update(botId="chief", name=message.get("who") or "主管", roomSeq=int(at * 1_000_000))
        presented = []
        for item in message.get("files") or []:
            url = urlsplit(item.get("url", ""))
            path = parse_qs(url.query).get("path") if url.path == "/api/file" and not url.netloc else None
            if path:
                presented.append({"name": item.get("name") or path[0], "path": path[0]})
        if presented:
            row["presented"] = presented
    return row


def _page(room: dict) -> dict:
    items = []
    for msg in room.get("messages", []):
        row = _row(msg)
        item = {"id": msg["id"], "sessionId": room["id"], **row}
        if row.get("kind") != "user":
            item.update(kind="bot", messageId="post:" + msg["id"])
            if "presented" in item:
                item["files"] = item.pop("presented")
        items.append(item)
    return {"roomId": room["id"], "items": items, "cursor": None, "running": False, "speaking": None}


def _integer(value, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} 必须是非负整数")
    return value


def _search(messages: list, payload: dict) -> dict:
    terms = str(payload.get("query", ""))[:200].casefold().split()[:8]
    lines = [
        {"seq": int(msg["at"] * 1_000_000), "time": int(msg["at"] * 1000),
         "text": msg["text"], "name": msg["who"],
         **({"botId": "chief"} if msg.get("role") == "assistant" else {})}
        for msg in messages
    ]
    before = _integer(payload["before"], "before") if "before" in payload else None
    matched = [i for i in reversed(range(len(lines)))
               if (before is None or lines[i]["seq"] < before)
               and terms and all(term in lines[i]["text"].casefold() for term in terms)]
    offset = _integer(payload.get("offset", 0), "offset")
    return {
        "results": [{**lines[i], "before": lines[i - 1] if i else None,
                     "after": lines[i + 1] if i + 1 < len(lines) else None}
                    for i in matched[offset:offset + 20]],
        "hasMore": len(matched) > offset + 20,
    }


async def group_action(endpoint: str, payload: dict, uid: str, post_group_message):
    if endpoint == "send":
        room_id = groups.validate_room_id(payload.get("sessionId"))
        if not isinstance(payload.get("text"), str):
            raise ValueError("消息必须是文本")
        response = await post_group_message({}, {
            "id": room_id, "uid": uid, "text": payload["text"],
            "files": payload.get("files", []), "images": payload.get("images", []),
        })
        data = json.loads(response.body)
        if response.status >= 400 or not data.get("ok"):
            raise ValueError(data.get("detail") or "群消息发送失败")
        return True
    if endpoint in {"create-room", "update-room"}:
        return await asyncio.to_thread(_save_room, payload, creating=endpoint == "create-room")
    if endpoint == "delete-room":
        if not await asyncio.to_thread(groups.delete_room, groups.validate_room_id(payload.get("id"))):
            raise ValueError("没有这个群聊")
        return True
    if endpoint not in ROOM_ENDPOINTS:
        raise ValueError("内核暂不支持这个群聊操作：" + endpoint)
    room = await asyncio.to_thread(groups.room_detail, groups.validate_room_id(payload.get("roomId")))
    if room is None:
        raise ValueError("没有这个群聊")
    if endpoint == "room-chat":
        return _page(room)
    if endpoint == "room-progress":
        return []
    messages = room.get("messages") or []
    if endpoint == "group-search":
        return _search(messages, payload)
    first = _integer(payload.get("from", 0), "from")
    last = _integer(payload["to"], "to") if "to" in payload else None
    return {"rows": [_row(m) for m in messages if first <= int(m["at"] * 1_000_000)
                     and (last is None or int(m["at"] * 1_000_000) <= last)],
            "open": False, "active": False, "speaking": []}
