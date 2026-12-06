"""出海岗位的真实任务工具，发布确认继续由安全闸门处理。"""
import asyncio
import time
from threading import RLock

from .workspace import workspace, read_piece
from .pipeline import Pipeline
from .metrics import due_slots, snapshot_from_pull, next_brief

SPECS = [
    ("overseas.revise", "重新改编当前容器", "按修改要求重写图文或分镜，递增版本并作废旧确认，不自动生成或发布", {"piece_id": {"type": "string"}, "market": {"type": "string"}, "container": {"type": "string", "enum": ["image", "video"]}, "instruction": {"type": "string"}}),
    ("overseas.retry_failed", "重试失败平台", "只重试明确失败的平台，要求当前成片版本已有人工确认；跳过已成功或结果未知的平台", {"piece_id": {"type": "string"}, "market": {"type": "string"}, "container": {"type": "string", "enum": ["image", "video"]}}),
    ("overseas.prepare", "审核并准备出海草稿", "主管入口：执行源稿审核、按市场真实本土化、当地审核、图文和短视频改编并保存；不调用媒体生成或发布", {"source": {"type": "string"}, "markets": {"type": "array", "items": {"type": "string"}}}),
    ("overseas.render", "制作已审核媒体", "仅为已通过源稿和当地审核的市场容器提交方舟制作，同版本请求号去重；视频提交后需查询，不发布", {"piece_id": {"type": "string"}, "market": {"type": "string"}, "container": {"type": "string", "enum": ["image", "video"]}}),
    ("overseas.media_status", "查询成片任务", "只查询原媒体任务及下载成片，不新建付费任务", {"piece_id": {"type": "string"}, "market": {"type": "string"}, "container": {"type": "string", "enum": ["image", "video"]}}),
    ("overseas.tasks", "读取出海任务", "列出真实原稿、各市场审核、成片与发布状态，不触发生成或发布", {}),
    ("overseas.readers", "读取市场读者卡", "九种语言分别使用自己的读者卡与术语规则", {}),
    ("overseas.collect", "回收发布数据", "只拉已发布物到期的24/72小时数据，保存快照和下一篇草稿，不发布", {"piece_id": {"type": "string"}}),
    ("overseas.request_confirmation", "申请人工发布确认", "只为待确认的当前成片申请安全闸门确认，本工具不会发布", {"piece_id": {"type": "string"}, "market": {"type": "string"}, "container": {"type": "string", "enum": ["image", "video"]}}),
]
NAMES = {item[0] for item in SPECS}
LOCK = RLock()


async def run_async(name, args, context):
    if name == "overseas.revise":
        if context.get("employee_id") not in (None, "", "chief", "code_engineer"):
            raise ValueError("由创意编导或主管重新改编")
        from .drafting import revise
        return await revise(args.get("piece_id"), args.get("market"), args.get("container"), args.get("instruction"))
    if name == "overseas.prepare":
        if context.get("employee_id") not in (None, "", "chief"):
            raise ValueError("由出海主管统筹整篇任务")
        from .drafting import prepare
        return await prepare(args.get("source"), args.get("markets"), session_key=str(context.get("session_key") or ""))
    return await asyncio.to_thread(run, name, args, context)


def run(name, args, context):
    employee = str(context.get("employee_id") or "")
    if name == "overseas.tasks":
        return workspace(employee or "chief")["tasks"]
    if name == "overseas.readers":
        return workspace(employee or "chief")["readers"]
    if name == "overseas.collect" and employee not in {"", "chief", "spreadsheet_specialist"}:
        raise ValueError("仅增长分析师与主管可以回收数据")
    if name in {"overseas.request_confirmation", "overseas.retry_failed"} and employee not in {"", "chief", "quick_commands"}:
        raise ValueError("仅平台运营员与主管可以申请发布确认")
    if name in {"overseas.render", "overseas.media_status"} and employee not in {"", "chief", "desktop_operator"}:
        raise ValueError("仅视觉制作师与主管可以制作或查询成片")
    with LOCK:
        piece = read_piece(args.get("piece_id"))
        from ..security import get_gate
        pipeline = Pipeline(gate=get_gate())
        if name == "overseas.retry_failed":
            return pipeline.retry_failed(piece, str(args.get("market") or ""), str(args.get("container") or ""))
        if name in {"overseas.render", "overseas.media_status"}:
            from ..media_api import MediaService
            from .production import render
            return render(piece, str(args.get("market") or ""), str(args.get("container") or ""), pipeline, MediaService(), query_only=name == "overseas.media_status")
        if name == "overseas.request_confirmation":
            session_key = str(context.get("session_key") or context.get("session_id") or "")
            if not session_key:
                raise ValueError("缺少当前会话，无法绑定人工确认")
            return pipeline.request_confirm(piece, str(args.get("market") or ""), str(args.get("container") or ""), session_key, who="me", employee_id=employee)
        if name != "overseas.collect":
            raise ValueError("未知出海工具")
        snapshots = piece.setdefault("metrics", [])
        failures = []
        now = time.time()
        for cut in piece.get("cuts", {}).values():
            for delivery in cut.get("deliveries", []):
                if delivery.get("status") != "已发出" or not delivery.get("external_id") or not delivery.get("published_at"):
                    continue
                platform = delivery["platform"]
                for slot in due_slots(delivery["published_at"], now):
                    if any(item.get("delivery_id") == delivery["external_id"] and item.get("platform") == platform and item.get("slot") == slot for item in snapshots):
                        continue
                    try:
                        pulled = pipeline.publishers[platform].pull_metrics(delivery["external_id"])
                    except Exception as error:
                        failures.append({"platform": platform, "slot": slot, "error": str(error)[:300]})
                        continue
                    record = snapshot_from_pull({**delivery, "market": cut["market"], "container": cut["container"]}, {**pulled, "slot": slot}, now)
                    if record is None:
                        failures.append({"platform": platform, "slot": slot, "error": pulled.get("error", "回收失败")})
                        continue
                    snapshots.append(record)
        piece["brief"] = next_brief(snapshots, {(cut["market"], cut["container"]): cut.get("hook", "") for cut in piece.get("cuts", {}).values()})
        if piece["brief"] and piece.get("brief_saved") != piece["brief"]:
            from ..session import get_sessions
            sessions = get_sessions()
            main = sessions.find(piece.get("session_key", ""), owner_uid="me")
            if main is None or main.employee_id:
                main = next((item for item in sessions.list_for("me") if not item.employee_id), None)
            if main is None:
                main = sessions.create("me", title="出海主管")
            main.add_assistant(f"任务 {piece['id']}\n{piece['brief']}")
            sessions.save(main.key, strict=True)
            piece["brief_saved"] = piece["brief"]
            piece["brief_session"] = main.key
        pipeline.save(piece)
        return {"metrics": snapshots, "brief": piece["brief"], "failures": failures}
