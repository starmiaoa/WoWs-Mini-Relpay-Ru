"""全项目四语 I18N 完备性回归测试（词库、字体兜底、本地化抽取、GUI/Qt 翻译、更新器、CLI 与安装包 ISL）。"""

from __future__ import annotations

import argparse
from pathlib import Path
from unittest import mock

import pytest
from PIL import ImageFont

from korabli_minimap.cli import _parse_resolution, _parse_speed, build_parser
from korabli_minimap.extractor.localization import LocalizationBundle, extract_game_localization_dict
from korabli_minimap.extractor.store import VersionDataStore
from korabli_minimap.i18n import (
    DEATH_REASON_I18N,
    STRINGS,
    SUPPORTED_LANGUAGES,
    format_unknown_ship,
    localize_error_message,
    tr,
    translate_chat_sender,
    translate_death_reason,
)
from korabli_minimap.renderer.fonts import FontManager
from korabli_minimap.replay_catalog import parse_replay_item
from korabli_minimap.updater import validate_downloaded_package


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_i18n_four_language_key_parity() -> None:
    base_keys = set(STRINGS["zh_CN"].keys())
    assert len(base_keys) >= 250
    for code, _label in SUPPORTED_LANGUAGES:
        lang_dict = STRINGS[code]
        assert set(lang_dict.keys()) == base_keys
        for k, v in lang_dict.items():
            assert isinstance(v, str) and v.strip(), f"Empty i18n value for {code}.{k}"


def test_font_manager_cyrillic_latin_fallback_without_cjk_fonts(monkeypatch: pytest.MonkeyPatch) -> None:
    """在俄/英 Windows 缺失中文字体时，应安全回退至 Segoe UI / Arial 矢量字体而非 10px 点阵默认字体。"""
    import korabli_minimap.renderer.fonts as fonts_mod

    cjk_names = {"msyh.ttc", "msyhbd.ttc", "notosanssc-vf.ttf", "deng.ttf", "dengb.ttf", "simhei.ttf"}
    orig_is_file = Path.is_file

    def _fake_is_file(self: Path) -> bool:
        if self.name.lower() in cjk_names:
            return False
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", _fake_is_file)
    fm = FontManager(version_fonts_dir=None, language="ru")
    assert fm.regular_path is not None
    assert fm.regular_path.name.lower() in ("segoeui.ttf", "arial.ttf", "tahoma.ttf", "dejavusans.ttf")
    fnt = fm.get(16, bold=True)
    assert isinstance(fnt, ImageFont.FreeTypeFont)
    assert fnt.getbbox("Мир кораблей · Сонный Бохайвань") is not None
    assert fonts_mod.SYSTEM_REGULAR_CANDIDATES


def test_localization_extracts_ru_modes_scenarios_and_store_never_leaks_cjk(tmp_path: Path) -> None:
    bundle = LocalizationBundle(
        zh_catalog={
            "IDS_SPACES/47_SLEEPING_GIANT": "沉睡的渤海湾",
            "IDS_GAMEMODE_DOMINATION_TITLE": "制海权",
            "IDS_SCENARIO_ASYMMETRIC_CUSTOM": "非对称测试",
            "IDS_ASYMMETRICBATTLE": "非对称战斗",
        },
        ru_catalog={
            "IDS_SPACES/47_SLEEPING_GIANT": "Сонный Бохайвань",
            "IDS_GAMEMODE_DOMINATION_TITLE": "Превосходство",
            "IDS_SCENARIO_ASYMMETRIC_CUSTOM": "Асимметричный сценарий",
            "IDS_ASYMMETRICBATTLE": "Асимметричный бой",
        },
    )
    loc = extract_game_localization_dict(bundle)
    assert loc["modes_ru"]["DOMINATION"] == "Превосходство"
    assert loc["scenarios_ru"]["ASYMMETRIC_CUSTOM"] == "Асимметричный сценарий"
    assert loc["battle_types_ru"]["AsymmetricBattle"] == "Асимметричный бой"

    store = VersionDataStore(
        version="26.12.0",
        root_dir=tmp_path,
        manifest={"version": "26.12.0"},
        ships={},
        projectiles={},
        consumables={},
        localization=loc,
    )
    assert store.get_battle_type_name("AsymmetricBattle", lang="ru") == "Асимметричный бой"
    assert store.get_battle_type_name("AsymmetricBattle", lang="en") == "Asymmetric Battle"
    assert store.get_scenario_name("asymmetric_custom", lang="ru") == "Асимметричный сценарий"
    assert store.get_ship_name(999999, lang="ru") == "Корабль #999999"
    assert store.get_ship_name(999999, lang="en") == "Ship #999999"
    assert store.get_ship_name(999999, lang="zh_TW") == "未知戰艦#999999"


def test_hud_fallbacks_and_error_localization() -> None:
    for dtype in DEATH_REASON_I18N:
        assert translate_death_reason(dtype, "ru")
        assert translate_death_reason(dtype, "en")
        assert translate_death_reason(dtype, "zh_TW")

    assert translate_chat_sender("系统", "ru", sender_vehicle_id=None) == "Система"
    assert translate_chat_sender("系统", "en", sender_vehicle_id=None) == "System"
    assert translate_chat_sender("玩家#77", "ru", sender_vehicle_id=None) == "Игрок#77"
    assert translate_chat_sender("玩家#77", "en", sender_vehicle_id=None) == "Player#77"
    # 正常玩家昵称不被改写
    assert translate_chat_sender("系统", "en", sender_vehicle_id=12345) == "系统"
    assert format_unknown_ship(42, "ru") == "Корабль #42"

    ru_err = localize_error_message("无效的俄服回放文件头: bad.korablireplay", "ru")
    en_err = localize_error_message("回放时间轴为空，无法渲染视频。", "en")
    tw_err = localize_error_message("缺少 bin 目录，确认是否为俄服游戏目录: D:\\foo", "zh_TW")
    assert "Некорректный заголовок" in ru_err and "bad.korablireplay" in ru_err
    assert "empty" in en_err.lower()
    assert "目錄" in tw_err


def test_updater_catalog_and_cli_multilang_errors(tmp_path: Path) -> None:
    # Updater localized validation errors
    missing = tmp_path / "does_not_exist.zip"
    with pytest.raises(RuntimeError, match="отсутствует|пуст"):
        validate_downloaded_package(missing, "portable", lang="ru")
    with pytest.raises(RuntimeError, match="missing or empty"):
        validate_downloaded_package(missing, "portable", lang="en")

    # Replay catalog fallbacks (non-existent file -> mtime=0 -> unknown_time / unknown_map / unknown_ship)
    ghost = tmp_path / "weirdname.korablireplay"
    for code in ("zh_CN", "zh_TW", "ru", "en"):
        item = parse_replay_item(ghost, store=None, lang=code)
        assert item.battle_time_str == tr(code, "unknown_time")
        assert item.map_display == tr(code, "unknown_map")
        assert item.ship_display == tr(code, "hud_unknown_ship")

    # CLI parser & validator localization
    p_ru = build_parser(lang="ru")
    assert "Мир кораблей" in (p_ru.description or "")
    p_en = build_parser(lang="en")
    assert "Minimap Replay Renderer" in (p_en.description or "")
    with pytest.raises(argparse.ArgumentTypeError, match="16:9"):
        _parse_resolution("1920x1200", lang="en")
    with pytest.raises(argparse.ArgumentTypeError, match="числом"):
        _parse_speed("abc", lang="ru")


def test_packaging_isl_completeness_and_multilang_readmes() -> None:
    pkg_dir = PROJECT_ROOT / "packaging"
    for fname in ("README.ZH-CN.txt", "README.ZH-TW.txt", "README.RU.txt", "README.EN.txt"):
        p = pkg_dir / fname
        assert p.is_file() and p.stat().st_size > 200, f"Missing or empty {fname}"

    iss_text = (pkg_dir / "installer.iss").read_text(encoding="utf-8-sig")
    for lang_name in ("chinesesimplified", "chinesetraditional", "english", "russian"):
        assert f'Name: "{lang_name}"' in iss_text
        assert f"{lang_name}.CreateDesktopIcon=" in iss_text
        assert f"{lang_name}.LaunchAfterInstall=" in iss_text

    def _parse_isl_keys(path: Path) -> set[tuple[str, str]]:
        sec = ""
        keys: set[tuple[str, str]] = set()
        for raw in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                sec = line[1:-1].lower()
            elif "=" in line:
                k = line.split("=", 1)[0].strip()
                keys.add((sec, k))
        return keys

    cn_keys = _parse_isl_keys(pkg_dir / "ChineseSimplified.isl")
    tw_keys = _parse_isl_keys(pkg_dir / "ChineseTraditional.isl")
    assert len(cn_keys) >= 290
    assert cn_keys == tw_keys


def test_qt_translator_and_gui_dynamic_retranslate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """验证 Qt 原生控件翻译加载以及切换语言后进度条/更新状态文案同步重译。"""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from korabli_minimap.gui import MainWindow

    app = QApplication.instance() or QApplication([])
    win = MainWindow(data_dir=tmp_path, enable_auto_sync=False, lang_override="ru")
    try:
        # 模拟在俄语下完成渲染并检查更新
        win._set_prog_title_state("prog_done", ok=2)
        win._set_update_status_state("upd_latest", ver="0.2.3")
        assert "Готово" in win.lbl_prog_title.text()
        assert "последняя версия" in win.lbl_update_status.text()
        assert app.translate("QPlatformTheme", "&Yes") == "&Да"

        # 切换到简体中文后，动态状态文案与 Qt 标准按钮同步刷新（不再残留俄语）
        win.lang = "zh_CN"
        win._retranslate_ui()
        assert "生成完成" in win.lbl_prog_title.text()
        assert "最新版本" in win.lbl_update_status.text()
        assert "是" in app.translate("QPlatformTheme", "&Yes")

        # 切换到繁体中文
        win.lang = "zh_TW"
        win._retranslate_ui()
        assert "產生完成" in win.lbl_prog_title.text()
        assert "最新版本" in win.lbl_update_status.text()
    finally:
        win.close()
