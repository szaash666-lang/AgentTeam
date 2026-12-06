"""一篇原稿的状态机。未点头不调用发布。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

from ..security import BlockedError, NeedConfirmError
from .adapt import adapt
from .localize import localize
from .markets import MARKETS
from .review import review_local, review_source
from .staff import PLATFORM_TASK, ensure_registered, owner, person, summarize
from .volcengine import VolcengineRenderer

CONTAINERS = ("image", "video")
PLATFORMS = ("youtube", "tiktok", "instagram", "x")
PUBLISH_ACTION = "overseas.publish"


def load_settings():
    from ..config import get_config

    cfg = get_config()
    root = Path(__file__).resolve().parents[2]
    asset = Path(cfg.overseas.asset_dir)
    glossary = Path(cfg.overseas.glossary_dir)
    if not asset.is_absolute():
        asset = root / asset
    if not glossary.is_absolute():
        glossary = root / glossary
    return {
        "markets": list(cfg.overseas.markets or MARKETS),
        "brand_bans": list(cfg.overseas.brand_bans),
        "asset_dir": asset,
        "glossary_dir": glossary,
        "image_endpoint": cfg.volcengine.image_endpoint,
        "video_endpoint": cfg.volcengine.video_endpoint,
        "api_key_env": cfg.volcengine.api_key_env,
        "video_timeout_sec": cfg.volcengine.video_timeout_sec,
        "text_limit": cfg.platforms.x.text_limit or 280,
    }


def default_publishers() -> dict[str, Any]:
    from ..plugins.instagram import InstagramPlugin
    from ..plugins.tiktok import TikTokPlugin
    from ..plugins.x import XPlugin
    from ..plugins.youtube import YouTubePlugin

    plugins = (YouTubePlugin(), TikTokPlugin(), InstagramPlugin(), XPlugin())
    return {plugin.name: plugin for plugin in plugins}


class Pipeline:
    def __init__(self, settings: dict | None = None, gate=None, renderer=None, publishers=None) -> None:
        self.settings = settings or load_settings()
        self.gate = gate
        self.asset_dir = Path(self.settings["asset_dir"])
        self.renderer = renderer or VolcengineRenderer(
            image_endpoint=self.settings["image_endpoint"],
            video_endpoint=self.settings["video_endpoint"],
            api_key_env=self.settings["api_key_env"],
            video_timeout_sec=int(self.settings["video_timeout_sec"]),
        )
        self.publishers = publishers if publishers is not None else default_publishers()

    def run(
        self,
        source: str,
        markets: list[str] | None = None,
        brand_bans: list[str] | None = None,
        local_hard: dict[str, list[str]] | None = None,
        model=None,
        *,
        render: tuple[str, str] | None = None,
        scope: str = "",
        operation_id: str = "",
    ) -> dict:
        markets = list(markets if markets is not None else self.settings["markets"])
        if render is not None and (render[0] not in MARKETS or render[0] not in markets or render[1] not in CONTAINERS):
            raise ValueError("请选择当前稿件的市场和成片类型")
        bans = list(brand_bans if brand_bans is not None else self.settings["brand_bans"])
        local_hard = local_hard or {}
        # Duplicate chat deliveries produce the same draft without starting paid work.
        piece_id = (uuid.uuid5(uuid.NAMESPACE_URL, json.dumps([scope, operation_id, source])).hex
                    if render is None and scope and operation_id else uuid.uuid4().hex)
        piece = {
            "id": piece_id[:12],
            "scope": scope,
            "state": "源稿审核",
            "source": source,
            "error": "",
            "hits": [],
            "cuts": {},
            "brief": "",
            "owners": {"source_review": owner("source_review")},
        }
        reviewed = review_source(source, bans, model=model)
        piece["hits"] = [hit.as_dict() for hit in reviewed.hits]
        if reviewed.reason in {"原稿为空", "模型无返回", "返回无法解析"}:
            piece["state"] = "源稿审核"
            piece["error"] = reviewed.reason
            self.save(piece)
            return piece
        if reviewed.stop:
            piece["state"] = "整篇停止"
            piece["error"] = reviewed.reason or "硬拦截"
            self.save(piece)
            return piece
        piece["state"] = "已摊开"
        suggestions = [hit.as_dict() for hit in reviewed.hits if hit.level == "建议改"]
        for market in markets:
            localized = localize(source, market)
            local = review_local(
                market,
                localized["text"],
                list(local_hard.get(market) or []),
                layout=localized["layout"],
                model=model,
            )
            if local.stop:
                for container in CONTAINERS:
                    cut = _blank_cut(market, container)
                    cut["state"] = "已冻结"
                    cut["owners"] = {
                        "localize": owner("localize"),
                        "local_review": owner("local_review"),
                    }
                    cut["hits"] = [hit.as_dict() for hit in local.hits]
                    cut["suggestions"] = suggestions
                    piece["cuts"][_key(market, container)] = cut
                continue
            adapted = adapt(
                localized["text"],
                language=localized["card"]["language"],
                layout=local.layout,
                text_limit=int(self.settings["text_limit"]),
            )
            for container in CONTAINERS:
                cut = _blank_cut(market, container)
                cut["cards"] = adapted["cards"]
                cut["story"] = adapted["story"]
                cut["hook"] = adapted["story"].get("hook") or adapted["cards"][0]["point"]
                cut["owners"] = {
                    "localize": owner("localize"),
                    "local_review": owner("local_review"),
                    "adapt": owner(container),
                    "render": owner("render"),
                }
                cut["suggestions"] = suggestions + [
                    hit.as_dict() for hit in local.hits if hit.level == "建议改"
                ]
                cut["localized"] = localized["text"]
                cut["card"] = localized["card"]
                piece["cuts"][_key(market, container)] = cut
                if container == "video" and not adapted["story_ready"]:
                    cut["state"] = "改编"
                    cut["error"] = "分镜为空"
                    continue
                if adapted["x_over_limit"]:
                    cut["state"] = "改编"
                    cut["error"] = "X 正文超限"
                    continue
                if render != (market, container):
                    cut["state"] = "草稿就绪"
                    continue
                cut["state"] = "生成中"
                if hasattr(self.renderer, "market"):
                    self.renderer.market = market
                dest = self.asset_dir / piece["id"] / market / container / str(cut["revision"])
                if container == "image":
                    rendered = self.renderer.render_image(adapted["cards"], dest)
                else:
                    rendered = self.renderer.render_video(adapted["story"], dest)
                if not rendered.ok:
                    cut["state"] = "成片失败"
                    cut["error"] = rendered.error
                    cut["task_id"] = rendered.task_id
                    continue
                cut["assets"] = rendered.paths
                cut["deliveries"] = _deliveries(
                    market, container, localized["text"], localized["card"], adapted, rendered.paths,
                )
                cut["state"] = "待确认"
        self.save(piece)
        return piece

    def request_confirm(
        self,
        piece: dict,
        market: str,
        container: str,
        session_key: str,
        who: str = "",
        employee_id: str = "",
    ) -> dict:
        cut = piece["cuts"][_key(market, container)]
        if cut["state"] != "待确认":
            return {"ok": False, "error": "不能确认", "state": cut["state"]}
        params = {
            "piece_id": piece["id"],
            "market": market,
            "container": container,
            "revision": cut["revision"],
            "asset_digest": _digest(cut["assets"]),
            "session_key": session_key,
            "who": who,
        }
        if self.gate is None:
            return {"ok": False, "error": "没有确认闸门", "params": params}
        pending = self.gate.require_confirm(
            session_key,
            PUBLISH_ACTION,
            params,
            f"确认后才发布 {market} 的{container}",
            mode="overseas",
            employee_id=employee_id,
        )
        self.save(piece)
        return {"ok": True, "prompt": pending.prompt(), "params": params}

    def execute(self, piece: dict, params: dict, *, employee_id: str = "") -> dict:
        if self.gate is None:
            return {"ok": False, "error": "没有确认闸门", "published": False}
        try:
            self.gate.authorize_coding(
                "me",
                PUBLISH_ACTION,
                params,
                session_key=str(params.get("session_key") or ""),
                employee_id=employee_id,
            )
        except NeedConfirmError:
            return {"ok": False, "error": "未确认", "published": False}
        except BlockedError as exc:
            return {"ok": False, "error": str(exc), "published": False}
        market = params["market"]
        container = params["container"]
        cut = piece["cuts"][_key(market, container)]
        if cut["state"] != "待确认" or cut["revision"] != params["revision"]:
            return {"ok": False, "error": "不能确认", "published": False}
        if _digest(cut["assets"]) != params["asset_digest"]:
            return {"ok": False, "error": "成片版本已变", "published": False}
        published = False
        for delivery in cut["deliveries"]:
            if delivery["status"] == "此容器不发布":
                continue
            delivery["owner"] = owner(PLATFORM_TASK[delivery["platform"]])
            result = self.publishers[delivery["platform"]].publish(delivery["pack"])
            delivery["status"] = result["status"]
            delivery["error"] = result.get("error") or ""
            delivery["external_id"] = result.get("external_id") or ""
            delivery["published_at"] = result.get("published_at")
            if result["status"] == "已发出":
                published = True
        failed = [item for item in cut["deliveries"] if item["status"] == "失败"]
        issued = [item for item in cut["deliveries"] if item["status"] == "已发出"]
        if issued and all(item["status"] in {"已发出", "此容器不发布"} for item in cut["deliveries"]):
            cut["state"] = "已发布"
        elif issued:
            cut["state"] = "部分已发布"
        elif failed:
            cut["state"] = "平台失败"
        elif any(item["status"] == "待手动发布" for item in cut["deliveries"]):
            cut["state"] = "待手动发布"
        cut["confirmations"].append({
            "who": params.get("who") or "",
            "piece_id": piece["id"],
            "market": market,
            "container": container,
            "revision": cut["revision"],
            "asset_digest": params["asset_digest"],
            "result": "确认",
        })
        self._remember_workflow(piece)
        self.save(piece)
        return {"ok": True, "published": published, "state": cut["state"]}

    def save(self, piece: dict) -> None:
        folder = self.asset_dir / "pieces"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{piece['id']}.json"
        tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False)
        try:
            with tmp:
                json.dump(piece, tmp, ensure_ascii=False, indent=2)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def load(self, piece_id: str) -> dict:
        path = self.asset_dir / "pieces" / f"{piece_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def _remember_workflow(self, piece: dict) -> None:
        try:
            from ..workflows import save_workflow

            save_workflow({
                "name": "内容出海",
                "steps": [
                    {"no": 1, "title": "源稿审核", "board": "source-review", "employee": person("source_review")["name"]},
                    {"no": 2, "title": "本土化", "board": "localize", "employee": person("localize")["name"]},
                    {"no": 3, "title": "当地审核", "board": "local-review", "employee": person("local_review")["name"]},
                    {"no": 4, "title": "图文改编", "board": "image", "employee": person("image")["name"]},
                    {"no": 5, "title": "短视频改编", "board": "video", "employee": person("video")["name"]},
                    {"no": 6, "title": "成片制作", "board": "render", "employee": person("render")["name"]},
                    {"no": 7, "title": "YouTube 宣发", "board": "youtube", "employee": person("youtube")["name"]},
                    {"no": 8, "title": "TikTok 宣发", "board": "tiktok", "employee": person("tiktok")["name"]},
                    {"no": 9, "title": "Instagram 宣发", "board": "instagram", "employee": person("instagram")["name"]},
                    {"no": 10, "title": "X 宣发", "board": "x", "employee": person("x")["name"]},
                    {"no": 11, "title": "数据分析", "board": "analyst", "employee": person("analyst")["name"]},
                ],
            })
        except Exception:
            piece["workflow_error"] = "工作流未写入"


def wants_overseas(text: str) -> bool:
    stripped = (text or "").strip()
    return stripped.startswith("出海") or stripped.startswith("这篇，出海")


def maybe_handle_text(text: str, session_key: str, gate, employee_id: str = "", *,
                      sender: str = "", operation_id: str = "") -> str | None:
    if not wants_overseas(text):
        return None
    pipeline = Pipeline(gate=gate)
    scope = hashlib.sha256(json.dumps([session_key, sender, employee_id]).encode()).hexdigest()
    if text.strip().startswith("出海选稿"):
        fields = text.split()
        formats = {"图文": "image", "视频": "video"}
        if (len(fields) != 4 or fields[0] != "出海选稿" or not re.fullmatch(r"[0-9a-f]{12}", fields[1])
                or fields[2] not in MARKETS or fields[3] not in formats):
            return "用法：出海选稿 稿号 市场 图文或视频，例如 出海选稿 0123456789ab en 视频。"
        try:
            piece = pipeline.load(fields[1])
        except FileNotFoundError:
            return "当前会话找不到这份稿件。"
        if piece.get("scope") != scope:
            return "当前会话找不到这份稿件。"
        cut = piece["cuts"].get(_key(fields[2], formats[fields[3]]))
        if not cut or cut["state"] != "草稿就绪":
            return "这个市场或类型没有通过审核的可用草稿。"
        lines = [f"{fields[2]} {fields[3]}草稿", cut["localized"], "",
                 "如需调用方舟，在「图片与视频」中提交以下提示词。网页主管私聊也可发送相应命令。"]
        if fields[3] == "图文":
            lines.extend("/生图 " + card["prompt"] for card in cut["cards"])
        else:
            lines.append(f"/生视频 面向{cut['card']['region']}观众，使用{cut['card']['language']}旁白和字幕。"
                         + cut["story"]["script"])
            lines.append("生成后可在「图片与视频」选择 Postiz 账号并确认发布，或下载后到平台上传。")
        return "\n".join(lines)
    first, _, rest = text.strip().partition("\n")
    inline = first.removeprefix("这篇，出海") if first.startswith("这篇，出海") else first.removeprefix("出海")
    source = "\n".join(part for part in (inline.lstrip(" ：:"), rest.strip()) if part)
    if not source:
        return "请发送「出海」和原稿，可以换行粘贴。"
    ensure_registered()
    piece = pipeline.run(source, scope=scope, operation_id=operation_id)
    lines = summarize(piece)
    ready = next((cut for cut in piece["cuts"].values() if cut["state"] == "草稿就绪"), None)
    if ready:
        kind = "图文" if ready["container"] == "image" else "视频"
        lines += ["", "选择市场与类型（图文或视频）查看草稿和生成提示词，例如：",
                  f"出海选稿 {piece['id']} {ready['market']} {kind}"]
    return "\n".join(lines)


def execute_pending(params: dict, *, employee_id: str = "") -> str:
    from ..security import get_gate

    pipeline = Pipeline(gate=get_gate())
    piece = pipeline.load(str(params.get("piece_id") or ""))
    result = pipeline.execute(piece, params, employee_id=employee_id)
    if not result.get("ok"):
        return str(result.get("error") or "不能确认")
    reply = f"已处理 {params.get('market')} {params.get('container')}：{result.get('state')}"
    if result.get("state") == "待手动发布":
        reply += "。请使用「图片与视频」的发布入口，或到对应平台上传审核过的素材。"
    return reply


def _blank_cut(market: str, container: str) -> dict:
    return {
        "market": market,
        "container": container,
        "state": "本土化",
        "revision": 1,
        "cards": [],
        "story": {},
        "hook": "",
        "deliveries": [],
        "assets": [],
        "task_id": "",
        "error": "",
        "hits": [],
        "suggestions": [],
        "confirmations": [],
        "localized": "",
        "card": {},
    }


def _key(market: str, container: str) -> str:
    return f"{market}:{container}"


def _digest(paths: list[str]) -> str:
    digest = hashlib.sha256()
    for item in paths:
        digest.update(Path(item).read_bytes())
    return digest.hexdigest()


def _deliveries(market: str, container: str, text: str, card: dict, adapted: dict, assets: list[str]) -> list[dict]:
    plan = (
        {"youtube": "此容器不发布", "tiktok": "此容器不发布", "instagram": "待发", "x": "待发"}
        if container == "image"
        else {name: "待发" for name in PLATFORMS}
    )
    video = assets[0] if assets else ""
    hook = adapted["story"].get("hook") or adapted["cards"][0]["point"]
    rows = []
    for platform, status in plan.items():
        if container == "image" and platform == "instagram":
            pack = {
                "caption": adapted["x_text"],
                "image_paths": assets,
                "alt_texts": [card_item["alt"] for card_item in adapted["cards"]],
            }
        elif container == "image" and platform == "x":
            pack = {"text": adapted["x_text"], "image_paths": assets}
        elif container == "video" and platform == "youtube":
            pack = {
                "title": hook[:100],
                "description": text + "\n" + card.get("disclosure", ""),
                "tags": [card.get("language") or ""],
                "thumbnail_path": "",
                "video_path": video,
            }
        elif container == "video" and platform == "tiktok":
            pack = {"caption": hook, "hashtags": [card.get("language") or ""], "video_path": video}
        elif container == "video" and platform == "instagram":
            pack = {"caption": hook, "video_path": video}
        elif container == "video" and platform == "x":
            pack = {"text": adapted["x_text"], "video_path": video}
        else:
            pack = {}
        note = "无单独封面" if platform == "youtube" and container == "video" and not pack.get("thumbnail_path") else ""
        rows.append({
            "owner": owner(PLATFORM_TASK[platform]),
            "platform": platform,
            "market": market,
            "container": container,
            "status": status,
            "pack": pack,
            "error": "",
            "external_id": "",
            "published_at": None,
            "note": note,
        })
    return rows
