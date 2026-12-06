"""插件数据目录里的两种图：长期留着的素材，和用完就能丢的中间产物。

一个游戏的立绘、卡面、光锥图下载一次能用很久，重下要几分钟到十几分钟，所以放在
`<data_dir>/assets/<game_id>/`，清缓存不会把它们删掉。出图结果、按需补下的小图标、
离线预览图放在 `<data_dir>/cache/<game_id>/`，删掉只影响下一次出图的等待时间。

目录名按 `game_id` 分，两个游戏互不覆盖：`assets/ark` 与 `assets/hsr` 各占一棵树。

公开：见 `__all__`。
不做什么：不认识某款游戏的素材名，不知道上游地址；`download` 拿不到就返回 `False`，
不抛异常。
"""

from __future__ import annotations

from pathlib import Path

from astrbot.api import logger

from . import net

__all__ = [
    "ASSETS_DIR",
    "CACHE_DIR",
    "assets_dir",
    "cache_dir",
    "download",
    "migrate_tree",
]

ASSETS_DIR = "assets"
CACHE_DIR = "cache"
_LOG = "[astrbot_plugin_game_gacha]"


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
    """
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > minimum:
        return True
    if not allow_network:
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
