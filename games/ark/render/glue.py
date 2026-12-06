"""出图的胶水：把抽取结果变成一张 PNG，或什么都不做。

渲染本身（版式、图层、立绘缓存）在 `render/` 的其它模块里；这里只做三件「和运行环境
有关」的事：按配置决定要不要出图、把同步绘制扔进线程、出图失败时安静降级为文字。
降级是规则不是权宜：事务已经提交，画不出来不能让玩家白抽一次。
"""

from __future__ import annotations

import asyncio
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
    items = [card_item(rt, draft) for draft in drafts]
    one = single and len(items) == 1
    try:
        if one:
            image = await asyncio.to_thread(renderer.render_single, items[0])
        else:
            image = await asyncio.to_thread(renderer.render_ten, items)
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

    配置项在外壳上（`enable_image` / `allow_network` / `image_quality`），经 `rt.shell` 取。
    出图关闭或组件加载失败时把 `rt.image_enabled` 置为 False，指令回到纯文字：素材缺失、PIL 装不上、配置写坏都不该让插件加载失败。
    """
    shell = rt.shell
    rt.image_enabled = shell._cfg_bool("enable_image", True)
    if not rt.image_enabled:
        logger.info(f"{_LOG} 出图已关闭，一律文字结果")
        return
    try:
        from . import Assets, PortraitStore, Renderer
    except Exception as exc:  # noqa: BLE001 — 缺 PIL 之类的环境问题不该拖垮插件
        logger.warning(f"{_LOG} 出图组件加载失败，改用文字：{exc}")
        rt.image_enabled = False
        return
    from ....core import assets as assets_module

    asset_root = assets_module.assets_dir(data_dir, "ark")
    out_root = assets_module.cache_dir(data_dir, "ark")
    # 老版本把两套立绘放在 `cache/half`、`cache/art`，与出图结果混在一起。
    for kind in ("half", "art"):
        assets_module.migrate_tree(Path(data_dir) / "cache" / kind, asset_root / kind)
    rt.portraits = PortraitStore(
        asset_root,
        allow_network=shell._cfg_bool("allow_network", True),
        quality=str(shell.config.get("image_quality") or "medium"),
    )
    rt.renderer = Renderer(Assets(), rt.portraits, out_dir=out_root / "render")
    if rt.portraits.allow_network and rt.roster is not None:
        # 全量预热立绘：318 人两套图，600 多次请求，跑十几分钟。
        # 存进实例字段——`asyncio` 只持有 Task 的弱引用，不存引用会在 await 期间被 GC。
        rt._preload_task = asyncio.create_task(preload_portraits(rt))


async def preload_portraits(rt) -> None:
    """后台把全部干员的立绘下载进缓存。

    Args:
        rt: 方舟 runtime，取 `portraits` 与 `roster`。

    预热失败只记日志、不抛异常，抽卡时缺的图会再试一次。318 人两套图共 600 多次请求，跑十几分钟。
    """
    if rt.portraits is None or rt.roster is None:
        return
    characters = list(rt.roster.characters)
    try:
        counts = await asyncio.to_thread(rt.portraits.ensure_many, characters)
    except Exception as exc:  # noqa: BLE001 — 预热失败不影响任何指令
        logger.warning(f"{_LOG} 立绘预热中断：{exc}")
        return
    logger.info(
        f"{_LOG} 立绘预热完成：半身像 {counts.get('half', 0)} 张、"
        f"精一立绘 {counts.get('art', 0)} 张（已缓存的跳过）"
    )
