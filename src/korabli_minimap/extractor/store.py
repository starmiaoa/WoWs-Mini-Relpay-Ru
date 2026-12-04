"""版本化数据仓库访问接口：根据回放版本号自动定位对应的定义、舰船、弹药、地图与汉化。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import DEFAULT_DATA_DIR
from ..i18n import (
    BATTLE_TYPE_I18N,
    MODE_I18N,
    clean_english_ship_name,
    format_english_map_name,
    format_unknown_ship,
    normalize_lang,
    to_traditional_zh,
)
from .client_locator import normalize_short_version


# 俄服 Lesta 26.12.0 官方 battle.xml CONSUMABLE_TYPES -> GameParams consumableType 兜底映射
DEFAULT_CONSUMABLE_TYPES: dict[int, str] = {
    0: "crashCrew",
    1: "scout",
    2: "airDefenseDisp",
    3: "speedBoosters",
    4: "torpedoBoosters",
    5: "artilleryBoosters",
    6: "hangarBoosters",
    7: "smokeGenerator",
    8: "unused",
    9: "regenCrew",
    10: "fighter",
    11: "sonar",
    12: "torpedoReloader",
    13: "rls",
    14: "trigger1",
    15: "trigger2",
    16: "trigger3",
    17: "trigger4",
    18: "trigger5",
    19: "trigger6",
    20: "invulnerable",
    21: "healForsage",
    22: "callFighters",
    23: "regenerateHealth",
    24: "submarineOxygenRegen",
    25: "submarineWavegunBoost",
    26: "submarineFourthState",
    27: "depthCharges",
    28: "trigger7",
    29: "trigger8",
    30: "trigger9",
    31: "buffsShift",
    32: "circleWave",
    33: "goDeep",
    34: "weaponReloadBooster",
    35: "hydrophone",
    36: "fastRudders",
    37: "subsEnergyFreeze",
    38: "groupAuraBuff",
    39: "affectedBuffAura",
    40: "invisibilityExtraBuffConsumable",
    41: "submarineLocator",
    42: "planeSmokeGenerator",
    43: "trigger10",
    44: "trigger11",
    45: "trigger12",
    46: "trigger13",
    47: "trigger14",
    48: "trigger15",
    49: "vampireDamage",
    50: "shield",
    51: "supportBuoy",
    52: "massHeal",
    53: "teleportToDrop",
    54: "any",
    55: "all",
}

# 俄服 Lesta 26.12.0 官方 ribbon_classification.xml RIBBON_TYPE 主勋带兜底表（35 项）
DEFAULT_RIBBON_MAIN_NAMES: dict[int, str] = {
    0: "RIBBON_MAIN_CALIBER",
    1: "RIBBON_TORPEDO",
    2: "RIBBON_BOMB",
    3: "RIBBON_PLANE",
    4: "RIBBON_CRIT",
    5: "RIBBON_FRAG",
    6: "RIBBON_BURN",
    7: "RIBBON_FLOOD",
    8: "RIBBON_CITADEL",
    9: "RIBBON_SUPPRESSED",
    10: "RIBBON_SECONDARY_CALIBER",
    11: "RIBBON_BUILDING_KILL",
    12: "RIBBON_ROCKET",
    13: "RIBBON_SPLANE",
    14: "RIBBON_DBOMB",
    15: "RIBBON_ACOUSTIC_HIT",
    16: "RIBBON_WAVE",
    17: "RIBBON_ACID",
    18: "RIBBON_MINE",
    19: "RIBBON_DEARM",
    20: "RIBBON_VICTORY_ACTION",
    21: "RIBBON_HELP_TEAM",
    22: "RIBBON_HIT_SEGMENT",
    23: "RIBBON_SUPPORTED",
    24: "RIBBON_SHIELD",
    25: "RIBBON_MISSILE",
    26: "RIBBON_MISSILE_AIR_DEFENSE",
    27: "RIBBON_SQUADRON_DEBUFFED",
    28: "RIBBON_ASSIST_FRAG",
    29: "RIBBON_ULTIMATE_KOSHEY",
    30: "RIBBON_ULTIMATE_VODYANOI",
    31: "RIBBON_ULTIMATE_GORYNYCH",
    32: "RIBBON_GORYNYCH_FIRE",
    33: "RIBBON_SPEED_UP_RITUAL",
    34: "RIBBON_SPEED_DOWN_RITUAL",
}

# 俄服 Lesta 26.12.0 官方 ribbon_classification.xml SUBRIBBON_TYPE -> RIBBON_TYPE 归并兜底表（67 项）
DEFAULT_SUBRIBBON_TO_MAIN: dict[int, int] = {
    1: 1, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7,
    8: 8, 9: 21, 10: 20, 11: 20, 12: 9, 13: 10,
    14: 0, 15: 0, 16: 0, 17: 0, 18: 11, 19: 23,
    20: 2, 21: 2, 22: 2, 23: 2, 25: 12, 26: 12,
    27: 13, 28: 0, 29: 2, 30: 12, 33: 21, 34: 12,
    35: 12, 36: 16, 37: 16, 38: 16, 39: 15, 41: 15,
    42: 17, 43: 14, 44: 14, 45: 18, 46: 19, 47: 23,
    50: 20, 51: 20, 52: 21, 53: 21, 54: 22, 55: 22,
    56: 23, 58: 19, 59: 23, 60: 24, 61: 24, 62: 23,
    63: 25, 64: 25, 65: 26, 66: 27, 67: 23, 68: 28,
    69: 28, 70: 29, 71: 30, 72: 31, 73: 32, 74: 33,
    75: 34,
}

# 消耗品类型兜底图标键（均对应 gui/consumables_dds_scale/consumable_<key>_0.png）
DEFAULT_CONSUMABLE_ICON_BY_TYPE: dict[str, str] = {
    "crashCrew": "PCY009_CrashCrewPremium",
    "scout": "PCY013_SpotterPremium",
    "airDefenseDisp": "PCY011_AirDefenseDispPremium",
    "speedBoosters": "PCY015_SpeedBoosterPremium",
    "artilleryBoosters": "PCY022_ArtilleryBoosterPremium",
    "smokeGenerator": "PCY014_SmokeGeneratorPremium",
    "regenCrew": "PCY010_RegenCrewPremium",
    "fighter": "PCY012_FighterPremium",
    "sonar": "PCY016_SonarSearchPremium",
    "torpedoReloader": "PCY018_TorpedoReloaderPremium",
    "rls": "PCY020_RLSSearchPremium",
    "healForsage": "PCY034_ForsageBooster",
    "callFighters": "PCY035_CallFighters",
    "regenerateHealth": "PCY036_RegenerateHealth",
    "depthCharges": "PCY044_DepthCharges",
    "hydrophone": "PCY045_Hydrophone",
    "fastRudders": "PCY046_FastDeepRudders",
    "subsEnergyFreeze": "PCY047_SubmarineEnergyFreeze",
    "submarineLocator": "PCY048_SubmarineLocator",
    "planeSmokeGenerator": "PCY049_PlaneSmokeGenerator",
    "vampireDamage": "PCY051_VampireDamage",
    "supportBuoy": "PCY053_SupportBuoy",
    "massHeal": "PCY054_MassHeal",
}

# 找不到具体变体时的合理游戏默认参数 (work_time, reload_time, num_consumables, dist_ship_bw, dist_torpedo_bw)
_DEFAULT_CONSUMABLE_STATS_BY_TYPE: dict[str, tuple[float, float, int, float, float]] = {
    "crashCrew": (10.0, 60.0, -1, 0.0, 0.0),
    "regenCrew": (28.0, 80.0, 3, 0.0, 0.0),
    "airDefenseDisp": (40.0, 80.0, 3, 0.0, 0.0),
    "fighter": (60.0, 90.0, 3, 0.0, 0.0),
    "scout": (100.0, 240.0, 4, 0.0, 0.0),
    "smokeGenerator": (20.0, 160.0, 3, 0.0, 0.0),
    "speedBoosters": (120.0, 120.0, 3, 0.0, 0.0),
    "sonar": (100.0, 120.0, 3, 166.7, 116.7),
    "torpedoReloader": (1.0, 180.0, 3, 0.0, 0.0),
    "rls": (30.0, 120.0, 3, 333.3, 0.0),
    "artilleryBoosters": (15.0, 80.0, 3, 0.0, 0.0),
    "hydrophone": (30.0, 80.0, -1, 0.0, 0.0),
    "submarineLocator": (60.0, 120.0, -1, 0.0, 0.0),
}

_SQUADRON_CONSUMABLE_TYPES: frozenset[str] = frozenset(
    {"healForsage", "callFighters", "regenerateHealth", "planeSmokeGenerator"}
)


@dataclass
class VersionDataStore:
    """加载单一客户端版本的提取结果，提供统一只读查询。"""

    version: str
    root_dir: Path
    manifest: dict[str, Any]
    ships: dict[str, dict[str, Any]]
    projectiles: dict[str, dict[str, Any]]
    consumables: dict[str, dict[str, Any]]
    localization: dict[str, dict[str, str]]
    aircrafts: dict[str, dict[str, Any]] = field(default_factory=dict)
    consumable_types_by_id: dict[int, str] = field(default_factory=lambda: dict(DEFAULT_CONSUMABLE_TYPES))
    ribbon_main_names: dict[int, str] = field(default_factory=lambda: dict(DEFAULT_RIBBON_MAIN_NAMES))
    subribbon_to_main: dict[int, int] = field(default_factory=lambda: dict(DEFAULT_SUBRIBBON_TO_MAIN))
    ship_abilities: dict[int, list[list[tuple[str, str]]]] = field(default_factory=dict)
    consumable_modifiers: dict[int, dict[str, Any]] = field(default_factory=dict)
    consumables_by_internal_name: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _ships_by_index: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _ships_by_internal: dict[str, dict[str, Any]] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        # 始终将内置 26.12.0 兜底常量合并在底层，避免老版本或无资产单测崩溃
        merged_ct = dict(DEFAULT_CONSUMABLE_TYPES)
        merged_ct.update(self.consumable_types_by_id)
        self.consumable_types_by_id = merged_ct

        merged_main = dict(DEFAULT_RIBBON_MAIN_NAMES)
        merged_main.update(self.ribbon_main_names)
        self.ribbon_main_names = merged_main

        merged_s2m = dict(DEFAULT_SUBRIBBON_TO_MAIN)
        merged_s2m.update(self.subribbon_to_main)
        self.subribbon_to_main = merged_s2m

        for s in self.ships.values():
            idx = str(s.get("index") or "").upper()
            if idx and idx not in self._ships_by_index:
                self._ships_by_index[idx] = s
            iname = str(s.get("internal_name") or "").upper()
            if iname and iname not in self._ships_by_internal:
                self._ships_by_internal[iname] = s

        for c in self.consumables.values():
            iname = str(c.get("internal_name") or "")
            if iname and iname not in self.consumables_by_internal_name:
                self.consumables_by_internal_name[iname] = c

    @property
    def entity_defs_dir(self) -> Path:
        return self.root_dir / "entity_defs"

    @property
    def maps_dir(self) -> Path:
        return self.root_dir / "maps"

    @property
    def fonts_dir(self) -> Path:
        return self.root_dir / "fonts"

    @property
    def icons_dir(self) -> Path:
        return self.root_dir / "icons"

    def get_ship(self, ship_params_id: int | str) -> dict[str, Any] | None:
        return self.ships.get(str(ship_params_id))

    def get_ship_by_index(self, ship_index: str) -> dict[str, Any] | None:
        """按舰船索引号（如 PFSC211）或内部代号快速检索舰船汉化信息。"""
        key = ship_index.strip().upper()
        if not key:
            return None
        hit = self._ships_by_index.get(key)
        if hit is not None:
            return hit
        hit = self._ships_by_internal.get(key)
        if hit is not None:
            return hit
        # 兼容如 "PFSC211-La-Rochelle" -> "PFSC211_LA_ROCHELLE"
        norm = key.replace("-", "_")
        if norm in self._ships_by_internal:
            return self._ships_by_internal[norm]
        prefix = norm.split("_")[0]
        return self._ships_by_index.get(prefix)

    def get_ship_name_from_dict(
        self,
        ship: dict[str, Any] | None,
        lang: str = "zh_CN",
        fallback: str = "",
    ) -> str:
        if not ship:
            return fallback
        code = normalize_lang(lang)
        zh = str(ship.get("zh_name") or "")
        ru = str(ship.get("ru_name") or "")
        iname = str(ship.get("internal_name") or "")
        if code == "zh_CN":
            return zh or ru or iname or fallback
        if code == "zh_TW":
            base = zh or ru or iname or fallback
            return to_traditional_zh(base)
        if code == "ru":
            return ru or clean_english_ship_name(iname, ru) or zh or fallback
        # en
        return clean_english_ship_name(iname, ru) or ru or zh or fallback

    def get_ship_name(self, ship_params_id: int | str, lang: str = "zh_CN", fallback: str = "") -> str:
        ship = self.get_ship(ship_params_id)
        if ship:
            return self.get_ship_name_from_dict(ship, lang=lang, fallback=fallback)
        return fallback or format_unknown_ship(ship_params_id, lang)

    def get_ship_name_zh(self, ship_params_id: int | str, fallback: str = "") -> str:
        ship = self.get_ship(ship_params_id)
        if ship:
            return ship.get("zh_name") or ship.get("ru_name") or ship.get("internal_name") or fallback
        return fallback or format_unknown_ship(ship_params_id, "zh_CN")

    def get_projectile(self, proj_id: int | str) -> dict[str, Any] | None:
        return self.projectiles.get(str(proj_id))

    def get_consumable(self, ability_id: int | str) -> dict[str, Any] | None:
        return self.consumables.get(str(ability_id))

    def resolve_consumable_type_name(self, consumable_type_id: int) -> str:
        """将俄服 battle.xml CONSUMABLE_TYPES 整数 ID 解析为 GameParams 规范消耗品类型名。"""
        cid = int(consumable_type_id)
        hit = self.consumable_types_by_id.get(cid)
        if hit:
            return hit
        return f"c_{cid}"

    def resolve_ribbon_main(self, sub_ribbon_id: int) -> tuple[int, str]:
        """将子勋带 ID 归并到官方主勋带 `(main_id, main_name)`；未知未来补丁勋带安全回退。"""
        sid = int(sub_ribbon_id)
        main_id = self.subribbon_to_main.get(sid)
        if main_id is not None:
            return main_id, self.ribbon_main_names.get(main_id, f"RIBBON_{main_id}")
        return 1000 + sid, f"SUBRIBBON_{sid}"

    def resolve_ship_consumable_info(
        self,
        ship_params_id: int,
        equipped_params_ids: tuple[int, ...] | list[int],
        consumable_type_id: int,
    ) -> dict[str, Any]:
        """按舰船槽位、已装备配件/消耗品 ID 与消耗品类型 ID，解析精确消耗品图标、半径、冷却与修饰器加成。"""
        ctype = self.resolve_consumable_type_name(consumable_type_id)
        slots = self.ship_abilities.get(int(ship_params_id), [])
        equipped_set: set[int] = set()
        for raw_id in equipped_params_ids or ():
            try:
                equipped_set.add(int(raw_id))
            except (TypeError, ValueError):
                continue

        matched_abil: dict[str, Any] | None = None
        matched_var: dict[str, Any] | None = None

        # 优先级 1：命中该舰槽位且 ability.id 在 equipped_set 中，且 variant.consumable_type == ctype
        if equipped_set and slots:
            for slot in slots:
                for abil_name, var_name in slot:
                    abil = self.consumables_by_internal_name.get(abil_name)
                    if abil is None:
                        continue
                    try:
                        abil_id = int(abil.get("id", -1))
                    except (TypeError, ValueError):
                        continue
                    if abil_id not in equipped_set:
                        continue
                    var = (abil.get("variants") or {}).get(var_name)
                    if var and var.get("consumable_type") == ctype:
                        matched_abil = abil
                        matched_var = var
                        break
                if matched_var is not None:
                    break

        # 优先级 2：命中该舰槽位中任意 consumable_type == ctype 的变体（兼容缺少 shipConfigDump 情况）
        if matched_var is None and slots:
            candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
            for slot in slots:
                for abil_name, var_name in slot:
                    abil = self.consumables_by_internal_name.get(abil_name)
                    if abil is None:
                        continue
                    var = (abil.get("variants") or {}).get(var_name)
                    if var and var.get("consumable_type") == ctype:
                        candidates.append((abil, var))
            if candidates:
                # 若同槽同时存在普通/金币旧条目，优先金币变体，否则取首个命中项
                chosen = next(
                    (c for c in candidates if "premium" in str(c[0].get("internal_name", "")).lower()),
                    candidates[0],
                )
                matched_abil, matched_var = chosen

        # 优先级 3：回退到合理默认值
        def_work, def_reload, def_num, def_dist_ship, def_dist_torp = _DEFAULT_CONSUMABLE_STATS_BY_TYPE.get(
            ctype, (0.0, 80.0, -1, 0.0, 0.0)
        )
        if matched_var is not None and matched_abil is not None:
            icon_key = str(
                matched_var.get("icon_key")
                or matched_abil.get("internal_name")
                or DEFAULT_CONSUMABLE_ICON_BY_TYPE.get(ctype, "")
            )
            work_time = float(matched_var.get("work_time", def_work) or 0.0)
            reload_time = float(
                matched_var["reload_time"] if "reload_time" in matched_var else def_reload
            )
            preparation_time = float(matched_var.get("preparation_time", 0.0) or 0.0)
            num_consumables = int(
                matched_var["num_consumables"] if "num_consumables" in matched_var else def_num
            )
            dist_ship_bw = float(matched_var.get("dist_ship_bw", 0.0) or 0.0)
            dist_torpedo_bw = float(matched_var.get("dist_torpedo_bw", 0.0) or 0.0)
            radius_bw = float(matched_var.get("radius_bw", 0.0) or 0.0)
            is_squadron = str(matched_var.get("group", "") or "").lower() == "squadron"
        else:
            icon_key = DEFAULT_CONSUMABLE_ICON_BY_TYPE.get(ctype, "")
            work_time = def_work
            reload_time = def_reload
            preparation_time = 0.0
            num_consumables = def_num
            dist_ship_bw = def_dist_ship
            dist_torpedo_bw = def_dist_torp
            radius_bw = 0.0
            is_squadron = ctype in _SQUADRON_CONSUMABLE_TYPES

        # 叠加信号旗与升级品消耗品修饰器（乘算冷却/持续时间，加算持续时间奖励与额外次数）
        if equipped_set and self.consumable_modifiers:
            reload_mult = 1.0
            work_mult = 1.0
            work_bonus = 0.0
            extra_charges = 0
            ship_species: str | None = None

            for eid in equipped_set:
                mod = self.consumable_modifiers.get(eid)
                if not mod:
                    continue
                if is_squadron:
                    if "plane_reload_coeff" in mod:
                        reload_mult *= float(mod["plane_reload_coeff"])
                    if "plane_work_coeff" in mod:
                        work_mult *= float(mod["plane_work_coeff"])
                    if "plane_additional_consumables" in mod:
                        extra_charges += int(mod["plane_additional_consumables"])
                else:
                    if "reload_coeff" in mod:
                        rc = mod["reload_coeff"]
                        if isinstance(rc, dict):
                            if ship_species is None:
                                s_info = self.get_ship(ship_params_id)
                                ship_species = str(s_info.get("species", "")) if s_info else ""
                            rc = rc.get(ship_species, next(iter(rc.values()), 1.0))
                        reload_mult *= float(rc)
                    if "work_coeff" in mod:
                        work_mult *= float(mod["work_coeff"])
                    if "additional_consumables" in mod:
                        extra_charges += int(mod["additional_consumables"])

                rc_by_type = mod.get("reload_coeff_by_type")
                if isinstance(rc_by_type, dict) and ctype in rc_by_type:
                    reload_mult *= float(rc_by_type[ctype])
                wc_by_type = mod.get("work_coeff_by_type")
                if isinstance(wc_by_type, dict) and ctype in wc_by_type:
                    work_mult *= float(wc_by_type[ctype])
                wb_by_type = mod.get("work_bonus_by_type")
                if isinstance(wb_by_type, dict) and ctype in wb_by_type:
                    work_bonus += float(wb_by_type[ctype])
                add_by_type = mod.get("additional_by_type")
                if isinstance(add_by_type, dict) and ctype in add_by_type:
                    extra_charges += int(add_by_type[ctype])

            if reload_time > 0.0 and reload_mult != 1.0:
                reload_time = round(reload_time * reload_mult, 2)
            if work_time > 0.0 and (work_mult != 1.0 or work_bonus != 0.0):
                work_time = round(work_time * work_mult + work_bonus, 2)
            if num_consumables >= 0 and extra_charges != 0:
                num_consumables = max(0, num_consumables + extra_charges)

        return {
            "consumable_type": ctype,
            "icon_key": icon_key,
            "work_time": float(work_time),
            "reload_time": float(reload_time),
            "preparation_time": float(preparation_time),
            "num_consumables": int(num_consumables),
            "dist_ship_bw": float(dist_ship_bw),
            "dist_torpedo_bw": float(dist_torpedo_bw),
            "radius_bw": float(radius_bw),
        }

    def get_aircraft(self, plane_params_id: int | str) -> dict[str, Any] | None:
        return self.aircrafts.get(str(plane_params_id))

    def get_aircraft_icon_name(self, plane_params_id: int | str, fallback: str = "bomber_he") -> str:
        ac = self.get_aircraft(plane_params_id)
        if ac and ac.get("icon_name"):
            return str(ac["icon_name"])
        return fallback

    def get_map_dir(self, map_name: str) -> Path | None:
        clean = map_name.replace("spaces/", "").strip("/")
        direct = self.maps_dir / clean
        if direct.is_dir():
            return direct
        low = clean.lower()
        if self.maps_dir.is_dir():
            for child in self.maps_dir.iterdir():
                if child.is_dir() and child.name.lower() == low:
                    return child
        return None

    def get_map_meta(self, map_name: str) -> dict[str, Any]:
        mdir = self.get_map_dir(map_name)
        if mdir is not None and (mdir / "meta.json").is_file():
            return json.loads((mdir / "meta.json").read_text(encoding="utf-8"))
        clean = map_name.replace("spaces/", "").strip("/")
        return {
            "space_name": clean,
            "min_x": -9,
            "max_x": 8,
            "min_y": -9,
            "max_y": 8,
            "chunk_size": 100.0,
            "space_width": 1400.0,
            "space_height": 1400.0,
            "zh_name": self.get_map_name_zh(clean),
            "ru_name": clean,
        }

    def get_map_name(self, map_name: str, lang: str = "zh_CN") -> str:
        clean = map_name.replace("spaces/", "").strip("/")
        key = clean.upper()
        code = normalize_lang(lang)
        if code == "zh_CN":
            return self.localization.get("maps_zh", {}).get(key, clean)
        if code == "zh_TW":
            zh = self.localization.get("maps_zh", {}).get(key, clean)
            return to_traditional_zh(zh)
        if code == "ru":
            return self.localization.get("maps_ru", {}).get(key) or self.localization.get("maps_zh", {}).get(key, clean)
        return format_english_map_name(clean)

    def get_map_name_zh(self, map_name: str) -> str:
        return self.get_map_name(map_name, lang="zh_CN")

    def get_battle_type_name(self, game_type: str, lang: str = "zh_CN") -> str:
        code = normalize_lang(lang)
        if code == "ru":
            hit = self.localization.get("battle_types_ru", {}).get(game_type)
            if hit and hit != game_type:
                return hit
            entry = BATTLE_TYPE_I18N.get(game_type)
            if entry and entry.get("ru"):
                return entry["ru"]
            return hit or game_type
        if code == "en":
            entry = BATTLE_TYPE_I18N.get(game_type)
            if entry and entry.get("en"):
                return entry["en"]
            cleaned = re.sub(r"([a-z])([A-Z])", r"\1 \2", game_type).replace("_", " ").strip()
            return cleaned or game_type
        if code == "zh_CN":
            hit = self.localization.get("battle_types_zh", {}).get(game_type)
            if hit and hit != game_type:
                return hit
            entry = BATTLE_TYPE_I18N.get(game_type)
            if entry and entry.get("zh_CN"):
                return entry["zh_CN"]
            return hit or game_type
        # zh_TW
        entry = BATTLE_TYPE_I18N.get(game_type)
        if entry and entry.get("zh_TW"):
            return entry["zh_TW"]
        zh = self.localization.get("battle_types_zh", {}).get(game_type, game_type)
        return to_traditional_zh(zh)

    def get_battle_type_zh(self, game_type: str) -> str:
        return self.get_battle_type_name(game_type, lang="zh_CN")

    def get_scenario_name(self, scenario: str, lang: str = "zh_CN") -> str:
        code = normalize_lang(lang)
        key = scenario.upper()
        if code in ("zh_CN", "zh_TW"):
            zh = self.get_scenario_zh(scenario)
            return to_traditional_zh(zh) if code == "zh_TW" else zh
        if code == "ru":
            scenarios_ru = self.localization.get("scenarios_ru", {})
            if key in scenarios_ru and scenarios_ru[key]:
                return scenarios_ru[key]
            modes_ru = self.localization.get("modes_ru", {})
            prefix = key.split("_")[0]
            if prefix in modes_ru and modes_ru[prefix]:
                return modes_ru[prefix]
            if "DOMINATION" in key:
                return modes_ru.get("DOMINATION") or MODE_I18N["DOMINATION"]["ru"]
            if "STANDARD" in key or "STANDART" in key:
                return modes_ru.get("STANDART") or MODE_I18N["STANDART"]["ru"]
            if "EPICENTER" in key:
                return modes_ru.get("EPICENTER") or MODE_I18N["EPICENTER"]["ru"]
            if "ARMS" in key:
                return modes_ru.get("ARMS_RACE") or MODE_I18N["ARMS_RACE"]["ru"]
            if "AIRSHIP" in key:
                return modes_ru.get("AIRSHIP") or MODE_I18N["AIRSHIP"]["ru"]
            if "CONVOY" in key:
                return scenarios_ru.get("CONVOY") or "Конвой"
            if "ASYMM" in key:
                return scenarios_ru.get("ASYMMETRIC_BATTLE") or "Асимметричный бой"
            return scenario.replace("_", " ").strip().title() or scenario
        # en
        if "DOMINATION" in key:
            return MODE_I18N["DOMINATION"]["en"]
        if "STANDARD" in key or "STANDART" in key:
            return MODE_I18N["STANDART"]["en"]
        if "EPICENTER" in key:
            return MODE_I18N["EPICENTER"]["en"]
        if "ARMS" in key:
            return MODE_I18N["ARMS_RACE"]["en"]
        if "AIRSHIP" in key:
            return MODE_I18N["AIRSHIP"]["en"]
        if "CONVOY" in key:
            return "Convoy"
        if "ASYMM" in key:
            return "Asymmetric Battle"
        return scenario.replace("_", " ").strip().title() or scenario

    def get_scenario_zh(self, scenario: str) -> str:
        scenarios = self.localization.get("scenarios_zh", {})
        key = scenario.upper()
        if key in scenarios:
            return scenarios[key]
        # 常见回退规则（例如 domination_4point -> DOMINATION）
        modes = self.localization.get("modes_zh", {})
        prefix = key.split("_")[0]
        if prefix in modes:
            return modes[prefix]
        if "DOMINATION" in key:
            return modes.get("DOMINATION", "制海权")
        if "STANDARD" in key or "STANDART" in key:
            return modes.get("STANDART", "标准战")
        if "EPICENTER" in key:
            return modes.get("EPICENTER", "震中")
        if "ARMS" in key:
            return modes.get("ARMS_RACE", "军备竞赛")
        return scenario


def _version_tuple(ver: str) -> tuple[int, ...]:
    nums: list[int] = []
    for seg in ver.replace(",", ".").split("."):
        if seg.isdigit():
            nums.append(int(seg))
    return tuple(nums)


def list_synced_versions(data_dir: Path | str = DEFAULT_DATA_DIR) -> list[str]:
    versions_dir = Path(data_dir) / "versions"
    if not versions_dir.is_dir():
        return []
    found = [p.name for p in versions_dir.iterdir() if p.is_dir() and (p / "manifest.json").is_file()]
    return sorted(found, key=_version_tuple, reverse=True)


def load_version_store(
    replay_version: str | None = None,
    data_dir: Path | str = DEFAULT_DATA_DIR,
    lite: bool = False,
) -> VersionDataStore:
    """根据回放版本号加载精确匹配或最近邻的已同步俄服版本数据。

    `lite=True` 供 GUI 列表常驻使用，仅加载舰船与地图名称表，跳过弹药/消耗品/飞机大表以降低常驻内存。
    """
    versions_dir = Path(data_dir) / "versions"
    available = list_synced_versions(data_dir)
    if not available:
        raise FileNotFoundError(
            f"在 {versions_dir} 中未找到任何已同步的俄服客户端数据，请先运行 `korabli-minimap sync`。"
        )

    chosen: str | None = None
    if replay_version:
        target = normalize_short_version(replay_version)
        if target in available:
            chosen = target
        else:
            # 寻找同主次版本或版本号距离最近的可用定义（便于小热修兼容）
            target_t = _version_tuple(target)
            def _dist(v: str) -> tuple[int, int, int]:
                vt = _version_tuple(v)
                a = abs((vt[0] if len(vt) > 0 else 0) - (target_t[0] if len(target_t) > 0 else 0))
                b = abs((vt[1] if len(vt) > 1 else 0) - (target_t[1] if len(target_t) > 1 else 0))
                c = abs((vt[2] if len(vt) > 2 else 0) - (target_t[2] if len(target_t) > 2 else 0))
                return (a, b, c)
            chosen = min(available, key=_dist)
    else:
        chosen = available[0]

    root = versions_dir / chosen
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    ships = json.loads((root / "ships.json").read_text(encoding="utf-8"))
    localization = json.loads((root / "localization.json").read_text(encoding="utf-8"))
    if lite:
        projectiles: dict[str, dict[str, Any]] = {}
        consumables: dict[str, dict[str, Any]] = {}
        aircrafts: dict[str, dict[str, Any]] = {}
        consumable_types_by_id: dict[int, str] = dict(DEFAULT_CONSUMABLE_TYPES)
        ribbon_main_names: dict[int, str] = dict(DEFAULT_RIBBON_MAIN_NAMES)
        subribbon_to_main: dict[int, int] = dict(DEFAULT_SUBRIBBON_TO_MAIN)
        ship_abilities: dict[int, list[list[tuple[str, str]]]] = {}
        consumable_modifiers: dict[int, dict[str, Any]] = {}
    else:
        projectiles = json.loads((root / "projectiles.json").read_text(encoding="utf-8"))
        consumables = json.loads((root / "consumables.json").read_text(encoding="utf-8"))
        ac_file = root / "aircrafts.json"
        aircrafts = json.loads(ac_file.read_text(encoding="utf-8")) if ac_file.is_file() else {}

        consumable_types_by_id = dict(DEFAULT_CONSUMABLE_TYPES)
        ribbon_main_names = dict(DEFAULT_RIBBON_MAIN_NAMES)
        subribbon_to_main = dict(DEFAULT_SUBRIBBON_TO_MAIN)
        ship_abilities = {}
        consumable_modifiers = {}

        cat_file = root / "consumable_catalog.json"
        if cat_file.is_file():
            cat = json.loads(cat_file.read_text(encoding="utf-8"))
            for k, v in (cat.get("consumable_types") or {}).items():
                try:
                    consumable_types_by_id[int(k)] = str(v)
                except (TypeError, ValueError):
                    continue
            ribbons = cat.get("ribbons") or {}
            for k, v in (ribbons.get("main_ribbons") or {}).items():
                try:
                    ribbon_main_names[int(k)] = str(v)
                except (TypeError, ValueError):
                    continue
            for k, v in (ribbons.get("sub_to_main") or {}).items():
                try:
                    subribbon_to_main[int(k)] = int(v)
                except (TypeError, ValueError):
                    continue
            for sid_str, raw_slots in (cat.get("ship_abilities") or {}).items():
                try:
                    sid = int(sid_str)
                except (TypeError, ValueError):
                    continue
                parsed_slots: list[list[tuple[str, str]]] = []
                for slot in raw_slots or ():
                    pairs: list[tuple[str, str]] = []
                    for pair in slot or ():
                        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                            pairs.append((str(pair[0]), str(pair[1])))
                    parsed_slots.append(pairs)
                ship_abilities[sid] = parsed_slots
            for mid_str, mdata in (cat.get("modifiers") or {}).items():
                try:
                    mid = int(mid_str)
                except (TypeError, ValueError):
                    continue
                if isinstance(mdata, dict):
                    consumable_modifiers[mid] = mdata

    return VersionDataStore(
        version=chosen,
        root_dir=root,
        manifest=manifest,
        ships=ships,
        projectiles=projectiles,
        consumables=consumables,
        localization=localization,
        aircrafts=aircrafts,
        consumable_types_by_id=consumable_types_by_id,
        ribbon_main_names=ribbon_main_names,
        subribbon_to_main=subribbon_to_main,
        ship_abilities=ship_abilities,
        consumable_modifiers=consumable_modifiers,
    )
