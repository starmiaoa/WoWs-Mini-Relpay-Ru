"""澪刻 LocalizedKorabli 在线中文汉化包下载与正式服/PT 自动匹配模块（零额外依赖，按需懒加载）。

默认从 澪刻 LocalizedKorabli (https://localizedkorabli.org/chs/) 官方仓库同时拉取
正式服 (live) 与 PT 测试服 (pt) 两份 `global.mo` 词库缓存至 `data/online_l10n/`：
- 自动复用 `updater.py` 的国内镜像测速优选与故障切换引擎；
- 根据回放版本号 / 客户端通道自动选择 PT 或正式服汉化（无法判别时默认回退正式服）；
- 不修改游戏目录文件，且自动保留客户端本地已安装的汉化 mod 优先级。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import gettext
import hashlib
import io
import json
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Callable
import urllib.request

from .. import __version__ as CURRENT_VERSION
from ..config import DEFAULT_DATA_DIR
from ..i18n import normalize_lang, tr
from .client_locator import _classify_channel, normalize_short_version

if TYPE_CHECKING:
    from .localization import LocalizationBundle
    from .store import VersionDataStore


LOCALIZED_KORABLI_HOMEPAGE = "https://localizedkorabli.org/chs/"
ONLINE_L10N_DIRNAME = "online_l10n"
CHANNEL_LIVE = "live"
CHANNEL_PT = "pt"

_MO_MAGICS: tuple[bytes, bytes] = (b"\xde\x12\x04\x95", b"\x95\x04\x12\xde")


class OnlineL10nCancelledError(RuntimeError):
    """用户主动取消在线汉化包下载时抛出。"""


@dataclass(frozen=True)
class OnlineL10nChannelSource:
    """单个通道（正式服 / PT）的 澪刻 LocalizedKorabli 官方下载源定义。"""

    channel: str
    mo_url: str
    version_info_url: str


ONLINE_L10N_SOURCES: dict[str, OnlineL10nChannelSource] = {
    CHANNEL_LIVE: OnlineL10nChannelSource(
        channel=CHANNEL_LIVE,
        mo_url=(
            "https://raw.githubusercontent.com/LocalizedKorabli/"
            "Korabli-LESTA-L10N/main/Localizations/latest/global.mo"
        ),
        version_info_url=(
            "https://raw.githubusercontent.com/LocalizedKorabli/"
            "Korabli-LESTA-L10N/main/Localizations/latest/version.info"
        ),
    ),
    CHANNEL_PT: OnlineL10nChannelSource(
        channel=CHANNEL_PT,
        mo_url=(
            "https://raw.githubusercontent.com/LocalizedKorabli/"
            "Korabli-LESTA-L10N-PublicTest/Localizations/Localizations/latest/global.mo"
        ),
        version_info_url=(
            "https://raw.githubusercontent.com/LocalizedKorabli/"
            "Korabli-LESTA-L10N-PublicTest/Localizations/Localizations/latest/version.info"
        ),
    ),
}


@dataclass(frozen=True)
class OnlineL10nChannelStatus:
    """本地已缓存的单个在线汉化通道状态摘要。"""

    channel: str
    mo_path: Path
    exists: bool
    build: str = ""
    short_version: str = ""
    sha256: str = ""
    size: int = 0
    key_count: int = 0
    downloaded_at: str = ""


@dataclass(frozen=True)
class OnlineL10nDownloadResult:
    """一次在线汉化包批量下载（正式服 + PT）的摘要结果。"""

    live_ok: bool
    pt_ok: bool
    mirror_used: str
    live_status: OnlineL10nChannelStatus | None = None
    pt_status: OnlineL10nChannelStatus | None = None
    errors: tuple[str, ...] = ()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def get_online_l10n_dir(data_dir: Path | str = DEFAULT_DATA_DIR) -> Path:
    return Path(data_dir) / ONLINE_L10N_DIRNAME


def get_online_l10n_mo_path(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    channel: str = CHANNEL_LIVE,
) -> Path:
    ch = CHANNEL_PT if str(channel).strip().lower() == CHANNEL_PT else CHANNEL_LIVE
    return get_online_l10n_dir(data_dir) / ch / "global.mo"


def _is_valid_mo_file_fast(path: Path) -> bool:
    """快速校验本地 .mo 文件头魔数与非空体积（不解析全表，耗时 <0.2ms）。"""
    try:
        if not path.is_file() or path.stat().st_size < 64:
            return False
        with path.open("rb") as fh:
            return fh.read(4) in _MO_MAGICS
    except OSError:
        return False


def has_online_l10n(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    channel: str = CHANNEL_LIVE,
) -> bool:
    """检查指定通道（live / pt）的在线汉化 .mo 是否已本地缓存且有效。"""
    return _is_valid_mo_file_fast(get_online_l10n_mo_path(data_dir, channel))


def load_online_l10n_manifest(data_dir: Path | str = DEFAULT_DATA_DIR) -> dict[str, Any]:
    mpath = get_online_l10n_dir(data_dir) / "manifest.json"
    if not mpath.is_file():
        return {}
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_online_l10n_summary(
    data_dir: Path | str = DEFAULT_DATA_DIR,
) -> dict[str, OnlineL10nChannelStatus]:
    """返回正式服与 PT 在线汉化包的本地缓存状态（仅读元数据，零内存常驻）。"""
    manifest = load_online_l10n_manifest(data_dir)
    channels_meta = manifest.get("channels") if isinstance(manifest.get("channels"), dict) else {}
    out: dict[str, OnlineL10nChannelStatus] = {}
    for ch in (CHANNEL_LIVE, CHANNEL_PT):
        mo_path = get_online_l10n_mo_path(data_dir, ch)
        exists = _is_valid_mo_file_fast(mo_path)
        meta = channels_meta.get(ch) if isinstance(channels_meta.get(ch), dict) else {}
        out[ch] = OnlineL10nChannelStatus(
            channel=ch,
            mo_path=mo_path,
            exists=exists,
            build=str(meta.get("build") or ""),
            short_version=str(meta.get("short_version") or ""),
            sha256=str(meta.get("sha256") or ""),
            size=int(meta.get("size") or (mo_path.stat().st_size if exists else 0)),
            key_count=int(meta.get("key_count") or 0),
            downloaded_at=str(meta.get("downloaded_at") or ""),
        )
    return out


def parse_version_info_text(text: str) -> tuple[str, str]:
    """解析 LocalizedKorabli `version.info`（例: '8875232.0\\n27.1'）为 `(build, major_minor)`。"""
    build = ""
    short_ver = ""
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_build = re.match(r"^(\d{6,})(?:\.\d+)?$", line)
        if m_build and not build:
            build = m_build.group(1)
            continue
        m_ver = re.match(r"^(\d+\.\d+(?:\.\d+)?)$", line)
        if m_ver and not short_ver:
            short_ver = m_ver.group(1)
    return build, short_ver


def _validate_mo_bytes(raw: bytes, lang: str = "zh_CN") -> dict[str, str]:
    """校验下载的 .mo 字节流是否为合法 GNU gettext 中文词库，返回解析后的键值表。"""
    if len(raw) < 64 or raw[:4] not in _MO_MAGICS:
        raise RuntimeError(tr(lang, "l10n_err_invalid_mo"))
    try:
        trans = gettext.GNUTranslations(io.BytesIO(raw))
    except Exception as exc:
        raise RuntimeError(tr(lang, "l10n_err_invalid_mo")) from exc
    catalog: dict[str, str] = {}
    for k, v in trans._catalog.items():  # type: ignore[attr-defined]
        if isinstance(k, str) and k and isinstance(v, str):
            catalog[k] = v
    if not catalog:
        raise RuntimeError(tr(lang, "l10n_err_invalid_mo"))
    sample = "".join(list(catalog.values())[:400])
    if not any("\u4e00" <= ch <= "\u9fff" for ch in sample):
        raise RuntimeError(tr(lang, "l10n_err_invalid_mo"))
    return catalog


def _stream_download_bytes(
    url: str,
    *,
    timeout: float,
    expect_mo: bool,
    progress_callback: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    lang: str = "zh_CN",
) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"WoWs-Mini-Relpay-Ru/{CURRENT_VERSION}"},
    )
    buf = bytearray()
    first_checked = False
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ct = str(resp.headers.get("Content-Type") or "").lower()
        if "text/html" in ct:
            raise RuntimeError(tr(lang, "l10n_err_invalid_mo"))
        hdr_len = resp.headers.get("Content-Length")
        total = int(hdr_len) if (hdr_len and hdr_len.isdigit()) else 0
        while True:
            if cancel_check is not None and cancel_check():
                raise OnlineL10nCancelledError(tr(lang, "upd_err_cancelled"))
            chunk = resp.read(65536)
            if not chunk:
                break
            if not first_checked:
                first_checked = True
                if expect_mo and (len(chunk) < 4 or chunk[:4] not in _MO_MAGICS):
                    raise RuntimeError(tr(lang, "l10n_err_invalid_mo"))
            buf.extend(chunk)
            if progress_callback is not None:
                progress_callback(len(buf), total)
    return bytes(buf)


def download_online_l10n_packs(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    *,
    mirror_id: str = "auto",
    channels: tuple[str, ...] = (CHANNEL_LIVE, CHANNEL_PT),
    timeout: float = 25.0,
    progress_callback: Callable[[str, int, int], None] | None = None,
    status_callback: Callable[[str, str, str, int, float], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    lang: str = "zh_CN",
) -> OnlineL10nDownloadResult:
    """从 澪刻 LocalizedKorabli 在线下载正式服与 PT 测试服中文汉化包。

    复用 `updater.py` 的国内镜像测速择优与故障转移策略。
    `status_callback(event, channel, source_id, latency_ms, speed_kbps)`:
      - `"probing"`: 正在并行测速选择下载源
      - `"selected"`: 已选定下载源
      - `"fallback"`: 当前源失败，切换备用源
      - `"downloading"`: 开始下载某个通道
      - `"channel_done"`: 某个通道下载完成
      - `"channel_error"`: 某个通道下载失败
    """
    from ..updater import (
        DOWNLOAD_SOURCES,
        UPDATE_MIRROR_AUTO,
        build_mirrored_url,
        get_download_source,
        normalize_mirror_id,
        probe_download_sources,
    )

    code = normalize_lang(lang)
    req_channels = [
        CHANNEL_PT if str(c).strip().lower() == CHANNEL_PT else CHANNEL_LIVE
        for c in channels
    ]
    # 去重保序（先 live 后 pt）
    ordered_channels = list(dict.fromkeys(req_channels)) or [CHANNEL_LIVE, CHANNEL_PT]

    norm_mirror = normalize_mirror_id(mirror_id)
    first_src_cfg = ONLINE_L10N_SOURCES[ordered_channels[0]]

    # 1. 选择/测速国内镜像（仅测一次供两个通道复用）
    ordered_attempts: list[tuple[str, int, float]] = []
    if norm_mirror == UPDATE_MIRROR_AUTO:
        if cancel_check is not None and cancel_check():
            raise OnlineL10nCancelledError(tr(code, "upd_err_cancelled"))
        if status_callback is not None:
            status_callback("probing", ordered_channels[0], UPDATE_MIRROR_AUTO, 0, 0.0)
        probe_res = probe_download_sources(
            first_src_cfg.mo_url,
            probe_bytes=131072,
            timeout=min(timeout, 6.0),
            cancel_check=cancel_check,
        )
        if cancel_check is not None and cancel_check():
            raise OnlineL10nCancelledError(tr(code, "upd_err_cancelled"))
        ok_list = [r for r in probe_res if r.ok]
        if ok_list:
            ordered_attempts = [(r.source.id, r.latency_ms, r.speed_kbps) for r in ok_list]
        else:
            ordered_attempts = [(s.id, 0, 0.0) for s in DOWNLOAD_SOURCES]
    else:
        chosen = get_download_source(norm_mirror)
        # 手动模式下优先使用所选源；若为自动测速之外的显式指定则严格单源
        ordered_attempts = [(chosen.id, 0, 0.0)]

    l10n_root = get_online_l10n_dir(data_dir)
    l10n_root.mkdir(parents=True, exist_ok=True)
    manifest = load_online_l10n_manifest(data_dir)
    channels_meta: dict[str, Any] = (
        dict(manifest.get("channels")) if isinstance(manifest.get("channels"), dict) else {}
    )

    statuses: dict[str, OnlineL10nChannelStatus] = {}
    errors: list[str] = []
    last_good_mirror = ordered_attempts[0][0] if ordered_attempts else "direct"

    for ch in ordered_channels:
        if cancel_check is not None and cancel_check():
            raise OnlineL10nCancelledError(tr(code, "upd_err_cancelled"))
        src_cfg = ONLINE_L10N_SOURCES[ch]
        ch_dir = l10n_root / ch
        ch_dir.mkdir(parents=True, exist_ok=True)

        # 若上一通道已经找到稳定可用源，本通道优先从该源开始尝试
        attempts = list(ordered_attempts)
        if last_good_mirror and attempts and attempts[0][0] != last_good_mirror:
            hit = [a for a in attempts if a[0] == last_good_mirror]
            rest = [a for a in attempts if a[0] != last_good_mirror]
            attempts = hit + rest

        ch_err: Exception | None = None
        ch_downloaded = False
        for idx, (sid, lat_ms, spd_kbps) in enumerate(attempts):
            if cancel_check is not None and cancel_check():
                raise OnlineL10nCancelledError(tr(code, "upd_err_cancelled"))
            if status_callback is not None:
                evt = "selected" if idx == 0 else "fallback"
                status_callback(evt, ch, sid, lat_ms, spd_kbps)
                status_callback("downloading", ch, sid, lat_ms, spd_kbps)

            mo_req_url = build_mirrored_url(src_cfg.mo_url, sid)
            try:
                raw_mo = _stream_download_bytes(
                    mo_req_url,
                    timeout=timeout,
                    expect_mo=True,
                    progress_callback=(
                        (lambda done, total, _ch=ch: progress_callback(_ch, done, total))
                        if progress_callback is not None
                        else None
                    ),
                    cancel_check=cancel_check,
                    lang=code,
                )
                catalog = _validate_mo_bytes(raw_mo, lang=code)

                # 尽力拉取 version.info 记录 build 与短版本（失败不影响主词库保存）
                ver_text = ""
                build = ""
                short_ver = ""
                try:
                    ver_url = build_mirrored_url(src_cfg.version_info_url, sid)
                    raw_ver = _stream_download_bytes(
                        ver_url,
                        timeout=min(timeout, 8.0),
                        expect_mo=False,
                        cancel_check=cancel_check,
                        lang=code,
                    )
                    ver_text = raw_ver.decode("utf-8", errors="ignore").strip()
                    build, short_ver = parse_version_info_text(ver_text)
                except OnlineL10nCancelledError:
                    raise
                except Exception:
                    pass

                mo_path = ch_dir / "global.mo"
                _atomic_write_bytes(mo_path, raw_mo)
                if ver_text:
                    _atomic_write_text(ch_dir / "version.info", ver_text + "\n")

                sha = hashlib.sha256(raw_mo).hexdigest()
                now_iso = datetime.now(timezone.utc).isoformat()
                channels_meta[ch] = {
                    "file": f"{ch}/global.mo",
                    "build": build,
                    "short_version": short_ver,
                    "sha256": sha,
                    "size": len(raw_mo),
                    "key_count": len(catalog),
                    "downloaded_at": now_iso,
                    "mirror_used": sid,
                }
                statuses[ch] = OnlineL10nChannelStatus(
                    channel=ch,
                    mo_path=mo_path,
                    exists=True,
                    build=build,
                    short_version=short_ver,
                    sha256=sha,
                    size=len(raw_mo),
                    key_count=len(catalog),
                    downloaded_at=now_iso,
                )
                last_good_mirror = sid
                ch_downloaded = True
                if status_callback is not None:
                    status_callback("channel_done", ch, sid, lat_ms, spd_kbps)
                break
            except OnlineL10nCancelledError:
                raise
            except Exception as exc:
                ch_err = exc
                continue

        if not ch_downloaded:
            err_txt = f"{ch}: {ch_err or 'unknown'}"
            errors.append(err_txt)
            if status_callback is not None:
                status_callback("channel_error", ch, last_good_mirror, 0, 0.0)

    if statuses:
        new_manifest = {
            "source": "LocalizedKorabli",
            "homepage": LOCALIZED_KORABLI_HOMEPAGE,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "channels": channels_meta,
        }
        _atomic_write_text(
            l10n_root / "manifest.json",
            json.dumps(new_manifest, ensure_ascii=False, indent=2),
        )
    else:
        raise RuntimeError(tr(code, "upd_err_all_mirrors_failed", err="; ".join(errors) or "unknown"))

    return OnlineL10nDownloadResult(
        live_ok=CHANNEL_LIVE in statuses,
        pt_ok=CHANNEL_PT in statuses,
        mirror_used=last_good_mirror,
        live_status=statuses.get(CHANNEL_LIVE),
        pt_status=statuses.get(CHANNEL_PT),
        errors=tuple(errors),
    )


def _extract_version_parts(version_str: str) -> tuple[str, str, str]:
    """从 '27,1,0,8875232' 或 '27.1.0.0.8875232' 提取 `(short_3seg, major_minor, build)`。"""
    cleaned = (version_str or "").strip().replace(",", ".")
    segs = [s.strip() for s in cleaned.split(".") if s.strip()]
    if not segs:
        return "", "", ""
    short_3 = normalize_short_version(cleaned)
    major_minor = f"{segs[0]}.{segs[1]}" if len(segs) >= 2 and segs[0].isdigit() and segs[1].isdigit() else ""
    build = segs[-1] if (segs[-1].isdigit() and len(segs[-1]) >= 6) else ""
    return short_3, major_minor, build


def _ver_tuple(ver: str) -> tuple[int, ...]:
    nums = [int(s) for s in (ver or "").replace(",", ".").split(".") if s.isdigit()]
    return tuple(nums)


def detect_replay_channel(
    *,
    replay_path: Path | str | None = None,
    meta: dict[str, Any] | None = None,
    replay_version: str = "",
    data_dir: Path | str = DEFAULT_DATA_DIR,
    store_manifest: dict[str, Any] | None = None,
    discovered_clients: list[Any] | None = None,
) -> str:
    """自动识别单个回放属于正式服 ('live') 还是 PT 测试服 ('pt')；无法确认时一律回退正式服 ('live')。"""
    raw_ver = (replay_version or "").strip()
    if not raw_ver and isinstance(meta, dict):
        raw_ver = str(meta.get("clientVersionFromExe") or meta.get("clientVersionFromXml") or "").strip()
    if not raw_ver and replay_path is not None:
        rp = Path(replay_path)
        if rp.is_file():
            try:
                from ..parser.container import read_replay_meta_only

                hdr = read_replay_meta_only(rp)
                raw_ver = str(hdr.get("clientVersionFromExe") or hdr.get("clientVersionFromXml") or "").strip()
            except Exception:
                pass

    short_3, major_minor, build = _extract_version_parts(raw_ver)

    # 1. 优先比对在线汉化 manifest 中记录的 live / pt build 与主次版本号
    online_manifest = load_online_l10n_manifest(data_dir)
    ch_meta = online_manifest.get("channels") if isinstance(online_manifest.get("channels"), dict) else {}
    live_meta = ch_meta.get(CHANNEL_LIVE) if isinstance(ch_meta.get(CHANNEL_LIVE), dict) else {}
    pt_meta = ch_meta.get(CHANNEL_PT) if isinstance(ch_meta.get(CHANNEL_PT), dict) else {}

    live_build = str(live_meta.get("build") or "").strip()
    pt_build = str(pt_meta.get("build") or "").strip()
    live_mm = str(live_meta.get("short_version") or "").strip()
    pt_mm = str(pt_meta.get("short_version") or "").strip()

    if build:
        if pt_build and build == pt_build and build != live_build:
            return CHANNEL_PT
        if live_build and build == live_build and build != pt_build:
            return CHANNEL_LIVE

    if major_minor:
        if pt_mm and major_minor == pt_mm and major_minor != live_mm:
            return CHANNEL_PT
        if live_mm and major_minor == live_mm and major_minor != pt_mm:
            return CHANNEL_LIVE

    # 2. 比对已加载的 store_manifest（仅当版本号或 build 一致时采信）
    if isinstance(store_manifest, dict) and (short_3 or build):
        sm_ver = str(store_manifest.get("version") or "").strip()
        sm_build = str(store_manifest.get("build") or "").strip()
        if (build and sm_build and build == sm_build) or (short_3 and sm_ver and short_3 == sm_ver):
            sm_dir = Path(str(store_manifest.get("game_dir") or ""))
            sm_gid = str(store_manifest.get("game_id") or "")
            ch, _ = _classify_channel(sm_dir, sm_gid)
            return CHANNEL_PT if ch == CHANNEL_PT else CHANNEL_LIVE

    # 3. 比对 data/versions/<short_3>/manifest.json
    if short_3:
        ver_manifest_path = Path(data_dir) / "versions" / short_3 / "manifest.json"
        if ver_manifest_path.is_file():
            try:
                vm = json.loads(ver_manifest_path.read_text(encoding="utf-8"))
                vm_dir = Path(str(vm.get("game_dir") or ""))
                vm_gid = str(vm.get("game_id") or "")
                ch, _ = _classify_channel(vm_dir, vm_gid)
                return CHANNEL_PT if ch == CHANNEL_PT else CHANNEL_LIVE
            except Exception:
                pass

    # 4. 比对已探测到的本地客户端列表
    if discovered_clients and (short_3 or build):
        for cli in discovered_clients:
            c_build = str(getattr(cli, "build", "") or "")
            c_ver = str(getattr(cli, "short_version", "") or "")
            c_ch = str(getattr(cli, "channel", "") or "")
            if (build and c_build and build == c_build) or (short_3 and c_ver and short_3 == c_ver):
                return CHANNEL_PT if c_ch == CHANNEL_PT else CHANNEL_LIVE

    # 5. 若回放主次版本高于在线 live 版本且接近/达到在线 pt 版本，归为 PT
    if major_minor and live_mm and pt_mm:
        r_t = _ver_tuple(major_minor)
        l_t = _ver_tuple(live_mm)
        p_t = _ver_tuple(pt_mm)
        if p_t > l_t and r_t >= p_t:
            return CHANNEL_PT

    # 6. 若回放文件直接位于明确的 PT 目录路径内
    if replay_path is not None:
        p_str = str(replay_path).upper()
        if any(marker in p_str for marker in ("KORABLI_PT", "PUBLIC_TEST", "PUBLICTEST", "\\PT\\", "/PT/")):
            return CHANNEL_PT

    # 7. 无法确定通道时一律默认使用正式服
    return CHANNEL_LIVE


def load_online_l10n_bundle(
    data_dir: Path | str = DEFAULT_DATA_DIR,
    preferred_channel: str = CHANNEL_LIVE,
    *,
    allow_live_fallback: bool = True,
) -> LocalizationBundle | None:
    """加载已下载的在线 澪刻 LocalizedKorabli `.mo` 为 LocalizationBundle（PT 缺失时默认回退正式服）。"""
    from .localization import LocalizationBundle, LocalizationSource, _parse_mo_bytes

    want = CHANNEL_PT if str(preferred_channel).strip().lower() == CHANNEL_PT else CHANNEL_LIVE
    candidates = [want]
    if want == CHANNEL_PT and allow_live_fallback:
        candidates.append(CHANNEL_LIVE)

    for ch in candidates:
        mo_path = get_online_l10n_mo_path(data_dir, ch)
        if not _is_valid_mo_file_fast(mo_path):
            continue
        try:
            raw = mo_path.read_bytes()
            parsed = _parse_mo_bytes(raw)
        except Exception:
            continue
        if not parsed:
            continue
        bundle = LocalizationBundle(
            zh_catalog=parsed,
            ru_catalog={},
            sources=[
                LocalizationSource(
                    kind="online_l10n",
                    path=str(mo_path),
                    inner_path=f"online_l10n/{ch}/global.mo",
                    sha256=hashlib.sha256(raw).hexdigest(),
                    key_count=len(parsed),
                )
            ],
        )
        return bundle
    return None


def _manifest_has_own_local_zh_mod(manifest: dict[str, Any]) -> bool:
    """判断版本 manifest 是否已由该客户端目录自身安装的本地汉化 mod 生成。"""
    sources = manifest.get("i18n_sources")
    if not isinstance(sources, list):
        return False
    game_dir_raw = str(manifest.get("game_dir") or "").strip()
    game_dir_norm = str(Path(game_dir_raw).resolve()).lower() if game_dir_raw else ""

    for src in sources:
        if not isinstance(src, dict):
            continue
        kind = str(src.get("kind") or "")
        if kind not in ("mkmod", "res_mods"):
            continue
        src_path = str(src.get("path") or "").strip()
        if not src_path:
            continue
        if game_dir_norm:
            try:
                sp_norm = str(Path(src_path).resolve()).lower()
                if sp_norm.startswith(game_dir_norm):
                    return True
            except Exception:
                if src_path.lower().startswith(game_dir_raw.lower()):
                    return True
        else:
            return True
    return False


def apply_online_l10n_to_store(
    store: VersionDataStore,
    *,
    data_dir: Path | str = DEFAULT_DATA_DIR,
    channel: str = CHANNEL_LIVE,
    only_if_missing_local_mod: bool = True,
) -> bool:
    """将指定通道的在线中文汉化词库原地叠加到内存中的 VersionDataStore（不破坏俄语/英语字段）。"""
    from .localization import extract_game_localization_dict

    target_ch = CHANNEL_PT if str(channel).strip().lower() == CHANNEL_PT else CHANNEL_LIVE
    if only_if_missing_local_mod:
        sm_dir = Path(str(store.manifest.get("game_dir") or ""))
        sm_gid = str(store.manifest.get("game_id") or "")
        store_ch, _ = _classify_channel(sm_dir, sm_gid)
        if _manifest_has_own_local_zh_mod(store.manifest) and store_ch == target_ch:
            return False

    bundle = load_online_l10n_bundle(data_dir, preferred_channel=target_ch, allow_live_fallback=True)
    if bundle is None:
        return False

    for ship in store.ships.values():
        idx = str(ship.get("index") or "")
        if not idx:
            continue
        zh_short = bundle.zh_catalog.get(f"IDS_{idx}")
        if zh_short:
            ship["zh_name"] = zh_short
            ship["zh_full_name"] = bundle.zh_catalog.get(f"IDS_{idx}_FULL") or zh_short

    loc_dict = extract_game_localization_dict(bundle)
    for zh_field in ("maps_zh", "modes_zh", "scenarios_zh", "battle_types_zh"):
        incoming = loc_dict.get(zh_field)
        if incoming:
            existing = store.localization.setdefault(zh_field, {})
            existing.update(incoming)
    return True


def apply_online_l10n_to_synced_versions(data_dir: Path | str = DEFAULT_DATA_DIR) -> list[str]:
    """将已下载的在线汉化包自动同步至本地所有「无自身汉化 mod」的已缓存版本目录。"""
    from .localization import extract_game_localization_dict

    versions_dir = Path(data_dir) / "versions"
    if not versions_dir.is_dir():
        return []

    bundles_cache: dict[str, LocalizationBundle | None] = {}
    updated_versions: list[str] = []

    for ver_dir in sorted(versions_dir.iterdir()):
        manifest_path = ver_dir / "manifest.json"
        ships_path = ver_dir / "ships.json"
        if not (ver_dir.is_dir() and manifest_path.is_file() and ships_path.is_file()):
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if _manifest_has_own_local_zh_mod(manifest):
            continue

        vm_dir = Path(str(manifest.get("game_dir") or ""))
        vm_gid = str(manifest.get("game_id") or "")
        ch, _ = _classify_channel(vm_dir, vm_gid)
        if ch not in bundles_cache:
            bundles_cache[ch] = load_online_l10n_bundle(data_dir, preferred_channel=ch, allow_live_fallback=True)
        bundle = bundles_cache[ch]
        if bundle is None:
            continue

        try:
            ships: dict[str, dict[str, Any]] = json.loads(ships_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        zh_hits = 0
        for s in ships.values():
            idx = str(s.get("index") or "")
            if idx:
                zh_short = bundle.zh_catalog.get(f"IDS_{idx}")
                if zh_short:
                    s["zh_name"] = zh_short
                    s["zh_full_name"] = bundle.zh_catalog.get(f"IDS_{idx}_FULL") or zh_short
            if any("\u4e00" <= c <= "\u9fff" for c in str(s.get("zh_name") or "")):
                zh_hits += 1
        _atomic_write_text(ships_path, json.dumps(ships, ensure_ascii=False, indent=2))

        loc_path = ver_dir / "localization.json"
        try:
            existing_loc = json.loads(loc_path.read_text(encoding="utf-8")) if loc_path.is_file() else {}
        except Exception:
            existing_loc = {}
        new_loc = extract_game_localization_dict(bundle)
        for zh_field in ("maps_zh", "modes_zh", "scenarios_zh", "battle_types_zh"):
            merged = dict(existing_loc.get(zh_field) or {})
            merged.update(new_loc.get(zh_field) or {})
            existing_loc[zh_field] = merged
        _atomic_write_text(loc_path, json.dumps(existing_loc, ensure_ascii=False, indent=2))

        maps_dir = ver_dir / "maps"
        if maps_dir.is_dir():
            for meta_path in maps_dir.glob("*/meta.json"):
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    sname = str(meta.get("space_name") or meta_path.parent.name)
                    zh_map = bundle.map_name_zh(sname, fallback="")
                    if zh_map:
                        meta["zh_name"] = zh_map
                        _atomic_write_text(meta_path, json.dumps(meta, ensure_ascii=False, indent=2))
                except Exception:
                    continue

        builtin_sources = [
            src
            for src in (manifest.get("i18n_sources") or [])
            if isinstance(src, dict) and src.get("kind") == "builtin"
        ]
        manifest["i18n_sources"] = builtin_sources + [asdict(s) for s in bundle.sources]
        manifest["ship_zh_hit_count"] = zh_hits
        manifest["i18n_updated_at"] = datetime.now(timezone.utc).isoformat()
        _atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
        updated_versions.append(str(manifest.get("version") or ver_dir.name))

    return updated_versions
