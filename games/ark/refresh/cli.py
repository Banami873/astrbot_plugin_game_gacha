"""两个命令行入口：`main`（快照与名单）与 `limits_main`（降价表）。

公开：见 `__all__`。
不做什么：没有抓取或裁剪逻辑，只剩 argparse 与打印。
"""
from __future__ import annotations

import json
from pathlib import Path

from .. import limited as limited_module
from .. import pools as pool_module
from .. import roster as roster_module
from .backfill import (
    backfill_history,
    refresh_history_if_needed,
)
from .fetch import (
    fetch,
    fetch_prts_banners,
    fetch_prts_channels,
    fetch_prts_meta,
)
from .limits import (
    build_limits,
)
from .parse import (
    build_banners,
    channels_from_snapshot,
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
    LIMITS_PATH,
    SNAPSHOT_PATH,
)

# ---- CLI（原 tools/build_data.py 与 tools/build_limits.py 的入口）--------


def main(
    argv: list[str] | None = None,
    snapshot_path: Path | None = None,
    char_path: Path | None = None,
    banner_path: Path | None = None,
) -> int:
    """执行一次快照生成（`tools/build_data.py` 的入口）。

    Args:
        argv: 命令行参数；None 表示读 `sys.argv`。
        snapshot_path: 骨架快照路径；None 表示写回仓库里的 `resources/ark/snapshot/`。
        char_path: 干员快照路径；None 表示跟着骨架落在同一目录。
        banner_path: 名单快照路径；None 表示跟着骨架落在同一目录。

    Returns:
        进程退出码：0 表示完成，1 表示拒绝写盘或关键数据拿不到。

    只注入 `snapshot_path` 时另外两份跟着落在它旁边，测试因此不会改写仓库里的真文件。三个开关：
    `--offline` 不触网、只回读现有快照重新规范化；`--no-banners` 跳过卡池名单；
    `--backfill-history` 只抓年度子页并按 `pool_id` 合并。离线时基础池与展示字段只能来自旧快照，
    这样离线走的是与联网完全相同的裁剪路径，才谈得上验证幂等。
    """
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="生成卡池、干员与卡池名单快照")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="不触网，只回读现有快照并重新规范化",
    )
    parser.add_argument(
        "--no-banners",
        action="store_true",
        help="跳过 PRTS 卡池名单（池名与 UP 干员），只更新官方骨架与干员字典",
    )
    parser.add_argument(
        "--backfill-history",
        action="store_true",
        help="抓 PRTS 三节的年度子页，按 pool_id 合并回名单快照（不重建官方骨架）",
    )
    args = parser.parse_args(argv)
    target = snapshot_path or SNAPSHOT_PATH
    # 只注入 snapshot_path 时（测试），另外两份跟着落在它旁边，免得顺手改写仓库里的真文件。
    char_target = char_path or (
        CHAR_SNAPSHOT_PATH if snapshot_path is None else target.parent / "characters.json"
    )
    banner_target = banner_path or (
        BANNER_SNAPSHOT_PATH if snapshot_path is None else target.parent / "banners.json"
    )

    if args.backfill_history:
        ok, report = backfill_history(target, char_target, banner_target)
        for line in report:
            print(line)
        return 0 if ok else 1

    if args.offline:
        try:
            payload = read_snapshot(target)
        except FileNotFoundError:
            print(f"快照不存在：{target}", file=sys.stderr)
            return 1
        except json.JSONDecodeError as exc:
            print(f"快照不是合法 JSON：{exc}", file=sys.stderr)
            return 1
        try:
            char_payload: dict | None = read_snapshot(char_target)
        except (FileNotFoundError, json.JSONDecodeError) as exc:
            char_payload = None
            print(f"干员快照不可用，跳过干员重建：{exc}", file=sys.stderr)
        # 离线时基础池数据只能来自旧快照本身：这样 --offline 走的是与联网完全相同的裁剪
        # 路径，才谈得上验证幂等。展示字段同理。
        channels = channels_from_snapshot(char_payload) if char_payload else {}
        meta = meta_from_snapshot(char_payload) if char_payload else {}
    else:
        try:
            payload = fetch(candidates=_SOURCE_CANDIDATES)
        except RuntimeError as exc:
            # 保留现有快照不动：拉到一半失败也比拿旧数据跑更危险。
            print(f"{exc}\n现有快照未改动。", file=sys.stderr)
            return 1
        try:
            char_payload = fetch(CHAR_SOURCE_URL, candidates=_CHAR_SOURCE_CANDIDATES)
        except RuntimeError as exc:
            char_payload = None
            print(f"干员表下载失败：{exc}\n现有干员快照未改动。", file=sys.stderr)
        try:
            channels = fetch_prts_channels()
        except RuntimeError as exc:
            # 基础池数据抓不到就不产出干员快照：退化成「无基础池过滤」会把活动赠送和商店
            # 干员重新放回池里，比沿用旧字典糟糕得多。
            char_payload = None
            print(f"{exc}\n现有干员快照未改动。", file=sys.stderr)
        try:
            meta = fetch_prts_meta()
        except RuntimeError as exc:
            # 英文名/职业/阵营只给渲染用，抓不到就沿用旧快照，不能让整份干员字典拒绝更新。
            try:
                meta = meta_from_snapshot(read_snapshot(char_target))
            except (FileNotFoundError, json.JSONDecodeError):
                meta = {}
            print(
                f"{exc}\n干员展示字段沿用旧快照（{len(meta)} 条）。", file=sys.stderr
            )

    snapshot = trim(payload)
    if not snapshot["pools"]:
        print("裁剪后一个池都没有，拒绝覆盖快照。", file=sys.stderr)
        return 1
    write_snapshot(snapshot, target)
    print(summarize(snapshot))
    print(f"已写入 {target}")

    if char_payload is None:
        print("干员快照未更新。")
        return 0
    if not channels:
        print("缺少基础池数据，拒绝覆盖干员快照。", file=sys.stderr)
        return 1
    chars = trim_characters(
        char_payload, limited_char_ids(snapshot["pools"]), channels, meta
    )
    if not chars["characters"]:
        # 空干员表会让抽卡指令全部报「数据未就绪」，比保留旧文件更糟。
        print("裁剪后一个干员都没有，拒绝覆盖干员快照。", file=sys.stderr)
        return 1
    write_snapshot(chars, char_target)
    print(summarize_characters(chars))
    print(f"已写入 {char_target}")

    if args.offline or args.no_banners:
        print("卡池名单未更新。")
        return 0
    try:
        banners_html = fetch_prts_banners()
    except RuntimeError as exc:
        print(f"{exc}\n现有名单快照未改动。", file=sys.stderr)
        return 0
    banners = build_banners(snapshot, chars, banners_html)
    if not banners["banners"]:
        print("一条名单都没对齐，拒绝覆盖名单快照。", file=sys.stderr)
        return 1
    try:
        old_banners = read_snapshot(banner_target)
    except (OSError, ValueError):
        old_banners = {}
    banners = merge_banners(old_banners, banners)
    write_snapshot(banners, banner_target)
    print(summarize_banners(banners))
    print(f"已写入 {banner_target}")
    for line in refresh_history_if_needed(target, char_target, banner_target, snapshot):
        print(line)
    return 0




def limits_main(argv: list[str] | None = None) -> int:
    """生成往期限定降价日表（`tools/build_limits.py` 的入口）。

    Args:
        argv: 命令行参数；None 表示读 `sys.argv`。

    Returns:
        进程退出码：0 表示完成或与现算一致，1 表示有公告条目对不上干员表、或 `--check` 发现
        盘上文件与现算不一致。

    公告条目对不上时拒绝写入——那说明干员表里少了人或者名字抄错了，写下去会把错的降价日
    固化进快照。
    """
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="生成往期限定降价日表")
    parser.add_argument("--check", action="store_true", help="只比对，不写文件")
    parser.add_argument("--snapshot", type=Path, default=None, help="卡池快照路径")
    parser.add_argument("--chars", type=Path, default=None, help="干员字典路径")
    parser.add_argument("--out", type=Path, default=None, help="输出路径")
    args = parser.parse_args(argv)

    payload, problems = build_limits(
        args.snapshot,
        args.chars,
        cst=limited_module.CST,
        limited=limited_module,
        char_module=roster_module,
        pool_module=pool_module,
    )
    if problems:
        for line in problems:
            print(f"FAIL {line}", file=sys.stderr)
        print("有公告条目对不上干员表，拒绝写入。", file=sys.stderr)
        return 1

    target = args.out or LIMITS_PATH
    counts = {"精确": 0, "估算": 0}
    for entry in payload["entries"]:
        counts["估算" if entry["estimated"] else "精确"] += 1

    if args.check:
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"现有文件不可读：{exc}", file=sys.stderr)
            return 1
        if existing.get("entries") == payload["entries"]:
            print(f"与现算结果一致（{len(payload['entries'])} 条，{target}）")
            return 0
        print(f"与现算结果不一致，重跑一次即可更新：{target}", file=sys.stderr)
        return 1

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"已写入 {target}：{len(payload['entries'])} 名限定干员，"
        f"降价日精确 {counts['精确']} 条、估算 {counts['估算']} 条"
    )
    return 0
