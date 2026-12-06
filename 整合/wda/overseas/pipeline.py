"""一篇原稿的状态机。未点头不调用发布。"""

from __future__ import annotations

import hashlib
import json
import os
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
    from .postiz import PostizClient

    # 四个平台共享客户端和上传缓存：同一成片只传给 Postiz 一次。
    client = PostizClient.from_config()
    plugins = (
        YouTubePlugin(client),
        TikTokPlugin(client),
        InstagramPlugin(client),
        XPlugin(client),
    )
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
    ) -> dict:
        markets = list(markets if markets is not None else self.settings["markets"])
        bans = list(brand_bans if brand_bans is not None else self.settings["brand_bans"])
        local_hard = local_hard or {}
        piece = {
            "id": uuid.uuid4().hex[:12],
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
        cut["confirmations"].append({
            "who": params.get("who") or "", "piece_id": piece["id"],
            "market": market, "container": container, "revision": cut["revision"],
            "asset_digest": params["asset_digest"], "result": "确认",
        })
        self.save(piece)
        return self._publish_deliveries(piece, cut, retry=False)

    def retry_failed(self, piece, market, container):
        cut = piece["cuts"][_key(market, container)]
        approved = any(item.get("result") == "确认" and item.get("revision") == cut["revision"]
                       and item.get("asset_digest") == _digest(cut["assets"])
                       for item in cut["confirmations"])
        if not approved or cut["state"] not in ("已发布", "平台失败", "发布结果未知"):
            return {"ok": False, "error": "当前成片没有有效确认，不能重试"}
        return self._publish_deliveries(piece, cut, retry=True)

    def _publish_deliveries(self, piece, cut, *, retry):
        for delivery in cut["deliveries"]:
            if delivery["status"] != ("失败" if retry else "待发"):
                continue
            delivery["owner"] = owner(PLATFORM_TASK[delivery["platform"]])
            delivery["status"] = "提交中"
            self.save(piece)
            try:
                result = self.publishers[delivery["platform"]].publish(delivery["pack"])
                delivery.update(status=result["status"], error=result.get("error") or "",
                                external_id=result.get("external_id") or "", published_at=result.get("published_at"),
                                provider=result.get("provider") or "", integration_id=result.get("integration_id") or "")
            except Exception as error:
                delivery.update(status="发布结果未知", error=str(error)[:300])
            self.save(piece)
        issued = any(item["status"] == "已发出" for item in cut["deliveries"])
        unknown = any(item["status"] in ("提交中", "发布结果未知") for item in cut["deliveries"])
        cut["state"] = "发布结果未知" if unknown else "已发布" if issued else "平台失败"
        self._remember_workflow(piece)
        self.save(piece)
        return {"ok": True, "published": issued, "state": cut["state"], "deliveries": cut["deliveries"]}

    def save(self, piece: dict) -> None:
        folder = self.asset_dir / "pieces"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{piece['id']}.json"
        temporary = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_text(json.dumps(piece, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def load(self, piece_id: str) -> dict:
        path = self.asset_dir / "pieces" / f"{piece_id}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def _remember_workflow(self, piece: dict) -> None:
        try:
            from ..workflows import save_workflow

            save_workflow({
                "name": "内容出海",
                "id": f"overseas-{piece['id']}",
                "steps": [
                    {"no": 1, "title": "源稿审核", "board": "info", "employee": person("source_review")["name"]},
                    {"no": 2, "title": "九市场本土化", "board": "doc", "employee": person("localize")["name"], "depends": [1]},
                    {"no": 3, "title": "当地审核", "board": "info", "employee": person("local_review")["name"], "depends": [2]},
                    {"no": 4, "title": "图文与视频改编", "board": "code", "employee": person("image")["name"], "depends": [3]},
                    {"no": 5, "title": "成片制作", "board": "desktop", "employee": person("render")["name"], "depends": [4]},
                    {"no": 6, "title": "人工确认后四平台发布", "board": "dispatch", "employee": person("x")["name"], "depends": [5], "acceptance": ["按市场×容器×成片版本重新申请人工确认，不复用旧授权"]},
                    {"no": 7, "title": "数据分析与下一篇草稿", "board": "data", "employee": person("analyst")["name"], "depends": [6]},
                ],
            })
        except Exception:
            piece["workflow_error"] = "工作流未写入"


def wants_overseas(text: str) -> bool:
    stripped = (text or "").strip()
    return stripped.startswith("出海") or stripped.startswith("这篇，出海")


async def maybe_handle_text(text: str, session_key: str, gate, employee_id: str = "") -> str | None:
    if not wants_overseas(text):
        return None
    source = text.strip()
    if "\n" in source:
        first, rest = source.split("\n", 1)
        if first.startswith("出海") or first.startswith("这篇，出海"):
            source = rest.strip() or first
    ensure_registered()
    pipeline = Pipeline(gate=gate)
    if employee_id and employee_id != "chief":
        return None
    from .drafting import prepare
    try:
        piece = await prepare(source, pipeline=pipeline, session_key=session_key)
    except ValueError as error:
        return str(error)
    lines = summarize(piece)
    for market in dict.fromkeys(cut["market"] for cut in piece["cuts"].values()):
        for container in CONTAINERS:
            cut = piece["cuts"].get(_key(market, container))
            if cut and cut["state"] == "待确认":
                asked = pipeline.request_confirm(
                    piece, market, container, session_key, who=session_key, employee_id=employee_id,
                )
                if asked.get("ok"):
                    lines.append(asked["prompt"])
                elif asked.get("error"):
                    lines.append(asked["error"])
                return "\n".join(lines)
    return "\n".join(lines)


def execute_pending(params: dict, *, employee_id: str = "") -> str:
    from ..security import get_gate

    pipeline = Pipeline(gate=get_gate())
    from .tools import LOCK
    with LOCK:
        piece = pipeline.load(str(params.get("piece_id") or ""))
        result = pipeline.execute(piece, params, employee_id=employee_id)
    if not result.get("ok"):
        return str(result.get("error") or "不能确认")
    return f"已处理 {params.get('market')} {params.get('container')}：{result.get('state')}"


def reject_pending(params):
    from .tools import LOCK
    from .workspace import read_piece
    with LOCK:
        pipeline = Pipeline()
        piece = read_piece(params.get("piece_id"))
        cut = piece["cuts"][_key(params["market"], params["container"])]
        if cut["revision"] == params["revision"] and cut["state"] == "待确认":
            cut.update(state="改编", revision=cut["revision"] + 1, confirmations=[], error="用户退回改编")
            pipeline.save(piece)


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
                "made_with_ai": True,
            }
        elif container == "image" and platform == "x":
            pack = {
                "text": adapted["x_text"],
                "image_paths": assets,
                "made_with_ai": True,
            }
        elif container == "video" and platform == "youtube":
            pack = {
                "title": hook[:100],
                "description": text + "\n" + card.get("disclosure", ""),
                "tags": [card.get("language") or ""],
                "thumbnail_path": "",
                "video_path": video,
                "made_with_ai": True,
            }
        elif container == "video" and platform == "tiktok":
            pack = {
                "caption": hook,
                "hashtags": [card.get("language") or ""],
                "video_path": video,
                "made_with_ai": True,
            }
        elif container == "video" and platform == "instagram":
            pack = {"caption": hook, "video_path": video, "made_with_ai": True}
        elif container == "video" and platform == "x":
            pack = {
                "text": adapted["x_text"],
                "video_path": video,
                "made_with_ai": True,
            }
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
            "provider": "",
            "integration_id": "",
            "note": note,
        })
    return rows
