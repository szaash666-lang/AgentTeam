"""Postiz Public API v1 for generated videos. The authorized channel lives in Postiz."""

import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urlsplit

import httpx

_CLOUD = "https://api.postiz.com/public/v1"
_PROVIDERS = {"youtube", "instagram", "instagram-standalone"}
_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")


class PostizError(Exception):
    def __init__(self, message: str, *, uncertain: bool = False, retry_after: int | None = None):
        super().__init__(message)
        self.uncertain = uncertain
        self.retry_after = retry_after


def _id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def _url(value, *, http=False):
    if not isinstance(value, str) or not value or "\\" in value or any(c.isspace() or not c.isprintable() for c in value):
        return None
    try:
        parsed = urlsplit(value)
        # Accessing port also checks malformed ports.
        _ = parsed.port
        if (parsed.scheme in ({"https", "http"} if http else {"https"}) and parsed.hostname
                and parsed.username is None and parsed.password is None and not parsed.fragment):
            return parsed
    except ValueError:
        pass
    return None


def _retry_after(value):
    if not value:
        return None
    try:
        if value.strip().isdigit():
            return min(int(value), 2**31 - 1)
        return max(0, int((parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()) + 1)
    except (ValueError, OverflowError, TypeError):
        return None


def _permalink(provider, value):
    url = _url(value)
    if not url or url.port not in (None, 443):
        return None
    host = url.hostname.lower()
    if provider == "youtube":
        if host == "youtu.be":
            video = url.path.strip("/")
        elif host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
            if url.path == "/watch":
                values = parse_qs(url.query).get("v", [])
                video = values[0] if len(values) == 1 else ""
            elif url.path.startswith("/shorts/"):
                video = url.path.removeprefix("/shorts/").rstrip("/")
            else:
                return None
        else:
            return None
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
            return f"https://www.youtube.com/watch?v={video}"
    if provider in ("instagram", "instagram-standalone") and host in ("instagram.com", "www.instagram.com"):
        if re.fullmatch(r"/(reel|p)/[A-Za-z0-9_-]+/?", url.path):
            return "https://www.instagram.com" + url.path.rstrip("/") + "/"
    return None


def _submitted_date(value):
    try:
        if isinstance(value, str):
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        elif isinstance(value, datetime):
            date = value
        else:
            date = datetime.fromtimestamp(value, timezone.utc)
        return date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date.astimezone(timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        raise PostizError("发布记录缺少有效的提交时间。") from None


class PostizClient:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None):
        self._key = os.environ.get("POSTIZ_API_KEY", "").strip()
        base = (os.environ.get("POSTIZ_API_BASE_URL", "").strip() or _CLOUD).rstrip("/")
        url = _url(base, http=True)
        self._base = ""
        if url and not url.query:
            self._base = base if url.path.endswith("/public/v1") else base + "/public/v1"
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._base and self._key and self._key.isascii() and self._key.isprintable()
                    and " " not in self._key)

    async def _request(self, method, path, *, payload=None, params=None, timeout=30):
        if not self.configured:
            raise PostizError("Postiz API 密钥或服务地址未配置正确。")
        is_post = method == "POST"
        try:
            async with httpx.AsyncClient(transport=self._transport, follow_redirects=False,
                                         timeout=httpx.Timeout(timeout, connect=10)) as client:
                response = await client.request(method, self._base + path, json=payload, params=params,
                                                headers={"Authorization": self._key})
        except (httpx.RequestError, httpx.InvalidURL, OSError):
            raise PostizError("未收到 Postiz 的完整响应。", uncertain=is_post) from None
        status = response.status_code
        if not response.is_success:
            detail = {400: "请求参数或频道设置不适用", 401: "API 密钥无效", 403: "频道未授权或套餐额度不足",
                      404: "接口或频道不存在", 413: "上传文件过大", 429: "请求过于频繁"}.get(status, "请求未成功")
            raise PostizError(f"Postiz HTTP {status}，{detail}。",
                              uncertain=is_post and (status < 400 or status == 408 or status >= 500),
                              retry_after=_retry_after(response.headers.get("Retry-After")))
        try:
            return response.json()
        except (ValueError, UnicodeError):
            raise PostizError("Postiz 返回的数据无法解析。", uncertain=is_post) from None

    async def channels(self) -> list[dict]:
        rows = await self._request("GET", "/integrations")
        if not isinstance(rows, list):
            raise PostizError("Postiz 返回的频道列表格式异常。")
        result = []
        for row in rows:
            if not isinstance(row, dict) or row.get("disabled", False) is not False:
                continue
            provider = row.get("identifier")
            if isinstance(provider, str) and provider in _PROVIDERS and _id(row.get("id")):
                name = row.get("name")
                result.append({"id": row["id"], "name": name if isinstance(name, str) and name else provider,
                               "provider": provider})
        return result

    @staticmethod
    def _media_ok(media):
        if not isinstance(media, dict) or not _id(media.get("id")):
            return False
        path = media.get("path")
        if _url(path, http=True):
            return True
        # Older self-hosted uploads can use paths relative to Postiz's upload
        # directory. These are passed back to Postiz; this client never opens them.
        return (isinstance(path, str) and bool(re.fullmatch(r"/[A-Za-z0-9_./-]+", path))
                and all(part not in ("", ".", "..") for part in path[1:].split("/")))

    async def upload(self, url: str) -> dict:
        if not _url(url):
            raise PostizError("视频需要可供 Postiz 读取的 HTTPS 地址。")
        media = await self._request("POST", "/upload-from-url", payload={"url": url}, timeout=180)
        if not self._media_ok(media) or media.get("status", "ready") != "ready":
            raise PostizError("Postiz 未返回可用的媒体回执。", uncertain=True)
        return {"id": media["id"], "path": media["path"]}

    async def publish(self, channel: dict, media: dict, caption: str, title: str,
                      *, youtube_visibility: str = "private", youtube_made_for_kids: bool = False) -> str:
        if not isinstance(channel, dict) or not _id(channel.get("id")) or not self._media_ok(media):
            raise PostizError("频道或媒体回执无效。")
        provider = channel.get("provider")
        if not isinstance(provider, str) or provider not in _PROVIDERS:
            raise PostizError("此频道不支持视频发布。")
        if not isinstance(caption, str) or len(caption) > (5000 if provider == "youtube" else 2200):
            raise PostizError("文案超过频道限制或格式不正确。")
        settings = {"__type": provider, "made_with_ai": True}
        if provider == "youtube":
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
                raise PostizError("YouTube 视频标题须为 1 至 100 个字符。")
            if youtube_visibility not in ("private", "unlisted", "public"):
                raise PostizError("YouTube 可见范围无效。")
            if not isinstance(youtube_made_for_kids, bool):
                raise PostizError("YouTube 儿童受众设置无效。")
            settings.update(title=title.strip(), type=youtube_visibility,
                            selfDeclaredMadeForKids="yes" if youtube_made_for_kids else "no")
        else:
            settings["post_type"] = "post"
        channel_id = channel["id"]
        payload = {"type": "now", "date": datetime.now(timezone.utc).isoformat(), "shortLink": False, "tags": [],
                   "posts": [{"integration": {"id": channel_id}, "settings": settings,
                              "value": [{"content": caption, "image": [{"id": media["id"], "path": media["path"]}]}]}]}
        rows = await self._request("POST", "/posts", payload=payload)
        if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
                or rows[0].get("integration") != channel_id or not _id(rows[0].get("postId"))):
            raise PostizError("Postiz 未返回对应频道的发布记录号。", uncertain=True)
        return rows[0]["postId"]

    async def receipt(self, channel_id: str, post_id: str, submitted_at) -> dict:
        if not _id(channel_id) or not _id(post_id):
            raise PostizError("频道或发布记录号无效。")
        date = _submitted_date(submitted_at)
        days = timedelta(days=1)
        params = {"startDate": (date - days).isoformat(), "endDate": (date + days).isoformat()}
        data = await self._request("GET", "/posts", params=params)
        if not isinstance(data, dict) or not isinstance(data.get("posts"), list):
            raise PostizError("Postiz 返回的发布状态格式异常。")
        for row in data["posts"]:
            if not isinstance(row, dict) or row.get("id") != post_id:
                continue
            channel = row.get("integration")
            if not isinstance(channel, dict) or channel.get("id") != channel_id:
                continue
            if row.get("state") == "ERROR":
                return {"status": "failed"}
            if row.get("state") == "PUBLISHED":
                url = _permalink(channel.get("providerIdentifier"), row.get("releaseURL"))
                if url:
                    return {"status": "published", "url": url}
        return {"status": "submitted"}
