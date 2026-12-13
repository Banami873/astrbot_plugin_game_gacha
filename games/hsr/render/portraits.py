"""卡面立绘：下载、存放与取景。

卡面存 `<data_dir>/assets/hsr/<种类>/<id>.webp`——下载一次能用很久，不随缓存清掉。

角色卡面**直接用 hsr.wishsimulator.app 现网编译后的 1280px 资源**：
`internal/immutable/assets/<slug>.<hash>.webp`。`splash-map.json` 的 `file` 字段由
`tools/build_hsr_render_assets.py` 从站点 JS 变量表里还原，站点改版重跑即可刷新。

不再从 GitHub 源码仓库取图——那是站点资源的镜像（二手来源，`splash-art/` 原图
2088²，现网实际用的是重新编码过的 1280²）。站点没有的角色退回 StarRailRes 的
2048² 方图：那是游戏资源的一手拆包，但构图不同，取景表是按站点卡面量的，
所以只当兜底，不拿来冒充站点效果。

两套立绘不能混（「千冶•刃」在站点是全身动态姿势，方图是另一种构图），
换图必须同时换取景表 `card-offset.json`，否则人物会整张错位。

公开：`portrait` / `light_cone` / `light_cone_medium` / `light_cone_path` /
`card_layer` / `fit_art` / `fit_cover` / `reload_maps`，以及四份映射表常量。
不做什么：不发请求（走 `core/assets.py::download`）、不画图、不改映射表——映射表由抓取写完
后调 `reload_maps()` 重新读盘。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Iterable

from PIL import Image

from ....core import assets as core_assets
from . import assets
from .layout import ART_L_DEF, ART_ROT, ART_T_DEF, ART_W_DEF

SITE_ASSETS = "https://hsr.wishsimulator.app/internal/immutable/assets/"
_MAP_DIR = assets.RES / "hsr" / "ui"

# 预热两次请求之间的间隔。站点 CDN 没有像 PRTS 那样的硬限制，但也没必要连着轰。
PRELOAD_INTERVAL = 0.1

# 卸载插件时置位，让正在跑的预热自己收尾——线程没法被强杀。
_stop = threading.Event()


def _read(base: Path, name: str) -> dict:
    """读一份映射表；缺文件或坏文件返回空表。"""
    try:
        return json.loads((Path(base) / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


CARD_OFFSET = _read(_MAP_DIR, "card-offset.json")
# 单抽大图用 splashartOffset；与十连卡的 gachaCardOffset 是两套独立取景表。
SINGLE_OFFSET = _read(_MAP_DIR, "splash-single-offset.json")
SPLASH_MAP = _read(_MAP_DIR, "splash-map.json")
LC_MAP = _read(_MAP_DIR, "light-cone-map.json")

_MAPS = (("CARD_OFFSET", "card-offset.json"), ("SINGLE_OFFSET", "splash-single-offset.json"),
         ("SPLASH_MAP", "splash-map.json"), ("LC_MAP", "light-cone-map.json"))


def reload_maps(ui_dir: Path | str | None = None) -> None:
    """从盘上重读四份映射表，刷新模块级常量。

    Args:
        ui_dir: 映射表所在目录，默认随包的 `resources/hsr/ui`；抓取把新表写到别处时传它。

    逐个文件取：给的目录里缺哪份、或那份读不出来，就退回随包的同名文件——运行时映射层
    只可能缺文件（首次部署、拷贝失败），不该因此把整张表清空。

    模块级常量在 import 时读盘，只写文件不刷常量，本进程内的出图会一直用旧映射——
    站点改版后的第一次刷新必须调这个函数。
    """
    base = Path(ui_dir) if ui_dir else _MAP_DIR
    for name, filename in _MAPS:
        globals()[name] = _read(base, filename) or _read(_MAP_DIR, filename)


def _fetch(dest: Path, url: str, minimum: int) -> bool:
    """按星铁的口径下一张图：带站点 UA，跟随运行期联网开关。"""
    return core_assets.download(
        dest,
        url,
        minimum=minimum,
        headers=assets.UA,
        allow_network=assets.STORE.allow_network,
    )


def _card_path(cid: str) -> Path:
    """角色卡面会落在哪：站点收录的进 `splash_site`，其余退回官方方图。"""
    info = SPLASH_MAP.get(cid)
    if info and info.get("file"):
        return assets.STORE.assets_root / "splash_site" / f"{cid}.webp"
    return assets.STORE.assets_root / "portrait" / f"{cid}.png"


def _cone_path(cid: str) -> Path:
    """光锥卡面会落在哪：站点收录的进 `lightcone_site`，其余退回小图标。"""
    info = LC_MAP.get(cid)
    if info and info.get("file"):
        return assets.STORE.assets_root / "lightcone_site" / f"{cid}.webp"
    return assets.STORE.cache_root / "cone_icon" / f"{cid}.png"


def stop() -> None:
    """叫停后台预热。卸载插件时调，循环在下一张之前退出。"""
    _stop.set()


def preload(characters: Iterable[str], cones: Iterable[str]) -> dict[str, int]:
    """把十连要用的角色卡面与光锥小图下载进素材树，供装载后的后台预热。

    Args:
        characters: 角色 id，按预热名单的顺序。
        cones: 光锥 id，按预热名单的顺序。

    Returns:
        `{"character": 新下的角色卡面数, "cone": 新下的光锥卡面数, "failed": 没下到的张数}`；
        已在盘上的不计入。被叫停时返回已经下到的那部分。

    单张失败不抛异常，下次抽到时再试。每张之前先看出图：有人在出图就让路，别和抽卡抢带宽。
    """
    _stop.clear()
    counts = {"character": 0, "cone": 0, "failed": 0}
    plan = (
        ("character", characters, _card_path, portrait),
        ("cone", cones, _cone_path, light_cone),
    )
    for kind, ids, path_of, fetch in plan:
        for cid in ids:
            if _stop.is_set() or not core_assets.wait_until_idle(_stop, timeout=30):
                return counts
            if path_of(cid).is_file():
                continue
            if fetch(cid) is None:
                counts["failed"] += 1
            else:
                counts[kind] += 1
            time.sleep(PRELOAD_INTERVAL)
    return counts


def _open(path: Path) -> Image.Image | None:
    """读一张下载好的图并转成 RGBA，读不出来返回 `None`。"""
    try:
        with Image.open(path) as opened:
            return opened.convert("RGBA")
    except (OSError, ValueError):
        return None


def portrait(cid: str) -> Image.Image | None:
    """站点现网卡面立绘；站点没有的角色退回官方 2048² 方图。

    Args:
        cid: 角色 id。

    Returns:
        立绘；取不到时返回 None。
    """
    cid = str(cid)
    info = SPLASH_MAP.get(cid)
    if info and info.get("file"):
        # 独立目录：早期从 GitHub 源码仓库取的图是 2088²，不能混进站点取景流程。
        dest = assets.STORE.assets_root / "splash_site" / f"{cid}.webp"
        if _fetch(dest, SITE_ASSETS + info["file"], 4096):
            image = _open(dest)
            if image is not None:
                return image

    dest = assets.STORE.assets_root / "portrait" / f"{cid}.png"
    if _fetch(dest, f"{assets.CDN}/image/character_portrait/{cid}.png", 4096):
        return _open(dest)
    return None


def light_cone(cid: str) -> Image.Image | None:
    """站点现网光锥卡面（`lc/small`，53:74）；没有的退回游戏图标。

    Args:
        cid: 光锥 id。

    Returns:
        卡面；取不到时返回 None。
    """
    cid = str(cid)
    info = LC_MAP.get(cid)
    if info and info.get("file"):
        dest = assets.STORE.assets_root / "lightcone_site" / f"{cid}.webp"
        if _fetch(dest, SITE_ASSETS + info["file"], 1024):
            image = _open(dest)
            if image is not None:
                return image
    return assets.STORE.light_cone_icon(cid)


def light_cone_medium(cid: str) -> Image.Image | None:
    """单抽页那张光锥大图（`lc/medium`，450px）。

    战果卡用的是同系列 `lc/small`（150px）；单抽页给的是 `size="medium"`。两个尺寸档是同一张图的
    不同编译产物，不能混用。

    Args:
        cid: 光锥 id。

    Returns:
        卡面；取不到时返回 None。

    只有在单抽大图里用，所以存在 `cache/` 下，删掉只让下一次单抽多等一会儿。
    """
    cid = str(cid)
    info = LC_MAP.get(cid)
    if info and info.get("medium"):
        dest = assets.STORE.cache_root / "lightcone_medium" / f"{cid}.webp"
        if _fetch(dest, SITE_ASSETS + info["medium"], 2048):
            image = _open(dest)
            if image is not None:
                return image
    return light_cone(cid)


def light_cone_path(cid: str) -> str:
    """光锥的命途。

    命途只在站点映射里有，名册的 `LightCone` 不带它。

    Args:
        cid: 光锥 id。

    Returns:
        命途名；映射里没有时返回空串。
    """
    return str(LC_MAP.get(str(cid), {}).get("path", ""))


def fit_cover(art: Image.Image, box_w: int, box_h: int) -> Image.Image:
    """没有取景条目的立绘：整张 cover 进内容框，人物居中且完整。

    站点给每个收录的角色量过 `gachaCardOffset`（窗口指在脸上），这类角色走 `fit_art` 的百分比。
    站点还没收录的新角色没有这份数据，用默认百分比会把窗口取到躯干上。

    Args:
        art: 原立绘。
        box_w: 内容框宽。
        box_h: 内容框高。

    Returns:
        恰好填满内容框的图。
    """
    rotated = art.rotate(ART_ROT, resample=Image.BICUBIC, expand=True)
    scale = max(box_w / rotated.width, box_h / rotated.height)
    w = max(1, int(round(rotated.width * scale)))
    h = max(1, int(round(rotated.height * scale)))
    img = rotated.resize((w, h), Image.LANCZOS)
    layer = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    layer.paste(img, ((box_w - w) // 2, (box_h - h) // 2))
    return layer


def card_layer(art: Image.Image, box_w: int, box_h: int, off: dict | None = None) -> Image.Image:
    """十连卡里的立绘层：有取景条目走站点百分比，没有就 cover 兜底。

    Args:
        art: 原立绘。
        box_w: 内容框宽。
        box_h: 内容框高。
        off: 取景条目，来自站点映射，可为 None。

    Returns:
        裁好的立绘层。
    """
    return fit_art(art, box_w, box_h, off) if off else fit_cover(art, box_w, box_h)


def fit_art(art: Image.Image, box_w: int, box_h: int, off: dict | None = None) -> Image.Image:
    """把立绘按 CSS 的 `width/top/left` 摆进内容框，再反向转 -13°，让卡片斜、人物正。

    不裁 alpha 边：站点只写 `width/top/left`，浏览器按素材原始 1280² 方图的比例算高度，连同透明边
    一起定位；裁掉之后人物会整体偏移。

    Args:
        art: 原立绘。
        box_w: 内容框宽。
        box_h: 内容框高。
        off: 取景条目，来自站点映射，可为 None。

    Returns:
        摆好并转正的立绘层。
    """
    off = off or {}
    w_pct = float(off.get("w", ART_W_DEF))
    t_pct = float(off.get("t", ART_T_DEF))
    l_pct = float(off.get("l", ART_L_DEF))

    aw = max(1, int(round(box_w * w_pct / 100.0)))
    ah = max(1, int(round(aw * art.height / art.width)))
    if off.get("h") not in (None, "auto"):
        ah = max(1, int(round(box_h * float(off["h"]) / 100.0)))
    img = art.resize((aw, ah), Image.LANCZOS)
    rotated = img.rotate(ART_ROT, resample=Image.BICUBIC, expand=True)

    layer = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    left = box_w * l_pct / 100.0 - rotated.width / 2
    top = box_h * t_pct / 100.0 - rotated.height / 2
    left, top = int(round(left)), int(round(top))

    sx0, sy0 = max(0, -left), max(0, -top)
    sx1, sy1 = min(rotated.width, box_w - left), min(rotated.height, box_h - top)
    if sx1 > sx0 and sy1 > sy0:
        piece = rotated.crop((sx0, sy0, sx1, sy1))
        layer.paste(piece, (max(0, left), max(0, top)), piece)
    return layer
