"""俄服《战舰世界》小地图回放渲染工具多语言命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from .config import (
    ALLOWED_RESOLUTIONS,
    DEFAULT_DATA_DIR,
    DEFAULT_FPS,
    DEFAULT_GAME_DIR,
    DEFAULT_SPEED_MULTIPLIER,
    MAX_SPEED_MULTIPLIER,
    MIN_SPEED_MULTIPLIER,
    RenderConfig,
)
from .extractor import list_synced_versions, sync_client_data
from .i18n import (
    detect_system_language,
    normalize_lang,
    tr,
    translate_result_banner,
)
from .parser import parse_replay
from .renderer import render_timeline_to_video


def _detect_cli_lang(argv: list[str] | None = None) -> str:
    """提前扫描命令行参数中的 --lang，决定帮助文本与终端输出语言（默认跟随系统）。"""
    tokens = sys.argv[1:] if argv is None else list(argv)
    found: str | None = None
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--lang" and i + 1 < len(tokens):
            found = tokens[i + 1]
            i += 2
            continue
        if tok.startswith("--lang="):
            found = tok.split("=", 1)[1]
        i += 1
    if found:
        cleaned = found.strip()
        if cleaned and cleaned.lower() not in ("auto", "system"):
            return normalize_lang(cleaned)
    return detect_system_language()


def _resolve_cmd_lang(args: argparse.Namespace) -> str:
    raw = getattr(args, "lang", None)
    if raw and str(raw).strip().lower() not in ("auto", "system"):
        return normalize_lang(str(raw))
    preset = getattr(args, "_cli_lang", None)
    if preset:
        return normalize_lang(str(preset))
    return detect_system_language()


def _cmd_sync(args: argparse.Namespace) -> int:
    cli_lang = _resolve_cmd_lang(args)
    t0 = time.perf_counter()
    res = sync_client_data(
        game_dir=args.game_dir,
        data_dir=args.data_dir,
        preferred_build=args.build,
        i18n_only=args.i18n_only,
        map_names=args.maps,
    )
    dt = time.perf_counter() - t0
    fonts_txt = ", ".join(res.font_files) if res.font_files else tr(cli_lang, "cli_sync_sys_font")
    print(tr(cli_lang, "cli_sync_done", dt=dt))
    print(tr(cli_lang, "cli_sync_ver", ver=res.version, full=res.full_version, build=res.build))
    print(tr(cli_lang, "cli_sync_out", out=res.output_dir))
    print(tr(cli_lang, "cli_sync_defs", n=res.entity_def_count))
    print(tr(cli_lang, "cli_sync_ships", total=res.ship_count, zh=res.ship_zh_hit_count))
    print(tr(cli_lang, "cli_sync_proj_cons", proj=res.projectile_count, cons=res.consumable_count))
    print(tr(cli_lang, "cli_sync_maps", n=res.map_count))
    print(tr(cli_lang, "cli_sync_fonts", fonts=fonts_txt))
    print(tr(cli_lang, "cli_sync_i18n_sources", n=len(res.i18n_sources)))
    for src in res.i18n_sources:
        print(
            tr(
                cli_lang,
                "cli_sync_source_item",
                kind=src["kind"],
                path=src["path"],
                inner=src["inner_path"],
                count=src["key_count"],
            )
        )
    return 0


def _format_cli_result(tl: Any, lang: str = "zh_CN") -> str:
    if getattr(tl, "battle_ended", True):
        return translate_result_banner(str(tl.result_zh), lang)
    post_res = getattr(tl, "post_battle_result_zh", None)
    if post_res:
        return tr(lang, "cli_early_exit_post", post=translate_result_banner(str(post_res), lang))
    return tr(lang, "cli_early_exit")


def _summarize_damage_entries(entries: Any) -> tuple[int, int]:
    """安全汇总交火伤害明细条目，返回 (涉及舰船数, 合计伤害)。"""
    if not entries:
        return (0, 0)
    items = entries.values() if isinstance(entries, dict) else entries
    count = 0
    total = 0
    for entry in items:
        count += 1
        if isinstance(entry, (int, float)):
            total += int(round(entry))
            continue
        dmg_val = None
        for attr in ("damage", "total_damage", "dmg", "amount", "value"):
            val = getattr(entry, attr, None)
            if isinstance(val, (int, float)):
                dmg_val = val
                break
        if dmg_val is None and isinstance(entry, dict):
            for key in ("damage", "total_damage", "dmg", "amount", "value"):
                val = entry.get(key)
                if isinstance(val, (int, float)):
                    dmg_val = val
                    break
        if dmg_val is None and isinstance(entry, (tuple, list)) and len(entry) >= 2 and isinstance(entry[1], (int, float)):
            dmg_val = entry[1]
        if dmg_val is not None:
            total += int(round(dmg_val))
    return (count, total)


def _cmd_inspect(args: argparse.Namespace) -> int:
    cli_lang = _resolve_cmd_lang(args)
    t0 = time.perf_counter()
    tl, store = parse_replay(args.replay, data_dir=args.data_dir)
    dt = time.perf_counter() - t0
    map_name = store.get_map_name(tl.map_space, lang=cli_lang) if store is not None else tl.map_zh_name
    btype_name = store.get_battle_type_name(tl.battle_type, lang=cli_lang) if store is not None else tl.battle_type_zh
    scenario_name = store.get_scenario_name(tl.scenario, lang=cli_lang) if store is not None else tl.scenario_zh

    print(tr(cli_lang, "cli_inspect_done", dt=dt))
    print(tr(cli_lang, "cli_inspect_ver", ver=tl.client_version, short=tl.short_version))
    print(tr(cli_lang, "cli_inspect_map", map=map_name, space=tl.map_space))
    print(
        tr(
            cli_lang,
            "cli_inspect_mode",
            btype=btype_name,
            scenario=scenario_name,
            result=_format_cli_result(tl, cli_lang),
        )
    )
    print(tr(cli_lang, "cli_inspect_player", player=tl.player_name, frames=len(tl.frames)))
    if tl.frames:
        last_frame = tl.frames[-1]
        ribbon_total = sum(r.count for r in last_frame.self_ribbons)
        ribbon_kinds = len(last_frame.self_ribbons)
        cons_slots = max((len(f.self_consumables) for f in tl.frames), default=0)
        print(tr(cli_lang, "cli_inspect_ribbons", total=ribbon_total, kinds=ribbon_kinds, slots=cons_slots))
        dmg_dealt = getattr(last_frame, "self_damage_dealt", ())
        dmg_taken = getattr(last_frame, "self_damage_taken", ())
        if dmg_dealt or dmg_taken:
            dealt_ships, dealt_total = _summarize_damage_entries(dmg_dealt)
            taken_ships, taken_total = _summarize_damage_entries(dmg_taken)
            print(
                tr(
                    cli_lang,
                    "cli_inspect_dmg",
                    dealt_ships=dealt_ships,
                    dealt_total=dealt_total,
                    taken_ships=taken_ships,
                    taken_total=taken_total,
                )
            )
    print(tr(cli_lang, "cli_inspect_diag", diag=json.dumps(tl.diagnostics, ensure_ascii=False)))
    print(tr(cli_lang, "cli_inspect_ships_hdr"))
    side_ally = tr(cli_lang, "cli_side_ally")
    side_enemy = tr(cli_lang, "cli_side_enemy")
    self_tag = tr(cli_lang, "cli_self_tag")
    for m in sorted(tl.ships_meta.values(), key=lambda x: (x.team_id, -x.level, x.species)):
        side = side_ally if m.team_id == tl.ally_team_id else side_enemy
        tag = self_tag if m.vehicle_id == tl.player_vehicle_id else ""
        if store is not None:
            ship_disp = store.get_ship_name_from_dict(
                {"zh_name": m.zh_name, "ru_name": m.ru_name, "internal_name": m.internal_name},
                lang=cli_lang,
                fallback=m.zh_name,
            )
        else:
            ship_disp = m.zh_name
        print(f"    [{side}] Lv{m.level:2d} {m.species:10s} {ship_disp:14s} ({m.player_name}){tag}")
    return 0


_RESOLUTION_ALIASES: dict[str, tuple[int, int]] = {
    "720p": (1280, 720),
    "1280x720": (1280, 720),
    "1k": (1920, 1080),
    "1080p": (1920, 1080),
    "1920x1080": (1920, 1080),
    "2k": (2560, 1440),
    "1440p": (2560, 1440),
    "2560x1440": (2560, 1440),
    "4k": (3840, 2160),
    "2160p": (3840, 2160),
    "3840x2160": (3840, 2160),
}


def _parse_resolution(res_str: str, lang: str | None = None) -> tuple[int, int]:
    key = res_str.strip().lower().replace("×", "x").replace(" ", "")
    if key in _RESOLUTION_ALIASES:
        return _RESOLUTION_ALIASES[key]
    cli_lang = normalize_lang(lang) if lang else detect_system_language()
    allowed_txt = " / ".join(f"{w}x{h}" for _k, w, h in ALLOWED_RESOLUTIONS)
    raise argparse.ArgumentTypeError(
        tr(cli_lang, "cli_err_resolution", allowed=allowed_txt, val=res_str)
    )


def _parse_speed(speed_str: str, lang: str | None = None) -> float:
    cli_lang = normalize_lang(lang) if lang else detect_system_language()
    try:
        val = float(speed_str)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            tr(cli_lang, "cli_err_speed_num", min=MIN_SPEED_MULTIPLIER, max=MAX_SPEED_MULTIPLIER, val=speed_str)
        ) from exc
    if val < MIN_SPEED_MULTIPLIER or val > MAX_SPEED_MULTIPLIER:
        raise argparse.ArgumentTypeError(
            tr(cli_lang, "cli_err_speed_range", min=MIN_SPEED_MULTIPLIER, max=MAX_SPEED_MULTIPLIER, val=val)
        )
    return round(val, 2)


def _cmd_render(args: argparse.Namespace) -> int:
    cli_lang = (
        normalize_lang(args.lang)
        if (args.lang and str(args.lang).strip().lower() not in ("auto", "system"))
        else detect_system_language()
    )
    t0 = time.perf_counter()
    out_w, out_h = _parse_resolution(args.resolution, lang=cli_lang)
    out_mp4 = Path(args.output) if args.output else Path("output") / (Path(args.replay).stem + ".mp4")
    cfg = RenderConfig(
        fps=args.fps,
        speed_multiplier=args.speed,
        output_width=out_w,
        output_height=out_h,
        language=args.lang,
        encoder=args.encoder,
        show_smoke=not args.no_smoke,
        show_unspotted_names=not args.no_unspotted_names,
        show_spotted_names=not args.no_spotted_names,
        show_shells=not args.no_shells,
        show_torpedoes=not args.no_torpedoes,
        show_planes=not args.no_planes,
        show_chat=not args.no_chat,
        show_ribbons=not args.no_ribbons,
        show_consumables=not args.no_consumables,
        show_damage_log=not args.no_damage_log,
    )
    tl, store = parse_replay(
        args.replay,
        data_dir=args.data_dir,
        seconds_per_frame=cfg.resolved_seconds_per_frame(),
    )
    t1 = time.perf_counter()
    res = render_timeline_to_video(
        timeline=tl,
        store=store,
        output_mp4=out_mp4,
        config=cfg,
        keyframes_dir=args.keyframes_dir,
        max_frames=args.max_frames,
    )
    t2 = time.perf_counter()
    map_name = store.get_map_name(tl.map_space, lang=cli_lang) if store is not None else tl.map_zh_name
    btype_name = store.get_battle_type_name(tl.battle_type, lang=cli_lang) if store is not None else tl.battle_type_zh
    print(tr(cli_lang, "cli_render_done", parse_dt=t1 - t0, enc_dt=t2 - t1, total_dt=t2 - t0))
    print(
        tr(
            cli_lang,
            "cli_render_video",
            path=res.video_path,
            w=res.width,
            h=res.height,
            frames=res.total_frames,
            fps=res.fps,
            mult=cfg.resolved_speed_multiplier(),
            eff=cfg.effective_battle_speed(),
            enc=res.encoder_used,
        )
    )
    print(
        tr(
            cli_lang,
            "cli_render_map",
            map=map_name,
            btype=btype_name,
            result=_format_cli_result(tl, cli_lang),
        )
    )
    if res.keyframe_paths:
        print(tr(cli_lang, "cli_render_keyframes", n=len(res.keyframe_paths)))
        for p in res.keyframe_paths:
            print(f"    - {p}")
    return 0


def _cmd_versions(args: argparse.Namespace) -> int:
    cli_lang = _resolve_cmd_lang(args)
    vers = list_synced_versions(args.data_dir)
    if not vers:
        print(tr(cli_lang, "cli_versions_empty"))
        return 0
    print(tr(cli_lang, "cli_versions_header"))
    for v in vers:
        print(f"  - {v}")
    return 0


def _cmd_gui(args: argparse.Namespace) -> int:
    from .gui import launch_gui

    raw_lang = getattr(args, "lang", "auto")
    lang_override = (
        None
        if (not raw_lang or str(raw_lang).strip().lower() in ("auto", "system"))
        else normalize_lang(str(raw_lang))
    )
    return launch_gui(data_dir=args.data_dir, lang=lang_override)


def build_parser(lang: str | None = None) -> argparse.ArgumentParser:
    cli_lang = normalize_lang(lang) if lang else detect_system_language()
    lang_choices = ["auto", "zh_CN", "zh_TW", "ru", "en"]

    parser = argparse.ArgumentParser(
        prog="korabli-minimap",
        description=tr(cli_lang, "cli_desc"),
    )
    parser.set_defaults(_cli_lang=cli_lang)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=tr(cli_lang, "cli_help_data_dir", default=DEFAULT_DATA_DIR),
    )
    parser.add_argument(
        "--lang",
        type=str,
        default="auto",
        choices=lang_choices,
        help=tr(cli_lang, "cli_help_lang"),
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # sync
    p_sync = sub.add_parser("sync", help=tr(cli_lang, "cli_help_sync"))
    p_sync.add_argument(
        "--game-dir",
        type=Path,
        default=DEFAULT_GAME_DIR,
        help=tr(cli_lang, "cli_help_game_dir", default=DEFAULT_GAME_DIR),
    )
    p_sync.add_argument("--build", type=str, default=None, help=tr(cli_lang, "cli_help_build"))
    p_sync.add_argument("--i18n-only", action="store_true", help=tr(cli_lang, "cli_help_i18n_only"))
    p_sync.add_argument("--maps", nargs="*", default=None, help=tr(cli_lang, "cli_help_maps"))
    p_sync.add_argument(
        "--lang",
        type=str,
        default=argparse.SUPPRESS,
        choices=lang_choices,
        help=tr(cli_lang, "cli_help_lang"),
    )
    p_sync.set_defaults(func=_cmd_sync)

    # inspect
    p_ins = sub.add_parser("inspect", help=tr(cli_lang, "cli_help_inspect"))
    p_ins.add_argument("replay", type=Path, help=tr(cli_lang, "cli_help_replay"))
    p_ins.add_argument(
        "--lang",
        type=str,
        default=argparse.SUPPRESS,
        choices=lang_choices,
        help=tr(cli_lang, "cli_help_lang"),
    )
    p_ins.set_defaults(func=_cmd_inspect)

    # render
    p_ren = sub.add_parser("render", help=tr(cli_lang, "cli_help_render"))
    p_ren.add_argument("replay", type=Path, help=tr(cli_lang, "cli_help_replay"))
    p_ren.add_argument("-o", "--output", type=Path, default=None, help=tr(cli_lang, "cli_help_output"))
    p_ren.add_argument("--fps", type=int, default=DEFAULT_FPS, help=tr(cli_lang, "cli_help_fps"))
    p_ren.add_argument(
        "--speed",
        type=lambda s: _parse_speed(s, lang=cli_lang),
        default=DEFAULT_SPEED_MULTIPLIER,
        help=tr(cli_lang, "cli_help_speed"),
    )
    p_ren.add_argument("--resolution", type=str, default="1920x1080", help=tr(cli_lang, "cli_help_res"))
    p_ren.add_argument(
        "--lang",
        type=str,
        default=argparse.SUPPRESS,
        choices=lang_choices,
        help=tr(cli_lang, "cli_help_lang"),
    )
    p_ren.add_argument(
        "--encoder",
        type=str,
        default="auto",
        choices=["auto", "nvenc", "amf", "qsv", "x264"],
        help=tr(cli_lang, "cli_help_encoder"),
    )
    p_ren.add_argument("--keyframes-dir", type=Path, default=None, help=tr(cli_lang, "cli_help_keyframes"))
    p_ren.add_argument("--max-frames", type=int, default=None, help=tr(cli_lang, "cli_help_max_frames"))
    p_ren.add_argument("--no-smoke", action="store_true", help=tr(cli_lang, "cli_help_no_smoke"))
    p_ren.add_argument("--no-unspotted-names", action="store_true", help=tr(cli_lang, "cli_help_no_unspotted"))
    p_ren.add_argument("--no-spotted-names", action="store_true", help=tr(cli_lang, "cli_help_no_spotted"))
    p_ren.add_argument("--no-shells", action="store_true", help=tr(cli_lang, "cli_help_no_shells"))
    p_ren.add_argument("--no-torpedoes", action="store_true", help=tr(cli_lang, "cli_help_no_torpedoes"))
    p_ren.add_argument("--no-planes", action="store_true", help=tr(cli_lang, "cli_help_no_planes"))
    p_ren.add_argument("--no-chat", action="store_true", help=tr(cli_lang, "cli_help_no_chat"))
    p_ren.add_argument("--no-ribbons", action="store_true", help=tr(cli_lang, "cli_help_no_ribbons"))
    p_ren.add_argument("--no-consumables", action="store_true", help=tr(cli_lang, "cli_help_no_consumables"))
    p_ren.add_argument("--no-damage-log", action="store_true", help=tr(cli_lang, "cli_help_no_damage_log"))
    p_ren.set_defaults(func=_cmd_render)

    # versions
    p_ver = sub.add_parser("versions", help=tr(cli_lang, "cli_help_versions"))
    p_ver.add_argument(
        "--lang",
        type=str,
        default=argparse.SUPPRESS,
        choices=lang_choices,
        help=tr(cli_lang, "cli_help_lang"),
    )
    p_ver.set_defaults(func=_cmd_versions)

    # gui
    p_gui = sub.add_parser("gui", help=tr(cli_lang, "cli_help_gui"))
    p_gui.add_argument(
        "--lang",
        type=str,
        default=argparse.SUPPRESS,
        choices=lang_choices,
        help=tr(cli_lang, "cli_help_lang"),
    )
    p_gui.set_defaults(func=_cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    cli_lang = _detect_cli_lang(argv)
    parser = build_parser(lang=cli_lang)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
