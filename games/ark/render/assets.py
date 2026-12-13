"""素材装载：把 `resources/ark/ui/` 的贴图与字体按需读进来。

贴图只读随包资源，不触网、不写文件。字体先看运行时目录 `<data>/assets/fonts/`，再退回
包内那几份——字体是运行产物，下载与用户自备都落在数据目录（见 `font_fill`）。读不到或
文件坏了返回 `None`，由绘制层决定「少画这一块」还是「画占位」——素材缺失不该让整次出图
失败（见 `docs/ARCHITECTURE.md` 第二节）。

贴图是游戏原包里的 UI 素材，文件名与参考实现的素材目录一致，方便对着游戏资源对账。
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ....core import assets as core_assets
from . import effects, layout

PLUGIN_DIR = Path(__file__).resolve().parents[3]
DEFAULT_CAMP = "罗德岛"
FONT_FILE = "HarmonyOS_Sans_SC_Bold.ttf"
CAMP_MAP_FILE = "camp_logo_map.json"
# 字体槽位配置：{"default": 字体或字体链, "slots": {"槽位": 字体或字体链}}。
# 值是字符串（单字体）或**有序列表**（回退链：渲染时逐字符选链中第一个拥有
# 其字形的字体——哪个字符用哪套字体完全由这条链决定，代码不做字符类别判断）。
# 相对路径相对 resources/ark/fonts/ 解析，也接受绝对路径；槽位 → default →
# 内置（FONT_FILE）三级兜底。故意不进 _conf_schema——出图观感的手工微调。
FONTS_MAP_FILE = "fonts.json"
_BUILTIN_SLOTS = {
    "default": [FONT_FILE],  # 兜底 / 未单独配置的槽位
    "name_cn": [FONT_FILE],  # 干员中文名
    "name_en": [FONT_FILE],  # 干员英文名
    "initial": [FONT_FILE],  # 缺立绘时占位首字母
}


class Assets:
    """一次出图共用的素材仓库：贴图、字体与程序生成的光效都在这里缓存。

    Args:
        resources_dir: 资源根目录，其下需有 `ui/` 与 `fonts/`；为空时取插件自带的 `resources/ark`。
        data_dir: 插件数据目录；给了就先在它的 `assets/fonts/` 找字体，找不到再退回包内。
            离线工具不传，只读包内那几份。

    同一次出图里多张元素会用到同一张贴图、同一号字，缓存让每个文件只读一次。
    """

    def __init__(
        self,
        resources_dir: Path | str | None = None,
        data_dir: Path | str | None = None,
    ):
        """建好仓库，各类缓存在首次取用时才填充。"""
        base = Path(resources_dir) if resources_dir else PLUGIN_DIR / "resources" / "ark"
        self.ui_dir = base / "ui"
        self.font_dir = base / "fonts"
        self.data_font_dir = core_assets.font_dir(data_dir) if data_dir else None
        self._images: dict[str, Image.Image | None] = {}
        self._fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
        self._glyph_cache: dict[tuple[int, str], bool] = {}
        self._generated: dict[tuple, Image.Image] = {}
        self._camp_map: dict[str, str] | None = None
        self._font_map: dict | None = None

    @property
    def font_dirs(self) -> list[Path]:
        """按优先级排的字体目录：运行时 → 包内本游戏 → 包内共享。

        Returns:
            目录列表，前面的优先。运行时目录没给时从包内开始。
        """
        dirs: list[Path] = []
        if self.data_font_dir is not None:
            dirs.append(self.data_font_dir)
        dirs.append(self.font_dir)
        # resources/ark/fonts 的上两级是 resources/，两款游戏共享的字体放在它下面的 fonts/。
        dirs.append(self.font_dir.parent.parent / "fonts")
        return dirs

    # ---- 贴图 ------------------------------------------------------------

    def image(self, relative: str) -> Image.Image | None:
        """按相对 `ui/` 的路径取一张贴图。

        Args:
            relative: 相对 `ui/` 的文件名，带子目录时写作 `profession/xxx.png`。

        Returns:
            转成 RGBA 的贴图；文件不存在或打不开时返回 `None`。

        取不到也记进缓存，同一个路径不会反复去读磁盘——素材是随包资源，运行期不会变。
        """
        if relative in self._images:
            return self._images[relative]
        image: Image.Image | None = None
        try:
            with Image.open(self.ui_dir / relative) as opened:
                image = opened.convert("RGBA")
        except (OSError, ValueError):
            image = None
        self._images[relative] = image
        return image

    def card_back(self, star: int) -> Image.Image | None:
        """取该星级的卡背。

        Args:
            star: 稀有度，3 到 6。

        Returns:
            `layout.CARD_BACK_FILES` 指向的卡背贴图；该星级没有对应文件时返回 `None`。
        """
        filename = layout.CARD_BACK_FILES.get(star)
        return self.image(filename) if filename else None

    def star_strip(self, star: int) -> Image.Image | None:
        """取该星级的星级条素材。

        Args:
            star: 稀有度 1 到 6，素材为 `star_N.png`。

        Returns:
            星级条贴图；该星级没有对应文件时返回 `None`。
        """
        filename = layout.STAR_STRIP_FILES.get(star)
        return self.image(filename) if filename else None

    def background(self, filename: str) -> Image.Image | None:
        """取背景图。

        Args:
            filename: 相对 `ui/` 的文件名。

        Returns:
            贴图；预合成图缺失时返回单张前景素材，两者都缺返回 `None`。

        只有 `layout.BACKGROUND_FILE` 会回落到 `BACKGROUND_FALLBACK`——前者是把背景与前景预先合成好的一张图。
        """
        image = self.image(filename)
        if image is None and filename == layout.BACKGROUND_FILE:
            image = self.image(layout.BACKGROUND_FALLBACK)
        return image

    def light(self, key: str) -> Image.Image | None:
        """按逻辑键取光效贴图。

        Args:
            key: `layout.LIGHT_FILES` 的键，如 `star_6_glow`。

        Returns:
            光效贴图；键没有对应文件名或文件缺失时返回 `None`。

        `star_6_glow2` 与 `star_6_glow` 共用同一张素材，区别只在 `LIGHT_LAYOUT` 里的位置与角度。
        """
        filename = layout.LIGHT_FILES.get(key)
        return self.image(filename) if filename else None

    def top_glow(self, star: int) -> Image.Image | None:
        """取光柱顶部的亮渐变，按星级缓存。

        Args:
            star: 稀有度，5 取 5★ 的参数，其余按 6★ 生成。

        Returns:
            程序生成的渐变图层；缺 numpy 时返回 `None`。

        同一星级在整次出图里只生成一次。
        """
        cache_key = ("top_glow", star)
        if cache_key not in self._generated:
            image = effects.top_glow(star)
            if image is not None:
                self._generated[cache_key] = image
        return self._generated.get(cache_key)

    def sparkles(self, star: int, seed: str | int | None = None) -> Image.Image | None:
        """取光柱内的碎光图层，按星级与种子缓存。

        Args:
            star: 稀有度，图层尺寸取自 `LIGHT_LAYOUT` 的 `star_N_sparkles.clip_box`。
            seed: 种子，一般为干员名；为空时用 `layout.SPARKLES["seed"]`。

        Returns:
            程序生成的碎光图层。

        种子按干员名派生，于是每张卡分布不同、同一张卡每次出图都相同。
        """
        name = seed if seed is not None else ""
        cache_key = ("sparkles", star, name)
        if cache_key not in self._generated:
            self._generated[cache_key] = effects.sparkles(star, seed)
        return self._generated.get(cache_key)

    def beam(self, width: int, height: int, **kwargs) -> Image.Image | None:
        """生成装饰星的拖尾光柱，按全部参数缓存。

        Args:
            width: 光柱宽度，像素，至少 1。
            height: 光柱高度，像素，至少 1。
            **kwargs: 原样转给 `effects.beam`，识别 `color` / `softness_x` /
                `softness_y` / `opacity` / `flat_ratio`；未给的键用同一份默认值
                参与缓存键。

        Returns:
            光柱图层；缺 numpy 时返回 `None`。
        """
        cache_key = (
            "beam",
            width,
            height,
            tuple(kwargs.get("color", (255, 255, 255))),
            kwargs.get("softness_x", 2.2),
            kwargs.get("softness_y", 1.0),
            kwargs.get("opacity", 0.5),
            kwargs.get("flat_ratio", 0.0),
        )
        if cache_key not in self._generated:
            image = effects.beam(width, height, **kwargs)
            if image is not None:
                self._generated[cache_key] = image
        return self._generated.get(cache_key)

    def profession(self, profession: str, *, labeled: bool = False) -> Image.Image | None:
        """取职业图标。

        Args:
            profession: 职业名，即 `ui/profession*/<职业名>.png` 的文件名主干；为空或全是空白时返回 `None`。
            labeled: 取带文字的版本（单抽用）；默认取只有图标的版本（十连用）。

        Returns:
            图标贴图；文件缺失时返回 `None`。
        """
        name = (profession or "").strip()
        if not name:
            return None
        folder = "profession_labeled" if labeled else "profession"
        return self.image(f"{folder}/{name}.png")

    def camp_logo(self, camp: str) -> Image.Image | None:
        """取阵营 logo。

        Args:
            camp: 阵营名，按 `camp_logo_map.json` 的映射换成文件名。

        Returns:
            映射到的 logo；名字为空或映射未命中时取罗德岛那张，连它都缺时返回 `None`。

        与游戏内一致：没有专属 logo 的阵营统一显示罗德岛。
        """
        mapping = self._load_camp_map()
        filename = mapping.get((camp or "").strip()) or mapping.get(DEFAULT_CAMP)
        return self.image(f"camp/{filename}") if filename else None

    def _load_camp_map(self) -> dict[str, str]:
        """读阵营 logo 映射，读不到或格式坏了按空映射处理，结果只读一次。"""
        if self._camp_map is not None:
            return self._camp_map
        try:
            payload = json.loads((self.ui_dir / CAMP_MAP_FILE).read_text(encoding="utf-8"))
            mapping = payload.get("map") or {}
        except (OSError, ValueError):
            mapping = {}
        self._camp_map = {
            str(key): str(value) for key, value in mapping.items() if key and value
        }
        return self._camp_map

    # ---- 字体 ------------------------------------------------------------

    def _load_font_map(self) -> dict:
        """读 `fonts.json` 的 `default` 与 `slots`，读不到或格式坏了按空配置处理，结果只读一次。"""
        if self._font_map is not None:
            return self._font_map
        slots: dict = {}
        default: str | None = None
        try:
            payload = json.loads((self.font_dir / FONTS_MAP_FILE).read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                default = payload.get("default")
                raw = payload.get("slots")
                if isinstance(raw, dict):
                    slots = raw
        except (OSError, ValueError):
            pass
        self._font_map = {"default": default, "slots": slots}
        return self._font_map

    def font_chain(self, slot: str = "default") -> list[Path]:
        """按槽位解析字体链：槽位 → `default` → 内置字体。

        Args:
            slot: 字体槽位名，如 `name_cn`。未配置的槽位回落到 `default`，`default` 也没有时用内置的 `FONT_FILE`。

        Returns:
            真实存在的字体文件路径，按配置顺序排列；一个都不存在时返回空列表。

        配置值可以是单个字符串，也可以是有序列表（回退链）。只返回存在的文件，缺一个不让整条链失效。
        相对路径按 `font_dirs` 的顺序找：运行时目录优先，其次包内。
        """
        cfg = self._load_font_map()
        names: object = cfg["slots"].get(slot, cfg["default"])
        if names is None:
            names = _BUILTIN_SLOTS.get(slot) or [FONT_FILE]
        if isinstance(names, str):
            names = [names]
        chain: list[Path] = []
        for name in names:  # type: ignore[union-attr]
            if not name:
                continue
            p = Path(name).expanduser()
            if p.is_absolute():
                if p.is_file():
                    chain.append(p)
                continue
            for base in self.font_dirs:
                candidate = base / p
                if candidate.is_file():
                    chain.append(candidate)
                    break
        return chain

    def fonts(self, size: int, slot: str = "default") -> list[ImageFont.FreeTypeFont]:
        """装载槽位整条字体链，按（槽位, 字号）缓存。

        Args:
            size: 字号，取整且至少为 1。
            slot: 字体槽位名，解析规则见 `font_chain`。

        Returns:
            装好的字体列表，顺序与 `font_chain` 一致；链为空时返回空列表。

        单个文件打不开就跳过，不影响链上其余字体。
        """
        size = max(1, int(size))
        cached = self._fonts.get((slot, size))
        if cached is not None:
            return cached
        loaded: list[ImageFont.FreeTypeFont] = []
        for path in self.font_chain(slot):
            try:
                loaded.append(ImageFont.truetype(str(path), size))
            except (OSError, ValueError):
                continue
        self._fonts[(slot, size)] = loaded
        return loaded

    def font(self, size: int, slot: str = "default") -> ImageFont.FreeTypeFont | None:
        """取槽位字体链的首选字体。

        Args:
            size: 字号，取整且至少为 1。
            slot: 字体槽位名。

        Returns:
            链上第一个字体；整条链为空时返回 `None`。

        只取链首。要按字符逐个回退请用 `text_segments`。
        """
        chain = self.fonts(size, slot)
        return chain[0] if chain else None

    def has_font(self, slot: str = "default") -> bool:
        """判断槽位字体链是否至少有一个文件。

        Args:
            slot: 字体槽位名。

        Returns:
            链上至少有一个存在的文件返回 True；整条链为空返回 False。

        出图关闭时（`enable_image=false`）不需要调用。
        """
        return bool(self.font_chain(slot))

    def has_glyph(self, font: ImageFont.FreeTypeFont, ch: str) -> bool:
        """判断字体能不能画出这个字符。

        Args:
            font: 要检查的字体。
            ch: 单个字符。

        Returns:
            画出来有墨迹、且与私用区占位字符的位图不同时返回 True；缺字画成方块或画成空白时返回 False。

        判据是位图比对：私用区的字在字体里一定是空心方块，与它同形即视为缺字。结果按（字体, 字符）缓存。
        """
        key = (id(font), ch)
        cached = self._glyph_cache.get(key)
        if cached is not None:
            return cached

        def pixels(ch: str) -> bytes:
            """把这个字符画进 64×64 的灰度图，返回位图字节，供外围函数比对字形。"""
            image = Image.new("L", (64, 64), 0)
            ImageDraw.Draw(image).text((2, 2), ch, font=font, fill=255)
            return image.tobytes()

        tofu = pixels("\ue000")
        result = pixels(ch) != tofu and any(pixels(ch))
        self._glyph_cache[key] = result
        return result

    def text_segments(
        self, text: str, size: int, slot: str = "default"
    ) -> list[tuple[str, ImageFont.FreeTypeFont]]:
        """按槽位的字体链把文本切段。

        Args:
            text: 要切的文本；为空时返回空列表。
            size: 字号，取整且至少为 1。
            slot: 字体槽位名。

        Returns:
            若干（连续字符, 该用的字体），同一字体的连续字符合成一段；整条链为空时返回空列表。

        每个字符用链上第一个拥有其字形的字体——选哪套字体完全由 `fonts.json` 的链顺序决定，代码不做字符类别判断。全链都缺的字留给链上最后一个字体。
        """
        chain = self.fonts(size, slot)
        if not chain or not text:
            return []
        segments: list[tuple[str, ImageFont.FreeTypeFont]] = []
        buffer = ""
        current: ImageFont.FreeTypeFont | None = None
        for ch in text:
            font = next((f for f in chain if self.has_glyph(f, ch)), chain[-1])
            if font is current:
                buffer += ch
            else:
                if buffer:
                    segments.append((buffer, current))  # type: ignore[arg-type]
                buffer, current = ch, font
        if buffer:
            segments.append((buffer, current))  # type: ignore[arg-type]
        return segments
