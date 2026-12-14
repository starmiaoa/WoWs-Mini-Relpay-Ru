"""俄服 .korablireplay 完整回放解析编排器。

根据回放版本号自动加载对应客户端的 entity_defs 与包 ID 映射，
容错解码全部 BigWorld 网络包并驱动与版本无关的 BattleStateMachine。
"""

from __future__ import annotations

import base64
import io
import logging
import pickle
import struct
import zlib
from pathlib import Path
from typing import Any

import msgpack

from ..config import DEFAULT_DATA_DIR
from ..domain.battle_state import BattleStateMachine
from ..domain.models import BattleTimeline
from ..extractor.store import VersionDataStore, load_version_store
from .container import ReplayContainer, read_replay_container
from .entity_defs import EntityDefinitions
from .nested_property import apply_nested_property
from .packet_map import get_packet_map

logger = logging.getLogger(__name__)


def _safe_int(val: Any, default: int = 0) -> int:
    """安全将值转换为 int（拒绝 bool / msgpack.ExtType / dict / list 等非数值类型）。"""
    if isinstance(val, bool) or val is None:
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, (float, str)):
        try:
            return int(val)
        except (ValueError, TypeError):
            return default
    return default


def _decode_ship_config_params_ids(raw_ext: Any) -> tuple[int, ...]:
    """从 0x1d 名单的 shipConfigDump (msgpack.ExtType) 解码已装备的 GameParams ID 列表。

    俄服格式为 ASCII base64 编码的小端 uint32 数组：[version, ship_params_id, body_len, ...]，
    其中所有有效 GameParams ID（消耗品/升级品/信号旗/船体组件等）均为 > 1_000_000_000 的无符号整数。
    """
    if isinstance(raw_ext, msgpack.ExtType):
        raw = raw_ext.data
    elif isinstance(raw_ext, (bytes, bytearray)):
        raw = bytes(raw_ext)
    else:
        return ()
    if not raw:
        return ()
    try:
        decoded = base64.b64decode(raw, validate=True)
    except Exception:
        return ()
    if len(decoded) < 4 or (len(decoded) % 4) != 0:
        return ()
    count = len(decoded) // 4
    vals = struct.unpack(f"<{count}I", decoded)
    # 若头部符合 [version, ship_params_id, body_len] 结构，跳过前 3 个头部字段仅提取已装备项
    body = vals[3:] if (count >= 3 and vals[2] == count - 3) else vals
    return tuple(dict.fromkeys(v for v in body if v > 1_000_000_000))


class _RestrictedConsumablesUnpickler(pickle.Unpickler):
    """受限 Pickle 反序列化器：禁止加载任何模块/类，仅允许 list/tuple/标量等基础 opcode。"""

    def find_class(self, module: str, name: str) -> Any:
        raise pickle.UnpicklingError(f"禁止反序列化外部类: {module}.{name}")


def _decode_consumables_blob(blob: Any) -> list[tuple[int, int, int, bool, float]] | None:
    """安全解码 Vehicle.setConsumables(BLOB) 的 base64 编码受限 pickle 数据。

    返回标准化槽位列表: [(consumable_type_id, state, num_uses_left, is_enabled, time_passed), ...]。
    兼容普通 4 元组及烟雾(type=7) 5 元组格式；解码失败返回 None。
    """
    if isinstance(blob, str):
        raw_b64 = blob.encode("ascii", errors="ignore")
    elif isinstance(blob, (bytes, bytearray)):
        raw_b64 = bytes(blob)
    else:
        return None
    if not raw_b64:
        return None
    try:
        raw_pickle = base64.b64decode(raw_b64, validate=True)
        obj = _RestrictedConsumablesUnpickler(io.BytesIO(raw_pickle)).load()
    except Exception:
        return None
    if not isinstance(obj, (list, tuple)):
        return None
    out: list[tuple[int, int, int, bool, float]] = []
    for item in obj:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        cid_raw, info = item
        if not isinstance(info, (list, tuple)) or len(info) < 4:
            continue
        try:
            cid = int(cid_raw)
            state = int(info[0])
            num_uses_left = int(info[1])
            is_enabled = bool(info[2])
            time_passed = float(info[3])
        except (TypeError, ValueError):
            continue
        out.append((cid, state, num_uses_left, is_enabled, time_passed))
    return out


def _find_max_hp_backward(kv: dict[int, Any], start_key: int, max_steps: int = 6) -> int:
    """从 name 前一槽位向前扫描，找到首个非 bool 整数 maxHealth（兼容 27.1.0 插入 missions 字典等偏移）。"""
    for offset in range(max_steps):
        k = start_key - offset
        if k < 0:
            break
        val = kv.get(k)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 1000:
            return val
    return 0


def _decode_0x1d_roster_streams(payload: bytes) -> list[tuple[list[Any], bool]]:
    """从 0x1d 包提取全部名单流（playersStates 真人 + botsStates 机器人），返回 [(entries_list, is_bot_stream), ...]。

    俄服标准 0x1d 布局：
      <Q arenaUniqueID (8B) + <B teamBuildTypeId (1B)
      随后连续 5 段 (<I comp_len + zlib(msgpack))：
        #0 preBattlesInfo (dict)
        #1 playersStates  (list[list[[key, val]]])
        #2 botsStates     (list[list[[key, val]]])
        #3 observersStates / #4 buildings
    当测试固件或未来版本头部变化时，自动回退为顺序扫描全部不重叠的 zlib+msgpack 列表流。
    """
    # 快速精确路径：严格按 9 字节头 + 长度前缀解出全部 5 段
    if len(payload) > 13:
        off = 9
        framed_streams: list[Any] = []
        framed_ok = True
        for _ in range(5):
            if off + 4 > len(payload):
                framed_ok = False
                break
            (clen,) = struct.unpack_from("<I", payload, off)
            off += 4
            if clen <= 0 or off + clen > len(payload):
                framed_ok = False
                break
            chunk = payload[off : off + clen]
            off += clen
            try:
                dec = zlib.decompress(chunk)
                unp = msgpack.unpackb(dec, raw=False, strict_map_key=False)
                framed_streams.append(unp)
            except Exception:
                framed_ok = False
                break
        if framed_ok and off == len(payload) and len(framed_streams) >= 3:
            out: list[tuple[list[Any], bool]] = []
            for stream_idx in (1, 2):
                st_obj = framed_streams[stream_idx]
                if isinstance(st_obj, list) and st_obj and isinstance(st_obj[0], list):
                    out.append((st_obj, stream_idx == 2))
            if out:
                return out

    # 回退扫描路径：兼容精简单元测试载荷或未来头部长度微调（提取全部不重叠列表流）
    out_fallback: list[tuple[list[Any], bool]] = []
    idx = 0
    while idx < len(payload):
        pos = payload.find(b"\x78", idx)
        if pos == -1:
            break
        try:
            dobj = zlib.decompressobj()
            dec = dobj.decompress(payload[pos:])
            consumed = len(payload) - pos - len(dobj.unused_data)
            if len(dec) > 100:
                unp = msgpack.unpackb(dec, raw=False, strict_map_key=False)
                if (
                    isinstance(unp, list)
                    and len(unp) >= 1
                    and isinstance(unp[0], list)
                    and unp[0]
                    and isinstance(unp[0][0], (list, tuple))
                    and len(unp[0][0]) == 2
                ):
                    out_fallback.append((unp, len(out_fallback) >= 1))
                    idx = pos + max(2, consumed)
                    continue
            idx = pos + 2
        except Exception:
            idx = pos + 1
    return out_fallback


def _extract_roster_from_0x1d(payload: bytes) -> list[dict[str, Any]]:
    """解析俄服 0x1d (ArenaState / BattleRoster) 中的 zlib + msgpack 全员名单（含真人与机器人）。

    采用结构锚点自动对齐字段键位（兼容 26.11.1 的 42 键、26.12.0 新增 masteryTier 后的 43 键、
    27.1.0 新增 missions 字典后的 44 键，以及 PT / 联合作战中的 botsStates 33 键机器人流）。
    """
    roster_streams = _decode_0x1d_roster_streams(payload)
    if not roster_streams:
        return []

    players: list[dict[str, Any]] = []
    seen_vids: set[int] = set()
    for entries_list, is_bot_stream in roster_streams:
        for raw_item in entries_list:
            if not isinstance(raw_item, list):
                continue
            kv: dict[int, Any] = {}
            for pair in raw_item:
                if isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[0], int):
                    kv[int(pair[0])] = pair[1]
            if not kv:
                continue

            # 锚点 1（尾部）: shipConfigDump = msgpack.ExtType（真人 37/38/39，机器人 28）
            ext_key: int | None = None
            for k, v in kv.items():
                if isinstance(v, msgpack.ExtType):
                    ext_key = k
                    break
            if ext_key is None:
                for k, v in kv.items():
                    if isinstance(v, dict) and ("hull" in v or "artillery" in v):
                        ext_key = k + 1
                        break
            if ext_key is None:
                ext_key = 28 if is_bot_stream else 37

            vehicle_id = _safe_int(kv.get(ext_key + 1), 0)
            if vehicle_id <= 0 or vehicle_id in seen_vids:
                continue
            seen_vids.add(vehicle_id)

            ship_params_id = _safe_int(kv.get(ext_key + 2), 0) or _safe_int(kv.get(ext_key + 3), 0)
            team_id = _safe_int(kv.get(ext_key + 4), 0)
            account_db_id = _safe_int(kv.get(0), 0)

            # 锚点 2（中部）: 真人含 playerMode 字典；机器人无 playerMode，name 固定锚定在 ext_key - 3
            pm_key: int | None = None
            for k, v in kv.items():
                if isinstance(v, dict) and "playerModeType" in v:
                    pm_key = k
                    break

            is_bot = is_bot_stream or (pm_key is None and account_db_id < 0)
            if pm_key is not None:
                name_key = pm_key - 1
                raw_name = kv.get(name_key)
                player_name = raw_name if isinstance(raw_name, str) else str(raw_name or "")
                max_hp = _find_max_hp_backward(kv, name_key - 1)
                division_id = _safe_int(kv.get(pm_key + 1), 0) or _safe_int(kv.get(pm_key + 3), 0)
                avatar_id = _safe_int(kv.get(3), 0)
            else:
                name_key = ext_key - 3
                raw_name = kv.get(name_key)
                player_name = raw_name if isinstance(raw_name, str) else str(raw_name or "")
                max_hp = _find_max_hp_backward(kv, name_key - 1)
                division_id = 0
                avatar_id = 0 if is_bot else _safe_int(kv.get(3), 0)

            # 锚点 3（头部）: crewParams = {'paramsId': ..., 'learnedSkills': ...}（真人 9 / 机器人 8）与 dogTag（仅真人 11）
            crew_key: int | None = None
            dogtag_key: int | None = None
            for k, v in kv.items():
                if isinstance(v, dict):
                    if crew_key is None and "learnedSkills" in v:
                        crew_key = k
                    elif dogtag_key is None and ("KILLS" in v or "VICTORIES" in v):
                        dogtag_key = k

            clan_key = (crew_key - 1) if crew_key is not None else (7 if is_bot else 8)
            raw_clan = kv.get(clan_key)
            clan_tag = raw_clan if isinstance(raw_clan, str) else ""

            if dogtag_key is not None:
                chat_key = dogtag_key + 4
                chat_sender_id = _safe_int(kv.get(chat_key), 0) or _safe_int(kv.get(15), 0)
            elif is_bot:
                bot_chat_key = (crew_key + 6) if crew_key is not None else 14
                chat_sender_id = _safe_int(kv.get(bot_chat_key), 0) or (
                    abs(account_db_id) if account_db_id < 0 else 0
                )
            else:
                chat_sender_id = _safe_int(kv.get(15), 0)

            equipped_params_ids = _decode_ship_config_params_ids(kv.get(ext_key))

            players.append(
                {
                    "account_db_id": account_db_id,
                    "avatar_id": avatar_id,
                    "clan_tag": clan_tag,
                    "chat_sender_id": chat_sender_id,
                    "max_hp": max_hp,
                    "player_name": player_name,
                    "division_id": division_id,
                    "vehicle_id": vehicle_id,
                    "ship_params_id": ship_params_id,
                    "team_id": team_id,
                    "equipped_params_ids": equipped_params_ids,
                    "is_bot": is_bot,
                }
            )
    return players


def _extract_block1_battle_result(post_battle: dict[str, Any] | None) -> tuple[int, int] | None:
    """从 Block 1 赛后数据 commonList 提取服务端权威最终结果 (winner_team_id, finish_reason)。"""
    if not isinstance(post_battle, dict):
        return None
    cl = post_battle.get("commonList")
    if not isinstance(cl, list) or len(cl) < 5:
        return None
    wt = cl[3]
    fr = cl[4]
    if (
        isinstance(wt, int)
        and not isinstance(wt, bool)
        and wt in (-1, 0, 1)
        and isinstance(fr, int)
        and not isinstance(fr, bool)
        and fr > 0
    ):
        return wt, fr
    return None


def _extract_block1_enrichment(post_battle: dict[str, Any] | None) -> dict[int, dict[str, Any]]:
    """从 Block 1 playersPublicInfo 按 account_db_id 提取补充字段（严禁把 row[37/38] 击杀者 ID 当成本船 vehicle_id）。"""
    if not post_battle:
        return {}
    ppi = post_battle.get("playersPublicInfo")
    if not isinstance(ppi, dict):
        return {}

    by_db: dict[int, dict[str, Any]] = {}
    for db_id_str, row in ppi.items():
        if not isinstance(row, list) or len(row) < 16:
            continue
        db_id = int(row[0] or int(db_id_str))
        by_db[db_id] = {
            "player_name": str(row[1] or ""),
            "clan_tag": str(row[3] or ""),
            "team_id": int(row[6] or 0),
            "ship_params_id": int(row[7] or 0),
            "division_id": int(row[14] or row[8] or 0) if isinstance(row[14], int) else 0,
            "max_hp": int(row[15] or 0) if isinstance(row[15], (int, float)) else 0,
        }
    return by_db


def _decode_damage_stat_blob(blob: Any) -> dict[Any, Any] | None:
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        return None
    try:
        dec = zlib.decompress(blob)
    except Exception:
        dec = bytes(blob)
    try:
        obj = msgpack.unpackb(dec, raw=False, strict_map_key=False, use_list=False)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    return None


def _decode_victim_damage_blob(blob: Any) -> dict[int, float] | None:
    """安全解码 Avatar.receiveDamageStat 第 2 参数 msgPackVictimIdToDamage (BLOB)。"""
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        return None
    try:
        dec = zlib.decompress(blob)
    except Exception:
        dec = bytes(blob)
    try:
        obj = msgpack.unpackb(dec, raw=False, strict_map_key=False)
        if isinstance(obj, dict):
            out: dict[int, float] = {}
            for k, v in obj.items():
                if isinstance(k, bool) or isinstance(v, bool) or k is None or v is None:
                    continue
                try:
                    vid = int(k)
                    val = float(v)
                except (TypeError, ValueError):
                    continue
                if vid > 0:
                    out[vid] = val
            return out
    except Exception:
        pass
    return None


def parse_replay(
    replay_path: Path | str,
    data_dir: Path | str = DEFAULT_DATA_DIR,
    store: VersionDataStore | None = None,
    seconds_per_frame: float | None = None,
) -> tuple[BattleTimeline, VersionDataStore]:
    """解析单个俄服 .korablireplay 文件，返回标准化 BattleTimeline 与对应版本仓库。"""
    container: ReplayContainer = read_replay_container(replay_path)
    if store is None:
        store = load_version_store(container.client_version, data_dir=data_dir)
        # 若本地已下载 澪刻 LocalizedKorabli 在线汉化包，按回放通道（PT / 正式服，未知回退正式服）自动叠加中文词库
        try:
            from ..extractor.online_l10n import (
                apply_online_l10n_to_store,
                detect_replay_channel,
                has_online_l10n,
            )

            if has_online_l10n(data_dir, "live") or has_online_l10n(data_dir, "pt"):
                replay_ch = detect_replay_channel(
                    replay_path=container.path,
                    meta=container.meta,
                    data_dir=data_dir,
                    store_manifest=store.manifest,
                )
                apply_online_l10n_to_store(
                    store,
                    data_dir=data_dir,
                    channel=replay_ch,
                    only_if_missing_local_mod=True,
                )
        except Exception:
            pass

    defs = EntityDefinitions(store.entity_defs_dir)
    pmap = get_packet_map(container.client_version)
    sm = BattleStateMachine(
        replay_path=str(container.path),
        meta=container.meta,
        store=store,
        seconds_per_frame=seconds_per_frame,
    )

    # 仅按 account_db_id 准备 Block 1 补充映射，待 0x1d 权威名单到达时合并
    b1_by_db = _extract_block1_enrichment(container.post_battle)
    b1_res = _extract_block1_battle_result(container.post_battle)
    if b1_res is not None:
        sm.set_post_battle_result(b1_res[0], b1_res[1])

    entity_types: dict[int, int] = {}
    entity_states: dict[int, dict[str, Any]] = {}

    # 诊断计数器
    total_packets = 0
    prop_errors = 0
    method_errors = 0
    nested_errors = 0

    for pkt in container.iter_packets():
        total_packets += 1
        pt = pkt.packet_type
        pl = pkt.payload
        clk = pkt.clock
        if pt != 0xFFFFFFFF:
            sm.on_clock_tick(clk)

        if pt == pmap.base_player_create and len(pl) >= 6:
            eid, tid = struct.unpack_from("<IH", pl, 0)
            entity_types[eid] = tid
            entity_states[eid] = {}
            sm.set_player_avatar(eid)

        elif pt == pmap.attached_vehicle and len(pl) >= 4:
            (vid,) = struct.unpack_from("<I", pl, 0)
            sm.set_player_vehicle(vid)

        elif pt == 0x36 and len(pl) >= 4:
            # 俄服 OwnShipEntityID
            (vid,) = struct.unpack_from("<I", pl, 0)
            sm.set_player_vehicle(vid)

        elif pt == pmap.arena_state_roster:
            roster = _extract_roster_from_0x1d(pl)
            if roster:
                # 用 Block 1 按 account_db_id 补充缺失字段（不覆盖真实 vehicle_id）
                for item in roster:
                    extra = b1_by_db.get(item.get("account_db_id", 0))
                    if extra:
                        if not item.get("division_id") and extra.get("division_id"):
                            item["division_id"] = extra["division_id"]
                        if not item.get("clan_tag") and extra.get("clan_tag"):
                            item["clan_tag"] = extra["clan_tag"]
                        if not item.get("max_hp") and extra.get("max_hp"):
                            item["max_hp"] = extra["max_hp"]
                sm.register_roster(roster)

        elif pt == pmap.entity_create and len(pl) >= 42:
            eid, tid, _sid, _vid, x, _y, z, _rx, ry, _rz, slen = struct.unpack_from("<IHIIffffffI", pl, 0)
            entity_types[eid] = tid
            ed = defs.get_by_id(tid)
            state: dict[str, Any] = {}
            if ed is not None:
                try:
                    state = ed.decode_create_state(pl[42 : 42 + slen])
                except Exception as exc:
                    logger.debug("EntityCreate %s(%d) 状态解码告警: %s", ed.name, eid, exc)
            entity_states[eid] = state

            if ed is not None:
                if ed.name == "Vehicle":
                    sm.on_vehicle_create(eid, x, z, ry, state, clk)
                elif ed.name == "SmokeScreen":
                    sm.on_smoke_create(eid, x, z, state, clk)
                elif ed.name == "InteractiveZone":
                    sm.on_zone_create(eid, x, z, state)
                elif ed.name == "BattleLogic":
                    sm.on_battle_logic_sync(state, clk, time_left_changed=False)
                elif ed.name == "Avatar":
                    pvs = state.get("privateVehicleState")
                    if isinstance(pvs, dict):
                        ribbons_list = pvs.get("ribbons")
                        if isinstance(ribbons_list, list):
                            sm.on_ribbons_sync(ribbons_list, clk)

        elif pt == pmap.entity_leave and len(pl) >= 4:
            (eid,) = struct.unpack_from("<I", pl, 0)
            sm.on_entity_leave(eid, clk)

        elif pt == pmap.position and len(pl) >= 44:
            eid, _vid, x, _y, z, _ex, _ey, _ez, yaw, _pitch, _roll = struct.unpack_from("<IIfffffffff", pl, 0)
            ed = defs.get_by_id(entity_types.get(eid, 0))
            if ed is None or ed.name == "Vehicle":
                sm.on_vehicle_position(eid, x, z, yaw, clk)

        elif pt == pmap.player_position and len(pl) >= 32:
            eid1, eid2, x, _y, z, yaw, _pitch, _roll = struct.unpack_from("<IIffffff", pl, 0)
            target_vid = eid2 if eid2 != 0 else eid1
            if target_vid in sm.ships and (abs(x) > 0.01 or abs(z) > 0.01):
                sm.on_vehicle_position(target_vid, x, z, yaw, clk)

        elif pt == pmap.volatile_position and len(pl) >= 32:
            eid1, _eid2, x, _y, z, yaw, _pitch, _roll = struct.unpack_from("<IIffffff", pl, 0)
            if eid1 in sm.ships and (abs(x) > 0.01 or abs(z) > 0.01):
                sm.on_vehicle_position(eid1, x, z, yaw, clk)

        elif pt == pmap.entity_property and len(pl) >= 12:
            eid, pid, dlen = struct.unpack_from("<III", pl, 0)
            ed = defs.get_by_id(entity_types.get(eid, 0))
            if ed is None:
                continue
            prop = ed.get_property(pid)
            if prop is None:
                prop_errors += 1
                continue
            try:
                val = prop.bw_type.decode_bytes(pl[12 : 12 + dlen])
            except Exception:
                prop_errors += 1
                continue

            st = entity_states.setdefault(eid, {})
            st[prop.name] = val

            if ed.name == "Vehicle":
                sm.on_vehicle_property(eid, prop.name, val, clk)
            elif ed.name == "SmokeScreen":
                sm.on_smoke_property(eid, prop.name, val)
            elif ed.name == "InteractiveZone":
                sm.on_zone_state_sync(eid, st)
            elif ed.name == "BattleLogic":
                sm.on_battle_logic_sync(st, clk, time_left_changed=(prop.name == "timeLeft"))
            elif ed.name == "Avatar" and prop.name == "privateVehicleState" and isinstance(val, dict):
                ribbons_list = val.get("ribbons")
                if isinstance(ribbons_list, list):
                    sm.on_ribbons_sync(ribbons_list, clk)

        elif pt == pmap.nested_property and len(pl) >= 9:
            eid, is_slice, dlen = struct.unpack_from("<IBI", pl, 0)
            ed = defs.get_by_id(entity_types.get(eid, 0))
            if ed is None:
                continue
            st = entity_states.setdefault(eid, {})
            try:
                res = apply_nested_property(ed, st, bool(is_slice), pl[9 : 9 + dlen])
            except Exception:
                nested_errors += 1
                continue
            if res is None:
                nested_errors += 1
                continue
            path_str, new_val = res

            if ed.name == "SmokeScreen" and path_str == "points" and isinstance(new_val, list):
                sm.on_smoke_points_update(eid, new_val)
            elif ed.name == "InteractiveZone":
                sm.on_zone_state_sync(eid, st)
            elif ed.name == "BattleLogic":
                sm.on_battle_logic_sync(st, clk, time_left_changed=False)
            elif ed.name == "Avatar" and (
                path_str == "privateVehicleState" or path_str.startswith("privateVehicleState.ribbons")
            ):
                pvs = st.get("privateVehicleState")
                if isinstance(pvs, dict):
                    ribbons_list = pvs.get("ribbons")
                    if isinstance(ribbons_list, list):
                        sm.on_ribbons_sync(ribbons_list, clk)

        elif pt == pmap.entity_method and len(pl) >= 12:
            eid, mid, dlen = struct.unpack_from("<III", pl, 0)
            ed = defs.get_by_id(entity_types.get(eid, 0))
            if ed is None:
                continue
            method = ed.get_method(mid)
            if method is None:
                method_errors += 1
                continue

            # 仅对渲染所需的高价值方法解码，提升长回放解析速度并保持健壮
            mname = method.name
            if ed.name == "Avatar":
                if mname not in {
                    "updateMinimapVisionInfo",
                    "receiveVehicleDeath",
                    "receiveDamageStat",
                    "receiveShellInfo",
                    "receiveArtilleryShots",
                    "receiveTorpedoes",
                    "receiveTorpedoDirection",
                    "receiveShotKills",
                    "receive_addMinimapSquadron",
                    "receive_updateMinimapSquadron",
                    "receive_removeMinimapSquadron",
                    "receive_deactivateSquadron",
                    "receive_wardAdded",
                    "receive_wardRemoved",
                    "onChatMessageRegular",
                    "onBattleEnd",
                }:
                    continue
                try:
                    args = method.decode_args(pl[12 : 12 + dlen])
                except Exception:
                    method_errors += 1
                    continue

                if mname == "updateMinimapVisionInfo" and len(args) >= 1:
                    sm.on_minimap_vision_info(args[0], clk)
                elif mname == "receiveVehicleDeath" and len(args) >= 3:
                    sm.on_vehicle_death(int(args[0]), int(args[1]), int(args[2]), clk)
                elif mname == "receiveDamageStat" and len(args) >= 1:
                    dmg_dict = _decode_damage_stat_blob(args[0])
                    if dmg_dict:
                        sm.on_damage_stat(dmg_dict)
                    if len(args) >= 2:
                        victim_dmg_dict = _decode_victim_damage_blob(args[1])
                        if victim_dmg_dict:
                            sm.on_victim_damage_stat(victim_dmg_dict)
                elif mname == "receiveShellInfo" and len(args) >= 5:
                    flags = int(args[1])
                    if (flags & 1) != 0:
                        raw_dmg = int(args[4])
                        if raw_dmg > 0:
                            sm.on_incoming_shell_info(int(args[3]), float(raw_dmg), clk)
                elif mname == "receiveArtilleryShots" and len(args) >= 1:
                    sm.on_artillery_shots(args[0], clk)
                elif mname == "receiveTorpedoes" and len(args) >= 1:
                    sm.on_torpedoes(args[0], clk)
                elif mname == "receiveTorpedoDirection" and len(args) >= 4:
                    sm.on_torpedo_direction(int(args[0]), int(args[1]), args[2], float(args[3]), clk)
                elif mname == "receiveShotKills" and len(args) >= 1:
                    sm.on_shot_kills(args[0])
                elif mname == "receive_addMinimapSquadron" and len(args) >= 5:
                    sm.on_plane_add(
                        plane_id=int(args[0]),
                        team_id=int(args[1]),
                        params_id=int(args[2]),
                        pos=args[3],
                        purpose=int(args[4]),
                        clock=clk,
                    )
                elif mname == "receive_updateMinimapSquadron" and len(args) >= 2:
                    sm.on_plane_update(int(args[0]), args[1], clock=clk)
                elif mname == "receive_removeMinimapSquadron" and len(args) >= 1:
                    sm.on_plane_remove(int(args[0]), clock=clk)
                elif mname == "receive_deactivateSquadron" and len(args) >= 1:
                    sm.on_plane_deactivate(int(args[0]))
                elif mname == "receive_wardAdded" and len(args) >= 2:
                    sm.on_ward_add(int(args[0]), args[1], clock=clk)
                elif mname == "receive_wardRemoved" and len(args) >= 1:
                    sm.on_ward_remove(int(args[0]))
                elif mname == "onChatMessageRegular" and len(args) >= 1:
                    raw_blob = args[0]
                    if isinstance(raw_blob, (bytes, bytearray)) and raw_blob:
                        try:
                            unp = msgpack.unpackb(raw_blob, raw=False)
                            if isinstance(unp, list) and len(unp) >= 2 and isinstance(unp[1], list) and len(unp[1]) >= 3:
                                text_msg = str(unp[1][0] or "")
                                sender_id = int(unp[1][1] or 0)
                                chan_name = str(unp[1][2] or "battle_common")
                                sm.on_chat_message(sender_id, chan_name, text_msg, clk)
                        except Exception:
                            pass
                elif mname == "onBattleEnd":
                    sm.on_battle_end(clk)

            elif ed.name == "Vehicle" and mname in {
                "setConsumables",
                "consumableUsed",
                "onConsumableInterrupted",
                "changeConsumablesCount",
                "setUnlimitedConsumables",
                "setNullifiedConsumables",
                "receiveDamagesOnShip",
            }:
                try:
                    args = method.decode_args(pl[12 : 12 + dlen])
                except Exception:
                    method_errors += 1
                    continue

                if mname == "setConsumables" and len(args) >= 1:
                    parsed_slots = _decode_consumables_blob(args[0])
                    if parsed_slots is not None:
                        sm.on_set_consumables(eid, parsed_slots, clk)
                elif mname == "consumableUsed" and len(args) >= 2:
                    sm.on_consumable_used(eid, int(args[0]), float(args[1]), clk)
                elif mname == "onConsumableInterrupted" and len(args) >= 1:
                    sm.on_consumable_interrupted(eid, int(args[0]), clk)
                elif mname == "changeConsumablesCount" and len(args) >= 2:
                    cids = [int(x) for x in (args[0] or [])]
                    sm.on_change_consumables_count(eid, cids, int(args[1]), clk)
                elif mname == "setUnlimitedConsumables" and len(args) >= 1:
                    cids = [int(x) for x in (args[0] or [])]
                    sm.on_set_unlimited_consumables(eid, cids, clk)
                elif mname == "setNullifiedConsumables" and len(args) >= 1:
                    cids = [int(x) for x in (args[0] or [])]
                    sm.on_set_nullified_consumables(eid, cids, clk)
                elif mname == "receiveDamagesOnShip" and len(args) >= 1:
                    if isinstance(args[0], list):
                        sm.on_vehicle_damages_on_ship(eid, args[0], clk)

        else:
            # 忽略纯客户端摄像机/FPS/心跳与航母自动驾驶/航路点提示包（0x30, 0x37..0x3B），未知包静默计数告警不中断
            if pt not in {
                0x01, 0x02, 0x0E, 0x0F, 0x10, 0x13, 0x16, 0x18, 0x1F,
                0x26, 0x27, 0x28, 0x29, 0x2A, 0x30, 0x31, 0x32, 0x34, 0x35,
                0x37, 0x38, 0x39, 0x3A, 0x3B, 0xFFFFFFFF,
            }:
                sm.unknown_packet_counts[pt] = sm.unknown_packet_counts.get(pt, 0) + 1

    timeline = sm.build_timeline(
        extra_diagnostics={
            "total_packets": total_packets,
            "prop_errors": prop_errors,
            "method_errors": method_errors,
            "nested_errors": nested_errors,
        }
    )
    return timeline, store
