"""潜能仓库的排序与分页。

只做两件纯计算：**把 `inventory` 的行排成给人看的顺序**、**切成一页**。读库在
`core/store.inventory_of`，排版在 `games/ark/views`，这里不碰 IO 也不碰文案。

排序口径来自 issue 10：六星优先，同星级内按获得次数降序——玩家翻仓库想看的是「我有哪些
好东西、谁快满潜了」，不是按拼音排队。次数相同再按名字，保证同一份存档每次翻页顺序一致
（不加这一层，两次调用可能因为字典顺序不同而换页重复）。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping, Sequence

# 一页放几条。12 条在手机上大约两屏，再多就要滚很久才看到页码。
PAGE_SIZE = 12

# 档位表：键就是星级本身——回 6 看 6★、回 5 看 5★，不用换算顺序号。
# `0` 是全部，它是「不筛」，与某一星级不是一回事。
TAB_STARS: dict[str, int] = {"6": 6, "5": 5, "4": 4, "3": 3}
TAB_ALL = "0"
DEFAULT_TAB = "6"

# 星级词 → 档位键。`6星` 与 `6` 同义，两种都能用。
STAR_WORDS: dict[str, str] = {
    "6星": "6", "5星": "5", "4星": "4", "3星": "3", "全部": TAB_ALL
}


def tab_of_word(word: str) -> str | None:
    """把档位词转成档位号。

    Args:
        word: 玩家写的词，如 `6星` / `全部` / `1`。

    Returns:
        档位号；不认识时返回 None。
    """
    text = (word or "").strip()
    if text in TAB_STARS or text == TAB_ALL:
        return text
    return STAR_WORDS.get(text)


def tab_label(tab: str) -> str:
    """档位的显示名。

    Args:
        tab: 档位号。

    Returns:
        如 `6★` / `全部`。
    """
    star = TAB_STARS.get(tab)
    return f"{star}★" if star else "全部"


def filter_entries(entries: Sequence[Entry], tab: str) -> tuple[Entry, ...]:
    """按档位筛仓库条目。

    Args:
        entries: 全部条目。
        tab: 档位号。

    Returns:
        该档的条目。不认识的档位当「全部」——总比回一屏空的好。
    """
    star = TAB_STARS.get(tab)
    if star is None:
        return tuple(entries)
    return tuple(entry for entry in entries if entry.star == star)


def star_counts(entries: Sequence[Entry]) -> dict[int, int]:
    """页眉统计：每个星级各多少名。按全量算，不受当前档影响。

    Args:
        entries: 全部条目。

    Returns:
        `{星级: 人数}`。
    """
    counts: dict[int, int] = {}
    for entry in entries:
        counts[entry.star] = counts.get(entry.star, 0) + 1
    return counts


@dataclass(frozen=True)
class Entry:
    """仓库里的一行。

    `count` 是累计获得次数，潜能在展示层算——上限 5 是文案规则，不写进数据。

    Args:
        char_id: 干员 id。
        name: 显示名。
        rarity: 星级。
        count: 累计获得次数。
    """

    char_id: str
    name: str
    star: int
    count: int


@dataclass(frozen=True)
class Page:
    """切好的一页。

    Args:
        rows: 这一页的条目。
        number: 实际显示的页码。
        total_pages: 总页数。
        total: 总条数。
        requested: 玩家请求的页码。
        adjusted: 页码是否被改过。
    """

    entries: tuple[Entry, ...] = ()
    number: int = 1
    total_pages: int = 1
    total: int = 0
    requested: int = 1
    adjusted: bool = False

    @property
    def empty(self) -> bool:
        """这一页是不是空的。"""
        return self.total == 0


def build(
    inventory: Mapping[str, int],
    lookup: Callable[[str], object | None],
) -> tuple[Entry, ...]:
    """把 `{char_id: count}` 排成展示顺序。

    `lookup` 按 id 取干员对象，要 `name` 与 `rarity` 两个属性，通常就是 `Roster.get`。取不到的 id
    保留并排到最后：抽到过却在仓库里看不见，比看到一个难看的 id 更让人困惑。

    Args:
        inventory: 仓库内容。
        lookup: 按 id 取干员的可调用。

    Returns:
        按星级降序、次数降序、名字升序排好的条目。
    """
    rows: list[Entry] = []
    for char_id, count in inventory.items():
        if count <= 0:
            continue
        character = lookup(char_id)
        if character is None:
            rows.append(Entry(char_id=char_id, name=char_id, star=0, count=count))
            continue
        rows.append(
            Entry(
                char_id=char_id,
                name=str(getattr(character, "name", char_id) or char_id),
                star=int(getattr(character, "rarity", 0) or 0),
                count=int(count),
            )
        )
    rows.sort(key=lambda entry: (-entry.star, -entry.count, entry.name, entry.char_id))
    return tuple(rows)


def paginate(
    entries: Sequence[Entry], page: int, per_page: int = PAGE_SIZE
) -> Page:
    """切页。页码越界一律回到第 1 页，不夹到最后一页。

    越界回第一页是 issue 10 定的口径：翻过头的人想看的其实是从头再来一遍，按到最后一页只会
    再翻一次。空仓库也给 1 页，避免「第 1/0 页」这种说法。

    Args:
        entries: 全部条目。
        page: 玩家请求的页码。
        per_page: 每页条数，默认 12。

    Returns:
        `Page`。
    """
    total = len(entries)
    # 一页条数传坏了就回到默认值：按 1 条切会让「共 30 名」变成 30 页。
    size = per_page if per_page > 0 else PAGE_SIZE
    pages = max(1, -(-total // size))
    adjusted = page < 1 or page > pages
    number = 1 if adjusted else page
    start = (number - 1) * size
    return Page(
        entries=tuple(entries[start : start + size]),
        number=number,
        total_pages=pages,
        total=total,
        requested=page,
        adjusted=adjusted,
    )
