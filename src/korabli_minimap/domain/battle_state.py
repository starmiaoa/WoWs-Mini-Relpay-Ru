"""与游戏版本完全解耦的战局状态机：将底层实体/方法事件聚合为逐秒时间轴快照。"""

from __future__ import annotations

from bisect import bisect_right
import math
from dataclasses import dataclass, field, replace
from typing import Any

from ..extractor.store import VersionDataStore
from .models import (
    ActiveConsumable,
    BattleFrame,
    BattleTimeline,
    CaptureZoneState,
    ChatMessage,
    ConsumableSlotState,
    FighterWardState,
    KillEvent,
    PlaneState,
    RELATION_ALLY,
    RELATION_DIVISION,
    RELATION_ENEMY,
    RELATION_SELF,
    RibbonCount,
    SelfBattleStats,
    ShellTracer,
    ShipDamageEntry,
    ShipMeta,
    ShipState,
    SmokeState,
    TorpedoState,
)

# 俄服消耗品状态枚举（Vehicle.setConsumables）
CONSUMABLE_STATE_READY = 0
CONSUMABLE_STATE_AT_WORK = 1
CONSUMABLE_STATE_RELOAD = 2
CONSUMABLE_STATE_NO_AMMO = 3
CONSUMABLE_STATE_PREPARATION = 4

# 当 VersionDataStore 尚未提供 resolve_consumable_type_name 时的俄服枚举兜底表
_FALLBACK_CONSUMABLE_TYPE_NAMES: dict[int, str] = {
    0: "crashCrew",
    1: "scout",
    2: "airDefenseDisp",
    3: "speedBoosters",
    5: "artilleryBoosters",
    7: "smokeGenerator",
    9: "regenCrew",
    10: "fighter",
    11: "sonar",
    12: "torpedoReloader",
    13: "rls",
}

CHAT_CHANNEL_ZH: dict[str, str] = {
    "battle_common": "全部",
    "battle_team": "队友",
    "battle_prebattle": "小队",
    "battle_division": "小队",
}


# 俄服官方 DEATH_REASON 击沉原因中文映射（严格对齐 battle.xml DEATH_REASON_NAME + 实测 26.12/27.1 回放验证）
DEATH_REASON_ZH: dict[int, str] = {
    0: "击沉",
    1: "主炮",
    2: "副炮",
    3: "鱼雷",
    4: "航弹",
    5: "航雷",
    6: "起火",
    7: "撞击",
    8: "触礁",
    9: "进水",
    10: "反伤",
    11: "水雷",
    12: "特殊",
    13: "深弹",
    14: "火箭",
    15: "殉爆",
    16: "战沉",
    17: "主炮",
    18: "主炮",
    19: "主炮",
    20: "腐化",
    21: "传送门",
    22: "跳弹",
    23: "冲击波",
    24: "酸液",
    25: "激光",
    26: "击沉",
    27: "超时",
    28: "空袭深弹",
    29: "导弹",
    30: "副炮",
    31: "副炮",
    32: "副炮",
    33: "副炮",
}


@dataclass
class _MutableShip:
    meta: ShipMeta
    x: float = 0.0
    z: float = 0.0
    yaw_rad: float = 0.0
    hp: int = 0
    max_hp: int = 0
    healable_hp: int = 0
    is_alive: bool = True
    is_spotted: bool = False
    has_been_spotted: bool = False
    in_aoi: bool = False
    visibility_flags: int = 0
    last_spotted_clock: float = 0.0
    last_aoi_pos_clock: float = -999.0
    death_clock: float | None = None
    kills_count: int = 0
    active_consumables: dict[int, ActiveConsumable] = field(default_factory=dict)
    last_health: float | None = None
    hp_lost: float = 0.0


@dataclass
class _MutableSmoke:
    entity_id: int
    radius_bw: float
    points: list[tuple[float, float]]
    created_clock: float


@dataclass
class _MutableZone:
    entity_id: int
    index: int
    x: float
    z: float
    radius_bw: float
    owner_team: int = -1
    invader_team: int = -1
    progress: float = 0.0
    both_inside: bool = False
    has_invaders: bool = False
    control_point_type: int = 0
    is_control_point: bool = False


@dataclass
class _MutableTorpedo:
    key: str
    owner_id: int
    team_id: int
    relation: int
    x: float
    z: float
    vx: float
    vz: float
    yaw_rad: float
    speed_bw: float
    last_clock: float
    spawn_clock: float
    max_life_sec: float = 120.0


@dataclass
class _MutableShell:
    owner_id: int
    relation: int
    ammo_type: str
    is_secondary: bool
    x0: float
    z0: float
    x1: float
    z1: float
    start_clock: float
    flight_time: float


@dataclass
class _MutablePlane:
    plane_id: int
    team_id: int
    relation: int
    x: float
    z: float
    prev_x: float
    prev_z: float
    yaw_rad: float = 0.0
    purpose: int = 0
    params_id: int = 0
    icon_name: str = "bomber_he"
    is_consumable: bool = False
    last_clock: float = 0.0


@dataclass
class _MutableFighterWard:
    squadron_id: int
    team_id: int
    relation: int
    x: float
    z: float
    radius_bw: float
    expires_clock: float


@dataclass
class _MutableConsumableSlot:
    consumable_type_id: int
    consumable_type: str
    icon_key: str
    state: int              # 0=READY, 1=AT_WORK, 2=RELOAD, 3=NO_AMMO, 4=PREPARATION
    num_uses_left: int      # -1=unlimited, 0=empty, >0=charges
    is_enabled: bool
    work_time: float = 0.0
    reload_time: float = 0.0
    prep_time: float = 0.0
    dist_ship_bw: float = 0.0
    dist_torpedo_bw: float = 0.0
    radius_bw: float = 0.0
    state_start_clock: float = 0.0
    state_end_clock: float = 0.0
    state_duration: float = 0.0
    cooldown_end_clock: float = 0.0
    metadata_resolved: bool = False
    has_server_work_time: bool = False


def _clean_internal_ship_name(internal: str) -> str:
    """当船名在词库中缺失时的最后兜底清洗，例如 PFSC211_La_Rochelle -> La Rochelle。"""
    if not internal:
        return "未知战舰"
    # 去掉前缀代号如 PFSC211_ / PFSC211-
    parts = internal.replace("-", "_").split("_")
    if len(parts) > 1 and parts[0].isalnum() and len(parts[0]) >= 5:
        return " ".join(parts[1:])
    return internal


class BattleStateMachine:
    """维护整场战斗的实时实体状态，并在每个战斗时钟秒点输出标准化快照。"""

    def __init__(
        self,
        replay_path: str,
        meta: dict[str, Any],
        store: VersionDataStore,
        seconds_per_frame: float | None = None,
    ) -> None:
        self.replay_path = replay_path
        self.meta = meta
        self.store = store
        self._uniform_sampling: bool = seconds_per_frame is not None
        self.seconds_per_frame: float = (
            max(0.05, float(seconds_per_frame)) if seconds_per_frame is not None else 1.0
        )

        self.client_version = str(
            meta.get("clientVersionFromExe") or meta.get("clientVersionFromXml") or store.version
        )
        self.map_space = str(meta.get("mapName") or meta.get("mapDisplayName") or "").replace("spaces/", "").strip("/")
        self.battle_type = str(meta.get("gameType") or "RandomBattle")
        self.scenario = str(meta.get("scenario") or "")
        self.date_time = str(meta.get("dateTime") or "")
        self.battle_duration = int(meta.get("duration") or meta.get("battleDuration") or 1200)
        self.player_name = str(meta.get("playerName") or "")

        self.player_vehicle_id: int = 0
        self.player_avatar_id: int = 0
        self.ally_team_id: int = 0
        self.enemy_team_id: int = 1

        # 核心动态实体状态
        self.ships: dict[int, _MutableShip] = {}
        self.avatar_to_vehicle: dict[int, int] = {}
        self.chat_sender_to_vehicle: dict[int, int] = {}
        self.db_to_vehicle: dict[int, int] = {}
        self.smokes: dict[int, _MutableSmoke] = {}
        self.zones: dict[int, _MutableZone] = {}
        self.torpedoes: dict[str, _MutableTorpedo] = {}
        self.shells: list[_MutableShell] = []
        self.planes: dict[int, _MutablePlane] = {}
        self._plane_tracks: dict[int, list[tuple[float, float, float]]] = {}
        self._ship_tracks: dict[int, list[tuple[float, float, float, float]]] = {}
        self.fighter_wards: dict[int, _MutableFighterWard] = {}
        self.kills: list[KillEvent] = []
        self.chat_messages: list[ChatMessage] = []

        # 战局宏观状态
        self.battle_stage: int = 2
        self.time_left: int = self.battle_duration
        self.win_score: int = 1000
        self.team_scores: dict[int, int] = {0: 0, 1: 0}
        self.hold_rules: list[dict[str, Any]] = []
        self.win_team: int | None = None
        self.finish_reason: int | None = None
        self.battle_ended_in_replay: bool = False
        self.post_battle_win_team: int | None = None
        self.post_battle_finish_reason: int | None = None

        # 主角战绩（按 (weapon_type, stat_type) 汇总）
        self.damage_stat_map: dict[tuple[int, int], tuple[int, float]] = {}
        self.self_kills: int = 0

        # 主角按舰船明细伤害追踪（对敌输出 & 承受来自各敌舰的伤害）
        self._outgoing_damage_by_victim: dict[int, float] = {}
        self._incoming_damage_by_attacker: dict[int, float] = {}
        self._pending_incoming_by_target: dict[int, list[tuple[float, list[dict[str, Any]]]]] = {}
        self._pending_incoming_shells: list[list[Any]] = []
        self._recent_periodic_attackers: dict[int, tuple[float, float]] = {}
        self._pov_death_pending_reconcile: bool = False
        self._pov_death_clock: float = 0.0
        self._pov_killer_vid: int = 0

        # 主角勋带与全舰消耗品槽位状态机（不过滤 player_vehicle_id，兼容 setConsumables 先于 attached_vehicle 到达）
        self._sub_ribbons: dict[int, int] = {}
        self._main_ribbon_order: list[int] = []
        self._vehicle_consumables: dict[int, list[_MutableConsumableSlot]] = {}

        # 时间轴采样状态
        self.frames: list[BattleFrame] = []
        self._last_snapshot_time_left: int | None = None
        self._last_snapshot_clock: float = -999.0
        self._max_valid_clock: float = 0.0
        self._next_sample_clock: float | None = None
        self._sampling_active: bool = False
        self._battle_started: bool = False
        self._battle_ended: bool = False

        # 诊断统计（用于回归校验与排障）
        self.total_smokes_seen: int = 0
        self.total_unspot_events: int = 0
        self.total_spot_events: int = 0
        self.max_concurrent_smokes: int = 0
        self.max_concurrent_unspotted: int = 0
        self.unknown_packet_counts: dict[int, int] = {}

    def set_post_battle_result(self, winner_team_id: int | None, finish_reason: int | None) -> None:
        """记录 Block 1 赛后包中的服务端权威胜负（仅作辅助参考，不替代回放流本身是否已结束）。"""
        if winner_team_id is not None and winner_team_id >= -1:
            self.post_battle_win_team = int(winner_team_id)
        if finish_reason is not None and finish_reason > 0:
            self.post_battle_finish_reason = int(finish_reason)

    def set_player_avatar(self, avatar_id: int) -> None:
        self.player_avatar_id = avatar_id

    def set_player_vehicle(self, vehicle_id: int) -> None:
        if vehicle_id > 0:
            self.player_vehicle_id = vehicle_id
            self._refresh_relations()
            self._flush_buffered_incoming_for_pov()

    def register_roster(self, raw_players: list[dict[str, Any]]) -> None:
        """从 0x1d 或 Block 1 注册全员参战舰船，自动完成俄服汉化映射。"""
        if not raw_players:
            return

        # 优先锁定录制者所在阵营与小队 ID
        self_division_id = 0
        for p in raw_players:
            vid = int(p.get("vehicle_id", 0) or 0)
            aid = int(p.get("avatar_id", 0) or 0)
            pname = str(p.get("player_name", "") or "")
            if (
                (self.player_vehicle_id and vid == self.player_vehicle_id)
                or (self.player_avatar_id and aid == self.player_avatar_id)
                or (self.player_name and pname == self.player_name)
            ):
                if vid > 0:
                    self.player_vehicle_id = vid
                if aid > 0:
                    self.player_avatar_id = aid
                self.ally_team_id = int(p.get("team_id", 0))
                self.enemy_team_id = 1 - self.ally_team_id
                self_division_id = int(p.get("division_id", 0) or 0)
                break

        for p in raw_players:
            vid = int(p.get("vehicle_id", 0) or 0)
            if vid <= 0:
                continue
            aid = int(p.get("avatar_id", 0) or 0)
            db_id = int(p.get("account_db_id", 0) or 0)
            team_id = int(p.get("team_id", 0))
            params_id = int(p.get("ship_params_id", 0) or 0)
            max_hp = int(p.get("max_hp", 0) or 0)
            pname = str(p.get("player_name", "") or f"Player_{vid}")
            clan = str(p.get("clan_tag", "") or "")
            div_id = int(p.get("division_id", 0) or 0)
            chat_sid = int(p.get("chat_sender_id", 0) or 0)
            raw_eq = p.get("equipped_params_ids")
            equipped_ids = tuple(int(x) for x in raw_eq) if raw_eq else ()

            ship_data = self.store.get_ship(params_id)
            if ship_data:
                internal_name = ship_data.get("internal_name", "")
                index = ship_data.get("index", "")
                species = ship_data.get("species", "Cruiser")
                level = int(ship_data.get("level", 10) or 10)
                nation = ship_data.get("nation", "")
                zh_name = ship_data.get("zh_name") or ship_data.get("ru_name") or _clean_internal_ship_name(internal_name)
                ru_name = ship_data.get("ru_name") or _clean_internal_ship_name(internal_name)
                if max_hp <= 0:
                    max_hp = int(ship_data.get("default_hp", 0) or 50000)
                main_range = float(ship_data.get("main_battery_range_m", 20000.0) or 20000.0)
            else:
                # 兜底：若录制者本身未在当前版本 GameParams 中命中，使用 meta.playerVehicle
                fallback_raw = str(self.meta.get("playerVehicle", "")) if vid == self.player_vehicle_id else ""
                internal_name = fallback_raw
                index = fallback_raw.split("-", 1)[0] if "-" in fallback_raw else ""
                species = "Cruiser"
                level = 10
                nation = ""
                zh_name = _clean_internal_ship_name(fallback_raw) if fallback_raw else f"战舰#{params_id}"
                ru_name = _clean_internal_ship_name(fallback_raw) if fallback_raw else ""
                if max_hp <= 0:
                    max_hp = 50000
                main_range = 20000.0

            if vid == self.player_vehicle_id:
                relation = RELATION_SELF
            elif team_id == self.ally_team_id:
                if self_division_id > 0 and div_id == self_division_id:
                    relation = RELATION_DIVISION
                else:
                    relation = RELATION_ALLY
            else:
                relation = RELATION_ENEMY

            meta_obj = ShipMeta(
                vehicle_id=vid,
                avatar_id=aid,
                account_db_id=db_id,
                player_name=pname,
                clan_tag=clan,
                team_id=team_id,
                relation=relation,
                ship_params_id=params_id,
                internal_name=internal_name,
                index=index,
                species=species,
                level=level,
                nation=nation,
                zh_name=zh_name,
                ru_name=ru_name,
                max_hp=max_hp,
                main_battery_range_m=main_range,
                division_id=div_id,
                chat_sender_id=chat_sid,
                equipped_params_ids=equipped_ids,
            )

            existing = self.ships.get(vid)
            if existing is None:
                ship = _MutableShip(
                    meta=meta_obj,
                    hp=max_hp,
                    max_hp=max_hp,
                    is_alive=True,
                    # 己方与友军开局即在己方小地图视野内
                    is_spotted=(team_id == self.ally_team_id),
                    has_been_spotted=(team_id == self.ally_team_id),
                )
                self.ships[vid] = ship
            else:
                existing.meta = meta_obj
                if max_hp > existing.max_hp:
                    existing.max_hp = max_hp
                    if existing.hp == 0 and existing.is_alive:
                        existing.hp = max_hp

            if vid in self._vehicle_consumables:
                self._refresh_vehicle_consumable_meta(vid, clock=self._max_valid_clock)

            if aid > 0:
                self.avatar_to_vehicle[aid] = vid
            if chat_sid > 0:
                self.chat_sender_to_vehicle[chat_sid] = vid
            if db_id != 0:
                self.db_to_vehicle[db_id] = vid

        self._flush_buffered_incoming_for_pov()

    def _refresh_relations(self) -> None:
        if not self.ships or not self.player_vehicle_id:
            return
        own = self.ships.get(self.player_vehicle_id)
        if own is None:
            return
        self.ally_team_id = own.meta.team_id
        self.enemy_team_id = 1 - self.ally_team_id
        own_div = own.meta.division_id
        for vid, s in self.ships.items():
            if vid == self.player_vehicle_id:
                rel = RELATION_SELF
            elif s.meta.team_id == self.ally_team_id:
                rel = RELATION_DIVISION if (own_div > 0 and s.meta.division_id == own_div) else RELATION_ALLY
            else:
                rel = RELATION_ENEMY
            if rel != s.meta.relation:
                s.meta = replace(s.meta, relation=rel)

    # ---------------- 实体与位置事件 ----------------

    @staticmethod
    def _update_ship_health(ship: _MutableShip, new_health: float) -> None:
        """按浮点精度追踪单船累计损失血量（仅计扣血，忽略维修回血）。"""
        clamped = max(0.0, float(new_health))
        if ship.last_health is None:
            ship.last_health = clamped
        else:
            if clamped < ship.last_health:
                ship.hp_lost += ship.last_health - clamped
            ship.last_health = clamped

    def on_vehicle_create(
        self, vehicle_id: int, x: float, z: float, yaw: float, state: dict[str, Any], clock: float
    ) -> None:
        ship = self.ships.get(vehicle_id)
        if ship is None:
            return
        ship.in_aoi = True
        ship.x = x
        ship.z = z
        ship.yaw_rad = yaw
        ship.last_aoi_pos_clock = clock

        if "maxHealth" in state and float(state["maxHealth"]) > 0:
            ship.max_hp = int(round(float(state["maxHealth"])))
        if "health" in state:
            raw_h = float(state["health"])
            if raw_h >= 0.0:
                self._update_ship_health(ship, raw_h)
                ship.hp = int(round(raw_h))
        elif ship.last_health is None and ship.max_hp > 0:
            ship.last_health = float(ship.max_hp)
        if "isAlive" in state:
            ship.is_alive = bool(state["isAlive"])
        if "visibilityFlags" in state:
            ship.visibility_flags = int(state["visibilityFlags"])
        if "regenCrewHpLimit" in state:
            ship.healable_hp = int(round(float(state["regenCrewHpLimit"])))

        # 敌舰进入 3D AOI 意味着它当前处于被点亮状态（存活时）
        if ship.is_alive:
            if not ship.is_spotted:
                self.total_spot_events += 1
            ship.is_spotted = True
            ship.has_been_spotted = True
            ship.last_spotted_clock = clock

    def on_entity_leave(self, entity_id: int, clock: float) -> None:
        # 1. 烟雾消散
        if entity_id in self.smokes:
            del self.smokes[entity_id]
            return

        # 2. 船只离开 3D AOI（注意：友军离开 AOI 仍可在小地图上可见；敌军若不再可见将由 updateMinimapVisionInfo 触发灭点，若未触发也标记 in_aoi=False）
        ship = self.ships.get(entity_id)
        if ship is not None:
            ship.in_aoi = False

    def _record_ship_track(self, vehicle_id: int, clock: float, x: float, z: float, yaw: float) -> None:
        if not self._uniform_sampling or self.seconds_per_frame >= 0.99:
            return
        pts = self._ship_tracks.setdefault(vehicle_id, [])
        if pts:
            dt = clock - pts[-1][0]
            if dt < 0.0:
                return
            if dt < 0.05:
                pts[-1] = (clock, x, z, yaw)
                return
        pts.append((clock, x, z, yaw))

    def on_vehicle_position(self, vehicle_id: int, x: float, z: float, yaw: float, clock: float) -> None:
        ship = self.ships.get(vehicle_id)
        if ship is None or not ship.is_alive:
            return
        # 过滤全零无效坐标
        if x == 0.0 and z == 0.0 and ship.has_been_spotted and (abs(ship.x) > 50 or abs(ship.z) > 50):
            return
        ship.x = x
        ship.z = z
        ship.yaw_rad = yaw
        ship.last_aoi_pos_clock = clock
        ship.in_aoi = True
        if ship.meta.team_id == self.ally_team_id:
            ship.is_spotted = True
            ship.has_been_spotted = True
            ship.last_spotted_clock = clock
        if ship.is_spotted:
            self._record_ship_track(vehicle_id, clock, x, z, yaw)

    def on_vehicle_property(self, vehicle_id: int, prop_name: str, value: Any, clock: float) -> None:
        ship = self.ships.get(vehicle_id)
        if ship is None:
            return
        if prop_name == "health":
            raw_h = max(0.0, float(value))
            if ship.last_health is None and ship.max_hp > 0 and raw_h < float(ship.max_hp):
                ship.last_health = float(ship.max_hp)
            self._update_ship_health(ship, raw_h)
            ship.hp = int(round(raw_h))
        elif prop_name == "maxHealth":
            mh = int(round(float(value)))
            if mh > 0:
                ship.max_hp = mh
        elif prop_name == "regenCrewHpLimit":
            ship.healable_hp = max(0, int(round(float(value))))
        elif prop_name == "isAlive":
            alive = bool(value)
            ship.is_alive = alive
            if not alive:
                ship.hp = 0
                ship.is_spotted = False
                if ship.death_clock is None:
                    ship.death_clock = clock
        elif prop_name == "visibilityFlags":
            ship.visibility_flags = int(value)

    def on_minimap_vision_info(self, ships_diff: list[dict[str, Any]], clock: float) -> None:
        """核心点亮 / 灭点（Unspotted）状态机。"""
        for item in ships_diff:
            vid = int(item.get("vehicleID", 0))
            packed = int(item.get("packedData", 0))
            ship = self.ships.get(vid)
            if ship is None or not ship.is_alive:
                continue

            x_raw = packed & 0x7FF
            y_raw = (packed >> 11) & 0x7FF
            yaw_raw = (packed >> 22) & 0xFF
            is_disappearing = (packed >> 31) & 1

            is_unspot_sentinel = (x_raw == 0 and y_raw == 0) or (is_disappearing == 1)

            if is_unspot_sentinel:
                # 灭点！保留最后已知坐标与航向，供渲染器绘制灭点图标 + 中文船名
                if ship.is_spotted and ship.meta.relation == RELATION_ENEMY:
                    self.total_unspot_events += 1
                if ship.meta.team_id != self.ally_team_id:
                    ship.is_spotted = False
                continue

            wx = x_raw / 2047.0 * 5000.0 - 2500.0
            wz = y_raw / 2047.0 * 5000.0 - 2500.0
            yaw_rad = yaw_raw / 256.0 * (2.0 * math.pi) - math.pi

            if not ship.is_spotted and ship.meta.relation == RELATION_ENEMY:
                self.total_spot_events += 1

            ship.is_spotted = True
            ship.has_been_spotted = True
            ship.last_spotted_clock = clock

            # 若船只当前不在 3D AOI（或超过 1.2 秒未收到高精度 Position 包），使用小地图包坐标
            if not ship.in_aoi or (clock - ship.last_aoi_pos_clock) > 1.2:
                ship.x = wx
                ship.z = wz
                ship.yaw_rad = yaw_rad
                self._record_ship_track(vid, clock, wx, wz, yaw_rad)

    # ---------------- 烟雾实体事件 ----------------

    def on_smoke_create(self, entity_id: int, x: float, z: float, state: dict[str, Any], clock: float) -> None:
        radius = float(state.get("radius") or state.get("bcRadius") or 17.0)
        raw_pts = state.get("points") or []
        pts: list[tuple[float, float]] = []
        for pt in raw_pts:
            if isinstance(pt, (tuple, list)) and len(pt) >= 2:
                # 兼容 VECTOR2 (x, z) 与 VECTOR3 (x, y, z)
                px = float(pt[0])
                pz = float(pt[2] if len(pt) >= 3 else pt[1])
                pts.append((px, pz))
        if not pts:
            pts.append((x, z))
        self.smokes[entity_id] = _MutableSmoke(
            entity_id=entity_id,
            radius_bw=radius,
            points=pts,
            created_clock=clock,
        )
        self.total_smokes_seen += 1

    def on_smoke_points_update(self, entity_id: int, raw_points: list[Any]) -> None:
        smoke = self.smokes.get(entity_id)
        if smoke is None:
            return
        pts: list[tuple[float, float]] = []
        for pt in raw_points:
            if isinstance(pt, (tuple, list)) and len(pt) >= 2:
                px = float(pt[0])
                pz = float(pt[2] if len(pt) >= 3 else pt[1])
                pts.append((px, pz))
        smoke.points = pts

    def on_smoke_property(self, entity_id: int, prop_name: str, value: Any) -> None:
        smoke = self.smokes.get(entity_id)
        if smoke is None:
            return
        if prop_name == "radius" and float(value) > 0:
            smoke.radius_bw = float(value)

    # ---------------- 占领点 / BattleLogic 事件 ----------------

    def on_zone_create(self, entity_id: int, x: float, z: float, state: dict[str, Any]) -> None:
        comp = state.get("componentsState") or {}
        cp = comp.get("controlPoint")
        cap = comp.get("captureLogic") or {}
        is_cp = isinstance(cp, dict) and bool(cp)
        idx = int(cp.get("index", len(self.zones))) if is_cp else len(self.zones)
        cp_type = int(cp.get("type", 0)) if is_cp else 0
        zone = _MutableZone(
            entity_id=entity_id,
            index=idx,
            x=x,
            z=z,
            radius_bw=float(state.get("radius") or 100.0),
            owner_team=int(state.get("teamId", -1)),
            invader_team=int(cap.get("invaderTeam", -1)),
            progress=float(cap.get("progress", 0.0)),
            both_inside=bool(cap.get("bothInside", False)),
            has_invaders=bool(cap.get("hasInvaders", False)),
            control_point_type=cp_type,
            is_control_point=is_cp,
        )
        self.zones[entity_id] = zone

    def on_zone_state_sync(self, entity_id: int, full_state: dict[str, Any]) -> None:
        zone = self.zones.get(entity_id)
        if zone is None:
            return
        if "teamId" in full_state:
            zone.owner_team = int(full_state["teamId"])
        if "radius" in full_state and float(full_state["radius"]) > 0:
            zone.radius_bw = float(full_state["radius"])
        comp = full_state.get("componentsState")
        if isinstance(comp, dict):
            cap = comp.get("captureLogic")
            if isinstance(cap, dict):
                if "progress" in cap:
                    zone.progress = max(0.0, min(1.0, float(cap["progress"])))
                if "invaderTeam" in cap:
                    zone.invader_team = int(cap["invaderTeam"])
                if "bothInside" in cap:
                    zone.both_inside = bool(cap["bothInside"])
                if "hasInvaders" in cap:
                    zone.has_invaders = bool(cap["hasInvaders"])

    def on_battle_logic_sync(self, full_state: dict[str, Any], clock: float, time_left_changed: bool = False) -> None:
        if "battleStage" in full_state:
            self.battle_stage = int(full_state["battleStage"])
            if self.battle_stage == 0:
                self._battle_started = True
            elif self.battle_stage == 3:
                self.battle_ended_in_replay = True
        if "duration" in full_state and int(full_state["duration"]) > 0:
            self.battle_duration = int(full_state["duration"])
        if "timeLeft" in full_state:
            self.time_left = int(full_state["timeLeft"])
        if "battleResult" in full_state and isinstance(full_state["battleResult"], dict):
            br = full_state["battleResult"]
            raw_wt = br.get("winnerTeamId")
            raw_fr = br.get("finishReason")
            wt_int = int(raw_wt) if raw_wt is not None else None
            fr_int = int(raw_fr) if raw_fr is not None else None
            # 俄服开局初始值为 {'winnerTeamId': -2, 'finishReason': 0}（表示尚未结算）；
            # 真正结算时 finishReason > 0 或 winnerTeamId >= -1（-1=平局，0/1=胜方阵营）
            if (fr_int is not None and fr_int > 0) or (wt_int is not None and wt_int >= -1):
                if wt_int is not None and wt_int >= -1:
                    self.win_team = wt_int
                if fr_int is not None and fr_int > 0:
                    self.finish_reason = fr_int
                self.battle_ended_in_replay = True

        st = full_state.get("state")
        if isinstance(st, dict):
            missions = st.get("missions")
            if isinstance(missions, dict):
                ws = missions.get("teamWinScore")
                if ws is not None and int(ws) > 0:
                    self.win_score = int(ws)
                ts = missions.get("teamsScore")
                if isinstance(ts, list):
                    for item in ts:
                        if isinstance(item, dict) and "teamId" in item and "score" in item:
                            self.team_scores[int(item["teamId"])] = int(item["score"])
                hold = missions.get("hold")
                if isinstance(hold, list) and hold:
                    self.hold_rules = hold

        # 战斗开始后（battleStage == 0）采样控制：
        # - 均匀采样模式（传入 seconds_per_frame）：在首次 timeLeft 递减锚定起点，后续由 on_clock_tick 按步长均匀采样；
        # - 经典模式（seconds_per_frame=None）：每当 timeLeft 递减即采样 1 帧（每秒 1 帧）。
        if time_left_changed and self.battle_stage == 0 and not self._battle_ended:
            if self._uniform_sampling:
                if not self._sampling_active:
                    self._sampling_active = True
                    self._last_snapshot_time_left = self.time_left
                    self._emit_frame(clock)
                    self._next_sample_clock = clock + self.seconds_per_frame
                elif self._last_snapshot_time_left is None or self.time_left < self._last_snapshot_time_left:
                    self._last_snapshot_time_left = self.time_left
            else:
                if self._last_snapshot_time_left is None or self.time_left < self._last_snapshot_time_left:
                    self._last_snapshot_time_left = self.time_left
                    self._emit_frame(clock)

    def on_clock_tick(self, clock: float) -> None:
        """在均匀步长采样模式下按战局时钟推进采样帧（实现倍速与输出帧率解耦）。"""
        if clock > self._max_valid_clock:
            self._max_valid_clock = clock
        if self._pov_death_pending_reconcile and clock > self._pov_death_clock + 0.001:
            self._reconcile_incoming_damage(self._pov_death_clock, killer_vid=self._pov_killer_vid)
            self._pov_death_pending_reconcile = False
        if not self._uniform_sampling or not self._sampling_active or self._battle_ended:
            return
        if self._next_sample_clock is None or clock < self._next_sample_clock:
            return
        emitted = 0
        # 防止异常回放时间戳跳变导致死循环（单次最多补齐 60 帧）
        while self._next_sample_clock is not None and clock >= self._next_sample_clock and emitted < 60:
            self._emit_frame(self._next_sample_clock)
            self._next_sample_clock += self.seconds_per_frame
            emitted += 1
        if self._next_sample_clock is not None and clock >= self._next_sample_clock:
            self._next_sample_clock = clock + self.seconds_per_frame

    def on_battle_end(self, clock: float) -> None:
        self.battle_ended_in_replay = True
        if self._pov_death_pending_reconcile:
            self._reconcile_incoming_damage(self._pov_death_clock, killer_vid=self._pov_killer_vid)
            self._pov_death_pending_reconcile = False
        self._reconcile_incoming_damage(clock, killer_vid=0)
        if not self._battle_ended:
            self._emit_frame(clock)
            self._battle_ended = True

    # ---------------- 战斗动作事件（击沉 / 炮弹 / 鱼雷 / 飞机 / 伤害 / 消耗品） ----------------

    def on_vehicle_death(self, victim_id: int, killer_id: int, death_reason_id: int, clock: float) -> None:
        victim = self.ships.get(victim_id)
        if victim is not None:
            victim.is_alive = False
            victim.hp = 0
            victim.is_spotted = False
            victim.death_clock = clock
        killer = self.ships.get(killer_id)
        if killer is not None and killer_id != victim_id:
            # 同阵营误伤不计击杀数，敌方击沉累加
            if victim is None or killer.meta.team_id != victim.meta.team_id:
                killer.kills_count += 1
        if killer_id == self.player_vehicle_id and victim_id != self.player_vehicle_id:
            self.self_kills += 1
        if victim_id == self.player_vehicle_id and self.player_vehicle_id > 0:
            self._pov_death_pending_reconcile = True
            self._pov_death_clock = clock
            self._pov_killer_vid = killer_id

        reason_zh = DEATH_REASON_ZH.get(death_reason_id, "击沉")
        self.kills.append(
            KillEvent(
                clock=clock,
                victim_vehicle_id=victim_id,
                killer_vehicle_id=killer_id,
                death_type_id=death_reason_id,
                death_type_zh=reason_zh,
            )
        )

    def on_chat_message(self, sender_id: int, channel: str, text: str, clock: float) -> None:
        clean_text = text.replace("\r", " ").replace("\n", " ").strip()
        if not clean_text:
            return
        vid = (
            self.chat_sender_to_vehicle.get(sender_id)
            or self.avatar_to_vehicle.get(sender_id)
            or self.db_to_vehicle.get(sender_id)
            or (sender_id if sender_id in self.ships else None)
        )
        ship = self.ships.get(vid) if vid is not None else None
        if ship is not None:
            m = ship.meta
            sender_name = m.player_name
            sender_clan = m.clan_tag
            sender_ship_zh = m.zh_name
            sender_rel = m.relation
        else:
            vid = None
            sender_name = "系统" if sender_id == 0 else f"玩家#{sender_id}"
            sender_clan = ""
            sender_ship_zh = ""
            sender_rel = 9

        chan_zh = CHAT_CHANNEL_ZH.get(channel, "队伍" if "team" in channel else "全部")
        self.chat_messages.append(
            ChatMessage(
                clock=clock,
                time_left=self.time_left,
                sender_vehicle_id=vid,
                sender_name=sender_name,
                sender_clan=sender_clan,
                sender_ship_zh=sender_ship_zh,
                sender_relation=sender_rel,
                channel=channel,
                channel_zh=chan_zh,
                text=clean_text,
            )
        )

    def on_damage_stat(self, stat_dict: dict[Any, Any]) -> None:
        for k, v in stat_dict.items():
            if isinstance(k, (tuple, list)) and len(k) == 2 and isinstance(v, (tuple, list)) and len(v) >= 2:
                self.damage_stat_map[(int(k[0]), int(k[1]))] = (int(v[0]), float(v[1]))

    def on_victim_damage_stat(self, victim_dmg: dict[int, float]) -> None:
        """同步主角对各敌舰累计输出伤害（Avatar.receiveDamageStat 第 2 参数，覆写语义，忽略 0.0 阵亡占位）。"""
        for vid, val in victim_dmg.items():
            try:
                vid_int = int(vid)
                val_f = float(val)
            except (TypeError, ValueError):
                continue
            if vid_int > 0 and val_f > 0.0:
                self._outgoing_damage_by_victim[vid_int] = val_f

    def on_incoming_shell_info(self, attacker_vid: int, dmg: float, clock: float) -> None:
        """记录命中主角的来袭伤害事件（Avatar.receiveShellInfo, flags & 1 != 0），用于阵亡瞬间的未刷新伤害归因。"""
        if attacker_vid <= 0 or dmg <= 0.0:
            return
        cutoff = clock - 3.0
        if self._pending_incoming_shells:
            self._pending_incoming_shells = [
                item for item in self._pending_incoming_shells if float(item[0]) >= cutoff
            ]
        self._pending_incoming_shells.append([float(clock), int(attacker_vid), float(dmg)])

    def _flush_buffered_incoming_for_pov(self) -> None:
        if self.player_vehicle_id <= 0 or not self._pending_incoming_by_target:
            return
        buffered = self._pending_incoming_by_target.pop(self.player_vehicle_id, None)
        self._pending_incoming_by_target.clear()
        if buffered:
            for clk, entries in buffered:
                self._apply_pov_damages_on_ship(entries, clk)

    def on_vehicle_damages_on_ship(self, eid: int, entries: list[dict[str, Any]], clock: float) -> None:
        """处理 Vehicle.receiveDamagesOnShip：累加主角承受来自各攻击者的即时与周期伤害。"""
        if not entries:
            return
        if self.player_vehicle_id <= 0:
            self._pending_incoming_by_target.setdefault(eid, []).append((clock, list(entries)))
            return
        if eid != self.player_vehicle_id:
            return
        self._apply_pov_damages_on_ship(entries, clock)

    def _apply_pov_damages_on_ship(self, entries: list[dict[str, Any]], clock: float) -> None:
        cutoff = clock - 3.0
        if self._pending_incoming_shells:
            self._pending_incoming_shells = [
                item for item in self._pending_incoming_shells if float(item[0]) >= cutoff
            ]
        for item in entries:
            if not isinstance(item, dict):
                continue
            try:
                att_vid = int(item.get("vehicleID", 0) or 0)
                inst = float(item.get("instantDamage", 0.0) or 0.0)
                per = float(item.get("periodicDamage", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            tot = inst + per
            if att_vid <= 0 or tot <= 0.0:
                continue
            self._incoming_damage_by_attacker[att_vid] = (
                self._incoming_damage_by_attacker.get(att_vid, 0.0) + tot
            )
            if per > 0.0:
                self._recent_periodic_attackers[att_vid] = (clock, per)
            if inst > 0.0 and self._pending_incoming_shells:
                rem_inst = inst
                consumed_count = 0
                new_pending: list[list[Any]] = []
                for p_item in self._pending_incoming_shells:
                    if rem_inst > 0.0 and int(p_item[1]) == att_vid:
                        p_dmg = float(p_item[2])
                        if consumed_count > 0 and rem_inst <= 0.5 * consumed_count and p_dmg > rem_inst * 2.0:
                            rem_inst = 0.0
                            new_pending.append(p_item)
                            continue
                        if p_dmg <= rem_inst:
                            rem_inst -= p_dmg
                            consumed_count += 1
                            continue
                        leftover = p_dmg - rem_inst
                        if leftover <= 0.5 * (consumed_count + 1) and leftover < p_dmg * 0.1:
                            rem_inst = 0.0
                            consumed_count += 1
                            continue
                        p_item[2] = leftover
                        rem_inst = 0.0
                        consumed_count += 1
                    new_pending.append(p_item)
                self._pending_incoming_shells = new_pending

    def _reconcile_incoming_damage(self, clock: float, killer_vid: int = 0) -> None:
        """在主角阵亡后或战局结束时，将尚未刷新的最后一拍血量损失归因到对应攻击者。"""
        if self.player_vehicle_id <= 0:
            return
        own = self.ships.get(self.player_vehicle_id)
        if own is None:
            return
        if not own.is_alive and own.last_health is not None and own.last_health > 0.0:
            self._update_ship_health(own, 0.0)

        pov_hp_lost = own.hp_lost
        recorded = sum(self._incoming_damage_by_attacker.values())
        residual = pov_hp_lost - recorded
        if residual <= 0.5:
            if not own.is_alive:
                self._pending_incoming_shells.clear()
            return

        cutoff = clock - 2.0
        recent_shells: list[tuple[float, int, float]] = [
            (float(item[0]), int(item[1]), float(item[2]))
            for item in self._pending_incoming_shells
            if float(item[0]) >= cutoff and int(item[1]) > 0 and float(item[2]) > 0.0
        ]
        if recent_shells:
            by_att: dict[int, float] = {}
            for _t, att_vid, dmg in recent_shells:
                by_att[att_vid] = by_att.get(att_vid, 0.0) + dmg
            pending_total = sum(by_att.values())
            if pending_total > 0.0:
                if pending_total <= residual + 2.0:
                    if pending_total <= residual:
                        for att_vid, amt in by_att.items():
                            self._incoming_damage_by_attacker[att_vid] = (
                                self._incoming_damage_by_attacker.get(att_vid, 0.0) + amt
                            )
                        residual -= pending_total
                        if 0.0 < residual <= 2.0:
                            target_att = (
                                killer_vid
                                if (killer_vid > 0 and killer_vid in by_att)
                                else max(by_att.items(), key=lambda kv: kv[1])[0]
                            )
                            self._incoming_damage_by_attacker[target_att] = (
                                self._incoming_damage_by_attacker.get(target_att, 0.0) + residual
                            )
                            residual = 0.0
                    else:
                        scale = residual / pending_total
                        for att_vid, amt in by_att.items():
                            self._incoming_damage_by_attacker[att_vid] = (
                                self._incoming_damage_by_attacker.get(att_vid, 0.0) + amt * scale
                            )
                        residual = 0.0
                else:
                    rem = residual
                    ordered_shells = sorted(
                        recent_shells,
                        key=lambda x: (1 if (killer_vid > 0 and x[1] == killer_vid) else 0, x[0]),
                        reverse=True,
                    )
                    for _t, att_vid, dmg in ordered_shells:
                        if rem <= 1e-6:
                            break
                        take = min(rem, dmg)
                        self._incoming_damage_by_attacker[att_vid] = (
                            self._incoming_damage_by_attacker.get(att_vid, 0.0) + take
                        )
                        rem -= take
                    residual = rem
            self._pending_incoming_shells.clear()

        if residual > 0.5:
            if killer_vid > 0 and killer_vid != self.player_vehicle_id:
                self._incoming_damage_by_attacker[killer_vid] = (
                    self._incoming_damage_by_attacker.get(killer_vid, 0.0) + residual
                )
            else:
                active_periodic = [
                    (att_vid, t, per_dmg)
                    for att_vid, (t, per_dmg) in self._recent_periodic_attackers.items()
                    if (clock - t) <= 2.5 and att_vid > 0 and att_vid != self.player_vehicle_id
                ]
                if active_periodic:
                    active_periodic.sort(key=lambda x: (x[1], x[2]), reverse=True)
                    best_att = active_periodic[0][0]
                    self._incoming_damage_by_attacker[best_att] = (
                        self._incoming_damage_by_attacker.get(best_att, 0.0) + residual
                    )

    def _snapshot_damage_tables(self) -> tuple[tuple[ShipDamageEntry, ...], tuple[ShipDamageEntry, ...]]:
        dealt_items = [
            (vid, int(round(val)))
            for vid, val in self._outgoing_damage_by_victim.items()
            if int(round(val)) > 0
        ]
        dealt_items.sort(key=lambda kv: (-kv[1], kv[0]))
        self_damage_dealt = tuple(
            ShipDamageEntry(vehicle_id=vid, damage=dmg) for vid, dmg in dealt_items
        )

        taken_items = [
            (vid, int(round(val)))
            for vid, val in self._incoming_damage_by_attacker.items()
            if int(round(val)) > 0
        ]
        taken_items.sort(key=lambda kv: (-kv[1], kv[0]))
        self_damage_taken = tuple(
            ShipDamageEntry(vehicle_id=vid, damage=dmg) for vid, dmg in taken_items
        )
        return self_damage_dealt, self_damage_taken

    def on_artillery_shots(self, packs: list[dict[str, Any]], clock: float) -> None:
        for pack in packs:
            owner_id = int(pack.get("ownerID", 0))
            params_id = int(pack.get("paramsID", 0))
            owner = self.ships.get(owner_id)
            rel = owner.meta.relation if owner else RELATION_ENEMY
            proj = self.store.get_projectile(params_id)
            ammo_type = (proj.get("ammo_type") if proj else "") or "HE"
            if ammo_type not in {"HE", "AP", "CS"}:
                ammo_type = "HE"
            is_sec = bool(proj.get("is_secondary")) if proj else False

            shots = pack.get("shots") or []
            # 为防止同齐射 12 根炮管重叠过密，最多采样 4 发代表性弹道
            step = max(1, len(shots) // 4)
            for s in shots[::step]:
                pos = s.get("pos")
                tpos = s.get("tarPos")
                if not pos or not tpos:
                    continue
                server_time_left = float(s.get("serverTimeLeft", 10.0) or 10.0)
                # BigWorld serverTimeLeft / 2.75 ≈ 实际飞行秒数
                flight_time = max(1.0, min(22.0, server_time_left / 2.75))
                self.shells.append(
                    _MutableShell(
                        owner_id=owner_id,
                        relation=rel,
                        ammo_type=ammo_type,
                        is_secondary=is_sec,
                        x0=float(pos[0]),
                        z0=float(pos[2]),
                        x1=float(tpos[0]),
                        z1=float(tpos[2]),
                        start_clock=clock,
                        flight_time=flight_time,
                    )
                )

    def on_torpedoes(self, packs: list[dict[str, Any]], clock: float) -> None:
        for pack in packs:
            owner_id = int(pack.get("ownerID", 0))
            params_id = int(pack.get("paramsID", 0))
            owner = self.ships.get(owner_id)
            team_id = owner.meta.team_id if owner else self.enemy_team_id
            rel = owner.meta.relation if owner else RELATION_ENEMY
            proj = self.store.get_projectile(params_id)
            max_dist_bw = float(proj.get("max_dist", 0.0) or 0.0) / 30.0 if proj else 0.0

            for torp in pack.get("torpedoes") or []:
                pos = torp.get("pos")
                tdir = torp.get("dir")
                shot_id = int(torp.get("shotID", 0))
                if not pos or not tdir:
                    continue
                vx = float(tdir[0])
                vz = float(tdir[2])
                speed_bw = math.hypot(vx, vz)
                if speed_bw < 0.05:
                    speed_bw = 3.5
                yaw = math.atan2(vx, vz)
                key = f"{owner_id}:{shot_id}"
                max_life = (max_dist_bw / speed_bw) if (max_dist_bw > 10 and speed_bw > 0.1) else 110.0
                self.torpedoes[key] = _MutableTorpedo(
                    key=key,
                    owner_id=owner_id,
                    team_id=team_id,
                    relation=rel,
                    x=float(pos[0]),
                    z=float(pos[2]),
                    vx=vx,
                    vz=vz,
                    yaw_rad=yaw,
                    speed_bw=speed_bw,
                    last_clock=clock,
                    spawn_clock=clock,
                    max_life_sec=min(160.0, max(25.0, max_life)),
                )

    def on_torpedo_direction(
        self, owner_id: int, shot_id: int, pos: tuple[float, float, float], yaw: float, clock: float
    ) -> None:
        key = f"{owner_id}:{shot_id}"
        t = self.torpedoes.get(key)
        if t is None:
            return
        t.x = float(pos[0])
        t.z = float(pos[2])
        if abs(math.degrees(yaw) - 360.0) > 1.0:
            t.yaw_rad = yaw
            t.vx = math.sin(yaw) * t.speed_bw
            t.vz = math.cos(yaw) * t.speed_bw
        t.last_clock = clock

    def on_shot_kills(self, packs: list[dict[str, Any]]) -> None:
        for pack in packs:
            owner_id = int(pack.get("ownerID", 0))
            for k in pack.get("kills") or []:
                shot_id = int(k.get("shotID", 0))
                self.torpedoes.pop(f"{owner_id}:{shot_id}", None)

    def on_plane_add(
        self,
        plane_id: int,
        team_id: int,
        params_id: int,
        pos: tuple[float, float],
        purpose: int,
        clock: float = 0.0,
    ) -> None:
        rel = RELATION_ALLY if team_id == self.ally_team_id else RELATION_ENEMY
        ac = self.store.get_aircraft(params_id)
        icon_name = str(ac["icon_name"]) if (ac and ac.get("icon_name")) else "bomber_he"
        is_cons = bool(ac.get("is_consumable")) if ac else False
        px, pz = float(pos[0]), float(pos[1])
        self.planes[plane_id] = _MutablePlane(
            plane_id=plane_id,
            team_id=team_id,
            relation=rel,
            x=px,
            z=pz,
            prev_x=px,
            prev_z=pz,
            purpose=purpose,
            params_id=params_id,
            icon_name=icon_name,
            is_consumable=is_cons,
            last_clock=clock,
        )
        self._plane_tracks[plane_id] = [(clock, px, pz)]

    def on_plane_update(self, plane_id: int, pos: tuple[float, float], clock: float = 0.0) -> None:
        p = self.planes.get(plane_id)
        if p is None:
            return
        nx, nz = float(pos[0]), float(pos[1])
        dx = nx - p.x
        dz = nz - p.z
        if abs(dx) > 0.5 or abs(dz) > 0.5:
            p.yaw_rad = math.atan2(dx, dz)
        p.prev_x, p.prev_z = p.x, p.z
        p.x, p.z = nx, nz
        p.last_clock = clock
        track = self._plane_tracks.setdefault(plane_id, [])
        if track and abs(clock - track[-1][0]) < 0.05:
            track[-1] = (clock, nx, nz)
        else:
            track.append((clock, nx, nz))

    def on_plane_deactivate(self, plane_id: int) -> None:
        p = self.planes.get(plane_id)
        if p is not None and not p.is_consumable:
            p.purpose = 1

    def on_plane_remove(self, plane_id: int, clock: float = 0.0) -> None:
        _ = clock
        self.planes.pop(plane_id, None)

    def on_ward_add(self, squadron_id: int, ward_info: Any, clock: float) -> None:
        """记录圆形战机巡逻/防空圈（标准巡逻机 wardTypes&2、27.1 法系支援拦截机 &4 与巡逻中队攻击圈 &64）。"""
        if not isinstance(ward_info, dict):
            return
        ward_shape = int(ward_info.get("wardShape", -1))
        ward_types = int(ward_info.get("wardTypes", 0))
        # 仅保留圆形防空/巡逻区（排除烟雾矩形 wardShape!=0 及纯侦察/增益区）
        if ward_shape != 0 or (ward_types & (2 | 4 | 64)) == 0:
            return
        pos = ward_info.get("position")
        wsize = ward_info.get("wardSize")
        if not pos or not wsize or len(pos) < 3 or len(wsize) < 2:
            return
        radius_bw = float(wsize[1] or wsize[0] or 0.0)
        if radius_bw <= 5.0:
            return
        team_id = int(ward_info.get("teamId", self.enemy_team_id))
        rel = RELATION_ALLY if team_id == self.ally_team_id else RELATION_ENEMY
        rem = float(ward_info.get("timeRemaining", 60.0) or 60.0)
        self.fighter_wards[squadron_id] = _MutableFighterWard(
            squadron_id=squadron_id,
            team_id=team_id,
            relation=rel,
            x=float(pos[0]),
            z=float(pos[2]),
            radius_bw=radius_bw,
            expires_clock=clock + max(2.0, rem) + 1.5,
        )

    def on_ward_remove(self, squadron_id: int) -> None:
        self.fighter_wards.pop(squadron_id, None)

    # ---------------- 勋带与消耗品状态机 ----------------

    def _resolve_ribbon_main(self, sub_ribbon_id: int) -> tuple[int, str]:
        resolver = getattr(self.store, "resolve_ribbon_main", None)
        if callable(resolver):
            try:
                res = resolver(sub_ribbon_id)
                if isinstance(res, (tuple, list)) and len(res) >= 2:
                    return int(res[0]), str(res[1])
            except Exception:
                pass
        return int(sub_ribbon_id), f"ribbon_{sub_ribbon_id}"

    def _resolve_consumable_type_name(self, consumable_type_id: int) -> str:
        resolver = getattr(self.store, "resolve_consumable_type_name", None)
        if callable(resolver):
            try:
                name = resolver(consumable_type_id)
                if name:
                    return str(name)
            except Exception:
                pass
        return _FALLBACK_CONSUMABLE_TYPE_NAMES.get(consumable_type_id, f"c_{consumable_type_id}")

    def _resolve_ship_consumable_info(
        self, vehicle_id: int, consumable_type_id: int
    ) -> tuple[dict[str, Any], bool]:
        """解析指定舰船某个消耗品槽位的变体参数；兼容尚未实现新接口的旧版/测试 store。"""
        ship = self.ships.get(vehicle_id)
        ship_params_id = ship.meta.ship_params_id if ship is not None else 0
        equipped_ids = ship.meta.equipped_params_ids if ship is not None else ()
        fallback_ctype = self._resolve_consumable_type_name(consumable_type_id)

        resolver = getattr(self.store, "resolve_ship_consumable_info", None)
        if callable(resolver):
            try:
                res = resolver(ship_params_id, equipped_ids, consumable_type_id)
                if isinstance(res, dict):
                    ctype = str(res.get("consumable_type") or fallback_ctype)
                    info = {
                        "consumable_type": ctype,
                        "icon_key": str(res.get("icon_key") or ctype),
                        "work_time": float(res.get("work_time", 0.0) or 0.0),
                        "reload_time": float(res.get("reload_time", 0.0) or 0.0),
                        "preparation_time": float(res.get("preparation_time", 0.0) or 0.0),
                        "num_consumables": int(
                            res["num_consumables"] if res.get("num_consumables") is not None else -1
                        ),
                        "dist_ship_bw": float(res.get("dist_ship_bw", 0.0) or 0.0),
                        "dist_torpedo_bw": float(res.get("dist_torpedo_bw", 0.0) or 0.0),
                        "radius_bw": float(res.get("radius_bw", 0.0) or 0.0),
                    }
                    return info, (ship is not None and ship_params_id > 0)
            except Exception:
                pass

        default_dist = 166.7 if fallback_ctype == "sonar" else (333.3 if fallback_ctype == "rls" else 0.0)
        return (
            {
                "consumable_type": fallback_ctype,
                "icon_key": fallback_ctype,
                "work_time": 0.0,
                "reload_time": 0.0,
                "preparation_time": 0.0,
                "num_consumables": -1,
                "dist_ship_bw": default_dist,
                "dist_torpedo_bw": 0.0,
                "radius_bw": 0.0,
            },
            False,
        )

    def _sync_minimap_consumable_ring(
        self,
        vehicle_id: int,
        consumable_id: int,
        consumable_type: str,
        dist_ship_bw: float,
        expires_clock: float,
    ) -> None:
        ship = self.ships.get(vehicle_id)
        if ship is None:
            return
        if consumable_type == "sonar":
            radius_bw = dist_ship_bw if dist_ship_bw > 0.0 else 166.7
        elif consumable_type == "rls":
            radius_bw = dist_ship_bw if dist_ship_bw > 0.0 else 333.3
        else:
            radius_bw = 0.0
        ship.active_consumables[consumable_id] = ActiveConsumable(
            consumable_type=consumable_type,
            consumable_id=consumable_id,
            radius_bw=radius_bw,
            expires_clock=expires_clock,
        )

    def _refresh_vehicle_consumable_meta(self, vehicle_id: int, clock: float | None = None) -> None:
        slots = self._vehicle_consumables.get(vehicle_id)
        ship = self.ships.get(vehicle_id)
        if not slots or ship is None:
            return
        if not callable(getattr(self.store, "resolve_ship_consumable_info", None)):
            return
        now_clock = self._max_valid_clock if clock is None else clock
        for slot in slots:
            if slot.metadata_resolved:
                continue
            info, resolved = self._resolve_ship_consumable_info(vehicle_id, slot.consumable_type_id)
            if not resolved:
                continue
            slot.metadata_resolved = True
            slot.consumable_type = info["consumable_type"]
            slot.icon_key = info["icon_key"]
            slot.dist_ship_bw = info["dist_ship_bw"]
            slot.dist_torpedo_bw = info["dist_torpedo_bw"]
            slot.radius_bw = info["radius_bw"]
            if not slot.has_server_work_time and info["work_time"] > 0.0:
                slot.work_time = info["work_time"]
            if info["reload_time"] > 0.0:
                slot.reload_time = info["reload_time"]
            if info["preparation_time"] > 0.0:
                slot.prep_time = info["preparation_time"]

            if slot.state == CONSUMABLE_STATE_AT_WORK and slot.work_time > slot.state_duration:
                slot.state_duration = slot.work_time
                slot.state_end_clock = slot.state_start_clock + slot.state_duration
            elif slot.state == CONSUMABLE_STATE_RELOAD and slot.reload_time > slot.state_duration:
                slot.state_duration = slot.reload_time
                slot.state_end_clock = slot.state_start_clock + slot.state_duration
            elif slot.state == CONSUMABLE_STATE_PREPARATION and slot.prep_time > slot.state_duration:
                slot.state_duration = slot.prep_time
                slot.state_end_clock = slot.state_start_clock + slot.state_duration

            if (
                slot.state == CONSUMABLE_STATE_AT_WORK
                and slot.consumable_type in ("sonar", "rls")
                and slot.state_end_clock > now_clock
            ):
                self._sync_minimap_consumable_ring(
                    vehicle_id=vehicle_id,
                    consumable_id=slot.consumable_type_id,
                    consumable_type=slot.consumable_type,
                    dist_ship_bw=slot.dist_ship_bw,
                    expires_clock=slot.state_end_clock,
                )

    def _advance_consumable_slot(self, slot: _MutableConsumableSlot, clock: float) -> None:
        """按战局时钟推进单个消耗品槽位的定时状态转换（AT_WORK -> RELOAD/NO_AMMO/READY, RELOAD/PREP -> READY）。"""
        if (
            slot.state == CONSUMABLE_STATE_AT_WORK
            and slot.state_end_clock > 0.0
            and clock >= slot.state_end_clock
        ):
            work_end = slot.state_end_clock
            if slot.reload_time > 0.0:
                slot.cooldown_end_clock = work_end + slot.reload_time
            if slot.num_uses_left == 0:
                slot.state = CONSUMABLE_STATE_NO_AMMO
                slot.state_start_clock = work_end
                slot.state_duration = 0.0
                slot.state_end_clock = 0.0
            elif slot.reload_time > 0.0:
                slot.state = CONSUMABLE_STATE_RELOAD
                slot.state_start_clock = work_end
                slot.state_duration = slot.reload_time
                slot.state_end_clock = work_end + slot.reload_time
            else:
                slot.state = CONSUMABLE_STATE_READY
                slot.state_start_clock = work_end
                slot.state_duration = 0.0
                slot.state_end_clock = 0.0

        if (
            slot.state in (CONSUMABLE_STATE_RELOAD, CONSUMABLE_STATE_PREPARATION)
            and slot.state_end_clock > 0.0
            and clock >= slot.state_end_clock
        ):
            slot.state = CONSUMABLE_STATE_READY
            slot.state_start_clock = slot.state_end_clock
            slot.state_duration = 0.0
            slot.state_end_clock = 0.0

    def on_ribbons_sync(self, ribbons_list: list[Any], clock: float) -> None:
        """同步主角当前累计子勋带列表（Avatar.privateVehicleState.ribbons）。"""
        _ = clock
        if not isinstance(ribbons_list, list):
            return
        for item in ribbons_list:
            if not isinstance(item, dict):
                continue
            raw_rid = item.get("ribbonId")
            raw_cnt = item.get("count")
            if raw_rid is None or raw_cnt is None:
                continue
            try:
                rid = int(raw_rid)
                cnt = int(raw_cnt)
            except (TypeError, ValueError):
                continue
            self._sub_ribbons[rid] = cnt
            if cnt > 0:
                main_id, _main_name = self._resolve_ribbon_main(rid)
                if main_id not in self._main_ribbon_order:
                    self._main_ribbon_order.append(main_id)

    def on_set_consumables(
        self,
        vehicle_id: int,
        slots: list[tuple[int, int, int, bool, float]],
        clock: float,
    ) -> None:
        """同步舰船消耗品快捷栏（支持任意舰船及在 attached_vehicle 之前到达）。"""
        prev_by_cid = {
            s.consumable_type_id: s for s in self._vehicle_consumables.get(vehicle_id, ())
        }
        new_slots: list[_MutableConsumableSlot] = []
        ship = self.ships.get(vehicle_id)

        for cid, state, num_uses_left, is_enabled, time_passed in slots:
            tp = max(0.0, float(time_passed))
            info, resolved = self._resolve_ship_consumable_info(vehicle_id, cid)
            prev = prev_by_cid.get(cid)
            has_server_wt = bool(prev is not None and prev.has_server_work_time and prev.work_time > 0.0)
            work_time = prev.work_time if has_server_wt else info["work_time"]
            reload_time = info["reload_time"]
            prep_time = info["preparation_time"]

            if state == CONSUMABLE_STATE_AT_WORK:
                dur = max(work_time, tp + 0.1)
                state_start = clock - tp
                state_end = state_start + dur
            elif state == CONSUMABLE_STATE_RELOAD:
                dur = max(reload_time, tp + 0.1)
                state_start = clock - tp
                state_end = state_start + dur
            elif state == CONSUMABLE_STATE_PREPARATION:
                dur = max(prep_time, tp + 0.1)
                state_start = clock - tp
                state_end = state_start + dur
            else:
                dur = 0.0
                state_start = clock
                state_end = 0.0

            slot = _MutableConsumableSlot(
                consumable_type_id=cid,
                consumable_type=info["consumable_type"],
                icon_key=info["icon_key"],
                state=state,
                num_uses_left=num_uses_left,
                is_enabled=is_enabled,
                work_time=work_time,
                reload_time=reload_time,
                prep_time=prep_time,
                dist_ship_bw=info["dist_ship_bw"],
                dist_torpedo_bw=info["dist_torpedo_bw"],
                radius_bw=info["radius_bw"],
                state_start_clock=state_start,
                state_end_clock=state_end,
                state_duration=dur,
                metadata_resolved=resolved,
                has_server_work_time=has_server_wt,
            )
            new_slots.append(slot)

            # 舰船进入 AOI 时若水听/雷达正处于 AT_WORK，同步其小地图探测环
            if ship is not None and slot.consumable_type in ("sonar", "rls"):
                if state == CONSUMABLE_STATE_AT_WORK:
                    rem = max(0.0, state_end - clock)
                    if rem > 0.0:
                        self._sync_minimap_consumable_ring(
                            vehicle_id=vehicle_id,
                            consumable_id=cid,
                            consumable_type=slot.consumable_type,
                            dist_ship_bw=slot.dist_ship_bw,
                            expires_clock=clock + rem,
                        )
                else:
                    ship.active_consumables.pop(cid, None)

        self._vehicle_consumables[vehicle_id] = new_slots

    def on_consumable_used(self, vehicle_id: int, consumable_id: int, work_time: float, clock: float) -> None:
        slots = self._vehicle_consumables.get(vehicle_id)
        if slots:
            if any(not s.metadata_resolved for s in slots) and vehicle_id in self.ships:
                self._refresh_vehicle_consumable_meta(vehicle_id, clock=clock)
            for slot in slots:
                if slot.consumable_type_id != consumable_id:
                    continue
                self._advance_consumable_slot(slot, clock)
                if slot.num_uses_left > 0:
                    slot.num_uses_left -= 1
                if work_time > 0.0:
                    slot.state = CONSUMABLE_STATE_AT_WORK
                    slot.work_time = work_time
                    slot.has_server_work_time = True
                    slot.state_start_clock = clock
                    slot.state_duration = work_time
                    slot.state_end_clock = clock + work_time
                else:
                    if slot.reload_time > 0.0:
                        slot.cooldown_end_clock = clock + slot.reload_time
                    if slot.num_uses_left == 0:
                        slot.state = CONSUMABLE_STATE_NO_AMMO
                        slot.state_start_clock = clock
                        slot.state_duration = 0.0
                        slot.state_end_clock = 0.0
                    elif slot.reload_time > 0.0:
                        slot.state = CONSUMABLE_STATE_RELOAD
                        slot.state_start_clock = clock
                        slot.state_duration = slot.reload_time
                        slot.state_end_clock = clock + slot.reload_time
                    else:
                        slot.state = CONSUMABLE_STATE_READY
                        slot.state_start_clock = clock
                        slot.state_duration = 0.0
                        slot.state_end_clock = 0.0
                break

        ship = self.ships.get(vehicle_id)
        if ship is None or work_time <= 0.0:
            return
        info, _ = self._resolve_ship_consumable_info(vehicle_id, consumable_id)
        self._sync_minimap_consumable_ring(
            vehicle_id=vehicle_id,
            consumable_id=consumable_id,
            consumable_type=info["consumable_type"],
            dist_ship_bw=info["dist_ship_bw"],
            expires_clock=clock + work_time,
        )

    def on_consumable_interrupted(self, vehicle_id: int, consumable_id: int, clock: float) -> None:
        slots = self._vehicle_consumables.get(vehicle_id)
        if slots:
            if any(not s.metadata_resolved for s in slots) and vehicle_id in self.ships:
                self._refresh_vehicle_consumable_meta(vehicle_id, clock=clock)
            for slot in slots:
                if slot.consumable_type_id != consumable_id:
                    continue
                self._advance_consumable_slot(slot, clock)
                if slot.state == CONSUMABLE_STATE_AT_WORK:
                    if slot.reload_time > 0.0:
                        slot.cooldown_end_clock = clock + slot.reload_time
                    if slot.num_uses_left == 0:
                        slot.state = CONSUMABLE_STATE_NO_AMMO
                        slot.state_start_clock = clock
                        slot.state_duration = 0.0
                        slot.state_end_clock = 0.0
                    elif slot.reload_time > 0.0:
                        slot.state = CONSUMABLE_STATE_RELOAD
                        slot.state_start_clock = clock
                        slot.state_duration = slot.reload_time
                        slot.state_end_clock = clock + slot.reload_time
                    else:
                        slot.state = CONSUMABLE_STATE_READY
                        slot.state_start_clock = clock
                        slot.state_duration = 0.0
                        slot.state_end_clock = 0.0
                break

        ship = self.ships.get(vehicle_id)
        if ship is not None:
            ship.active_consumables.pop(consumable_id, None)

    def on_change_consumables_count(
        self, vehicle_id: int, consumable_ids: list[int], delta: int, clock: float
    ) -> None:
        slots = self._vehicle_consumables.get(vehicle_id)
        if not slots or not consumable_ids:
            return
        targets = set(consumable_ids)
        for slot in slots:
            if slot.consumable_type_id not in targets:
                continue
            self._advance_consumable_slot(slot, clock)
            if slot.num_uses_left < 0:
                continue
            prev_state = slot.state
            slot.num_uses_left = max(0, slot.num_uses_left + delta)
            if prev_state == CONSUMABLE_STATE_NO_AMMO and slot.num_uses_left > 0:
                if slot.reload_time > 0.0 and clock < slot.cooldown_end_clock:
                    slot.state = CONSUMABLE_STATE_RELOAD
                    slot.state_start_clock = slot.cooldown_end_clock - slot.reload_time
                    slot.state_duration = slot.reload_time
                    slot.state_end_clock = slot.cooldown_end_clock
                else:
                    slot.state = CONSUMABLE_STATE_READY
                    slot.state_start_clock = clock
                    slot.state_duration = 0.0
                    slot.state_end_clock = 0.0
            elif slot.num_uses_left == 0 and slot.state == CONSUMABLE_STATE_READY:
                slot.state = CONSUMABLE_STATE_NO_AMMO
                slot.state_start_clock = clock
                slot.state_duration = 0.0
                slot.state_end_clock = 0.0

    def on_set_unlimited_consumables(
        self, vehicle_id: int, consumable_ids: list[int], clock: float
    ) -> None:
        slots = self._vehicle_consumables.get(vehicle_id)
        if not slots or not consumable_ids:
            return
        targets = set(consumable_ids)
        for slot in slots:
            if slot.consumable_type_id not in targets:
                continue
            self._advance_consumable_slot(slot, clock)
            slot.num_uses_left = -1
            if slot.state == CONSUMABLE_STATE_NO_AMMO:
                if slot.reload_time > 0.0 and clock < slot.cooldown_end_clock:
                    slot.state = CONSUMABLE_STATE_RELOAD
                    slot.state_start_clock = slot.cooldown_end_clock - slot.reload_time
                    slot.state_duration = slot.reload_time
                    slot.state_end_clock = slot.cooldown_end_clock
                else:
                    slot.state = CONSUMABLE_STATE_READY
                    slot.state_start_clock = clock
                    slot.state_duration = 0.0
                    slot.state_end_clock = 0.0

    def on_set_nullified_consumables(
        self, vehicle_id: int, consumable_ids: list[int], clock: float
    ) -> None:
        slots = self._vehicle_consumables.get(vehicle_id)
        if not slots or not consumable_ids:
            return
        targets = set(consumable_ids)
        for slot in slots:
            if slot.consumable_type_id not in targets:
                continue
            self._advance_consumable_slot(slot, clock)
            slot.num_uses_left = 0
            if slot.state != CONSUMABLE_STATE_AT_WORK:
                slot.state = CONSUMABLE_STATE_NO_AMMO
                slot.state_start_clock = clock
                slot.state_duration = 0.0
                slot.state_end_clock = 0.0

    # ---------------- 时间轴采样与终局整理 ----------------

    def _compute_ttw(self, team_id: int) -> int | None:
        """基于当前已占领点数与规则计算预计点数获胜剩余秒数。"""
        score = self.team_scores.get(team_id, 0)
        if score >= self.win_score:
            return 0
        rate_per_sec = 0.0
        owned_indices = {
            z.index for z in self.zones.values() if z.is_control_point and z.owner_team == team_id
        }
        if self.hold_rules:
            for rule in self.hold_rules:
                reward = float(rule.get("reward", 0) or 0)
                period = float(rule.get("period", 0) or 0)
                cp_indices = set(rule.get("cpIndices") or [])
                if reward > 0 and period > 0:
                    matched = len(owned_indices & cp_indices) if cp_indices else len(owned_indices)
                    rate_per_sec += matched * (reward / period)
        if rate_per_sec <= 0.001:
            return None
        return int(math.ceil((self.win_score - score) / rate_per_sec))

    def _emit_frame(self, clock: float) -> None:
        if self._pov_death_pending_reconcile and clock > self._pov_death_clock + 0.001:
            self._reconcile_incoming_damage(self._pov_death_clock, killer_vid=self._pov_killer_vid)
            self._pov_death_pending_reconcile = False

        # 1. 清理过期弹道、推进鱼雷位置、清理过期消耗品
        active_shells: list[ShellTracer] = []
        still_alive_shells: list[_MutableShell] = []
        for sh in self.shells:
            elapsed = clock - sh.start_clock
            if elapsed < 0 or elapsed > sh.flight_time + 0.5:
                continue
            still_alive_shells.append(sh)
            t0 = max(0.0, (elapsed - 0.9) / sh.flight_time)
            t1 = min(1.0, elapsed / sh.flight_time)
            if t1 > t0:
                active_shells.append(
                    ShellTracer(
                        owner_id=sh.owner_id,
                        relation=sh.relation,
                        ammo_type=sh.ammo_type,
                        is_secondary=sh.is_secondary,
                        x0=sh.x0 + (sh.x1 - sh.x0) * t0,
                        z0=sh.z0 + (sh.z1 - sh.z0) * t0,
                        x1=sh.x0 + (sh.x1 - sh.x0) * t1,
                        z1=sh.z0 + (sh.z1 - sh.z0) * t1,
                    )
                )
        self.shells = still_alive_shells

        active_torps: list[TorpedoState] = []
        expired_torp_keys: list[str] = []
        for key, t in self.torpedoes.items():
            age = clock - t.spawn_clock
            if age > t.max_life_sec or abs(t.x) > 1500 or abs(t.z) > 1500:
                expired_torp_keys.append(key)
                continue
            dt = max(0.0, clock - t.last_clock)
            t.x += t.vx * dt
            t.z += t.vz * dt
            t.last_clock = clock
            active_torps.append(
                TorpedoState(
                    key=t.key,
                    owner_id=t.owner_id,
                    team_id=t.team_id,
                    relation=t.relation,
                    x=t.x,
                    z=t.z,
                    yaw_rad=t.yaw_rad,
                )
            )
        for k in expired_torp_keys:
            self.torpedoes.pop(k, None)

        # 2. 舰船快照与统计
        ship_snaps: dict[int, ShipState] = {}
        unspotted_now = 0
        for vid, s in self.ships.items():
            # 过期消耗品清理
            active_cons = tuple(
                c for c in s.active_consumables.values() if c.expires_clock > clock
            )
            s.active_consumables = {c.consumable_id: c for c in active_cons}

            if s.is_alive and s.has_been_spotted and not s.is_spotted and s.meta.relation == RELATION_ENEMY:
                unspotted_now += 1

            ship_snaps[vid] = ShipState(
                vehicle_id=vid,
                x=s.x,
                z=s.z,
                yaw_rad=s.yaw_rad,
                hp=s.hp,
                max_hp=s.max_hp,
                healable_hp=s.healable_hp,
                is_alive=s.is_alive,
                is_spotted=s.is_spotted,
                has_been_spotted=s.has_been_spotted,
                in_aoi=s.in_aoi,
                is_detected_by_enemy=(s.visibility_flags > 0),
                kills_count=s.kills_count,
                active_consumables=active_cons,
                last_spotted_clock=s.last_spotted_clock,
                death_clock=s.death_clock,
            )

        self.max_concurrent_unspotted = max(self.max_concurrent_unspotted, unspotted_now)

        # 3. 烟雾快照
        smoke_snaps = tuple(
            SmokeState(
                entity_id=sm.entity_id,
                radius_bw=sm.radius_bw,
                points=tuple(sm.points),
                created_clock=sm.created_clock,
            )
            for sm in self.smokes.values()
            if sm.points
        )
        self.max_concurrent_smokes = max(self.max_concurrent_smokes, len(smoke_snaps))

        # 4. 占领点快照
        cp_zones = sorted(
            [z for z in self.zones.values() if z.is_control_point],
            key=lambda z: z.index,
        )
        zone_snaps = tuple(
            CaptureZoneState(
                entity_id=z.entity_id,
                index=z.index,
                label=chr(ord("A") + z.index) if 0 <= z.index < 26 else str(z.index + 1),
                x=z.x,
                z=z.z,
                radius_bw=z.radius_bw,
                owner_team=z.owner_team,
                invader_team=z.invader_team,
                progress=z.progress,
                is_contested=z.both_inside,
                control_point_type=z.control_point_type,
            )
            for z in cp_zones
        )

        # 5. 飞机快照与巡逻战斗机防空圈快照
        plane_snaps = tuple(
            PlaneState(
                plane_id=p.plane_id,
                team_id=p.team_id,
                relation=p.relation,
                x=p.x,
                z=p.z,
                yaw_rad=p.yaw_rad,
                purpose=p.purpose,
                params_id=p.params_id,
                icon_name=p.icon_name,
                is_consumable=p.is_consumable,
            )
            for p in self.planes.values()
        )
        expired_wards = [sid for sid, w in self.fighter_wards.items() if w.expires_clock < clock]
        for sid in expired_wards:
            self.fighter_wards.pop(sid, None)
        ward_snaps = tuple(
            FighterWardState(
                squadron_id=w.squadron_id,
                team_id=w.team_id,
                relation=w.relation,
                x=w.x,
                z=w.z,
                radius_bw=w.radius_bw,
            )
            for w in self.fighter_wards.values()
        )

        # 6. 主角伤害汇总（俄服实测：stat_type 0=对敌伤害, 2=潜在伤害, 3=侦察伤害）
        enemy_dmg = 0.0
        spot_dmg = 0.0
        pot_dmg = 0.0
        for (_wpn, stat_type), (_hits, dmg) in self.damage_stat_map.items():
            if stat_type == 0:
                enemy_dmg += dmg
            elif stat_type == 2:
                pot_dmg += dmg
            elif stat_type == 3:
                spot_dmg += dmg

        # 7. 主角主勋带聚合快照（按首次出现顺序排列，避免帧间抖动）
        ribbon_totals: dict[int, int] = {}
        ribbon_names: dict[int, str] = {}
        for sub_id, cnt in self._sub_ribbons.items():
            if cnt <= 0:
                continue
            main_id, main_name = self._resolve_ribbon_main(sub_id)
            ribbon_totals[main_id] = ribbon_totals.get(main_id, 0) + cnt
            if main_id not in ribbon_names:
                ribbon_names[main_id] = main_name
            if main_id not in self._main_ribbon_order:
                self._main_ribbon_order.append(main_id)
        self_ribbons = tuple(
            RibbonCount(
                ribbon_id=mid,
                main_name=ribbon_names.get(mid, f"ribbon_{mid}"),
                count=ribbon_totals[mid],
            )
            for mid in self._main_ribbon_order
            if ribbon_totals.get(mid, 0) > 0
        )

        # 8. 主角消耗品槽位快照
        pov_slots = self._vehicle_consumables.get(self.player_vehicle_id)
        if pov_slots and self.player_vehicle_id in self.ships:
            if any(not s.metadata_resolved for s in pov_slots):
                self._refresh_vehicle_consumable_meta(self.player_vehicle_id, clock=clock)
        self_cons_list: list[ConsumableSlotState] = []
        if pov_slots:
            for slot in pov_slots:
                self._advance_consumable_slot(slot, clock)
                if slot.state in (
                    CONSUMABLE_STATE_AT_WORK,
                    CONSUMABLE_STATE_RELOAD,
                    CONSUMABLE_STATE_PREPARATION,
                ):
                    total_dur = max(0.0, slot.state_duration)
                    rem = max(0.0, slot.state_end_clock - clock)
                    time_left = min(total_dur, rem) if total_dur > 0.0 else rem
                else:
                    time_left = 0.0
                    total_dur = 0.0
                self_cons_list.append(
                    ConsumableSlotState(
                        consumable_type_id=slot.consumable_type_id,
                        consumable_type=slot.consumable_type,
                        icon_key=slot.icon_key,
                        state=slot.state,
                        num_uses_left=slot.num_uses_left,
                        is_enabled=slot.is_enabled,
                        time_left=time_left,
                        total_duration=total_dur,
                    )
                )
        self_consumables = tuple(self_cons_list)
        self_damage_dealt, self_damage_taken = self._snapshot_damage_tables()

        frame = BattleFrame(
            frame_index=len(self.frames),
            clock=clock,
            time_left=self.time_left,
            ally_score=self.team_scores.get(self.ally_team_id, 0),
            enemy_score=self.team_scores.get(self.enemy_team_id, 0),
            win_score=self.win_score,
            ally_ttw_sec=self._compute_ttw(self.ally_team_id),
            enemy_ttw_sec=self._compute_ttw(self.enemy_team_id),
            ships=ship_snaps,
            smokes=smoke_snaps,
            capture_zones=zone_snaps,
            torpedoes=tuple(active_torps),
            shells=tuple(active_shells),
            planes=plane_snaps,
            kills=tuple(self.kills),
            chat_messages=tuple(self.chat_messages),
            self_stats=SelfBattleStats(
                enemy_damage=int(round(enemy_dmg)),
                potential_damage=int(round(pot_dmg)),
                spotting_damage=int(round(spot_dmg)),
                kills=self.self_kills,
            ),
            fighter_wards=ward_snaps,
            self_ribbons=self_ribbons,
            self_consumables=self_consumables,
            self_damage_dealt=self_damage_dealt,
            self_damage_taken=self_damage_taken,
        )
        self.frames.append(frame)
        self._last_snapshot_clock = clock

    @staticmethod
    def _sample_plane_hermite(
        ts: list[float],
        pts: list[tuple[float, float, float]],
        t: float,
        is_consumable: bool,
        fallback_x: float,
        fallback_z: float,
        fallback_yaw: float,
    ) -> tuple[float, float, float]:
        """对服务器 2.0s 离散小地图飞机采样点做时间加权三次 Hermite（Catmull-Rom）平滑插值。

        消除“每 2 秒跳一次、中间 1 帧卡住不动”的 15fps 顿挫感，使 CV 中队直线突击与战斗机盘旋丝滑连贯。
        """
        n = len(pts)
        if n < 2:
            return fallback_x, fallback_z, fallback_yaw

        hi = bisect_right(ts, t)
        if hi <= 0:
            return pts[0][1], pts[0][2], fallback_yaw

        if hi >= n:
            # 位于最后一次 2s 更新与 removeMinimapSquadron 之间的尾帧：温和按末段速度外推
            t_prev, x_prev, z_prev = pts[-2]
            t_last, x_last, z_last = pts[-1]
            dt_prev = t_last - t_prev
            dt_tail = t - t_last
            if dt_prev > 0.1 and dt_prev <= 3.5 and dt_tail > 0.0:
                vx = (x_last - x_prev) / dt_prev
                vz = (z_last - z_prev) / dt_prev
                spd = math.hypot(vx, vz)
                if 0.1 < spd < 35.0:
                    cap = 0.7 if is_consumable else 1.4
                    ext = min(dt_tail, cap)
                    return x_last + vx * ext, z_last + vz * ext, math.atan2(vx, vz)
            return x_last, z_last, fallback_yaw

        t1, x1, z1 = pts[hi - 1]
        t2, x2, z2 = pts[hi]
        dt = t2 - t1
        if dt <= 1e-4:
            return x2, z2, fallback_yaw

        # 异常大跳跃/长间隔（如重新出现）不做跨图插值
        seg_dist = math.hypot(x2 - x1, z2 - z1)
        if dt > 5.0 or seg_dist > 180.0:
            return x1, z1, fallback_yaw

        u = max(0.0, min(1.0, (t - t1) / dt))
        vx_seg = (x2 - x1) / dt
        vz_seg = (z2 - z1) / dt

        # 时间加权速度切线（在等速直线上精确退化为线性运动，在弯道/盘旋上平滑 C¹ 连续）
        if hi - 2 >= 0 and (t1 - pts[hi - 2][0]) > 0.1 and (t1 - pts[hi - 2][0]) <= 3.5:
            dt0 = t1 - pts[hi - 2][0]
            v0x = (x1 - pts[hi - 2][1]) / dt0
            v0z = (z1 - pts[hi - 2][2]) / dt0
            m1x = 0.5 * (v0x + vx_seg) * dt
            m1z = 0.5 * (v0z + vz_seg) * dt
        else:
            m1x = x2 - x1
            m1z = z2 - z1

        if hi + 1 < n and (pts[hi + 1][0] - t2) > 0.1 and (pts[hi + 1][0] - t2) <= 3.5:
            dt3 = pts[hi + 1][0] - t2
            v3x = (pts[hi + 1][1] - x2) / dt3
            v3z = (pts[hi + 1][2] - z2) / dt3
            m2x = 0.5 * (vx_seg + v3x) * dt
            m2z = 0.5 * (vz_seg + v3z) * dt
        else:
            m2x = x2 - x1
            m2z = z2 - z1

        u2 = u * u
        u3 = u2 * u
        h00 = 2.0 * u3 - 3.0 * u2 + 1.0
        h10 = u3 - 2.0 * u2 + u
        h01 = -2.0 * u3 + 3.0 * u2
        h11 = u3 - u2

        ix = h00 * x1 + h10 * m1x + h01 * x2 + h11 * m2x
        iz = h00 * z1 + h10 * m1z + h01 * z2 + h11 * m2z

        # 由 Hermite 一阶导数求平滑航向
        dh00 = 6.0 * u2 - 6.0 * u
        dh10 = 3.0 * u2 - 4.0 * u + 1.0
        dh01 = -6.0 * u2 + 6.0 * u
        dh11 = 3.0 * u2 - 2.0 * u
        dx = dh00 * x1 + dh10 * m1x + dh01 * x2 + dh11 * m2x
        dz = dh00 * z1 + dh10 * m1z + dh01 * z2 + dh11 * m2z
        iyaw = math.atan2(dx, dz) if (abs(dx) > 1e-3 or abs(dz) > 1e-3) else fallback_yaw
        return ix, iz, iyaw

    def _apply_smooth_plane_interpolation(self) -> list[BattleFrame]:
        """利用完整时间轴前后采样点对所有飞机轨迹进行三次样条平滑插值。"""
        if not self.frames or not self._plane_tracks:
            return self.frames

        track_index: dict[int, tuple[list[float], list[tuple[float, float, float]]]] = {}
        for pid, pts in self._plane_tracks.items():
            if len(pts) >= 2:
                track_index[pid] = ([pt[0] for pt in pts], pts)

        if not track_index:
            return self.frames

        smoothed: list[BattleFrame] = []
        for frame in self.frames:
            if not frame.planes:
                smoothed.append(frame)
                continue
            t = frame.clock
            new_planes: list[PlaneState] = []
            changed = False
            for p in frame.planes:
                entry = track_index.get(p.plane_id)
                if entry is None:
                    new_planes.append(p)
                    continue
                ts, pts = entry
                ix, iz, iyaw = self._sample_plane_hermite(
                    ts, pts, t, p.is_consumable, p.x, p.z, p.yaw_rad
                )
                if ix != p.x or iz != p.z or iyaw != p.yaw_rad:
                    new_planes.append(replace(p, x=ix, z=iz, yaw_rad=iyaw))
                    changed = True
                else:
                    new_planes.append(p)
            smoothed.append(replace(frame, planes=tuple(new_planes)) if changed else frame)
        return smoothed

    def _apply_smooth_ship_interpolation(self, frames: list[BattleFrame]) -> list[BattleFrame]:
        """在亚秒采样模式下（如 25/30/60fps 或 0.5× 慢放）对在点舰船做平滑位置与航向插值，消除 1Hz 顿挫。"""
        if not frames or not self._ship_tracks or not self._uniform_sampling or self.seconds_per_frame >= 0.99:
            return frames

        track_index: dict[int, tuple[list[float], list[tuple[float, float, float, float]]]] = {}
        for vid, pts in self._ship_tracks.items():
            if len(pts) >= 2:
                track_index[vid] = ([pt[0] for pt in pts], pts)
        if not track_index:
            return frames

        two_pi = 2.0 * math.pi
        smoothed: list[BattleFrame] = []
        for frame in frames:
            t = frame.clock
            new_ships: dict[int, ShipState] | None = None
            for vid, s in frame.ships.items():
                if not s.is_alive or not s.is_spotted:
                    continue
                entry = track_index.get(vid)
                if entry is None:
                    continue
                ts, pts = entry
                hi = bisect_right(ts, t)
                if hi <= 0 or hi >= len(pts):
                    continue
                t1, x1, z1, y1 = pts[hi - 1]
                t2, x2, z2, y2 = pts[hi]
                dt = t2 - t1
                if dt <= 0.05 or dt > 2.5:
                    continue
                if math.hypot(x2 - x1, z2 - z1) > 60.0:
                    continue
                u = max(0.0, min(1.0, (t - t1) / dt))
                ix = x1 + (x2 - x1) * u
                iz = z1 + (z2 - z1) * u
                dy = (y2 - y1 + math.pi) % two_pi - math.pi
                iy = y1 + dy * u
                if new_ships is None:
                    new_ships = dict(frame.ships)
                new_ships[vid] = replace(s, x=ix, z=iz, yaw_rad=iy)
            smoothed.append(replace(frame, ships=new_ships) if new_ships is not None else frame)
        return smoothed

    def _winner_team_to_result_zh(self, winner_team: int | None) -> str | None:
        if winner_team is None or winner_team < -1:
            return None
        if winner_team == self.ally_team_id:
            return "胜利"
        if winner_team == self.enemy_team_id:
            return "失败"
        return "平局"

    def build_timeline(self, extra_diagnostics: dict[str, Any] | None = None) -> BattleTimeline:
        if self._pov_death_pending_reconcile:
            self._reconcile_incoming_damage(self._pov_death_clock, killer_vid=self._pov_killer_vid)
            self._pov_death_pending_reconcile = False
        self._reconcile_incoming_damage(self._max_valid_clock, killer_vid=0)
        # 若主视角在战斗结束前退出，补发退出前的最后一帧状态，避免丢失退出前最后数秒的关键事件
        if (
            not self._battle_ended
            and self._sampling_active
            and self._max_valid_clock > self._last_snapshot_clock + 0.05
        ):
            self._emit_frame(self._max_valid_clock)
        if not self.frames and self.ships:
            self._emit_frame(self._max_valid_clock)
        elif self.frames and not self._battle_ended:
            final_dealt, final_taken = self._snapshot_damage_tables()
            last_f = self.frames[-1]
            if last_f.self_damage_dealt != final_dealt or last_f.self_damage_taken != final_taken:
                self.frames[-1] = replace(
                    last_f,
                    self_damage_dealt=final_dealt,
                    self_damage_taken=final_taken,
                )
        smoothed_frames = self._apply_smooth_plane_interpolation()
        smoothed_frames = self._apply_smooth_ship_interpolation(smoothed_frames)

        # 严格区分「回放记录到战局真正结束」与「主视角提前退出导致录像终止」：
        # 严禁在未收到真实结算包时按退出瞬间的比分猜测胜负！
        post_battle_result_zh: str | None = None
        if self.battle_ended_in_replay:
            effective_win = self.win_team if self.win_team is not None else self.post_battle_win_team
            result_zh = self._winner_team_to_result_zh(effective_win) or "战斗结束"
        else:
            effective_win = self.post_battle_win_team
            result_zh = "回放结束"
            post_battle_result_zh = self._winner_team_to_result_zh(self.post_battle_win_team)

        own_ship = self.ships.get(self.player_vehicle_id)
        pov_hp_lost = round(own_ship.hp_lost, 1) if own_ship is not None else 0.0

        diag: dict[str, Any] = {
            "total_frames": len(self.frames),
            "battle_ended": self.battle_ended_in_replay,
            "post_battle_result_zh": post_battle_result_zh,
            "ship_count": len(self.ships),
            "ship_zh_resolved": sum(
                1 for s in self.ships.values() if not s.meta.zh_name.startswith("未知战舰")
            ),
            "total_smokes_seen": self.total_smokes_seen,
            "max_concurrent_smokes": self.max_concurrent_smokes,
            "total_spot_events": self.total_spot_events,
            "total_unspot_events": self.total_unspot_events,
            "max_concurrent_unspotted": self.max_concurrent_unspotted,
            "total_kills": len(self.kills),
            "total_chat_messages": len(self.chat_messages),
            "capture_zone_count": sum(1 for z in self.zones.values() if z.is_control_point),
            "pov_hp_lost": pov_hp_lost,
            "unknown_packet_counts": dict(self.unknown_packet_counts),
        }
        if extra_diagnostics:
            diag.update(extra_diagnostics)

        return BattleTimeline(
            replay_path=self.replay_path,
            client_version=self.client_version,
            short_version=self.store.version,
            map_space=self.map_space,
            map_zh_name=self.store.get_map_name_zh(self.map_space),
            battle_type=self.battle_type,
            battle_type_zh=self.store.get_battle_type_zh(self.battle_type),
            scenario=self.scenario,
            scenario_zh=self.store.get_scenario_zh(self.scenario),
            date_time=self.date_time,
            battle_duration=self.battle_duration,
            player_name=self.player_name,
            player_vehicle_id=self.player_vehicle_id,
            ally_team_id=self.ally_team_id,
            enemy_team_id=self.enemy_team_id,
            win_team=effective_win,
            result_zh=result_zh,
            ships_meta={vid: s.meta for vid, s in self.ships.items()},
            frames=smoothed_frames,
            diagnostics=diag,
            battle_ended=self.battle_ended_in_replay,
            post_battle_result_zh=post_battle_result_zh,
        )
