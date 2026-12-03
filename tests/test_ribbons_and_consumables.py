"""勋带聚合、消耗品状态机、交火伤害明细归因、受限 Pickle 安全解码、v2 HUD 几何/开关与 CLI/i18n 综合单元测试。"""

from __future__ import annotations

import base64
import io
import json
import os
import pickle
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any

import msgpack
import pytest

from korabli_minimap.cli import build_parser
from korabli_minimap.config import RenderConfig
from korabli_minimap.domain.battle_state import (
    CONSUMABLE_STATE_AT_WORK,
    CONSUMABLE_STATE_NO_AMMO,
    CONSUMABLE_STATE_PREPARATION,
    CONSUMABLE_STATE_READY,
    CONSUMABLE_STATE_RELOAD,
    BattleStateMachine,
)
from korabli_minimap.domain.models import ShipDamageEntry
from korabli_minimap.extractor.store import VersionDataStore, load_version_store
from korabli_minimap.i18n import STRINGS, SUPPORTED_LANGUAGES, tr
from korabli_minimap.parser.bw_types import BUILTIN_TYPES, TypeRegistry, UserType
from korabli_minimap.parser.replay_parser import (
    _RestrictedConsumablesUnpickler,
    _decode_consumables_blob,
    _decode_victim_damage_blob,
)
from korabli_minimap.renderer import layers as layers_mod
from korabli_minimap.renderer.icons import GameIconFactory
from korabli_minimap.renderer.layers import (
    CANVAS_H,
    CANVAS_W,
    DAMAGE_CARD_H,
    DAMAGE_CARD_Y,
    KILL_CARD_COMPACT_H,
    KILL_CARD_FULL_H,
    KILL_CARD_Y,
    LEFT_W,
    LEFT_X,
    RIGHT_W,
    RIGHT_X,
    SELF_CARD_H,
    SELF_CARD_Y,
    MinimapFrameRenderer,
)


def _make_store_with_consumables(tmp_path: Path) -> VersionDataStore:
    """构建带精确变体与修饰器定义的合成 VersionDataStore（无磁盘图片依赖）。"""
    return VersionDataStore(
        version="26.12.0",
        root_dir=tmp_path,
        manifest={"version": "26.12.0"},
        ships={
            "4073633616": {
                "id": 4073633616,
                "internal_name": "PFSC211_La_Rochelle",
                "index": "PFSC211",
                "species": "Cruiser",
                "level": 11,
                "nation": "France",
                "default_hp": 81000,
                "zh_name": "拉罗谢尔",
                "ru_name": "La Rochelle",
            },
            "4179539920": {
                "id": 4179539920,
                "internal_name": "PRSC511_Ivan_Grozny",
                "index": "PRSC511",
                "species": "Cruiser",
                "level": 11,
                "nation": "USSR",
                "default_hp": 65000,
                "zh_name": "伊凡雷帝",
                "ru_name": "Иван Грозный",
            },
            "4179539921": {
                "id": 4179539921,
                "internal_name": "PGSB310_Preussen",
                "index": "PGSB310",
                "species": "Battleship",
                "level": 10,
                "nation": "Germany",
                "default_hp": 105800,
                "zh_name": "普鲁士",
                "ru_name": "Preussen",
            },
            "4179539922": {
                "id": 4179539922,
                "internal_name": "PRSD110_Khabarovsk",
                "index": "PRSD110",
                "species": "Destroyer",
                "level": 10,
                "nation": "USSR",
                "default_hp": 22500,
                "zh_name": "哈巴罗夫斯克",
                "ru_name": "Хабаровск",
            },
        },
        projectiles={},
        consumables={
            "3000000001": {
                "id": 3000000001,
                "internal_name": "PCY009_CrashCrewPremium",
                "variants": {
                    "Default": {
                        "consumable_type": "crashCrew",
                        "icon_key": "PCY009_CrashCrewPremium",
                        "work_time": 10.0,
                        "reload_time": 40.0,
                        "preparation_time": 0.0,
                        "num_consumables": -1,
                        "dist_ship_bw": 0.0,
                        "dist_torpedo_bw": 0.0,
                        "radius_bw": 0.0,
                    }
                },
            },
            "3000000002": {
                "id": 3000000002,
                "internal_name": "PCY010_RegenCrewPremium",
                "variants": {
                    "Default": {
                        "consumable_type": "regenCrew",
                        "icon_key": "PCY010_RegenCrewPremium",
                        "work_time": 28.0,
                        "reload_time": 60.0,
                        "preparation_time": 0.0,
                        "num_consumables": 3,
                        "dist_ship_bw": 0.0,
                        "dist_torpedo_bw": 0.0,
                        "radius_bw": 0.0,
                    }
                },
            },
            "3000000003": {
                "id": 3000000003,
                "internal_name": "PCY016_SonarSearchPremium",
                "variants": {
                    "German6km": {
                        "consumable_type": "sonar",
                        "icon_key": "PCY016_SonarSearchPremium",
                        "work_time": 100.0,
                        "reload_time": 120.0,
                        "preparation_time": 0.0,
                        "num_consumables": 3,
                        "dist_ship_bw": 200.0,  # 6.0 km
                        "dist_torpedo_bw": 133.3,
                        "radius_bw": 0.0,
                    }
                },
            },
            "3000000004": {
                "id": 3000000004,
                "internal_name": "PCY020_RLSSearchPremium",
                "variants": {
                    "Soviet12km": {
                        "consumable_type": "rls",
                        "icon_key": "PCY020_RLSSearchPremium",
                        "work_time": 25.0,
                        "reload_time": 90.0,
                        "preparation_time": 0.0,
                        "num_consumables": 3,
                        "dist_ship_bw": 400.0,  # 12.0 km
                        "dist_torpedo_bw": 0.0,
                        "radius_bw": 0.0,
                    }
                },
            },
            "3000000005": {
                "id": 3000000005,
                "internal_name": "PCY015_SpeedBoosterPremium",
                "variants": {
                    "FrenchBoost": {
                        "consumable_type": "speedBoosters",
                        "icon_key": "PCY015_SpeedBoosterPremium",
                        "work_time": 180.0,
                        "reload_time": 90.0,
                        "preparation_time": 15.0,
                        "num_consumables": 3,
                        "dist_ship_bw": 0.0,
                        "dist_torpedo_bw": 0.0,
                        "radius_bw": 0.0,
                    }
                },
            },
            "3000000006": {
                "id": 3000000006,
                "internal_name": "PCY022_ArtilleryBoosterPremium",
                "variants": {
                    "MBRB": {
                        "consumable_type": "artilleryBoosters",
                        "icon_key": "PCY022_ArtilleryBoosterPremium",
                        "work_time": 15.0,
                        "reload_time": 80.0,
                        "preparation_time": 0.0,
                        "num_consumables": 3,
                        "dist_ship_bw": 0.0,
                        "dist_torpedo_bw": 0.0,
                        "radius_bw": 0.0,
                    }
                },
            },
        },
        localization={
            "maps_zh": {"47_SLEEPING_GIANT": "沉睡的渤海湾"},
            "maps_ru": {"47_SLEEPING_GIANT": "Сонный Бохайвань"},
            "battle_types_zh": {"RandomBattle": "随机战"},
            "scenarios_zh": {"DOMINATION_4POINT": "制海权"},
            "modes_zh": {"DOMINATION": "制海权"},
        },
        ship_abilities={
            4073633616: [
                [("PCY009_CrashCrewPremium", "Default")],
                [("PCY010_RegenCrewPremium", "Default")],
                [("PCY016_SonarSearchPremium", "German6km")],
                [("PCY020_RLSSearchPremium", "Soviet12km")],
                [("PCY015_SpeedBoosterPremium", "FrenchBoost")],
                [("PCY022_ArtilleryBoosterPremium", "MBRB")],
            ],
        },
        consumable_modifiers={
            4000000001: {
                "reload_coeff": 0.95,
                "work_coeff_by_type": {"rls": 1.2},
            }
        },
    )


def _base_meta() -> dict[str, Any]:
    return {
        "clientVersionFromExe": "26,12,0,8873943",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "hero",
    }


def _make_sm(store: VersionDataStore) -> BattleStateMachine:
    sm = BattleStateMachine("synthetic.korablireplay", _base_meta(), store, seconds_per_frame=None)
    sm.set_player_vehicle(1001)
    sm.register_roster(
        [
            {
                "vehicle_id": 1001,
                "avatar_id": 1000,
                "account_db_id": 1,
                "team_id": 0,
                "ship_params_id": 4073633616,
                "max_hp": 81000,
                "player_name": "hero",
                "equipped_params_ids": (
                    3000000001,
                    3000000002,
                    3000000003,
                    3000000004,
                    3000000005,
                    3000000006,
                ),
            },
            {
                "vehicle_id": 2001,
                "avatar_id": 2000,
                "account_db_id": 2,
                "team_id": 1,
                "ship_params_id": 4179539920,
                "max_hp": 65000,
                "player_name": "enemy",
            },
        ]
    )
    sm.on_vehicle_create(1001, -50.0, 50.0, 0.5, {"health": 72000, "maxHealth": 81000, "isAlive": 1}, 10.0)
    sm.on_vehicle_create(2001, 150.0, -100.0, 2.0, {"health": 50000, "maxHealth": 65000, "isAlive": 1}, 10.0)
    return sm


def _make_combat_sm(store: VersionDataStore, pov_hp: int = 81000) -> BattleStateMachine:
    """构建多舰交火测试用 BattleStateMachine（含主角 1001 + 友军 1002..1003 + 敌军 2001..2005）。"""
    sm = BattleStateMachine("combat_v2.korablireplay", _base_meta(), store, seconds_per_frame=None)
    sm.set_player_vehicle(1001)
    sm.register_roster(
        [
            {
                "vehicle_id": 1001,
                "avatar_id": 1000,
                "account_db_id": 1,
                "team_id": 0,
                "ship_params_id": 4073633616,
                "max_hp": pov_hp,
                "player_name": "hero",
                "equipped_params_ids": (
                    3000000001,
                    3000000002,
                    3000000003,
                    3000000004,
                    3000000005,
                    3000000006,
                ),
            },
            {
                "vehicle_id": 1002,
                "avatar_id": 10020,
                "account_db_id": 102,
                "team_id": 0,
                "ship_params_id": 4179539921,
                "max_hp": 105800,
                "player_name": "ally_bb",
            },
            {
                "vehicle_id": 1003,
                "avatar_id": 10030,
                "account_db_id": 103,
                "team_id": 0,
                "ship_params_id": 4179539922,
                "max_hp": 22500,
                "player_name": "ally_dd",
            },
            {
                "vehicle_id": 2001,
                "avatar_id": 20010,
                "account_db_id": 201,
                "team_id": 1,
                "ship_params_id": 4179539920,
                "max_hp": 65000,
                "player_name": "enemy_ca1",
            },
            {
                "vehicle_id": 2002,
                "avatar_id": 20020,
                "account_db_id": 202,
                "team_id": 1,
                "ship_params_id": 4179539921,
                "max_hp": 105800,
                "player_name": "enemy_bb",
            },
            {
                "vehicle_id": 2003,
                "avatar_id": 20030,
                "account_db_id": 203,
                "team_id": 1,
                "ship_params_id": 4179539922,
                "max_hp": 22500,
                "player_name": "enemy_dd",
            },
            {
                "vehicle_id": 2004,
                "avatar_id": 20040,
                "account_db_id": 204,
                "team_id": 1,
                "ship_params_id": 4179539920,
                "max_hp": 65000,
                "player_name": "enemy_ca2",
            },
            {
                "vehicle_id": 2005,
                "avatar_id": 20050,
                "account_db_id": 205,
                "team_id": 1,
                "ship_params_id": 4179539921,
                "max_hp": 105800,
                "player_name": "enemy_bb2",
            },
        ]
    )
    sm.on_vehicle_create(1001, -50.0, 50.0, 0.5, {"health": pov_hp, "maxHealth": pov_hp, "isAlive": 1}, 10.0)
    sm.on_vehicle_create(2001, 150.0, -100.0, 2.0, {"health": 65000, "maxHealth": 65000, "isAlive": 1}, 10.0)
    sm.on_vehicle_create(2002, 220.0, -80.0, 2.1, {"health": 105800, "maxHealth": 105800, "isAlive": 1}, 10.0)
    sm.on_vehicle_create(2003, 90.0, -40.0, 1.8, {"health": 22500, "maxHealth": 22500, "isAlive": 1}, 10.0)
    return sm


# =============================================================================
# 1. UserType.fixed_size == -1
# =============================================================================


def test_user_type_fixed_size_is_always_variable() -> None:
    assert UserType(BUILTIN_TYPES["UINT16"]).fixed_size == -1
    assert UserType(BUILTIN_TYPES["VECTOR3"]).fixed_size == -1
    assert UserType(None).fixed_size == -1

    # 校验 XML 解析 USER_TYPE 时同样强制 fixed_size == -1
    reg = TypeRegistry()
    elem = ET.fromstring("<Type>USER_TYPE<Type>UINT16</Type></Type>")
    parsed = reg.parse_type_element(elem, name_hint="TEST_USER_TYPE")
    assert isinstance(parsed, UserType)
    assert parsed.fixed_size == -1


# =============================================================================
# 2. Restricted setConsumables unpickler security
# =============================================================================


def test_decode_consumables_blob_valid_4tuple_and_smoke_5tuple() -> None:
    # 普通 4 元组 + 烟雾(type=7) 5 元组混合列表
    raw_slots = [
        (0, (0, -1, True, 0.0)),
        (7, (1, 2, True, 4.25, 18.0)),
        (13, (2, 1, True, 12.5)),
    ]
    b64_bytes = base64.b64encode(pickle.dumps(raw_slots, protocol=2))

    decoded_bytes = _decode_consumables_blob(b64_bytes)
    assert decoded_bytes == [
        (0, 0, -1, True, 0.0),
        (7, 1, 2, True, 4.25),
        (13, 2, 1, True, 12.5),
    ]

    # 字符串形式 base64 同样兼容
    decoded_str = _decode_consumables_blob(b64_bytes.decode("ascii"))
    assert decoded_str == decoded_bytes

    # 非法或空输入安全返回 None
    assert _decode_consumables_blob(b"") is None
    assert _decode_consumables_blob(b"!!!not-base64!!!") is None
    assert _decode_consumables_blob(None) is None


def test_decode_consumables_blob_rejects_malicious_pickle_payloads(tmp_path: Path) -> None:
    marker_file = tmp_path / "pwned_should_not_exist.txt"

    class _ExploitOsSystem:
        def __reduce__(self) -> tuple[Any, tuple[str]]:
            return (os.system, (f'echo pwned > "{marker_file}"',))

    class _ExploitEval:
        def __reduce__(self) -> tuple[Any, tuple[str]]:
            return (eval, (f'open({str(marker_file)!r}, "w").write("pwned")',))

    for evil_obj in (_ExploitOsSystem(), _ExploitEval()):
        raw_pickle = pickle.dumps(evil_obj, protocol=2)
        with pytest.raises(pickle.UnpicklingError):
            _RestrictedConsumablesUnpickler(io.BytesIO(raw_pickle)).load()

        b64_payload = base64.b64encode(raw_pickle)
        assert _decode_consumables_blob(b64_payload) is None

    assert not marker_file.exists(), "受限反序列化器绝不允许执行外部函数或产生副作用"


# =============================================================================
# 3. VersionDataStore ribbon & consumable resolution
# =============================================================================


def test_store_ribbon_consumable_resolution_and_assetless_fallback(tmp_path: Path) -> None:
    # 资产缺失目录：空 consumable_catalog.json 且无 icons 目录
    ver_dir = tmp_path / "versions" / "26.12.0"
    ver_dir.mkdir(parents=True)
    (ver_dir / "manifest.json").write_text(json.dumps({"version": "26.12.0"}), encoding="utf-8")
    (ver_dir / "ships.json").write_text(json.dumps({}), encoding="utf-8")
    (ver_dir / "localization.json").write_text(json.dumps({}), encoding="utf-8")
    (ver_dir / "projectiles.json").write_text(json.dumps({}), encoding="utf-8")
    (ver_dir / "consumables.json").write_text(json.dumps({}), encoding="utf-8")
    (ver_dir / "consumable_catalog.json").write_text(json.dumps({}), encoding="utf-8")

    store = load_version_store("26.12.0", data_dir=tmp_path, lite=False)

    # 子勋带 -> 主勋带归并
    assert store.resolve_ribbon_main(15) == (0, "RIBBON_MAIN_CALIBER")
    assert store.resolve_ribbon_main(8) == (8, "RIBBON_CITADEL")
    assert store.resolve_ribbon_main(56) == (23, "RIBBON_SUPPORTED")
    assert store.resolve_ribbon_main(999) == (1999, "SUBRIBBON_999")

    # 消耗品类型 ID 映射
    assert store.resolve_consumable_type_name(11) == "sonar"
    assert store.resolve_consumable_type_name(13) == "rls"
    assert store.resolve_consumable_type_name(0) == "crashCrew"
    assert store.resolve_consumable_type_name(9) == "regenCrew"
    assert store.resolve_consumable_type_name(250) == "c_250"

    # 无资产仓库下 resolve_ship_consumable_info 与 GameIconFactory 兜底均不报错
    info = store.resolve_ship_consumable_info(4073633616, (), 13)
    assert info["consumable_type"] == "rls"
    assert info["work_time"] > 0.0
    assert info["reload_time"] > 0.0
    assert info["dist_ship_bw"] > 0.0

    assert not store.icons_dir.exists()
    factory = GameIconFactory(icons_dir=store.icons_dir)
    rib_img = factory.get_ribbon_icon("RIBBON_CITADEL", max_w=69, max_h=28)
    assert rib_img.mode == "RGBA" and rib_img.getbbox() is not None
    cons_ready = factory.get_consumable_icon(info["icon_key"], "rls", size=50, empty=False)
    cons_empty = factory.get_consumable_icon(info["icon_key"], "rls", size=50, empty=True)
    assert cons_ready.size == (50, 50) and cons_ready.getbbox() is not None
    assert cons_empty.size == (50, 50) and cons_empty.getbbox() is not None

    # 含变体与修饰器商店的精确匹配验证
    rich_store = _make_store_with_consumables(tmp_path / "rich")
    rls_mod = rich_store.resolve_ship_consumable_info(4073633616, (3000000004, 4000000001), 13)
    assert rls_mod["dist_ship_bw"] == 400.0
    assert abs(rls_mod["work_time"] - 30.0) < 1e-6    # 25.0 * 1.2
    assert abs(rls_mod["reload_time"] - 85.5) < 1e-6  # 90.0 * 0.95


# =============================================================================
# 4. BattleStateMachine ribbons & consumables lifecycle
# =============================================================================


def test_ribbons_aggregation_preserves_first_appearance_order(tmp_path: Path) -> None:
    store = _make_store_with_consumables(tmp_path)
    sm = _make_sm(store)

    # 先获得装甲区(8)，再获得主炮命中子勋带(14/15/16 -> 主勋带 0)，再获得支援(56 -> 主勋带 23)
    sm.on_ribbons_sync([{"ribbonId": 8, "count": 1}], clock=15.0)
    sm.on_ribbons_sync([{"ribbonId": 14, "count": 3}, {"ribbonId": 15, "count": 5}], clock=16.0)
    sm.on_ribbons_sync([{"ribbonId": 56, "count": 2}], clock=17.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1183}, clock=17.0, time_left_changed=True)

    # 后续更新数量并追加另一个主炮子勋带 16，主勋带顺序绝不可闪烁重排
    sm.on_ribbons_sync(
        [{"ribbonId": 16, "count": 4}, {"ribbonId": 8, "count": 2}, {"ribbonId": 56, "count": 3}],
        clock=25.0,
    )
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1175}, clock=25.0, time_left_changed=True)

    tl = sm.build_timeline()
    assert len(tl.frames) == 2

    f0_ribs = tl.frames[0].self_ribbons
    assert [(r.ribbon_id, r.main_name, r.count) for r in f0_ribs] == [
        (8, "RIBBON_CITADEL", 1),
        (0, "RIBBON_MAIN_CALIBER", 8),
        (23, "RIBBON_SUPPORTED", 2),
    ]

    f1_ribs = tl.frames[1].self_ribbons
    assert [(r.ribbon_id, r.main_name, r.count) for r in f1_ribs] == [
        (8, "RIBBON_CITADEL", 2),
        (0, "RIBBON_MAIN_CALIBER", 12),
        (23, "RIBBON_SUPPORTED", 3),
    ]


def test_set_consumables_before_set_player_vehicle_populates_self_consumables(tmp_path: Path) -> None:
    store = _make_store_with_consumables(tmp_path)
    sm = BattleStateMachine("early_cons.korablireplay", _base_meta(), store, seconds_per_frame=None)

    # 在 set_player_vehicle 和 register_roster 之前先收到 setConsumables
    sm.on_set_consumables(
        1001,
        [
            (0, CONSUMABLE_STATE_READY, -1, True, 0.0),
            (13, CONSUMABLE_STATE_READY, 3, True, 0.0),
        ],
        clock=1.0,
    )
    assert sm.player_vehicle_id == 0

    # 随后才收到名单与玩家绑船包
    sm.register_roster(
        [
            {
                "vehicle_id": 1001,
                "avatar_id": 1000,
                "account_db_id": 1,
                "team_id": 0,
                "ship_params_id": 4073633616,
                "max_hp": 81000,
                "player_name": "hero",
                "equipped_params_ids": (3000000001, 3000000004),
            }
        ]
    )
    sm.set_player_vehicle(1001)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1195}, clock=5.0, time_left_changed=True)

    tl = sm.build_timeline()
    assert len(tl.frames) == 1
    slots = tl.frames[0].self_consumables
    assert len(slots) == 2
    assert slots[0].consumable_type == "crashCrew" and slots[0].icon_key == "PCY009_CrashCrewPremium"
    assert slots[1].consumable_type == "rls" and slots[1].icon_key == "PCY020_RLSSearchPremium"
    assert slots[1].num_uses_left == 3


def test_consumables_full_lifecycle_depletion_interrupt_unlimited_nullified_and_rings(tmp_path: Path) -> None:
    store = _make_store_with_consumables(tmp_path)
    sm = _make_sm(store)

    # 初始化 6 个槽位：损管(0, 无限)、大宝剑(9, 1次用于测耗尽与恢复)、水听(11, 2次)、雷达(13, 2次)、引擎(3, 2次)、主炮装填(5, 2次)
    sm.on_set_consumables(
        1001,
        [
            (0, CONSUMABLE_STATE_READY, -1, True, 0.0),
            (9, CONSUMABLE_STATE_READY, 1, True, 0.0),
            (11, CONSUMABLE_STATE_READY, 2, True, 0.0),
            (13, CONSUMABLE_STATE_READY, 2, True, 0.0),
            (3, CONSUMABLE_STATE_READY, 2, True, 0.0),
            (5, CONSUMABLE_STATE_READY, 2, True, 0.0),
        ],
        clock=10.0,
    )

    def _emit(t: float, tl_sec: int) -> None:
        sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": tl_sec}, clock=t, time_left_changed=True)

    # Frame 0 @ t=10: 全部 READY
    _emit(10.0, 1190)

    # 1. t=20: 开启损管(0, 10s)、雷达(13, 25s)、水听(11, 100s)、引擎(3, 180s)、主炮装填(5, 15s) 与仅剩 1 次的大宝剑(9, 28s)
    sm.on_consumable_used(1001, 0, 10.0, clock=20.0)
    sm.on_consumable_used(1001, 9, 28.0, clock=20.0)
    sm.on_consumable_used(1001, 11, 100.0, clock=20.0)
    sm.on_consumable_used(1001, 13, 25.0, clock=20.0)
    sm.on_consumable_used(1001, 3, 180.0, clock=20.0)
    sm.on_consumable_used(1001, 5, 15.0, clock=20.0)

    # Frame 1 @ t=25: 全部处于 AT_WORK，检查水听/雷达精确半径及非探测类半径为 0.0
    _emit(25.0, 1175)

    # 2. t=30: 中断水听(11) -> 应立即结束 AT_WORK 进入 RELOAD 且立即移除小地图水听环
    sm.on_consumable_interrupted(1001, 11, clock=30.0)
    # Frame 2 @ t=31: 损管(0)已完成(20+10=30)进入 RELOAD(40s -> 70)；水听(11)被中断进入 RELOAD(120s -> 150)且环已消失
    _emit(31.0, 1169)

    # 3. Frame 3 @ t=50: 大宝剑(9)已完成(20+28=48)且 num_uses_left==0 -> NO_AMMO；cooldown_end_clock=48+60=108
    #    雷达(13)已完成(20+25=45) -> RELOAD(90s -> 135)
    _emit(50.0, 1150)

    # 4. t=60: 大宝剑(9)在冷却期内(60 < 108)通过技能/补给 +1 次数 -> 应转入 RELOAD（剩余 48s）
    sm.on_change_consumables_count(1001, [9], +1, clock=60.0)
    # Frame 4 @ t=65: 大宝剑(9) 处于 RELOAD，剩余 108-65 = 43s
    _emit(65.0, 1135)

    # 5. Frame 5 @ t=75: 损管(0) 冷却完成(70s) -> 恢复 READY；同时给引擎(3)设无限，给主炮装填(5)清零
    sm.on_set_unlimited_consumables(1001, [3], clock=75.0)
    sm.on_set_nullified_consumables(1001, [5], clock=75.0)
    _emit(75.0, 1125)

    # 6. 测试冷却结束后恢复次数直接进入 READY：再次消耗大宝剑(9)至 0，等冷却结束后 +1
    #    大宝剑(9) 在 t=108 冷却完毕恢复 READY -> t=110 再次使用(work=28 -> 138, reload=60 -> 198)
    sm.on_consumable_used(1001, 9, 28.0, clock=110.0)
    _emit(140.0, 1060)  # Frame 6 @ t=140: 大宝剑(9) NO_AMMO
    sm.on_change_consumables_count(1001, [9], +1, clock=205.0)  # 205 >= 198 冷却已过
    _emit(206.0, 994)  # Frame 7 @ t=206: 大宝剑(9) 直接 READY

    tl = sm.build_timeline()
    assert len(tl.frames) == 8

    def _slot(frame_idx: int, cid: int) -> Any:
        return next(s for s in tl.frames[frame_idx].self_consumables if s.consumable_type_id == cid)

    # 校验 Frame 0: 全部 READY
    assert _slot(0, 0).state == CONSUMABLE_STATE_READY and _slot(0, 0).num_uses_left == -1
    assert _slot(0, 9).state == CONSUMABLE_STATE_READY and _slot(0, 9).num_uses_left == 1

    # 校验 Frame 1 @ t=25: AT_WORK 状态与精确探测环半径
    s0_f1 = _slot(1, 0)
    assert s0_f1.state == CONSUMABLE_STATE_AT_WORK
    assert abs(s0_f1.time_left - 5.0) < 1e-6 and abs(s0_f1.total_duration - 10.0) < 1e-6
    assert s0_f1.num_uses_left == -1  # 无限次不扣减

    s9_f1 = _slot(1, 9)
    assert s9_f1.state == CONSUMABLE_STATE_AT_WORK and s9_f1.num_uses_left == 0

    rings_f1 = {c.consumable_id: c for c in tl.frames[1].ships[1001].active_consumables}
    assert rings_f1[11].consumable_type == "sonar" and rings_f1[11].radius_bw == 200.0
    assert rings_f1[13].consumable_type == "rls" and rings_f1[13].radius_bw == 400.0
    for non_ring_cid in (0, 9, 3, 5):
        assert rings_f1[non_ring_cid].radius_bw == 0.0

    # 校验 Frame 2 @ t=31: 损管(0)进入 RELOAD，水听(11)中断后立即进入 RELOAD 且探测环移除
    s0_f2 = _slot(2, 0)
    assert s0_f2.state == CONSUMABLE_STATE_RELOAD
    assert abs(s0_f2.time_left - 39.0) < 1e-6 and abs(s0_f2.total_duration - 40.0) < 1e-6

    s11_f2 = _slot(2, 11)
    assert s11_f2.state == CONSUMABLE_STATE_RELOAD
    assert abs(s11_f2.time_left - 119.0) < 1e-6
    rings_f2 = {c.consumable_id: c for c in tl.frames[2].ships[1001].active_consumables}
    assert 11 not in rings_f2  # 中断后小地图水听环立即移除
    assert 13 in rings_f2      # 雷达仍在工作

    # 校验 Frame 3 @ t=50: 大宝剑(9) 耗尽进入 NO_AMMO
    s9_f3 = _slot(3, 9)
    assert s9_f3.state == CONSUMABLE_STATE_NO_AMMO and s9_f3.num_uses_left == 0 and s9_f3.time_left == 0.0

    # 校验 Frame 4 @ t=65: 冷却期内 +1 -> 恢复进入 RELOAD（剩余 43s）
    s9_f4 = _slot(4, 9)
    assert s9_f4.state == CONSUMABLE_STATE_RELOAD and s9_f4.num_uses_left == 1
    assert abs(s9_f4.time_left - 43.0) < 1e-6 and abs(s9_f4.total_duration - 60.0) < 1e-6

    # 校验 Frame 5 @ t=75: 损管(0) 恢复 READY，引擎(3) 无限(-1)，主炮装填(5) 清零(0 + NO_AMMO)
    assert _slot(5, 0).state == CONSUMABLE_STATE_READY and _slot(5, 0).time_left == 0.0
    assert _slot(5, 3).num_uses_left == -1
    assert _slot(5, 5).num_uses_left == 0 and _slot(5, 5).state == CONSUMABLE_STATE_NO_AMMO

    # 校验 Frame 6 & 7: 再次耗尽后在冷却期满(+1)直接进入 READY
    assert _slot(6, 9).state == CONSUMABLE_STATE_NO_AMMO and _slot(6, 9).num_uses_left == 0
    assert _slot(7, 9).state == CONSUMABLE_STATE_READY and _slot(7, 9).num_uses_left == 1 and _slot(7, 9).time_left == 0.0


# =============================================================================
# 5. Victim damage blob decoding & outgoing damage stat state machine
# =============================================================================


def test_decode_victim_damage_blob_zlib_msgpack_and_sanitization() -> None:
    # 1. 标准 zlib + msgpack 字典（含浮点伤害与 0.0 阵亡快照）
    payload = {2001: 18420.75, 2002: 0.0, 2003: 6500.25}
    zblob = zlib.compress(msgpack.packb(payload, use_bin_type=True))
    assert _decode_victim_damage_blob(zblob) == {
        2001: 18420.75,
        2002: 0.0,
        2003: 6500.25,
    }

    # 2. 未压缩原始 msgpack 回退，且过滤 bool / None / 非正 vid / 非数值
    mixed = {
        2001: 5200,
        "2002": "1350.5",
        0: 999.0,
        -7: 500.0,
        True: 100.0,
        2004: False,
        2005: None,
        "bad": 100.0,
        2006: "nan_str",
    }
    raw_mp = msgpack.packb(mixed, use_bin_type=True)
    assert _decode_victim_damage_blob(raw_mp) == {2001: 5200.0, 2002: 1350.5}

    # 3. 空/非法/非字典输入安全返回 None
    assert _decode_victim_damage_blob(None) is None
    assert _decode_victim_damage_blob(b"") is None
    assert _decode_victim_damage_blob("not-bytes") is None
    assert _decode_victim_damage_blob(b"\xff\xfe\xfd\xfc") is None
    assert _decode_victim_damage_blob(zlib.compress(msgpack.packb([1, 2, 3]))) is None


def test_victim_damage_stat_overwrite_zero_filter_and_descending_sort(tmp_path: Path) -> None:
    store = _make_store_with_consumables(tmp_path)
    sm = _make_combat_sm(store)

    # 第一次同步通过 zlib+msgpack 解码直通 state machine：含 0.0 与未排序多目标
    blob1 = zlib.compress(
        msgpack.packb({2001: 12000.4, 2002: 5000.0, 2003: 18500.6, 2004: 0.0}, use_bin_type=True)
    )
    decoded1 = _decode_victim_damage_blob(blob1)
    assert decoded1 is not None
    sm.on_victim_damage_stat(decoded1)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1150}, clock=50.0, time_left_changed=True)

    # 第二次同步：
    # - 2001 覆写更新为 25400.6（不可累加为 37401！）
    # - 2003 收到 0.0 阵亡占位快照，必须忽略，保留原累计 18500.6
    # - 2004 收到 0.4（四舍五入为 0）不展示；2005 与 2002 同为 5000 按 vehicle_id 升序稳定排序
    blob2 = zlib.compress(
        msgpack.packb(
            {2001: 25400.6, 2003: 0.0, 2002: 5000.0, 2004: 0.4, 2005: 5000.0},
            use_bin_type=True,
        )
    )
    decoded2 = _decode_victim_damage_blob(blob2)
    assert decoded2 is not None
    sm.on_victim_damage_stat(decoded2)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1120}, clock=80.0, time_left_changed=True)

    tl = sm.build_timeline()
    assert len(tl.frames) == 2

    assert tl.frames[0].self_damage_dealt == (
        ShipDamageEntry(vehicle_id=2003, damage=18501),
        ShipDamageEntry(vehicle_id=2001, damage=12000),
        ShipDamageEntry(vehicle_id=2002, damage=5000),
    )
    assert tl.frames[1].self_damage_dealt == (
        ShipDamageEntry(vehicle_id=2001, damage=25401),
        ShipDamageEntry(vehicle_id=2003, damage=18501),
        ShipDamageEntry(vehicle_id=2002, damage=5000),
        ShipDamageEntry(vehicle_id=2005, damage=5000),
    )


# =============================================================================
# 6. Incoming damage tracking & same-tick death / battle-end reconciliation
# =============================================================================


def test_incoming_damage_buffering_healing_and_alive_battle_end_reconciliation(tmp_path: Path) -> None:
    store = _make_store_with_consumables(tmp_path)
    sm = BattleStateMachine("alive_reconcile.korablireplay", _base_meta(), store, seconds_per_frame=None)

    # 1. 在 set_player_vehicle / register_roster 之前先收到来袭伤害：主角(1001)应缓存，非主角(2002)应被过滤
    sm.on_vehicle_damages_on_ship(
        1001,
        [{"vehicleID": 2001, "instantDamage": 4000.0, "periodicDamage": 0.0}],
        clock=15.0,
    )
    sm.on_vehicle_damages_on_ship(
        2002,
        [{"vehicleID": 1001, "instantDamage": 9999.0, "periodicDamage": 0.0}],
        clock=15.0,
    )

    sm.register_roster(
        [
            {"vehicle_id": 1001, "avatar_id": 1000, "account_db_id": 1, "team_id": 0, "ship_params_id": 4073633616, "max_hp": 81000, "player_name": "hero"},
            {"vehicle_id": 2001, "avatar_id": 20010, "account_db_id": 201, "team_id": 1, "ship_params_id": 4179539920, "max_hp": 65000, "player_name": "enemy1"},
            {"vehicle_id": 2002, "avatar_id": 20020, "account_db_id": 202, "team_id": 1, "ship_params_id": 4179539921, "max_hp": 105800, "player_name": "enemy2"},
            {"vehicle_id": 2003, "avatar_id": 20030, "account_db_id": 203, "team_id": 1, "ship_params_id": 4179539922, "max_hp": 22500, "player_name": "enemy3"},
        ]
    )
    sm.set_player_vehicle(1001)
    sm.on_vehicle_create(1001, -50.0, 50.0, 0.5, {"health": 81000, "maxHealth": 81000, "isAlive": 1}, 10.0)
    # 对应前述 4000 扣血
    sm.on_vehicle_property(1001, "health", 77000.0, clock=15.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1185}, clock=15.0, time_left_changed=True)

    # 2. 敌舰 2001 造成即时+起火周期伤害共 13500，随后主角维修回血 8500（回血不得抵消 hp_lost！）
    sm.on_vehicle_damages_on_ship(
        1001,
        [{"vehicleID": 2001, "instantDamage": 12000.0, "periodicDamage": 1500.0}],
        clock=40.0,
    )
    sm.on_vehicle_property(1001, "health", 63500.0, clock=40.0)
    sm.on_vehicle_property(1001, "health", 72000.0, clock=60.0)  # 大宝剑回血 +8500

    # 3. 敌舰 2002 命中 22000（receiveShellInfo 后紧跟 receiveDamagesOnShip 消费待归因队列，不得重复计数）
    sm.on_incoming_shell_info(2002, 22000.0, clock=90.0)
    sm.on_vehicle_damages_on_ship(
        1001,
        [{"vehicleID": 2002, "instantDamage": 22000.0, "periodicDamage": 0.0}],
        clock=90.2,
    )
    sm.on_vehicle_property(1001, "health", 50000.0, clock=90.2)

    # 非主角目标的 receiveDamagesOnShip 必须严格忽略
    sm.on_vehicle_damages_on_ship(
        2001,
        [{"vehicleID": 2003, "instantDamage": 8888.0, "periodicDamage": 0.0}],
        clock=95.0,
    )

    # 4. 终局前最后一拍：敌舰 2003 命中 6200（仅收到 shellInfo 与 health 扣血，战斗结束前未再刷新 receiveDamagesOnShip）
    sm.on_incoming_shell_info(2003, 6200.0, clock=119.5)
    sm.on_vehicle_property(1001, "health", 43800.0, clock=119.5)
    sm.on_clock_tick(120.0)
    sm.on_battle_end(120.0)

    tl = sm.build_timeline()
    assert tl.diagnostics["pov_hp_lost"] == 45700.0
    last_taken = tl.frames[-1].self_damage_taken
    assert last_taken == (
        ShipDamageEntry(vehicle_id=2002, damage=22000),
        ShipDamageEntry(vehicle_id=2001, damage=17500),
        ShipDamageEntry(vehicle_id=2003, damage=6200),
    )
    assert sum(e.damage for e in last_taken) == round(tl.diagnostics["pov_hp_lost"])

    # 5. 额外验证：存活终局时未刷新尾帧周期起火 DOT（无 shellInfo 且 killer_vid=0）也能归因到最近周期攻击者
    sm_dot = _make_combat_sm(store, pov_hp=81000)
    sm_dot.on_vehicle_damages_on_ship(
        1001,
        [{"vehicleID": 2001, "instantDamage": 10000.0, "periodicDamage": 1800.0}],
        clock=118.0,
    )
    sm_dot.on_vehicle_property(1001, "health", 69200.0, clock=118.0)
    sm_dot.on_battle_logic_sync({"battleStage": 0, "timeLeft": 2}, clock=118.0, time_left_changed=True)
    # 终局前 1.5s 再跳一次未刷新 DOT -900
    sm_dot.on_vehicle_property(1001, "health", 68300.0, clock=119.5)
    sm_dot.on_clock_tick(120.0)
    sm_dot.on_battle_end(120.0)
    tl_dot = sm_dot.build_timeline()
    assert tl_dot.diagnostics["pov_hp_lost"] == 12700.0
    assert tl_dot.frames[-1].self_damage_taken == (ShipDamageEntry(vehicle_id=2001, damage=12700),)
    assert sum(e.damage for e in tl_dot.frames[-1].self_damage_taken) == round(tl_dot.diagnostics["pov_hp_lost"])


def test_incoming_damage_same_tick_death_killing_salvo_reconciliation(tmp_path: Path) -> None:
    store = _make_store_with_consumables(tmp_path)
    sm = _make_combat_sm(store, pov_hp=81000)

    # 战斗中段：敌舰 2001 累计造成 50000 伤害，主角剩余 31000 HP
    sm.on_vehicle_damages_on_ship(
        1001,
        [{"vehicleID": 2001, "instantDamage": 50000.0, "periodicDamage": 0.0}],
        clock=60.0,
    )
    sm.on_vehicle_property(1001, "health", 31000.0, clock=60.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1140}, clock=60.0, time_left_changed=True)

    # t=120.0 致命齐射同 tick 事件交错：
    # - 2003 命中 9000（receiveShellInfo）
    # - 击杀者 2002 命中两发过量伤害 16000 + 14000 = 30000（超过实际剩余 22000 HP）
    # - on_vehicle_death 先到（延迟至 clock > 120.001 结算），同 tick 随后到达 2003 的 receiveDamagesOnShip
    sm.on_incoming_shell_info(2003, 9000.0, clock=120.0)
    sm.on_incoming_shell_info(2002, 16000.0, clock=120.0)
    sm.on_incoming_shell_info(2002, 14000.0, clock=120.0)
    sm.on_vehicle_property(1001, "health", 0.0, clock=120.0)
    sm.on_vehicle_death(1001, 2002, 17, clock=120.0)
    sm.on_vehicle_damages_on_ship(
        1001,
        [{"vehicleID": 2003, "instantDamage": 9000.0, "periodicDamage": 0.0}],
        clock=120.0,
    )

    # 推进至下一时钟 tick 触发阵亡对账，验证 2003 不重复计入且 2002 按剩余实损 22000 精确截断
    sm.on_clock_tick(121.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1079}, clock=121.0, time_left_changed=True)
    sm.on_battle_end(125.0)

    tl = sm.build_timeline()
    assert tl.diagnostics["pov_hp_lost"] == 81000.0
    taken_after_death = tl.frames[1].self_damage_taken
    assert taken_after_death == (
        ShipDamageEntry(vehicle_id=2001, damage=50000),
        ShipDamageEntry(vehicle_id=2002, damage=22000),
        ShipDamageEntry(vehicle_id=2003, damage=9000),
    )
    assert sum(e.damage for e in taken_after_death) == round(tl.diagnostics["pov_hp_lost"])
    assert tl.frames[-1].self_damage_taken == taken_after_death

    # 补充验证：若阵亡时缺失 health=0 属性包，对账仍自动补齐 last_health -> 0.0 并精确平账
    sm2 = _make_combat_sm(store, pov_hp=50000)
    sm2.on_vehicle_damages_on_ship(
        1001,
        [{"vehicleID": 2001, "instantDamage": 30000.0, "periodicDamage": 0.0}],
        clock=80.0,
    )
    sm2.on_vehicle_property(1001, "health", 20000.0, clock=80.0)
    sm2.on_incoming_shell_info(2003, 8000.0, clock=150.0)
    sm2.on_incoming_shell_info(2002, 12000.0, clock=150.0)
    sm2.on_vehicle_death(1001, 2002, 17, clock=150.0)
    sm2.on_clock_tick(151.0)
    sm2.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1049}, clock=151.0, time_left_changed=True)
    tl2 = sm2.build_timeline()
    assert tl2.diagnostics["pov_hp_lost"] == 50000.0
    assert tl2.frames[-1].self_damage_taken == (
        ShipDamageEntry(vehicle_id=2001, damage=30000),
        ShipDamageEntry(vehicle_id=2002, damage=12000),
        ShipDamageEntry(vehicle_id=2003, damage=8000),
    )
    assert sum(e.damage for e in tl2.frames[-1].self_damage_taken) == round(tl2.diagnostics["pov_hp_lost"])


def test_incoming_damage_fatal_fire_dot_reconciliation(tmp_path: Path) -> None:
    store = _make_store_with_consumables(tmp_path)
    sm = _make_combat_sm(store, pov_hp=81000)

    # 2001 打掉 74000，2002 起火烧掉 5800，剩余 1200 HP
    sm.on_vehicle_damages_on_ship(
        1001,
        [
            {"vehicleID": 2001, "instantDamage": 70000.0, "periodicDamage": 4000.0},
            {"vehicleID": 2002, "instantDamage": 0.0, "periodicDamage": 5800.0},
        ],
        clock=195.0,
    )
    sm.on_vehicle_property(1001, "health", 1200.0, clock=195.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1005}, clock=195.0, time_left_changed=True)

    # t=200.0 致命起火 DOT（death_reason=6，无任何 receiveShellInfo 与末次 receiveDamagesOnShip）
    sm.on_vehicle_property(1001, "health", 0.0, clock=200.0)
    sm.on_vehicle_death(1001, 2002, 6, clock=200.0)
    sm.on_clock_tick(201.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 999}, clock=201.0, time_left_changed=True)
    sm.on_battle_end(205.0)

    tl = sm.build_timeline()
    assert tl.diagnostics["pov_hp_lost"] == 81000.0
    last_taken = tl.frames[-1].self_damage_taken
    assert last_taken == (
        ShipDamageEntry(vehicle_id=2001, damage=74000),
        ShipDamageEntry(vehicle_id=2002, damage=7000),
    )
    assert sum(e.damage for e in last_taken) == round(tl.diagnostics["pov_hp_lost"])


# =============================================================================
# 7. v2 HUD geometry, 3 toggles × 4 languages, worker parity, CLI & i18n
# =============================================================================


def test_v2_hud_geometry_three_toggles_four_languages_worker_parity_cli_and_no_numpy(tmp_path: Path) -> None:
    # v2 几何常量校验（左下统一主角面板 688..1068 + 右下击杀 248/380 + 右底伤害明细 946..1068）
    assert SELF_CARD_Y == 688
    assert SELF_CARD_H == 380
    assert DAMAGE_CARD_Y == 946
    assert DAMAGE_CARD_H == 122
    assert KILL_CARD_Y == 688
    assert KILL_CARD_COMPACT_H == 248
    assert KILL_CARD_FULL_H == 380
    assert SELF_CARD_Y + SELF_CARD_H == DAMAGE_CARD_Y + DAMAGE_CARD_H == KILL_CARD_Y + KILL_CARD_FULL_H == 1068
    assert not hasattr(layers_mod, "RIBBON_CARD_Y")
    assert not hasattr(layers_mod, "RIBBON_CARD_H")

    store = _make_store_with_consumables(tmp_path)
    sm = _make_combat_sm(store, pov_hp=81000)

    # 构造包含全部 5 种状态（READY / AT_WORK / RELOAD / NO_AMMO / PREPARATION）的消耗品与 14 类主勋带
    sm.on_set_consumables(
        1001,
        [
            (0, CONSUMABLE_STATE_READY, -1, True, 0.0),
            (9, CONSUMABLE_STATE_AT_WORK, 2, True, 5.0),
            (11, CONSUMABLE_STATE_READY, 2, True, 0.0),
            (5, CONSUMABLE_STATE_RELOAD, 1, True, 20.0),
            (13, CONSUMABLE_STATE_NO_AMMO, 0, True, 0.0),
            (3, CONSUMABLE_STATE_PREPARATION, 3, True, 2.0),
        ],
        clock=30.0,
    )
    # 激活水听(11)以同时验证小地图水听环绘制与 AT_WORK 槽位
    sm.on_consumable_used(1001, 11, 80.0, clock=31.0)

    # 14 个不同主勋带（触发融合主角面板底部连贯勋带区）
    sub_ids_14 = [15, 1, 20, 3, 4, 5, 6, 7, 8, 12, 13, 18, 25, 56]
    sm.on_ribbons_sync(
        [{"ribbonId": sid, "count": idx + 1} for idx, sid in enumerate(sub_ids_14)],
        clock=35.0,
    )

    # 注入多艘战舰的造成伤害 & 承受伤害，填满右底双列交火明细表
    sm.on_victim_damage_stat({2002: 42300.0, 2001: 28900.0, 2003: 15200.0, 2004: 8400.0, 2005: 3200.0})
    sm.on_vehicle_damages_on_ship(
        1001,
        [
            {"vehicleID": 2002, "instantDamage": 18500.0, "periodicDamage": 2400.0},
            {"vehicleID": 2001, "instantDamage": 11200.0, "periodicDamage": 0.0},
            {"vehicleID": 2003, "instantDamage": 6800.0, "periodicDamage": 1100.0},
            {"vehicleID": 2004, "instantDamage": 3100.0, "periodicDamage": 0.0},
        ],
        clock=34.0,
    )
    sm.on_vehicle_property(1001, "health", 37900.0, clock=34.0)

    # 注入 9 条击杀播报（使 show_damage_log=True 展示 7 行紧凑态，False 扩展至 380px 并显示全部 9 行）
    kill_pairs = [
        (2001, 1002, 17),
        (2002, 1001, 17),
        (2003, 1003, 3),
        (2004, 1001, 6),
        (2005, 1002, 17),
        (1002, 2001, 17),
        (1003, 2002, 3),
        (2001, 1001, 17),
        (2003, 1002, 6),
    ]
    for idx, (victim, killer, reason) in enumerate(kill_pairs):
        sm.on_vehicle_death(victim, killer, reason, clock=20.0 + idx)

    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1165}, clock=35.0, time_left_changed=True)
    tl = sm.build_timeline()
    frame = tl.frames[0]
    assert len(frame.self_ribbons) == 14
    assert len(frame.self_consumables) == 6
    assert len(frame.self_damage_dealt) == 5
    assert len(frame.self_damage_taken) == 4
    assert len(frame.kills) == 9
    states_present = {s.state for s in frame.self_consumables}
    assert states_present == {
        CONSUMABLE_STATE_READY,
        CONSUMABLE_STATE_AT_WORK,
        CONSUMABLE_STATE_RELOAD,
        CONSUMABLE_STATE_NO_AMMO,
        CONSUMABLE_STATE_PREPARATION,
    }

    self_box = (LEFT_X, SELF_CARD_Y, LEFT_X + LEFT_W, SELF_CARD_Y + SELF_CARD_H)
    dmg_box = (RIGHT_X, DAMAGE_CARD_Y, RIGHT_X + RIGHT_W, DAMAGE_CARD_Y + DAMAGE_CARD_H)
    kill_expand_seam = (RIGHT_X, KILL_CARD_Y + KILL_CARD_COMPACT_H, RIGHT_X + RIGHT_W, DAMAGE_CARD_Y)

    # 四语 i18n.STRINGS 全量校验 + 3 独立开关渲染/像素差异/KILL_CARD 高度自适应 + clone_for_worker 逐字节一致
    required_i18n_keys = (
        "hud_dmglog_dealt",
        "hud_dmglog_taken",
        "hud_dmglog_empty",
        "chk_damage_log",
        "chk_ribbons",
        "chk_consumables",
        "hud_ribbons_empty",
        "hud_consumables_empty",
    )
    assert [code for code, _ in SUPPORTED_LANGUAGES] == ["zh_CN", "zh_TW", "ru", "en"]

    for code, _native in SUPPORTED_LANGUAGES:
        lang_table = STRINGS[code]
        for key in required_i18n_keys:
            assert key in lang_table and lang_table[key].strip() != ""
            assert tr(code, key) == lang_table[key]
            assert tr(code, key) != key
        assert "hud_ribbons_title" in lang_table
        assert tr(code, "hud_ribbons_title", n=14) != "hud_ribbons_title"

        def _render_and_verify_clone(
            show_ribbons: bool, show_consumables: bool, show_damage_log: bool
        ) -> tuple[MinimapFrameRenderer, Any]:
            cfg = RenderConfig(
                language=code,
                show_ribbons=show_ribbons,
                show_consumables=show_consumables,
                show_damage_log=show_damage_log,
            )
            ren = MinimapFrameRenderer(tl, store, cfg)
            clone = ren.clone_for_worker()
            img = ren.render_frame(frame)
            img_clone = clone.render_frame(frame)
            assert img.size == (CANVAS_W, CANVAS_H) and img.mode == "RGB"
            assert img.tobytes() == img_clone.tobytes()
            return ren, img

        ren_all_on, img_all_on = _render_and_verify_clone(True, True, True)
        ren_no_dmg, img_no_dmg = _render_and_verify_clone(True, True, False)
        ren_no_rib, img_no_rib = _render_and_verify_clone(False, True, True)
        ren_no_cons, img_no_cons = _render_and_verify_clone(True, False, True)
        ren_all_off, img_all_off = _render_and_verify_clone(False, False, False)

        # KILL_CARD 高度在 show_damage_log 切换时精确在 248 与 380 之间扩展/收缩
        assert ren_all_on._kill_card_h == KILL_CARD_COMPACT_H == 248
        assert ren_all_on._damage_bg_rgb is not None
        assert ren_no_dmg._kill_card_h == KILL_CARD_FULL_H == 380
        assert ren_no_dmg._damage_bg_rgb is None
        assert ren_all_off._kill_card_h == KILL_CARD_FULL_H == 380

        # 1) show_damage_log 开关：影响右底 DAMAGE_CARD 与 936..946 接缝（KILL_CARD 向下扩展），但不影响左下 SELF_CARD
        assert img_all_on.crop(dmg_box).tobytes() != img_no_dmg.crop(dmg_box).tobytes()
        assert img_all_on.crop(kill_expand_seam).tobytes() != img_no_dmg.crop(kill_expand_seam).tobytes()
        assert img_all_on.crop(self_box).tobytes() == img_no_dmg.crop(self_box).tobytes()

        # 2) show_ribbons 与 show_consumables 独立切换：4 种组合在 SELF_CARD 内两两互不相同，且不影响右底 DAMAGE_CARD
        self_bytes_4 = {
            img_all_on.crop(self_box).tobytes(),
            img_no_rib.crop(self_box).tobytes(),
            img_no_cons.crop(self_box).tobytes(),
            img_all_off.crop(self_box).tobytes(),
        }
        assert len(self_bytes_4) == 4
        assert img_all_on.crop(dmg_box).tobytes() == img_no_rib.crop(dmg_box).tobytes()
        assert img_all_on.crop(dmg_box).tobytes() == img_no_cons.crop(dmg_box).tobytes()
        assert img_all_on.crop(dmg_box).tobytes() != img_all_off.crop(dmg_box).tobytes()

    # CLI 参数解析验证（默认开启，支持独立关闭 --no-ribbons / --no-consumables / --no-damage-log）
    parser = build_parser()
    args_default = parser.parse_args(["render", "sample.korablireplay"])
    assert args_default.no_ribbons is False
    assert args_default.no_consumables is False
    assert args_default.no_damage_log is False

    args_dmg_off = parser.parse_args(["render", "sample.korablireplay", "--no-damage-log"])
    assert args_dmg_off.no_damage_log is True
    assert args_dmg_off.no_ribbons is False
    assert args_dmg_off.no_consumables is False

    args_all_off = parser.parse_args(
        ["render", "sample.korablireplay", "--no-ribbons", "--no-consumables", "--no-damage-log"]
    )
    assert args_all_off.no_ribbons is True
    assert args_all_off.no_consumables is True
    assert args_all_off.no_damage_log is True

    default_cfg = RenderConfig()
    assert default_cfg.show_ribbons is True
    assert default_cfg.show_consumables is True
    assert default_cfg.show_damage_log is True

    # 长期内存红线：严禁引入 numpy 或 imageio
    assert "numpy" not in sys.modules
    assert "imageio" not in sys.modules
