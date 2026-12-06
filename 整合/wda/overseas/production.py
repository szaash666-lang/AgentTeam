import json
import time

from .pipeline import _key, _deliveries


def render(piece, market, container, pipeline, service, *, query_only=False):
    cut = piece.get("cuts", {}).get(_key(market, container))
    if container not in ("image", "video") or cut is None:
        raise ValueError("市场或容器不存在")
    if not piece.get("source_review_passed") or not cut.get("local_review_passed"):
        raise ValueError("源稿和当地审核均通过后才能制作")
    if cut["state"] in ("待确认", "已发布", "平台失败"):
        return cut
    if cut["state"] not in ("待生成", "生成中", "成片失败"):
        raise ValueError("当前阶段不能制作成片")
    adapted = cut.get("adapted") or {}
    if adapted.get("x_over_limit") or (container == "video" and not adapted.get("story_ready")):
        raise ValueError("正文或分镜不满足生成要求")
    if not query_only and not pipeline.renderer.ready(container):
        raise ValueError("请先配置方舟密钥和对应模型接入点")
    owner = f"overseas:{piece['id']}"
    destination = pipeline.asset_dir / piece["id"] / market / container / str(cut["revision"])
    destination.mkdir(parents=True, exist_ok=True)
    cut.setdefault("media_jobs", {})
    cut.setdefault("generation_started_at", time.time())
    cut.update(state="生成中", error="")
    cut["confirmations"] = []
    pipeline.save(piece)
    try:
        prompts = [str(card["prompt"]) + "\n画面文字：" + str(card["on_image"]) + ("\n文字从右向左排列。" if card.get("rtl") else "") for card in adapted["cards"]] if container == "image" else [json.dumps(adapted["story"], ensure_ascii=False)]
        assets = []
        for index, prompt in enumerate(prompts):
            request_id = f"{piece['id']}:{market}:{container}:{cut['revision']}:{index}"
            job = cut["media_jobs"].setdefault(request_id, {})
            target = destination / (f"{index + 1}.png" if container == "image" else "final.mp4")
            if job.get("downloaded") and target.is_file():
                assets.append(str(target))
                continue
            if query_only and not job.get("submitted"):
                raise ValueError("没有已提交的媒体任务")
            if container == "video" and job.get("task_id"):
                status, response = service._video_task(owner, job["task_id"])
            elif query_only and container == "image":
                status, response = service._image_result(owner, request_id)
            else:
                job["submitted"] = True
                pipeline.save(piece)
                status, response = service._submit(container, owner, request_id, prompt)
            job.update(status=response.get("status", ""), task_id=response.get("task_id") or job.get("task_id", ""))
            cut["task_id"] = job["task_id"]
            pipeline.save(piece)
            if status >= 400:
                raise ValueError(response.get("detail") or "媒体生成失败")
            if response.get("status") != "succeeded":
                if time.time() - cut["generation_started_at"] > pipeline.settings["video_timeout_sec"]:
                    raise ValueError("视频等待超时，可查询原任务，不会重新提交")
                return cut
            if not pipeline.renderer._download(response.get("url"), target):
                raise ValueError("成片下载失败，可查询原任务重试下载")
            job["downloaded"] = True
            assets.append(str(target))
            pipeline.save(piece)
        cut.update(assets=assets, deliveries=_deliveries(market, container, cut["localized"], cut["card"], adapted, assets), state="待确认", error="")
    except Exception as error:
        cut.update(state="成片失败", error=str(error)[:300])
    finally:
        pipeline.save(piece)
    return cut
