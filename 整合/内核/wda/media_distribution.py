"""Distribute an owner-verified Ark video to explicitly selected Postiz integrations."""

from __future__ import annotations

import asyncio
import math
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from .postiz import PostizClient, PostizError
from .webapp import Response

_ID = re.compile(r"[A-Za-z0-9_.:-]{1,160}")
_MAX_CHANNELS = 10
# An abandoned preparation can be taken over by a later confirmed request.
# A publisher must still own this reservation immediately before submitting.
_PREPARE_LEASE = 300


def _valid_id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


def _safely_retryable(row, now):
    return (row["status"] == "rejected" or
            (row["status"] == "preparing" and row["reserved_at"] + _PREPARE_LEASE <= now))


def _public(row):
    status = row["status"]
    now = time.time()
    data = {"channel_id": row["channel_id"], "name": row["name"], "provider": row["provider"],
            "status": "unknown" if status == "preparing" else status}
    if _safely_retryable(row, now):
        data.update(status="failed", retryable=True, retry_token=row["attempt"])
        if row["retry_at"] > now:
            data["retry_after"] = math.ceil(row["retry_at"] - now)
    if row["youtube_visibility"]:
        data["youtube_visibility"] = row["youtube_visibility"]
    if status == "published" and row["url"]:
        data["url"] = row["url"]
    if status == "preparing" and data.get("retryable"):
        data["message"] = "准备已中断，尚未提交帖子。可重新确认分发。"
    elif row["message"]:
        data["message"] = row["message"]
    return data


class _DeliveryStore:
    def __init__(self, directory):
        self.directory = Path(directory)

    def _connect(self):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = sqlite3.connect(self.directory / "distribution.sqlite3")
        db.row_factory = sqlite3.Row
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                owner TEXT NOT NULL, task_id TEXT NOT NULL, channel_id TEXT NOT NULL,
                name TEXT NOT NULL, provider TEXT NOT NULL, status TEXT NOT NULL,
                attempt TEXT NOT NULL, reserved_at REAL NOT NULL, submitted_at REAL NOT NULL DEFAULT 0,
                post_id TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL DEFAULT '', retry_at REAL NOT NULL DEFAULT 0,
                youtube_visibility TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(owner, task_id, channel_id))""")
        except Exception:
            db.close()
            raise
        return db

    def rows(self, owner, task_id):
        with closing(self._connect()) as db:
            return db.execute("SELECT * FROM deliveries WHERE owner=? AND task_id=? ORDER BY rowid",
                              (owner, task_id)).fetchall()

    def reserve(self, owner, task_id, channels, attempt, visibility, retries):
        claimed = []
        now = time.time()
        with closing(self._connect()) as db, db:
            for channel in channels:
                changed = db.execute("""INSERT INTO deliveries
                    (owner,task_id,channel_id,name,provider,status,attempt,reserved_at,message,youtube_visibility)
                    VALUES (?,?,?,?,?,'preparing',?,?,'正在准备视频，尚未取得发布回执。',?)
                    ON CONFLICT(owner,task_id,channel_id) DO UPDATE SET
                        attempt=excluded.attempt, reserved_at=excluded.reserved_at, status='preparing',
                        message=excluded.message, retry_at=0, youtube_visibility=excluded.youtube_visibility
                    WHERE deliveries.attempt=? AND ((deliveries.status='rejected' AND deliveries.retry_at<=?)
                          OR (deliveries.status='preparing' AND deliveries.reserved_at<=?))""",
                    (owner, task_id, channel["id"], channel["name"], channel["provider"],
                     attempt, now, visibility if channel["provider"] == "youtube" else "",
                     retries.get(channel["id"]), now, now - _PREPARE_LEASE))
                if changed.rowcount:
                    claimed.append(channel)
        return claimed

    def start_post(self, owner, task_id, channel_id, attempt):
        with closing(self._connect()) as db, db:
            # Persist this transition before the HTTP POST. A crash after it
            # cannot safely be distinguished from a successful upstream submit.
            return bool(db.execute("""UPDATE deliveries SET status='unknown', submitted_at=?, message=?
                WHERE owner=? AND task_id=? AND channel_id=? AND attempt=? AND status='preparing'""",
                (time.time(), "尚未取得发布回执，请到 Postiz 核查，勿重复发布。",
                 owner, task_id, channel_id, attempt)).rowcount)

    def finish(self, owner, task_id, channel_id, attempt, status, message="", post_id="", retry_after=None):
        with closing(self._connect()) as db, db:
            db.execute("""UPDATE deliveries SET status=?, message=?, post_id=?, retry_at=?
                WHERE owner=? AND task_id=? AND channel_id=? AND attempt=?""",
                (status, message, post_id, time.time() + retry_after if retry_after else 0,
                 owner, task_id, channel_id, attempt))

    def receipt(self, row, status, url="", message=""):
        with closing(self._connect()) as db, db:
            db.execute("""UPDATE deliveries SET status=?, url=?, message=?
                WHERE owner=? AND task_id=? AND channel_id=? AND post_id=? AND status='submitted'""",
                (status, url, message, row["owner"], row["task_id"], row["channel_id"], row["post_id"]))

    def delay_receipts(self, owner, task_id, until, message):
        with closing(self._connect()) as db, db:
            db.execute("""UPDATE deliveries SET retry_at=MAX(retry_at,?), message=?
                WHERE owner=? AND task_id=? AND status='submitted'""", (until, message, owner, task_id))


def register_distribution_routes(app, media_service, client=None):
    from .adapters.local_ws import _is_local

    store = _DeliveryStore(media_service.directory)

    def postiz():
        return client if client is not None else PostizClient()

    def param(query, name):
        value = query.get(name, "")
        return value[0] if isinstance(value, list) and value else value

    def check_owner(query):
        if not _is_local(query) and app.auth is None:
            return Response.error(403, "分发操作仅允许本机或已登录的部署使用。")
        if not param(query, "__media_owner__"):
            return Response.error(428, "请先打开媒体工作台以建立浏览器身份。")
        return None

    def unavailable(exc):
        if isinstance(exc, PostizError):
            retry = exc.retry_after
            headers = [("retry-after", str(retry))] if retry is not None else []
            return Response.json({"ok": False, "detail": str(exc)}, status=429 if retry is not None else 502,
                                 headers=headers)
        return Response.error(503, "分发记录或连接暂不可用。请先查询现有记录。")

    @app.get("/api/media/distribution/channels")
    async def channels(query):
        denied = check_owner(query)
        if denied is not None:
            return denied
        try:
            api = postiz()
            if not api.configured:
                return Response.json({"ok": True, "configured": False, "channels": [],
                                      "detail": "尚未配置 Postiz 服务或 API Key。"})
            items = await api.channels()
            return Response.json({"ok": True, "configured": True, "channels": [
                {key: channel[key] for key in ("id", "name", "provider")} for channel in items
            ]})
        except Exception as exc:
            return unavailable(exc)

    @app.post("/api/media/distribution/publish")
    async def publish(query, body):
        denied = check_owner(query)
        if denied is not None:
            return denied
        owner, task_id = param(query, "__media_owner__"), body.get("task_id")
        ids, title, caption = body.get("channel_ids"), body.get("title", ""), body.get("caption", "")
        visibility = body.get("youtube_visibility", "private")
        kids = body.get("youtube_made_for_kids", False)
        retries = body.get("retry_tokens", {})
        if visibility not in ("private", "unlisted", "public"):
            return Response.error(400, "YouTube 可见性无效。")
        if not isinstance(kids, bool):
            return Response.error(400, "YouTube 儿童受众设置无效。")
        if body.get("confirm") is not True:
            return Response.error(400, "请先确认发布到所选账号。")
        if not _valid_id(task_id):
            return Response.error(400, "视频任务号无效。")
        if (not isinstance(ids, list) or not 1 <= len(ids) <= _MAX_CHANNELS
                or not all(_valid_id(i) for i in ids) or len(set(ids)) != len(ids)):
            return Response.error(400, "请选择 1 到 10 个不同的账号。")
        if (not isinstance(retries, dict) or not all(i in ids and _valid_id(token)
                                                     for i, token in retries.items())):
            return Response.error(400, "重试凭据无效，请刷新发布状态。")
        if not isinstance(title, str) or len(title) > 100:
            return Response.error(400, "标题最多 100 字。")
        if not isinstance(caption, str) or len(caption) > 2200:
            return Response.error(400, "文案最多 2200 字。")
        try:
            rows = await asyncio.to_thread(store.rows, owner, task_id)
            known = {row["channel_id"]: row for row in rows}
            now = time.time()
            fresh = [i for i in ids if i not in known or
                     (retries.get(i) == known[i]["attempt"] and _safely_retryable(known[i], now)
                      and known[i]["retry_at"] <= now)]
            if fresh:
                code, video = await media_service.video_task(owner, task_id)
                if not video.get("ok"):
                    return Response.json(video, status=code)
                if video.get("status") != "succeeded" or not video.get("url"):
                    return Response.error(409, "请等待视频生成完成后再发布。")
                api = postiz()
                if not api.configured:
                    return Response.error(503, "尚未配置 Postiz 服务或 API Key。")
                available = {c["id"]: c for c in await api.channels()}
                if any(i not in available for i in fresh):
                    return Response.error(400, "选中的账号未连接或已停用，请刷新账号列表。")
                if not title.strip() and any(available[i]["provider"] == "youtube" for i in fresh):
                    return Response.error(400, "请输入 YouTube 视频标题。")
                attempt = secrets.token_hex(16)
                claimed = await asyncio.to_thread(store.reserve, owner, task_id, [available[i] for i in fresh],
                                                  attempt, visibility, retries)
                if claimed:
                    await publish_claimed(api, owner, task_id, claimed, attempt, video["url"], caption, title.strip(),
                                          visibility, kids)
                known = {row["channel_id"]: row for row in await asyncio.to_thread(store.rows, owner, task_id)}
            return Response.json({"ok": True, "deliveries": [_public(known[i]) for i in ids]})
        except Exception as exc:
            return unavailable(exc)

    async def publish_claimed(api, owner, task_id, claimed, attempt, video_url, caption, title, visibility, kids):
        try:
            media = await api.upload(video_url)
        except Exception as exc:
            message = str(exc) if isinstance(exc, PostizError) else "视频上传失败。"
            for c in claimed:
                await asyncio.to_thread(store.finish, owner, task_id, c["id"], attempt,
                                        "rejected", "未提交帖子。" + message,
                                        retry_after=exc.retry_after if isinstance(exc, PostizError) else None)
            return

        retry_after = None
        for channel in claimed:
            channel_id = channel["id"]
            if retry_after:
                await asyncio.to_thread(store.finish, owner, task_id, channel_id, attempt, "rejected",
                                        "上游要求稍后重试，此账号尚未提交。", retry_after=retry_after)
                continue
            if not await asyncio.to_thread(store.start_post, owner, task_id, channel_id, attempt):
                continue
            try:
                options = {"youtube_visibility": visibility, "youtube_made_for_kids": kids} \
                    if channel["provider"] == "youtube" else {}
                post_id = await api.publish(channel, media, caption, title, **options)
            except PostizError as exc:
                status = "unknown" if exc.uncertain else "rejected"
                retry_after = exc.retry_after
                await asyncio.to_thread(store.finish, owner, task_id, channel_id, attempt, status, str(exc),
                                        retry_after=retry_after)
            except Exception:
                await asyncio.to_thread(store.finish, owner, task_id, channel_id, attempt,
                                        "unknown", "发布回执不明，请在 Postiz 核查。")
            else:
                if isinstance(post_id, str) and post_id:
                    await asyncio.to_thread(store.finish, owner, task_id, channel_id, attempt,
                                            "submitted", "Postiz 已接收，等待平台回执。", post_id)

    @app.get("/api/media/distribution/status")
    async def status(query):
        denied = check_owner(query)
        if denied is not None:
            return denied
        owner, task_id = param(query, "__media_owner__"), param(query, "task_id")
        if not _valid_id(task_id):
            return Response.error(400, "视频任务号无效。")
        try:
            rows = await asyncio.to_thread(store.rows, owner, task_id)
            if not rows:
                code, video = await media_service.video_task(owner, task_id)
                if not video.get("ok") and video.get("status") not in ("expired", "failed", "cancelled"):
                    return Response.json(video, status=code)
            waiting = [r for r in rows if r["status"] == "submitted" and r["retry_at"] <= time.time()]
            if waiting:
                api = postiz()
                for row in waiting:
                    try:
                        receipt = await api.receipt(row["channel_id"], row["post_id"], row["submitted_at"])
                    except PostizError as exc:
                        if exc.retry_after:
                            await asyncio.to_thread(store.delay_receipts, owner, task_id,
                                                    time.time() + exc.retry_after, str(exc))
                            break
                        await asyncio.to_thread(store.receipt, row, "submitted", "", str(exc))
                    else:
                        state = receipt["status"]
                        if state not in ("submitted", "published", "failed"):
                            continue
                        await asyncio.to_thread(store.receipt, row, state, receipt.get("url") or "",
                                                receipt.get("message") or "")
                rows = await asyncio.to_thread(store.rows, owner, task_id)
            return Response.json({"ok": True, "deliveries": [_public(row) for row in rows]})
        except Exception as exc:
            return unavailable(exc)
