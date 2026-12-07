"""立绘的下载、验图与缓存。

两套图，来源不同：

- **半身像**（十连卡内）：`https://torappu.prts.wiki/assets/char_portrait/<char_id>_1.png`，
  180×360，按 `char_id` 直连——不用中文名匹配，也就不会因为「浊心斯卡蒂」这类异格名查不到。
- **精一立绘**（单抽大图）：PRTS media 的 `立绘_<中文名>_1.png`，走 MediaWiki 的缩略图
  路径取按画质档位缩过的版本（原图 2000px 以上，全量下载太大）。

两套图落在两棵树里：半身像十连每次都用，进 `assets/`；精一立绘只有单抽大图用、318 张
168 MB，进 `cache/`，用到才下。**立绘不进插件包**：318 人两套图 100 MB 量级，随包分发
不现实。预热由 `glue.py` 起，只下十连要用的半身像；抽到时若还没下到就当场取一次，取不到
返回 `None`，由绘制层画占位。

PRTS 有 WAF：请求要带完整浏览器头，并且 **≤1 次/秒**——联调时连发四个请求全部被挡成空响应。
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Iterable, Sequence

from PIL import Image

from ....core import assets as assets_module
from ....core import net as net_module

KIND_HALF = "half"
KIND_ART = "art"

HALF_URL = "https://torappu.prts.wiki/assets/char_portrait/{char_id}_1.png"
ART_NAME = "立绘_{name}_1.png"
MEDIA_BASE = "https://media.prts.wiki"

# 画质档位 → 精一立绘的缩略图宽度。单抽立绘高 = 画布高 × 1.2 ≈ 691px，800 足够。
# 键与 `_conf_schema.json` 的 options 一致（中文只在面板的 labels 里）。
QUALITY_WIDTHS: dict[str, int] = {"high": 1024, "medium": 800, "low": 640}
DEFAULT_QUALITY = "medium"

# PRTS 的 WAF 认浏览器头。只带 UA 会 403。
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Sec-Fetch-Dest": "image",
    "Sec-Fetch-Mode": "no-cors",
    "Sec-Fetch-Site": "same-site",
    "Referer": "https://prts.wiki/",
}

# 两次请求之间的最小间隔。模块级共享，后台预热与抽卡时的临时下载不会互相踩。
MIN_INTERVAL = 1.0
_throttle_lock = threading.Lock()
_last_request_at = 0.0


def _throttle() -> None:
    """保证任意两次下载至少隔 `MIN_INTERVAL` 秒，间隔是模块级的，后台预热与抽卡时的临时下载共用。"""
    global _last_request_at
    with _throttle_lock:
        wait = MIN_INTERVAL - (time.monotonic() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.monotonic()


def media_url(filename: str) -> str:
    """拼 PRTS media 上的原图地址。

    Args:
        filename: media 上的文件名，如 `立绘_<中文名>_1.png`。

    Returns:
        完整 URL，路径按文件名的 md5 取首字符与前两位分两级目录，文件名做 URL 编码。
    """
    digest = hashlib.md5(filename.encode("utf-8")).hexdigest()
    quoted = urllib.parse.quote(filename, safe="")
    return f"{MEDIA_BASE}/{digest[0]}/{digest[:2]}/{quoted}"


def media_thumb_url(filename: str, width: int) -> str:
    """拼 PRTS media 上的缩略图地址。

    Args:
        filename: media 上的原图文件名。
        width: 缩略图宽度，取 `QUALITY_WIDTHS` 里的档位值。

    Returns:
        完整 URL，与 `media_url` 同样按 md5 分两级目录，末尾再拼 `<width>px-<文件名>`。

    原图常在 2000px 以上，全量下载太大，走缩略图路径取缩过的版本。
    """
    digest = hashlib.md5(filename.encode("utf-8")).hexdigest()
    quoted = urllib.parse.quote(filename, safe="")
    return f"{MEDIA_BASE}/thumb/{digest[0]}/{digest[:2]}/{quoted}/{width}px-{quoted}"


class PortraitStore:
    """两套立绘的磁盘缓存：半身像在 `assets/half/`，精一立绘在 `cache/art/`。

    Args:
        asset_root: 长期素材根目录（十连用），写图时才创建。
        cache_root: 可以随时删的根目录（单抽大图用）；不给时与 `asset_root` 是同一个。
        allow_network: 是否允许下载；False 时只读已缓存的文件。
        quality: 画质档位，取 `QUALITY_WIDTHS` 的键，未知值按 `DEFAULT_QUALITY` 处理。
        timeout: 单次请求的超时秒数。
    """

    def __init__(
        self,
        asset_root: Path | str,
        cache_root: Path | str | None = None,
        *,
        allow_network: bool = True,
        quality: str = DEFAULT_QUALITY,
        timeout: int = 30,
    ):
        """记下配置，失败计数与停止标志初始为空。"""
        self.root = Path(asset_root)
        self.cache_root = Path(cache_root) if cache_root is not None else self.root
        self.allow_network = allow_network
        self.quality = quality if quality in QUALITY_WIDTHS else DEFAULT_QUALITY
        self.timeout = timeout
        self.failures: dict[str, int] = {}
        # 卸载插件时置位，让正在跑的预热尽快收尾——线程没法被强杀，只能让循环自己退出，
        # 否则重载插件要等它把 600 多张图下完。
        self._stop = threading.Event()

    def stop(self) -> None:
        """叫停后台预热。

        预热循环每处理完一个干员检查一次停止标志，所以最多再等当前这一次请求发出、返回。线程不能被强杀，只能让循环自己退出；不置这个标志，重载插件要等它把六百多张图下完。
        """
        self._stop.set()

    # ---- 对外 ------------------------------------------------------------

    def half(self, character) -> Image.Image | None:
        """取十连用的半身像。

        Args:
            character: 有 `char_id` 属性的干员对象，`char_id` 拼进 `HALF_URL`。

        Returns:
            180×360 的半身像；本机没有缓存且不允许下载、或下载失败时返回 `None`。
        """
        return self._get(
            KIND_HALF,
            str(getattr(character, "char_id", "") or ""),
            lambda char_id: HALF_URL.format(char_id=char_id),
        )

    def art(self, character) -> Image.Image | None:
        """取单抽用的精一立绘。

        Args:
            character: 有 `char_id` 与 `name` 属性的干员对象；`name` 为空时返回 `None`。

        Returns:
            按画质档位缩过的立绘；没有缓存且下载失败时返回 `None`。

        文件名用中文名拼成 `立绘_<中文名>_1.png`，与半身像按 `char_id` 直连的取法不同。
        """
        name = str(getattr(character, "name", "") or "").strip()
        if not name:
            return None
        width = QUALITY_WIDTHS[self.quality]
        return self._get(
            KIND_ART,
            str(getattr(character, "char_id", "") or ""),
            lambda _char_id: media_thumb_url(ART_NAME.format(name=name), width),
        )

    def ensure_many(
        self, characters: Iterable, kinds: Sequence[str] = (KIND_HALF, KIND_ART)
    ) -> dict[str, int]:
        """把一批干员的立绘下载进缓存，供初始化后的后台预热。

        Args:
            characters: 干员对象序列，每个需要 `char_id`，精一立绘还要 `name`。
            kinds: 要预热的种类，取 `KIND_HALF` / `KIND_ART`；默认两种都下。

        Returns:
            `{种类: 本次新下载的张数}`，已在缓存里的不计入；不允许下载时第一次尝试后即返回。

        单个干员失败只累加 `failures`，不抛异常——下次抽到他时还会再试一次。每换一个人之前
        先看出图：有人在出图就让路，别和抽卡抢 PRTS 那一秒一次的额度。
        """
        downloaded = {kind: 0 for kind in kinds}
        for character in characters:
            if self._stop.is_set():
                break
            if not assets_module.wait_until_idle(self._stop, timeout=30):
                break
            for kind in kinds:
                if self.available(kind, character):
                    continue
                image = self.half(character) if kind == KIND_HALF else self.art(character)
                if image is not None:
                    downloaded[kind] += 1
                if not self.allow_network:
                    return downloaded
        return downloaded

    def available(self, kind: str, character) -> bool:
        """判断某种立绘是否已在缓存里。

        Args:
            kind: `KIND_HALF` 或 `KIND_ART`。
            character: 有 `char_id` 属性的干员对象。

        Returns:
            文件存在且大小大于 0 返回 True；`char_id` 为空、文件缺失或文件为空返回 False。

        只查文件不读图，文件在但坏掉的情况由 `_get` 发现并重下。
        """
        path = self._path(kind, str(getattr(character, "char_id", "") or ""))
        return path is not None and path.is_file() and path.stat().st_size > 0

    # ---- 内部 ------------------------------------------------------------

    def _path(self, kind: str, char_id: str) -> Path | None:
        """按种类与 `char_id` 拼缓存路径，`char_id` 为空时返回 `None`。

        半身像进长期素材树，精一立绘进可以随时删的那棵：十连每张都要半身像，单抽才用大图。
        """
        if not char_id:
            return None
        base = self.root if kind == KIND_HALF else self.cache_root
        return base / kind / f"{char_id}.png"

    def _get(self, kind: str, char_id: str, url_of) -> Image.Image | None:
        """取一张立绘：先读缓存，缺失或坏掉再下载并写回磁盘。

        Args:
            kind: `KIND_HALF` 或 `KIND_ART`。
            char_id: 干员 id；为空时直接返回 `None`。
            url_of: 由 `char_id` 得到下载地址的函数。

        Returns:
            转成 RGBA 的立绘；没有缓存且不允许下载、下载失败、解不出图时返回 `None`。

        缓存文件读不出来就删掉重下，一张下到一半的图不能永久生效。
        """
        path = self._path(kind, char_id)
        if path is None:
            return None
        if path.is_file():
            cached = self._open(path)
            if cached is not None:
                return cached
            # 坏缓存（下到一半被切断、磁盘写坏）：删掉重下，别让一次坏文件永久生效。
            self._discard(path)
        if not self.allow_network:
            return None
        data = self._download(url_of(char_id))
        if data is None:
            return None
        image = self._decode(data)
        if image is None:
            return None
        self._store(path, data)
        return image

    def _open(self, path: Path) -> Image.Image | None:
        """读磁盘上的缓存图，读不出来返回 `None`。"""
        try:
            with Image.open(path) as opened:
                opened.load()
                return opened.convert("RGBA")
        except (OSError, ValueError):
            return None

    @staticmethod
    def _decode(data: bytes) -> Image.Image | None:
        """把下载到的字节解成 RGBA 图，解不出来返回 `None`。"""
        try:
            from io import BytesIO

            with Image.open(BytesIO(data)) as opened:
                opened.load()
                return opened.convert("RGBA")
        except (OSError, ValueError):
            return None

    def _download(self, url: str) -> bytes | None:
        """带浏览器头、限速地取一次 URL，网络错误、HTTP 错误或空响应返回 `None` 并记一次失败。

        WAF 会把请求挡成空响应，所以空响应同样算失败。这一次出图的下载时间用完了就直接
        返回 `None`，不再发请求——抽卡已经入账，不能为了补一张图把消息卡住。

        请求本身走 `core/net.py`；节流与失败计数留在这里，它们跟「这张图值不值得再试」
        有关，不属于通用网络层。
        """
        if assets_module.expired():
            return None
        _throttle()
        try:
            data = net_module.request_bytes(
                url, headers=HEADERS, timeout=self.timeout
            )
        except net_module.FetchError:
            self._note_failure(url)
            return None
        if not data:
            self._note_failure(url)
            return None
        return data

    def _note_failure(self, url: str) -> None:
        """按 URL 末尾的文件名累加该地址的失败次数。"""
        key = url.rsplit("/", 1)[-1]
        self.failures[key] = self.failures.get(key, 0) + 1

    @staticmethod
    def _discard(path: Path) -> None:
        """删掉坏掉的缓存文件；删不掉时忽略错误。"""
        try:
            path.unlink()
        except OSError:
            pass

    @staticmethod
    def _store(path: Path, data: bytes) -> None:
        """把下载到的字节写入缓存，先写临时文件再 `os.replace`。

        Args:
            path: 目标缓存路径，父目录不存在时创建。
            data: 下载到的图片字节。

        写不进去只忽略错误，不影响本次出图——图已经解出来了。中途断电不会留下半张图被当成好缓存。
        """
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".part")
            temp.write_bytes(data)
            os.replace(temp, path)
        except OSError:
            # 缓存写不进去不影响本次出图：图已经解出来了。
            pass
