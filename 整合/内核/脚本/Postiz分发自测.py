"""Postiz 公共 API 契约与分发回执回归。两个独立内核进程共用临时数据库；上游全部模拟。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import httpx

from 火山媒体接口自测 import VIDEO_TASK, VIDEO_URL, provider as ark_response

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
API = "/api/media/distribution"
KEY = "local-only-fixture"
YOUTUBE, REJECTED, UNKNOWN = "yt-owner", "ig-rejected", "ig-unconfirmed"
TARGETS = [YOUTUBE, REJECTED, UNKNOWN]
MEDIA = {"id": "vid-fixture", "path": "https://media.example.invalid/upload/test.mp4"}
WORK = "https://www.youtube.com/watch?v=4eSTabC_D01"
TITLE, CAPTION = "测试短片", "指定频道的视频说明"


class PostizFixture:
    """GET /integrations、POST /upload-from-url、POST/GET /posts 使用公开 API 的 JSON 格式。"""

    def __init__(self, directory: Path):
        self.log = directory / "postiz.jsonl"
        self.creating = asyncio.Event()
        self.resume = asyncio.Event()
        self.receipt = "QUEUE"
        self.fail_upload_once = False
        self.accept_instagram = False

    @property
    def requests(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == KEY, "Postiz 使用裸 API key 鉴权"
        assert request.url.scheme == "https" and request.url.host == "api.postiz.com"
        assert request.url.path.startswith("/public/v1/")
        path = request.url.path.removeprefix("/public/v1/")
        body = json.loads(request.content) if request.content else None
        with self.log.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"method": request.method, "path": path, "body": body}) + "\n")
        if (request.method, path) == ("GET", "integrations"):
            channels = [
                (YOUTUBE, "测试影棚", "youtube", False),
                (REJECTED, "短片甲", "instagram", False),
                (UNKNOWN, "短片乙", "instagram-standalone", False),
                ("unused", "未选择的账号", "youtube", False),
                ("disabled", "已停用", "youtube", True),
                ("not-video", "不支持的平台", "reddit", False),
            ]
            return httpx.Response(200, json=[
                {"id": id_, "name": name, "identifier": provider, "disabled": disabled}
                for id_, name, provider, disabled in channels
            ])
        if (request.method, path) == ("POST", "upload-from-url"):
            assert body["url"] == VIDEO_URL
            if self.fail_upload_once:
                self.fail_upload_once = False
                return httpx.Response(400, json={"message": "mock upload refused"})
            return httpx.Response(201, json=MEDIA)
        if (request.method, path) == ("POST", "posts"):
            assert body["type"] == "now" and len(body["posts"]) == 1
            post = body["posts"][0]
            channel = post["integration"]["id"]
            assert len(post["value"]) == 1
            value = post["value"][0]
            assert len(value["image"]) == 1 and value["content"] == CAPTION
            assert all(value["image"][0][key] == MEDIA[key] for key in ("id", "path"))
            if channel in (YOUTUBE, "unused"):
                settings = post["settings"]
                assert settings["__type"] == "youtube" and settings["title"] == TITLE
                assert settings["type"] == ("private" if channel == YOUTUBE else "public")
                assert settings["selfDeclaredMadeForKids"] == ("no" if channel == YOUTUBE else "yes")
                if channel == YOUTUBE:
                    self.creating.set()
                    await asyncio.wait_for(self.resume.wait(), timeout=8)
                return httpx.Response(201, json=[{"postId": "post-" + channel, "integration": channel}])
            if channel == REJECTED:
                assert post["settings"]["__type"] == "instagram"
                if self.accept_instagram:
                    return httpx.Response(201, json=[{"postId": "post-ig", "integration": channel}])
                return httpx.Response(400, json={"message": "fixture rejected account"})
            if channel == UNKNOWN:
                # 请求已传出，客户端未收到回执。自动重提可能在真实账号形成第二条作品。
                raise httpx.ReadTimeout("fixture lost acknowledgement", request=request)
        if (request.method, path) == ("GET", "posts"):
            params = request.url.params
            start = datetime.fromisoformat(params["startDate"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(params["endDate"].replace("Z", "+00:00"))
            assert start < end and start <= datetime.now(timezone.utc)
            row = {"id": "post-" + YOUTUBE, "integration": {"id": YOUTUBE, "providerIdentifier": "youtube"},
                   "state": self.receipt, "releaseURL": WORK}
            if self.receipt == "wrong-account":
                row.update(state="PUBLISHED", integration={"id": "other-account", "providerIdentifier": "youtube"})
            if self.receipt == "no-permalink":
                row.update(state="PUBLISHED", releaseURL="https://www.youtube.com/")
            rows = [row]
            if self.accept_instagram:
                rows.append({"id": "post-ig", "integration": {"id": REJECTED, "providerIdentifier": "instagram"},
                             "state": "ERROR", "releaseURL": ""})
            return httpx.Response(200, json={"posts": rows})
        raise AssertionError(f"意外的 Postiz 请求 {request.method} {path}")


def states(response):
    assert response.is_success, (response.status_code, response.text)
    return {row["channel_id"]: row for row in response.json()["deliveries"]}


def creates(fixture):
    return Counter(r["body"]["posts"][0]["integration"]["id"] for r in fixture.requests
                   if r["method"] == "POST" and r["path"] == "posts")


async def phase(directory: Path, resumed: bool) -> None:
    os.environ.update(WDA_STORAGE_ROOT=str(directory / "data"), WDA_SERVER_MODE="",
                      POSTIZ_API_KEY=KEY, POSTIZ_API_BASE_URL="https://api.postiz.com/public/v1", AGENTTEAM_TEST_ARK="local-ark-fixture")
    from wda import media_api, media_distribution
    from wda.overseas.volcengine import VolcengineRenderer
    from wda.postiz import PostizClient
    from wda.webapp import MiniApp

    fixture = PostizFixture(directory)
    postiz = PostizClient(transport=httpx.MockTransport(fixture))
    ark = VolcengineRenderer(image_endpoint="ep-test-image", video_endpoint="ep-test-video",
                             api_key_env="AGENTTEAM_TEST_ARK",
                             transport=httpx.MockTransport(lambda req: ark_response(directory, req)))
    app = MiniApp()
    with patch.object(media_distribution, "PostizClient", return_value=postiz):
        media_api.register_media_routes(app)
    options = {"transport": httpx.ASGITransport(app=app), "base_url": "http://127.0.0.1", "trust_env": False}
    cookie_file = directory / "owner.json"
    owner_cookies = json.loads(cookie_file.read_text()) if resumed else {}
    async with (httpx.AsyncClient(**options, cookies=owner_cookies) as owner,
                httpx.AsyncClient(**options) as guest):
        with (patch.object(media_api, "_renderer", return_value=ark),
              patch.object(media_distribution, "PostizClient", return_value=postiz)):
            await owner.get("/api/media/status")
            await guest.get("/api/media/status")
            payload = {"task_id": VIDEO_TASK, "title": TITLE, "caption": CAPTION, "channel_ids": TARGETS, "confirm": True}
            if not resumed:
                cookie_file.write_text(json.dumps(dict(owner.cookies)))
                (directory / "provider-status").write_text("running")
                task = await owner.post("/api/media/video", json={"request_id": str(uuid.uuid4()), "prompt": "测试视频"})
                assert task.is_success and task.json()["task_id"] == VIDEO_TASK
                listed = await owner.get(API + "/channels")
                assert listed.is_success and listed.json()["configured"]
                assert {r["id"] for r in listed.json()["channels"]} == set(TARGETS) | {"unused"}
                assert KEY not in listed.text and not creates(fixture)
                print("PASS 账号过滤与仅服务器鉴权")

                for confirm in (False, "true", None):
                    res = await owner.post(API + "/publish", json={**payload, "confirm": confirm})
                    assert 400 <= res.status_code < 500
                for task_id in ("missing", VIDEO_TASK):
                    res = await owner.post(API + "/publish", json={**payload, "task_id": task_id})
                    assert 400 <= res.status_code < 500
                bad = await owner.post("/api/media/video", json={"request_id": str(uuid.uuid4()), "prompt": "失败样片"})
                failed = await owner.post(API + "/publish", json={**payload, "task_id": bad.json()["task_id"]})
                assert 400 <= failed.status_code < 500
                (directory / "provider-status").write_text("succeeded")
                assert (await owner.get("/api/media/video/task", params={"id": VIDEO_TASK})).json()["status"] == "succeeded"
                for change in ({"youtube_visibility": "friends"}, {"youtube_made_for_kids": "yes"},
                               {"channel_ids": ["disabled"]},
                               {"channel_ids": ["not-video"]}, {"channel_ids": [YOUTUBE, YOUTUBE]}):
                    invalid = await owner.post(API + "/publish", json={**payload, **change})
                    assert invalid.status_code == 400
                for path, method in (("/publish", "post"), ("/status", "get")):
                    res = (await guest.post(API + path, json=payload) if method == "post" else
                           await guest.get(API + path, params={"task_id": VIDEO_TASK}))
                    assert res.status_code in {403, 404}
                assert not any(r["method"] == "POST" for r in fixture.requests)
                print("PASS 未确认、未完成、未知视频及其他浏览器均无法开始分发")

                first = asyncio.create_task(owner.post(API + "/publish", json=payload))
                try:
                    await asyncio.wait_for(fixture.creating.wait(), timeout=6)
                    overlapping = asyncio.create_task(owner.post(API + "/publish", json=payload))
                    await asyncio.sleep(.05)
                finally:
                    fixture.resume.set()
                for response in await asyncio.gather(first, overlapping):
                    assert response.is_success or response.status_code == 409, response.text
                assert creates(fixture) == Counter({channel: 1 for channel in TARGETS})
                rows = states(await owner.get(API + "/status", params={"task_id": VIDEO_TASK}))
                assert {k: v["status"] for k, v in rows.items()} == {
                    YOUTUBE: "submitted", REJECTED: "failed", UNKNOWN: "unknown"}
                assert rows[REJECTED]["retryable"] and rows[REJECTED]["retry_token"]
                assert not rows[UNKNOWN].get("retryable") and not rows[YOUTUBE].get("url")
                print("PASS 上传成片、指定频道、YouTube 私密设置；并发只提交一次且各渠道独立记账")
                return

            before = creates(fixture)
            assert before == Counter({channel: 1 for channel in TARGETS})
            replay = await owner.post(API + "/publish", json=payload)
            assert replay.is_success or replay.status_code == 409
            for receipt in ("wrong-account", "no-permalink", "PUBLISHED"):
                fixture.receipt = receipt
                rows = states(await owner.get(API + "/status", params={"task_id": VIDEO_TASK}))
                yt = rows[YOUTUBE]
                if receipt == "PUBLISHED":
                    assert yt["status"] == "published" and yt.get("url") == WORK, yt
                else:
                    assert yt["status"] == "submitted" and not yt.get("url"), yt
                assert rows[REJECTED]["status"] == "failed" and rows[UNKNOWN]["status"] == "unknown"
            changed = await owner.post(API + "/publish", json={**payload, "channel_ids": [YOUTUBE],
                                                              "youtube_visibility": "public"})
            assert changed.is_success or changed.status_code == 409
            assert creates(fixture) == before
            print("PASS 改已发布作品的可见性不触发重复创建")
            fixture.fail_upload_once = True
            public = {**payload, "channel_ids": ["unused"], "youtube_visibility": "public", "youtube_made_for_kids": True}
            upload = states(await owner.post(API + "/publish", json=public))["unused"]
            assert upload["status"] == "failed" and upload["retryable"] and upload["retry_token"]
            assert creates(fixture) == before
            stale = states(await owner.post(API + "/publish", json=public))["unused"]
            assert stale["status"] == "failed" and creates(fixture) == before
            retry = {**public, "retry_tokens": {"unused": upload["retry_token"]}}
            fixture.fail_upload_once = True
            refused_again = states(await owner.post(API + "/publish", json=retry))["unused"]
            assert refused_again["retryable"] and refused_again["retry_token"] != upload["retry_token"]
            uploaded = sum(r["path"] == "upload-from-url" for r in fixture.requests)
            stale = states(await owner.post(API + "/publish", json=retry))["unused"]
            assert stale["status"] == "failed" and sum(r["path"] == "upload-from-url" for r in fixture.requests) == uploaded
            retry["retry_tokens"] = {"unused": refused_again["retry_token"]}
            explicit = states(await owner.post(API + "/publish", json=retry))
            assert explicit["unused"]["status"] == "submitted"
            await owner.post(API + "/publish", json=retry)
            assert creates(fixture) == before + Counter({"unused": 1})
            print("PASS 上传失败后再次确认才重试；旧 token 重放不会再发帖")
            print("PASS 新频道按明确选择提交 public 与儿童内容声明")

            fixture.accept_instagram = True
            instagram = {"task_id": VIDEO_TASK, "caption": CAPTION, "channel_ids": [REJECTED], "confirm": True,
                         "retry_tokens": {REJECTED: rows[REJECTED]["retry_token"]}}
            ig = states(await owner.post(API + "/publish", json=instagram))[REJECTED]
            assert ig["status"] == "submitted"
            ig = states(await owner.get(API + "/status", params={"task_id": VIDEO_TASK}))[REJECTED]
            assert ig["status"] == "failed" and not ig.get("retryable")
            await owner.post(API + "/publish", json=instagram)
            assert creates(fixture) == before + Counter({"unused": 1, REJECTED: 1})
            print("PASS 被明确拒绝的 Instagram 可无标题重试；平台后续 ERROR 不重发")
            print("PASS 重启后保留成功提交、明确失败和未知回执，不重复发布")
            print("PASS 核对上游作品与频道归属；只有 PUBLISHED 且有作品地址才显示已发布")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        asyncio.run(phase(Path(sys.argv[2]), resumed=sys.argv[1] == "--resume"))
    else:
        with tempfile.TemporaryDirectory(prefix="agentteam-postiz-") as directory:
            for mode in ("--submit", "--resume"):
                subprocess.run([sys.executable, str(Path(__file__).resolve()), mode, directory], check=True)
        print("Postiz 分发本地回归通过")
