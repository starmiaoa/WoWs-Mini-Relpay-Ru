"""战局状态机（烟雾/灭点状态保持）与扁平渲染器回归测试。"""

from __future__ import annotations

import os
from pathlib import Path

from korabli_minimap.config import DEFAULT_DATA_DIR, RenderConfig
from korabli_minimap.domain.battle_state import BattleStateMachine
from korabli_minimap.extractor.store import VersionDataStore, list_synced_versions, load_version_store
from korabli_minimap.parser import parse_replay
from korabli_minimap.renderer.icons import GameIconFactory
from korabli_minimap.renderer.layers import CANVAS_H, CANVAS_W, MinimapFrameRenderer


def _make_dummy_store(tmp_path: Path) -> VersionDataStore:
    return VersionDataStore(
        version="26.11.1",
        root_dir=tmp_path,
        manifest={"version": "26.11.1"},
        ships={
            "4073633616": {
                "id": 4073633616,
                "internal_name": "PFSC211_La_Rochelle",
                "index": "PFSC211",
                "species": "Cruiser",
                "level": 11,
                "nation": "France",
                "default_hp": 83450,
                "zh_name": "拉罗谢尔",
                "ru_name": "La Rochelle",
            },
            "4179539920": {
                "id": 4179539920,
                "internal_name": "PBSC110_Minotaur",
                "index": "PBSC110",
                "species": "Cruiser",
                "level": 10,
                "nation": "UK",
                "default_hp": 44400,
                "zh_name": "米诺陶",
                "ru_name": "Minotaur",
            },
        },
        projectiles={},
        consumables={},
        localization={
            "maps_zh": {"47_SLEEPING_GIANT": "沉睡的渤海湾"},
            "battle_types_zh": {"RandomBattle": "随机战"},
            "scenarios_zh": {"DOMINATION_4POINT": "制海权"},
            "modes_zh": {"DOMINATION": "制海权"},
        },
    )


def test_smoke_and_unspotted_state_machine_and_render(tmp_path: Path) -> None:
    store = _make_dummy_store(tmp_path)
    meta = {
        "clientVersionFromExe": "26,11,1,8871067",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "tester",
    }
    sm = BattleStateMachine("dummy.korablireplay", meta, store)
    sm.set_player_vehicle(1001)
    sm.register_roster(
        [
            {
                "vehicle_id": 1001,
                "avatar_id": 1000,
                "account_db_id": 1,
                "team_id": 0,
                "ship_params_id": 4073633616,
                "max_hp": 83450,
                "player_name": "tester",
            },
            {
                "vehicle_id": 2001,
                "avatar_id": 2000,
                "account_db_id": 2,
                "team_id": 1,
                "ship_params_id": 4179539920,
                "max_hp": 44400,
                "player_name": "enemy_cruiser",
            },
        ]
    )

    # 1. 敌舰点亮并更新坐标
    sm.on_vehicle_create(1001, -100.0, 200.0, 3.14, {"health": 83450, "maxHealth": 83450, "isAlive": 1}, 10.0)
    sm.on_vehicle_create(2001, 120.0, -150.0, 0.5, {"health": 32000, "maxHealth": 44400, "isAlive": 1}, 10.0)

    # 2. 创建烟雾并追加新烟团
    sm.on_smoke_create(5001, 120.0, -150.0, {"radius": 18.0, "points": [(120.0, -150.0)]}, 12.0)
    sm.on_smoke_points_update(5001, [(120.0, -150.0), (145.0, -140.0)])

    # 3. 敌舰进入烟雾后触发灭点哨兵 (x_raw=0, y_raw=0, bit31=1)
    unspot_packed = 1 << 31
    sm.on_minimap_vision_info([{"vehicleID": 2001, "packedData": unspot_packed}], 15.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1185}, 15.0, time_left_changed=True)

    # 4. 校验灭点后位置保留 & 烟雾存在
    tl = sm.build_timeline()
    assert len(tl.frames) == 1
    f0 = tl.frames[0]
    enemy_st = f0.ships[2001]
    assert enemy_st.is_alive is True
    assert enemy_st.has_been_spotted is True
    assert enemy_st.is_spotted is False
    assert enemy_st.x == 120.0 and enemy_st.z == -150.0
    assert len(f0.smokes) == 1 and len(f0.smokes[0].points) == 2

    # 5. 渲染该帧确保无异常且画布尺寸准确
    renderer = MinimapFrameRenderer(tl, store, RenderConfig())
    img = renderer.render_frame(f0)
    assert img.size == (CANVAS_W, CANVAS_H)
    assert img.mode == "RGB"

    # 6. 烟雾消散
    sm.on_entity_leave(5001, 100.0)
    assert len(sm.smokes) == 0


def test_real_replay_regression_if_present() -> None:
    raw = os.environ.get("KORABLI_SAMPLE_REPLAY", "").strip()
    sample_replay = Path(raw) if raw else None
    if sample_replay is None or not sample_replay.is_file() or not list_synced_versions(DEFAULT_DATA_DIR):
        return

    tl, _store = parse_replay(sample_replay, data_dir=DEFAULT_DATA_DIR)
    assert tl.map_zh_name == "沉睡的渤海湾"
    assert tl.result_zh == "胜利"
    assert tl.diagnostics["ship_count"] == 24
    assert tl.diagnostics["ship_zh_resolved"] == 24
    assert tl.diagnostics["prop_errors"] == 0
    assert tl.diagnostics["nested_errors"] == 0
    assert tl.diagnostics["total_smokes_seen"] >= 10
    assert tl.diagnostics["total_unspot_events"] >= 50
    assert tl.diagnostics["total_kills"] == 20
    assert tl.diagnostics["total_chat_messages"] == 9

    # 校验局内聊天正确映射发送者与中文船名
    last_chats = tl.frames[-1].chat_messages
    assert len(last_chats) == 9
    assert any(c.sender_ship_zh == "米诺陶" and c.channel_zh == "全部" for c in last_chats)
    assert any(c.sender_ship_zh == "石墙" and c.channel_zh == "队友" for c in last_chats)

    # 回归断言：开局第 0 帧所有敌舰必须处于未发现满血状态，严禁错误堆叠在 (0, 0)
    f0 = tl.frames[0]
    for vid, meta in tl.ships_meta.items():
        st = f0.ships[vid]
        if meta.team_id == tl.enemy_team_id:
            assert st.hp == meta.max_hp
            assert st.has_been_spotted is False
            assert st.is_spotted is False


def test_hp_bar_three_tier_color_thresholds(tmp_path: Path) -> None:
    store = _make_dummy_store(tmp_path)
    meta = {
        "clientVersionFromExe": "26,11,1,8871067",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "tester",
    }
    cfg = RenderConfig()
    assert cfg.fps == 25
    assert cfg.effective_battle_speed() == 20.0
    assert (CANVAS_W, CANVAS_H) == (1920, 1080)
    sm = BattleStateMachine("dummy.korablireplay", meta, store)
    ren = MinimapFrameRenderer(sm.build_timeline(), store, cfg)
    assert ren.hp_threshold_color(1.0) == ren.theme.hp_green
    assert ren.hp_threshold_color(0.70) == ren.theme.hp_green
    assert ren.hp_threshold_color(0.69) == ren.theme.hp_yellow
    assert ren.hp_threshold_color(0.30) == ren.theme.hp_yellow
    assert ren.hp_threshold_color(0.29) == ren.theme.hp_red
    assert ren.hp_threshold_color(0.0) == ren.theme.hp_red


def test_dead_ships_sorted_to_bottom_for_both_teams(tmp_path: Path) -> None:
    store = _make_dummy_store(tmp_path)
    meta = {
        "clientVersionFromExe": "26,11,1,8871067",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "tester",
    }
    sm = BattleStateMachine("dummy.korablireplay", meta, store)
    sm.set_player_vehicle(1001)
    sm.register_roster(
        [
            {"vehicle_id": 1001, "avatar_id": 1000, "account_db_id": 1, "team_id": 0, "ship_params_id": 4073633616, "max_hp": 83450, "player_name": "p1"},
            {"vehicle_id": 1002, "avatar_id": 1003, "account_db_id": 2, "team_id": 0, "ship_params_id": 4179539920, "max_hp": 44400, "player_name": "p2"},
            {"vehicle_id": 2001, "avatar_id": 2000, "account_db_id": 3, "team_id": 1, "ship_params_id": 4073633616, "max_hp": 83450, "player_name": "e1"},
            {"vehicle_id": 2002, "avatar_id": 2003, "account_db_id": 4, "team_id": 1, "ship_params_id": 4179539920, "max_hp": 44400, "player_name": "e2"},
        ]
    )
    # 高级舰 1001 和 2001 阵亡，低级舰 1002 和 2002 存活，阵亡者应下沉到列表末尾
    sm.on_vehicle_death(1001, 2002, 17, 100.0)
    sm.on_vehicle_death(2001, 1002, 17, 110.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1090}, 110.0, time_left_changed=True)

    tl = sm.build_timeline()
    ren = MinimapFrameRenderer(tl, store, RenderConfig())
    f0 = tl.frames[0]
    ally_ids = [m.vehicle_id for m in ren.sort_roster_for_frame(ren.ally_roster, f0)]
    enemy_ids = [m.vehicle_id for m in ren.sort_roster_for_frame(ren.enemy_roster, f0)]
    assert ally_ids == [1002, 1001]
    assert enemy_ids == [2002, 2001]


def test_official_korabli_icons_rasterization() -> None:
    versions = list_synced_versions(DEFAULT_DATA_DIR)
    if not versions:
        return
    store = load_version_store(versions[0], data_dir=DEFAULT_DATA_DIR)
    if not store.icons_dir.is_dir():
        return

    factory = GameIconFactory(icons_dir=store.icons_dir)
    for sp in ("Destroyer", "Cruiser", "Battleship", "AirCarrier", "Submarine"):
        for state in ("spotted", "unspotted", "dead"):
            im = factory.get_minimap_ship_icon(sp, (76, 232, 170, 255), yaw_rad=0.5, state=state, height=21)
            assert im.mode == "RGBA"
            assert im.getbbox() is not None
        hud_im = factory.get_hud_class_icon(sp, (254, 77, 42, 255), size=22, flip_left=True)
        assert hud_im.size == (22, 22)
        assert hud_im.getbbox() is not None

    assert factory.get_frag_icon(17, height=16) is not None
    assert factory.get_damage_counter_icon("caused", size=16) is not None


def test_worker_clone_parity_and_encoder_scale_filter(tmp_path: Path) -> None:
    from korabli_minimap.renderer.video import (
        _build_ffmpeg_scale_filter,
        resolve_video_encoder,
    )

    # 1. 编码器显式 x264 与缩放滤镜测试
    codec, params = resolve_video_encoder("x264")
    assert codec == "libx264"
    assert "-crf" in params
    assert _build_ffmpeg_scale_filter(1920, 1080) is None
    assert _build_ffmpeg_scale_filter(2560, 1440) == "scale=2560:1440:flags=lanczos"
    non169 = _build_ffmpeg_scale_filter(1600, 1200)
    assert non169 is not None and "force_original_aspect_ratio=decrease" in non169 and "pad=1600:1200" in non169

    # 2. clone_for_worker 渲染结果必须与主渲染器完全逐像素一致
    store = _make_dummy_store(tmp_path)
    meta = {
        "clientVersionFromExe": "26,11,1,8871067",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "tester",
    }
    sm = BattleStateMachine("dummy.korablireplay", meta, store)
    sm.set_player_vehicle(1001)
    sm.register_roster(
        [
            {"vehicle_id": 1001, "avatar_id": 1000, "account_db_id": 1, "team_id": 0, "ship_params_id": 4073633616, "max_hp": 83450, "player_name": "tester"},
            {"vehicle_id": 2001, "avatar_id": 2000, "account_db_id": 2, "team_id": 1, "ship_params_id": 4179539920, "max_hp": 44400, "player_name": "enemy"},
        ]
    )
    sm.on_vehicle_create(1001, -100.0, 200.0, 1.0, {"health": 70000, "maxHealth": 83450, "isAlive": 1}, 10.0)
    sm.on_vehicle_create(2001, 100.0, -150.0, 2.0, {"health": 20000, "maxHealth": 44400, "isAlive": 1}, 10.0)
    sm.on_smoke_create(5001, 100.0, -150.0, {"radius": 18.0, "points": [(100.0, -150.0)]}, 12.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1185}, 15.0, time_left_changed=True)
    tl = sm.build_timeline()

    main_ren = MinimapFrameRenderer(tl, store, RenderConfig())
    clone_ren = main_ren.clone_for_worker()
    a1 = main_ren.render_frame(tl.frames[0]).tobytes()
    a2 = clone_ren.render_frame(tl.frames[0]).tobytes()
    assert a1 == a2


def test_plane_icon_classification_ward_and_hermite_smoothing(tmp_path: Path) -> None:
    store = _make_dummy_store(tmp_path)
    store.aircrafts = {
        "9001": {"id": 9001, "internal_name": "CV_FIGHTER_WARD", "species": "Fighter", "icon_name": "consumables_fighter", "is_consumable": True},
        "9002": {"id": 9002, "internal_name": "CV_TORP", "species": "Bomber", "icon_name": "torpedo_regular", "is_consumable": False},
    }
    meta = {
        "clientVersionFromExe": "26,11,1,8871067",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "tester",
    }
    sm = BattleStateMachine("dummy.korablireplay", meta, store)
    sm.set_player_vehicle(1001)
    sm.register_roster(
        [
            {"vehicle_id": 1001, "avatar_id": 1000, "account_db_id": 1, "team_id": 0, "ship_params_id": 4073633616, "max_hp": 83450, "player_name": "tester"},
            {"vehicle_id": 2001, "avatar_id": 2000, "account_db_id": 2, "team_id": 1, "ship_params_id": 4179539920, "max_hp": 44400, "player_name": "enemy"},
        ]
    )
    # 模拟服务器每 2.0s 下发一次飞机坐标（t=10, 12, 14），而战局每秒采样 1 帧（t=10, 11, 12, 13, 14）
    sm.on_plane_add(7001, team_id=0, params_id=9002, pos=(0.0, 0.0), purpose=0, clock=10.0)
    sm.on_plane_add(7002, team_id=1, params_id=9001, pos=(50.0, 50.0), purpose=0, clock=10.0)
    sm.on_ward_add(7002, {"position": (50.0, 0.0, 50.0), "wardSize": (0.0, 100.0), "teamId": 1, "wardTypes": 2, "wardShape": 0, "timeRemaining": 60.0}, clock=10.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1190}, 10.0, time_left_changed=True)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1189}, 11.0, time_left_changed=True)
    sm.on_plane_update(7001, (40.0, 0.0), clock=12.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1188}, 12.0, time_left_changed=True)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1187}, 13.0, time_left_changed=True)
    sm.on_plane_update(7001, (80.0, 0.0), clock=14.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1186}, 14.0, time_left_changed=True)

    tl = sm.build_timeline()
    xs = [next(p.x for p in f.planes if p.plane_id == 7001) for f in tl.frames]
    # 关键验证：t=11 和 t=13 的中间帧必须被平滑插值到 20.0 和 60.0，严禁卡在 0.0 / 40.0！
    assert abs(xs[0] - 0.0) < 1e-3
    assert abs(xs[1] - 20.0) < 1e-3
    assert abs(xs[2] - 40.0) < 1e-3
    assert abs(xs[3] - 60.0) < 1e-3
    assert abs(xs[4] - 80.0) < 1e-3

    # 验证图标映射与战斗机巡逻圈
    p_fighter = next(p for p in tl.frames[0].planes if p.plane_id == 7002)
    p_torp = next(p for p in tl.frames[0].planes if p.plane_id == 7001)
    assert p_fighter.icon_name == "consumables_fighter" and p_fighter.is_consumable is True
    assert p_torp.icon_name == "torpedo_regular" and p_torp.is_consumable is False
    assert len(tl.frames[0].fighter_wards) == 1
    assert tl.frames[0].fighter_wards[0].radius_bw == 100.0

    # 验证渲染不报错
    ren = MinimapFrameRenderer(tl, store, RenderConfig())
    img = ren.render_frame(tl.frames[1])
    assert img.size == (CANVAS_W, CANVAS_H)


def test_minimap_ship_labels_always_anchored_below_icon(tmp_path: Path) -> None:
    """两艘紧邻的战舰同屏时，双方船名均必须锚定在各自图标正下方，绝不允许向上漂移到图标上方。"""
    from korabli_minimap.renderer.layers import MINIMAP_X, MINIMAP_Y

    store = _make_dummy_store(tmp_path)
    meta = {
        "clientVersionFromExe": "26,11,1,8871067",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "hero",
    }
    sm = BattleStateMachine("test.korablireplay", meta, store)
    sm.register_roster(
        [
            {"vehicle_id": 1001, "player_name": "hero", "team_id": 0, "ship_params_id": 111, "max_hp": 80000},
            {"vehicle_id": 1002, "player_name": "foe", "team_id": 1, "ship_params_id": 222, "max_hp": 25000},
        ]
    )
    sm.set_player_vehicle(1001)
    # 两船极近距离相邻（在旧版防重叠逻辑中必然导致第 2 艘船名跳到图标上方）
    sm.on_vehicle_create(1001, 0.0, 0.0, 0.0, {"health": 80000, "maxHealth": 80000, "isAlive": True}, 1.0)
    sm.on_vehicle_create(1002, 5.0, -5.0, 0.0, {"health": 25000, "maxHealth": 25000, "isAlive": True}, 1.0)
    sm.on_battle_logic_sync({"battleStage": 0, "timeLeft": 1200}, 2.0, time_left_changed=True)
    tl = sm.build_timeline()

    ren_no_lbl = MinimapFrameRenderer(tl, store, RenderConfig(show_spotted_names=False, show_unspotted_names=False))
    ren_with_lbl = MinimapFrameRenderer(tl, store, RenderConfig(show_spotted_names=True, show_unspotted_names=True))
    img_no = ren_no_lbl.render_frame(tl.frames[0])
    img_yes = ren_with_lbl.render_frame(tl.frames[0])

    # 在小地图内检查像素差异：所有新增的船名字素 y 坐标必须严格位于两船图标中心下方（py > icon_py + 8）
    px1, py1 = ren_with_lbl.proj.world_to_pixel(0.0, 0.0)
    px2, py2 = ren_with_lbl.proj.world_to_pixel(5.0, -5.0)
    top_ship_py = min(py1, py2)

    diff_ys: list[int] = []
    for y in range(int(top_ship_py - 45), int(max(py1, py2) + 55)):
        for x in range(int(min(px1, px2) - 80), int(max(px1, px2) + 80)):
            if img_no.getpixel((MINIMAP_X + x, MINIMAP_Y + y)) != img_yes.getpixel((MINIMAP_X + x, MINIMAP_Y + y)):
                diff_ys.append(y)
    assert diff_ys, "预期应绘制出船名像素差异"
    assert min(diff_ys) >= int(top_ship_py) + 10, f"检测到船名漂移到了图标上方: min_y={min(diff_ys)}, ship_py={top_ship_py}"


def test_0x1d_roster_schema_shift_2611_2612_and_future() -> None:
    """验证 0x1d 名单锚点解析兼容 26.11.1（42键）、26.12.0（43键，新增 masteryTier）及未来字段偏移。"""
    import zlib
    import msgpack
    from korabli_minimap.parser.replay_parser import _extract_roster_from_0x1d

    def _pack_roster(players_kv: list[dict[int, object]]) -> bytes:
        # 填充到 >500B 以匹配真实 0x1d 解压长度阈值
        padded = []
        for idx, kv in enumerate(players_kv):
            row = [[k, v] for k, v in sorted(kv.items())]
            row.append([99, f"padding_{idx}_" + ("x" * 260)])
            padded.append(row)
        raw = msgpack.packb(padded, use_bin_type=True)
        return b"\x00" * 30 + zlib.compress(raw)

    # 1. 26.11.1 布局（shipConfigDump=37, vehicle_id=38, playerMode=31）
    p_2611 = [
        {
            0: 10001, 3: 500001, 8: "PEKO",
            9: {"paramsId": 1, "learnedSkills": [[]]},
            11: {"KILLS": [0, 10], "VICTORIES": [0, 5]},
            15: 77701, 28: 46, 29: 83050, 30: "Hero2611",
            31: {"playerModeType": 0, "observedTeamId": 0},
            32: 99001, 35: "RU", 36: {"hull": "A_Hull"},
            37: msgpack.ExtType(3, b"cfg"), 38: 500002,
            39: 4073633616, 40: 4251578288, 41: 0, 42: False,
        },
        {
            0: 10002, 3: 500003, 8: "ENM",
            9: {"paramsId": 2, "learnedSkills": [[]]},
            11: {"KILLS": [0, 2], "VICTORIES": [0, 1]},
            15: 77702, 28: 5, 29: 44400, 30: "Foe2611",
            31: {"playerModeType": 0, "observedTeamId": 1},
            32: 0, 35: "RU", 36: {"hull": "A_Hull"},
            37: msgpack.ExtType(3, b"cfg"), 38: 500004,
            39: 4179539920, 40: 4179539920, 41: 1, 42: False,
        },
    ]
    res_2611 = _extract_roster_from_0x1d(_pack_roster(p_2611))
    assert len(res_2611) == 2
    assert res_2611[0]["vehicle_id"] == 500002
    assert res_2611[0]["ship_params_id"] == 4073633616
    assert res_2611[0]["max_hp"] == 83050
    assert res_2611[0]["player_name"] == "Hero2611"
    assert res_2611[0]["division_id"] == 99001
    assert res_2611[0]["clan_tag"] == "PEKO"
    assert res_2611[0]["chat_sender_id"] == 77701
    assert res_2611[0]["team_id"] == 0

    # 2. 26.12.0 布局（key 29 插入 masteryTier，>=29 全部 +1，key 38 为 ExtType）
    p_2612 = [
        {
            0: 20001, 3: 177959, 8: "AV-PL",
            9: {"paramsId": 1, "learnedSkills": [[]]},
            11: {"KILLS": [0, 676], "VICTORIES": [0, 309]},
            15: 272816, 28: 93, 29: 0, 30: 105200, 31: "Hero2612",
            32: {"playerModeType": 0, "observedTeamId": 1},
            33: 205436, 36: "RU", 37: {"hull": "A_Hull"},
            38: msgpack.ExtType(3, b"cfg2612"), 39: 177960,
            40: 4178523888, 41: 4251578288, 42: 1, 43: False,
        },
        {
            0: 20002, 3: 177961, 8: "IRONE",
            9: {"paramsId": 2, "learnedSkills": [[]]},
            11: {"KILLS": [0, 28], "VICTORIES": [0, 12]},
            15: 134503692, 28: 12, 29: 0, 30: 86450, 31: "Foe2612",
            32: {"playerModeType": 0, "observedTeamId": 0},
            33: 0, 36: "RU", 37: {"hull": "A_Hull"},
            38: msgpack.ExtType(3, b"cfg2612"), 39: 177962,
            40: 4074714576, 41: 4074714576, 42: 0, 43: False,
        },
    ]
    res_2612 = _extract_roster_from_0x1d(_pack_roster(p_2612))
    assert len(res_2612) == 2
    assert res_2612[0]["vehicle_id"] == 177960
    assert res_2612[0]["ship_params_id"] == 4178523888
    assert res_2612[0]["max_hp"] == 105200
    assert res_2612[0]["player_name"] == "Hero2612"
    assert res_2612[0]["division_id"] == 205436
    assert res_2612[0]["clan_tag"] == "AV-PL"
    assert res_2612[0]["chat_sender_id"] == 272816
    assert res_2612[0]["team_id"] == 1

    # 3. 未来版本假设再整体偏移 +2（仍应自动锚定成功）
    p_future = [
        {
            0: 30001, 3: 880001, 10: "FUT",
            11: {"paramsId": 1, "learnedSkills": [[]]},
            13: {"KILLS": [0, 1], "VICTORIES": [0, 1]},
            17: 998877, 32: 75000, 33: "FuturePlayer",
            34: {"playerModeType": 0, "observedTeamId": 0},
            35: 334455, 39: {"hull": "A_Hull"},
            40: msgpack.ExtType(3, b"cfg_future"), 41: 880002,
            42: 4073633616, 43: 4073633616, 44: 0,
        },
        {
            0: 30002, 3: 880003, 10: "",
            11: {"paramsId": 2, "learnedSkills": [[]]},
            13: {"KILLS": [0, 0], "VICTORIES": [0, 0]},
            17: 998878, 32: 50000, 33: "FutureFoe",
            34: {"playerModeType": 0, "observedTeamId": 1},
            35: 0, 39: {"hull": "A_Hull"},
            40: msgpack.ExtType(3, b"cfg_future"), 41: 880004,
            42: 4179539920, 43: 4179539920, 44: 1,
        },
    ]
    res_fut = _extract_roster_from_0x1d(_pack_roster(p_future))
    assert len(res_fut) == 2
    assert res_fut[0]["vehicle_id"] == 880002
    assert res_fut[0]["player_name"] == "FuturePlayer"
    assert res_fut[0]["clan_tag"] == "FUT"
    assert res_fut[0]["chat_sender_id"] == 998877
    assert res_fut[0]["division_id"] == 334455
    assert res_fut[0]["max_hp"] == 75000


def test_early_exit_vs_finished_battle_result_and_banner(tmp_path: Path) -> None:
    """主视角提前退出时不得按当前比分虚构胜负；真实结算（含平局）应准确识别并正常渲染横幅。"""
    store = _make_dummy_store(tmp_path)
    meta = {
        "clientVersionFromExe": "26,12,0,8873943",
        "mapName": "spaces/47_Sleeping_Giant",
        "gameType": "RandomBattle",
        "scenario": "domination_4point",
        "duration": 1200,
        "playerName": "hero",
    }

    def _init_sm() -> BattleStateMachine:
        sm = BattleStateMachine("early.korablireplay", meta, store, seconds_per_frame=0.8)
        sm.set_player_vehicle(1001)
        sm.register_roster(
            [
                {"vehicle_id": 1001, "player_name": "hero", "team_id": 0, "ship_params_id": 4073633616, "max_hp": 83450},
                {"vehicle_id": 2001, "player_name": "foe", "team_id": 1, "ship_params_id": 4179539920, "max_hp": 44400},
            ]
        )
        # 初始 battleResult=(-2, 0) 表示战斗未结束
        sm.on_battle_logic_sync(
            {
                "battleStage": 0,
                "timeLeft": 600,
                "battleResult": {"winnerTeamId": -2, "finishReason": 0},
                "state": {"missions": {"teamsScore": [{"teamId": 0, "score": 480}, {"teamId": 1, "score": 320}]}},
            },
            clock=600.0,
            time_left_changed=True,
        )
        sm.on_clock_tick(602.5)
        return sm

    # 1. 提前退出且无 Block 1：即使我方领先 480:320，也绝不能判成「胜利」
    sm1 = _init_sm()
    tl1 = sm1.build_timeline()
    assert tl1.battle_ended is False
    assert tl1.win_team is None
    assert tl1.result_zh == "回放结束"
    assert tl1.post_battle_result_zh is None
    assert tl1.frames[-1].clock == 602.5  # 退出前最后时刻已补帧
    for lang in ("zh_CN", "zh_TW", "ru", "en"):
        img = MinimapFrameRenderer(tl1, store, RenderConfig(language=lang)).render_frame(tl1.frames[-1], end_banner_alpha=1.0)
        assert img.size == (CANVAS_W, CANVAS_H)

    # 2. 提前退出但 Block 1 记录了服务端最终胜负：仍标记 battle_ended=False，同时提供 post_battle_result_zh
    sm2 = _init_sm()
    sm2.set_post_battle_result(winner_team_id=0, finish_reason=13)
    tl2 = sm2.build_timeline()
    assert tl2.battle_ended is False
    assert tl2.result_zh == "回放结束"
    assert tl2.post_battle_result_zh == "胜利"
    for lang in ("zh_CN", "ru", "en"):
        img = MinimapFrameRenderer(tl2, store, RenderConfig(language=lang)).render_frame(tl2.frames[-1], end_banner_alpha=1.0)
        assert img.size == (CANVAS_W, CANVAS_H)

    # 3. 战局真正结束（平局 winnerTeamId=-1, finishReason=9）
    sm3 = _init_sm()
    sm3.on_battle_logic_sync(
        {"battleStage": 3, "timeLeft": 0, "battleResult": {"winnerTeamId": -1, "finishReason": 9}},
        clock=1200.0,
        time_left_changed=False,
    )
    sm3.on_battle_end(1205.0)
    tl3 = sm3.build_timeline()
    assert tl3.battle_ended is True
    assert tl3.win_team == -1
    assert tl3.result_zh == "平局"
    assert tl3.post_battle_result_zh is None

    # 4. 战局真正结束（失败 winnerTeamId=1, finishReason=13）
    sm4 = _init_sm()
    sm4.on_battle_logic_sync(
        {"battleStage": 3, "timeLeft": 120, "battleResult": {"winnerTeamId": 1, "finishReason": 13}},
        clock=1080.0,
        time_left_changed=False,
    )
    sm4.on_battle_end(1088.0)
    tl4 = sm4.build_timeline()
    assert tl4.battle_ended is True
    assert tl4.win_team == 1
    assert tl4.result_zh == "失败"


