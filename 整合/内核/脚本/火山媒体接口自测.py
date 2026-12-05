"""真实本机 HTTP、两套浏览器 cookie 和内核进程重启；方舟请求由 MockTransport 接收。"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ARK = "https://ark.cn-beijing.volces.com/api/v3"
IMAGE_MODEL = "ep-test-image"
VIDEO_MODEL = "ep-test-video"
IMAGE_URL = "https://media.example.invalid/result/image.png"
VIDEO_URL = "https://media.example.invalid/result/video.mp4"
TEST_KEY = "mock-provider-credential"
VIDEO_TASK = "cgt-test-video"
FAILED_TASK = "cgt-test-failed"


def provider(root: Path, request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content) if request.content else None
    url = str(request.url)
    # 保留跨重启调用记录，用来数实际发出的计费请求。凭证不写入记录。
    with (root / "requests.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"method": request.method, "url": url, "body": body,
                                 "auth_ok": request.headers.get("Authorization") == f"Bearer {TEST_KEY}"}) + "\n")
    if request.method == "POST" and url == ARK + "/images/generations":
        return httpx.Response(200, json={"data": [{"url": IMAGE_URL}]})
    if request.method == "POST" and url == ARK + "/contents/generations/tasks":
        # 让同一 request_id 的第二个请求在第一个上游调用仍在执行时到达。
        time.sleep(0.2)
        text = body["content"][0]["text"]
        if text == "断线样片":
            raise httpx.ReadTimeout("mock response lost", request=request)
        return httpx.Response(200, json={"id": FAILED_TASK if text == "失败样片" else VIDEO_TASK})
    if request.method == "GET" and url == ARK + "/contents/generations/tasks/" + FAILED_TASK:
        return httpx.Response(200, json={"id": FAILED_TASK, "status": "failed",
                                        "error": {"code": "RenderFailed", "message": "sample failed"}})
    if request.method == "GET" and url == ARK + "/contents/generations/tasks/" + VIDEO_TASK:
        state = (root / "provider-status").read_text()
        body = {"id": VIDEO_TASK, "status": state}
        if state == "succeeded":
            body["content"] = {"video_url": VIDEO_URL}
        return httpx.Response(200, json=body)
    return httpx.Response(404, json={"error": {"code": "UnexpectedRequest"}})


async def serve(root: Path, port: int) -> None:
    # 先隔离磁盘及凭证，再导入会按环境变量定位数据目录的模块。
    os.environ.update(WDA_STORAGE_ROOT=str(root / "data"), WDA_SERVER_MODE="", WDA_WEB_TOKEN="",
                      AGENTTEAM_TEST_ARK=TEST_KEY)
    from wda import media_api
    from wda.adapters.local_ws import LocalWSAdapter
    from wda.bus import MessageBus
    from wda.config import AppConfig
    from wda.overseas.volcengine import VolcengineRenderer

    config = AppConfig()
    config.web.host, config.web.port, config.web.allow_lan = "127.0.0.1", port, False
    config.volcengine.image_endpoint, config.volcengine.video_endpoint = IMAGE_MODEL, VIDEO_MODEL
    config.volcengine.api_key_env = "AGENTTEAM_TEST_ARK"
    renderer = VolcengineRenderer(image_endpoint=IMAGE_MODEL, video_endpoint=VIDEO_MODEL,
                                  api_key_env="AGENTTEAM_TEST_ARK",
                                  transport=httpx.MockTransport(lambda req: provider(root, req)))
    adapter = LocalWSAdapter(MessageBus(), config)
    with (patch.object(media_api, "_renderer", return_value=renderer),
          patch("wda.config.get_config", return_value=config)):
        await adapter.start()
        try:
            await adapter._task
        finally:
            await adapter.stop()


@asynccontextmanager
async def running_server(root: Path, port: int):
    with (root / "server.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve", str(root), str(port)],
                                   cwd=ROOT, stdout=log, stderr=log)
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as probe:
                for _ in range(200):
                    if process.poll() is not None:
                        raise RuntimeError("临时内核启动失败\n" + (root / "server.log").read_text()[-1600:])
                    try:
                        if (await probe.get("/api/status")).is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    await asyncio.sleep(.05)
                else:
                    raise RuntimeError("临时内核启动超时")
            yield
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                await asyncio.to_thread(process.wait, timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)


def records(root: Path) -> list[dict]:
    path = root / "requests.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


async def check(root: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    address = f"http://127.0.0.1:{port}"
    (root / "provider-status").write_text("running")
    checks = 0

    def expect(condition: bool, label: str) -> None:
        nonlocal checks
        assert condition, label
        checks += 1
        print("PASS", label)

    async with (httpx.AsyncClient(base_url=address, trust_env=False) as owner,
                httpx.AsyncClient(base_url=address, trust_env=False) as guest):
        async with running_server(root, port):
            for browser in (owner, guest):
                status = await browser.get("/api/media/status")
                info = status.json()
                expect(status.is_success and info["image_ready"] and info["video_ready"]
                       and TEST_KEY not in status.text, "浏览器获得媒体能力状态")
            expect(not records(root), "打开状态页没有调用方舟")
            image = {"request_id": str(uuid.uuid4()), "prompt": "静物画"}
            video = {"request_id": str(uuid.uuid4()), "prompt": "花开延时"}
            empty = await owner.post("/api/media/image", json={"request_id": str(uuid.uuid4()), "prompt": " "})
            expect(400 <= empty.status_code < 500 and not records(root), "空提示词在计费前被拒绝")
            result = await owner.post("/api/media/image", json=image)
            expect(result.is_success and result.json()["status"] == "succeeded", "图片生成成功")
            expect(result.json()["url"] == IMAGE_URL, "图片返回方舟结果地址")
            image_result = "/api/media/result?request_id=" + image["request_id"]
            image_file = await owner.get(image_result, follow_redirects=False)
            expect(image_file.is_redirect and image_file.headers["location"] == IMAGE_URL, "图片结果跳转到方舟产物")
            expect((await guest.get(image_result)).status_code in {403, 404}, "另一浏览器不能读取图片结果")
            again = await owner.post("/api/media/image", json=image)
            expect(again.is_success and again.json()["url"] == IMAGE_URL, "相同图片请求返回已有结果")
            changed = await owner.post("/api/media/image", json={**image, "prompt": "另一幅画"})
            expect(changed.status_code == 409, "复用请求号修改提示词时报告冲突")

            first = asyncio.create_task(owner.post("/api/media/video", json=video))
            for _ in range(150):
                if any(r["url"].endswith("/tasks") for r in records(root)):
                    break
                await asyncio.sleep(.01)
            replies = await asyncio.gather(first, owner.post("/api/media/video", json=video))
            expect(all(r.is_success or r.status_code == 409 for r in replies)
                   and any(r.is_success for r in replies), "并发提交同一视频请求")
            task_id = next(r.json()["task_id"] for r in replies if r.is_success and r.json().get("task_id"))
            replay = await owner.post("/api/media/video", json=video)
            expect(replay.is_success and replay.json()["task_id"] == task_id, "重复请求返回原任务号")
            poll = "/api/media/video/task"
            before = len(records(root))
            blocked = await guest.get(poll, params={"id": task_id})
            expect(blocked.status_code in {403, 404} and len(records(root)) == before, "另一浏览器不能查询视频任务")
            current = await owner.get(poll, params={"id": task_id})
            expect(current.is_success and current.json()["status"] == "running", "查询进行中的视频")
            uncertain = {"request_id": str(uuid.uuid4()), "prompt": "断线样片"}
            lost = await owner.post("/api/media/video", json=uncertain)
            expect(lost.json().get("status") == "unknown", "上游提交响应丢失时标记结果未知")
        (root / "provider-status").write_text("succeeded")
        async with running_server(root, port):
            replay = await owner.post("/api/media/video", json=video)
            expect(replay.is_success and replay.json()["task_id"] == task_id, "内核重启后复用原视频任务")
            before = len(records(root))
            lost = await owner.post("/api/media/video", json=uncertain)
            expect(lost.json().get("status") == "unknown" and len(records(root)) == before,
                   "重启后，未知提交不会再次发往方舟")
            current = await owner.get(poll, params={"id": task_id})
            expect(current.is_success and current.json()["status"] == "succeeded", "重启后恢复查询并取得成片")
            expect(current.json()["url"] == VIDEO_URL, "视频返回方舟结果地址")
            video_result = "/api/media/result?task_id=" + task_id
            video_file = await owner.get(video_result, follow_redirects=False)
            expect(video_file.is_redirect and video_file.headers["location"] == VIDEO_URL, "视频结果跳转到方舟产物")
            expect((await guest.get(video_result)).status_code in {403, 404}, "重启后另一浏览器不能读取成片")
            bad = await owner.post("/api/media/video", json={"request_id": str(uuid.uuid4()), "prompt": "失败样片"})
            failed = await owner.get(poll, params={"id": bad.json()["task_id"]})
            expect(failed.json()["status"] == "failed" and not failed.json().get("url"), "方舟终态失败不会返回视频链接")

    calls = records(root)
    images = [r for r in calls if r["url"] == ARK + "/images/generations" and r["method"] == "POST"]
    expect(len(images) == 1 and images[0]["body"]["model"] == IMAGE_MODEL
           and images[0]["body"]["prompt"] == image["prompt"] and "text" not in images[0]["body"],
           "图片请求只提交一次，Seedream 使用 model 和 prompt")
    videos = [r for r in calls if r["url"] == ARK + "/contents/generations/tasks" and r["method"] == "POST"]
    expect(len(videos) == 3 and all(r["body"]["model"] == VIDEO_MODEL for r in videos)
           and [r["body"]["content"] for r in videos] == [[{"type": "text", "text": prompt}]
                                                           for prompt in (video["prompt"], "断线样片", "失败样片")],
           "每个视频只提交一次，Seedance 使用文本 content 数组")
    polls = [r for r in calls if r["method"] == "GET"]
    expect({r["url"] for r in polls} == {ARK + "/contents/generations/tasks/" + id_ for id_ in (VIDEO_TASK, FAILED_TASK)}
           and all(r["body"] is None for r in polls), "按方舟任务号发出无请求体的 GET")
    expect(all(r["auth_ok"] for r in calls), "所有方舟请求都使用 Bearer 鉴权")
    print(f"火山媒体接口自测通过 {checks} 项")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        asyncio.run(serve(Path(sys.argv[2]), int(sys.argv[3])))
    else:
        with tempfile.TemporaryDirectory(prefix="agentteam-media-") as directory:
            asyncio.run(check(Path(directory)))
