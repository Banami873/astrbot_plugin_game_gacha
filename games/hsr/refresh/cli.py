"""两个命令行入口：卡池与名册的抓取、站点素材映射重建。

公开：见 `__all__`。
不做什么：没有抓取或解析逻辑，只剩 argparse 与打印。
"""
from __future__ import annotations

import re
import sys
from datetime import datetime

from .parse import (
    collect,
)
from .site import (
    _sha256,
    collect_js,
    rebuild_site_maps,
    site_fetch_bytes,
)
from .snapshot import (
    _read_json,
    check_structure,
    load_json,
    merge_rules,
    without_timestamp,
    write_json,
)
from .sources import (
    BG_FILE,
    CST,
    FONT_FILE,
    LC_FONT_FILE,
    LC_MAP_FILE,
    MAP_FILE,
    POOLS_PATH,
    ROSTER_PATH,
    RULES_PATH,
    SINGLE_OFFSET_FILE,
    SITE,
    UI_DIR,
)

# ---- CLI（原 tools/build_hsr_data.py 的入口）-------------------------------


def hsr_data_main(argv: list[str] | None = None) -> int:
    """生成星铁的卡池与名册数据，是 `tools/build_hsr_data.py` 的入口。

    Args:
        argv: 命令行参数，不含脚本名。

    Returns:
        进程退出码。
    """
    import argparse

    parser = argparse.ArgumentParser(description="生成星铁的卡池与名册数据")
    parser.add_argument("--check", action="store_true", help="只比对，不写文件")
    parser.add_argument("--offline", action="store_true", help="不触网，只校验现有资源")
    args = parser.parse_args(argv)

    if args.offline:
        for path in (POOLS_PATH, ROSTER_PATH, RULES_PATH):
            if not path.exists():
                print(f"缺文件：{path}")
                return 1
        problems = check_structure(
            load_json(ROSTER_PATH), load_json(POOLS_PATH), load_json(RULES_PATH)
        )
        for line in problems:
            print(f"✗ {line}")
        if problems:
            return 1
        roster = load_json(ROSTER_PATH)
        pools = load_json(POOLS_PATH)["pools"]
        now = int(datetime.now(CST).timestamp())
        active = [p for p in pools if p["start_time"] <= now < p["end_time"]]
        counts: dict[str, int] = {}
        for pool in pools:
            counts[pool["kind"]] = counts.get(pool["kind"], 0) + 1
        detail = "、".join(f"{kind} {n}" for kind, n in sorted(counts.items()))
        print(
            f"✓ 角色 {len(roster['characters'])} 人 / 光锥 {len(roster['light_cones'])} 张"
            f" / 卡池 {len(pools)} 个（{detail}），当前可抽 {len(active)} 个"
        )
        return 0

    try:
        snapshot, roster, rules, skipped = collect()
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"✗ 抓取失败，没有写任何文件：{error}")
        return 1

    for line in skipped:
        print(f"跳过 {line}")
    print(f"解析出 {len(snapshot['pools'])} 个卡池")

    if args.check:
        if not POOLS_PATH.exists() or not ROSTER_PATH.exists():
            print("✗ 仓库里还没有数据文件，先不带参数跑一次")
            return 1
        problems = []
        if without_timestamp(load_json(POOLS_PATH)) != without_timestamp(snapshot):
            problems.append("pools.json 与线上不一致")
        if load_json(ROSTER_PATH) != roster:
            problems.append("roster.json 与线上不一致")
        if problems:
            for line in problems:
                print(f"✗ {line}")
            return 1
        print("✓ 仓库里的数据与线上一致")
        return 0

    write_json(POOLS_PATH, snapshot)
    write_json(ROSTER_PATH, roster)
    if RULES_PATH.exists():
        merged = merge_rules(load_json(RULES_PATH), rules)
        if merged != load_json(RULES_PATH):
            write_json(RULES_PATH, merged)
            print(f"补写 {RULES_PATH.name} 里缺少的段落（已有的值没动）")
    else:
        write_json(RULES_PATH, rules)
        print(f"写入 {RULES_PATH.name}（首次生成，之后手改优先，不再覆盖）")
    print(f"✓ 写入 {POOLS_PATH.name} 与 {ROSTER_PATH.name}")
    return 0




def render_assets_main() -> int:
    """从站点现网刷新出图映射，是 `tools/build_hsr_render_assets.py` 的入口。

    与运行时体检的区别只在收尾的体检打印（背景与字体逐字节比对，人工看结论）；三份映射的写盘
    共用 `rebuild_site_maps`，避免两处逻辑漂移。

    Returns:
        进程退出码。
    """
    sources = collect_js()
    if not sources:
        print("没有抓到站点 JS，无法刷新映射", file=sys.stderr)
        return 1
    joined = "\n".join(sources)

    try:
        detail = rebuild_site_maps(UI_DIR, sources)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"刷新映射失败，没有写任何文件：{exc}", file=sys.stderr)
        return 1
    print(detail)

    splash = _read_json(MAP_FILE)
    cones = _read_json(LC_MAP_FILE)
    single = _read_json(SINGLE_OFFSET_FILE)

    m = re.search(r'assets/([^"]*warp-bg[^"]*\.webp)",import\.meta\.url', joined)
    if m:
        bg_name = m.group(1)
        remote_bg = site_fetch_bytes(SITE + "/internal/immutable/assets/" + bg_name)
        same_bg = _sha256(remote_bg) == _sha256(BG_FILE.read_bytes())
        print(f"背景 {bg_name}: {'一致' if same_bg else '不一致（请检查）'}")
    font_remote = site_fetch_bytes(SITE + "/fonts/hsr-icon.ttf")
    same_font = _sha256(font_remote) == _sha256(FONT_FILE.read_bytes())
    print(f"图标字体 /fonts/hsr-icon.ttf: {'一致' if same_font else '不一致（请检查）'}")
    lc_font_remote = site_fetch_bytes(SITE + "/fonts/StarRailNeue-Regular.woff2")
    same_lc_font = _sha256(lc_font_remote) == _sha256(LC_FONT_FILE.read_bytes())
    print(
        "英文标题字体 /fonts/StarRailNeue-Regular.woff2: "
        f"{'一致' if same_lc_font else '不一致（请检查）'}"
    )

    missing = [v.get("slug") for v in splash.values() if "file" not in v]
    if missing:
        print("站点未找到卡面的 slug：" + ", ".join(str(x) for x in missing), file=sys.stderr)
    return 0 if splash and not missing and cones else 2
