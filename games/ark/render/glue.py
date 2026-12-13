"""出图的胶水：把抽取结果变成一张 PNG，或什么都不做。

渲染本身（版式、图层、立绘缓存）在 `render/` 的其它模块里；这里只做三件「和运行环境
有关」的事：按配置决定要不要出图、把同步绘制扔进线程、出图失败时安静降级为文字。
降级是规则不是权宜：事务已经提交，画不出来不能让玩家白抽一次。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from astrbot.api import logger

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"


def card_item(rt, draft) -> object:
    """把一条抽取结果变成渲染层的 `CardItem`。

    Args:
        rt: 方舟 runtime，从这里取 `roster`。
        draft: 一条抽取结果，需有 `char_id` / `name` / `star`。

    Returns:
        补好展示字段的 `CardItem`；干员字典里查不到这个人时职业、英文名、阵营留空。

    `CardItem` 在函数内导入，避免与 `render/__init__` 形成加载环；渲染层不回查字典，展示字段只能在这里补。
    """
    from . import CardItem

    character = rt.roster.get(draft.char_id) if rt.roster else None
    return CardItem(
        char_id=draft.char_id,
        name=draft.name,
        star=draft.star,
        profession=character.profession if character else "",
        name_en=character.name_en if character else "",
        camp=character.camp if character else "",
    )


def _draw(method, items, budget):
    """在出图线程里开一次下载预算，再调用绘制方法。

    Args:
        method: `Renderer` 上的绘制方法。
        items: 传给它的一批卡面条目。
        budget: 本次出图允许为下载等多少秒，由调用方从配置读入。

    Returns:
        画好的图。

    预算记在当前线程上，而下载就发生在这个线程里——在事件循环那边开预算管不着出图线程。
    """
    from ....core import assets as assets_module

    with assets_module.render_scope(seconds=budget):
        return method(items)


async def render_result_image(rt, drafts, *, single: bool) -> Path | None:
    """出一张结果图，失败时返回 `None`。

    Args:
        rt: 方舟 runtime，取 `renderer` 与 `image_enabled`。
        drafts: 本次抽取结果，十连按顺序画成一排。
        single: 是否走单抽版式；只在结果恰好一条时生效，其余都按十连画。

    Returns:
        存好的图片路径；出图关闭、绘制器不存在、绘制或保存抛异常时返回 `None`。

    渲染是同步 CPU 操作（十连要解 10 张立绘、叠十几层），必须放进线程；在事件循环里直接 await 会卡住整个 AstrBot。
    返回 `None` 时调用方降级为文字——抽卡事务已经提交，画不出来不能让玩家白抽一次。
    """
    renderer = getattr(rt, "renderer", None)
    if renderer is None or not getattr(rt, "image_enabled", False):
        return None
    from ....core.settings import Settings

    items = [card_item(rt, draft) for draft in drafts]
    one = single and len(items) == 1
    budget = Settings.of(getattr(rt, "shell", None)).render_budget
    try:
        if one:
            image = await asyncio.to_thread(_draw, renderer.render_single, items[0], budget)
        else:
            image = await asyncio.to_thread(_draw, renderer.render_ten, items, budget)
        path = await asyncio.to_thread(
            renderer.save, image, prefix="single" if one else "ten"
        )
    except Exception as exc:  # noqa: BLE001 — 画不出来不能回滚已入账的抽卡
        logger.warning(f"{_LOG} 出图失败，降级为文字：{exc}")
        return None
    prune_images(path.parent)
    return path


def prune_images(folder: Path, keep: int = 40) -> None:
    """只留最近的结果图，多出来的删掉。

    Args:
        folder: 结果图所在目录。
        keep: 保留张数，按修改时间从新到旧数，默认 40。

    历史图没人会看，攒着只会让数据目录变胖。只统计目录下的 `*.png`，删不掉的文件忽略错误。
    """
    try:
        files = sorted(
            folder.glob("*.png"), key=lambda item: item.stat().st_mtime, reverse=True
        )
        for stale in files[keep:]:
            stale.unlink(missing_ok=True)
    except OSError:
        pass


def setup_renderer(rt, data_dir: Path) -> None:
    """按配置建绘制器与立绘缓存，需要时起后台预热。

    Args:
        rt: 方舟 runtime，绘制器与缓存挂在它上面。
        data_dir: 插件数据目录。两套立绘长期放在它下面的 `assets/ark/`，出图结果放
            `cache/ark/render/`。

    配置项经 `Settings.of(rt.shell)` 取（`enable_image` / `allow_network` / `image_quality`）。
    出图关闭或组件加载失败时把 `rt.image_enabled` 置为 False，指令回到纯文字：素材缺失、PIL 装不上、配置写坏都不该让插件加载失败。
    """
    from ....core.settings import Settings

    shell = rt.shell
    settings = Settings.of(shell)
    rt.image_enabled = settings.enable_image
    if not rt.image_enabled:
        logger.info(f"{_LOG} 出图已关闭，一律文字结果")
        return
    try:
        from . import Assets, PortraitStore, Renderer
        from .portraits import KIND_HALF
    except Exception as exc:  # noqa: BLE001 — 缺 PIL 之类的环境问题不该拖垮插件
        logger.warning(f"{_LOG} 出图组件加载失败，改用文字：{exc}")
        rt.image_enabled = False
        return
    from ....core import assets as assets_module

    asset_root = assets_module.assets_dir(data_dir, "ark")
    out_root = assets_module.cache_dir(data_dir, "ark")
    # 老版本把两套立绘都放在 `cache/` 下，与出图结果混在一起。
    assets_module.migrate_tree(Path(data_dir) / "cache" / "half", asset_root / "half")
    # 再早一版把精一立绘留在 assets/ 里；它只有单抽大图用，搬到 cache/ 去，不重下。
    assets_module.migrate_tree(asset_root / "art", out_root / "art")
    rt.portraits = PortraitStore(
        asset_root,
        out_root,
        allow_network=settings.allow_network,
        quality=settings.image_quality,
    )
    rt.renderer = Renderer(
        Assets(data_dir=data_dir), rt.portraits, out_dir=out_root / "render"
    )
    start_preload(rt)


def start_preload(rt) -> None:
    """起一轮后台预热；已经在跑就不重复起。

    Args:
        rt: 方舟 runtime，取 `portraits` 与预热名单。

    装载时调用一次，每次数据更新完再调一次：已下过的图会跳过，实际只下新来的。
    存进实例字段——`asyncio` 只持有 Task 的弱引用，不存引用会在 await 期间被 GC。
    """
    portraits = getattr(rt, "portraits", None)
    if portraits is None or not portraits.allow_network:
        return
    task = getattr(rt, "_preload_task", None)
    if task is not None and not task.done():
        return
    rt._preload_task = asyncio.create_task(preload_portraits(rt))


async def preload_portraits(rt) -> None:
    """后台把十连要用的立绘下载进素材树。

    Args:
        rt: 方舟 runtime，取 `portraits`、`roster` 与预热名单。

    名单由 `runtime.preload_targets()` 给：当期池能出的在前，历史池按配置跟在后面。
    一轮跑完对没下到的补试一轮——WAF 偶尔把请求挡成空响应，一次失败不代表这张图没有。
    失败只记日志，不抛异常，抽卡时缺的图会再试一次。
    """
    if rt.portraits is None or rt.roster is None:
        return
    targets = getattr(rt, "preload_targets", None)
    ids = targets() if callable(targets) else ()
    characters = [rt.roster.get(char_id) for char_id in ids]
    characters = [c for c in characters if c is not None]
    if not characters:
        return
    started = time.monotonic()
    try:
        counts = await asyncio.to_thread(
            rt.portraits.ensure_many, characters, (KIND_HALF,)
        )
        if rt.portraits.failures:
            counts_retry = await asyncio.to_thread(
                rt.portraits.ensure_many, characters, (KIND_HALF,)
            )
            counts[KIND_HALF] += counts_retry.get(KIND_HALF, 0)
    except Exception as exc:  # noqa: BLE001 — 预热失败不影响任何指令
        logger.warning(f"{_LOG} 立绘预热中断：{exc}")
        return
    spent = time.monotonic() - started
    logger.info(
        f"{_LOG} 立绘预热完成：半身像 {counts.get(KIND_HALF, 0)} 张、"
        f"失败 {len(rt.portraits.failures)} 张、用时 {spent:.0f} 秒（已缓存的跳过）"
    )
