"""岗位共用的任务与市场读取，不触发生成或发布。"""
from pathlib import Path
import re

from .. import jsoncache
from .pipeline import load_settings
from .markets import MARKETS, reader_card
from .staff import BY_EMPLOYEE, is_overseas_employee


def workspace(employee_id="chief"):
    if employee_id != "chief" and not is_overseas_employee(employee_id):
        raise ValueError("没有这个出海岗位")
    settings = load_settings()
    folder = Path(settings["asset_dir"]) / "pieces"
    tasks = []
    if folder.is_dir():
        for path in sorted(folder.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[:100]:
            piece = jsoncache.load(path, None)
            if isinstance(piece, dict):
                tasks.append(piece)
    return {"employee": BY_EMPLOYEE.get(employee_id, {"id": "chief", "name": "出海主管"}),
            "tasks": tasks, "readers": [reader_card(market) for market in MARKETS]}


def read_piece(piece_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(piece_id or "")):
        raise ValueError("任务编号无效")
    folder = Path(load_settings()["asset_dir"]) / "pieces"
    piece = jsoncache.load(folder / f"{piece_id}.json", None, copy_value=True)
    if not isinstance(piece, dict):
        raise ValueError("出海任务不存在")
    return piece
