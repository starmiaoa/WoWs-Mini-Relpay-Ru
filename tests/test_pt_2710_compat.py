"""Lesta 27.1.0 / PT 测试服协议与资产适配专项回归测试。"""

from __future__ import annotations

import io
import struct
import types
import zlib
from pathlib import Path

import msgpack
import pytest
from PIL import Image

from korabli_minimap.domain.battle_state import DEATH_REASON_ZH, BattleStateMachine
from korabli_minimap.extractor.client_locator import (
    KorabliClientInfo,
    _classify_channel,
    _is_lesta_korabli_client,
)
from korabli_minimap.extractor.game_params import classify_aircraft_minimap_icon
from korabli_minimap.extractor.idx_vfs import KorabliVFS, _decompress_isfp_comp7
from korabli_minimap.extractor.store import VersionDataStore
from korabli_minimap.i18n import DEATH_REASON_I18N, format_english_map_name
from korabli_minimap.parser.entity_defs import EntityDefinitions
from korabli_minimap.parser.replay_parser import _extract_roster_from_0x1d
from korabli_minimap.renderer.icons import DEATH_ID_TO_FRAG_ICON
from korabli_minimap.replay_catalog import parse_replay_item


def test_isfp_comp7_multichunk_uncompressed_and_live_pt_dds() -> None:
    """验证 ISFP comp_type=7 分块头解析，并在本机存在 27.1.0 PT 客户端时验证 Oodle DDS 真机解码。"""
    # 合成双块未压缩回退分块（c_sz == want）
    chunk1 = b"A" * 64
    chunk2 = b"B" * 30
    payload_body = chunk1 + chunk2
    hdr_size = 48 + 4 * 2  # 56, data_base = 8 + 56 = 64
    header = struct.pack("<QIIQQII", hdr_size, 13, 1, len(payload_body), len(payload_body), 2, 64)
    header += b"\x00" * (56 - len(header))
    header += struct.pack("<2I", len(chunk1), len(chunk2))
    assert _decompress_isfp_comp7(header + payload_body, len(payload_body)) == payload_body

    # 若本机存在 27.1.0 PT 客户端，实测真实 Oodle 压缩消耗品 DDS 解码与 CRC32 校验
    pt_idx = Path(r"D:\Games\Korabli_PT\bin\8875232\idx")
    pt_pkg = Path(r"D:\Games\Korabli_PT\res_packages")
    if pt_idx.is_dir() and pt_pkg.is_dir():
        vfs = KorabliVFS(pt_idx, pt_pkg, idx_filter=["gui.idx"])
        dds_bytes = vfs.read_bytes("gui/consumables_dds_scale/consumable_PCY009_CrashCrewPremium.dds", verify_crc=True)
        with Image.open(io.BytesIO(dds_bytes)) as im:
            assert im.size == (120, 120)
            assert im.convert("RGBA").mode == "RGBA"


def test_0x1d_2710_humans_missions_shift_and_bots_stream() -> None:
    """验证 27.1.0 完整 5 段 0x1d 帧：真人 key 31 missions 偏移修复 + Stream #2 机器人全量解析。"""
    human = [
        [0, 264336006],
        [3, 228150],
        [8, "HAZE"],
        [9, {"paramsId": 1, "learnedSkills": [[]]}],
        [11, {"KILLS": [0, 100], "VICTORIES": [0, 50]}],
        [15, 1610741615],
        [28, 6],
        [30, 52250],  # maxHealth
        [31, {0: [["MKDEV-263956_chain01_q01"]], 1: [["PCQT655"]]}],  # 27.1.0 新增 missions 字典
        [32, "wo_shi_luo_li_kong__RU"],  # name
        [33, {"playerModeType": 0, "observedTeamId": 1}],
        [34, 0],
        [37, "RPT"],
        [38, {"hull": "A_Hull"}],
        [39, msgpack.ExtType(3, b"cfg_human")],
        [40, 228151],
        [41, 4181702480],
        [42, 4181702480],
        [43, 1],
    ]
    bot = [
        [0, -268406725],
        [7, ""],
        [8, {"paramsId": 2, "learnedSkills": [[]]}],
        [10, None],
        [14, 268406725],  # bot chat_sender_id
        [24, 47050],      # bot maxHealth (ext_key - 4)
        [25, "Bot_Tester"],  # bot name (ext_key - 3)
        [26, "RPT"],
        [27, {"hull": "A_Hull"}],
        [28, msgpack.ExtType(3, b"cfg_bot")],
        [29, 228152],
        [30, 4075730736],
        [31, 4075730736],
        [32, 0],
    ]

    streams = [
        {0: None, 1: None},  # #0 preBattlesInfo
        [human],             # #1 playersStates
        [bot],               # #2 botsStates
        [],                  # #3 observersStates
        [],                  # #4 buildings
    ]
    buf = bytearray(struct.pack("<QB", 1234567890, 0))
    for st in streams:
        comp = zlib.compress(msgpack.packb(st, use_bin_type=True))
        buf.extend(struct.pack("<I", len(comp)))
        buf.extend(comp)

    roster = _extract_roster_from_0x1d(bytes(buf))
    assert len(roster) == 2

    h_item = next(r for r in roster if r["vehicle_id"] == 228151)
    assert h_item["max_hp"] == 52250
    assert h_item["player_name"] == "wo_shi_luo_li_kong__RU"
    assert h_item["chat_sender_id"] == 1610741615
    assert h_item["clan_tag"] == "HAZE"
    assert h_item["is_bot"] is False

    b_item = next(r for r in roster if r["vehicle_id"] == 228152)
    assert b_item["account_db_id"] == -268406725
    assert b_item["max_hp"] == 47050
    assert b_item["player_name"] == "Bot_Tester"
    assert b_item["chat_sender_id"] == 268406725
    assert b_item["team_id"] == 0
    assert b_item["is_bot"] is True


def test_entity_defs_appends_component_client_methods(tmp_path: Path) -> None:
    """验证 components.xml + component_defs/*.def 按声明顺序追加组件 ClientMethods 且不偏移基础方法 ID。"""
    (tmp_path / "entities.xml").write_text(
        "<root><ClientServerEntities><Avatar/></ClientServerEntities></root>", encoding="utf-8"
    )
    (tmp_path / "Avatar.def").write_text(
        "<root><Properties/><ClientMethods>"
        "<onBattleEnd/>"
        "<receiveMsg><Arg>STRING</Arg></receiveMsg>"
        "</ClientMethods></root>",
        encoding="utf-8",
    )
    (tmp_path / "components.xml").write_text(
        "<root><AvatarMatchmakerComponent/><MotivatorComponent/></root>", encoding="utf-8"
    )
    cdir = tmp_path / "component_defs"
    cdir.mkdir()
    (cdir / "AvatarMatchmakerComponent.def").write_text(
        "<root><ofEntity><Avatar/></ofEntity><ClientMethods>"
        "<onEnter><Args><desc>STRING</desc></Args></onEnter>"
        "<onLeave><Args><reason>UINT8</reason></Args></onLeave>"
        "</ClientMethods></root>",
        encoding="utf-8",
    )
    (cdir / "MotivatorComponent.def").write_text(
        "<root><ofEntity><Avatar/></ofEntity><ClientMethods>"
        "<receiveInBattleProgress><Arg>BLOB</Arg></receiveInBattleProgress>"
        "</ClientMethods></root>",
        encoding="utf-8",
    )

    defs = EntityDefinitions(tmp_path)
    av = defs.get_by_name("Avatar")
    assert av is not None
    # 基础方法按 wire-size 排序：0=onBattleEnd, 1=receiveMsg
    assert [m.name for m in av.client_methods[:2]] == ["onBattleEnd", "receiveMsg"]
    # 组件方法保持 components.xml 及声明顺序追加：2=onEnter, 3=onLeave, 4=receiveInBattleProgress
    assert [m.name for m in av.client_methods[2:]] == ["onEnter", "onLeave", "receiveInBattleProgress"]
    assert av.get_method(3).decode_args(b"\x02") == [2]


def test_classify_aircraft_2710_patrol_and_interceptor() -> None:
    """验证 27.1.0 法系航母巡逻轰炸机、巡逻战斗机与支援拦截机的小地图图标映射。"""
    params = {
        "HE_BOMB": types.SimpleNamespace(ammoType="HE", typeinfo=types.SimpleNamespace(species="Bomb"), isDeepWater=False),
        "HE_ROCKET": types.SimpleNamespace(ammoType="HE", typeinfo=types.SimpleNamespace(species="Rocket"), isDeepWater=False),
    }

    patrol_db = types.SimpleNamespace(
        typeinfo=types.SimpleNamespace(species="Dive"),
        planeSubtype=["airsupport", "patrol"],
        bombName="HE_BOMB",
    )
    assert classify_aircraft_minimap_icon(patrol_db, params) == ("airsupport_bomber_he_patrol", False, True)

    patrol_fighter = types.SimpleNamespace(
        typeinfo=types.SimpleNamespace(species="Fighter"),
        planeSubtype=["airsupport", "patrol"],
        bombName="HE_ROCKET",
    )
    assert classify_aircraft_minimap_icon(patrol_fighter, params) == ("airsupport_fighter_he_patrol", False, True)

    interceptor = types.SimpleNamespace(
        typeinfo=types.SimpleNamespace(species="Fighter"),
        planeSubtype=["airsupport", "interceptor"],
        bombName="",
    )
    assert classify_aircraft_minimap_icon(interceptor, params) == ("airsupport_fighter_upgrade", False, True)

    legacy_as_fighter = types.SimpleNamespace(
        typeinfo=types.SimpleNamespace(species="Fighter"),
        planeSubtype=["airsupport"],
        bombName="",
    )
    assert classify_aircraft_minimap_icon(legacy_as_fighter, params) == ("consumables_fighter", True, True)


def test_death_reason_alignment_with_lesta_battle_xml() -> None:
    """验证击沉方式映射对齐 Lesta battle.xml（特别守卫 9=进水、14=火箭、30..33=副炮）。"""
    assert DEATH_REASON_ZH[9] == "进水"
    assert DEATH_ID_TO_FRAG_ICON[9] == "icon_frag_flood.png"
    assert DEATH_REASON_I18N[9]["en"] == "Flood"

    assert DEATH_REASON_ZH[14] == "火箭"
    assert DEATH_ID_TO_FRAG_ICON[14] == "icon_frag_rocket.png"
    assert DEATH_REASON_I18N[14]["en"] == "Rocket"

    for sec_id in (2, 30, 31, 32, 33):
        assert DEATH_REASON_ZH[sec_id] == "副炮"
        assert DEATH_ID_TO_FRAG_ICON[sec_id] == "icon_frag_atba.png"
        assert DEATH_REASON_I18N[sec_id]["zh_CN"] == "副炮"


def test_client_locator_rpt_and_r01_map_support(tmp_path: Path) -> None:
    """验证 MK.RPT.PRODUCTION 归类为 PT 测试服及 r01_military_navigation 文件名与英文地图名解析。"""
    ch, ch_zh = _classify_channel(Path(r"D:\Games\MyCustomFolder"), "MK.RPT.PRODUCTION")
    assert (ch, ch_zh) == ("pt", "PT测试服")

    dummy_info = KorabliClientInfo(
        game_dir=Path(r"D:\Games\MyCustomFolder"),
        full_version="27.1.0.0.8875232",
        short_version="27.1.0",
        build="8875232",
        publisher="other",
        game_id="MK.RPT.PRODUCTION",
        bin_dir=tmp_path,
        idx_dir=tmp_path,
        pkg_dir=tmp_path,
        res_dir=tmp_path,
        mods_dir=tmp_path,
        res_mods_dir=tmp_path,
        lk_mods_dir=tmp_path,
    )
    assert _is_lesta_korabli_client(dummy_info) is True

    assert format_english_map_name("r01_military_navigation") == "Counterattack"
    assert format_english_map_name("s09_custom_event") == "Custom Event"

    p_fake = tmp_path / "20261212_202913_PRSD110-Pr_24_Khabarovsk_r01_military_navigation.korablireplay"
    p_fake.write_bytes(b"")
    item = parse_replay_item(p_fake, lang="en")
    assert item.ship_index == "PRSD110"
    assert item.map_space == "r01_military_navigation"
    assert item.map_display == "Counterattack"


def test_french_cv_patrol_and_interceptor_wards(tmp_path: Path) -> None:
    """验证 27.1.0 法系航母巡逻攻击圈 (wardTypes=64) 与支援拦截圈 (wardTypes=12) 正常记录且排除烟雾/纯侦察圈。"""
    store = VersionDataStore(
        version="27.1.0",
        root_dir=tmp_path,
        manifest={},
        ships={},
        projectiles={},
        consumables={},
        localization={},
    )
    sm = BattleStateMachine("test.korablireplay", {"mapName": "spaces/23_Shards"}, store)
    sm.on_ward_add(101, {"wardShape": 0, "wardTypes": 2, "position": (10.0, 0.0, 20.0), "wardSize": (0.0, 100.0), "teamId": 0, "timeRemaining": 60.0}, clock=10.0)
    sm.on_ward_add(102, {"wardShape": 0, "wardTypes": 12, "position": (30.0, 0.0, 40.0), "wardSize": (0.0, 80.0), "teamId": 0, "timeRemaining": 3.0}, clock=10.0)
    sm.on_ward_add(103, {"wardShape": 0, "wardTypes": 64, "position": (50.0, 0.0, 60.0), "wardSize": (0.0, 80.0), "teamId": 1, "timeRemaining": 11.0}, clock=10.0)
    sm.on_ward_add(104, {"wardShape": 1, "wardTypes": 2, "position": (0.0, 0.0, 0.0), "wardSize": (50.0, 50.0), "teamId": 0, "timeRemaining": 30.0}, clock=10.0)
    sm.on_ward_add(105, {"wardShape": 0, "wardTypes": 8, "position": (0.0, 0.0, 0.0), "wardSize": (0.0, 80.0), "teamId": 0, "timeRemaining": 30.0}, clock=10.0)

    assert sorted(sm.fighter_wards.keys()) == [101, 102, 103]
    assert sm.fighter_wards[102].expires_clock == pytest.approx(14.5)


def test_magenta_placeholder_consumable_icon_is_skipped(tmp_path: Path) -> None:
    """验证渲染器严格跳过莱斯塔 #FF00D0 纯洋红占位图，自动回退至有效官方图标或矢量兜底。"""
    from korabli_minimap.renderer.icons import GameIconFactory, is_solid_placeholder_image

    cons_dir = tmp_path / "consumables"
    cons_dir.mkdir(parents=True)

    # 1. 构造莱斯塔典型 #FF00D0 纯洋红缺失占位图（PCY008_SonarSearch / PCY045_Hydrophone）
    magenta = Image.new("RGBA", (120, 120), (255, 0, 208, 255))
    assert is_solid_placeholder_image(magenta) is True
    magenta.save(cons_dir / "consumable_PCY008_SonarSearch_0.png")
    magenta.save(cons_dir / "consumable_PCY045_Hydrophone_0.png")

    # 2. 构造合法非纯色 PCY016_SonarSearchPremium 贴图
    valid_sonar = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    valid_sonar.putpixel((60, 60), (139, 255, 255, 255))
    valid_sonar.putpixel((40, 40), (30, 180, 210, 255))
    assert is_solid_placeholder_image(valid_sonar) is False
    valid_sonar.save(cons_dir / "consumable_PCY016_SonarSearchPremium_0.png")

    fac = GameIconFactory(icons_dir=tmp_path)
    # 请求 PCY008_SonarSearch (洋红占位) 时，应跳过并自动落到同类型合法 PCY016_SonarSearchPremium
    sonar_ic = fac.get_consumable_icon("PCY008_SonarSearch", "sonar", size=48)
    assert is_solid_placeholder_image(sonar_ic) is False
    assert sonar_ic.getpixel((24, 24))[:3] != (255, 0, 208)

    # 请求 PCY045_Hydrophone (洋红占位且无同类官方替代图) 时，应跳过并渲染非洋红矢量兜底
    hydro_ic = fac.get_consumable_icon("PCY045_Hydrophone", "hydrophone", size=48)
    assert is_solid_placeholder_image(hydro_ic) is False
    assert hydro_ic.getpixel((24, 24))[:3] != (255, 0, 208)


def test_real_pt_2710_replays_if_present() -> None:
    """若本机存在已同步的 27.1.0 数据与 PT 测试服回放，校验全员解析（含机器人）、零报错及消耗品图标完整。"""
    from korabli_minimap.config import DEFAULT_DATA_DIR
    from korabli_minimap.extractor.store import list_synced_versions
    from korabli_minimap.parser import parse_replay

    pt_replays_dir = Path(r"D:\Games\Korabli_PT\replays")
    if "27.1.0" not in list_synced_versions(DEFAULT_DATA_DIR) or not pt_replays_dir.is_dir():
        return
    replays = sorted(p for p in pt_replays_dir.glob("*.korablireplay") if p.name.lower() != "temp.korablireplay")
    if not replays:
        return

    # 抽检 2 场（1 场法系航母 + 1 场 r01_military_navigation 巡洋）兼顾速度与覆盖率
    picked: list[Path] = []
    for pred in (lambda p: "PFSA" in p.name, lambda p: "r01_military_navigation" in p.name):
        hit = next((p for p in replays if pred(p) and p not in picked), None)
        if hit is not None:
            picked.append(hit)
    if not picked:
        picked = replays[:1]

    for rp in picked:
        tl, st = parse_replay(rp, data_dir=DEFAULT_DATA_DIR)
        assert tl.short_version == "27.1.0"
        assert tl.diagnostics["prop_errors"] == 0
        assert tl.diagnostics["method_errors"] == 0
        assert tl.diagnostics["nested_errors"] == 0
        assert not tl.diagnostics.get("unknown_packets")
        assert len(tl.ships_meta) >= 12
        assert all(s.max_hp > 0 for s in tl.ships_meta.values())
        last_f = tl.frames[-1]
        assert last_f.self_consumables
        from korabli_minimap.renderer.icons import is_solid_placeholder_image

        for slot in last_f.self_consumables:
            ic_path = st.icons_dir / "consumables" / f"consumable_{slot.icon_key}_0.png"
            assert ic_path.is_file()
            with Image.open(ic_path) as im:
                assert not is_solid_placeholder_image(im), f"洋红占位图未过滤: {ic_path.name}"

    # 校验 27.1.0 同步后的全部消耗品 PNG 均不含纯色洋红占位图
    from korabli_minimap.renderer.icons import is_solid_placeholder_image

    cons_dir = DEFAULT_DATA_DIR / "versions" / "27.1.0" / "icons" / "consumables"
    pngs = list(cons_dir.glob("*.png"))
    assert len(pngs) >= 150
    for p in pngs:
        with Image.open(p) as im:
            assert not is_solid_placeholder_image(im), f"残留纯色占位消耗品贴图: {p.name}"

