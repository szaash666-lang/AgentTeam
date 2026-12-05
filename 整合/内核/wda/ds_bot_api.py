"""Translate the DS Bot renderer's RPC envelope to AgentTeam sessions and rooms."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid

from .ai import get_ai
from .device_skills import employee_snapshot
from .groups import list_rooms
from .identity import effective_uid
from .schemas import Attachment
from .session import get_sessions
from .spaces import get_spaces
from .webapp import Response


class UploadedFiles:
    """Short-lived browser references to files actually saved by /api/upload."""

    def __init__(self):
        self.entries: dict[str, tuple[float, str, str, str]] = {}

    def register(self, uid: str, name: str, kind: str) -> str:
        now = time.monotonic()
        while self.entries:
            oldest = next(iter(self.entries))
            if len(self.entries) < 512 and now - self.entries[oldest][0] < 3600:
                break
            del self.entries[oldest]
        token = uuid.uuid4().hex
        self.entries[token] = (now, uid, name, kind)
        return token

    def resolve(self, uid: str, payload: dict, collect) -> list[Attachment]:
        files = []
        seen = set()
        for field, kind in (("files", "document"), ("images", "image")):
            refs = payload.get(field, [])
            if not isinstance(refs, list) or len(seen) + len(refs) > 64:
                raise ValueError("每条消息最多附 64 个文件")
            for token in refs:
                entry = self.entries.get(token) if isinstance(token, str) else None
                if not entry or entry[1] != uid or entry[3] != kind or time.monotonic() - entry[0] >= 3600:
                    raise ValueError("附件尚未上传或已过期，请重新选择文件")
                if token in seen:
                    raise ValueError("附件重复")
                seen.add(token)
                # Resolve against the inbox again at send time (moved files and symlinks).
                items = collect([entry[2]])
                if not items:
                    raise ValueError("附件已移出收件箱，请重新上传")
                attachment = items[0]
                if attachment.size > 16 * 1024 * 1024:
                    raise ValueError("单个聊天附件不能超过 16 MiB")
                attachment.kind = kind
                files.append(attachment)
        if sum(f.size for f in files) > 64 * 1024 * 1024:
            raise ValueError("附件总大小不能超过 64 MiB")
        return files


def _failure(message: str, code: str = "bot/refused") -> Response:
    # The renderer reads structured errors only on a successful HTTP response.
    return Response.json({"ok": False, "error": {"code": code, "message": message}})


def _history(session) -> list[dict]:
    return [{"kind": "user" if row["role"] == "user" else "bot",
             "text": row["content"], "seq": i + 1, "sessionId": session.session_id}
            for i, row in enumerate(session.display_history())
            if row.get("role") in ("user", "assistant") and row.get("content")]


def _revision(value: dict) -> int:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    # Six bytes stay exact in a JavaScript Number.
    return int.from_bytes(hashlib.blake2b(data, digest_size=6).digest(), "big")


async def handle_bot_rpc(uid: str, request: dict, agent, post_group_message, resolve_uploads=None,
                         *, media_owner: str = "") -> Response:
    from .ds_bot_rooms import ROOM_ENDPOINTS, ds_room, group_action

    endpoint = request.get("endpoint")
    payload = request.get("payload")
    if payload is None:
        payload = {}
    if not isinstance(endpoint, str) or not isinstance(payload, dict):
        return _failure("请求格式无效", "bot/invalid")
    sid = str(payload.get("sessionId") or "")
    owner = effective_uid(uid)
    if (endpoint in ROOM_ENDPOINTS or (endpoint == "send" and sid.startswith("room-"))):
        try:
            value = await group_action(endpoint, payload, uid, post_group_message)
        except ValueError as exc:
            return _failure(str(exc))
        return Response.json({"ok": True, "value": value})

    if endpoint == "engine-account-state":
        return Response.json({"ok": True, "value": {"available": False, "view": None,
                                                   "profile": None, "balance": None}})
    if endpoint == "update-check":
        if payload.get("fresh"):
            return _failure("集成版通过 AgentTeam 工作台检查更新。")
        return Response.json({"ok": True, "value": {"checkedAt": 0, "phase": "idle",
                                                    "installable": False, "dsh": None}})
    if endpoint not in {"state", "engine-classic-sessions", "models", "efforts", "chat",
                        "earlier", "send", "stop-chat", "new-part", "run-stats", "session-mentions"}:
        return _failure(f"AgentTeam 尚未提供此 DS Bot 操作（{endpoint}）。")

    team, rooms = await asyncio.gather(asyncio.to_thread(employee_snapshot),
                                       asyncio.to_thread(list_rooms))
    if not team["ok"]:
        return _failure(team.get("detail") or "员工清单无法读取")
    employees = [{"id": "chief", "name": "主管", "role": "团队主管"}, *(
        item for item in team["items"] if item["valid"] and item["enabled"] and item["id"] != "chief"
    )]
    manager = get_sessions()
    by_employee = {person["id"]: [] for person in employees}
    group_keys = {room.get("session_key") for room in rooms}
    for row in manager.list_for(owner):
        if not row.key.startswith("local:") or row.key in group_keys:
            continue
        # A legacy session without owner metadata belongs only to its matching
        # local:<owner> key. Never project other channels or unowned UUIDs.
        if row.owner_uid != owner and (row.owner_uid or row.key != f"local:{owner}"):
            continue
        bucket = by_employee.get(row.employee_id or "chief")
        if bucket is not None:
            bucket.append(row)

    bots, sessions, current = [], {}, {}
    for person in employees:
        eid = person["id"]
        parts = by_employee[eid]
        if not parts and endpoint == "state":
            if eid == "chief":
                legacy = manager.find(f"local:{owner}", owner_uid=owner)
            else:
                legacy = None
            if legacy is not None and not legacy.employee_id and not legacy.archived:
                row = legacy
                if not row.owner_uid:
                    row.owner_uid = owner
                    manager.save(row.key, strict=True)
            else:
                row = manager.create(owner, space_id=get_spaces().active_slug(owner), title=person["name"],
                                     employee_id="" if eid == "chief" else eid, strict=True)
            parts.append(row)
        if not parts:
            continue
        parts.sort(key=lambda item: (item.created_at, item.session_id))
        row = current[eid] = parts[-1]
        sessions.update((item.session_id, item) for item in parts)
        bots.append({
            "id": eid, "name": person["name"], "role": person.get("role") or "",
            "brief": person.get("duty") or "", "instructions": person.get("system_prompt") or "",
            "sessionId": row.session_id, "parts": [item.session_id for item in parts[:-1]],
            "cleanParts": [item.session_id for item in parts[:-1]],
            "createdAt": int(parts[0].created_at * 1000), "createdBy": None,
            "lastAt": int(row.last_active * 1000), "preview": row.history[-1]["content"][:120] if row.history else "",
            "color": "deepseek" if eid == "chief" else "blue", "capabilities": [], "packs": [],
        })

    ai = get_ai()
    model = ai.endpoint
    if not model.ready and ai.cfg.allow_offline_fallback:
        route = {"ref": "offline/offline-rules", "id": "offline-rules", "name": "本地规则应答",
                 "provider": "AgentTeam", "needsKey": False}
    else:
        route = {"ref": f"{model.provider_id}/{model.model}", "id": model.model,
                 "name": model.model, "provider": model.provider_id, "needsKey": not model.ready}
    running = agent.local_turns(uid) if agent else {}
    if endpoint == "state":
        for bot in bots:
            if not route["needsKey"]:
                bot["model"] = route["ref"]
        work = {eid: {"since": running[row.key][1]} for eid, row in current.items() if row.key in running}
        value = {
            "workspaceId": None, "mainBotId": "chief", "mainBotIds": ["chief"], "bots": bots,
            "rooms": [ds_room(room) for room in rooms], "agents": [], "sections": [], "prefs": {},
            "models": [route], "defaultModel": route["ref"], "modelsKey": route["ref"],
            "colors": ["deepseek", "blue"],
            "exchangeTurns": {}, "questions": {}, "views": {}, "btwCards": {}, "sideChats": {},
            "secrets": [], "capabilities": [], "secretRequests": {}, "connectorRequests": {},
            "mailRequests": {}, "activity": {}, "work": {"bots": work, "approvals": [],
                "turns": {row.session_id: running[row.key][1] for row in sessions.values() if row.key in running}},
            "browser": False, "memory": False,
        }
        revision = _revision(value)
        if payload.get("since") == revision:
            value = {"unchanged": True}
        value["revision"] = revision
    elif endpoint == "engine-classic-sessions":
        value = {"sessions": [{"id": s.session_id, "title": s.inferred_title(),
                               "updatedAt": int(s.updated_at * 1000), "running": s.key in running,
                               "blank": not bool(s.history)} for s in sessions.values()]}
    elif endpoint == "models":
        value = {"modelsKey": route["ref"]}
    elif endpoint == "efforts":
        value = {"efforts": []}
    else:
        row = sessions.get(sid) if sid else current.get(str(payload.get("botId") or ""))
        bot_id = str(payload.get("botId") or "")
        if row is None or (bot_id and bot_id != (row.employee_id or "chief")):
            return _failure("会话不存在或当前用户无法访问", "bot/not-found")
        if endpoint in {"send", "new-part", "stop-chat"} and current[row.employee_id or "chief"] is not row:
            return _failure("这个会话已成为历史记录，请在当前会话继续。")
        if endpoint == "send":
            text = payload.get("text")
            if not isinstance(text, str) or len(text) > 8000:
                return _failure("消息最多 8000 个字符", "bot/invalid")
            if payload.get("mode") == "steer":
                return _failure("调整当前任务请前往 AgentTeam 工作台。")
            if agent is None:
                return _failure("Agent 尚未就绪")
            attachments = []
            if payload.get("images") or payload.get("files"):
                if resolve_uploads is None:
                    return _failure("附件服务未就绪")
                try:
                    attachments = resolve_uploads(uid, payload)
                except ValueError as exc:
                    return _failure(str(exc), "bot/stale")
            if not text.strip() and not attachments:
                return _failure("请输入消息或选择附件", "bot/invalid")
            message = text.strip()
            if attachments:
                names = "、".join(item.name for item in attachments)
                message = f"{message}\n附件：{names}".strip()
            request_id = payload.get("requestId")
            if request_id is not None and (not isinstance(request_id, str)
                                           or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", request_id)):
                return _failure("消息请求号无效", "bot/invalid")
            await agent.push_user(message, uid=uid, employee_id=row.employee_id, session_id=row.key,
                                  attachments=attachments, turn_id=request_id or "", media_owner=media_owner)
            value = True
        elif endpoint == "new-part":
            if not bot_id:
                return _failure("请指定当前岗位", "bot/invalid")
            if agent is not None and agent.session_is_running(row.key):
                return _failure("当前会话仍在运行，请等本轮结束再新建。")
            next_part = manager.create(owner, space_id=row.space_id, employee_id=row.employee_id, strict=True)
            value = {"sessionId": next_part.session_id}
        elif endpoint == "stop-chat":
            turn = running.get(row.key)
            value = bool(turn and agent.abort_turn("local", uid, turn[0])[0])
        elif endpoint in {"chat", "earlier"}:
            parts = by_employee[row.employee_id or "chief"]
            before = parts.index(row)
            cursor = payload.get("cursor") or {}
            if not isinstance(cursor, dict):
                return _failure("会话分页参数无效", "bot/invalid")
            index = cursor.get("part", before if endpoint == "chat" else before - 1)
            if not isinstance(index, int) or not -1 <= index <= before:
                return _failure("会话分页参数无效", "bot/invalid")
            value = {"sessionId": row.session_id, "startedAt": int(row.created_at * 1000),
                     "items": _history(parts[index]) if index >= 0 else [],
                     "cursor": {"part": index - 1} if index > 0 else None}
        elif endpoint == "session-mentions":
            value = {}
        else:  # No DSH session projection in this kernel.
            value = None
    return Response.json({"ok": True, "value": value})
