"""澪刻 LocalizedKorabli 在线汉化包下载、正式服/PT 自动匹配与 GUI 弹窗触发矩阵测试。"""

from __future__ import annotations

import json
from pathlib import Path
import struct
from typing import Any
import zipfile

from PySide6.QtWidgets import QApplication
import pytest

from korabli_minimap.extractor.client_locator import KorabliClientInfo
from korabli_minimap.extractor.localization import client_has_local_zh_mod, load_localization
from korabli_minimap.extractor.online_l10n import (
    apply_online_l10n_to_store,
    apply_online_l10n_to_synced_versions,
    detect_replay_channel,
    download_online_l10n_packs,
    get_online_l10n_mo_path,
    has_online_l10n,
    load_online_l10n_bundle,
    parse_version_info_text,
)
from korabli_minimap.extractor.store import VersionDataStore


def _build_mo_bytes(catalog: dict[str, str]) -> bytes:
    """构造标准小端 GNU gettext .mo 二进制文件（含 UTF-8 charset 头部），用于离线单测。"""
    entries: dict[bytes, bytes] = {b"": b"Content-Type: text/plain; charset=UTF-8\n"}
    for k, v in catalog.items():
        entries[k.encode("utf-8")] = v.encode("utf-8")
    keys = sorted(entries.keys())
    n = len(keys)
    key_start = 28 + n * 16
    ids_blob = bytearray()
    strs_blob = bytearray()
    key_offsets: list[tuple[int, int]] = []
    val_offsets: list[tuple[int, int]] = []
    for k in keys:
        v = entries[k]
        key_offsets.append((len(k), len(ids_blob)))
        ids_blob.extend(k + b"\x00")
        val_offsets.append((len(v), len(strs_blob)))
        strs_blob.extend(v + b"\x00")

    val_start = key_start + len(ids_blob)
    header = struct.pack("<Iiiiiii", 0x950412DE, 0, n, 28, 28 + n * 8, 0, 0)
    k_table = b"".join(struct.pack("<ii", ln, key_start + off) for ln, off in key_offsets)
    v_table = b"".join(struct.pack("<ii", ln, val_start + off) for ln, off in val_offsets)
    return header + k_table + v_table + bytes(ids_blob) + bytes(strs_blob)


def _make_fake_client(
    root: Path,
    *,
    build: str,
    full_version: str,
    short_version: str,
    game_id: str,
    with_zh_mod: bool,
) -> KorabliClientInfo:
    bin_dir = root / "bin" / build
    idx_dir = bin_dir / "idx"
    pkg_dir = root / "res_packages"
    res_dir = bin_dir / "res"
    mods_dir = bin_dir / "mods"
    res_mods_dir = bin_dir / "res_mods"
    lk_mods_dir = bin_dir / "lk_mods"
    for d in (idx_dir, pkg_dir, res_dir / "texts" / "ru" / "LC_MESSAGES", mods_dir, res_mods_dir, lk_mods_dir):
        d.mkdir(parents=True, exist_ok=True)
    (root / "game_info.xml").write_text(
        f"""<?xml version="1.0" encoding="utf-8"?>
<protocol version="1.0" wgc_publisher_id="lesta">
  <game publisher="lesta">
    <id>{game_id}</id>
    <part_versions><version name="client" installed="{full_version}"/></part_versions>
  </game>
</protocol>""",
        encoding="utf-8",
    )
    ru_mo = _build_mo_bytes(
        {
            "IDS_PFSC211": "La Rochelle",
            "IDS_PJSC539": "Hijiri",
            "IDS_SPACES/R01_MILITARY_NAVIGATION": "Военная навигация",
        }
    )
    (res_dir / "texts" / "ru" / "LC_MESSAGES" / "global.mo").write_bytes(ru_mo)

    if with_zh_mod:
        zh_mo = _build_mo_bytes(
            {
                "IDS_PFSC211": "本地拉罗谢尔",
                "IDS_SPACES/47_SLEEPING_GIANT": "本地沉睡的渤海湾",
            }
        )
        with zipfile.ZipFile(mods_dir / "aa_lk_i18n_pack.mkmod", "w") as zf:
            zf.writestr("texts/ru/LC_MESSAGES/global.mo", zh_mo)

    return KorabliClientInfo(
        game_dir=root,
        full_version=full_version,
        short_version=short_version,
        build=build,
        publisher="lesta",
        game_id=game_id,
        bin_dir=bin_dir,
        idx_dir=idx_dir,
        pkg_dir=pkg_dir,
        res_dir=res_dir,
        mods_dir=mods_dir,
        res_mods_dir=res_mods_dir,
        lk_mods_dir=lk_mods_dir,
    )


def test_parse_version_info_and_download_both_channels_with_failover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert parse_version_info_text("8875232.0\n27.1\n") == ("8875232", "27.1")
    assert parse_version_info_text("8873943.0\n26.12") == ("8873943", "26.12")

    live_mo = _build_mo_bytes(
        {
            "IDS_PFSC211": "拉罗谢尔",
            "IDS_SPACES/47_SLEEPING_GIANT": "沉睡的渤海湾",
        }
    )
    pt_mo = _build_mo_bytes(
        {
            "IDS_PFSC211": "拉罗谢尔",
            "IDS_PJSC539": "圣",
            "IDS_SPACES/R01_MILITARY_NAVIGATION": "军事导航",
        }
    )

    import korabli_minimap.updater as updater_mod
    from korabli_minimap.updater import MirrorSpeedResult, get_download_source

    monkeypatch.setattr(
        updater_mod,
        "probe_download_sources",
        lambda *_args, **_kwargs: [
            MirrorSpeedResult(get_download_source("edgeone"), True, 120, 180, 1200.0),
            MirrorSpeedResult(get_download_source("hk"), True, 160, 220, 900.0),
        ],
    )

    class _FakeResp:
        def __init__(self, body: bytes, content_type: str = "application/octet-stream") -> None:
            self._body = body
            self._pos = 0
            self.headers = {"Content-Length": str(len(body)), "Content-Type": content_type}

        def read(self, n: int = -1) -> bytes:
            if n < 0:
                out = self._body[self._pos :]
                self._pos = len(self._body)
                return out
            out = self._body[self._pos : self._pos + n]
            self._pos += len(out)
            return out

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

    requested_urls: list[str] = []

    def _fake_urlopen(req: Any, timeout: float = 10.0) -> _FakeResp:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        requested_urls.append(url)
        # 模拟首个镜像 edgeone 异常，自动故障转移到 hk 镜像
        if "edgeone.gh-proxy.org" in url:
            raise OSError("simulated edgeone failure")
        if "PublicTest" in url and url.endswith("global.mo"):
            return _FakeResp(pt_mo)
        if "PublicTest" in url and url.endswith("version.info"):
            return _FakeResp(b"8875232.0\n27.1\n", "text/plain")
        if url.endswith("global.mo"):
            return _FakeResp(live_mo)
        if url.endswith("version.info"):
            return _FakeResp(b"8873943.0\n26.12\n", "text/plain")
        raise RuntimeError(f"unexpected url: {url}")

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)

    events: list[tuple[str, str, str]] = []
    res = download_online_l10n_packs(
        tmp_path,
        mirror_id="auto",
        status_callback=lambda evt, ch, sid, _ms, _kbps: events.append((evt, ch, sid)),
    )
    assert res.live_ok is True
    assert res.pt_ok is True
    assert res.mirror_used == "hk"
    assert res.live_status is not None and res.live_status.build == "8873943" and res.live_status.short_version == "26.12"
    assert res.pt_status is not None and res.pt_status.build == "8875232" and res.pt_status.short_version == "27.1"
    assert has_online_l10n(tmp_path, "live") is True
    assert has_online_l10n(tmp_path, "pt") is True
    assert any(evt == "fallback" and sid == "hk" for evt, _ch, sid in events)

    # 自动通道识别：PT 选 pt，正式服选 live，未知版本默认选 live
    assert detect_replay_channel(meta={"clientVersionFromExe": "27,1,0,8875232"}, data_dir=tmp_path) == "pt"
    assert detect_replay_channel(meta={"clientVersionFromExe": "26,12,0,8873943"}, data_dir=tmp_path) == "live"
    assert detect_replay_channel(meta={"clientVersionFromExe": "26,9,0,8800000"}, data_dir=tmp_path) == "live"
    assert detect_replay_channel(meta={}, data_dir=tmp_path) == "live"
    assert detect_replay_channel(replay_path=Path(r"D:\Games\Korabli_PT\replays\foo.korablireplay"), meta={}, data_dir=tmp_path) == "pt"

    # PT 缺失时加载 PT bundle 会安全回退到正式服
    get_online_l10n_mo_path(tmp_path, "pt").unlink()
    assert has_online_l10n(tmp_path, "pt") is False
    fb_bundle = load_online_l10n_bundle(tmp_path, preferred_channel="pt", allow_live_fallback=True)
    assert fb_bundle is not None
    assert fb_bundle.ship_name_zh("PFSC211") == "拉罗谢尔"


def test_online_l10n_sync_and_store_overlay_preserve_own_mod_and_ru_fields(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    live_root = tmp_path / "Korabli"
    pt_root = tmp_path / "Korabli_PT"

    live_cli = _make_fake_client(
        live_root,
        build="8873943",
        full_version="26.12.0.0.8873943",
        short_version="26.12.0",
        game_id="MK.RU.PRODUCTION",
        with_zh_mod=True,
    )
    pt_cli = _make_fake_client(
        pt_root,
        build="8875232",
        full_version="27.1.0.0.8875232",
        short_version="27.1.0",
        game_id="MK.RPT.PRODUCTION",
        with_zh_mod=False,
    )
    assert client_has_local_zh_mod(live_cli) is True
    assert client_has_local_zh_mod(pt_cli) is False

    # 写入在线汉化包缓存（正式服 + PT）
    live_mo_path = get_online_l10n_mo_path(data_dir, "live")
    pt_mo_path = get_online_l10n_mo_path(data_dir, "pt")
    live_mo_path.parent.mkdir(parents=True, exist_ok=True)
    pt_mo_path.parent.mkdir(parents=True, exist_ok=True)
    live_mo_path.write_bytes(_build_mo_bytes({"IDS_PFSC211": "在线正式服拉罗谢尔"}))
    pt_mo_path.write_bytes(
        _build_mo_bytes(
            {
                "IDS_PJSC539": "圣",
                "IDS_SPACES/R01_MILITARY_NAVIGATION": "军事导航",
            }
        )
    )

    # load_localization: 正式服优先本地 mod；无 mod 的 PT 优先在线 PT 汉化包
    loc_live = load_localization(live_cli, data_dir=data_dir)
    assert loc_live.ship_name_zh("PFSC211") == "本地拉罗谢尔"
    loc_pt = load_localization(pt_cli, data_dir=data_dir)
    assert loc_pt.ship_name_zh("PJSC539") == "圣"
    assert any(s.kind == "online_l10n" and "pt/global.mo" in s.inner_path for s in loc_pt.sources)

    # 模拟已同步缓存：26.12.0 带本地 mod（不得被覆盖），27.1.0 无本地 mod（应自动升级为在线 PT 汉化）
    v_live = data_dir / "versions" / "26.12.0"
    v_pt = data_dir / "versions" / "27.1.0"
    v_live.mkdir(parents=True, exist_ok=True)
    v_pt.mkdir(parents=True, exist_ok=True)
    (v_live / "manifest.json").write_text(
        json.dumps(
            {
                "version": "26.12.0",
                "game_id": "MK.RU.PRODUCTION",
                "game_dir": str(live_root),
                "i18n_sources": [
                    {"kind": "mkmod", "path": str(live_cli.mods_dir / "aa_lk_i18n_pack.mkmod")},
                ],
            }
        ),
        encoding="utf-8",
    )
    (v_live / "ships.json").write_text(
        json.dumps({"1": {"index": "PFSC211", "zh_name": "本地拉罗谢尔", "ru_name": "La Rochelle", "internal_name": "PFSC211_La_Rochelle"}}),
        encoding="utf-8",
    )
    (v_pt / "manifest.json").write_text(
        json.dumps(
            {
                "version": "27.1.0",
                "game_id": "MK.RPT.PRODUCTION",
                "game_dir": str(pt_root),
                "i18n_sources": [{"kind": "builtin", "path": str(pt_cli.res_dir / "global.mo")}],
            }
        ),
        encoding="utf-8",
    )
    (v_pt / "ships.json").write_text(
        json.dumps({"2": {"index": "PJSC539", "zh_name": "Hijiri", "ru_name": "Hijiri", "internal_name": "PJSC539_Hijiri"}}),
        encoding="utf-8",
    )
    (v_pt / "localization.json").write_text(
        json.dumps({"maps_zh": {"R01_MILITARY_NAVIGATION": "Военная навигация"}, "maps_ru": {"R01_MILITARY_NAVIGATION": "Военная навигация"}}),
        encoding="utf-8",
    )

    updated = apply_online_l10n_to_synced_versions(data_dir)
    assert updated == ["27.1.0"]
    # 正式服本地 mod 完好保留
    live_ships = json.loads((v_live / "ships.json").read_text(encoding="utf-8"))
    assert live_ships["1"]["zh_name"] == "本地拉罗谢尔"
    # PT 缓存自动更新中文船名与地图名，且俄语字段不被污染
    pt_ships = json.loads((v_pt / "ships.json").read_text(encoding="utf-8"))
    assert pt_ships["2"]["zh_name"] == "圣"
    assert pt_ships["2"]["ru_name"] == "Hijiri"
    pt_loc = json.loads((v_pt / "localization.json").read_text(encoding="utf-8"))
    assert pt_loc["maps_zh"]["R01_MILITARY_NAVIGATION"] == "军事导航"
    assert pt_loc["maps_ru"]["R01_MILITARY_NAVIGATION"] == "Военная навигация"

    # 内存叠加测试：仅更新 zh 字段，保留 ru/en
    store = VersionDataStore(
        version="27.1.0",
        root_dir=v_pt,
        manifest={"version": "27.1.0", "game_id": "MK.RPT.PRODUCTION", "game_dir": str(pt_root), "i18n_sources": []},
        ships={"2": {"index": "PJSC539", "zh_name": "Hijiri", "ru_name": "Hijiri", "internal_name": "PJSC539_Hijiri"}},
        projectiles={},
        consumables={},
        localization={"maps_zh": {}, "maps_ru": {"R01_MILITARY_NAVIGATION": "Военная навигация"}},
    )
    assert apply_online_l10n_to_store(store, data_dir=data_dir, channel="pt") is True
    assert store.get_ship_name(2, lang="zh_CN") == "圣"
    assert store.get_ship_name(2, lang="ru") == "Hijiri"
    assert store.get_map_name("r01_military_navigation", lang="zh_CN") == "军事导航"
    assert store.get_map_name("r01_military_navigation", lang="ru") == "Военная навигация"


def test_gui_prompt_trigger_matrix_startup_pt_switch_and_never_on_upload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None

    from korabli_minimap.extractor.client_locator import DiscoveredClient
    import korabli_minimap.gui as gui_mod

    live_root = tmp_path / "Korabli"
    pt_root = tmp_path / "Korabli_PT"
    _make_fake_client(
        live_root,
        build="8873943",
        full_version="26.12.0.0.8873943",
        short_version="26.12.0",
        game_id="MK.RU.PRODUCTION",
        with_zh_mod=True,
    )
    _make_fake_client(
        pt_root,
        build="8875232",
        full_version="27.1.0.0.8875232",
        short_version="27.1.0",
        game_id="MK.RPT.PRODUCTION",
        with_zh_mod=False,
    )

    fake_clients = [
        DiscoveredClient(live_root, "live", "正式服", "26.12.0", "26.12.0.0.8873943", "8873943", "MK.RU.PRODUCTION", "test"),
        DiscoveredClient(pt_root, "pt", "PT测试服", "27.1.0", "27.1.0.0.8875232", "8875232", "MK.RPT.PRODUCTION", "test"),
    ]

    # 1. 中文 + 无游戏目录 -> 启动应弹 no_dir 且同时下载 live+pt；英文/俄语 -> 不弹
    data_empty = tmp_path / "data_empty"
    monkeypatch.setattr(gui_mod, "discover_korabli_clients", lambda **_kw: [])
    w_zh_nodir = gui_mod.MainWindow(data_dir=data_empty, enable_auto_sync=False, lang_override="zh_CN", enable_l10n_prompt=False)
    assert w_zh_nodir._evaluate_online_l10n_prompt_reason(None, is_startup=True) == ("no_dir", "__no_dir__", ("live", "pt"))
    w_zh_nodir.close()

    w_en_nodir = gui_mod.MainWindow(data_dir=data_empty, enable_auto_sync=False, lang_override="en", enable_l10n_prompt=False)
    assert w_en_nodir._evaluate_online_l10n_prompt_reason(None, is_startup=True) is None
    w_en_nodir.close()

    # 2. 中文 + 正式服已装本地汉化 mod + PT 未装汉化：
    #    - 启动（选中正式服）：不弹
    #    - 拖入/上传 PT 回放文件：绝不弹
    #    - 切换到 PT 目录：只在切换时弹 pt_only，且仅下载 ("pt",) 不重复下载正式服
    data_dual = tmp_path / "data_dual"
    monkeypatch.setattr(gui_mod, "discover_korabli_clients", lambda **_kw: fake_clients)
    prompted_calls: list[tuple[str, str, tuple[str, ...]]] = []

    w_dual = gui_mod.MainWindow(data_dir=data_dual, enable_auto_sync=False, lang_override="zh_CN", enable_l10n_prompt=True)
    monkeypatch.setattr(
        w_dual,
        "_prompt_online_l10n",
        lambda *, reason, prompt_key="", channels=("live", "pt"), show_dont_ask=True: (
            prompted_calls.append((reason, prompt_key, tuple(channels))) or False
        ),
    )

    # 启动检查：当前是已汉化的正式服 -> 不弹窗
    w_dual._check_online_l10n_on_startup()
    assert prompted_calls == []

    # 上传/拖入 PT 回放文件 -> 绝不弹窗
    fake_pt_replay = tmp_path / "20261212_220736_PJSC539-Hijiri_r01_military_navigation.korablireplay"
    fake_pt_replay.write_bytes(b"\x12\x32\x34\x11")
    w_dual._add_external_paths([fake_pt_replay])
    app.processEvents()
    assert prompted_calls == []

    # 切到 PT 游戏目录 -> 只在切换时弹一次 pt_only，仅下载 PT 测试服
    w_dual.client_combo.setCurrentIndex(1)
    app.processEvents()
    assert len(prompted_calls) == 1
    assert prompted_calls[0][0] == "pt_only"
    assert prompted_calls[0][2] == ("pt",)

    # 若之后缓存了 PT 在线汉化包，再切到 PT 时不再弹窗
    pt_mo_path = get_online_l10n_mo_path(data_dual, "pt")
    pt_mo_path.parent.mkdir(parents=True, exist_ok=True)
    pt_mo_path.write_bytes(_build_mo_bytes({"IDS_PJSC539": "圣"}))
    assert w_dual._evaluate_online_l10n_prompt_reason(pt_root, is_startup=False) is None
    w_dual.close()
