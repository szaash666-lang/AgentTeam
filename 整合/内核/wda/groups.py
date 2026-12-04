"""群聊房间。

这里只记房间和消息。带 @ 的派活不在这个文件里做，
调用方把那句话交给现有主管链路，终态回复按轮次写回房间。
"""

from __future__ import annotations

import json
import re
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from threading import RLock
from typing import Any

from .config import DATA_DIR
from .contracts import atomic_write_json
from .schemas import Attachment

DIR = DATA_DIR / "群聊"
_LOCK = RLock()
active_group_turn: ContextVar[tuple[str, str] | None] = ContextVar("active_group_turn", default=None)
_VALID_ID = re.compile(r"[0-9A-Za-z_-]{1,40}")


def validate_room_id(value: str) -> str:
    if not isinstance(value, str) or not _VALID_ID.fullmatch(value):
        raise ValueError("无效的群聊编号")
    return value


def _path(room_id: str) -> Path:
    return DIR / f"{validate_room_id(room_id)}.json"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("id") else None


def _write(room: dict[str, Any]) -> dict[str, Any]:
    atomic_write_json(_path(room["id"]), room)
    return room


def list_rooms() -> list[dict[str, Any]]:
    if not DIR.is_dir():
        return []
    items = []
    for path in DIR.glob("*.json"):
        room = _read(path)
        if room is not None:
            items.append(room)
    items.sort(key=lambda item: float(item.get("updated_at") or item.get("created_at") or 0), reverse=True)
    return items


def get_room(room_id: str) -> dict[str, Any] | None:
    try:
        path = _path(room_id)
    except ValueError:
        return None
    return _read(path)


def create_room(name: str, members: list[str] | None = None) -> dict[str, Any]:
    title = str(name or "").strip()[:80] or "群聊"
    people = []
    for item in members or []:
        text = str(item or "").strip()
        if text and text not in people:
            people.append(text[:80])
    if "chief" not in people:
        people.insert(0, "chief")
    now = time.time()
    room = {
        "id": f"room-{uuid.uuid4().hex[:10]}",
        "name": title,
        "members": people[:24],
        "session_key": "",
        "messages": [],
        "created_at": now,
        "updated_at": now,
    }
    with _LOCK:
        return _write(room)


def update_room(room_id: str, *, name: str | None = None, members: list[str] | None = None) -> dict[str, Any] | None:
    """改群名或成员。不写消息。"""
    with _LOCK:
        room = get_room(room_id)
        if room is None:
            return None
        if name is not None:
            title = str(name).strip()[:80]
            if title:
                room["name"] = title
        if members is not None:
            people = []
            for item in members:
                text = str(item or "").strip()
                if text and text not in people:
                    people.append(text[:80])
            if "chief" not in people:
                people.insert(0, "chief")
            room["members"] = people[:24]
        room["updated_at"] = time.time()
        return _write(room)


def delete_room(room_id: str) -> bool:
    try:
        path = _path(room_id)
    except ValueError:
        return False
    with _LOCK:
        if not path.is_file():
            return False
        path.unlink()
        return True


def _append(room: dict, role: str, who: str, text: str, **extra: Any) -> None:
    now = time.time()
    room.setdefault("messages", []).append({
        "id": uuid.uuid4().hex[:12], "role": role, "who": who[:80],
        "text": text[:8000], "at": now, **extra,
    })
    room["messages"] = room["messages"][-200:]
    room["updated_at"] = now


def _migrate_replies(room: dict) -> None:
    """Older rooms copied session history on read. Import the remaining visible suffix once."""
    from .session import get_sessions

    seen = int(room.pop("reply_count", 0) or 0)
    state = get_sessions().find(room["session_key"]) if room.get("session_key") else None
    if state is None:
        return
    history = [str(item.get("content") or "") for item in state.history if item.get("role") == "assistant"]
    previous = [m.get("text", "") for m in room.get("messages", ()) if m.get("role") == "assistant"]
    # The bounded session history may have dropped earlier turns. Use the saved
    # position when it still aligns, otherwise anchor to the last copied reply.
    if previous and (seen > len(history) or not seen or history[seen - 1] != previous[-1]):
        seen = next((i + 1 for i in reversed(range(len(history))) if history[i] == previous[-1]), 0)
    for text in history[seen:]:
        _append(room, "assistant", "Chief", text)


def room_detail(room_id: str) -> dict | None:
    with _LOCK:
        room = get_room(room_id)
        if room is not None and "reply_count" in room:
            _migrate_replies(room)
            _write(room)
        return room


def post_message(room_id: str, who: str, text: str, employees: list[dict], owner: str,
                 agent_ready: bool, turn_id: str,
                 attachments: list[Attachment] | None = None) -> tuple[dict | None, list[dict], bool]:
    """Validate membership, bind the session and save the user message as one room update."""
    from .session import get_sessions
    from .spaces import get_spaces

    with _LOCK:
        room = get_room(room_id)
        if room is None:
            return None, [], False
        members = set(room.get("members") or ())
        picked = mentioned(text, [e for e in employees if e.get("enabled") and e.get("id") in members])
        dispatch = bool(picked or _mentions(text, ["chief", "Chief", "主管"]))
        if dispatch and not agent_ready:
            raise ConnectionError("Agent 还没起来")
        if "reply_count" in room:
            _migrate_replies(room)
        if dispatch:
            sessions = get_sessions()
            if not sessions.find(room.get("session_key") or ""):
                session = sessions.create(owner, title=room["name"], space_id=get_spaces().active_slug(owner))
                room["session_key"] = session.key
        extra: dict[str, Any] = {"turn_id": turn_id} if dispatch else {}
        if attachments:
            # The shared transcript holds display metadata. Only the dispatched
            # kernel turn receives filesystem paths to the validated inbox files.
            extra["attachments"] = [{"name": a.name, "size": a.size, "kind": a.kind}
                                    for a in attachments]
        _append(room, "user", who, text, **extra)
        return _write(room), picked, dispatch


def record_reply(room_id: str, turn_id: str, text: str, files: list[dict]) -> None:
    with _LOCK:
        room = get_room(room_id)
        if room is None or any(m.get("reply_to") == turn_id for m in room.get("messages", ())):
            return
        _append(room, "assistant", "Chief", text, reply_to=turn_id, files=files)
        _write(room)


def _mentions(text: str, names: list[str]) -> bool:
    return any(name and re.search(r"(?<![A-Za-z0-9_])@" + re.escape(name) + r"(?![A-Za-z0-9_-])", text)
               for name in names)


def mentioned(text: str, employees: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 @名字 或 @id 找出被点名的员工。Chief 不是员工。"""
    body = str(text or "")
    found = []
    seen = set()
    for item in employees:
        eid = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not eid or eid in seen:
            continue
        if _mentions(body, [name, eid]):
            seen.add(eid)
            found.append(item)
    return found
