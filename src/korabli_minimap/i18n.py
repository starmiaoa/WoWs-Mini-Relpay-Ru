"""四语国际化（I18N）核心模块：支持简体中文 (zh_CN)、繁體中文 (zh_TW)、Русский (ru)、English (en)。

同时服务于：
1. 桌面图形界面（GUI 全部标签页、按钮、提示、设置与弹窗）；
2. 视频渲染引擎（小地图 HUD 团队栏、主角战报、图例、聊天区、击杀播报、终局横幅、舰船/地图/模式名称）。
"""

from __future__ import annotations

import ctypes
import locale
import os
import re
import sys
from typing import Any

# zhconv 词典体积较大，按需懒加载（仅使用繁体中文 zh_TW 时才载入内存）
_zhconv: Any = None
_zhconv_loaded: bool = False


DEFAULT_LANG = "zh_CN"

SUPPORTED_LANGUAGES: list[tuple[str, str]] = [
    ("zh_CN", "简体中文"),
    ("zh_TW", "繁體中文"),
    ("ru", "Русский"),
    ("en", "English"),
]

VALID_LANG_CODES = {code for code, _ in SUPPORTED_LANGUAGES}


def normalize_lang(lang: str | None) -> str:
    if not lang:
        return DEFAULT_LANG
    cleaned = lang.strip().replace("-", "_")
    if cleaned.lower() in ("system", "auto"):
        return detect_system_language()
    if cleaned in VALID_LANG_CODES:
        return cleaned
    low = cleaned.lower()
    if low in ("zh", "zh_cn", "zh_hans", "cn", "chs"):
        return "zh_CN"
    if low in ("zh_tw", "zh_hk", "zh_hant", "tw", "cht"):
        return "zh_TW"
    if low.startswith("ru"):
        return "ru"
    if low.startswith("en"):
        return "en"
    return "en"


def map_locale_to_lang(locale_str: str | None) -> str:
    """将系统语言标识映射到支持的目标语言（zh_CN/zh_TW/ru/en），非目标语言统一回退英语。"""
    if not locale_str:
        return "en"
    raw = locale_str.strip().replace("-", "_").lower()
    if raw.startswith("zh") or "chinese" in raw:
        if any(tag in raw for tag in ("tw", "hk", "mo", "hant", "cht", "traditional")):
            return "zh_TW"
        return "zh_CN"
    if raw.startswith("ru") or "russian" in raw:
        return "ru"
    if raw.startswith("en") or "english" in raw:
        return "en"
    return "en"


def map_windows_lcid_to_lang(lcid: int) -> str:
    """将 Windows UI 语言 LCID 映射到目标语言，不在目标范围内一律返回英语 (en)。"""
    primary = lcid & 0x3FF
    sublang = (lcid >> 10) & 0x3F
    if primary == 0x04:  # Chinese
        # 0x01=TW, 0x03=HK, 0x05=MO -> 繁体; 0x02=CN, 0x04=SG -> 简体
        if sublang in (0x01, 0x03, 0x05):
            return "zh_TW"
        return "zh_CN"
    if primary == 0x19:  # Russian
        return "ru"
    if primary == 0x09:  # English
        return "en"
    return "en"


def detect_system_language() -> str:
    """自动识别当前操作系统界面语言（支持简/繁/俄/英，其余非目标语言统一回退英语）。"""
    if sys.platform == "win32":
        try:
            lcid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            if lcid > 0:
                return map_windows_lcid_to_lang(lcid)
        except Exception:
            pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(env_key)
        if val:
            return map_locale_to_lang(val.split(".")[0])

    try:
        loc = locale.getlocale()[0]
        if loc:
            return map_locale_to_lang(loc)
    except Exception:
        pass

    return "en"


def to_traditional_zh(text: str) -> str:
    """将简体中文精准转换为繁体中文（zh-tw，首次调用时懒加载 zhconv）。"""
    global _zhconv, _zhconv_loaded
    if not text:
        return text
    if not _zhconv_loaded:
        _zhconv_loaded = True
        try:
            import zhconv as _mod

            _zhconv = _mod
        except ImportError:
            _zhconv = None
    if _zhconv is None:
        return text
    return str(_zhconv.convert(text, "zh-tw"))


_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_INDEX_PREFIX_RE = re.compile(r"^[A-Z]{2,5}\d{3}[_-]")
_YEAR_SUFFIX_RE = re.compile(r"(?:[ _](?:19|20)\d{2})$")
_PR_PREFIX_RE = re.compile(r"^Pr[ _]\d+[ _]", re.IGNORECASE)


def clean_english_ship_name(internal_name: str, ru_name: str = "") -> str:
    """为英文渲染生成自然可读的战舰英文名（优先保留拉丁官方名，俄文船名从内部代号清洗）。"""
    if ru_name and not _CYRILLIC_RE.search(ru_name):
        return ru_name.strip()
    if internal_name:
        s = _INDEX_PREFIX_RE.sub("", internal_name.strip())
        s = _PR_PREFIX_RE.sub("", s)
        s = s.replace("_", " ").replace("-", " ")
        s = _YEAR_SUFFIX_RE.sub("", s).strip()
        if s:
            return s
    return ru_name or internal_name or "Unknown"


# 常见俄服/战舰世界战斗地图英文标准名称（其余新地图自动按标题化清洗兜底）
ENGLISH_MAP_NAMES: dict[str, str] = {
    "00_CO_OCEAN": "Ocean",
    "01_SOLOMONS": "Solomon Islands",
    "02_TEARS_OF_THE_DESERT": "Tears of the Desert",
    "04_ARCHIPELAGO": "Archipelago",
    "05_RING": "Ring",
    "08_NE_PASSAGE": "Strait",
    "10_NE_BIG_RACE": "Big Race",
    "13_OC_NEW_DAWN": "New Dawn",
    "14_ATLANTIC": "Atlantic",
    "15_NE_NORTH": "North",
    "16_OC_BEES_TO_HONEY": "Hotspot",
    "17_NA_FAULT_LINE": "Fault Line",
    "18_NE_ICE_ISLANDS": "Islands of Ice",
    "19_OC_PREY": "Trap",
    "20_NE_TWO_BROTHERS": "Two Brothers",
    "22_TACTICAL": "Estuary",
    "23_SHARDS": "Shards",
    "25_SEA_HOPE": "Sea of Fortune",
    "28_NAVAL_MISSION": "Tears of the Desert",
    "33_NEW_TIERRA": "Land of Fire",
    "34_OC_ISLANDS": "Islands",
    "35_NE_NORTH_WINTER": "Northern Lights",
    "37_RIDGE": "Mountain Range",
    "38_CANADA": "Shatter",
    "40_Okinawa": "Okinawa",
    "40_OKINAWA": "Okinawa",
    "41_CONQUEST": "Trident",
    "42_NEIGHBORS": "Neighbors",
    "44_PATH_WARRIOR": "Warrior's Path",
    "45_ZIGZAG": "Loop",
    "46_ESTUARY": "Estuary",
    "47_SLEEPING_GIANT": "Sleeping Giant",
    "48_GREECE": "Greece",
    "50_GOLD_HARBOR": "Haven",
    "51_NORTHERN_WATERS": "Northern Waters",
    "52_BRITAIN": "Britain",
    "52_CRASH_ZONE_ALPHA": "Crash Zone Alpha",
    "53_SHORESIDE": "Riposte",
    "54_FAROE": "Faroe Islands",
    "55_SEYCHELLES": "Seychelles",
    "56_KAMCHATKA": "Kamchatka",
    "57_AOTS": "Archipelago of the Sun",
    "61_RHODES": "Rhodes",
    "R01_MILITARY_NAVIGATION": "Counterattack",
}


def format_english_map_name(space_name: str) -> str:
    clean = space_name.replace("spaces/", "").strip("/")
    key = clean.upper()
    if key in ENGLISH_MAP_NAMES:
        return ENGLISH_MAP_NAMES[key]
    # 兜底清洗如 "47_Sleeping_Giant" / "15_NE_north" / "r01_military_navigation" / "s01_naval_base"
    stripped = re.sub(r"^[a-zA-Z]?\d+_(?:NE_|OC_|NA_|CO_|AF_|AS_|EU_|SA_|S\d+_)?", "", clean, flags=re.IGNORECASE)
    return stripped.replace("_", " ").strip().title() or clean


# =============================================================================
# 战斗类型 / 模式 / 频道 / 胜负 / 舰种四语字典
# =============================================================================

BATTLE_TYPE_I18N: dict[str, dict[str, str]] = {
    "RandomBattle": {"zh_CN": "随机战", "zh_TW": "隨機戰", "ru": "Случайный бой", "en": "Random Battle"},
    "CooperativeBattle": {"zh_CN": "联合作战", "zh_TW": "聯合作戰", "ru": "Кооперативный бой", "en": "Co-op Battle"},
    "RankedBattle": {"zh_CN": "排位战", "zh_TW": "排位戰", "ru": "Ранговый бой", "en": "Ranked Battle"},
    "ClanBattle": {"zh_CN": "军团战", "zh_TW": "軍團戰", "ru": "Клановый бой", "en": "Clan Battle"},
    "BrawlBattle": {"zh_CN": "对决", "zh_TW": "對決", "ru": "Блиц", "en": "Brawl"},
    "PVEBattle": {"zh_CN": "行动", "zh_TW": "行動", "ru": "Операция", "en": "Operation"},
    "TrainingBattle": {"zh_CN": "训练房", "zh_TW": "訓練房", "ru": "Тренировочный бой", "en": "Training"},
    "EventBattle": {"zh_CN": "活动模式", "zh_TW": "活動模式", "ru": "Особый бой", "en": "Event Battle"},
}

MODE_I18N: dict[str, dict[str, str]] = {
    "DOMINATION": {"zh_CN": "制海权", "zh_TW": "制海權", "ru": "Превосходство", "en": "Domination"},
    "STANDART": {"zh_CN": "标准战", "zh_TW": "標準戰", "ru": "Стандартный бой", "en": "Standard Battle"},
    "EPICENTER": {"zh_CN": "震中", "zh_TW": "震央", "ru": "Эпицентр", "en": "Epicenter"},
    "ARMS_RACE": {"zh_CN": "军备竞赛", "zh_TW": "軍備競賽", "ru": "Гонка вооружений", "en": "Arms Race"},
    "AIRSHIP": {"zh_CN": "飞艇护航", "zh_TW": "飛艇護航", "ru": "Сопровождение дирижаблей", "en": "Airship Escort"},
}

CHAT_CHANNEL_I18N: dict[str, dict[str, str]] = {
    "battle_common": {"zh_CN": "全部", "zh_TW": "全部", "ru": "Все", "en": "All"},
    "battle_team": {"zh_CN": "队友", "zh_TW": "隊友", "ru": "Команда", "en": "Team"},
    "battle_prebattle": {"zh_CN": "小队", "zh_TW": "小隊", "ru": "Отряд", "en": "Div"},
    "battle_division": {"zh_CN": "小队", "zh_TW": "小隊", "ru": "Отряд", "en": "Div"},
}

SPECIES_SHORT_I18N: dict[str, dict[str, str]] = {
    "AirCarrier": {"zh_CN": "航母", "zh_TW": "航母", "ru": "АВ", "en": "CV"},
    "Battleship": {"zh_CN": "战列", "zh_TW": "戰艦", "ru": "ЛК", "en": "BB"},
    "Cruiser": {"zh_CN": "巡洋", "zh_TW": "巡洋", "ru": "КР", "en": "CA"},
    "Destroyer": {"zh_CN": "驱逐", "zh_TW": "驅逐", "ru": "ЭМ", "en": "DD"},
    "Submarine": {"zh_CN": "潜艇", "zh_TW": "潛艦", "ru": "ПЛ", "en": "SS"},
    "Auxiliary": {"zh_CN": "支援", "zh_TW": "支援", "ru": "Всп.", "en": "Aux"},
}

RESULT_KEY_MAP = {
    "胜利": "result_victory",
    "失败": "result_defeat",
    "平局": "result_draw",
    "战斗结束": "result_ended",
    "回放结束": "result_replay_ended",
}

DEATH_REASON_I18N: dict[int, dict[str, str]] = {
    0: {"zh_CN": "击沉", "zh_TW": "擊沉", "ru": "Потоп.", "en": "Sunk"},
    1: {"zh_CN": "主炮", "zh_TW": "主砲", "ru": "ГК", "en": "Main"},
    2: {"zh_CN": "副炮", "zh_TW": "副砲", "ru": "ПМК", "en": "Sec."},
    3: {"zh_CN": "鱼雷", "zh_TW": "魚雷", "ru": "Торп.", "en": "Torp"},
    4: {"zh_CN": "航弹", "zh_TW": "航彈", "ru": "Бомбы", "en": "Bomb"},
    5: {"zh_CN": "航雷", "zh_TW": "航雷", "ru": "Ав.торп", "en": "ATorp"},
    6: {"zh_CN": "起火", "zh_TW": "起火", "ru": "Пожар", "en": "Fire"},
    7: {"zh_CN": "撞击", "zh_TW": "撞擊", "ru": "Таран", "en": "Ram"},
    8: {"zh_CN": "触礁", "zh_TW": "觸礁", "ru": "Грунт", "en": "Terrain"},
    9: {"zh_CN": "进水", "zh_TW": "進水", "ru": "Затоп.", "en": "Flood"},
    10: {"zh_CN": "反伤", "zh_TW": "反傷", "ru": "Отраж.", "en": "Mirror"},
    11: {"zh_CN": "水雷", "zh_TW": "水雷", "ru": "Мины", "en": "Mine"},
    12: {"zh_CN": "特殊", "zh_TW": "特殊", "ru": "Особое", "en": "Special"},
    13: {"zh_CN": "深弹", "zh_TW": "深彈", "ru": "ГБ", "en": "DC"},
    14: {"zh_CN": "火箭", "zh_TW": "火箭", "ru": "Ракеты", "en": "Rocket"},
    15: {"zh_CN": "殉爆", "zh_TW": "殉爆", "ru": "Детон.", "en": "Deton."},
    16: {"zh_CN": "战沉", "zh_TW": "戰沉", "ru": "Потоп.", "en": "Sunk"},
    17: {"zh_CN": "主炮", "zh_TW": "主砲", "ru": "ГК", "en": "Main"},
    18: {"zh_CN": "主炮", "zh_TW": "主砲", "ru": "ГК", "en": "Main"},
    19: {"zh_CN": "主炮", "zh_TW": "主砲", "ru": "ГК", "en": "Main"},
    20: {"zh_CN": "腐化", "zh_TW": "腐化", "ru": "Скверна", "en": "Fel"},
    21: {"zh_CN": "传送门", "zh_TW": "傳送門", "ru": "Портал", "en": "Portal"},
    22: {"zh_CN": "跳弹", "zh_TW": "跳彈", "ru": "Топмачт", "en": "Skip"},
    23: {"zh_CN": "冲击波", "zh_TW": "衝擊波", "ru": "Волна", "en": "Wave"},
    24: {"zh_CN": "酸液", "zh_TW": "酸液", "ru": "Кислота", "en": "Acid"},
    25: {"zh_CN": "激光", "zh_TW": "雷射", "ru": "Лазер", "en": "Laser"},
    26: {"zh_CN": "击沉", "zh_TW": "擊沉", "ru": "Потоп.", "en": "Sunk"},
    27: {"zh_CN": "超时", "zh_TW": "超時", "ru": "Таймер", "en": "Timer"},
    28: {"zh_CN": "空袭深弹", "zh_TW": "空襲深彈", "ru": "Авиа ГБ", "en": "ASW"},
    29: {"zh_CN": "导弹", "zh_TW": "飛彈", "ru": "Ракеты", "en": "Missile"},
    30: {"zh_CN": "副炮", "zh_TW": "副砲", "ru": "ПМК", "en": "Sec."},
    31: {"zh_CN": "副炮", "zh_TW": "副砲", "ru": "ПМК", "en": "Sec."},
    32: {"zh_CN": "副炮", "zh_TW": "副砲", "ru": "ПМК", "en": "Sec."},
    33: {"zh_CN": "副炮", "zh_TW": "副砲", "ru": "ПМК", "en": "Sec."},
}


def translate_death_reason(death_type_id: int, lang: str) -> str:
    """将击沉方式 ID 本地化为四语短文本（击杀图标缺失时的兜底显示）。"""
    code = normalize_lang(lang)
    entry = DEATH_REASON_I18N.get(int(death_type_id), DEATH_REASON_I18N[0])
    return entry.get(code, entry["zh_CN"])


def translate_chat_sender(sender_name: str, lang: str, sender_vehicle_id: int | None = None) -> str:
    """将局内聊天系统/未知发送者兜底标识本地化为目标语言，普通玩家昵称原样返回。"""
    if sender_vehicle_id is not None:
        return sender_name
    if sender_name in ("__SYSTEM__", "系统"):
        return tr(lang, "chat_sender_system")
    if sender_name.startswith("__PLAYER__:"):
        return tr(lang, "chat_sender_player", id=sender_name.split(":", 1)[1])
    if sender_name.startswith("玩家#"):
        return tr(lang, "chat_sender_player", id=sender_name[3:])
    return sender_name


def format_unknown_ship(params_id: int | str, lang: str) -> str:
    """将未在 GameParams 中命中的未知战舰 ID 格式化为四语兜底名称。"""
    return tr(lang, "unknown_ship_id", id=params_id)


def translate_species_short(species: str, lang: str) -> str:
    code = normalize_lang(lang)
    entry = SPECIES_SHORT_I18N.get(species)
    if entry:
        return entry.get(code, entry["zh_CN"])
    return ""


def translate_chat_channel(channel: str, lang: str) -> str:
    code = normalize_lang(lang)
    entry = CHAT_CHANNEL_I18N.get(channel)
    if entry:
        return entry.get(code, entry["zh_CN"])
    if "team" in channel:
        return CHAT_CHANNEL_I18N["battle_team"][code]
    if "division" in channel or "prebattle" in channel:
        return CHAT_CHANNEL_I18N["battle_division"][code]
    return CHAT_CHANNEL_I18N["battle_common"][code]


def translate_result_banner(result_zh: str, lang: str) -> str:
    key = RESULT_KEY_MAP.get(result_zh, "result_ended")
    return tr(lang, key)


def translate_client_channel(channel: str, lang: str) -> str:
    return tr(lang, "channel_pt" if channel == "pt" else "channel_live")


# =============================================================================
# 全量四语文案表（渲染器 + GUI）
# =============================================================================

STRINGS: dict[str, dict[str, str]] = {
    "zh_CN": {
        # ---- 渲染器 HUD ----
        "hud_allies": "我方舰队",
        "hud_enemies": "敌方舰队",
        "hud_total_hp": "总血量 {hp}",
        "hud_hp_pct": "生命值 ({pct}%)",
        "hud_sunk": "已沉没",
        "hud_dmg_caused": "造成伤害",
        "hud_dmg_potential": "潜在伤害",
        "hud_dmg_spotting": "侦察伤害",
        "hud_kills": "击沉敌舰",
        "hud_chat_title": "局内聊天（{n}）",
        "hud_chat_sub": "实时同步俄服全部 / 队友 / 小队频道",
        "hud_chat_empty": "暂无局内聊天记录",
        "hud_killfeed_title": "击杀播报（累计 {n}）",
        "hud_killfeed_empty": "暂无击沉记录",
        "hud_ribbons_title": "作战勋带（累计 {n}）",
        "hud_ribbons_empty": "暂无勋带记录",
        "hud_consumables_empty": "无可用消耗品",
        "hud_dmglog_dealt": "造成伤害",
        "hud_dmglog_taken": "承受伤害",
        "hud_dmglog_empty": "暂无交火记录",
        "hud_unknown_ship": "未知",
        "hud_final_score": "最终比分  {ally} : {enemy}",
        "hud_early_exit_score": "战局尚未结束 · 退出时比分  {ally} : {enemy}",
        "hud_early_exit_with_result": "退出时比分  {ally} : {enemy} · 战后结算：{outcome}",
        "result_victory": "胜利",
        "result_defeat": "失败",
        "result_draw": "平局",
        "result_ended": "战斗结束",
        "result_replay_ended": "回放结束",
        # ---- GUI 标签页 ----
        "tab_replays": "回放",
        "tab_advanced": "高级",
        "tab_settings": "设置",
        "tab_about": "关于",
        # ---- GUI 通用 / 顶部 ----
        "channel_live": "正式服",
        "channel_pt": "PT测试服",
        "channel_custom": "自定义",
        "source_game": "游戏目录",
        "source_drop": "手动拖入",
        "tag_drop": "拖入",
        "status_ready": "● v{ver} 已就绪",
        "status_syncing": "◌ 正在同步数据...",
        "status_wait_sync": "◌ 准备同步 v{ver}",
        "status_sync_fail": "● 同步失败",
        "no_client_found": "未检测到俄服客户端，请点击右侧“选择目录”",
        "label_game_dir": "游戏目录",
        "btn_choose_dir": "选择目录",
        "dlg_choose_game_dir": "选择俄服《战舰世界》正式服或 PT 测试服游戏目录",
        # ---- Tab 1: 回放 ----
        "search_placeholder": "搜索战舰、地图或日期...",
        "btn_select_all": "全选",
        "btn_unselect_all": "取消全选",
        "btn_import_replays": "导入回放",
        "dlg_import_replays": "导入俄服回放文件",
        "dlg_replay_filter": "俄服战舰世界回放 (*.korablireplay)",
        "col_ship": "驾驶战舰",
        "col_map": "地图",
        "col_time": "战斗时间",
        "footer_replays": "共 {n} 场回放 · 可直接将 .korablireplay 文件拖入窗口",
        "btn_refresh_list": "刷新列表",
        "card_export": "导出设置",
        "label_resolution": "分辨率",
        "res_1k": "1920 × 1080  (1K)",
        "res_720p": "1280 × 720   (720p)",
        "res_2k": "2560 × 1440  (2K)",
        "res_4k": "3840 × 2160  (4K)",
        "label_fps": "帧率 (FPS)",
        "sel_hint_empty": "请勾选左侧回放，或拖入文件",
        "sel_hint_count": "已选择 {n} 场回放",
        "btn_start_render": "开始生成",
        "btn_start_render_n": "开始生成 ({n} 场)",
        "btn_stop_render": "停止生成",
        "btn_open_output": "打开输出目录",
        "tip_auto_folder": "生成后按时间建文件夹并自动打开",
        "prog_preparing": "准备生成 {n} 场回放...",
        "prog_parsing": "正在解析回放...",
        "prog_rendering": "渲染中 {pct}% ({done}/{total} 帧)",
        "prog_stopping": "正在安全停止...",
        "prog_stopped": "已停止（已完成 {ok} 场）",
        "prog_done": "生成完成：成功 {ok} 场",
        "prog_done_fail": "生成完成：成功 {ok} 场，失败 {fail} 场",
        "prog_first_sync": "正在首次同步客户端资源...",
        "prog_first_sync_sub": "仅需几秒，后续无需重复同步",
        "prog_ver_sync": "正在同步 v{ver} 客户端资源...",
        "prog_wait": "请稍候",
        "tooltip_item": "{ship} · {map}\n时间：{time}\n文件：{file}",
        # ---- Tab 2: 高级 ----
        "adv_layers_title": "小地图与画面图层",
        "btn_reset_defaults": "恢复默认",
        "chk_smoke": "显示地图烟雾",
        "chk_unspotted": "显示灭点船只名称",
        "chk_spotted": "显示在点船只名称",
        "chk_mini_hp": "显示小地图迷你血条",
        "chk_chat": "显示底部局内聊天区域",
        "chk_shells": "显示主炮炮弹轨迹",
        "chk_torps": "显示鱼雷轨迹",
        "chk_planes": "显示航空中队",
        "chk_rings": "显示雷达 / 水听探测圈",
        "chk_dead": "显示沉没残骸图标",
        "chk_grid": "显示 10×10 战术网格",
        "chk_ribbons": "显示作战勋带面板",
        "chk_consumables": "显示主角消耗品状态栏",
        "chk_damage_log": "显示交火伤害明细",
        "adv_extra_title": "导出附加选项",
        "chk_keyframes": "同时导出代表性关键帧截图（开局 / 烟雾 / 灭点 / 交战 / 终局）",
        "label_banner_sec": "终局结算停留：",
        "suffix_sec": " 秒",
        "adv_log_title": "运行与排查日志",
        "btn_clear_log": "清空日志",
        "log_placeholder": "同步与渲染详细日志将记录在此处...",
        # ---- Tab 3: 设置 ----
        "set_appearance_title": "外观与语言",
        "label_language": "界面与渲染语言：",
        "lang_system": "跟随系统 ({detected})",
        "label_theme": "界面主题：",
        "theme_system": "跟随系统",
        "theme_dark": "深色",
        "theme_light": "浅色",
        "set_playback_title": "播放与倍速",
        "label_speed": "播放倍率：",
        "speed_pill_slow2": "0.5× (慢2倍)",
        "speed_pill_default": "1× (默认)",
        "set_client_title": "客户端与汉化数据",
        "set_client_summary": "已识别客户端：正式服 {live} 个、PT 测试服 {pt} 个\n当前选中目录：{cur}\n已缓存数据版本：{vers}",
        "not_selected": "未选择",
        "not_synced": "尚未同步",
        "btn_rescan_clients": "重新扫描本机客户端 (含 PT)",
        "btn_sync_i18n": "仅更新汉化词库",
        "btn_sync_full": "重新同步当前客户端数据",
        "set_files_title": "文件与缓存",
        "label_output_dir": "视频输出目录：",
        "btn_change_dir": "更改目录",
        "btn_open_dir": "打开目录",
        "dlg_choose_output_dir": "选择视频输出根目录",
        "chk_auto_open": "每次批量生成完成后自动打开本次时间戳文件夹",
        "label_data_dir": "本地数据目录：",
        "btn_clear_cache": "清除版本缓存",
        # ---- Tab 4: 关于 ----
        "about_desc": "俄服《战舰世界》（Mir Korabley / Lesta）扁平化小地图回放批量渲染工具",
        "about_meta": "应用版本：{app_ver}  ·  已同步俄服版本：{vers}  ·  内置 FFmpeg",
        "btn_visit_github": "访问 GitHub 仓库",
        "btn_open_app_dir": "打开程序目录",
        "btn_check_update": "检查更新",
        "btn_pull_update": "快速拉取更新",
        "btn_cancel_update": "取消下载",
        "btn_open_release": "打开发布页",
        "upd_checking": "正在检查 GitHub 最新版本...",
        "upd_latest": "当前已是最新版本（v{ver}）",
        "upd_available": "发现新版本 v{latest}（当前 v{cur}）",
        "upd_downloading": "正在拉取更新：{done} / {total} ({pct}%)",
        "upd_downloading_unknown": "正在拉取更新：{done}",
        "upd_applying": "下载完成，正在应用更新并重启...",
        "upd_cancelled": "已取消更新下载",
        "upd_dev_hint": "当前为源码开发模式，请点击「打开发布页」查看或使用 git pull 更新。",
        "upd_failed": "检查/拉取更新失败：{err}",
        "about_credit": "视觉与渲染管线参考 WoWs-Builder-Team/minimap_renderer · 汉化词库自动读取客户端本地化 mod",
        # ---- 弹窗 ----
        "msg_no_replays_title": "未发现回放文件",
        "msg_no_replays_body": "仅支持 .korablireplay 后缀的俄服回放文件。",
        "msg_no_client_title": "未选择游戏目录",
        "msg_no_client_body": "请先选择俄服游戏目录，以便自动读取地图与本地化数据。",
        "msg_no_cache_title": "无缓存可清理",
        "msg_no_cache_body": "当前没有已同步的版本数据缓存。",
        "msg_confirm_clear_title": "确认清除缓存",
        "msg_confirm_clear_body": "将删除本地同步缓存目录：\n{path}\n\n下次使用时会自动从游戏目录重新同步（不会影响游戏本体与已生成视频）。是否继续？",
        "msg_partial_fail_title": "部分回放渲染失败（{n} 场）",
        "msg_partial_fail_footer": "\n\n完整排查记录可在「高级」选项卡底部的运行日志中查看。",
        # ---- HUD / 目录兜底 ----
        "chat_sender_system": "系统",
        "chat_sender_player": "玩家#{id}",
        "unknown_ship_id": "未知战舰#{id}",
        "unknown_time": "未知时间",
        "unknown_map": "未知地图",
        # ---- 通用与更新器错误 ----
        "err_unknown": "未知错误",
        "err_download_failed": "下载失败",
        "upd_err_parse_tag": "无法从 GitHub 发布页解析最新版本号：{url}",
        "upd_err_api_format": "GitHub API 返回格式异常。",
        "upd_err_http": "GitHub 返回 HTTP {code}：{reason}",
        "upd_err_connect": "连接 GitHub 失败：{err}",
        "upd_err_cancelled": "已取消更新下载。",
        "upd_err_empty_download": "下载文件为空，请稍后重试。",
        "upd_err_missing_file": "更新文件不存在或为空：{path}",
        "upd_err_invalid_exe": "下载的安装包格式异常（非有效 Windows 可执行文件）。",
        "upd_err_corrupt_zip": "下载的压缩包已损坏：{name}",
        "upd_err_zip_no_exe": "压缩包内未找到 WoWs-Mini-Relpay-Ru.exe。",
        "upd_err_extract_no_exe": "解压后的更新目录中未找到 WoWs-Mini-Relpay-Ru.exe。",
        "upd_err_win_only": "快速拉取更新仅支持 Windows 平台。",
        "upd_err_unsupported_mode": "当前运行模式不支持自动覆盖更新：{mode}",
        # ---- 核心管线底层错误 ----
        "core_err_bad_replay_header": "无效的俄服回放文件头：{path}",
        "core_err_bad_replay_magic": "无效的俄服回放文件头（预期 12 32 34 11）：{path}",
        "core_err_missing_meta_block": "回放缺少元数据块：{path}",
        "core_err_bad_meta_len": "回放元数据块长度异常 ({blen})：{path}",
        "core_err_block_header_trunc": "回放块头截断：{path}",
        "core_err_block_body_trunc": "回放块内容截断 (len={blen})：{path}",
        "core_err_missing_base_meta": "回放中缺少基础元数据块：{path}",
        "core_err_missing_stream_len": "回放缺少加密流长度头：{path}",
        "core_err_game_dir_missing": "未找到俄服游戏目录：{path}",
        "core_err_bin_dir_missing": "缺少 bin 目录，确认是否为俄服游戏目录：{path}",
        "core_err_no_valid_build": "在 {path} 下未找到任何有效 build 子目录",
        "core_err_idx_dir_missing": "缺少 idx 索引目录：{path}",
        "core_err_pkg_dir_missing": "缺少 res_packages 目录：{path}",
        "core_err_bad_idx": "不支持或损坏的 .idx 文件：{path}",
        "core_err_unknown_idx_ver": "未知的 .idx 版本号 0x{ver}：{path}",
        "core_err_vfs_missing": "VFS 中未找到文件：{path}",
        "core_err_pkg_missing": "缺少资源包文件：{path}",
        "core_err_no_synced_data": "在 {path} 中未找到任何已同步的俄服客户端数据，请先同步客户端数据。",
        "core_err_empty_timeline": "回放时间轴为空，无法渲染视频。",
        "core_err_render_cancelled": "渲染任务已取消。",
        # ---- CLI 命令行 ----
        "cli_desc": "俄服《战舰世界》（Mir Korabley / Lesta）扁平化小地图回放渲染工具",
        "cli_help_data_dir": "版本化数据缓存目录（默认：{default}）",
        "cli_help_sync": "从俄服客户端目录同步版本定义、地图与汉化 mod",
        "cli_help_game_dir": "俄服游戏根目录（默认：{default}）",
        "cli_help_build": "指定 bin/<build> 目录号（默认自动选取最新版本）",
        "cli_help_i18n_only": "仅快速同步汉化 mod 船名/地图名与字体",
        "cli_help_maps": "仅提取指定地图名（默认提取全部战斗地图）",
        "cli_help_inspect": "解析并校验 .korablireplay 回放元数据、船名本地化与事件统计",
        "cli_help_replay": ".korablireplay 文件路径",
        "cli_help_render": "将 .korablireplay 渲染为扁平化 H.264 MP4 小地图回放视频",
        "cli_help_output": "输出 MP4 文件路径",
        "cli_help_fps": "输出视频帧率（默认 25fps，与倍速解耦，调高仅提升流畅度）",
        "cli_help_speed": "播放倍率（0.5=慢2倍 ~ 4.0=快4倍，默认 1.0 对齐原项目 20× 战局速）",
        "cli_help_res": "输出分辨率（仅支持 720p / 1K / 2K / 4K，默认 1920x1080）",
        "cli_help_lang": "界面与渲染语言（auto 跟随系统，或指定 zh_CN / zh_TW / ru / en）",
        "cli_help_encoder": "视频编码器（默认 auto 自动优先 GPU 硬件编码，失败回退 x264）",
        "cli_help_keyframes": "同时导出代表性关键帧 PNG 到此目录",
        "cli_help_max_frames": "仅渲染前 N 帧（用于快速调试）",
        "cli_help_no_smoke": "关闭地图烟雾渲染",
        "cli_help_no_unspotted": "关闭灭点船只名称显示",
        "cli_help_no_spotted": "关闭在点船只名称显示",
        "cli_help_no_shells": "关闭炮弹轨迹显示",
        "cli_help_no_torpedoes": "关闭鱼雷轨迹显示",
        "cli_help_no_planes": "关闭航空中队显示",
        "cli_help_no_chat": "关闭底部局内聊天区域显示",
        "cli_help_no_ribbons": "关闭作战勋带面板显示",
        "cli_help_no_consumables": "关闭主角消耗品状态栏显示",
        "cli_help_no_damage_log": "关闭交火伤害明细面板显示",
        "cli_help_versions": "列出已同步的俄服版本缓存",
        "cli_help_gui": "启动桌面图形界面（自动识别正式服/PT、拖拽批量渲染）",
        "cli_err_resolution": "仅支持 16:9 常见分辨率（720p / 1K / 2K / 4K：{allowed}），收到：{val}",
        "cli_err_speed_num": "播放倍率必须是数字（{min}~{max}），收到：{val}",
        "cli_err_speed_range": "播放倍率仅允许 {min}x（慢2倍）至 {max}x（快4倍），收到：{val}",
        "cli_sync_done": "[同步完成] 耗时 {dt:.2f}s",
        "cli_sync_ver": "  客户端版本 : {ver} (完整: {full}, build: {build})",
        "cli_sync_out": "  输出目录   : {out}",
        "cli_sync_defs": "  实体定义数 : {n}",
        "cli_sync_ships": "  战舰总数   : {total}（中文词条命中: {zh}）",
        "cli_sync_proj_cons": "  弹药/消耗品: {proj} / {cons}",
        "cli_sync_maps": "  提取地图数 : {n}",
        "cli_sync_fonts": "  渲染字体   : {fonts}",
        "cli_sync_sys_font": "使用系统字体",
        "cli_sync_i18n_sources": "  本地化来源 : {n}",
        "cli_sync_source_item": "    - [{kind}] {path} -> {inner} ({count} 条)",
        "cli_early_exit": "回放结束（主视角提前退出，战局尚未结束）",
        "cli_early_exit_post": "回放结束（主视角提前退出，战后结算：{post}）",
        "cli_inspect_done": "[解析完成] 耗时 {dt:.2f}s",
        "cli_inspect_ver": "  回放版本 : {ver}（使用本地定义 v{short}）",
        "cli_inspect_map": "  战斗地图 : {map} ({space})",
        "cli_inspect_mode": "  模式/结果: {btype} · {scenario} | {result}",
        "cli_inspect_player": "  录制玩家 : {player} | 帧数: {frames}",
        "cli_inspect_ribbons": "  主角勋带 : 累计 {total} 枚（{kinds} 类） | 消耗品槽位: {slots} 个",
        "cli_inspect_dmg": "  交火明细 : 造成伤害 {dealt_ships} 艘（合计 {dealt_total:,}） | 承受伤害 {taken_ships} 艘（合计 {taken_total:,}）",
        "cli_inspect_diag": "  诊断统计 : {diag}",
        "cli_inspect_ships_hdr": "\n  参战舰船：",
        "cli_side_ally": "我方",
        "cli_side_enemy": "敌方",
        "cli_self_tag": " [自己]",
        "cli_render_done": "[渲染完成] 解析 {parse_dt:.2f}s | 渲染+编码 {enc_dt:.2f}s | 总耗时 {total_dt:.2f}s",
        "cli_render_video": "  输出视频 : {path} ({w}x{h}, {frames} 帧 @ {fps}fps, {mult:.2g}x / {eff:.0f}x 战局速, {enc})",
        "cli_render_map": "  地图/模式: {map} · {btype} ({result})",
        "cli_render_keyframes": "  关键帧图 : 共导出 {n} 张",
        "cli_versions_empty": "当前尚未同步任何俄服客户端版本，请运行 `korabli-minimap sync`。",
        "cli_versions_header": "已同步的俄服客户端版本：",
    },
    "zh_TW": {
        # ---- 渲染器 HUD ----
        "hud_allies": "我方艦隊",
        "hud_enemies": "敵方艦隊",
        "hud_total_hp": "總血量 {hp}",
        "hud_hp_pct": "生命值 ({pct}%)",
        "hud_sunk": "已沉沒",
        "hud_dmg_caused": "造成傷害",
        "hud_dmg_potential": "潛在傷害",
        "hud_dmg_spotting": "偵察傷害",
        "hud_kills": "擊沉敵艦",
        "hud_chat_title": "局內聊天（{n}）",
        "hud_chat_sub": "即時同步俄服全部 / 隊友 / 小隊頻道",
        "hud_chat_empty": "暫無局內聊天紀錄",
        "hud_killfeed_title": "擊殺播報（累計 {n}）",
        "hud_killfeed_empty": "暫無擊沉紀錄",
        "hud_ribbons_title": "作戰勳帶（累計 {n}）",
        "hud_ribbons_empty": "暫無勳帶紀錄",
        "hud_consumables_empty": "無可用消耗品",
        "hud_dmglog_dealt": "造成傷害",
        "hud_dmglog_taken": "承受傷害",
        "hud_dmglog_empty": "暫無交火紀錄",
        "hud_unknown_ship": "未知",
        "hud_final_score": "最終比分  {ally} : {enemy}",
        "hud_early_exit_score": "戰局尚未結束 · 退出時比分  {ally} : {enemy}",
        "hud_early_exit_with_result": "退出時比分  {ally} : {enemy} · 戰後結算：{outcome}",
        "result_victory": "勝利",
        "result_defeat": "失敗",
        "result_draw": "平手",
        "result_ended": "戰鬥結束",
        "result_replay_ended": "重播結束",
        # ---- GUI 标签页 ----
        "tab_replays": "重播",
        "tab_advanced": "進階",
        "tab_settings": "設定",
        "tab_about": "關於",
        # ---- GUI 通用 / 顶部 ----
        "channel_live": "正式服",
        "channel_pt": "PT測試服",
        "channel_custom": "自訂",
        "source_game": "遊戲目錄",
        "source_drop": "手動拖入",
        "tag_drop": "拖入",
        "status_ready": "● v{ver} 已就緒",
        "status_syncing": "◌ 正在同步資料...",
        "status_wait_sync": "◌ 準備同步 v{ver}",
        "status_sync_fail": "● 同步失敗",
        "no_client_found": "未偵測到俄服客戶端，請點擊右側「選擇目錄」",
        "label_game_dir": "遊戲目錄",
        "btn_choose_dir": "選擇目錄",
        "dlg_choose_game_dir": "選擇俄服《戰艦世界》正式服或 PT 測試服遊戲目錄",
        # ---- Tab 1 ----
        "search_placeholder": "搜尋戰艦、地圖或日期...",
        "btn_select_all": "全選",
        "btn_unselect_all": "取消全選",
        "btn_import_replays": "匯入重播",
        "dlg_import_replays": "匯入俄服重播檔案",
        "dlg_replay_filter": "俄服戰艦世界重播 (*.korablireplay)",
        "col_ship": "駕駛戰艦",
        "col_map": "地圖",
        "col_time": "戰鬥時間",
        "footer_replays": "共 {n} 場重播 · 可直接將 .korablireplay 檔案拖入視窗",
        "btn_refresh_list": "重新整理",
        "card_export": "匯出設定",
        "label_resolution": "解析度",
        "res_1k": "1920 × 1080  (1K)",
        "res_720p": "1280 × 720   (720p)",
        "res_2k": "2560 × 1440  (2K)",
        "res_4k": "3840 × 2160  (4K)",
        "label_fps": "影格率 (FPS)",
        "sel_hint_empty": "請勾選左側重播，或拖入檔案",
        "sel_hint_count": "已選擇 {n} 場重播",
        "btn_start_render": "開始產生",
        "btn_start_render_n": "開始產生 ({n} 場)",
        "btn_stop_render": "停止產生",
        "btn_open_output": "開啟輸出資料夾",
        "tip_auto_folder": "產生後依時間建立資料夾並自動開啟",
        "prog_preparing": "準備產生 {n} 場重播...",
        "prog_parsing": "正在解析重播...",
        "prog_rendering": "渲染中 {pct}% ({done}/{total} 影格)",
        "prog_stopping": "正在安全停止...",
        "prog_stopped": "已停止（已完成 {ok} 場）",
        "prog_done": "產生完成：成功 {ok} 場",
        "prog_done_fail": "產生完成：成功 {ok} 場，失敗 {fail} 場",
        "prog_first_sync": "正在首次同步客戶端資源...",
        "prog_first_sync_sub": "僅需幾秒，後續無需重複同步",
        "prog_ver_sync": "正在同步 v{ver} 客戶端資源...",
        "prog_wait": "請稍候",
        "tooltip_item": "{ship} · {map}\n時間：{time}\n檔案：{file}",
        # ---- Tab 2 ----
        "adv_layers_title": "小地圖與畫面圖層",
        "btn_reset_defaults": "恢復預設",
        "chk_smoke": "顯示地圖煙霧",
        "chk_unspotted": "顯示滅點船隻名稱",
        "chk_spotted": "顯示在點船隻名稱",
        "chk_mini_hp": "顯示小地圖迷你血條",
        "chk_chat": "顯示底部局內聊天區域",
        "chk_shells": "顯示主砲砲彈軌跡",
        "chk_torps": "顯示魚雷軌跡",
        "chk_planes": "顯示航空中隊",
        "chk_rings": "顯示雷達 / 水聽探測圈",
        "chk_dead": "顯示沉沒殘骸圖示",
        "chk_grid": "顯示 10×10 戰術網格",
        "chk_ribbons": "顯示作戰勳帶面板",
        "chk_consumables": "顯示主角消耗品狀態欄",
        "chk_damage_log": "顯示交火傷害明細",
        "adv_extra_title": "匯出附加選項",
        "chk_keyframes": "同時匯出代表性關鍵影格截圖（開局 / 煙霧 / 滅點 / 交戰 / 終局）",
        "label_banner_sec": "終局結算停留：",
        "suffix_sec": " 秒",
        "adv_log_title": "執行與排查紀錄",
        "btn_clear_log": "清空紀錄",
        "log_placeholder": "同步與渲染詳細紀錄將顯示於此處...",
        # ---- Tab 3 ----
        "set_appearance_title": "外觀與語言",
        "label_language": "介面與渲染語言：",
        "lang_system": "跟隨系統 ({detected})",
        "label_theme": "介面主題：",
        "theme_system": "跟隨系統",
        "theme_dark": "深色",
        "theme_light": "淺色",
        "set_playback_title": "播放與倍速",
        "label_speed": "播放倍率：",
        "speed_pill_slow2": "0.5× (慢2倍)",
        "speed_pill_default": "1× (預設)",
        "set_client_title": "客戶端與中文化資料",
        "set_client_summary": "已識別客戶端：正式服 {live} 個、PT 測試服 {pt} 個\n目前選中目錄：{cur}\n已快取資料版本：{vers}",
        "not_selected": "未選擇",
        "not_synced": "尚未同步",
        "btn_rescan_clients": "重新掃描本機客戶端 (含 PT)",
        "btn_sync_i18n": "僅更新中文化詞庫",
        "btn_sync_full": "重新同步目前客戶端資料",
        "set_files_title": "檔案與快取",
        "label_output_dir": "影片輸出目錄：",
        "btn_change_dir": "變更目錄",
        "btn_open_dir": "開啟目錄",
        "dlg_choose_output_dir": "選擇影片輸出根目錄",
        "chk_auto_open": "每次批次產生完成後自動開啟本次時間戳資料夾",
        "label_data_dir": "本機資料目錄：",
        "btn_clear_cache": "清除版本快取",
        # ---- Tab 4 ----
        "about_desc": "俄服《戰艦世界》（Mir Korabley / Lesta）扁平化小地圖重播批次渲染工具",
        "about_meta": "應用版本：{app_ver}  ·  已同步俄服版本：{vers}  ·  內建 FFmpeg",
        "btn_visit_github": "前往 GitHub 儲存庫",
        "btn_open_app_dir": "開啟程式目錄",
        "btn_check_update": "檢查更新",
        "btn_pull_update": "快速拉取更新",
        "btn_cancel_update": "取消下載",
        "btn_open_release": "開啟發布頁",
        "upd_checking": "正在檢查 GitHub 最新版本...",
        "upd_latest": "目前已是最新版本（v{ver}）",
        "upd_available": "發現新版本 v{latest}（目前 v{cur}）",
        "upd_downloading": "正在拉取更新：{done} / {total} ({pct}%)",
        "upd_downloading_unknown": "正在拉取更新：{done}",
        "upd_applying": "下載完成，正在套用更新並重新啟動...",
        "upd_cancelled": "已取消更新下載",
        "upd_dev_hint": "目前為原始碼開發模式，請點擊「開啟發布頁」檢視或使用 git pull 更新。",
        "upd_failed": "檢查/拉取更新失敗：{err}",
        "about_credit": "視覺與渲染管線參考 WoWs-Builder-Team/minimap_renderer · 詞庫自動讀取客戶端本地化 mod",
        # ---- 弹窗 ----
        "msg_no_replays_title": "未發現重播檔案",
        "msg_no_replays_body": "僅支援 .korablireplay 副檔名的俄服重播檔案。",
        "msg_no_client_title": "未選擇遊戲目錄",
        "msg_no_client_body": "請先選擇俄服遊戲目錄，以便自動讀取地圖與本地化資料。",
        "msg_no_cache_title": "無快取可清理",
        "msg_no_cache_body": "目前沒有已同步的版本資料快取。",
        "msg_confirm_clear_title": "確認清除快取",
        "msg_confirm_clear_body": "將刪除本機同步快取目錄：\n{path}\n\n下次使用時會自動從遊戲目錄重新同步（不影響遊戲本體與已產生的影片）。是否繼續？",
        "msg_partial_fail_title": "部分重播渲染失敗（{n} 場）",
        "msg_partial_fail_footer": "\n\n完整排查紀錄可在「進階」分頁底部的執行紀錄中查看。",
        # ---- HUD / 目錄兜底 ----
        "chat_sender_system": "系統",
        "chat_sender_player": "玩家#{id}",
        "unknown_ship_id": "未知戰艦#{id}",
        "unknown_time": "未知時間",
        "unknown_map": "未知地圖",
        # ---- 通用與更新器錯誤 ----
        "err_unknown": "未知錯誤",
        "err_download_failed": "下載失敗",
        "upd_err_parse_tag": "無法從 GitHub 發布頁解析最新版本號：{url}",
        "upd_err_api_format": "GitHub API 回傳格式異常。",
        "upd_err_http": "GitHub 回傳 HTTP {code}：{reason}",
        "upd_err_connect": "連線 GitHub 失敗：{err}",
        "upd_err_cancelled": "已取消更新下載。",
        "upd_err_empty_download": "下載檔案為空，請稍後重試。",
        "upd_err_missing_file": "更新檔案不存在或為空：{path}",
        "upd_err_invalid_exe": "下載的安裝包格式異常（非有效 Windows 執行檔）。",
        "upd_err_corrupt_zip": "下載的壓縮檔已損壞：{name}",
        "upd_err_zip_no_exe": "壓縮檔內找不到 WoWs-Mini-Relpay-Ru.exe。",
        "upd_err_extract_no_exe": "解壓後的更新目錄中找不到 WoWs-Mini-Relpay-Ru.exe。",
        "upd_err_win_only": "快速拉取更新僅支援 Windows 平台。",
        "upd_err_unsupported_mode": "目前執行模式不支援自動覆寫更新：{mode}",
        # ---- 核心管線底層錯誤 ----
        "core_err_bad_replay_header": "無效的俄服重播檔案標頭：{path}",
        "core_err_bad_replay_magic": "無效的俄服重播檔案標頭（預期 12 32 34 11）：{path}",
        "core_err_missing_meta_block": "重播缺少中繼資料區塊：{path}",
        "core_err_bad_meta_len": "重播中繼資料區塊長度異常 ({blen})：{path}",
        "core_err_block_header_trunc": "重播區塊標頭截斷：{path}",
        "core_err_block_body_trunc": "重播區塊內容截斷 (len={blen})：{path}",
        "core_err_missing_base_meta": "重播中缺少基礎中繼資料區塊：{path}",
        "core_err_missing_stream_len": "重播缺少加密串流長度標頭：{path}",
        "core_err_game_dir_missing": "找不到俄服遊戲目錄：{path}",
        "core_err_bin_dir_missing": "缺少 bin 目錄，請確認是否為俄服遊戲目錄：{path}",
        "core_err_no_valid_build": "在 {path} 下找不到任何有效的 build 子目錄",
        "core_err_idx_dir_missing": "缺少 idx 索引目錄：{path}",
        "core_err_pkg_dir_missing": "缺少 res_packages 目錄：{path}",
        "core_err_bad_idx": "不支援或已損壞的 .idx 檔案：{path}",
        "core_err_unknown_idx_ver": "未知的 .idx 版本號 0x{ver}：{path}",
        "core_err_vfs_missing": "VFS 中找不到檔案：{path}",
        "core_err_pkg_missing": "缺少資源封包檔案：{path}",
        "core_err_no_synced_data": "在 {path} 中找不到任何已同步的俄服客戶端資料，請先同步客戶端資料。",
        "core_err_empty_timeline": "重播時間軸為空，無法渲染影片。",
        "core_err_render_cancelled": "渲染任務已取消。",
        # ---- CLI 命令列 ----
        "cli_desc": "俄服《戰艦世界》（Mir Korabley / Lesta）扁平化小地圖重播渲染工具",
        "cli_help_data_dir": "版本化資料快取目錄（預設：{default}）",
        "cli_help_sync": "從俄服客戶端目錄同步版本定義、地圖與中文化 mod",
        "cli_help_game_dir": "俄服遊戲根目錄（預設：{default}）",
        "cli_help_build": "指定 bin/<build> 目錄編號（預設自動選取最新版本）",
        "cli_help_i18n_only": "僅快速同步中文化 mod 船名/地圖名與字型",
        "cli_help_maps": "僅擷取指定地圖名（預設擷取全部戰鬥地圖）",
        "cli_help_inspect": "解析並檢驗 .korablireplay 重播中繼資料、船名本地化與事件統計",
        "cli_help_replay": ".korablireplay 檔案路徑",
        "cli_help_render": "將 .korablireplay 渲染為扁平化 H.264 MP4 小地圖重播影片",
        "cli_help_output": "輸出 MP4 檔案路徑",
        "cli_help_fps": "輸出影片影格率（預設 25fps，與倍速解耦，調高僅提升流暢度）",
        "cli_help_speed": "播放倍率（0.5=慢2倍 ~ 4.0=快4倍，預設 1.0 對齊原專案 20× 戰局速）",
        "cli_help_res": "輸出解析度（僅支援 720p / 1K / 2K / 4K，預設 1920x1080）",
        "cli_help_lang": "介面與渲染語言（auto 跟隨系統，或指定 zh_CN / zh_TW / ru / en）",
        "cli_help_encoder": "影片編碼器（預設 auto 自動優先 GPU 硬體編碼，失敗回退 x264）",
        "cli_help_keyframes": "同時匯出代表性關鍵影格 PNG 至此目錄",
        "cli_help_max_frames": "僅渲染前 N 影格（用於快速除錯）",
        "cli_help_no_smoke": "關閉地圖煙霧渲染",
        "cli_help_no_unspotted": "關閉滅點船隻名稱顯示",
        "cli_help_no_spotted": "關閉在點船隻名稱顯示",
        "cli_help_no_shells": "關閉砲彈軌跡顯示",
        "cli_help_no_torpedoes": "關閉魚雷軌跡顯示",
        "cli_help_no_planes": "關閉航空中隊顯示",
        "cli_help_no_chat": "關閉底部局內聊天區域顯示",
        "cli_help_no_ribbons": "關閉作戰勳帶面板顯示",
        "cli_help_no_consumables": "關閉主角消耗品狀態欄顯示",
        "cli_help_no_damage_log": "關閉交火傷害明細面板顯示",
        "cli_help_versions": "列出已同步的俄服版本快取",
        "cli_help_gui": "啟動桌面圖形介面（自動識別正式服/PT、拖曳批次渲染）",
        "cli_err_resolution": "僅支援 16:9 常見解析度（720p / 1K / 2K / 4K：{allowed}），收到：{val}",
        "cli_err_speed_num": "播放倍率必須是數字（{min}~{max}），收到：{val}",
        "cli_err_speed_range": "播放倍率僅允許 {min}x（慢2倍）至 {max}x（快4倍），收到：{val}",
        "cli_sync_done": "[同步完成] 耗時 {dt:.2f}s",
        "cli_sync_ver": "  客戶端版本 : {ver} (完整: {full}, build: {build})",
        "cli_sync_out": "  輸出目錄   : {out}",
        "cli_sync_defs": "  實體定義數 : {n}",
        "cli_sync_ships": "  戰艦總數   : {total}（中文詞條命中: {zh}）",
        "cli_sync_proj_cons": "  彈藥/消耗品: {proj} / {cons}",
        "cli_sync_maps": "  擷取地圖數 : {n}",
        "cli_sync_fonts": "  渲染字型   : {fonts}",
        "cli_sync_sys_font": "使用系統字型",
        "cli_sync_i18n_sources": "  本地化來源 : {n}",
        "cli_sync_source_item": "    - [{kind}] {path} -> {inner} ({count} 條)",
        "cli_early_exit": "重播結束（主視角提前退出，戰局尚未結束）",
        "cli_early_exit_post": "重播結束（主視角提前退出，戰後結算：{post}）",
        "cli_inspect_done": "[解析完成] 耗時 {dt:.2f}s",
        "cli_inspect_ver": "  重播版本 : {ver}（使用本機定義 v{short}）",
        "cli_inspect_map": "  戰鬥地圖 : {map} ({space})",
        "cli_inspect_mode": "  模式/結果: {btype} · {scenario} | {result}",
        "cli_inspect_player": "  錄製玩家 : {player} | 影格數: {frames}",
        "cli_inspect_ribbons": "  主角勳帶 : 累計 {total} 枚（{kinds} 類） | 消耗品槽位: {slots} 個",
        "cli_inspect_dmg": "  交火明細 : 造成傷害 {dealt_ships} 艘（合計 {dealt_total:,}） | 承受傷害 {taken_ships} 艘（合計 {taken_total:,}）",
        "cli_inspect_diag": "  診斷統計 : {diag}",
        "cli_inspect_ships_hdr": "\n  參戰艦船：",
        "cli_side_ally": "我方",
        "cli_side_enemy": "敵方",
        "cli_self_tag": " [自己]",
        "cli_render_done": "[渲染完成] 解析 {parse_dt:.2f}s | 渲染+編碼 {enc_dt:.2f}s | 總耗時 {total_dt:.2f}s",
        "cli_render_video": "  輸出影片 : {path} ({w}x{h}, {frames} 影格 @ {fps}fps, {mult:.2g}x / {eff:.0f}x 戰局速, {enc})",
        "cli_render_map": "  地圖/模式: {map} · {btype} ({result})",
        "cli_render_keyframes": "  關鍵影格 : 共匯出 {n} 張",
        "cli_versions_empty": "目前尚未同步任何俄服客戶端版本，請執行 `korabli-minimap sync`。",
        "cli_versions_header": "已同步的俄服客戶端版本：",
    },
    "ru": {
        # ---- Renderer HUD ----
        "hud_allies": "Союзники",
        "hud_enemies": "Противники",
        "hud_total_hp": "ХП {hp}",
        "hud_hp_pct": "Боеспособность ({pct}%)",
        "hud_sunk": "Потоплен",
        "hud_dmg_caused": "Урон",
        "hud_dmg_potential": "Потенц. урон",
        "hud_dmg_spotting": "Разведданные",
        "hud_kills": "Потоплено",
        "hud_chat_title": "Боевой чат ({n})",
        "hud_chat_sub": "Все / Команда / Отряд",
        "hud_chat_empty": "Сообщений пока нет",
        "hud_killfeed_title": "Уничтожения ({n})",
        "hud_killfeed_empty": "Уничтожений пока нет",
        "hud_ribbons_title": "Ленты боя ({n})",
        "hud_ribbons_empty": "Лент пока нет",
        "hud_consumables_empty": "Нет снаряжения",
        "hud_dmglog_dealt": "Нанесено",
        "hud_dmglog_taken": "Получено",
        "hud_dmglog_empty": "Нет данных",
        "hud_unknown_ship": "Неизв.",
        "hud_final_score": "Итоговый счёт  {ally} : {enemy}",
        "hud_early_exit_score": "Бой не завершён · Счёт  {ally} : {enemy}",
        "hud_early_exit_with_result": "Счёт при выходе  {ally} : {enemy} · Итог: {outcome}",
        "result_victory": "ПОБЕДА",
        "result_defeat": "ПОРАЖЕНИЕ",
        "result_draw": "НИЧЬЯ",
        "result_ended": "БОЙ ЗАВЕРШЁН",
        "result_replay_ended": "РЕПЛЕЙ ЗАВЕРШЁН",
        # ---- GUI Tabs ----
        "tab_replays": "Реплеи",
        "tab_advanced": "Дополнительно",
        "tab_settings": "Настройки",
        "tab_about": "О программе",
        # ---- GUI General ----
        "channel_live": "Основа",
        "channel_pt": "Общий тест (PT)",
        "channel_custom": "Папка",
        "source_game": "Клиент",
        "source_drop": "Добавлен",
        "tag_drop": "Файл",
        "status_ready": "● v{ver} готов",
        "status_syncing": "◌ Синхронизация...",
        "status_wait_sync": "◌ Ожидает v{ver}",
        "status_sync_fail": "● Ошибка синхр.",
        "no_client_found": "Клиент Мир кораблей не найден — нажмите «Выбрать»",
        "label_game_dir": "Клиент",
        "btn_choose_dir": "Выбрать",
        "dlg_choose_game_dir": "Выберите папку клиента Мир кораблей (основной или Общий тест)",
        # ---- Tab 1 ----
        "search_placeholder": "Поиск корабля, карты или даты...",
        "btn_select_all": "Все",
        "btn_unselect_all": "Снять",
        "btn_import_replays": "Добавить",
        "dlg_import_replays": "Выберите реплеи Мир кораблей",
        "dlg_replay_filter": "Реплеи Мир кораблей (*.korablireplay)",
        "col_ship": "Корабль",
        "col_map": "Карта",
        "col_time": "Дата боя",
        "footer_replays": "Реплеев: {n} · Можно перетащить файлы .korablireplay в окно",
        "btn_refresh_list": "Обновить",
        "card_export": "Параметры видео",
        "label_resolution": "Разрешение",
        "res_1k": "1920 × 1080  (1K)",
        "res_720p": "1280 × 720   (720p)",
        "res_2k": "2560 × 1440  (2K)",
        "res_4k": "3840 × 2160  (4K)",
        "label_fps": "Частота (FPS)",
        "sel_hint_empty": "Отметьте реплеи или перетащите файлы",
        "sel_hint_count": "Выбрано реплеев: {n}",
        "btn_start_render": "Создать видео",
        "btn_start_render_n": "Создать ({n})",
        "btn_stop_render": "Остановить",
        "btn_open_output": "Открыть папку вывода",
        "tip_auto_folder": "Автопапка по дате и открытие после рендера",
        "prog_preparing": "Подготовка ({n})...",
        "prog_parsing": "Разбор реплея...",
        "prog_rendering": "Рендер {pct}% ({done}/{total})",
        "prog_stopping": "Остановка...",
        "prog_stopped": "Остановлено (готово: {ok})",
        "prog_done": "Готово: успешно {ok}",
        "prog_done_fail": "Готово: успешно {ok}, ошибок {fail}",
        "prog_first_sync": "Первичная синхронизация клиента...",
        "prog_first_sync_sub": "Займёт несколько секунд",
        "prog_ver_sync": "Синхронизация v{ver}...",
        "prog_wait": "Пожалуйста, подождите",
        "tooltip_item": "{ship} · {map}\nВремя: {time}\nФайл: {file}",
        # ---- Tab 2 ----
        "adv_layers_title": "Слои миникарты и интерфейса",
        "btn_reset_defaults": "Сбросить",
        "chk_smoke": "Отображать дымы",
        "chk_unspotted": "Названия пропавших кораблей",
        "chk_spotted": "Названия видимых кораблей",
        "chk_mini_hp": "Полосы ХП на миникарте",
        "chk_chat": "Панель боевого чата",
        "chk_shells": "Трассеры снарядов ГК",
        "chk_torps": "Торпеды",
        "chk_planes": "Эскадрильи авиации",
        "chk_rings": "Радиусы РЛС / ГАП",
        "chk_dead": "Отметки потопленных кораблей",
        "chk_grid": "Сетка 10×10",
        "chk_ribbons": "Панель лент боя",
        "chk_consumables": "Панель снаряжения игрока",
        "chk_damage_log": "Детализация урона",
        "adv_extra_title": "Дополнительно при экспорте",
        "chk_keyframes": "Сохранять ключевые кадры PNG (старт / дымы / бой / финал)",
        "label_banner_sec": "Баннер итога:",
        "suffix_sec": " сек",
        "adv_log_title": "Журнал событий",
        "btn_clear_log": "Очистить",
        "log_placeholder": "Подробный журнал синхронизации и рендера...",
        # ---- Tab 3 ----
        "set_appearance_title": "Внешний вид и язык",
        "label_language": "Язык интерфейса и видео:",
        "lang_system": "Как в системе ({detected})",
        "label_theme": "Тема оформления:",
        "theme_system": "Как в системе",
        "theme_dark": "Тёмная",
        "theme_light": "Светлая",
        "set_playback_title": "Воспроизведение и скорость",
        "label_speed": "Множитель скорости:",
        "speed_pill_slow2": "0.5× (-2×)",
        "speed_pill_default": "1× (станд.)",
        "set_client_title": "Клиент и данные локализации",
        "set_client_summary": "Найдено клиентов: основа {live}, PT {pt}\nТекущая папка: {cur}\nСинхронизированные версии: {vers}",
        "not_selected": "Не выбрано",
        "not_synced": "Нет данных",
        "btn_rescan_clients": "Найти клиенты (вкл. PT)",
        "btn_sync_i18n": "Обновить локализацию",
        "btn_sync_full": "Пересинхронизировать клиент",
        "set_files_title": "Файлы и кэш",
        "label_output_dir": "Папка вывода:",
        "btn_change_dir": "Изменить",
        "btn_open_dir": "Открыть",
        "dlg_choose_output_dir": "Выберите корневую папку для видео",
        "chk_auto_open": "Автоматически открывать папку после завершения рендера",
        "label_data_dir": "Папка кэша:",
        "btn_clear_cache": "Очистить кэш версий",
        # ---- Tab 4 ----
        "about_desc": "Рендерер миникарты реплеев Мир кораблей (Lesta) в плоском стиле",
        "about_meta": "Версия: {app_ver}  ·  Клиент: {vers}  ·  Встроенный FFmpeg",
        "btn_visit_github": "Репозиторий GitHub",
        "btn_open_app_dir": "Папка программы",
        "btn_check_update": "Проверить обновления",
        "btn_pull_update": "Быстро обновить",
        "btn_cancel_update": "Отмена",
        "btn_open_release": "Страница релиза",
        "upd_checking": "Проверка обновлений на GitHub...",
        "upd_latest": "Установлена последняя версия (v{ver})",
        "upd_available": "Доступна новая версия v{latest} (текущая v{cur})",
        "upd_downloading": "Загрузка обновления: {done} / {total} ({pct}%)",
        "upd_downloading_unknown": "Загрузка обновления: {done}",
        "upd_applying": "Загрузка завершена, установка и перезапуск...",
        "upd_cancelled": "Загрузка обновления отменена",
        "upd_dev_hint": "Режим исходного кода — откройте страницу релиза или выполните git pull.",
        "upd_failed": "Ошибка обновления: {err}",
        "about_credit": "Вдохновлено WoWs-Builder-Team/minimap_renderer · Адаптировано для Мир кораблей",
        # ---- Dialogs ----
        "msg_no_replays_title": "Реплеи не найдены",
        "msg_no_replays_body": "Поддерживаются только файлы реплеев с расширением .korablireplay.",
        "msg_no_client_title": "Не выбран клиент",
        "msg_no_client_body": "Сначала выберите папку клиента Мир кораблей для загрузки карт и данных.",
        "msg_no_cache_title": "Кэш пуст",
        "msg_no_cache_body": "Локальный кэш версий отсутствует.",
        "msg_confirm_clear_title": "Очистка кэша",
        "msg_confirm_clear_body": "Удалить папку кэша версий:\n{path}\n\nПри следующем запуске данные синхронизируются автоматически. Продолжить?",
        "msg_partial_fail_title": "Ошибки рендера ({n})",
        "msg_partial_fail_footer": "\n\nПодробности смотрите в журнале на вкладке «Дополнительно».",
        # ---- HUD / Catalog Fallbacks ----
        "chat_sender_system": "Система",
        "chat_sender_player": "Игрок#{id}",
        "unknown_ship_id": "Корабль #{id}",
        "unknown_time": "Неизвестно",
        "unknown_map": "Неизв. карта",
        # ---- General & Updater Errors ----
        "err_unknown": "Неизвестная ошибка",
        "err_download_failed": "Ошибка загрузки",
        "upd_err_parse_tag": "Не удалось определить последнюю версию со страницы GitHub: {url}",
        "upd_err_api_format": "Некорректный формат ответа GitHub API.",
        "upd_err_http": "GitHub вернул HTTP {code}: {reason}",
        "upd_err_connect": "Не удалось подключиться к GitHub: {err}",
        "upd_err_cancelled": "Загрузка обновления отменена.",
        "upd_err_empty_download": "Загруженный файл пуст, повторите попытку позже.",
        "upd_err_missing_file": "Файл обновления отсутствует или пуст: {path}",
        "upd_err_invalid_exe": "Некорректный формат установщика (недействительный исполняемый файл Windows).",
        "upd_err_corrupt_zip": "Загруженный архив повреждён: {name}",
        "upd_err_zip_no_exe": "В архиве не найден файл WoWs-Mini-Relpay-Ru.exe.",
        "upd_err_extract_no_exe": "В распакованной папке обновления не найден WoWs-Mini-Relpay-Ru.exe.",
        "upd_err_win_only": "Быстрое обновление поддерживается только в Windows.",
        "upd_err_unsupported_mode": "Автообновление не поддерживается в текущем режиме: {mode}",
        # ---- Core Pipeline Errors ----
        "core_err_bad_replay_header": "Некорректный заголовок файла реплея: {path}",
        "core_err_bad_replay_magic": "Некорректная сигнатура реплея (ожидалось 12 32 34 11): {path}",
        "core_err_missing_meta_block": "В реплее отсутствует блок метаданных: {path}",
        "core_err_bad_meta_len": "Некорректная длина блока метаданных ({blen}): {path}",
        "core_err_block_header_trunc": "Обрезан заголовок блока реплея: {path}",
        "core_err_block_body_trunc": "Обрезано содержимое блока реплея (len={blen}): {path}",
        "core_err_missing_base_meta": "В реплее отсутствует базовый блок метаданных: {path}",
        "core_err_missing_stream_len": "Отсутствует заголовок длины зашифрованного потока: {path}",
        "core_err_game_dir_missing": "Папка клиента Мир кораблей не найдена: {path}",
        "core_err_bin_dir_missing": "Отсутствует папка bin — проверьте путь к клиенту: {path}",
        "core_err_no_valid_build": "В папке {path} не найдено ни одной сборки build",
        "core_err_idx_dir_missing": "Отсутствует папка индексов idx: {path}",
        "core_err_pkg_dir_missing": "Отсутствует папка res_packages: {path}",
        "core_err_bad_idx": "Неподдерживаемый или повреждённый файл .idx: {path}",
        "core_err_unknown_idx_ver": "Неизвестная версия .idx 0x{ver}: {path}",
        "core_err_vfs_missing": "Файл не найден в VFS клиента: {path}",
        "core_err_pkg_missing": "Отсутствует файл пакета ресурсов: {path}",
        "core_err_no_synced_data": "В {path} нет синхронизированных данных клиента — сначала выполните синхронизацию.",
        "core_err_empty_timeline": "Временная шкала реплея пуста, невозможно создать видео.",
        "core_err_render_cancelled": "Рендер видео отменён.",
        # ---- CLI ----
        "cli_desc": "Рендерер миникарты реплеев Мир кораблей (Lesta) в плоском стиле",
        "cli_help_data_dir": "Папка кэша данных по версиям (по умолчанию: {default})",
        "cli_help_sync": "Синхронизировать определения, карты и локализацию из клиента Мир кораблей",
        "cli_help_game_dir": "Корневая папка клиента Мир кораблей (по умолчанию: {default})",
        "cli_help_build": "Указать номер сборки bin/<build> (по умолчанию выбирается новейшая)",
        "cli_help_i18n_only": "Быстро обновить только локализацию кораблей/карт и шрифты",
        "cli_help_maps": "Извлечь только указанные карты (по умолчанию — все)",
        "cli_help_inspect": "Разобрать и проверить метаданные и статистику файла .korablireplay",
        "cli_help_replay": "Путь к файлу .korablireplay",
        "cli_help_render": "Отрендерить .korablireplay в видео H.264 MP4",
        "cli_help_output": "Путь к выходному файлу MP4",
        "cli_help_fps": "Частота кадров видео (по умолчанию 25fps, не влияет на скорость боя)",
        "cli_help_speed": "Множитель скорости (от 0.5 до 4.0; по умолчанию 1.0 = 20× скорость боя)",
        "cli_help_res": "Разрешение видео (720p / 1K / 2K / 4K, по умолчанию 1920x1080)",
        "cli_help_lang": "Язык интерфейса и видео (auto по системе, либо zh_CN / zh_TW / ru / en)",
        "cli_help_encoder": "Видеокодек (по умолчанию auto: GPU с откатом на x264)",
        "cli_help_keyframes": "Также сохранить ключевые кадры PNG в указанную папку",
        "cli_help_max_frames": "Отрендерить только первые N кадров (для быстрой проверки)",
        "cli_help_no_smoke": "Отключить отображение дымов",
        "cli_help_no_unspotted": "Отключить названия пропавших кораблей",
        "cli_help_no_spotted": "Отключить названия видимых кораблей",
        "cli_help_no_shells": "Отключить трассеры снарядов ГК",
        "cli_help_no_torpedoes": "Отключить отображение торпед",
        "cli_help_no_planes": "Отключить эскадрильи авиации",
        "cli_help_no_chat": "Отключить панель боевого чата",
        "cli_help_no_ribbons": "Отключить панель лент боя",
        "cli_help_no_consumables": "Отключить панель снаряжения игрока",
        "cli_help_no_damage_log": "Отключить панель детализации урона",
        "cli_help_versions": "Показать список синхронизированных версий клиента",
        "cli_help_gui": "Запустить графический интерфейс (автопоиск клиента и пакетный рендер)",
        "cli_err_resolution": "Поддерживаются только стандартные 16:9 разрешения (720p / 1K / 2K / 4K: {allowed}), получено: {val}",
        "cli_err_speed_num": "Множитель скорости должен быть числом ({min}~{max}), получено: {val}",
        "cli_err_speed_range": "Множитель скорости должен быть в диапазоне {min}x..{max}x, получено: {val}",
        "cli_sync_done": "[Синхронизация завершена] за {dt:.2f}с",
        "cli_sync_ver": "  Версия клиента   : {ver} (полная: {full}, build: {build})",
        "cli_sync_out": "  Папка данных     : {out}",
        "cli_sync_defs": "  Определения      : {n}",
        "cli_sync_ships": "  Кораблей         : {total} (локализация ZH: {zh})",
        "cli_sync_proj_cons": "  Снаряды/снаряж.  : {proj} / {cons}",
        "cli_sync_maps": "  Извлечено карт   : {n}",
        "cli_sync_fonts": "  Шрифты рендера   : {fonts}",
        "cli_sync_sys_font": "Системные шрифты",
        "cli_sync_i18n_sources": "  Источники i18n   : {n}",
        "cli_sync_source_item": "    - [{kind}] {path} -> {inner} ({count} зап.)",
        "cli_early_exit": "Реплей завершён (игрок вышел раньше окончания боя)",
        "cli_early_exit_post": "Реплей завершён (выход раньше окончания, итог боя: {post})",
        "cli_inspect_done": "[Разбор завершён] за {dt:.2f}с",
        "cli_inspect_ver": "  Версия реплея    : {ver} (данные v{short})",
        "cli_inspect_map": "  Карта боя        : {map} ({space})",
        "cli_inspect_mode": "  Режим/итог       : {btype} · {scenario} | {result}",
        "cli_inspect_player": "  Игрок            : {player} | Кадров: {frames}",
        "cli_inspect_ribbons": "  Ленты игрока     : всего {total} ({kinds} типов) | Слотов снаряж.: {slots}",
        "cli_inspect_dmg": "  Детализация урона: нанесено {dealt_ships} кор. ({dealt_total:,}) | получено {taken_ships} кор. ({taken_total:,})",
        "cli_inspect_diag": "  Диагностика      : {diag}",
        "cli_inspect_ships_hdr": "\n  Корабли в бою:",
        "cli_side_ally": "Союзн.",
        "cli_side_enemy": "Против.",
        "cli_self_tag": " [Вы]",
        "cli_render_done": "[Рендер завершён] разбор {parse_dt:.2f}с | рендер+кодирование {enc_dt:.2f}с | всего {total_dt:.2f}с",
        "cli_render_video": "  Видео            : {path} ({w}x{h}, {frames} кадр. @ {fps}fps, {mult:.2g}x / {eff:.0f}x скорость, {enc})",
        "cli_render_map": "  Карта/режим      : {map} · {btype} ({result})",
        "cli_render_keyframes": "  Ключевые кадры   : сохранено {n}",
        "cli_versions_empty": "Нет синхронизированных версий клиента. Выполните `korabli-minimap sync`.",
        "cli_versions_header": "Синхронизированные версии клиента Мир кораблей:",
    },
    "en": {
        # ---- Renderer HUD ----
        "hud_allies": "Allies",
        "hud_enemies": "Enemies",
        "hud_total_hp": "Total HP {hp}",
        "hud_hp_pct": "HP ({pct}%)",
        "hud_sunk": "Sunk",
        "hud_dmg_caused": "Damage",
        "hud_dmg_potential": "Potential",
        "hud_dmg_spotting": "Spotting",
        "hud_kills": "Destroyed",
        "hud_chat_title": "Battle Chat ({n})",
        "hud_chat_sub": "All / Team / Division Channels",
        "hud_chat_empty": "No battle chat messages yet",
        "hud_killfeed_title": "Kill Feed ({n})",
        "hud_killfeed_empty": "No ships destroyed yet",
        "hud_ribbons_title": "Battle Ribbons ({n})",
        "hud_ribbons_empty": "No ribbons earned yet",
        "hud_consumables_empty": "No consumables",
        "hud_dmglog_dealt": "Dealt",
        "hud_dmglog_taken": "Taken",
        "hud_dmglog_empty": "No damage yet",
        "hud_unknown_ship": "Unknown",
        "hud_final_score": "Final Score  {ally} : {enemy}",
        "hud_early_exit_score": "Battle In Progress · Score  {ally} : {enemy}",
        "hud_early_exit_with_result": "Exit Score  {ally} : {enemy} · Final: {outcome}",
        "result_victory": "VICTORY",
        "result_defeat": "DEFEAT",
        "result_draw": "DRAW",
        "result_ended": "BATTLE ENDED",
        "result_replay_ended": "REPLAY ENDED",
        # ---- GUI Tabs ----
        "tab_replays": "Replays",
        "tab_advanced": "Advanced",
        "tab_settings": "Settings",
        "tab_about": "About",
        # ---- GUI General ----
        "channel_live": "Live",
        "channel_pt": "Public Test",
        "channel_custom": "Custom",
        "source_game": "Game",
        "source_drop": "Dropped",
        "tag_drop": "Drop",
        "status_ready": "● v{ver} ready",
        "status_syncing": "◌ Syncing data...",
        "status_wait_sync": "◌ Pending v{ver}",
        "status_sync_fail": "● Sync failed",
        "no_client_found": "No Mir Korabley client found — click Browse",
        "label_game_dir": "Client",
        "btn_choose_dir": "Browse",
        "dlg_choose_game_dir": "Select Mir Korabley Live or Public Test folder",
        # ---- Tab 1 ----
        "search_placeholder": "Search ship, map, or date...",
        "btn_select_all": "All",
        "btn_unselect_all": "None",
        "btn_import_replays": "Import",
        "dlg_import_replays": "Import Mir Korabley Replays",
        "dlg_replay_filter": "Mir Korabley Replays (*.korablireplay)",
        "col_ship": "Ship",
        "col_map": "Map",
        "col_time": "Battle Time",
        "footer_replays": "{n} replays · Drop .korablireplay files anywhere in this window",
        "btn_refresh_list": "Refresh",
        "card_export": "Export",
        "label_resolution": "Resolution",
        "res_1k": "1920 × 1080  (1K)",
        "res_720p": "1280 × 720   (720p)",
        "res_2k": "2560 × 1440  (2K)",
        "res_4k": "3840 × 2160  (4K)",
        "label_fps": "Frame Rate (FPS)",
        "sel_hint_empty": "Select replays or drop files here",
        "sel_hint_count": "{n} replay(s) selected",
        "btn_start_render": "Render",
        "btn_start_render_n": "Render ({n})",
        "btn_stop_render": "Stop",
        "btn_open_output": "Open Output Folder",
        "tip_auto_folder": "Saves into a timestamped folder & opens it",
        "prog_preparing": "Preparing {n} replay(s)...",
        "prog_parsing": "Parsing replay...",
        "prog_rendering": "Rendering {pct}% ({done}/{total})",
        "prog_stopping": "Stopping...",
        "prog_stopped": "Stopped ({ok} completed)",
        "prog_done": "Done: {ok} rendered",
        "prog_done_fail": "Done: {ok} rendered, {fail} failed",
        "prog_first_sync": "Syncing client assets...",
        "prog_first_sync_sub": "Takes a few seconds on first run",
        "prog_ver_sync": "Syncing v{ver} client assets...",
        "prog_wait": "Please wait",
        "tooltip_item": "{ship} · {map}\nTime: {time}\nFile: {file}",
        # ---- Tab 2 ----
        "adv_layers_title": "Minimap & Overlay Layers",
        "btn_reset_defaults": "Reset",
        "chk_smoke": "Smoke screens",
        "chk_unspotted": "Last-known ship names",
        "chk_spotted": "Spotted ship names",
        "chk_mini_hp": "Minimap mini HP bars",
        "chk_chat": "Battle chat panel",
        "chk_shells": "Main battery tracers",
        "chk_torps": "Torpedoes",
        "chk_planes": "Aircraft squadrons",
        "chk_rings": "Radar / Hydro rings",
        "chk_dead": "Sunk ship markers",
        "chk_grid": "10×10 tactical grid",
        "chk_ribbons": "Show battle ribbons panel",
        "chk_consumables": "Show POV consumables bar",
        "chk_damage_log": "Show damage breakdown",
        "adv_extra_title": "Additional Export Options",
        "chk_keyframes": "Also export representative PNG keyframes",
        "label_banner_sec": "End banner:",
        "suffix_sec": " s",
        "adv_log_title": "Activity & Diagnostic Log",
        "btn_clear_log": "Clear",
        "log_placeholder": "Sync and render diagnostic logs appear here...",
        # ---- Tab 3 ----
        "set_appearance_title": "Appearance & Language",
        "label_language": "UI & Renderer Language:",
        "lang_system": "Follow System ({detected})",
        "label_theme": "Theme:",
        "theme_system": "Follow System",
        "theme_dark": "Dark",
        "theme_light": "Light",
        "set_playback_title": "Playback Speed",
        "label_speed": "Speed Multiplier:",
        "speed_pill_slow2": "0.5× (-2×)",
        "speed_pill_default": "1× (Default)",
        "set_client_title": "Client & Localization Data",
        "set_client_summary": "Detected clients: {live} Live, {pt} Public Test\nSelected folder: {cur}\nCached versions: {vers}",
        "not_selected": "None",
        "not_synced": "Not synced",
        "btn_rescan_clients": "Rescan Clients (incl. PT)",
        "btn_sync_i18n": "Sync Localization Only",
        "btn_sync_full": "Resync Client Assets",
        "set_files_title": "Files & Cache",
        "label_output_dir": "Output Folder:",
        "btn_change_dir": "Change",
        "btn_open_dir": "Open",
        "dlg_choose_output_dir": "Select Output Root Folder",
        "chk_auto_open": "Automatically open the timestamped folder when finished",
        "label_data_dir": "Cache Folder:",
        "btn_clear_cache": "Clear Version Cache",
        # ---- Tab 4 ----
        "about_desc": "Flat-style Minimap Replay Renderer for Mir Korabley (Lesta / RU)",
        "about_meta": "Version: {app_ver}  ·  Synced Client: {vers}  ·  Bundled FFmpeg",
        "btn_visit_github": "Open GitHub Repository",
        "btn_open_app_dir": "Open App Folder",
        "btn_check_update": "Check for Updates",
        "btn_pull_update": "Quick Update",
        "btn_cancel_update": "Cancel",
        "btn_open_release": "Release Page",
        "upd_checking": "Checking GitHub for updates...",
        "upd_latest": "You are up to date (v{ver})",
        "upd_available": "New version available: v{latest} (current v{cur})",
        "upd_downloading": "Downloading update: {done} / {total} ({pct}%)",
        "upd_downloading_unknown": "Downloading update: {done}",
        "upd_applying": "Download complete — applying update & restarting...",
        "upd_cancelled": "Update download cancelled",
        "upd_dev_hint": "Running from source — open the Release page or run git pull.",
        "upd_failed": "Update failed: {err}",
        "about_credit": "Inspired by WoWs-Builder-Team/minimap_renderer · Built specifically for Mir Korabley",
        # ---- Dialogs ----
        "msg_no_replays_title": "No Replays Found",
        "msg_no_replays_body": "Only .korablireplay files are supported.",
        "msg_no_client_title": "No Game Folder Selected",
        "msg_no_client_body": "Please select a Mir Korabley game folder first.",
        "msg_no_cache_title": "Cache Empty",
        "msg_no_cache_body": "No cached client versions found.",
        "msg_confirm_clear_title": "Clear Version Cache",
        "msg_confirm_clear_body": "Remove cached version folder:\n{path}\n\nIt will automatically resync on next use. Continue?",
        "msg_partial_fail_title": "Some Replays Failed ({n})",
        "msg_partial_fail_footer": "\n\nSee the log under the Advanced tab for details.",
        # ---- HUD / Catalog Fallbacks ----
        "chat_sender_system": "System",
        "chat_sender_player": "Player#{id}",
        "unknown_ship_id": "Ship #{id}",
        "unknown_time": "Unknown time",
        "unknown_map": "Unknown map",
        # ---- General & Updater Errors ----
        "err_unknown": "Unknown error",
        "err_download_failed": "Download failed",
        "upd_err_parse_tag": "Could not parse latest version from GitHub releases page: {url}",
        "upd_err_api_format": "Unexpected GitHub API response format.",
        "upd_err_http": "GitHub returned HTTP {code}: {reason}",
        "upd_err_connect": "Failed to connect to GitHub: {err}",
        "upd_err_cancelled": "Update download cancelled.",
        "upd_err_empty_download": "Downloaded file is empty; please try again later.",
        "upd_err_missing_file": "Update file is missing or empty: {path}",
        "upd_err_invalid_exe": "Invalid installer format (not a valid Windows executable).",
        "upd_err_corrupt_zip": "Downloaded archive is corrupted: {name}",
        "upd_err_zip_no_exe": "WoWs-Mini-Relpay-Ru.exe was not found in the archive.",
        "upd_err_extract_no_exe": "WoWs-Mini-Relpay-Ru.exe was not found in the extracted update folder.",
        "upd_err_win_only": "Quick update is only supported on Windows.",
        "upd_err_unsupported_mode": "Automatic update is not supported in the current mode: {mode}",
        # ---- Core Pipeline Errors ----
        "core_err_bad_replay_header": "Invalid Mir Korabley replay header: {path}",
        "core_err_bad_replay_magic": "Invalid Mir Korabley replay signature (expected 12 32 34 11): {path}",
        "core_err_missing_meta_block": "Replay is missing metadata block: {path}",
        "core_err_bad_meta_len": "Invalid replay metadata block length ({blen}): {path}",
        "core_err_block_header_trunc": "Truncated replay block header: {path}",
        "core_err_block_body_trunc": "Truncated replay block payload (len={blen}): {path}",
        "core_err_missing_base_meta": "Replay is missing base metadata block: {path}",
        "core_err_missing_stream_len": "Replay is missing encrypted stream length header: {path}",
        "core_err_game_dir_missing": "Mir Korabley game directory not found: {path}",
        "core_err_bin_dir_missing": "Missing bin directory; verify Mir Korabley game folder: {path}",
        "core_err_no_valid_build": "No valid build subdirectory found under {path}",
        "core_err_idx_dir_missing": "Missing idx index directory: {path}",
        "core_err_pkg_dir_missing": "Missing res_packages directory: {path}",
        "core_err_bad_idx": "Unsupported or corrupted .idx file: {path}",
        "core_err_unknown_idx_ver": "Unknown .idx format version 0x{ver}: {path}",
        "core_err_vfs_missing": "File not found in client VFS: {path}",
        "core_err_pkg_missing": "Missing resource package file: {path}",
        "core_err_no_synced_data": "No synced client data found in {path}; please sync the game client first.",
        "core_err_empty_timeline": "Replay timeline is empty; cannot render video.",
        "core_err_render_cancelled": "Video rendering cancelled.",
        # ---- CLI ----
        "cli_desc": "Flat-style Minimap Replay Renderer for Mir Korabley (Lesta / RU)",
        "cli_help_data_dir": "Versioned data cache directory (default: {default})",
        "cli_help_sync": "Sync entity defs, maps, and localization from Mir Korabley client",
        "cli_help_game_dir": "Mir Korabley game root directory (default: {default})",
        "cli_help_build": "Target bin/<build> folder number (auto-detects latest by default)",
        "cli_help_i18n_only": "Quickly sync ship/map localization and fonts only",
        "cli_help_maps": "Extract only specific map names (default: all battle maps)",
        "cli_help_inspect": "Parse and inspect .korablireplay metadata, names, and diagnostics",
        "cli_help_replay": "Path to .korablireplay file",
        "cli_help_render": "Render .korablireplay into a flat-style H.264 MP4 minimap video",
        "cli_help_output": "Output MP4 file path",
        "cli_help_fps": "Output frame rate (default 25fps; decoupled from playback speed)",
        "cli_help_speed": "Playback speed multiplier (0.5x to 4.0x; default 1.0 = 20x battle speed)",
        "cli_help_res": "Output resolution (720p / 1K / 2K / 4K only; default 1920x1080)",
        "cli_help_lang": "UI and render language (auto = system, or zh_CN / zh_TW / ru / en)",
        "cli_help_encoder": "Video encoder (default auto: GPU hardware with x264 fallback)",
        "cli_help_keyframes": "Also export representative PNG keyframes to this folder",
        "cli_help_max_frames": "Render only the first N frames (for quick debugging)",
        "cli_help_no_smoke": "Disable smoke screen rendering",
        "cli_help_no_unspotted": "Disable last-known unspotted ship names",
        "cli_help_no_spotted": "Disable spotted ship names",
        "cli_help_no_shells": "Disable main battery shell tracers",
        "cli_help_no_torpedoes": "Disable torpedo tracks",
        "cli_help_no_planes": "Disable aircraft squadrons",
        "cli_help_no_chat": "Disable bottom battle chat panel",
        "cli_help_no_ribbons": "Disable battle ribbons panel",
        "cli_help_no_consumables": "Disable POV consumables bar",
        "cli_help_no_damage_log": "Disable damage breakdown panel",
        "cli_help_versions": "List synced Mir Korabley client versions",
        "cli_help_gui": "Launch desktop GUI (auto-detects Live/PT clients & drag-drop batch render)",
        "cli_err_resolution": "Only standard 16:9 resolutions are supported (720p / 1K / 2K / 4K: {allowed}), got: {val}",
        "cli_err_speed_num": "Playback speed must be a number ({min}~{max}), got: {val}",
        "cli_err_speed_range": "Playback speed must be between {min}x and {max}x, got: {val}",
        "cli_sync_done": "[Sync Complete] Elapsed {dt:.2f}s",
        "cli_sync_ver": "  Client Version   : {ver} (full: {full}, build: {build})",
        "cli_sync_out": "  Output Dir       : {out}",
        "cli_sync_defs": "  Entity Defs      : {n}",
        "cli_sync_ships": "  Total Ships      : {total} (ZH hits: {zh})",
        "cli_sync_proj_cons": "  Proj / Abilities : {proj} / {cons}",
        "cli_sync_maps": "  Extracted Maps   : {n}",
        "cli_sync_fonts": "  Render Fonts     : {fonts}",
        "cli_sync_sys_font": "System fonts",
        "cli_sync_i18n_sources": "  i18n Sources     : {n}",
        "cli_sync_source_item": "    - [{kind}] {path} -> {inner} ({count} entries)",
        "cli_early_exit": "Replay Ended (POV player exited before battle end)",
        "cli_early_exit_post": "Replay Ended (POV exited early; final outcome: {post})",
        "cli_inspect_done": "[Inspect Complete] Elapsed {dt:.2f}s",
        "cli_inspect_ver": "  Replay Version   : {ver} (local defs v{short})",
        "cli_inspect_map": "  Battle Map       : {map} ({space})",
        "cli_inspect_mode": "  Mode / Result    : {btype} · {scenario} | {result}",
        "cli_inspect_player": "  POV Player       : {player} | Frames: {frames}",
        "cli_inspect_ribbons": "  POV Ribbons      : {total} total ({kinds} types) | Consumable slots: {slots}",
        "cli_inspect_dmg": "  Damage Breakdown : Dealt {dealt_ships} ship(s) ({dealt_total:,}) | Taken {taken_ships} ship(s) ({taken_total:,})",
        "cli_inspect_diag": "  Diagnostics      : {diag}",
        "cli_inspect_ships_hdr": "\n  Battle Ships:",
        "cli_side_ally": "Ally",
        "cli_side_enemy": "Enemy",
        "cli_self_tag": " [You]",
        "cli_render_done": "[Render Complete] Parse {parse_dt:.2f}s | Render+Encode {enc_dt:.2f}s | Total {total_dt:.2f}s",
        "cli_render_video": "  Output Video     : {path} ({w}x{h}, {frames} frames @ {fps}fps, {mult:.2g}x / {eff:.0f}x speed, {enc})",
        "cli_render_map": "  Map / Mode       : {map} · {btype} ({result})",
        "cli_render_keyframes": "  Keyframes        : exported {n} image(s)",
        "cli_versions_empty": "No synced Mir Korabley client versions found. Run `korabli-minimap sync` first.",
        "cli_versions_header": "Synced Mir Korabley client versions:",
    },
}


_CORE_ERROR_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^无效的俄服回放文件头（预期 12 32 34 11）:\s*(.+)$"), "core_err_bad_replay_magic"),
    (re.compile(r"^无效的俄服回放文件头:\s*(.+)$"), "core_err_bad_replay_header"),
    (re.compile(r"^回放缺少元数据块:\s*(.+)$"), "core_err_missing_meta_block"),
    (re.compile(r"^回放元数据块长度异常 \((?P<blen>[^)]+)\):\s*(?P<path>.+)$"), "core_err_bad_meta_len"),
    (re.compile(r"^回放块头截断:\s*(.+)$"), "core_err_block_header_trunc"),
    (re.compile(r"^回放块内容截断 \(len=(?P<blen>[^)]+)\):\s*(?P<path>.+)$"), "core_err_block_body_trunc"),
    (re.compile(r"^回放中缺少基础元数据块:\s*(.+)$"), "core_err_missing_base_meta"),
    (re.compile(r"^回放缺少加密流长度头:\s*(.+)$"), "core_err_missing_stream_len"),
    (re.compile(r"^未找到俄服游戏目录:\s*(.+)$"), "core_err_game_dir_missing"),
    (re.compile(r"^缺少 bin 目录，确认是否为俄服游戏目录:\s*(.+)$"), "core_err_bin_dir_missing"),
    (re.compile(r"^在 (?P<path>.+) 下未找到任何有效 build 子目录$"), "core_err_no_valid_build"),
    (re.compile(r"^缺少 idx 索引目录:\s*(.+)$"), "core_err_idx_dir_missing"),
    (re.compile(r"^缺少 res_packages 目录:\s*(.+)$"), "core_err_pkg_dir_missing"),
    (re.compile(r"^不支持或损坏的 \.idx 文件:\s*(.+)$"), "core_err_bad_idx"),
    (re.compile(r"^未知的 \.idx 版本号 0x(?P<ver>[0-9a-fA-F]+):\s*(?P<path>.+)$"), "core_err_unknown_idx_ver"),
    (re.compile(r"^VFS 中未找到文件:\s*(.+)$"), "core_err_vfs_missing"),
    (re.compile(r"^缺少资源包文件:\s*(.+)$"), "core_err_pkg_missing"),
    (re.compile(r"^在 (?P<path>.+) 中未找到任何已同步的俄服客户端数据.*$"), "core_err_no_synced_data"),
    (re.compile(r"^回放时间轴为空，无法渲染视频。$"), "core_err_empty_timeline"),
    (re.compile(r"^渲染任务已取消。$"), "core_err_render_cancelled"),
)


def localize_error_message(exc_or_msg: BaseException | str, lang: str) -> str:
    """将底层管线抛出的已知中文异常文案按目标界面语言本地化，未知错误原样透传。"""
    msg = str(exc_or_msg).strip()
    if not msg:
        return tr(lang, "err_unknown")
    code = normalize_lang(lang)
    for pat, key in _CORE_ERROR_PATTERNS:
        m = pat.match(msg)
        if m:
            gd = m.groupdict()
            if gd:
                return tr(code, key, **gd)
            if m.groups():
                return tr(code, key, path=m.group(1))
            return tr(code, key)
    return msg


def tr(lang: str, key: str, **kwargs: Any) -> str:
    """按语言代码获取本地化字符串并支持安全格式化占位符。"""
    code = normalize_lang(lang)
    table = STRINGS.get(code) or STRINGS[DEFAULT_LANG]
    template = table.get(key) or STRINGS[DEFAULT_LANG].get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template
