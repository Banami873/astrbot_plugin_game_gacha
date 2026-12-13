"""插件数据目录里的两种图：长期留着的素材，和用完就能丢的中间产物。

一个游戏十连卡上要用的图下载一次能用很久，所以放在 `<data_dir>/assets/<game_id>/`，
清缓存不会把它们删掉。只在单抽大图里用的立绘、按需补下的小图标、出图结果、离线预览图
放在 `<data_dir>/cache/<game_id>/`——前者删掉只是下次单抽多等一会儿，后者只影响下一次
出图的等待时间。

目录名按 `game_id` 分，两个游戏互不覆盖：`assets/ark` 与 `assets/hsr` 各占一棵树。

字体是例外：`<data_dir>/assets/fonts/` 两款游戏共用一份。汉仪旗黑这类字体两边都要，
按游戏分家只会让用户备两份。

另外管两件与下载节奏有关的事，两边都要用：出图期间让后台预热让路（`render_scope` /
`wait_until_idle`），以及给一次出图限定下载时间（`expired`）。判断「这一次出图允不允许再
下载」只看出图那个线程，预热线程永远不受时限约束。

公开：见 `__all__`。
不做什么：不认识某款游戏的素材名，不知道上游地址；`download` 拿不到就返回 `False`，
不抛异常。
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from pathlib import Path

from astrbot.api import logger

from . import net

__all__ = [
    "ASSETS_DIR",
    "CACHE_DIR",
    "FONT_DIR",
    "RENDER_BUDGET",
    "assets_dir",
    "cache_dir",
    "download",
    "expired",
    "font_dir",
    "migrate_tree",
    "render_scope",
    "rendering",
    "wait_until_idle",
]

ASSETS_DIR = "assets"
CACHE_DIR = "cache"
FONT_DIR = "fonts"
# 一次出图最多为下载等这么久。到点用手上已有的图，缺的走占位，剩下的下次抽到再试。
RENDER_BUDGET = 15.0
_LOG = "[astrbot_plugin_game_gacha]"

# 正在出图的次数与等待它的条件变量。预热在两张图之间查这个数，有人出图就先歇着。
_rendering = 0
_idle = threading.Condition()
# 出图那个线程自己的截止时刻。线程局部：预热的下载不该被抽卡的时限掐掉。
_local = threading.local()



def assets_dir(data_dir: Path | str, game_id: str) -> Path:
    """某个游戏长期存放的素材目录。

    Args:
        data_dir: AstrBot 给插件的数据目录。
        game_id: 游戏注册表里的 id，如 `ark` / `hsr`。

    Returns:
        `<data_dir>/assets/<game_id>`，不保证已存在。
    """
    return Path(data_dir) / ASSETS_DIR / str(game_id)


def cache_dir(data_dir: Path | str, game_id: str) -> Path:
    """某个游戏可以随时删掉的中间产物目录。

    Args:
        data_dir: AstrBot 给插件的数据目录。
        game_id: 游戏注册表里的 id。

    Returns:
        `<data_dir>/cache/<game_id>`，不保证已存在。
    """
    return Path(data_dir) / CACHE_DIR / str(game_id)


def font_dir(data_dir: Path | str) -> Path:
    """字体目录，两款游戏共用。

    Args:
        data_dir: AstrBot 给插件的数据目录。

    Returns:
        `<data_dir>/assets/fonts`，不保证已存在。

    下载与用户自备的字体都落这里，渲染层先查这里再退回包内那几份。
    """
    return Path(data_dir) / ASSETS_DIR / FONT_DIR


def download(
    dest: Path | str,
    url: str,
    *,
    minimum: int = 0,
    headers: dict[str, str] | None = None,
    timeout: float = 40,
    attempts: int = 3,
    allow_network: bool = True,
) -> bool:
    """下载一张图到 `dest`，已经有一份够大的就跳过。

    Args:
        dest: 落盘路径；父目录不存在时创建。
        url: 源地址。
        minimum: 少于或等于这么多字节视为失败，防止把错误页当成素材。
        headers: 请求头，由游戏侧给（站点与 CDN 要的不一样）。
        timeout: 单次请求超时秒数。
        attempts: 最多试几次。
        allow_network: 关掉时只认已有文件，不发请求（离线测试与预览工具用）。

    Returns:
        成功或已有可用文件时 `True`；网络错误、内容过短、写不进去都返回 `False`。

    先写 `<文件名>.part` 再替换，避免半截文件被下一次当成缓存命中。出图是锦上添花，
    所以这里不抛异常：调用方拿 `False` 就走降级。

    在 `render_scope` 里调用时受总时限约束：时限一到直接返回 `False`，不再发请求。
    """
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > minimum:
        return True
    if not allow_network or expired():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = net.request_bytes(
            url, headers=headers, timeout=timeout, attempts=attempts
        )
    except net.FetchError:
        return False
    if len(data) <= minimum:
        return False
    try:
        temp = dest.with_suffix(dest.suffix + ".part")
        temp.write_bytes(data)
        temp.replace(dest)
    except OSError:
        return False
    return True


def rendering() -> bool:
    """现在有没有出图在跑。

    Returns:
        有出图在跑时 `True`。
    """
    with _idle:
        return _rendering > 0


@contextmanager
def render_scope(seconds: float = RENDER_BUDGET):
    """一次出图的时间范围：期间预热让路，下载受总时限约束。

    Args:
        seconds: 本次出图允许为下载等多久；0 表示不再下载。

    必须包在真正画图的那段代码外面。时限记在当前线程上，所以预热线程里的下载不受影响；
    「有人出图」是进程级的，两个游戏共用一个计数。

    Yields:
        无。
    """
    global _rendering
    previous = getattr(_local, "deadline", None)
    _local.deadline = time.monotonic() + max(0.0, float(seconds))
    with _idle:
        _rendering += 1
        _idle.notify_all()
    try:
        yield
    finally:
        with _idle:
            _rendering -= 1
            _idle.notify_all()
        _local.deadline = previous


def expired() -> bool:
    """当前线程这一次出图的下载时间用完了没有。

    Returns:
        不在 `render_scope` 里、或还在时限内时 `False`。
    """
    deadline = getattr(_local, "deadline", None)
    return deadline is not None and time.monotonic() >= deadline


def wait_until_idle(stop: threading.Event | None = None, timeout: float = 5.0) -> bool:
    """等到没有出图在跑，给预热用。

    Args:
        stop: 预热自己的停止标志；置位后立刻返回。
        timeout: 单次最长等待秒数。

    Returns:
        `True` 表示可以继续下载；`False` 表示有人在出图、或收到停止标志。

    出图通常不到一秒，所以这里只是让出一小会儿；等不到就返回 `False`，由调用方决定
    是重试还是收尾。
    """
    end = time.monotonic() + max(0.0, float(timeout))
    while True:
        if stop is not None and stop.is_set():
            return False
        with _idle:
            if _rendering == 0:
                return True
            remaining = end - time.monotonic()
            if remaining <= 0:
                return False
            _idle.wait(min(remaining, 0.2))



def migrate_tree(src: Path | str, dst: Path | str) -> int:
    """把旧目录里的文件搬进新目录，搬完删掉搬空的旧目录。

    Args:
        src: 旧目录，不存在时什么都不做。
        dst: 新目录，按需创建。

    Returns:
        真正搬走的文件数；目标已有同名文件的不算，也不覆盖。

    老版本把素材和出图结果混在 `<data_dir>/cache/` 下，升级后第一次装载调这个函数
    搬一次。单个文件搬不动只记一行警告：少一张图会重新下载，不该让插件加载失败。
    """
    src, dst = Path(src), Path(dst)
    if not src.is_dir():
        return 0
    moved = 0
    for item in sorted(src.rglob("*")):
        if not item.is_file():
            continue
        target = dst / item.relative_to(src)
        if target.exists():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            item.replace(target)
            moved += 1
        except OSError as exc:
            logger.warning(f"{_LOG} 素材搬迁失败 {item}：{exc}")
    _prune_empty(src)
    return moved


def _prune_empty(root: Path) -> None:
    """自下而上删掉空目录，删不干净就留着。"""
    for folder in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if folder.is_dir():
            try:
                folder.rmdir()
            except OSError:
                pass
    try:
        root.rmdir()
    except OSError:
        pass
