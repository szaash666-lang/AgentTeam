"""单条消息删除，与会话记录一起落盘。"""
from collections import deque

from ..session import get_sessions
from .. import groups
from .handlers import endpoint, _body
from .errors import invalid, missing

@endpoint("message-delete")
def delete_message(payload):
    body = _body(payload)
    room_id = str(body.get("roomId") or "")
    if room_id:
        result = groups.remove_message(room_id, str(body.get("messageId") or ""))
        if not result:
            raise missing("消息不存在，可能已删除")
        return {"ok": True}
    selected = get_sessions().find(str(body.get("sessionId") or ""), owner_uid="me")
    if selected is None:
        raise missing("会话不存在")
    if selected.shared:
        raise invalid("请在会话所有者的窗口删除消息")
    sequence = body.get("seq")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
        raise invalid("缺少有效消息编号")
    selected.ensure_message_sequences()
    previous = selected.history
    rows = [item for item in previous if item.get("_seq") != sequence]
    if len(rows) == len(previous):
        raise missing("消息不存在，可能已删除或过期")
    selected.history = deque(rows, maxlen=previous.maxlen)
    selected.touch()
    try:
        get_sessions().save(selected.key, strict=True)
    except Exception:
        selected.history = previous
        raise
    return {"ok": True}


@endpoint("overseas-workspace")
def overseas_workspace(payload):
    from ..overseas.workspace import workspace
    try:
        return workspace(str(_body(payload).get("employeeId") or "chief"))
    except ValueError as error:
        raise invalid(str(error)) from error


@endpoint("overseas-prepare")
async def overseas_prepare(payload):
    from ..overseas.tools import run_async
    body = _body(payload)
    try:
        return await run_async("overseas.prepare", {"source": body.get("source"), "markets": body.get("markets")}, {"session_key": str(body.get("sessionId") or "")})
    except ValueError as error:
        raise invalid(str(error)) from error


@endpoint("overseas-action")
async def overseas_action(payload):
    from ..overseas.tools import run_async
    body = _body(payload)
    action = str(body.get("action") or "")
    if action not in {"render", "media_status", "request_confirmation", "collect", "retry_failed", "revise"}:
        raise invalid("不支持的出海操作")
    session_key = str(body.get("sessionId") or "")
    selected = get_sessions().find(session_key, owner_uid="me")
    if selected is None:
        raise invalid("当前会话不可用，请刷新后重试")
    try:
        return await run_async("overseas." + action, body, {"session_key": selected.key, "employee_id": selected.employee_id})
    except ValueError as error:
        raise invalid(str(error)) from error
