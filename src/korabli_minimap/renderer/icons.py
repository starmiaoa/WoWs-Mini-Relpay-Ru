r"""官方原版《战舰世界》(俄服 gui.idx) 舰种、灭点、沉没、飞机、击杀与战绩图标加载工厂。

优先直接光栅化从 D:\Games\Korabli 的 gui.idx 提取的官方原版 SVG/PNG 资源：
- 小地图在点舰种: icons/minimap_ship/{destroyer,cruiser,battleship,aircarrier,submarine,auxiliary}.svg
- 小地图灭点舰种: icons/minimap_ship/{species}_last_visible.svg（原版空心镂空样式）
- 小地图沉没舰种: icons/minimap_ship/{species}_dead.svg（原版半透明沉没样式）
- 小地图主角图标: icons/minimap_self/alive.svg 与 dead.svg
- 侧边栏 & 击杀播报舰种: icons/hud_ship_svg/{species}.svg（官方水平单/双斜杠原版外形）
- 击杀武器图标: icons/frag/icon_frag_*.png
- 伤害统计图标: icons/damage_widget/icon_counter_*.png
- 战斗勋带图标: icons/ribbons/{main_name}.png
- 主角消耗品图标: icons/consumables/consumable_{icon_key}_0.png / _empty_0.png

当处于无客户端缓存的纯单元测试环境时，内置与官方 SVG 几何完全一致的矢量兜底绘制。
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

from .svg_raster import rasterize_svg


SPECIES_TO_FILE = {
    "Destroyer": "destroyer",
    "Cruiser": "cruiser",
    "Battleship": "battleship",
    "AirCarrier": "aircarrier",
    "Submarine": "submarine",
    "Auxiliary": "auxiliary",
}

DEATH_ID_TO_FRAG_ICON = {
    0: "frags.png",
    1: "icon_frag_main_caliber.png",
    2: "icon_frag_atba.png",
    3: "icon_frag_torpedo.png",
    4: "icon_frag_bomb.png",
    5: "icon_frag_torpedo.png",
    6: "icon_frag_burning.png",
    7: "icon_frag_ram.png",
    8: "frags.png",
    9: "icon_frag_flood.png",
    10: "frags.png",
    11: "icon_frag_naval_mine.png",
    12: "frags.png",
    13: "icon_frag_depthbomb.png",
    14: "icon_frag_rocket.png",
    15: "icon_frag_detonate.png",
    16: "frags.png",
    17: "icon_frag_main_caliber.png",
    18: "icon_frag_main_caliber.png",
    19: "icon_frag_main_caliber.png",
    20: "icon_frag_fel.png",
    21: "icon_frag_portal.png",
    22: "icon_frag_skip.png",
    23: "icon_frag_wave.png",
    24: "icon_frag_acid.png",
    25: "icon_frag_laser.png",
    26: "frags.png",
    27: "frags.png",
    28: "icon_frag_depthbomb.png",
    29: "icon_frag_rocket.png",
    30: "icon_frag_atba.png",
    31: "icon_frag_atba.png",
    32: "icon_frag_atba.png",
    33: "icon_frag_atba.png",
}

CONSUMABLE_TYPE_TO_DEFAULT_ICON: dict[str, tuple[str, ...]] = {
    "crashCrew": ("PCY009_CrashCrewPremium",),
    "regenCrew": ("PCY010_RegenCrewPremium",),
    "airDefenseDisp": ("PCY011_AirDefenseDispPremium", "PCY003_AirDefenseDisp"),
    "fighter": ("PCY012_FighterPremium", "PCY004_Fighter"),
    "scout": ("PCY013_SpotterPremium", "PCY005_Spotter"),
    "smokeGenerator": ("PCY014_SmokeGeneratorPremium", "PCY006_SmokeGenerator"),
    "speedBoosters": ("PCY015_SpeedBoosterPremium",),
    "sonar": ("PCY016_SonarSearchPremium",),
    "torpedoReloader": ("PCY018_TorpedoReloaderPremium",),
    "rls": ("PCY020_RLSSearchPremium",),
    "artilleryBoosters": ("PCY022_ArtilleryBoosterPremium",),
    "healForsage": ("PCY034_ForsageBooster",),
    "callFighters": ("PCY035_CallFighters",),
    "regenerateHealth": ("PCY036_RegenerateHealth",),
    "depthCharges": ("PCY044_DepthCharges",),
    "hydrophone": (),
    "fastRudders": ("PCY046_FastDeepRudders",),
    "subsEnergyFreeze": ("PCY047_SubmarineEnergyFreeze",),
    "submarineLocator": (),
    "planeSmokeGenerator": ("PCY049_PlaneSmokeGenerator",),
    "vampireDamage": ("PCY051_VampireDamage",),
    "shield": ("PCY052_Shield",),
    "supportBuoy": ("PCY053_SupportBuoy_RU", "PCY053_SupportBuoy_US"),
    "massHeal": ("PCY054_MassHeal",),
}


def is_solid_placeholder_image(img: Image.Image) -> bool:
    """检测莱斯塔客户端内置的纯色缺失材质占位贴图（如 117 张 #FF00D0 洋红方块）。"""
    rgba = img if img.mode == "RGBA" else img.convert("RGBA")
    ext = rgba.getextrema()
    return (
        ext[0][0] == ext[0][1]
        and ext[1][0] == ext[1][1]
        and ext[2][0] == ext[2][1]
    )


class GameIconFactory:
    """加载并缓存俄服客户端原版官方图标。"""

    def __init__(self, icons_dir: Path | None = None) -> None:
        self.icons_dir = icons_dir
        self._minimap_ship_base: dict[tuple[str, str, tuple[int, int, int, int], int], Image.Image] = {}
        self._minimap_ship_rot: dict[tuple[str, str, tuple[int, int, int, int], int, int], Image.Image] = {}
        self._hud_ship_cache: dict[tuple[str, tuple[int, int, int, int], int, bool], Image.Image] = {}
        self._plane_base_cache: dict[tuple[str, tuple[int, int, int, int], bool, int], Image.Image] = {}
        self._plane_cache: dict[tuple[str, tuple[int, int, int, int], bool, int, int], Image.Image] = {}
        self._frag_cache: dict[tuple[int, int], Image.Image | None] = {}
        self._counter_cache: dict[tuple[str, int], Image.Image | None] = {}
        self._ribbon_cache: dict[tuple[str, int, int], Image.Image] = {}
        self._consumable_cache: dict[tuple[str, str, int, bool], Image.Image] = {}

    def clone(self) -> GameIconFactory:
        """创建共享已预热不可变图标贴图、但缓存字典独立的线程安全副本。"""
        copy_obj = GameIconFactory(icons_dir=self.icons_dir)
        copy_obj._minimap_ship_base = dict(self._minimap_ship_base)
        copy_obj._minimap_ship_rot = dict(self._minimap_ship_rot)
        copy_obj._hud_ship_cache = dict(self._hud_ship_cache)
        copy_obj._plane_base_cache = dict(self._plane_base_cache)
        copy_obj._plane_cache = dict(self._plane_cache)
        copy_obj._frag_cache = dict(self._frag_cache)
        copy_obj._counter_cache = dict(self._counter_cache)
        copy_obj._ribbon_cache = dict(self._ribbon_cache)
        copy_obj._consumable_cache = dict(self._consumable_cache)
        return copy_obj

    # ------------------------------------------------------------------
    # 1. 小地图舰种图标（在点 / 灭点空心 / 沉没 / 主角）
    # ------------------------------------------------------------------

    def get_minimap_ship_icon(
        self,
        species: str,
        color: tuple[int, int, int, int],
        yaw_rad: float,
        state: str = "spotted",   # "spotted" | "unspotted" | "dead" | "self" | "self_dead"
        height: int = 22,
    ) -> Image.Image:
        """获取按航向旋转后的官方原版小地图舰种图标。"""
        deg = round((-math.degrees(yaw_rad)) / 3.0) * 3 % 360
        rkey = (species, state, color, height, deg)
        cached = self._minimap_ship_rot.get(rkey)
        if cached is not None:
            return cached

        base = self._get_minimap_ship_base(species, state, color, height)
        rotated = base.rotate(deg, resample=Image.Resampling.BICUBIC, expand=True)
        self._minimap_ship_rot[rkey] = rotated
        return rotated

    def _get_minimap_ship_base(
        self,
        species: str,
        state: str,
        color: tuple[int, int, int, int],
        height: int,
    ) -> Image.Image:
        bkey = (species, state, color, height)
        cached = self._minimap_ship_base.get(bkey)
        if cached is not None:
            return cached

        slug = SPECIES_TO_FILE.get(species, "cruiser")
        svg_path: Path | None = None
        if self.icons_dir and self.icons_dir.is_dir():
            if state == "self":
                cand = self.icons_dir / "minimap_self" / "alive.svg"
            elif state == "self_dead":
                cand = self.icons_dir / "minimap_self" / "dead.svg"
            elif state == "unspotted":
                cand = self.icons_dir / "minimap_ship" / f"{slug}_last_visible.svg"
            elif state == "dead":
                cand = self.icons_dir / "minimap_ship" / f"{slug}_dead.svg"
            else:
                cand = self.icons_dir / "minimap_ship" / f"{slug}.svg"
            if cand.is_file():
                svg_path = cand

        # 官方原版 viewBox 比例: 15×20 (普通) / 16×20 (主角)
        target_w = max(12, round(height * (0.80 if state.startswith("self") else 0.75)))
        if svg_path is not None:
            outline = (10, 22, 28, 220) if state != "dead" else (12, 24, 30, 110)
            img = rasterize_svg(
                svg_path=svg_path,
                target_w=target_w,
                target_h=height,
                tint_color=color,
                outline_color=outline,
                supersample=6,
            )
        else:
            img = self._fallback_minimap_ship(slug, state, color, target_w, height)

        self._minimap_ship_base[bkey] = img
        return img

    @staticmethod
    def _fallback_minimap_ship(
        slug: str,
        state: str,
        color: tuple[int, int, int, int],
        w: int,
        h: int,
    ) -> Image.Image:
        """与俄服官方 15×20 SVG 几何严格一致的纯 Python 兜底绘制（用于无客户端缓存测试）。"""
        ss = 6
        img = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        sx = (w * ss) / 15.0
        sy = (h * ss) / 20.0

        def pt(x: float, y: float) -> tuple[float, float]:
            return (x * sx, y * sy)

        outline_bg = (14, 24, 30, 220)
        hollow = state == "unspotted"

        if state == "self":
            pts = [pt(7.5, 1), pt(14, 19), pt(7.5, 14.5), pt(1, 19)]
            d.polygon(pts, fill=color, outline=outline_bg, width=ss)
        elif slug == "destroyer":
            d.polygon([pt(7.5, 2), pt(12, 18), pt(3, 18)], fill=outline_bg)
            d.polygon(
                [pt(7.5, 5), pt(10.75, 17), pt(4.25, 17)],
                fill=None if hollow else color,
                outline=color if hollow else None,
                width=max(2, ss),
            )
        elif slug == "submarine":
            d.polygon([pt(7.5, 2), pt(12, 18), pt(3, 18)], fill=outline_bg)
            d.polygon([pt(7.5, 5), pt(9.94, 14), pt(5.06, 14)], fill=color)
            d.polygon([pt(10.2, 15), pt(10.75, 17), pt(4.25, 17), pt(4.8, 15)], fill=color)
        elif slug == "battleship":
            d.polygon([pt(7.5, 2.5), pt(12, 7.6), pt(12, 18), pt(3, 18), pt(3, 7.6)], fill=outline_bg)
            d.polygon([pt(4, 8), pt(7.5, 4), pt(11, 8), pt(11, 11)], fill=color)
            d.polygon([pt(4, 9.46), pt(4, 11), pt(11, 14), pt(11, 12.46)], fill=color)
            d.polygon([pt(4, 12.5), pt(11, 15.5), pt(11, 17), pt(4, 17)], fill=color)
        elif slug == "aircarrier":
            d.polygon([pt(7.5, 2.5), pt(12, 7.6), pt(12, 18), pt(3, 18), pt(3, 7.6)], fill=outline_bg)
            d.polygon([pt(11, 8), pt(7.5, 4), pt(4, 8), pt(4, 9), pt(11, 9)], fill=color)
            d.rectangle([pt(4, 10), pt(7, 17)], fill=color)
            d.rectangle([pt(8, 10), pt(11, 17)], fill=color)
        else:  # cruiser
            d.polygon([pt(7.5, 2.5), pt(12, 7.6), pt(12, 18), pt(3, 18), pt(3, 7.6)], fill=outline_bg)
            d.polygon([pt(11, 8), pt(7.5, 4), pt(4, 8), pt(4, 9), pt(11, 12)], fill=color)
            d.polygon([pt(4, 10.5), pt(11, 13.5), pt(11, 17), pt(4, 17)], fill=color)

        return img.resize((w, h), resample=Image.Resampling.LANCZOS)

    # ------------------------------------------------------------------
    # 2. 侧边舰队面板 & 击杀播报用官方水平舰种图标
    # ------------------------------------------------------------------

    def get_hud_class_icon(
        self,
        species: str,
        color: tuple[int, int, int, int],
        size: int = 22,
        flip_left: bool = False,
    ) -> Image.Image:
        """获取侧边队伍列表与击杀播报用的官方原版水平舰种图标（可水平镜像朝左）。"""
        key = (species, color, size, flip_left)
        cached = self._hud_ship_cache.get(key)
        if cached is not None:
            return cached

        slug = SPECIES_TO_FILE.get(species, "cruiser")
        svg_path: Path | None = None
        if self.icons_dir and self.icons_dir.is_dir():
            cand = self.icons_dir / "hud_ship_svg" / f"{slug}.svg"
            if cand.is_file():
                svg_path = cand

        if svg_path is not None:
            img = rasterize_svg(
                svg_path=svg_path,
                target_w=size,
                target_h=size,
                tint_color=color,
                outline_color=(6, 16, 22, 140),
                supersample=6,
            )
        else:
            # 兜底：将垂直官方小地图图标顺时针旋转 90° 朝右
            up = self._get_minimap_ship_base(species, "spotted", color, size)
            img = up.rotate(-90, resample=Image.Resampling.BICUBIC, expand=True).resize(
                (size, size), resample=Image.Resampling.LANCZOS
            )

        if flip_left:
            img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

        self._hud_ship_cache[key] = img
        return img

    # ------------------------------------------------------------------
    # 3. 航空中队 / 战斗机 / 水侦 / 空袭官方小地图图标（严格按官方 plane_marker.unbound）
    # ------------------------------------------------------------------

    def get_plane_icon(
        self,
        color: tuple[int, int, int, int],
        yaw_rad: float = 0.0,
        returning: bool = False,
        size: int = 20,
        icon_name: str = "bomber_he",
        rotate: bool = False,
    ) -> Image.Image:
        """获取官方原版小地图飞机/战斗机/水侦/空袭图标（官方规格默认 0° 垂直显示不旋转）。"""
        deg = (round((-math.degrees(yaw_rad)) / 6.0) * 6 % 360) if rotate else 0
        adj_col = (color[0], color[1], color[2], 125 if returning else 245)
        stem = icon_name or "bomber_he"
        key = (stem, adj_col, returning, size, deg)
        cached = self._plane_cache.get(key)
        if cached is not None:
            return cached

        bkey = (stem, adj_col, returning, size)
        base = self._plane_base_cache.get(bkey)
        if base is None:
            svg_path: Path | None = None
            if self.icons_dir and self.icons_dir.is_dir():
                pdir = self.icons_dir / "plane"
                for cand_name in (f"{stem}_ally.svg", f"{stem}_own.svg", "bomber_he_ally.svg"):
                    cand = pdir / cand_name
                    if cand.is_file():
                        svg_path = cand
                        break

            if svg_path is not None:
                base = rasterize_svg(
                    svg_path=svg_path,
                    target_w=size,
                    target_h=size,
                    tint_color=adj_col,
                    outline_color=(10, 20, 26, 150 if returning else 230),
                    supersample=6,
                )
            else:
                ss = 4
                w = h = size * ss
                tmp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                d = ImageDraw.Draw(tmp)
                cx = w * 0.5
                cy = h * 0.5
                if "consumables_fighter" in stem:
                    r_out = w * 0.34
                    r_in = w * 0.14
                    d.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out], outline=adj_col, width=max(2, ss))
                    d.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], fill=adj_col)
                    d.line([(cx, h * 0.08), (cx, h * 0.92)], fill=adj_col, width=max(2, ss))
                    d.line([(w * 0.08, cy), (w * 0.92, cy)], fill=adj_col, width=max(2, ss))
                else:
                    pts = [
                        (cx, h * 0.14), (w * 0.88, h * 0.62), (cx + w * 0.1, h * 0.56),
                        (cx + w * 0.14, h * 0.86), (cx, h * 0.76), (cx - w * 0.14, h * 0.86),
                        (cx - w * 0.1, h * 0.56), (w * 0.12, h * 0.62),
                    ]
                    d.polygon(pts, fill=adj_col, outline=(12, 18, 28, 180), width=max(1, ss))
                base = tmp.resize((size, size), resample=Image.Resampling.LANCZOS)
            self._plane_base_cache[bkey] = base

        rot = base.rotate(deg, resample=Image.Resampling.BICUBIC, expand=True) if deg != 0 else base
        self._plane_cache[key] = rot
        return rot

    # ------------------------------------------------------------------
    # 4. 官方击杀方式图标 (icon_frag_*.png) 与战绩图标 (icon_counter_*.png)
    # ------------------------------------------------------------------

    def get_frag_icon(self, death_type_id: int, height: int = 16) -> Image.Image | None:
        key = (death_type_id, height)
        if key in self._frag_cache:
            return self._frag_cache[key]

        img: Image.Image | None = None
        if self.icons_dir and self.icons_dir.is_dir():
            fname = DEATH_ID_TO_FRAG_ICON.get(death_type_id, "frags.png")
            cand = self.icons_dir / "frag" / fname
            if not cand.is_file():
                cand = self.icons_dir / "frag" / "frags.png"
            if cand.is_file():
                raw = Image.open(cand).convert("RGBA")
                # 裁剪多余透明边缘并按目标高度等比缩放
                bbox = raw.getbbox()
                if bbox:
                    raw = raw.crop(bbox)
                ratio = height / max(1, raw.height)
                tw = max(8, round(raw.width * ratio))
                img = raw.resize((tw, height), resample=Image.Resampling.LANCZOS)

        self._frag_cache[key] = img
        return img

    def get_damage_counter_icon(self, kind: str, size: int = 16) -> Image.Image | None:
        """kind: 'caused' | 'blocked' | 'assisted'。"""
        key = (kind, size)
        if key in self._counter_cache:
            return self._counter_cache[key]

        name_map = {
            "caused": "icon_counter_caused_damage.png",
            "blocked": "icon_counter_blocked_damage.png",
            "assisted": "icon_counter_assisted_damage.png",
        }
        img: Image.Image | None = None
        if self.icons_dir and self.icons_dir.is_dir():
            cand = self.icons_dir / "damage_widget" / name_map.get(kind, "")
            if cand.is_file():
                raw = Image.open(cand).convert("RGBA")
                bbox = raw.getbbox()
                if bbox:
                    raw = raw.crop(bbox)
                scale = size / max(1, max(raw.width, raw.height))
                img = raw.resize(
                    (max(8, round(raw.width * scale)), max(8, round(raw.height * scale))),
                    resample=Image.Resampling.LANCZOS,
                )

        self._counter_cache[key] = img
        return img

    # ------------------------------------------------------------------
    # 5. 官方战斗勋带图标 (icons/ribbons/*.png) 与主角消耗品图标 (icons/consumables/*.png)
    # ------------------------------------------------------------------

    def get_ribbon_icon(self, main_name: str, max_w: int = 72, max_h: int = 30) -> Image.Image:
        """加载并等比缩放官方战斗主勋带图标；缺失资产或未来未知勋带使用确定性条纹徽章兜底。"""
        norm = (main_name or "").strip().lower()
        key = (norm, max_w, max_h)
        cached = self._ribbon_cache.get(key)
        if cached is not None:
            return cached

        img: Image.Image | None = None
        if self.icons_dir and self.icons_dir.is_dir() and norm:
            rdir = self.icons_dir / "ribbons"
            cands = [rdir / f"{norm}.png"]
            if not norm.startswith("ribbon_"):
                cands.append(rdir / f"ribbon_{norm}.png")
            for cand in cands:
                if cand.is_file():
                    with Image.open(cand) as src:
                        raw = src.convert("RGBA")
                    scale = min(max_w / max(1, raw.width), max_h / max(1, raw.height))
                    tw = max(1, round(raw.width * scale))
                    th = max(1, round(raw.height * scale))
                    img = raw.resize((tw, th), resample=Image.Resampling.LANCZOS)
                    break

        if img is None:
            img = self._fallback_ribbon_icon(norm, max_w, max_h)

        self._ribbon_cache[key] = img
        return img

    @staticmethod
    def _fallback_ribbon_icon(norm_name: str, max_w: int, max_h: int) -> Image.Image:
        """无客户端缓存或未知勋带时的深蓝金条纹战术勋带兜底绘制。"""
        w = max(16, int(max_w))
        h = max(10, int(max_h))
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        # 按勋带语义微调主色与条纹色
        if any(tok in norm_name for tok in ("burn", "citadel", "frag", "bomb", "rocket")):
            bg = (54, 24, 28, 238)
            stripe = (232, 148, 72, 228)
        elif any(tok in norm_name for tok in ("flood", "torpedo", "acoustic", "wave")):
            bg = (18, 44, 62, 238)
            stripe = (92, 214, 242, 228)
        elif any(tok in norm_name for tok in ("help", "victory", "supported", "shield")):
            bg = (18, 50, 44, 238)
            stripe = (94, 218, 187, 228)
        else:
            bg = (22, 36, 58, 238)
            stripe = (218, 168, 72, 228)

        border = (218, 168, 72, 215)
        d.rectangle([0, 0, w - 1, h - 1], fill=bg, outline=border, width=1)

        # 左右对称竖向条纹 + 中心棱形战术徽记
        sw = max(2, round(w * 0.08))
        pad_x = max(4, round(w * 0.14))
        d.rectangle([pad_x, 2, pad_x + sw, h - 3], fill=stripe)
        d.rectangle([w - 1 - pad_x - sw, 2, w - 1 - pad_x, h - 3], fill=stripe)

        cx = (w - 1) / 2.0
        cy = (h - 1) / 2.0
        rx = max(3.0, min(w * 0.12, h * 0.28))
        ry = max(3.0, h * 0.26)
        d.polygon(
            [(cx, cy - ry), (cx + rx, cy), (cx, cy + ry), (cx - rx, cy)],
            fill=(244, 246, 250, 235),
        )
        return img

    def get_consumable_icon(
        self,
        icon_key: str,
        consumable_type: str = "",
        size: int = 48,
        empty: bool = False,
    ) -> Image.Image:
        """加载并居中缩放官方消耗品图标；支持空弹药灰化与无资产矢量兜底。"""
        key = (icon_key, consumable_type, size, empty)
        cached = self._consumable_cache.get(key)
        if cached is not None:
            return cached

        raw: Image.Image | None = None
        needs_dim = False

        if self.icons_dir and self.icons_dir.is_dir():
            cdir = self.icons_dir / "consumables"
            if cdir.is_dir():
                search_keys: list[str] = []
                if icon_key:
                    search_keys.append(icon_key)
                for fb_key in CONSUMABLE_TYPE_TO_DEFAULT_ICON.get(consumable_type, ()):
                    if fb_key not in search_keys:
                        search_keys.append(fb_key)

                for sk in search_keys:
                    if empty:
                        cand_empty = cdir / f"consumable_{sk}_empty_0.png"
                        if cand_empty.is_file():
                            try:
                                with Image.open(cand_empty) as src:
                                    loaded = src.convert("RGBA")
                                if not is_solid_placeholder_image(loaded):
                                    raw = loaded
                                    needs_dim = False
                                    break
                            except OSError:
                                pass
                    cand_norm = cdir / f"consumable_{sk}_0.png"
                    if cand_norm.is_file():
                        try:
                            with Image.open(cand_norm) as src:
                                loaded = src.convert("RGBA")
                            if not is_solid_placeholder_image(loaded):
                                raw = loaded
                                needs_dim = empty
                                break
                        except OSError:
                            pass

        if raw is not None:
            if raw.width == size and raw.height == size:
                img = raw
            else:
                scale = min(size / max(1, raw.width), size / max(1, raw.height))
                tw = max(1, round(raw.width * scale))
                th = max(1, round(raw.height * scale))
                scaled = raw.resize((tw, th), resample=Image.Resampling.LANCZOS)
                if tw == size and th == size:
                    img = scaled
                else:
                    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                    img.paste(scaled, ((size - tw) // 2, (size - th) // 2), scaled)
            if needs_dim:
                img = self._dim_empty_rgba(img)
        else:
            img = self._fallback_consumable_icon(consumable_type, size, empty)

        self._consumable_cache[key] = img
        return img

    @staticmethod
    def _dim_empty_rgba(img: Image.Image) -> Image.Image:
        """纯 Pillow 将消耗品图标降饱和、压暗并降低透明度以表达无剩余次数状态。"""
        rgb = img.convert("RGB")
        rgb = ImageEnhance.Color(rgb).enhance(0.15)
        rgb = ImageEnhance.Brightness(rgb).enhance(0.55)
        alpha = img.getchannel("A").point(lambda a: int(round(a * 0.65)))
        out = rgb.convert("RGBA")
        out.putalpha(alpha)
        return out

    @staticmethod
    def _fallback_consumable_icon(consumable_type: str, size: int, empty: bool) -> Image.Image:
        """无客户端缓存时的圆角方框/棱形战术消耗品兜底图标。"""
        sz = max(16, int(size))
        ss = 2
        w = h = sz * ss
        tmp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(tmp)

        if empty:
            tint = (116, 122, 132, 165)
            bg = (22, 25, 30, 145)
        elif consumable_type in ("regenCrew", "regenerateHealth", "massHeal", "vampireDamage"):
            tint = (94, 218, 187, 238)
            bg = (16, 46, 42, 210)
        elif consumable_type in ("sonar", "rls", "hydrophone", "submarineLocator", "scout", "fighter", "callFighters"):
            tint = (92, 224, 255, 238)
            bg = (16, 38, 52, 210)
        elif consumable_type in (
            "crashCrew",
            "speedBoosters",
            "healForsage",
            "artilleryBoosters",
            "torpedoReloader",
            "airDefenseDisp",
        ):
            tint = (238, 184, 76, 238)
            bg = (46, 36, 18, 210)
        else:
            tint = (176, 204, 228, 232)
            bg = (24, 34, 46, 210)

        pad = round(w * 0.10)
        rad = max(4, round(w * 0.16))
        d.rounded_rectangle([pad, pad, w - pad, h - pad], radius=rad, fill=bg, outline=tint, width=max(2, ss))

        cx = w * 0.5
        cy = h * 0.5
        r = w * 0.23
        if consumable_type in ("regenCrew", "regenerateHealth", "massHeal"):
            # 维修小组：十字徽记
            arm = max(3, round(w * 0.08))
            d.rectangle([cx - arm, cy - r, cx + arm, cy + r], fill=tint)
            d.rectangle([cx - r, cy - arm, cx + r, cy + arm], fill=tint)
        elif consumable_type in ("sonar", "rls", "hydrophone", "submarineLocator"):
            # 探测类：双同心环
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=tint, width=max(2, ss))
            r2 = r * 0.45
            d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=tint)
        else:
            # 通用：战术棱形
            d.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=tint)

        return tmp.resize((sz, sz), resample=Image.Resampling.LANCZOS)


# 向后兼容别名
FlatIconFactory = GameIconFactory
