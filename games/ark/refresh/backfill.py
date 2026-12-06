"""历史卡池的子页回填：按年翻页抓 PRTS，再按 `pool_id` 并进名单快照。

公开：见 `__all__`。
不做什么：不碰当期名单、不判断本站有没有更新。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .. import data as banner_module
from .. import pools as pool_module
from .fetch import (
    fetch_prts_banners,
)
from .snapshot import (
    merge_banners,
    read_snapshot,
    write_snapshot,
)
from .sources import (
    BANNER_SNAPSHOT_PATH,
    CHAR_SNAPSHOT_PATH,
    CST,
    HISTORY_FIRST_YEAR,
    RULES_PATH,
    SNAPSHOT_PATH,
)


def history_pages(now: datetime | None = None) -> list[tuple[str, str, str]]:
    """要抓的子页清单。

    Args:
        now: 当前时刻；None 表示取当前时间。年份范围取到它所在年。

    Returns:
        `(URL, 节名, 页面说明)` 三元组列表，页面说明写进日志。

    限时寻访是单页，标准与中坚按年翻。起始年见 `HISTORY_FIRST_YEAR`：中坚 2023 才开池，
    2020–2022 的子页在 PRTS 上是 404，从 2020 抓起只会让每次回填都多记三条「跳过」。
    """
    moment = now or datetime.now(CST)
    pages: list[tuple[str, str, str]] = [
        (banner_module.section_url(banner_module.SECTION_LIMITED),
         banner_module.SECTION_LIMITED, "限时寻访")
    ]
    for section, first_year in HISTORY_FIRST_YEAR.items():
        for url in banner_module.year_pages(section, first_year, moment):
            pages.append((url, section, url.rsplit("/", 1)[-1]))
    return pages




def needs_backfill(banner_snapshot: dict, pool_snapshot: dict) -> bool:
    """要不要补抓一轮年度子页。

    Args:
        banner_snapshot: 名单快照。
        pool_snapshot: 骨架快照。

    Returns:
        没有回填标记、或回填日期早于骨架的最新日期时返回 True。
    """
    stamp = str(banner_snapshot.get("history_backfilled_at") or "")
    latest = str(pool_snapshot.get("fetched_at") or "")[:10]
    return not stamp or (bool(latest) and stamp[:10] < latest)




def backfill_history(
    snapshot_path: Path = SNAPSHOT_PATH,
    char_path: Path = CHAR_SNAPSHOT_PATH,
    banner_path: Path = BANNER_SNAPSHOT_PATH,
    *,
    now: datetime | None = None,
) -> tuple[bool, list[str]]:
    """抓三节的年度子页，合并回名单快照。

    Args:
        snapshot_path: 骨架快照路径。
        char_path: 干员快照路径。
        banner_path: 名单快照路径。
        now: 当前时刻；None 表示取当前时间。

    Returns:
        `(是否写了, 报告)`。报告逐行说明每页抓到几条或为何跳过。

    某一年失败只记一行并继续：一年只有十几条池，挂了一年不该让整趟回填作废。全部页面都失败时
    一个字节都不写，旧快照原样保留。
    """
    moment = now or datetime.now(CST)
    try:
        pools_payload = read_snapshot(snapshot_path)
        chars = read_snapshot(char_path)
    except (OSError, ValueError) as exc:
        return False, [f"骨架或干员快照读不出来，无法回填：{exc}"]

    pools = pool_module.parse_pools(
        pools_payload, pool_module.load_category_map(RULES_PATH)
    )
    rows: list = []
    report: list[str] = []
    for url, section, label in history_pages(moment):
        try:
            html = fetch_prts_banners(url=url, section=section, min_banners=1)
        except RuntimeError as exc:
            report.append(f"跳过 {label}：{exc}")
            continue
        found = banner_module.parse_banners(html, section)
        if not found:
            report.append(f"跳过 {label}：没有解析出池记录")
            continue
        rows.extend(found)
        report.append(f"{label}：{len(found)} 条")
    if not rows:
        report.append("所有年度子页都没抓到，现有名单快照未改动。")
        return False, report

    alignment = banner_module.align_banners(rows, pools)
    name_to_id = {
        str(c["name"]): str(c["id"]) for c in chars.get("characters") or ()
    }
    rarity_of = {
        str(c["name"]): int(c["rarity"]) for c in chars.get("characters") or ()
    }
    fresh = banner_module.build_banner_snapshot(
        alignment, name_to_id, rarity_of,
        fetched_at=moment, source=banner_module.PRTS_URL,
    )
    fresh["parsed_rows"] = len(rows)
    stamp = moment.isoformat(timespec="seconds")
    try:
        old = read_snapshot(banner_path)
    except (OSError, ValueError):
        old = {}
    merged = merge_banners(old, fresh, backfilled_at=stamp)
    write_snapshot(merged, banner_path)
    report.append(
        f"回填完成：{len(rows)} 行对齐 {len(alignment.matched)} 条，"
        f"名单共 {len(merged['banners'])} 条，已写入 {banner_path}"
    )
    return True, report




def refresh_history_if_needed(
    snapshot_path: Path, char_path: Path, banner_path: Path, pool_snapshot: dict
) -> list[str]:
    """每日刷新之后的首次回填钩子。

    Args:
        snapshot_path: 骨架快照路径。
        char_path: 干员快照路径。
        banner_path: 名单快照路径。
        pool_snapshot: 刚写盘的骨架快照。

    Returns:
        报告行列表；不需要回填时返回空列表。

    还没有名单快照时不自动补抓：那是首次建库的路径（CLI 或人工回填），不该让一次日常刷新顺带
    拉十几个年度子页。失败只记报告，不影响本轮已经落盘的名单。
    """
    try:
        existing = read_snapshot(banner_path)
    except (OSError, ValueError):
        existing = {}
    # 还没有名单快照时不自动补抓：那是首次建库的路径（CLI / 人工回填），
    # 不该让一次日常刷新顺带拉十几个年度子页。
    if not existing.get("banners") or not needs_backfill(existing, pool_snapshot):
        return []
    ok, report = backfill_history(snapshot_path, char_path, banner_path)
    return report if ok else ["历史回填未完成：" + "；".join(report[:2])]
