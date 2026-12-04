"""多语言字体加载与缓存管理（优先使用汉化 mod 内置思源黑体，自动回退 CJK 及西里尔/拉丁系统字体）。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


SYSTEM_REGULAR_CANDIDATES = (
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
    Path(r"C:\Windows\Fonts\Deng.ttf"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    # 非中文 Windows 系统兜底（原生支持西里尔字母 + 拉丁字母）
    Path(r"C:\Windows\Fonts\segoeui.ttf"),
    Path(r"C:\Windows\Fonts\arial.ttf"),
    Path(r"C:\Windows\Fonts\tahoma.ttf"),
    # Linux / 跨平台兜底
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
)

SYSTEM_BOLD_CANDIDATES = (
    Path(r"C:\Windows\Fonts\msyhbd.ttc"),
    Path(r"C:\Windows\Fonts\Dengb.ttf"),
    Path(r"C:\Windows\Fonts\msyh.ttc"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    # 非中文 Windows 系统兜底（原生支持西里尔字母 + 拉丁字母）
    Path(r"C:\Windows\Fonts\segoeuib.ttf"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
    Path(r"C:\Windows\Fonts\tahomabd.ttf"),
    Path(r"C:\Windows\Fonts\segoeui.ttf"),
    Path(r"C:\Windows\Fonts\arial.ttf"),
    # Linux / 跨平台兜底
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)

_FALLBACK_FONT_NAMES_REGULAR = ("DejaVuSans.ttf", "segoeui.ttf", "arial.ttf")
_FALLBACK_FONT_NAMES_BOLD = ("DejaVuSans-Bold.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans.ttf")


class FontManager:
    """统一管理常规/加粗多语言字体（CJK / 西里尔 / 拉丁），避免乱码、豆腐块与退化为 10px 位图字体。"""

    def __init__(
        self,
        version_fonts_dir: Path | None = None,
        regular_override: Path | None = None,
        bold_override: Path | None = None,
        language: str = "zh_CN",
    ) -> None:
        self.language = language
        self.regular_path = self._pick_font(
            override=regular_override,
            version_dir=version_fonts_dir,
            prefer_tokens=("medium", "regular"),
            fallbacks=SYSTEM_REGULAR_CANDIDATES,
        )
        self.bold_path = self._pick_font(
            override=bold_override,
            version_dir=version_fonts_dir,
            prefer_tokens=("bold",),
            fallbacks=SYSTEM_BOLD_CANDIDATES,
        )
        self._cache: dict[tuple[bool, int], ImageFont.FreeTypeFont] = {}
        self._glyph_cache: dict[tuple[bool, str], bool] = {}

    @staticmethod
    def _pick_font(
        override: Path | None,
        version_dir: Path | None,
        prefer_tokens: tuple[str, ...],
        fallbacks: tuple[Path, ...],
    ) -> Path | None:
        if override and override.is_file():
            return override
        if version_dir and version_dir.is_dir():
            files = sorted(version_dir.glob("*.ttf")) + sorted(version_dir.glob("*.otf")) + sorted(version_dir.glob("*.ttc"))
            for tok in prefer_tokens:
                for f in files:
                    if tok in f.name.lower():
                        return f
            if files:
                return files[0]
        for cand in fallbacks:
            if cand.is_file():
                return cand
        return None

    def get(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        key = (bold, size)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        path = self.bold_path if bold else self.regular_path
        if path is None:
            path = self.regular_path or self.bold_path
        if path is not None:
            font = ImageFont.truetype(str(path), size=size)
            self._cache[key] = font
            return font
        for name in (_FALLBACK_FONT_NAMES_BOLD if bold else _FALLBACK_FONT_NAMES_REGULAR):
            try:
                font = ImageFont.truetype(name, size=size)
                self._cache[key] = font
                return font
            except OSError:
                continue
        return ImageFont.load_default()

    def has_glyph(self, ch: str, bold: bool = False) -> bool:
        """检测当前加载的字体是否真实包含指定字符字形（避免退化字体画出豆腐块 □）。"""
        if not ch:
            return False
        key = (bold, ch)
        cached = self._glyph_cache.get(key)
        if cached is not None:
            return cached
        font = self.get(24, bold=bold)
        if not isinstance(font, ImageFont.FreeTypeFont):
            self._glyph_cache[key] = False
            return False
        im_ch = Image.new("L", (32, 32), 0)
        ImageDraw.Draw(im_ch).text((2, 2), ch, font=font, fill=255)
        im_missing = Image.new("L", (32, 32), 0)
        ImageDraw.Draw(im_missing).text((2, 2), "\uffff", font=font, fill=255)
        ok = im_ch.tobytes() != im_missing.tobytes()
        self._glyph_cache[key] = ok
        return ok
