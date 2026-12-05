"""火山方舟图片同步、视频轮询。密钥只从环境变量读取，模态不对不发请求。"""

from __future__ import annotations

import os
import time
from pathlib import Path

_ARK = "https://ark.cn-beijing.volces.com/api/v3"


class RenderResult:
    def __init__(self, ok: bool, paths: list[str] | None = None, error: str = "", task_id: str = "") -> None:
        self.ok = ok
        self.paths = paths or []
        self.error = error
        self.task_id = task_id


class VolcengineRenderer:
    def __init__(
        self,
        *,
        image_endpoint: str = "",
        video_endpoint: str = "",
        api_key_env: str = "VOLCENGINE_ARK_API_KEY",
        video_timeout_sec: int = 900,
    ) -> None:
        self.image_endpoint = image_endpoint
        self.video_endpoint = video_endpoint
        self.api_key_env = api_key_env
        self.video_timeout_sec = video_timeout_sec

    def _key(self) -> str:
        return os.environ.get(self.api_key_env, "").strip()

    def _reject(self, endpoint: str, other: str, kind: str) -> str:
        key = self._key()
        if not key or not endpoint:
            return "凭证或接入点不可用"
        if endpoint == other:
            return "模态不匹配"
        wrong = "video:" if kind == "image" else "image:"
        if endpoint.startswith(wrong):
            return "模态不匹配"
        if endpoint.startswith("fail"):
            return "接入点不可用"
        return ""

    def render_image(self, cards: list[dict], dest: Path) -> RenderResult:
        reason = self._reject(self.image_endpoint, self.video_endpoint, "image")
        if reason:
            return RenderResult(False, error=reason)
        dest.mkdir(parents=True, exist_ok=True)
        paths: list[str] = []
        for index, card in enumerate(cards, start=1):
            payload = {
                "model": self.image_endpoint,
                "prompt": card.get("prompt") or "",
                "text": card.get("on_image") or "",
            }
            body, error = _post_json(f"{_ARK}/images/generations", self._key(), payload, timeout=60)
            if error:
                return RenderResult(False, paths=paths, error=error)
            target = dest / str(index)
            written = _write_image(body, target)
            if written is None:
                return RenderResult(False, paths=paths, error="图片响应没有文件")
            paths.append(str(written))
        return RenderResult(True, paths=paths)

    def render_video(self, story: dict, dest: Path) -> RenderResult:
        reason = self._reject(self.video_endpoint, self.image_endpoint, "video")
        if reason:
            return RenderResult(False, error=reason)
        dest.mkdir(parents=True, exist_ok=True)
        payload = {
            "model": self.video_endpoint,
            "content": [{
                "type": "text",
                "text": story.get("script") or "",
            }],
        }
        body, error = _post_json(
            f"{_ARK}/contents/generations/tasks", self._key(), payload, timeout=60,
        )
        if error:
            return RenderResult(False, error=error)
        task_id = str(body.get("id") or body.get("task_id") or "")
        if not task_id:
            return RenderResult(False, error="视频响应没有任务号")
        deadline = time.time() + max(1, int(self.video_timeout_sec))
        while time.time() < deadline:
            polled, poll_error = _get_json(
                f"{_ARK}/contents/generations/tasks/{task_id}", self._key(), timeout=30,
            )
            if poll_error:
                return RenderResult(False, error=poll_error, task_id=task_id)
            status = str(polled.get("status") or "").lower()
            if status in {"succeeded", "success", "completed"}:
                saved = _write_video(polled, dest / "final")
                if saved is None:
                    return RenderResult(False, error="成片下载失败", task_id=task_id)
                return RenderResult(True, paths=[str(saved)], task_id=task_id)
            if status in {"failed", "cancelled", "canceled"}:
                return RenderResult(False, error="视频任务失败", task_id=task_id)
            time.sleep(2)
        return RenderResult(False, error="视频任务超时", task_id=task_id)


def _post_json(url: str, key: str, payload: dict, timeout: int) -> tuple[dict, str]:
    return _request("POST", url, key, payload, timeout)


def _get_json(url: str, key: str, timeout: int) -> tuple[dict, str]:
    return _request("GET", url, key, None, timeout)


def _request(method: str, url: str, key: str, payload: dict | None, timeout: int) -> tuple[dict, str]:
    import httpx

    headers = {"Authorization": f"Bearer {key}"}
    try:
        if method == "POST":
            response = httpx.post(url, headers=headers, json=payload, timeout=timeout)
        else:
            response = httpx.get(url, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {}, type(exc).__name__
    if response.status_code >= 400:
        return {}, f"HTTP {response.status_code}"
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        return {}, "返回无法解析"
    return body if isinstance(body, dict) else {}, ""


def _write_image(body: dict, target: Path) -> Path | None:
    import base64

    data = body.get("data")
    item = data[0] if isinstance(data, list) and data else body
    if not isinstance(item, dict):
        return None
    encoded = item.get("b64_json") or item.get("b64")
    if isinstance(encoded, str) and encoded:
        target.write_bytes(base64.b64decode(encoded))
        return target
    url = item.get("url")
    if isinstance(url, str) and url:
        return _download(url, target)
    return None


def _write_video(body: dict, target: Path) -> Path | None:
    content = body.get("content") or body.get("output") or body
    url = ""
    if isinstance(content, dict):
        url = str(content.get("video_url") or content.get("url") or "")
    elif isinstance(content, list) and content and isinstance(content[0], dict):
        url = str(content[0].get("video_url") or content[0].get("url") or "")
    if not url:
        return None
    return _download(url, target)


def _download(url: str, target: Path) -> Path | None:
    import httpx

    try:
        response = httpx.get(url, timeout=60)
    except Exception:  # noqa: BLE001
        return None
    if response.status_code >= 400 or not response.content:
        return None
    target.write_bytes(response.content)
    return target
