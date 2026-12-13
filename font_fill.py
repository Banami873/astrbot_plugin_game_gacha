"""字体自动补齐：fonts.json 里有地址的字体，缺什么补什么，落在运行时目录。

背景：字体文件全部出库（`.gitignore` 收掉 `*.ttf` / `*.otf` / `*.woff2`），插件目录随包
只读，所以字体和素材、快照一样落 `<data>/assets/fonts/`——两款游戏共用一个目录，汉仪旗黑
这种两边都要的字体只备一份。老版本把字体下到了包内，装载时拷进运行时目录一次，之后只往
运行时目录写。

**版权红线**：进库的 fonts.json 只内置开源 / 站点原件直链（思源宋体、HarmonyOS Sans、
hsr-icon、StarRail 系列）；汉仪旗黑 / 润圆是商业字体，`sources` 键留空字符串，由用户自备
到 `<data>/assets/fonts/`，装载时记一条 info 说清路径。

失败语义：无 url、下载失败、sources 缺失都静默跳过——渲染层链尾本来就有兜底，补齐是锦上
添花，绝不让它影响装载。逐个串行下载，不并发轰炸源站。

校验：落盘后先看文件头是不是字体（sfnt / woff2 魔数），不是就删掉。源站回 404 页面时
拿到的是一段 HTML，当成字体写下去比不写更糟：渲染层打不开只会安静跳到兜底，而文件占着
名字，下次装载也不会再试。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from astrbot.api import logger

from .core import assets as core_assets
from .core.settings import Settings

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

UA = {
    "User-Agent": (
        "astrbot-plugin-game-gacha/0.3 "
        "(+https://github.com/Banami873/astrbot_plugin_game_gacha)"
    )
}

# sfnt（otf / ttf / ttc）与 woff2 的文件头。小于这个数的一定不是字体。
_SFNT_HEADS = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf")
_WOFF2_HEAD = b"wOF2"
_MIN_BYTES = 1024


def layer(data_dir: Path | str) -> Path:
    """运行时字体目录。

    Args:
        data_dir: 插件数据目录。

    Returns:
        `<data_dir>/assets/fonts`，不保证已存在。
    """
    return core_assets.font_dir(data_dir)


def package_dirs(fonts_json: Path | str) -> list[Path]:
    """包内可能放字体的目录。

    Args:
        fonts_json: fonts.json 的路径。

    Returns:
        `[fonts.json 同目录, 两款游戏共享的 resources/fonts/]`。

    方舟的字体在 `resources/ark/fonts/`，星铁的写在 `resources/hsr/ui/`，两边都可以把字体
    放进共享的 `resources/fonts/`——汉仪旗黑就是共用一份。
    """
    base = Path(fonts_json).parent
    return [base, base.parent.parent / "fonts"]


def _chain_names(value) -> list[str]:
    """把槽位值展开成文件名列表：字符串是单字体，有序列表是回退链。"""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def _referenced(fonts_json: Path | str) -> list[str]:
    """fonts.json 里链上引用到的字体文件名，按出现顺序去重。

    Args:
        fonts_json: fonts.json 的路径。

    Returns:
        文件名列表；文件读不出、不是字典时返回空列表。
    """
    try:
        data = json.loads(Path(fonts_json).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    names: list[str] = []
    seen: set[str] = set()
    for value in [data.get("default"), *(data.get("slots") or {}).values()]:
        for name in _chain_names(value):
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    return names


def _sources(fonts_json: Path | str) -> dict[str, str]:
    """fonts.json 的 `sources`：文件名 → 下载地址，空串表示用户自备。"""
    try:
        data = json.loads(Path(fonts_json).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    raw = data.get("sources")
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value).strip() for key, value in raw.items()}


def _on_disk(name: str, fonts_json: Path | str, data_dir: Path | str | None) -> bool:
    """字体在运行时目录或包内任一处存在就算有。"""
    bases = ([layer(data_dir)] if data_dir else []) + package_dirs(fonts_json)
    return any((base / name).is_file() for base in bases)


def collect_missing(
    fonts_json: Path | str, data_dir: Path | str | None = None
) -> list[tuple[str, str]]:
    """找出链上引用、盘上缺失、且 sources 里填了地址的字体。

    Args:
        fonts_json: fonts.json 的路径。
        data_dir: 插件数据目录；给了就连运行时字体目录一起算「已有」。

    Returns:
        `[(文件名, url)]`；文件读不出、不是字典、没有 `sources` 或一个都不缺时返回空列表。

    `sources` 里空串表示用户自备，静默跳过——汉仪那两款就是这个走法。
    """
    sources = _sources(fonts_json)
    missing: list[tuple[str, str]] = []
    for name in _referenced(fonts_json):
        url = sources.get(name)
        if not url:
            continue
        if _on_disk(name, fonts_json, data_dir):
            continue
        missing.append((name, url))
    return missing


def self_supplied(
    fonts_json: Path | str, data_dir: Path | str | None = None
) -> list[str]:
    """链上引用、`sources` 留空、盘上确实没有的字体。

    Args:
        fonts_json: fonts.json 的路径。
        data_dir: 插件数据目录。

    Returns:
        文件名列表。装载时据此记一条 info，告诉用户自备文件该放哪儿。
    """
    sources = _sources(fonts_json)
    return [
        name
        for name in _referenced(fonts_json)
        if not sources.get(name) and not _on_disk(name, fonts_json, data_dir)
    ]


def seed(fonts_json: Path | str, data_dir: Path | str | None) -> int:
    """把包内已有的字体拷进运行时目录。

    Args:
        fonts_json: fonts.json 的路径。
        data_dir: 插件数据目录；None 时什么都不做。

    Returns:
        拷过去的文件数。

    老版本把字体下在包内，升级后运行时目录是空的。这里只拷链上引用到的名字，不整目录搬：
    包内目录还可能是只读的，搬不动就静默跳过，渲染层照样能读到包内那份。拷过去一律用
    copyfile 而不是 move——包内那份仍要留着当兜底。
    """
    if data_dir is None:
        return 0
    target_dir = layer(data_dir)
    copied = 0
    for name in _referenced(fonts_json):
        target = target_dir / name
        if target.is_file():
            continue
        for base in package_dirs(fonts_json):
            source = base / name
            if not source.is_file():
                continue
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())
                copied += 1
            except OSError:
                pass
            break
    return copied


def looks_like_font(head: bytes) -> bool:
    """文件头是不是字体。

    Args:
        head: 文件开头的若干字节，至少四个。

    Returns:
        otf / ttf / ttc / woff2 返回 True，其余（HTML 错误页、代理页、空文件）返回 False。
    """
    return head[:4] in _SFNT_HEADS or head[:4] == _WOFF2_HEAD


def download_one(name: str, url: str, dest: Path) -> bool:
    """下载一个字体到 `dest`。

    Args:
        name: 字体文件名；调用方用它记账，本函数不读。
        url: 下载地址。
        dest: 落盘路径，父目录不存在时创建。

    Returns:
        写入成功返回 True；网络出错、内容不是字体时返回 False，不抛异常。

    落盘由 `core.assets.download` 负责（带重试、先写 `.part` 再原子替换）。回来之后再看
    文件头：不是字体就删掉，免得一个 404 页面长期占着文件名，让后续装载以为已经补齐。
    """
    try:
        ok = core_assets.download(
            dest, url, minimum=_MIN_BYTES, headers=UA, timeout=60, attempts=2
        )
        if not ok:
            return False
        head = Path(dest).read_bytes()[:4]
        if looks_like_font(head):
            return True
        Path(dest).unlink(missing_ok=True)
        logger.warning(f"{_LOG} 字体 {name} 下载到的不是字体文件，已丢弃：{url}")
        return False
    except OSError:  # noqa: BLE001 —— 补齐失败不该打断装载
        return False


async def fill(fonts_json: Path | str, data_dir: Path | str | None = None) -> str:
    """补齐一个 fonts.json 的缺字。

    Args:
        fonts_json: fonts.json 的路径。
        data_dir: 插件数据目录；下载落 `assets/fonts/`。None 时退回 fonts.json 同目录，
            只给命令行工具用。

    Returns:
        一行摘要（「已补齐 …」「补齐失败 …」，可用分号连起来）；一个都没缺时返回空串。

    逐个串行下载，不并发请求源站。单个下载失败只写进摘要，不抛异常——链尾有兜底，
    补齐只是让中文观感更好。
    """
    missing = collect_missing(fonts_json, data_dir)
    if not missing:
        return ""
    dest_dir = layer(data_dir) if data_dir else Path(fonts_json).parent
    done: list[str] = []
    failed: list[str] = []
    for name, url in missing:
        ok = await asyncio.to_thread(download_one, name, url, dest_dir / name)
        (done if ok else failed).append(name)
    parts = []
    if done:
        parts.append("已补齐 " + "、".join(done))
    if failed:
        parts.append("补齐失败 " + "、".join(failed))
    return "；".join(parts)


def schedule(rt) -> None:
    """运行时装载尾部调用：满足条件就起后台补齐任务。

    Args:
        rt: 游戏运行时，读它的 `image_enabled`、`shell`、`data_dir` 与类属性 `FONTS_JSON`。

    Returns:
        无返回值；条件不满足时什么都不做。

    条件是出图开着（字体只给渲染用）、允许联网、运行时声明了自己的 `FONTS_JSON` 且已经
    拿到了数据目录。任务引用挂在 `rt._font_task` 上防 GC。

    补齐只对下次装载生效：渲染层按（槽位, 字号）缓存已装好的字体，本次运行不会重装。
    """
    if not getattr(rt, "image_enabled", False):
        return
    shell = getattr(rt, "shell", None)
    if shell is None or not Settings.of(shell).allow_network:
        return
    fonts_json = getattr(rt, "FONTS_JSON", None)
    if fonts_json is None:
        return
    data_dir = getattr(rt, "data_dir", None)
    if data_dir is None:
        return

    async def _run() -> None:
        """拷贝、下载、提示自备，异常只记 warning。"""
        try:
            copied = await asyncio.to_thread(seed, fonts_json, data_dir)
            if copied:
                logger.info(f"{_LOG} 包内字体已拷进运行时目录：{copied} 个")
            summary = await fill(fonts_json, data_dir)
            if summary:
                logger.info(f"{_LOG} 字体补齐：{summary}")
            pending = self_supplied(fonts_json, data_dir)
            if pending:
                logger.info(
                    f"{_LOG} 字体 "
                    + "、".join(pending)
                    + f" 未提供，出图用链上后一套字体；自备请放 {layer(data_dir)}"
                )
        except Exception as exc:  # noqa: BLE001 —— 补齐失败不影响任何功能
            logger.warning(f"{_LOG} 字体补齐异常：{type(exc).__name__}: {exc}")

    rt._font_task = asyncio.get_running_loop().create_task(_run())
