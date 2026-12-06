"""快照的读写与合并：原子替换、按池 id 合并名单。

公开：见 `__all__`。
不做什么：不决定抓什么、不算内容。
"""
from __future__ import annotations

import json
from pathlib import Path

from .sources import (
    SNAPSHOT_PATH,
)


def merge_banners(old: dict, new: dict, *, backfilled_at: str = "") -> dict:
    """按 `pool_id` 合并名单快照。

    Args:
        old: 盘上已有的名单快照。
        new: 本轮抓出来的名单快照。
        backfilled_at: 本次回填时刻；空串表示沿用已有的回填标记。

    Returns:
        合并后的快照。新表覆盖同 id 的条目，其余保留；`banners` 按开池时间与 id 排序。

    每日刷新只抓主页、不抓年度子页，照旧整表覆盖会把回填的历史条目洗掉。合并的元数据取新表，
    `history_backfilled_at` 单独保留，避免每天都被刷新成「未回填」。
    """
    merged: dict[str, dict] = {}
    for entry in old.get("banners") or ():
        pool_id = str(entry.get("pool_id") or "")
        if pool_id:
            merged[pool_id] = entry
    for entry in new.get("banners") or ():
        pool_id = str(entry.get("pool_id") or "")
        if pool_id:
            merged[pool_id] = entry
    result = dict(new)
    result["banners"] = sorted(
        merged.values(), key=lambda item: (int(item.get("open_time") or 0),
                                           str(item.get("pool_id") or ""))
    )
    stamp = backfilled_at or old.get("history_backfilled_at") or new.get("history_backfilled_at")
    if stamp:
        result["history_backfilled_at"] = stamp
    return result




def read_snapshot(path: Path = SNAPSHOT_PATH) -> dict:
    """回读已有快照。

    Args:
        path: 快照文件路径。

    Returns:
        解析后的正文。

    Raises:
        FileNotFoundError: 文件不存在——不返回空表，空表会被下游当成「真的没有池」。
    """
    return json.loads(path.read_text(encoding="utf-8"))




def write_snapshot(snapshot: dict, path: Path = SNAPSHOT_PATH) -> None:
    """写快照，先写临时文件再替换。

    Args:
        snapshot: 要写的内容。
        path: 目标路径；父目录不存在时自动创建。

    中途失败不会留下半个 JSON。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp.replace(path)
