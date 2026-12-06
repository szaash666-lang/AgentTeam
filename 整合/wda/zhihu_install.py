"""安装官方 zhihu-cli。

为什么不在仓库里放二进制
------------------------
Windows 版解压后 7.79MB，且是平台相关的单文件。放进仓库会让克隆体积
从 40MB 涨到 49MB，其它平台还拿到一个跑不了的文件。所以改成「配置环境时
从官方 manifest 下载」：仓库里只有这个下载器。

信任边界
--------
- 只走 HTTPS，明文 HTTP 直接拒绝
- 版本、体积、SHA-256 全部取自同一份 HTTPS manifest，下载后逐项核对
- 任何一步不符就停下并删掉临时文件，不装半个东西
- 失败原因原样带回给调用方，不静默降级

装到哪
------
``工具/zhihu-cli-home/versions/<版本>/zhihu-cli(.exe)``，并复制一份到
``工具/zhihu-cli-home/current/``。这个布局与官方 setup 脚本一致，
``wda/zhihu_cli.locate()`` 已经按它查找。``工具/`` 在 .gitignore 内。
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .config import ROOT

MANIFEST_URL = "https://developer-cdn.zhihu.com/zhihu-cli/releases/stable/manifest.json"

#: 与 zhihu_cli 共用同一套目录约定
CLI_HOME = ROOT / "工具" / "zhihu-cli-home"

#: 下载上限，防止 manifest 被改成指向巨大文件
MAX_BYTES = 80 * 1024 * 1024
_TIMEOUT = 60


def _binary_name() -> str:
    return "zhihu-cli.exe" if os.name == "nt" else "zhihu-cli"


def platform_key() -> str:
    """把当前机器映射成 manifest 里的平台键。"""
    machine = platform.machine().lower()
    arm = machine in {"arm64", "aarch64"}
    if sys.platform.startswith("win"):
        return "windows-amd64" if not arm else ""
    if sys.platform == "darwin":
        return "darwin-arm64" if arm else "darwin-amd64"
    if sys.platform.startswith("linux"):
        return "linux-arm64" if arm else "linux-amd64"
    return ""


def _get_json(url: str) -> tuple[dict | None, str]:
    """取一份 JSON。只接受 HTTPS。"""
    from urllib.parse import urlsplit

    if urlsplit(url).scheme != "https":
        return None, "下载地址必须是 HTTPS"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "AgentTeam/zhihu-install"})
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None, "manifest 体积异常"
        data = json.loads(raw.decode("utf-8", "replace"))
        if not isinstance(data, dict):
            return None, "manifest 格式不正确"
        return data, ""
    except urllib.error.HTTPError as exc:
        return None, f"拉取 manifest 失败（HTTP {exc.code}）"
    except urllib.error.URLError as exc:
        return None, f"连不上知乎下载站：{exc.reason}"
    except (TimeoutError, OSError) as exc:
        return None, f"网络错误：{exc}"
    except ValueError:
        return None, "manifest 不是合法 JSON"


def latest() -> tuple[dict | None, str]:
    """读官方 manifest，返回当前平台的 artifact（含 version）。"""
    key = platform_key()
    if not key:
        return None, f"当前平台（{sys.platform}/{platform.machine()}）没有官方构建"

    data, error = _get_json(MANIFEST_URL)
    if data is None:
        return None, error

    cli = data.get("cli")
    if not isinstance(cli, dict):
        return None, "manifest 缺少 cli 段"
    version = str(cli.get("latest_version") or "").strip()
    artifacts = cli.get("artifacts")
    if not version or not isinstance(artifacts, dict):
        return None, "manifest 缺少版本或构建列表"
    artifact = artifacts.get(key)
    if not isinstance(artifact, dict):
        return None, f"manifest 里没有 {key} 的构建"

    url = str(artifact.get("url") or "").strip()
    sha = str(artifact.get("sha256") or "").strip().lower()
    size = int(artifact.get("size") or 0)
    if not url or not sha:
        return None, "manifest 构建条目缺少地址或校验值"
    return {"version": version, "url": url, "sha256": sha, "size": size, "platform": key}, ""


def _download(url: str, dest: Path, *, expect_size: int, expect_sha: str) -> str:
    """下载到 dest，校验体积与 SHA-256。成功返回空串，失败返回原因。"""
    from urllib.parse import urlsplit

    if urlsplit(url).scheme != "https":
        return "下载地址必须是 HTTPS"

    digest = hashlib.sha256()
    total = 0
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "AgentTeam/zhihu-install"})
        with urllib.request.urlopen(request, timeout=_TIMEOUT) as response, dest.open("wb") as fh:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    return "下载体积超过上限，已中止"
                digest.update(chunk)
                fh.write(chunk)
    except urllib.error.HTTPError as exc:
        return f"下载失败（HTTP {exc.code}）"
    except urllib.error.URLError as exc:
        return f"连不上下载地址：{exc.reason}"
    except (TimeoutError, OSError) as exc:
        return f"下载中断：{exc}"

    if expect_size and total != expect_size:
        return f"体积不符：期望 {expect_size} 字节，实际 {total} 字节"
    actual = digest.hexdigest()
    if actual != expect_sha:
        return f"SHA-256 不符：期望 {expect_sha[:12]}…，实际 {actual[:12]}…"
    return ""


def _extract_binary(archive: Path, workdir: Path) -> tuple[Path | None, str]:
    """从 zip / tar.gz 里找出可执行文件。"""
    name = _binary_name()
    target = workdir / "bin"
    target.mkdir(parents=True, exist_ok=True)

    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zf:
                for member in zf.namelist():
                    if Path(member).name != name:
                        continue
                    data = zf.read(member)
                    out = target / name
                    out.write_bytes(data)
                    return out, ""
        elif tarfile.is_tarfile(archive):
            with tarfile.open(archive) as tf:
                for member in tf.getmembers():
                    if not member.isfile() or Path(member.name).name != name:
                        continue
                    extracted = tf.extractfile(member)
                    if extracted is None:
                        continue
                    out = target / name
                    out.write_bytes(extracted.read())
                    return out, ""
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
        return None, f"解压失败：{exc}"
    return None, f"压缩包里没有 {name}"


def installed_version() -> str:
    """已装版本号；没装返回空串。"""
    versions = CLI_HOME / "versions"
    if not versions.is_dir():
        return ""
    candidates = [p.name for p in versions.iterdir() if (p / _binary_name()).is_file()]
    return sorted(candidates)[-1] if candidates else ""


def install(version: str = "") -> tuple[bool, str]:
    """下载并安装。已装同一版本时直接返回，不重复下载。"""
    current = installed_version()
    if current and (not version or version == current):
        return True, f"已安装 {current}"

    artifact, error = latest()
    if artifact is None:
        return False, error
    if version and version != artifact["version"]:
        # manifest 只指向 latest；要装历史版本得自己拼地址，这里不做。
        return False, f"manifest 当前版本是 {artifact['version']}，不是 {version}"

    workdir = Path(tempfile.mkdtemp(prefix="zhihu-cli-"))
    archive = workdir / "archive"
    try:
        problem = _download(
            artifact["url"], archive,
            expect_size=artifact["size"], expect_sha=artifact["sha256"],
        )
        if problem:
            return False, problem

        binary, problem = _extract_binary(archive, workdir)
        if binary is None:
            return False, problem

        target_dir = CLI_HOME / "versions" / artifact["version"]
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / _binary_name()
        shutil.copy2(binary, target)
        if os.name != "nt":
            target.chmod(0o755)

        current_dir = CLI_HOME / "current"
        current_dir.mkdir(parents=True, exist_ok=True)
        current_copy = current_dir / _binary_name()
        shutil.copy2(binary, current_copy)
        if os.name != "nt":
            current_copy.chmod(0o755)

        return True, f"已安装 {artifact['version']}（{artifact['platform']}）"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def ensure() -> tuple[bool, str]:
    """确保可用。已装就不动网络。"""
    current = installed_version()
    if current:
        return True, f"已安装 {current}"
    return install()


if __name__ == "__main__":
    ok, message = ensure()
    print(message)
    raise SystemExit(0 if ok else 1)
