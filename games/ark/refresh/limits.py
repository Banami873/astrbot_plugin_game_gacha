"""往期限定降价表：解析公告、估算解限日、写 `limits.json`。

公开：见 `__all__`。
不做什么：不发请求、不认识卡池规则（`limited` 与 `pools` 由调用方传进来）。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .sources import (
    CHAR_SNAPSHOT_PATH,
    DAY,
    ESTIMATE_YEARS,
    ESTIMATE_YEARS_SPRING,
    LIMITS_PATH,
    SNAPSHOT_PATH,
)


class Announcement:
    """一期官方交换所公告的观测点。

    Args:
        day: 公告日期，`YYYY-MM-DD`。
        title: 公告标题，写进报告。
        discounted: 公告里列在 200 档的干员名。
        kept: 公告里列在 300 档的往期限定干员名。

    两个名单都按中文名写：这一份是人工从公告抄下来的，用名字便于下次核对，脚本负责反查 id。
    名字对不上会直接报错——静默跳过等于少一条真相。
    """

    __slots__ = ("day", "title", "discounted", "kept")

    def __init__(self, day: str, title: str, discounted: tuple = (), kept: tuple = ()):
        """记下一期公告。

        Args:
            day: 公告日期，`YYYY-MM-DD`。
            title: 公告标题。
            discounted: 200 档的干员名。
            kept: 300 档的往期限定干员名。
        """
        self.day = day
        self.title = title
        self.discounted = discounted
        self.kept = kept




# 目前能从公告逐字核对的观测。新增一期就加一条，重跑脚本即可。
ANNOUNCED: tuple[Announcement, ...] = (
    Announcement(
        day="2026-05-01",
        title="【承诺】庆典交换所",
        # 200 档 5 名，全部是庆典系列；同一期的 300 档 6 名往期见 kept。
        discounted=("归溟幽灵鲨", "耀骑士临光", "浊心斯卡蒂", "迷迭香", "W"),
        kept=(
            "新约能天使",
            "荒芜拉普兰德",
            "维什戴尔",
            "塑心",
            "缪尔赛思",
            "缄默德克萨斯",
        ),
    ),
    Announcement(
        day="2026-08-01",
        title="夏季交换所（2026）",
        # 登场 2022-08-11，距开池 3 年 11 月 21 天，官方已列进 200 档。
        discounted=("百炼嘉维尔",),
    ),
)




def _day_start(text: str, cst) -> int:
    """把日期读成当天 00:00 的时刻。

    Args:
        text: `YYYY-MM-DD`。
        cst: 游戏时区。

    Returns:
        Unix 秒。
    """
    return int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=cst).timestamp())




def _estimate(member, cst, add_months) -> int:
    """按登场日加年限估算降价日，归到当天 00:00。

    Args:
        member: 限定干员，带 `debut` 与 `series`。
        cst: 游戏时区。
        add_months: 加月份的函数。

    Returns:
        Unix 秒。庆典与夏季加 4 年，春节加 5 年。

    用加月份而不是 `timedelta(365×4)`：闰年会让 4 年差一天，而这一天的差别足以把「公告里已经在
    200 档」的干员判成还没到期。
    """
    moment = datetime.fromtimestamp(member.debut, cst)
    years = ESTIMATE_YEARS_SPRING if member.series == "春节" else ESTIMATE_YEARS
    shifted = add_months(moment, years * 12)
    return int(shifted.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())




def build_limits(snapshot_path=None, char_path=None, *, cst, limited, char_module, pool_module):
    """算出全量限定干员的降价日。

    Args:
        snapshot_path: 骨架快照路径；None 表示默认路径。
        char_path: 干员字典路径；None 表示默认路径。
        cst: 游戏时区。
        limited: 限定索引模块，提供 `build_index` 与 `add_months`。
        char_module: 名册模块，提供 `load_roster`。
        pool_module: 卡池模块，提供 `load_snapshot`。

    Returns:
        `(payload, problems)`。`payload` 的每条带 `char_id` / `name` / `series` / `debut` / `unlock` /
        `discount_from` / `estimated`；`problems` 是公告条目对不上干员表的说明。

    合并顺序：先估算，再按公告时间升序逐条修正。`min` 与 `max` 都是幂等的，所以同一名干员被
    两期公告都点到也不会互相打架。
    """
    problems: list[str] = []
    snapshot = pool_module.load_snapshot(
        snapshot_path or SNAPSHOT_PATH, pool_module.FALLBACK_CATEGORY_MAP
    )
    roster = char_module.load_roster(char_path or CHAR_SNAPSHOT_PATH)
    index = limited.build_index(snapshot.pools)

    by_name = {roster.name_of(m.char_id): m.char_id for m in index.members}
    plan = {m.char_id: _estimate(m, cst, limited.add_months) for m in index.members}
    named: set[str] = set()

    for notice in sorted(ANNOUNCED, key=lambda item: item.day):
        day = _day_start(notice.day, cst)
        for label, names, adjust in (
            ("200 档", notice.discounted, min),
            ("300 档", notice.kept, lambda old, edge: max(old, edge + DAY)),
        ):
            for name in names:
                char_id = by_name.get(name)
                if char_id is None:
                    problems.append(
                        f"{notice.title} {label} 里的「{name}」不在限定干员表里"
                    )
                    continue
                plan[char_id] = adjust(plan[char_id], day)
                named.add(char_id)

    entries = []
    for member in sorted(index.members, key=lambda m: (m.debut, m.char_id)):
        entries.append(
            {
                "char_id": member.char_id,
                "name": roster.name_of(member.char_id),
                "series": member.series,
                "debut": datetime.fromtimestamp(member.debut, cst).strftime("%Y-%m-%d"),
                "unlock": datetime.fromtimestamp(member.unlock, cst).strftime("%Y-%m-%d"),
                "discount_from": datetime.fromtimestamp(
                    plan[member.char_id], cst
                ).strftime("%Y-%m-%d"),
                "estimated": member.char_id not in named,
            }
        )

    payload = {
        "source": "由 games/ark/refresh.py 从卡池快照推导，叠加官方交换所公告的观测点",
        "generated_at": datetime.now(cst).strftime("%Y-%m-%d"),
        "entries": entries,
    }
    return payload, problems




def write_limits(payload: dict, path: Path = LIMITS_PATH) -> bool:
    """写降价表，条目没变就不落盘。

    Args:
        payload: 算出来的降价表。
        path: 目标路径。

    Returns:
        真的写了返回 True；与盘上一致返回 False。写入走临时文件加原子替换。
    """
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing.get("entries") == payload["entries"]:
            return False
    except (OSError, ValueError):
        pass  # 文件不存在或坏了都按「要写」处理
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tmp.replace(path)
    return True
