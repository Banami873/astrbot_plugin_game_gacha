"""星铁的两个检查点：卡池与名册、站点素材映射。

公开：见 `__all__`。
不做什么：不解析上游格式、不写文案；热重载由运行时传回调进来。
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable

from .parse import (
    collect,
)
from .site import (
    check_site,
)
from .snapshot import (
    check_structure,
    load_json,
    merge_rules,
    without_timestamp,
    write_json,
)

# ---- 运行时检查点：卡池与名册 --------------------------------------------


def _load_current(pools_path: Path, roster_path: Path) -> tuple[dict | None, dict | None]:
    """读盘上现有数据；缺文件 / 坏文件都按「无」处理——那是首次部署。"""
    try:
        pools = load_json(pools_path)
    except (OSError, ValueError):
        pools = None
    try:
        roster = load_json(roster_path)
    except (OSError, ValueError):
        roster = None
    return pools, roster




def refresh_pools(
    resource_dir: Path,
    *,
    reload_data: Callable[[], None],
    write_dir: Path | None = None,
) -> str:
    """卡池与名册的检查点。

    写盘成功后调 `reload_data` 热重载。全量抓取就是检查本身（wiki 没有廉价信号），所以「无更新」
    也要付出一次抓取的代价——这就是配置提示里说检查频率别配太密的原因。

    Args:
        resource_dir: 当前读的那一层（随包基线或运行时覆盖层），用来比对「有没有更新」。
        reload_data: 写盘成功后调用的热重载函数，由运行时提供。
        write_dir: 写到哪一层；None 表示写 `resource_dir`（命令行重建包内基线时的行为）。
            插件运行时传 `<data>/assets/hsr/snapshot/`，包内保持只读。

    Returns:
        给管理员看的一行摘要。
    """
    resource_dir = Path(resource_dir)
    target_dir = Path(write_dir) if write_dir is not None else resource_dir
    try:
        snapshot, roster, rules, skipped = collect()
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        return f"星铁检查失败，本轮跳过：{error}"

    current_pools, current_roster = _load_current(
        resource_dir / "pools.json", resource_dir / "roster.json"
    )
    same = (
        current_pools is not None
        and current_roster is not None
        and without_timestamp(current_pools) == without_timestamp(snapshot)
        and current_roster == roster
    )
    if same:
        return "星铁无更新（wiki 卡池与名册比对一致）"

    problems = check_structure(roster, snapshot, rules)
    if problems:
        return f"星铁刷新拒绝写盘（{problems[0]}）——保留现有数据"

    write_json(target_dir / "pools.json", snapshot)
    write_json(target_dir / "roster.json", roster)
    # 规则表按「当前读的那一层」合并，落到写入层。合并结果没变化也要写：运行时层必须三份
    # 齐全才会被采用，缺一份就整层退回基线，等于这轮刷新白做。
    source_rules = resource_dir / "pool_rules.json"
    if not source_rules.exists():
        source_rules = target_dir / "pool_rules.json"
    merged = merge_rules(load_json(source_rules), rules) if source_rules.exists() else rules
    write_json(target_dir / "pool_rules.json", merged)

    try:
        reload_data()
    except Exception as exc:  # noqa: BLE001 —— 重载失败保留旧数据，不崩调度器
        return f"星铁数据已更新但热重载失败（下轮指令仍用旧数据）：{type(exc).__name__}: {exc}"

    detail = f"跳过 {len(skipped)} 条" if skipped else "无跳过"
    return f"星铁已更新：卡池 {len(snapshot['pools'])} 期（{detail}）"




async def checkpoint(rt) -> str:
    """星铁运行时的检查点入口，卡池名册与站点映射串行执行。

    两件事都是阻塞 IO，丢进线程跑，事件循环不许被网络请求冻结。两件事都写到数据目录的
    覆盖层，插件目录保持只读。

    Args:
        rt: 星铁运行时。

    Returns:
        给管理员看的一行报告。
    """
    from ..render import assets as assets_module

    state_dir = getattr(rt, "data_dir", None)
    # 比对基准是当前在用的那一层，落点是覆盖层：两者不一定是同一个目录。
    read_dir = rt._snapshot_layer()[0].parent
    write_dir = rt._runtime_layer()[0].parent if state_dir is not None else None
    pools_line = await asyncio.to_thread(
        refresh_pools, read_dir, write_dir=write_dir, reload_data=rt._reload_data
    )
    if state_dir is None:
        return f"{pools_line}；{await asyncio.to_thread(check_site, state_dir)}"
    # 映射先补一份基线进覆盖层，体检与重建都以覆盖层为准；徽章只随包，单独指过去。
    map_dir = assets_module.map_layer(state_dir)
    baseline_ui = rt.resource_dir / assets_module.UI_LAYER
    assets_module.seed_map_layer(map_dir, baseline_ui)
    site_line = await asyncio.to_thread(check_site, state_dir, map_dir, icons_dir=baseline_ui)
    return f"{pools_line}；{site_line}"
