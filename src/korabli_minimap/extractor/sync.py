"""一键同步俄服客户端版本数据、实体定义、地图底图与汉化 mod。"""

from __future__ import annotations

import io
import json
import os
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import DEFAULT_DATA_DIR
from .client_locator import KorabliClientInfo, locate_client
from .game_params import (
    extract_consumable_extras,
    extract_game_params_from_dict,
    load_game_params,
)
from .idx_vfs import KorabliVFS
from .localization import LocalizationBundle, extract_game_localization_dict, load_localization


@dataclass
class SyncResult:
    """一次客户端同步操作的摘要结果。"""

    version: str
    full_version: str
    build: str
    output_dir: Path
    entity_def_count: int
    ship_count: int
    ship_zh_hit_count: int
    projectile_count: int
    consumable_count: int
    map_count: int
    icon_count: int
    font_files: list[str]
    i18n_sources: list[dict[str, Any]]


def _atomic_write_text(path: Path, text: str) -> None:
    """先写入同目录临时文件再原子替换，避免并发读取时读到半截或 0 字节 JSON。"""
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """先写入临时文件再原子替换，确保并发读取 PNG/资产时永远完整。"""
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _is_solid_placeholder_png_or_im(im: Any) -> bool:
    """过滤莱斯塔内置的纯色（如 #FF00D0 洋红方块）缺失材质占位贴图。"""
    rgba = im if im.mode == "RGBA" else im.convert("RGBA")
    ext = rgba.getextrema()
    return (
        ext[0][0] == ext[0][1]
        and ext[1][0] == ext[1][1]
        and ext[2][0] == ext[2][1]
    )


def _parse_space_settings(xml_bytes: bytes) -> dict[str, Any]:
    """解析 spaces/<map>/space.settings 的边界与 chunkSize。"""
    root = ET.fromstring(xml_bytes)
    bounds_el = root.find("bounds")
    if bounds_el is None:
        raise ValueError("space.settings 缺少 <bounds> 节点")

    def _read_bound(name: str, default: int) -> int:
        if name in bounds_el.attrib:
            return int(float(bounds_el.attrib[name].strip()))
        child = bounds_el.find(name)
        if child is not None and child.text:
            return int(float(child.text.strip()))
        return default

    min_x = _read_bound("minX", -9)
    max_x = _read_bound("maxX", 8)
    min_y = _read_bound("minY", -9)
    max_y = _read_bound("maxY", 8)

    chunk_el = root.find("chunkSize")
    chunk_size = float(chunk_el.text.strip()) if (chunk_el is not None and chunk_el.text) else 100.0

    # BigWorld 地图可玩区域每边去除 2 个边界 chunk（共减 4）
    space_width = (max_x - min_x + 1 - 4) * chunk_size
    space_height = (max_y - min_y + 1 - 4) * chunk_size

    return {
        "min_x": min_x,
        "max_x": max_x,
        "min_y": min_y,
        "max_y": max_y,
        "chunk_size": chunk_size,
        "space_width": space_width,
        "space_height": space_height,
    }


def _extract_entity_defs(vfs: KorabliVFS, target_dir: Path) -> int:
    """提取 scripts/entities.xml、scripts/entity_defs/** 以及组件定义 scripts/components.xml 与 component_defs/**。"""
    target_dir.mkdir(parents=True, exist_ok=True)
    count = 0

    if vfs.exists("scripts/entities.xml"):
        (target_dir / "entities.xml").write_bytes(vfs.read_bytes("scripts/entities.xml"))
        count += 1

    for entry in vfs.list_prefix("scripts/entity_defs/"):
        rel = entry.path[len("scripts/entity_defs/") :]
        out_path = target_dir / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(vfs.read_bytes(entry.path))
        count += 1

    if vfs.exists("scripts/components.xml"):
        (target_dir / "components.xml").write_bytes(vfs.read_bytes("scripts/components.xml"))
        count += 1

    for entry in vfs.list_prefix("scripts/component_defs/"):
        rel = entry.path[len("scripts/component_defs/") :]
        out_path = target_dir / "component_defs" / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(vfs.read_bytes(entry.path))
        count += 1

    return count


def _extract_maps(
    vfs: KorabliVFS,
    loc: LocalizationBundle,
    maps_dir: Path,
    map_filter: set[str] | None = None,
) -> int:
    """提取所有（或指定）战斗地图的 minimap.png、minimap_water.png 与 space.settings。"""
    maps_dir.mkdir(parents=True, exist_ok=True)
    settings_entries = vfs.glob("spaces/*/space.settings")
    extracted = 0

    for entry in sorted(settings_entries, key=lambda e: e.path.lower()):
        parts = entry.path.split("/")
        if len(parts) < 3:
            continue
        space_name = parts[1]
        if map_filter and space_name.lower() not in map_filter:
            continue

        minimap_path = f"spaces/{space_name}/minimap.png"
        water_path = f"spaces/{space_name}/minimap_water.png"
        if not vfs.exists(minimap_path):
            # 跳过港区/船坞等无小地图的 space
            continue

        out_map_dir = maps_dir / space_name
        out_map_dir.mkdir(parents=True, exist_ok=True)

        (out_map_dir / "minimap.png").write_bytes(vfs.read_bytes(minimap_path))
        if vfs.exists(water_path):
            (out_map_dir / "minimap_water.png").write_bytes(vfs.read_bytes(water_path))
        bg_path = f"gui/maps_bg/{space_name}.jpg"
        if vfs.exists(bg_path):
            (out_map_dir / "bg.jpg").write_bytes(vfs.read_bytes(bg_path))

        settings_bytes = vfs.read_bytes(entry.path)
        meta = _parse_space_settings(settings_bytes)
        meta["space_name"] = space_name
        meta["zh_name"] = loc.map_name_zh(space_name)
        meta["ru_name"] = loc.map_name_ru(space_name)
        (out_map_dir / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        extracted += 1

    return extracted


# battle.xml CONSUMABLE_TYPES 枚举名到 GameParams consumableType 规范字符串映射
_CONSUMABLE_ENUM_TO_GP_TYPE: dict[str, str] = {
    "CONSUMABLE_CRASH_CREW": "crashCrew",
    "CONSUMABLE_SCOUT": "scout",
    "CONSUMABLE_AIR_DEFENSE_DISP": "airDefenseDisp",
    "CONSUMABLE_SPEED_BOOSTER": "speedBoosters",
    "CONSUMABLE_TA_BOOSTER": "torpedoBoosters",
    "CONSUMABLE_MB_BOOSTER": "artilleryBoosters",
    "CONSUMABLE_HANGAR_BOOSTER": "hangarBoosters",
    "CONSUMABLE_SMOKE_GENERATOR": "smokeGenerator",
    "CONSUMABLE_UNUSED": "unused",
    "CONSUMABLE_REGEN_CREW": "regenCrew",
    "CONSUMABLE_FIGHTER": "fighter",
    "CONSUMABLE_SONAR": "sonar",
    "CONSUMABLE_TA_RELOADER": "torpedoReloader",
    "CONSUMABLE_RLS": "rls",
    "CONSUMABLE_INVULNERABLE": "invulnerable",
    "CONSUMABLE_HEAL_FORSAGE": "healForsage",
    "CONSUMABLE_CALL_FIGHTERS": "callFighters",
    "CONSUMABLE_REGENERATE_HEALTH": "regenerateHealth",
    "CONSUMABLE_SUBMARINE_OXYGEN_REGEN": "submarineOxygenRegen",
    "CONSUMABLE_SUBMARINE_WAVEGUN_BOOST": "submarineWavegunBoost",
    "CONSUMABLE_SUBMARINE_FOURTH_STATE": "submarineFourthState",
    "CONSUMABLE_DEPTH_CHARGES": "depthCharges",
    "CONSUMABLE_BUFFS_SHIFT": "buffsShift",
    "CONSUMABLE_CIRCLE_WAVE": "circleWave",
    "CONSUMABLE_GO_DEEP": "goDeep",
    "CONSUMABLE_WEAPON_RELOAD_BOOSTER": "weaponReloadBooster",
    "CONSUMABLE_HYDROPHONE": "hydrophone",
    "CONSUMABLE_FAST_RUDDERS": "fastRudders",
    "CONSUMABLE_ENERGY_FREEZE": "subsEnergyFreeze",
    "CONSUMABLE_GROUP_AURA_BUFF": "groupAuraBuff",
    "CONSUMABLE_AFFECTED_BUFF_AURA": "affectedBuffAura",
    "CONSUMABLE_INVISIBILITY_EXTRA_BUFF": "invisibilityExtraBuffConsumable",
    "CONSUMABLE_SUBMARINE_LOCATOR": "submarineLocator",
    "CONSUMABLE_PLANE_SMOKE_GENERATOR": "planeSmokeGenerator",
    "CONSUMABLE_VAMPIRE_DAMAGE": "vampireDamage",
    "SHIELD": "shield",
    "CONSUMABLE_SUPPORT_BUOY": "supportBuoy",
    "MASS_HEAL": "massHeal",
    "CONSUMABLE_TELEPORT_TO_DROP": "teleportToDrop",
    "CONSUMABLE_ANY": "any",
    "CONSUMABLE_ALL": "all",
}


def _enum_const_to_consumable_type(const_name: str) -> str:
    """将 battle.xml 的 CONSUMABLE_TYPES 常量名转换为 GameParams consumableType 规范名。"""
    key = const_name.strip().upper()
    if key in _CONSUMABLE_ENUM_TO_GP_TYPE:
        return _CONSUMABLE_ENUM_TO_GP_TYPE[key]
    trimmed = key[len("CONSUMABLE_") :] if key.startswith("CONSUMABLE_") else key
    parts = [p.lower() for p in trimmed.split("_") if p]
    if not parts:
        return key.lower()
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def _parse_consumable_types_xml(vfs: KorabliVFS) -> tuple[dict[str, str], dict[str, str]]:
    """从 gui/data/constants/battle.xml 提取 CONSUMABLE_TYPES 映射与原始常量名。"""
    xml_path = "gui/data/constants/battle.xml"
    if not vfs.exists(xml_path):
        return {}, {}
    root = ET.fromstring(vfs.read_bytes(xml_path, verify_crc=True))
    consumable_types: dict[str, str] = {}
    raw_names: dict[str, str] = {}
    for enum_el in root.findall("enum"):
        if enum_el.attrib.get("name") != "CONSUMABLE_TYPES":
            continue
        for const_el in enum_el.findall("const"):
            cname = (const_el.attrib.get("name") or "").strip()
            cval = (const_el.attrib.get("value") or "").strip()
            if not cname or not cval:
                continue
            try:
                int_id = int(cval)
            except ValueError:
                continue
            sid = str(int_id)
            consumable_types[sid] = _enum_const_to_consumable_type(cname)
            raw_names[sid] = cname
        break
    return consumable_types, raw_names


def _parse_ribbon_classification_xml(vfs: KorabliVFS) -> dict[str, Any]:
    """从 gui/data/constants/ribbon_classification.xml 提取主勋带、子勋带及归并映射。"""
    xml_path = "gui/data/constants/ribbon_classification.xml"
    if not vfs.exists(xml_path):
        return {"main_ribbons": {}, "sub_to_main": {}, "sub_names": {}}

    root = ET.fromstring(vfs.read_bytes(xml_path, verify_crc=True))
    main_enum = None
    sub_enum = None
    for enum_el in root.findall("enum"):
        ename = enum_el.attrib.get("name")
        if ename == "RIBBON_TYPE":
            main_enum = enum_el
        elif ename == "SUBRIBBON_TYPE":
            sub_enum = enum_el

    main_ribbons: dict[str, str] = {}
    main_name_to_id: dict[str, int] = {}
    if main_enum is not None:
        main_key_to_id: dict[str, int] = {}
        for const_el in main_enum.findall("const"):
            cname = (const_el.attrib.get("name") or "").strip()
            cval = (const_el.attrib.get("value") or "").strip()
            if cname and cval:
                try:
                    main_key_to_id[cname] = int(cval)
                except ValueError:
                    continue
        main_key_to_name: dict[str, str] = {}
        for nested in main_enum.findall("enum"):
            if nested.attrib.get("name") == "NAMES":
                for const_el in nested.findall("const"):
                    cname = (const_el.attrib.get("name") or "").strip()
                    cval = (const_el.attrib.get("value") or "").strip()
                    if cname and cval:
                        main_key_to_name[cname] = cval
                break
        for key, mid in sorted(main_key_to_id.items(), key=lambda item: item[1]):
            mname = main_key_to_name.get(key, f"RIBBON_{key}")
            main_ribbons[str(mid)] = mname
            main_name_to_id[mname] = mid

    sub_names: dict[str, str] = {}
    sub_to_main: dict[str, int] = {}
    if sub_enum is not None:
        sub_key_to_id: dict[str, int] = {}
        for const_el in sub_enum.findall("const"):
            cname = (const_el.attrib.get("name") or "").strip()
            cval = (const_el.attrib.get("value") or "").strip()
            if cname and cval:
                try:
                    sub_key_to_id[cname] = int(cval)
                except ValueError:
                    continue
        sub_key_to_name: dict[str, str] = {}
        for nested in sub_enum.findall("enum"):
            if nested.attrib.get("name") == "NAMES":
                for const_el in nested.findall("const"):
                    cname = (const_el.attrib.get("name") or "").strip()
                    cval = (const_el.attrib.get("value") or "").strip()
                    if cname and cval:
                        sub_key_to_name[cname] = cval
                break
        for key, sid in sorted(sub_key_to_id.items(), key=lambda item: item[1]):
            sub_names[str(sid)] = sub_key_to_name.get(key, f"RIBBON_{key}")
        for rng_el in sub_enum.findall("range"):
            rname = (rng_el.attrib.get("name") or "").strip()
            mid = main_name_to_id.get(rname)
            if mid is None:
                continue
            raw_vals = rng_el.attrib.get("values") or ""
            for tok in raw_vals.split(","):
                t = tok.strip()
                if t and t in sub_key_to_id:
                    sub_to_main[str(sub_key_to_id[t])] = mid

    return {
        "main_ribbons": main_ribbons,
        "sub_to_main": sub_to_main,
        "sub_names": sub_names,
    }


def _extract_official_icons(vfs: KorabliVFS, icons_dir: Path) -> int:
    """从俄服 gui.idx 提取官方原版小地图舰种、侧边栏舰种、占点、飞机、击杀、勋带与消耗品图标。"""
    prefix_map = (
        ("gui/battle_hud/markers/minimap/ship/ship_default_svg/", "minimap_ship", (".svg",)),
        ("gui/battle_hud/markers/minimap/ship/ship_self_svg/", "minimap_self", (".svg",)),
        ("gui/battle_hud/markers/ship_svg/", "hud_ship_svg", (".svg",)),
        ("gui/service_kit/ship_classes/", "hud_ship_png", (".png",)),
        ("gui/battle_hud/markers/ship/", "hud_markers_png", (".png",)),
        ("gui/battle_hud/markers/capture_point_svg/", "capture_point", (".svg",)),
        ("gui/battle_hud/markers/minimap/plane_svg/", "plane", (".svg",)),
        ("gui/battle_hud/icon_frag/", "frag", (".png",)),
        ("gui/battle_hud/damage_widget/", "damage_widget", (".png",)),
        ("gui/ribbons/subribbons/", "subribbons", (".png",)),
    )
    extracted = 0
    for prefix, subdir, exts in prefix_map:
        out_sub = icons_dir / subdir
        out_sub.mkdir(parents=True, exist_ok=True)
        for entry in vfs.list_prefix(prefix):
            low = entry.path.lower()
            if not any(low.endswith(ext) for ext in exts):
                continue
            filename = Path(entry.path).name
            (out_sub / filename).write_bytes(vfs.read_bytes(entry.path, verify_crc=True))
            extracted += 1

    # 主勋带：仅提取 gui/ribbons/ 直接子级 PNG，排除嵌套 subribbons/
    ribbons_prefix = "gui/ribbons/"
    ribbons_out = icons_dir / "ribbons"
    ribbons_out.mkdir(parents=True, exist_ok=True)
    for entry in vfs.list_prefix(ribbons_prefix):
        rel = entry.path[len(ribbons_prefix) :]
        if "/" in rel or not rel.lower().endswith(".png"):
            continue
        (ribbons_out / rel).write_bytes(vfs.read_bytes(entry.path, verify_crc=True))
        extracted += 1

    # 官方消耗品高清图标：
    # - 26.x 及之前提供预光栅化 consumable_*_0.png（120x120 HiDPI，含可用与 _empty）
    # - 27.1+ 移除 *_0.png，改为 ISFP comp_type=7 (Oodle) 压缩的 consumable_*.dds，解码并转为同名 *_0.png
    # - 同步过滤莱斯塔内置的 117 张纯色（#FF00D0 洋红）缺失材质占位图，避免污染缓存或触发洋红方块
    from PIL import Image

    cons_prefix = "gui/consumables_dds_scale/"
    cons_out = icons_dir / "consumables"
    cons_out.mkdir(parents=True, exist_ok=True)
    extracted_cons_names: set[str] = set()
    dds_entries = []
    for entry in vfs.list_prefix(cons_prefix):
        filename = Path(entry.path).name
        if not filename.startswith("consumable_"):
            continue
        if filename.endswith("_0.png"):
            raw_png = vfs.read_bytes(entry.path, verify_crc=True)
            try:
                with Image.open(io.BytesIO(raw_png)) as im:
                    if _is_solid_placeholder_png_or_im(im):
                        stale = cons_out / filename
                        if stale.is_file():
                            stale.unlink(missing_ok=True)
                        extracted_cons_names.add(filename.lower())
                        continue
            except Exception:
                continue
            _atomic_write_bytes(cons_out / filename, raw_png)
            extracted_cons_names.add(filename.lower())
            extracted += 1
        elif filename.lower().endswith(".dds"):
            dds_entries.append((entry, filename))

    if dds_entries:
        for entry, filename in dds_entries:
            out_png_name = f"{filename[:-4]}_0.png"
            if out_png_name.lower() in extracted_cons_names:
                continue
            try:
                dds_bytes = vfs.read_bytes(entry.path, verify_crc=True)
                with Image.open(io.BytesIO(dds_bytes)) as im:
                    rgba = im.convert("RGBA")
                    if _is_solid_placeholder_png_or_im(rgba):
                        stale = cons_out / out_png_name
                        if stale.is_file():
                            stale.unlink(missing_ok=True)
                        extracted_cons_names.add(out_png_name.lower())
                        continue
                    buf = io.BytesIO()
                    rgba.save(buf, format="PNG")
                _atomic_write_bytes(cons_out / out_png_name, buf.getvalue())
                extracted_cons_names.add(out_png_name.lower())
                extracted += 1
            except Exception:
                continue

    return extracted


def _extract_mod_fonts(
    loc: LocalizationBundle,
    fonts_dir: Path,
    vfs: KorabliVFS | None = None,
) -> list[str]:
    """从汉化 mod 或客户端内置 gui.idx 提取中文字体到版本缓存目录（可选，不影响系统字体回退）。"""
    saved: list[str] = []
    seen_names: set[str] = set()
    if loc.font_candidates:
        fonts_dir.mkdir(parents=True, exist_ok=True)
        for mod_path, inner_name in loc.font_candidates:
            filename = Path(inner_name).name
            if filename in seen_names:
                continue
            seen_names.add(filename)
            try:
                with zipfile.ZipFile(mod_path, "r") as zf:
                    (fonts_dir / filename).write_bytes(zf.read(inner_name))
                saved.append(filename)
            except OSError:
                continue

    if not saved and vfs is not None:
        for vfs_font in (
            "gui/fonts/SourceHanSansCN_WN_Bold.ttf",
            "gui/fonts/SourceHanSansCN_WN_Medium.ttf",
        ):
            if vfs.exists(vfs_font):
                filename = Path(vfs_font).name
                if filename in seen_names:
                    continue
                fonts_dir.mkdir(parents=True, exist_ok=True)
                try:
                    (fonts_dir / filename).write_bytes(vfs.read_bytes(vfs_font, verify_crc=True))
                    seen_names.add(filename)
                    saved.append(filename)
                except Exception:
                    continue
    return saved


def sync_client_data(
    game_dir: Path | str,
    data_dir: Path | str = DEFAULT_DATA_DIR,
    preferred_build: str | None = None,
    i18n_only: bool = False,
    map_names: list[str] | None = None,
) -> SyncResult:
    """将指定俄服客户端的版本资产与汉化 mod 同步到 data/versions/<ver>/。"""
    client: KorabliClientInfo = locate_client(game_dir, preferred_build=preferred_build)
    out_dir = Path(data_dir) / "versions" / client.short_version
    out_dir.mkdir(parents=True, exist_ok=True)

    loc = load_localization(client, data_dir=data_dir)
    loc_dict = extract_game_localization_dict(loc)
    _atomic_write_text(
        out_dir / "localization.json",
        json.dumps(loc_dict, ensure_ascii=False, indent=2),
    )

    # 若仅更新汉化，尝试原地更新已存在的 ships.json 和 maps/*/meta.json
    ships_file = out_dir / "ships.json"
    if i18n_only and ships_file.is_file():
        ships: dict[str, dict[str, Any]] = json.loads(ships_file.read_text(encoding="utf-8"))
        zh_hits = 0
        for s in ships.values():
            idx = s.get("index", "")
            if idx:
                s["zh_name"] = loc.ship_name_zh(idx, fallback=s.get("internal_name", idx))
                s["zh_full_name"] = loc.ship_full_name_zh(idx, fallback=s["zh_name"])
                s["ru_name"] = loc.ship_name_ru(idx, fallback=s.get("internal_name", idx))
            if any("\u4e00" <= ch <= "\u9fff" for ch in s.get("zh_name", "")):
                zh_hits += 1
        _atomic_write_text(ships_file, json.dumps(ships, ensure_ascii=False, indent=2))

        maps_dir = out_dir / "maps"
        map_count = 0
        if maps_dir.is_dir():
            for meta_path in maps_dir.glob("*/meta.json"):
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                sname = meta.get("space_name", meta_path.parent.name)
                meta["zh_name"] = loc.map_name_zh(sname)
                meta["ru_name"] = loc.map_name_ru(sname)
                _atomic_write_text(meta_path, json.dumps(meta, ensure_ascii=False, indent=2))
                map_count += 1

        font_files = _extract_mod_fonts(loc, out_dir / "fonts")
        manifest_path = out_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        manifest["i18n_updated_at"] = datetime.now(timezone.utc).isoformat()
        manifest["i18n_sources"] = [asdict(s) for s in loc.sources]
        manifest["ship_zh_hit_count"] = zh_hits
        manifest["font_files"] = font_files
        _atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))

        return SyncResult(
            version=client.short_version,
            full_version=client.full_version,
            build=client.build,
            output_dir=out_dir,
            entity_def_count=int(manifest.get("entity_def_count", 0)),
            ship_count=len(ships),
            ship_zh_hit_count=zh_hits,
            projectile_count=int(manifest.get("projectile_count", 0)),
            consumable_count=int(manifest.get("consumable_count", 0)),
            map_count=map_count,
            icon_count=int(manifest.get("icon_count", 0)),
            font_files=font_files,
            i18n_sources=[asdict(s) for s in loc.sources],
        )

    # 全量同步：只需扫描 system_data.idx, basecontent.idx, gui.idx 以及 spaces_*.idx（极速）
    idx_names: list[str] | None = None
    needed_idx = [p.name for p in client.idx_dir.glob("*.idx") if (
        p.name.lower() in {"system_data.idx", "basecontent.idx", "gui.idx"}
        or p.name.lower().startswith("spaces_")
    )]
    if needed_idx:
        idx_names = needed_idx
    vfs = KorabliVFS(client.idx_dir, client.pkg_dir, idx_filter=idx_names)

    entity_def_count = _extract_entity_defs(vfs, out_dir / "entity_defs")
    gp_path, gp_params = load_game_params(vfs)
    ships, projectiles, consumables, aircrafts = extract_game_params_from_dict(gp_params, loc)
    ship_abilities, consumable_modifiers = extract_consumable_extras(gp_params)
    consumable_types, consumable_type_raw_names = _parse_consumable_types_xml(vfs)
    ribbons_catalog = _parse_ribbon_classification_xml(vfs)

    _atomic_write_text(
        out_dir / "ships.json",
        json.dumps(ships, ensure_ascii=False, indent=2),
    )
    _atomic_write_text(
        out_dir / "projectiles.json",
        json.dumps(projectiles, ensure_ascii=False, indent=2),
    )
    _atomic_write_text(
        out_dir / "consumables.json",
        json.dumps(consumables, ensure_ascii=False, indent=2),
    )
    _atomic_write_text(
        out_dir / "aircrafts.json",
        json.dumps(aircrafts, ensure_ascii=False, indent=2),
    )
    consumable_catalog = {
        "consumable_types": consumable_types,
        "consumable_type_raw_names": consumable_type_raw_names,
        "ribbons": ribbons_catalog,
        "ship_abilities": ship_abilities,
        "modifiers": consumable_modifiers,
    }
    _atomic_write_text(
        out_dir / "consumable_catalog.json",
        json.dumps(consumable_catalog, ensure_ascii=False, separators=(",", ":")),
    )

    map_filter = {m.replace("spaces/", "").strip("/").lower() for m in map_names} if map_names else None
    map_count = _extract_maps(vfs, loc, out_dir / "maps", map_filter=map_filter)
    icon_count = _extract_official_icons(vfs, out_dir / "icons")
    font_files = _extract_mod_fonts(loc, out_dir / "fonts", vfs=vfs)

    zh_hits = sum(
        1 for s in ships.values()
        if s.get("zh_name") and (s["zh_name"] != s.get("ru_name") or any("\u4e00" <= c <= "\u9fff" for c in s["zh_name"]))
    )

    manifest = {
        "version": client.short_version,
        "full_version": client.full_version,
        "build": client.build,
        "publisher": client.publisher,
        "game_id": client.game_id,
        "game_dir": str(client.game_dir),
        "game_params_path": gp_path,
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "entity_def_count": entity_def_count,
        "ship_count": len(ships),
        "ship_zh_hit_count": zh_hits,
        "projectile_count": len(projectiles),
        "consumable_count": len(consumables),
        "aircraft_count": len(aircrafts),
        "map_count": map_count,
        "icon_count": icon_count,
        "ribbons_catalog": True,
        "consumables_catalog": True,
        "main_ribbon_count": len(ribbons_catalog.get("main_ribbons", {})),
        "sub_ribbon_count": len(ribbons_catalog.get("sub_to_main", {})),
        "consumable_modifier_count": len(consumable_modifiers),
        "font_files": font_files,
        "i18n_sources": [asdict(s) for s in loc.sources],
    }
    _atomic_write_text(
        out_dir / "manifest.json",
        json.dumps(manifest, ensure_ascii=False, indent=2),
    )

    return SyncResult(
        version=client.short_version,
        full_version=client.full_version,
        build=client.build,
        output_dir=out_dir,
        entity_def_count=entity_def_count,
        ship_count=len(ships),
        ship_zh_hit_count=zh_hits,
        projectile_count=len(projectiles),
        consumable_count=len(consumables),
        map_count=map_count,
        icon_count=icon_count,
        font_files=font_files,
        i18n_sources=[asdict(s) for s in loc.sources],
    )
