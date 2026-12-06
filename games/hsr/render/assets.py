"""随包资源与下载下来的图：只读 `resources/hsr/`，写 `<data_dir>/{assets,cache}/hsr/`。

角色卡面、光锥卡面这类一次下载能用很久的图进 `assets/hsr/`；按需补下的小图标
（属性、光锥兜底图标）进 `cache/hsr/`，删掉只会让下次出图多等一会儿。

公开：`Assets`（一次运行共用一个实例 `STORE`），以及 `RES` / `CDN` / `UA` / `BG_FILE` /
`ROSTER` / `ELEMENT_FILE` 与三个字体文件常量——都是纯数据，不含运行期状态。
不做什么：不发请求（下载走 `core/assets.py::download`），不判断某张图该不该有；
拿不到就返回 `None`，绝不让异常冒到指令层。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from PIL import Image, ImageFont

from ....core import assets as core_assets
from . import text
from .layout import CANVAS, path_key

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
RES = PLUGIN_ROOT / "resources"
_DATA = Path(
    os.environ.get(
        "GACHA_DATA",
        PLUGIN_ROOT.parent.parent / "plugin_data" / PLUGIN_ROOT.name,
    )
)

CDN = "https://cdn.jsdelivr.net/gh/Mar-7th/StarRailRes@master"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

FONT_ICON = RES / "hsr" / "ui" / "hsr-icon.ttf"
# .lc-left span 用 var(--hsr-neue)，站点原件是 woff2，Pillow 能直接读。
FONT_NEUE = RES / "hsr" / "ui" / "StarRailNeue-Regular.woff2"
# 中文文字字体的兜底链：汉仪旗黑 65S → 汉仪润圆 65W → HarmonyOS 粗体。
# 真正生效的字体由 fonts.json 配置（见 `Assets::font_path`），这里只是最后一级兜底。
_TEXT_CANDIDATES = (
    ("fonts", "HYQiHei-65S.ttf"),
    ("ui", "HYRunYuan-65W.ttf"),
    ("fonts", "HarmonyOS_Sans_SC_Bold.ttf"),
)

# 槽位 → 内置兜底字体。`text` 指中文文字链（随资源目录变），另两个是固定文件。
_BUILTIN_SLOTS = {
    "heading": "text",   # 「跃迁结果」页眉
    "name": "text",      # 单抽角色名 / 卡片竖排 TICKET
    "label": "text",     # 命途小签文字
    "star": "icon",      # 星级字形（hsr-icon 码位）
    "logo": "icon",      # 跃迁 logo 字形（hsr-icon 码位）
    "path_glyph": "icon",  # 命途兜底字形（hsr-icon 码位）
    "caption": "neue",   # 光锥 LIGHTCONE 小字
}

BG_FILE = RES / "hsr" / "ui" / "warp-bg.webp"
ROSTER = RES / "hsr" / "roster.json"

# roster 里是 StarRailRes 的写法（Ice/Thunder），站点数据里是游戏内部写法
# （ice/lightning），两种都要认；lightning 的官方文件名是 Thunder。
ELEMENT_FILE = {
    "physical": "Physical", "fire": "Fire", "ice": "Ice",
    "thunder": "Thunder", "lightning": "Thunder",
    "wind": "Wind", "quantum": "Quantum", "imaginary": "Imaginary",
}


class Assets:
    """随包贴图、字体与下载图的仓库。

    Args:
        resources_dir: 随包资源根，默认 `resources/`；其下需有 `hsr/ui/` 与 `fonts/`。

    同一次出图里多张卡会取同一张图标、同一号字，缓存让每个文件只读一次。两棵数据树的
    位置先按插件数据目录猜一份给离线工具用，插件运行时由 `configure()` 改成 AstrBot
    真正给的那个目录。
    """

    def __init__(self, resources_dir: Path | str | None = None):
        """建好仓库，各类缓存在首次取用时才填充。"""
        self.resources = Path(resources_dir) if resources_dir else RES
        self.ui_dir = self.resources / "hsr" / "ui"
        self.font_dir = self.resources / "fonts"
        self.assets_root = Path(os.environ.get("GACHA_ASSETS", _DATA / "assets")) / "hsr"
        self.cache_root = Path(os.environ.get("GACHA_CACHE", _DATA / "cache")) / "hsr"
        self.allow_network = True
        self._images: dict[str, Image.Image | None] = {}
        self._fonts: dict[tuple[int, str], ImageFont.FreeTypeFont] = {}
        self._font_map: dict | None = None

    # ---- 运行环境 --------------------------------------------------------

    def configure(
        self, *, allow_network: bool = True, data_dir: Path | str | None = None
    ) -> None:
        """设置本次运行是否联网、以及两棵树落在哪个数据目录。

        Args:
            allow_network: 关掉时只用已有素材，缺了就让出图失败。
            data_dir: 插件数据目录；给定时把两棵树指到
                `<data_dir>/assets/hsr` 与 `<data_dir>/cache/hsr`。离线工具不传，
                沿用建实例时按插件位置猜的那一份。
        """
        self.allow_network = bool(allow_network)
        if data_dir is None:
            return
        # 两棵树的目录名只在 core/assets.py 里定一次；这里不自己拼 "assets" / "cache"。
        self.assets_root = core_assets.assets_dir(data_dir, "hsr")
        self.cache_root = core_assets.cache_dir(data_dir, "hsr")

    # ---- 贴图 ------------------------------------------------------------

    def image(self, relative: str) -> Image.Image | None:
        """按相对 `ui/` 的路径取一张随包贴图。

        Args:
            relative: 相对 `ui/` 的文件名，带子目录时写作 `path_icons/Erudition.png`。

        Returns:
            转成 RGBA 的贴图；文件不存在或打不开时返回 `None`。

        取不到也记进缓存，同一个路径不会反复读盘——素材是随包资源，运行期不会变。
        """
        if relative in self._images:
            return self._images[relative]
        image = self._open(self.ui_dir / relative)
        self._images[relative] = image
        return image

    def background(self) -> Image.Image:
        """结果页背景。

        `#screen` 直接铺卡池背景图，不加模糊。站点样式表里 `.bg{filter:blur(20px)}` 属于别的页面，
        战果页 DOM 里没有 `.bg`；早期加过模糊，整图暗了约 25 级。

        Returns:
            背景图；文件缺失时返回纯色画布。
        """
        if (self.ui_dir / "warp-bg.webp").exists():
            # 背景每张图都要，单独读一次不走 `image()` 的缓存：它不复用 RGBA 结果。
            try:
                with Image.open(self.ui_dir / "warp-bg.webp") as opened:
                    return opened.convert("RGB").resize(CANVAS, Image.LANCZOS)
            except (OSError, ValueError):
                pass
        return Image.new("RGB", CANVAS, (8, 10, 18))

    def element_icon(self, name: str) -> Image.Image | None:
        """属性图标，用 StarRailRes 的官方 PNG。

        Args:
            name: 属性名，如 `Ice`；大小写与 `lightning` 这类游戏内写法都认。

        Returns:
            图标；没有对应文件或不允许联网时返回 `None`。
        """
        fname = ELEMENT_FILE.get(str(name or "").strip().lower())
        if not fname:
            return None
        dest = self.cache_root / "element" / f"{fname}.png"
        if not self._fetch(dest, f"{CDN}/icon/element/{fname}.png", 1024):
            return None
        return self._open(dest)

    def path_icon(self, name: str) -> Image.Image | None:
        """命途徽章。

        站点 `.path` 里渲染的 9 个内嵌 SVG 已导成透明 PNG 随包，不是字体字形。

        Args:
            name: 命途名，任意写法都行，会先归一化成站点名。

        Returns:
            徽章；没有对应文件时返回 `None`。
        """
        return self.image(f"path_icons/{path_key(name)}.png")

    def light_cone_icon(self, cid: str) -> Image.Image | None:
        """站点还没收录的新光锥用游戏图标兜底（128²）。

        Args:
            cid: 光锥 id。

        Returns:
            图标；找不到或不允许联网时返回 `None`。
        """
        dest = self.cache_root / "cone_icon" / f"{cid}.png"
        if not self._fetch(dest, f"{CDN}/icon/light_cone/{cid}.png", 1024):
            return None
        return self._open(dest)

    # ---- 字体 ------------------------------------------------------------

    def font(self, size: float, slot: str = "default") -> ImageFont.FreeTypeFont:
        """按字号取某个槽位的字体。

        Args:
            size: 字号，内部取整且至少为 1。
            slot: 字体槽位，如 `name` / `star`；未知槽位按默认字体。

        Returns:
            可用的字体对象。

        同一次出图里同一槽位同一字号只读一次盘。
        """
        key = (max(1, int(round(size))), str(slot))
        cached = self._fonts.get(key)
        if cached is None:
            cached = text.font(self.font_path(slot), key[0])
            self._fonts[key] = cached
        return cached

    def font_path(self, slot: str) -> Path:
        """按槽位解析字体文件路径。

        相对路径先在 `resources/hsr/ui/` 找，找不到再试共享的 `resources/fonts/`——两个游戏的
        字体都允许放在那里，方舟与星铁共用一份汉仪旗黑。

        Args:
            slot: 字体槽位，如 `body` / `title`。

        Returns:
            字体文件路径。配置缺失或文件不存在时走内置兜底。
        """
        cfg = self._load_font_map()
        for name in (cfg["slots"].get(slot), cfg["default"]):
            if not name:
                continue
            p = Path(name).expanduser()
            if not p.is_absolute():
                for base in (self.ui_dir, self.font_dir):
                    cand = base / p
                    if cand.exists():
                        return cand
                p = self.ui_dir / p
            if p.exists():
                return p
        kind = _BUILTIN_SLOTS.get(slot, "text")
        if kind == "icon":
            return FONT_ICON
        if kind == "neue":
            return FONT_NEUE
        return self._text_font()

    def _load_font_map(self) -> dict:
        """字体槽位的配置缓存，读一次后复用。"""
        if self._font_map is None:
            data = self._read(self.ui_dir / "fonts.json", {})
            slots = data.get("slots") if isinstance(data, dict) else None
            self._font_map = {
                "default": data.get("default") if isinstance(data, dict) else None,
                "slots": slots if isinstance(slots, dict) else {},
            }
        return self._font_map

    def _text_font(self) -> Path:
        """中文文字字体的兜底链：取链上第一个存在的文件。"""
        for folder, name in _TEXT_CANDIDATES:
            base = self.ui_dir if folder == "ui" else self.font_dir
            if (base / name).exists():
                return base / name
        return self.font_dir / _TEXT_CANDIDATES[-1][1]

    # ---- 内部 ------------------------------------------------------------

    def _fetch(self, dest: Path, url: str, minimum: int) -> bool:
        """下一张图到 `dest`：带站点 UA，跟随运行期的联网开关。

        Args:
            dest: 落盘路径。
            url: 源地址。
            minimum: 少于这么多字节视为失败，防止把错误页当成素材。

        Returns:
            成功或已有可用文件返回 `True`，其余返回 `False`。
        """
        return core_assets.download(
            dest,
            url,
            minimum=minimum,
            headers=UA,
            allow_network=self.allow_network,
        )

    @staticmethod
    def _open(path: Path) -> Image.Image | None:
        """读一张图并转成 RGBA，读不出来返回 `None`。"""
        try:
            with Image.open(path) as opened:
                return opened.convert("RGBA")
        except (OSError, ValueError):
            return None

    @staticmethod
    def _read(path: Path, default):
        """读一份 JSON；缺文件或坏文件都返回默认值。"""
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default


# 出图层与离线工具共用一个实例：两棵树的缓存与联网开关都挂在它身上。
STORE = Assets()
