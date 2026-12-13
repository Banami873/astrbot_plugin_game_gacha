"""运行时检查点：指纹快查 → 有差异才重建 → 写盘 → 热重载 → 更新指纹。

公开：见 `__all__`。
不做什么：不解析上游格式、不写文案；热重载由运行时传回调进来。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import limited as limited_module
from .. import pools as pool_module
from .. import roster as roster_module
from .backfill import (
    refresh_history_if_needed,
)
from .fetch import (
    fetch,
    fetch_prts_banners,
    fetch_prts_channels,
    fetch_prts_meta,
    fetch_prts_revisions,
    fetch_with_etag,
)
from .limits import (
    build_limits,
    write_limits,
)
from .parse import (
    build_banners,
    limited_char_ids,
    meta_from_snapshot,
    summarize,
    summarize_banners,
    summarize_characters,
    trim,
    trim_characters,
)
from .snapshot import (
    merge_banners,
    read_snapshot,
    write_snapshot,
)
from .sources import (
    _CHAR_SOURCE_CANDIDATES,
    _SOURCE_CANDIDATES,
    BANNER_SNAPSHOT_PATH,
    CHAR_SNAPSHOT_PATH,
    CHAR_SOURCE_URL,
    CST,
    LIMITS_PATH,
    SNAPSHOT_PATH,
    SOURCE_URL,
    STATE_NAME,
)


def load_state(data_dir: Path) -> dict:
    """读上次成功拉取的指纹。

    Args:
        data_dir: 插件数据目录。

    Returns:
        指纹字典；没有或读坏了都返回空字典，首次部署因此走保守的全量。
    """
    try:
        payload = json.loads((Path(data_dir) / STATE_NAME).read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}




def save_state(data_dir: Path, state: dict) -> None:
    """写指纹，先写临时文件再替换。

    Args:
        data_dir: 插件数据目录。
        state: 指纹字典。
    """
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp = data_dir / (STATE_NAME + ".tmp")
    tmp.write_text(
        json.dumps(state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    tmp.replace(data_dir / STATE_NAME)




def check_official(state: dict) -> tuple[bool, dict[str, str]]:
    """快查官方两张表。

    Args:
        state: 上次成功拉取的指纹。

    Returns:
        `(有变化, 新 ETag)`。ETag 缺失（首次部署、或上游不回了）按「有变化」走保守路径。

    Raises:
        RuntimeError: 网络失败。检查失败不是「有变化」——本轮宁可什么都不做。
    """
    changed = False
    etags: dict[str, str] = {}
    for key, url, cands in (
        ("etag_gacha", SOURCE_URL, _SOURCE_CANDIDATES),
        ("etag_chars", CHAR_SOURCE_URL, _CHAR_SOURCE_CANDIDATES),
    ):
        same, etag = fetch_with_etag(url, state.get(key), candidates=cands)
        if not same:
            changed = True
        if etag:
            etags[key] = etag
    return changed, etags




def check_prts(state: dict) -> tuple[bool, dict[str, str]]:
    """快查两个 PRTS 页面的修订时间戳。

    Args:
        state: 上次成功拉取的指纹。

    Returns:
        `(有变化, 新修订时间戳)`。

    Raises:
        RuntimeError: 网络失败或返回结构不认识。
    """
    revs = fetch_prts_revisions()
    return revs != state.get("prts_revisions"), revs




@dataclass
class UpdateOutcome:
    """一次重建各部件的落盘结果，供检查点决定要不要更新指纹与热重载。

    Args:
        pools_written: 骨架快照是否写了。
        chars_written: 干员快照是否写了。
        banners_written: 名单快照是否写了。
        limits_written: 降价表是否写了。
        fatal: 是否遇到「什么都不该再写」的失败，此时指纹不更新。
        report: 给人看的逐行报告。
    """

    pools_written: bool = False
    chars_written: bool = False
    banners_written: bool = False
    limits_written: bool = False
    fatal: bool = False
    report: list[str] = field(default_factory=list)




def update_snapshot_files(
    snapshot_path: Path = SNAPSHOT_PATH,
    char_path: Path = CHAR_SNAPSHOT_PATH,
    banner_path: Path = BANNER_SNAPSHOT_PATH,
    limits_path: Path = LIMITS_PATH,
    *,
    mode: str = "full",
) -> UpdateOutcome:
    """联网刷新快照与降价表。

    Args:
        snapshot_path: 骨架快照路径。
        char_path: 干员快照路径。
        banner_path: 名单快照路径。
        limits_path: 降价表路径。
        mode: `"full"` 抓官方两表加 PRTS 三样并重算降价表；`"prts"` 表示官方表已确认没变，只从
            磁盘读骨架与干员快照、重抓 PRTS 三样。

    Returns:
        `UpdateOutcome`。

    任何失败都不清空已有文件：拉到一半失败也比拿旧数据跑更危险。基础池数据抓不到就不产出干员
    快照——退化成「无基础池过滤」会把活动赠送和商店干员重新放回池里，比沿用旧字典糟糕得多。
    展示字段抓不到则沿用旧快照，不让整份干员字典拒绝更新。
    """
    outcome = UpdateOutcome()

    if mode == "full":
        try:
            payload = fetch(candidates=_SOURCE_CANDIDATES)
        except RuntimeError as exc:
            outcome.fatal = True
            outcome.report.append(f"{exc}")
            outcome.report.append("现有快照未改动。")
            return outcome
        try:
            char_payload: dict | None = fetch(CHAR_SOURCE_URL, candidates=_CHAR_SOURCE_CANDIDATES)
        except RuntimeError as exc:
            char_payload = None
            outcome.report.append(f"干员表下载失败：{exc}")
            outcome.report.append("现有干员快照未改动。")
    else:
        try:
            payload = read_snapshot(snapshot_path)
        except (OSError, ValueError) as exc:
            outcome.fatal = True
            outcome.report.append(f"骨架快照读不出来，名单无从对齐：{exc}")
            return outcome
        try:
            char_payload = read_snapshot(char_path)
        except (OSError, ValueError):
            char_payload = None
            outcome.report.append("干员快照读不出来，本轮只重建名单。")

    # 基础池数据：PRTS 抓不到就不产出干员快照——退化成「无基础池过滤」会把活动赠送
    # 和商店干员重新放回池里，比沿用旧字典糟糕得多。
    try:
        channels = fetch_prts_channels()
    except RuntimeError as exc:
        channels = {}
        char_payload = None
        outcome.report.append(f"{exc}")
        outcome.report.append("现有干员快照未改动。")

    # 英文名/职业/阵营只给渲染用，抓不到就沿用旧快照，不能让整份干员字典拒绝更新。
    try:
        meta = fetch_prts_meta()
    except RuntimeError as exc:
        meta = {}
        try:
            meta = meta_from_snapshot(read_snapshot(char_path))
        except (OSError, ValueError):
            pass
        outcome.report.append(f"{exc}")
        outcome.report.append(f"干员展示字段沿用旧快照（{len(meta)} 条）。")

    snapshot = trim(payload)
    if not snapshot["pools"]:
        outcome.fatal = True
        outcome.report.append("裁剪后一个池都没有，拒绝覆盖快照。")
        return outcome
    if mode == "full":
        write_snapshot(snapshot, snapshot_path)
        outcome.pools_written = True
        outcome.report.append(summarize(snapshot))
        outcome.report.append(f"已写入 {snapshot_path}")

    if char_payload is None:
        outcome.report.append("干员快照未更新。")
    elif not channels:
        outcome.fatal = True
        outcome.report.append("缺少基础池数据，拒绝覆盖干员快照。")
        return outcome
    else:
        chars = trim_characters(
            char_payload, limited_char_ids(snapshot["pools"]), channels, meta
        )
        if not chars["characters"]:
            outcome.fatal = True
            outcome.report.append("裁剪后一个干员都没有，拒绝覆盖干员快照。")
            return outcome
        if mode == "full":
            write_snapshot(chars, char_path)
            outcome.chars_written = True
            outcome.report.append(summarize_characters(chars))
            outcome.report.append(f"已写入 {char_path}")
        else:
            try:
                unchanged = (
                    read_snapshot(char_path).get("characters") == chars["characters"]
                )
            except (OSError, ValueError):
                unchanged = False
            if unchanged:
                outcome.report.append("干员字典与线上一致，未改动。")
            else:
                write_snapshot(chars, char_path)
                outcome.chars_written = True
                outcome.report.append(summarize_characters(chars))
                outcome.report.append(f"已写入 {char_path}")

    # 降价表只跟官方骨架走：估算与 ANNOUNCED 观测点重算一遍，条目变了才写。
    if mode == "full":
        try:
            limits_payload, problems = build_limits(
                snapshot_path if mode == "full" else None,
                char_path,
                cst=CST,
                limited=limited_module,
                char_module=roster_module,
                pool_module=pool_module,
            )
        except Exception as exc:  # noqa: BLE001 —— 降价表算不出来不该拖垮快照刷新
            outcome.report.append(f"降价表重算失败（不影响快照）：{type(exc).__name__}: {exc}")
            limits_payload = None
            problems = []
        if problems:
            outcome.report.extend(f"FAIL {line}" for line in problems)
            outcome.report.append("有公告条目对不上干员表，降价表未写入。")
        elif limits_payload is not None:
            try:
                outcome.limits_written = write_limits(limits_payload, limits_path)
                if outcome.limits_written:
                    counts = sum(1 for e in limits_payload["entries"])
                    outcome.report.append(f"已重算降价表 {counts} 条并写入 {limits_path}")
                else:
                    outcome.report.append("降价表与现算一致，未改动。")
            except OSError as exc:
                outcome.report.append(f"降价表写盘失败：{exc}")

    if mode == "offline":  # pragma: no cover —— 不会走到，防御 CLI 误传
        return outcome

    # PRTS 卡池名单：抓不到就沿用旧名单，不算失败。
    try:
        banners_html = fetch_prts_banners()
    except RuntimeError as exc:
        outcome.report.append(f"{exc}")
        outcome.report.append("现有名单快照未改动。")
        return outcome
    # 名单对齐吃的是裁剪后的形状：full 模式是新拉的表，prts 模式是磁盘骨架重新
    # 裁剪一遍（幂等），两者同一入口。
    banners = build_banners(
        snapshot, chars_snapshot_for_banners(char_path, char_payload), banners_html
    )
    if not banners["banners"]:
        outcome.fatal = True
        outcome.report.append("一条名单都没对齐，拒绝覆盖名单快照。")
        return outcome
    try:
        old_banners = read_snapshot(banner_path)
    except (OSError, ValueError):
        old_banners = {}
    # 每日刷新只抓主页：整表覆盖会把回填的历史条目洗掉，必须按 pool_id 合并。
    banners = merge_banners(old_banners, banners)
    write_snapshot(banners, banner_path)
    outcome.banners_written = True
    outcome.report.append(summarize_banners(banners))
    outcome.report.append(f"已写入 {banner_path}")
    outcome.report.extend(
        refresh_history_if_needed(snapshot_path, char_path, banner_path, snapshot)
    )
    return outcome




def chars_snapshot_for_banners(char_path: Path, fresh: dict | None) -> dict:
    """名单对齐用的干员快照。

    Args:
        char_path: 干员快照路径。
        fresh: 本轮新产出的干员快照，可为 None。

    Returns:
        本轮重写过就用新的，否则读盘上那份；读不出来时返回空字典。
    """
    if fresh is not None and fresh.get("characters"):
        return fresh
    try:
        return read_snapshot(char_path)
    except (OSError, ValueError):
        return {}




def refresh_checkpoint(
    data_dir: Path,
    snapshot_path: Path = SNAPSHOT_PATH,
    char_path: Path = CHAR_SNAPSHOT_PATH,
    banner_path: Path = BANNER_SNAPSHOT_PATH,
    *,
    limits_path: Path,
    reload_data: Callable[[], None],
    reload_discounts: Callable[[], None],
) -> str:
    """运行时检查点：快查 → 有差异才重建 → 写盘 → 热重载 → 更新指纹。

    Args:
        data_dir: 插件数据目录，指纹文件放在这里。
        snapshot_path: 骨架快照路径。
        char_path: 干员快照路径。
        banner_path: 名单快照路径。
        limits_path: 降价表路径。没有默认值：运行时要写数据目录，默认值只会落到包内，
            把持久化数据写进插件目录。
        reload_data: 热重载回调，重读快照与名册。
        reload_discounts: 热重载回调，重读降价表。

    Returns:
        一行摘要，给调度器写日志。

    指纹只在本轮产物成功落盘之后更新；全量重建 fatal（官方表都拉不到）时不碰指纹，下个检查点
    原样重试。热重载失败保留旧数据，不让调度器崩。
    """
    state = load_state(data_dir)
    try:
        official_changed, etags = check_official(state)
        prts_changed, revs = check_prts(state)
    except RuntimeError as exc:
        return f"方舟检查失败，本轮跳过：{exc}"

    if not official_changed and not prts_changed:
        return "方舟无更新（官方表 304、PRTS 页无修订）"

    outcome = update_snapshot_files(
        snapshot_path, char_path, banner_path, limits_path,
        mode="full" if official_changed else "prts",
    )
    if outcome.fatal:
        head = "方舟刷新失败，快照未动："
        return head + outcome.report[0] if outcome.report else head

    if outcome.pools_written or outcome.chars_written:
        try:
            reload_data()
        except Exception as exc:  # noqa: BLE001 —— 重载失败保留旧数据，不崩调度器
            return f"方舟数据已更新但热重载失败（下轮指令仍用旧数据）：{type(exc).__name__}: {exc}"
    if outcome.limits_written:
        try:
            reload_discounts()
        except Exception as exc:  # noqa: BLE001
            outcome.report.append(f"降价表热重载失败：{exc}")

    if official_changed:
        state.update(etags)
    if prts_changed and outcome.banners_written:
        state["prts_revisions"] = revs
    save_state(data_dir, state)

    head = "方舟已更新：" if (outcome.pools_written or outcome.chars_written or outcome.limits_written) else "方舟名单已重建："
    return head + "；".join(outcome.report[:3])
