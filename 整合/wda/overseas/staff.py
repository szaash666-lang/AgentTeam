"""内容出海的岗位。一件事只交给一个员工。"""

from __future__ import annotations

from .team import BY_ID

TASK_EMPLOYEES = {
    "source_review": "skill_specialist", "local_review": "skill_specialist",
    "localize": "document_specialist", "image": "code_engineer", "video": "code_engineer",
    "render": "desktop_operator", "youtube": "quick_commands", "tiktok": "quick_commands",
    "instagram": "quick_commands", "x": "quick_commands", "analyst": "spreadsheet_specialist",
}
ROSTER = {task: BY_ID[employee_id] for task, employee_id in TASK_EMPLOYEES.items()}

PLATFORM_TASK = {
    "youtube": "youtube",
    "tiktok": "tiktok",
    "instagram": "instagram",
    "x": "x",
}


def person(task: str) -> dict[str, str]:
    return ROSTER[task]


def owner(task: str) -> dict[str, str]:
    item = ROSTER[task]
    return {"id": item["id"], "name": item["name"], "task": task}


def ensure_registered() -> None:
    from ..device_skills import employee_snapshot

    employee_snapshot()


def summarize(piece: dict) -> list[str]:
    lines = [f"{person('source_review')['name']}：{piece.get('state') or '源稿审核'}"]
    if piece.get("error") and piece.get("state") != "已摊开":
        lines.append(piece["error"])
        lines.append(f"{person('analyst')['name']}：还没有发出的内容")
        return lines
    cuts = list((piece.get("cuts") or {}).values())
    markets = list(dict.fromkeys(cut.get("market") for cut in cuts))
    if markets:
        lines.append(f"{person('localize')['name']}：{'、'.join(markets)}")
    frozen = sorted({cut["market"] for cut in cuts if cut.get("state") == "已冻结"})
    if frozen:
        lines.append(f"{person('local_review')['name']}：冻结 {'、'.join(frozen)}")
    else:
        lines.append(f"{person('local_review')['name']}：没有冻结的市场")
    for task, container in (("image", "image"), ("video", "video")):
        rows = [cut for cut in cuts if cut.get("container") == container and cut.get("state") != "已冻结"]
        if not rows:
            continue
        states = sorted({f"{cut['state']}" + (f"（{cut['error']}）" if cut.get("error") else "") for cut in rows})
        lines.append(f"{person(task)['name']} / {person('render')['name']}：{'；'.join(states)}")
    for task in ("youtube", "tiktok", "instagram", "x"):
        statuses = sorted({
            item.get("status") or ""
            for cut in cuts
            for item in cut.get("deliveries") or []
            if item.get("platform") == task
        })
        if statuses:
            lines.append(f"{person(task)['name']}：{'、'.join(status for status in statuses if status)}")
        else:
            lines.append(f"{person(task)['name']}：还没到发布")
    brief = piece.get("brief") or ""
    if brief:
        lines.append(f"{person('analyst')['name']}：{brief}")
    else:
        lines.append(f"{person('analyst')['name']}：还没有可分析的发布数据")
    return lines
