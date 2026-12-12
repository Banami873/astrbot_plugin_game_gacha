"""字体自动补齐：fonts.json 里带下载地址的字体，缺盘就补。

背景：字体文件全部出库（.gitignore），
fonts.json 链对缺文件已兼容（跳到链尾内置兜底），但新环境部署后中文观感字体全靠兜底。
本模块按 fonts.json 顶层可选的 `"sources"` 字段（`{"文件名": "下载地址"}`）把缺的补回
fonts.json 同目录。

**版权红线**：进库的 fonts.json 只内置开源 / 站点原件直链（思源宋体、HarmonyOS Sans、
hsr-icon、StarRailNeue）；汉仪旗黑 / 润圆不可公开分发，`sources` 键留空字符串，
由用户自己填自备位置。

失败语义：无 url、下载失败、sources 缺失都静默跳过——链尾兜底本来就能跑，
补齐是锦上添花，绝不让它影响装载。逐个串行下载，不并发轰炸源站。
"""

from __future__ import annotations

import asyncio
import json
import urllib.request
from pathlib import Path

from astrbot.api import logger

from .core.settings import Settings

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

UA = {
    "User-Agent": (
        "astrbot-plugin-game-gacha/0.3 "
        "(+https://github.com/Banami873/astrbot_plugin_game_gacha)"
    )
}


def _chain_names(value) -> list[str]:
    """把槽位值展开成文件名列表：字符串是单字体，有序列表是回退链。"""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def collect_missing(fonts_json: Path) -> list[tuple[str, str]]:
    """找出链上引用、盘上缺失、且 sources 里填了地址的字体。

    Args:
        fonts_json: fonts.json 的路径。

    Returns:
        `[(文件名, url)]`；文件读不出、不是字典、
        没有 `sources` 或一个都不缺时返回空列表。

    查找路径：fonts.json 同目录为主，两个游戏还共享 `resources/fonts/`（fonts.json
    上两级再加 `fonts`），那里有也算「有」。`sources` 里空串表示用户自备，静默跳过。
    """
    fonts_json = Path(fonts_json)
    try:
        data = json.loads(fonts_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    sources = data.get("sources")
    if not isinstance(sources, dict):
        return []

    names: list[str] = []
    names.extend(_chain_names(data.get("default")))
    slots = data.get("slots")
    if isinstance(slots, dict):
        for value in slots.values():
            names.extend(_chain_names(value))

    base = fonts_json.parent
    shared = base.parent.parent / "fonts"
    missing: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name in names:
        if not name or name in seen:
            continue
        seen.add(name)
        url = sources.get(name)
        if not isinstance(url, str) or not url.strip():
            continue  # 没填地址（或空串=用户自备）：静默跳过
        if (base / name).exists() or (shared / name).exists():
            continue
        missing.append((name, url.strip()))
    return missing


def download_one(name: str, url: str, dest: Path) -> bool:
    """下载一个字体到 `dest`。

    Args:
        name: 字体文件名；调用方用它记账，本函数不读。
        url: 下载地址。
        dest: 落盘路径，父目录不存在时创建。

    Returns:
        写入成功返回 True；响应为空、网络或磁盘出错时返回 False，不抛异常。

    先写 `.part` 再原子替换：中途失败不会留下半个字体，渲染不会读到坏文件。
    """
    try:
        request = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
        if not body:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(body)
        tmp.replace(dest)
        return True
    except Exception:  # noqa: BLE001 —— 补齐失败不该打断装载
        return False


async def fill(fonts_json: Path) -> str:
    """补齐一个 fonts.json 的缺字。

    Args:
        fonts_json: fonts.json 的路径。

    Returns:
        一行摘要（「已补齐 …」「补齐失败 …」，可用分号连起来）；
        一个都没缺时返回空串。

    逐个串行下载，不并发请求源站。单个下载失败只写进摘要，
    不抛异常——链尾有内置兜底，补齐只是让中文观感更好。
    """
    missing = collect_missing(fonts_json)
    if not missing:
        return ""
    done: list[str] = []
    failed: list[str] = []
    base = Path(fonts_json).parent
    for name, url in missing:
        ok = await asyncio.to_thread(download_one, name, url, base / name)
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
        rt: 游戏运行时，读它的 `image_enabled`、`shell` 与类属性 `FONTS_JSON`。

    Returns:
        无返回值；条件不满足时什么都不做。

    条件是出图开着（字体只给渲染用）、允许联网、运行时声明了自己的 `FONTS_JSON`。
    任务引用挂在 `rt._font_task` 上防 GC。
    """
    if not getattr(rt, "image_enabled", False):
        return
    shell = getattr(rt, "shell", None)
    if shell is None or not Settings.of(shell).allow_network:
        return
    fonts_json = getattr(rt, "FONTS_JSON", None)
    if fonts_json is None:
        return

    async def _run() -> None:
        """下载并记录这一轮的补齐结果，异常只记 warning。"""
        try:
            summary = await fill(fonts_json)
        except Exception as exc:  # noqa: BLE001 —— 补齐失败不影响任何功能
            logger.warning(f"{_LOG} 字体补齐异常：{type(exc).__name__}: {exc}")
            return
        if summary:
            logger.info(f"{_LOG} 字体补齐：{summary}")

    rt._font_task = asyncio.get_running_loop().create_task(_run())
