"""GitHub 在线检查更新与快速拉取更新单元测试。"""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest import mock
import urllib.error
import zipfile

import pytest

from korabli_minimap.updater import (
    ReleaseAsset,
    UpdateCancelledError,
    check_for_updates,
    download_release_asset,
    is_newer_version,
    parse_version_tuple,
    prepare_portable_update_script,
    select_best_asset,
    validate_downloaded_package,
)


def test_version_parsing_and_comparison() -> None:
    assert parse_version_tuple("v0.2.1") == (0, 2, 1)
    assert parse_version_tuple("0.2.0") == (0, 2, 0)
    assert parse_version_tuple("v1.0") == (1, 0)

    assert is_newer_version("v0.2.1", "0.2.0") is True
    assert is_newer_version("0.3.0", "0.2.1") is True
    assert is_newer_version("v0.2.1", "0.2.1") is False
    assert is_newer_version("0.2.0", "0.2.1") is False


def test_select_best_asset_by_runtime_mode() -> None:
    assets = [
        ReleaseAsset("WoWs-Mini-Relpay-Ru-v0.2.2-win64.7z", "https://example.com/a.7z", 50_000_000),
        ReleaseAsset("WoWs-Mini-Relpay-Ru-v0.2.2-win64.zip", "https://example.com/a.zip", 76_000_000),
        ReleaseAsset("WoWs-Mini-Relpay-Ru-v0.2.2-Setup-win64.exe", "https://example.com/setup.exe", 52_000_000),
    ]
    # 便携版优先拉取 ZIP 做原地无损覆盖
    a_port, m_port = select_best_asset(assets, compiled=True, installed=False)
    assert m_port == "portable" and a_port is not None and a_port.name.endswith(".zip")

    # 安装版优先拉取 Setup.exe 做静默原地升级
    a_inst, m_inst = select_best_asset(assets, compiled=True, installed=True)
    assert m_inst == "installer" and a_inst is not None and a_inst.name.endswith(".exe")

    # 开发源码模式仅提示手动查看发布页
    _a_dev, m_dev = select_best_asset(assets, compiled=False, installed=False)
    assert m_dev == "manual"


def test_check_for_updates_api_and_403_redirect_fallback() -> None:
    payload = {
        "tag_name": "v0.2.5",
        "name": "v0.2.5",
        "html_url": "https://github.com/starmiaoa/WoWs-Mini-Relpay-Ru/releases/tag/v0.2.5",
        "body": "- Fast update support",
        "published_at": "2026-11-28T00:00:00Z",
        "assets": [
            {
                "name": "WoWs-Mini-Relpay-Ru-win64.zip",
                "browser_download_url": "https://example.com/app.zip",
                "size": 12345,
            }
        ],
    }

    class _FakeResp:
        def __init__(self, data: bytes, url: str = "") -> None:
            self._buf = io.BytesIO(data)
            self._url = url

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def geturl(self) -> str:
            return self._url

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    with mock.patch("urllib.request.urlopen", return_value=_FakeResp(json.dumps(payload).encode("utf-8"))):
        info = check_for_updates(current_version="0.2.1", compiled=True, installed=False)
    assert info.has_update is True
    assert info.latest_version == "0.2.5"
    assert info.update_mode == "portable"
    assert info.selected_asset is not None and info.selected_asset.name.endswith(".zip")

    # 模拟 403 API 匿名限流，验证自动回退 releases/latest 跳转解析
    http_403 = urllib.error.HTTPError("https://api.github.com/...", 403, "rate limit", hdrs=None, fp=None)  # type: ignore[arg-type]
    redirect_resp = _FakeResp(b"", url="https://github.com/starmiaoa/WoWs-Mini-Relpay-Ru/releases/tag/v0.2.6")
    with mock.patch("urllib.request.urlopen", side_effect=[http_403, redirect_resp]):
        info2 = check_for_updates(current_version="0.2.1", compiled=True, installed=True)
    assert info2.has_update is True
    assert info2.latest_version == "0.2.6"
    assert info2.update_mode == "installer"
    assert info2.selected_asset is not None and info2.selected_asset.name == "WoWs-Mini-Relpay-Ru-v0.2.6-Setup-win64.exe"


def test_download_validate_and_portable_unicode_script(tmp_path: Path) -> None:
    # 构造一个含 WoWs-Mini-Relpay-Ru.exe 的测试 ZIP
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as zf:
        zf.writestr("WoWs-Mini-Relpay-Ru/WoWs-Mini-Relpay-Ru.exe", b"MZ" + b"\x00" * 64)
        zf.writestr("WoWs-Mini-Relpay-Ru/README.ZH-CN.txt", "hello")
    raw_zip = zip_buf.getvalue()

    class _StreamResp:
        headers = {"Content-Length": str(len(raw_zip))}

        def __init__(self) -> None:
            self._bio = io.BytesIO(raw_zip)

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def __enter__(self) -> "_StreamResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    asset = ReleaseAsset("WoWs-Mini-Relpay-Ru-win64.zip", "https://example.com/a.zip", len(raw_zip))
    prog: list[tuple[int, int]] = []
    with mock.patch("urllib.request.urlopen", return_value=_StreamResp()):
        out = download_release_asset(asset, dest_dir=tmp_path / "dl", progress_callback=lambda d, t: prog.append((d, t)))
    assert out.is_file() and prog and prog[-1] == (len(raw_zip), len(raw_zip))
    validate_downloaded_package(out, "portable")

    # 校验中文路径便携更新脚本生成（保留 data/ 与 output/）
    app_dir = tmp_path / "中文目录" / "WoWs-Mini-Relpay-Ru"
    app_dir.mkdir(parents=True)
    ps1 = prepare_portable_update_script(out, app_dir=app_dir, parent_pid=99999)
    assert ps1.is_file()
    txt = ps1.read_text(encoding="utf-8-sig")
    assert "中文目录" in txt
    assert "'data', 'output'" in txt

    # 校验取消下载会清理临时文件并抛出 UpdateCancelledError
    with mock.patch("urllib.request.urlopen", return_value=_StreamResp()):
        with pytest.raises(UpdateCancelledError):
            download_release_asset(asset, dest_dir=tmp_path / "dl_cancel", cancel_check=lambda: True)
    assert not (tmp_path / "dl_cancel" / f"{asset.name}.part").exists()


def test_cn_mirrors_auto_speedtest_failover_and_check_fallback(tmp_path: Path) -> None:
    """验证国内加速镜像 URL 重写、自动并行测速优选、下载故障自动切换与无直连更新检查兜底。"""
    from korabli_minimap.updater import (
        DOWNLOAD_SOURCES,
        MirrorSpeedResult,
        build_mirrored_url,
        get_download_source,
        probe_download_sources,
    )

    gh_url = "https://github.com/starmiaoa/WoWs-Mini-Relpay-Ru/releases/download/v0.2.5/WoWs-Mini-Relpay-Ru-v0.2.5-Setup-win64.exe"
    assert build_mirrored_url(gh_url, "direct") == gh_url
    assert build_mirrored_url(gh_url, "edgeone") == f"https://edgeone.gh-proxy.org/{gh_url}"
    assert build_mirrored_url(gh_url, "ghfast") == f"https://ghfast.top/{gh_url}"
    # 不重复拼接前缀，且不修改非 GitHub 链接
    assert build_mirrored_url(f"https://ghfast.top/{gh_url}", "ghfast") == f"https://ghfast.top/{gh_url}"
    assert build_mirrored_url("https://example.com/a.exe", "edgeone") == "https://example.com/a.exe"

    # 1. probe_download_sources: 拒绝 HTML 劫持页，仅认可有效 MZ 二进制响应
    class _ProbeResp:
        def __init__(self, data: bytes, content_type: str = "application/octet-stream") -> None:
            self._data = data
            self.headers = {"Content-Type": content_type}

        def read(self, n: int = -1) -> bytes:
            return self._data[:n] if n >= 0 else self._data

        def __enter__(self) -> "_ProbeResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_probe_open(req, timeout=5.0):
        u = req.full_url
        if "edgeone.gh-proxy.org" in u:
            return _ProbeResp(b"<html>blocked</html>", "text/html")
        if "ghfast.top" in u:
            return _ProbeResp(b"MZ" + b"\x00" * 1024)
        raise urllib.error.URLError("timeout")

    with mock.patch("urllib.request.urlopen", side_effect=_fake_probe_open):
        res = probe_download_sources(gh_url, sources=DOWNLOAD_SOURCES[:4])
    ok_ids = [r.source.id for r in res if r.ok]
    assert ok_ids == ["ghfast"]

    # 2. auto 模式自动测速选 fastest，若第 1 源下载中途报错则自动故障切换到第 2 源
    fake_exe = b"MZ" + b"\x90" * 2048
    asset = ReleaseAsset("WoWs-Mini-Relpay-Ru-v0.2.5-Setup-win64.exe", gh_url, len(fake_exe))
    fake_ranked = [
        MirrorSpeedResult(get_download_source("edgeone"), True, 80, 120, 5000.0),
        MirrorSpeedResult(get_download_source("ghfast"), True, 110, 180, 4200.0),
    ]
    seen_events: list[tuple[str, str]] = []

    class _GoodExeResp:
        headers = {"Content-Length": str(len(fake_exe)), "Content-Type": "application/octet-stream"}

        def __init__(self) -> None:
            self._bio = io.BytesIO(fake_exe)

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def __enter__(self) -> "_GoodExeResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fail_first_then_succeed(req, timeout=30.0):
        if "edgeone.gh-proxy.org" in req.full_url:
            raise urllib.error.URLError("edgeone dropped")
        return _GoodExeResp()

    with (
        mock.patch("korabli_minimap.updater.probe_download_sources", return_value=fake_ranked),
        mock.patch("urllib.request.urlopen", side_effect=_fail_first_then_succeed),
    ):
        dl_path = download_release_asset(
            asset,
            dest_dir=tmp_path / "dl_auto",
            mirror_id="auto",
            status_callback=lambda evt, sid, _ms, _spd: seen_events.append((evt, sid)),
        )
    assert dl_path.is_file() and dl_path.read_bytes() == fake_exe
    assert seen_events == [("probing", "auto"), ("selected", "edgeone"), ("fallback", "ghfast")]

    # 3. 直连 GitHub API 失败时，check_for_updates 自动通过国内镜像 raw pyproject.toml 查出最新版本
    raw_toml = b'[project]\nname = "wows-mini-relpay-ru"\nversion = "0.2.9"\n'

    def _fake_check_open(req, timeout=12.0):
        u = req.full_url
        if "api.github.com" in u:
            raise urllib.error.URLError("connection reset")
        if "ghfast.top" in u and "pyproject.toml" in u:
            return _ProbeResp(raw_toml, "text/plain")
        raise urllib.error.URLError("blocked")

    with mock.patch("urllib.request.urlopen", side_effect=_fake_check_open):
        upd = check_for_updates(current_version="0.2.4", compiled=True, installed=True, mirror_id="auto")
    assert upd.has_update is True
    assert upd.latest_version == "0.2.9"
    assert upd.selected_asset is not None
    assert upd.selected_asset.name == "WoWs-Mini-Relpay-Ru-v0.2.9-Setup-win64.exe"

