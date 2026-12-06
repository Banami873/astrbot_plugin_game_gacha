"""星铁历史池：首次角色 / 首次光锥。

与方舟那份同构，但有一处关键不同：**同名多期不去重**。星铁的 `流光定影`、`远辞畴昔`
各有两期真正的首发（5★ 不同），靠档期区分；去重会直接吞掉一张池。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import pools as pool_module

CST = timezone(timedelta(hours=8))

CATEGORY_CHARACTER = "角色"
CATEGORY_CONE = "光锥"
CATEGORY_ORDER: tuple[str, ...] = (CATEGORY_CHARACTER, CATEGORY_CONE)
CATEGORY_ALIASES = {
    "角色": CATEGORY_CHARACTER,
    "光锥": CATEGORY_CONE,
    "单up": CATEGORY_CHARACTER,
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def normalize(name: str) -> str:
    """比对用的名字归一化：去掉所有空白。

    Args:
        name: 池名原文，可为 None。

    Returns:
        去掉空白后的字符串。
    """
    return "".join(str(name or "").split())


def date_of(pool) -> str:
    """池的开池日期。

    Args:
        pool: 池对象，需有 `open_time`。

    Returns:
        游戏时区的 `YYYY-MM-DD`。
    """
    return datetime.fromtimestamp(pool.open_time, CST).strftime("%Y-%m-%d")


def year_of(pool) -> int:
    """池的开池年份。

    Args:
        pool: 池对象，需有 `open_time`。

    Returns:
        游戏时区的年份，整数。
    """
    return datetime.fromtimestamp(pool.open_time, CST).year


def category_of(pool) -> str:
    """池属于哪一类。

    Args:
        pool: 池对象，需有 `kind`。

    Returns:
        光锥池返回「光锥」，其余返回「角色」。
    """
    return CATEGORY_CONE if pool.kind in pool_module.CONE_KINDS else CATEGORY_CHARACTER


@dataclass(frozen=True)
class HistoryPool:
    """一条历史池记录。

    Args:
        pool: 对应的池对象。
        name: 池名。
        date: 开池日期 `YYYY-MM-DD`，同名多期靠它区分。
        category: 「角色」或「光锥」。
    """
    pool: object
    name: str
    date: str
    category: str

    @property
    def pool_id(self) -> str:
        """官方池 id。"""
        return self.pool.pool_id

    @property
    def year(self) -> int:
        """开池年份。"""
        return year_of(self.pool)

    def label(self) -> str:
        """列表里显示的名字。

        Returns:
            形如「流光定影（2023-04-26）」。
        """
        return f"{self.name}（{self.date}）"


@dataclass(frozen=True)
class Index:
    """历史池索引。

    `entries` 是可以抽的池，`eligible` 是查看页要列的全部候选；两者只差名单制过滤。同名多期
    不去重：星铁的 `流光定影`、`远辞畴昔` 各有两期真正的首发，靠档期区分。

    Args:
        entries: 名单制过滤后可抽的池。
        eligible: 范围内全部候选。
        blocked: 不算历史池的名字（复刻、常驻）。
        warnings: 名单里对不上的项。
        listed: 是否走名单制。
        game_id: 游戏 id。
    """
    entries: tuple[HistoryPool, ...] = ()
    eligible: tuple[HistoryPool, ...] = ()
    blocked: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    listed: bool = False
    game_id: str = "hsr"

    def __len__(self) -> int:
        return len(self.entries)

    def _source(self, browse: bool) -> tuple[HistoryPool, ...]:
        """查看页看全部候选，抽卡定位只看开放池。"""
        return self.eligible if browse else self.entries

    def years(self, browse: bool = False) -> tuple[int, ...]:
        """有池的年份。

        Args:
            browse: True 时按全部候选算。

        Returns:
            年份元组，从新到旧。
        """
        return tuple(
            sorted({entry.year for entry in self._source(browse)}, reverse=True)
        )

    def by_year(
        self, year: int, category: str = "", *, browse: bool = False
    ) -> tuple[HistoryPool, ...]:
        """某一年的池。

        Args:
            year: 年份。
            category: 「角色」或「光锥」，空串表示不限；别名会先归一化。
            browse: True 时按全部候选算。

        Returns:
            池记录元组，保持索引里的顺序。
        """
        wanted = CATEGORY_ALIASES.get(category.strip(), category.strip())
        return tuple(
            entry
            for entry in self._source(browse)
            if entry.year == year and (not wanted or entry.category == wanted)
        )

    def latest_year(self, category: str = "", *, browse: bool = False) -> int | None:
        """最近一个有池的年份。

        Args:
            category: 类别，空串表示不限。
            browse: True 时按全部候选算。

        Returns:
            年份；这一类一条都没有时返回 None。
        """
        wanted = CATEGORY_ALIASES.get(category.strip(), category.strip())
        years = [
            entry.year
            for entry in self._source(browse)
            if not wanted or entry.category == wanted
        ]
        return max(years) if years else None

    def counts(self, year: int) -> dict[str, int]:
        """某一年各类别的池数。

        Args:
            year: 年份。

        Returns:
            `{类别: 数量}`，两类都出现，没有的为 0。
        """
        result = {name: 0 for name in CATEGORY_ORDER}
        for entry in self.entries:
            if entry.year == year:
                result[entry.category] = result.get(entry.category, 0) + 1
        return result


@dataclass(frozen=True)
class Match:
    """定位一次历史池的结果。

    Args:
        entry: 定到的池；没定到为 None。
        reason: 没定到的原因：`ambiguous` 同名多期、`not_listed` 在候选里但不在名单、
            `out_of_scope` 是复刻或常驻、`not_found` 完全没有。
        candidates: 同名多期时的候选。
    """
    entry: HistoryPool | None = None
    reason: str = ""
    candidates: tuple[HistoryPool, ...] = field(default=())

    @property
    def ok(self) -> bool:
        """是否定到了池。"""
        return self.entry is not None


def _listed_entries(settings, game_id: str):
    """把配置里的名单项拆成 `(归一化名字, 日期)`；日期不合法就当没写。"""
    items = []
    for raw in settings.pools_for(game_id):
        text = str(raw).strip()
        if not text:
            continue
        name, _, date = text.partition("@")
        date = date.strip()
        items.append((normalize(name), date if _DATE_RE.match(date) else ""))
    return items


def build(pools, now: int, settings=None, game_id: str = "hsr") -> Index:
    """扫一遍星铁池，产出历史索引。

    只收已结束、`featured` 的首发角色与光锥；复刻与常驻进 `blocked`，用来区分「不算历史池」与
    「找不到」。同名不去重。

    Args:
        pools: 全部池。
        now: 当前时刻，unix 秒（UTC）。
        settings: 本次指令的配置快照；None 表示不做名单过滤。
        game_id: 游戏 id，取名单用。

    Returns:
        `Index`。名单里对不上的项进 `warnings`。
    """
    eligible: list[HistoryPool] = []
    blocked: list[str] = []
    for pool in pools or ():
        if pool.end_time > now:
            continue
        name = pool.name
        norm = normalize(name)
        if pool.permanent or pool.kind not in (
            pool_module.KIND_CHARACTER,
            pool_module.KIND_LIGHT_CONE,
        ):
            blocked.append(norm)
            continue
        if not pool.featured:
            blocked.append(norm)
            continue
        eligible.append(
            HistoryPool(pool=pool, name=name, date=date_of(pool), category=category_of(pool))
        )

    eligible.sort(key=lambda entry: (entry.pool.open_time, entry.pool.pool_id), reverse=True)

    listed = settings is not None and not settings.allows_all(game_id)
    warnings: list[str] = []
    entries = eligible
    if listed:
        entries = []
        for name, date in _listed_entries(settings, game_id):
            hits = [
                entry
                for entry in eligible
                if normalize(entry.name) == name and (not date or entry.date == date)
            ]
            if not hits:
                warnings.append(f"{name}@{date}" if date else name)
                continue
            for entry in hits:
                if entry not in entries:
                    entries.append(entry)
        entries.sort(
            key=lambda entry: (entry.pool.open_time, entry.pool.pool_id), reverse=True
        )

    return Index(
        entries=tuple(entries),
        eligible=tuple(eligible),
        blocked=tuple(blocked),
        warnings=tuple(warnings),
        listed=listed,
        game_id=game_id,
    )


def resolve(index: Index, name: str, date: str = "") -> Match:
    """按跃迁全称定位，可带档期。

    全等匹配，不做模糊；同名多期时不猜，把候选交回去。

    Args:
        index: 历史索引。
        name: 玩家写的池名。
        date: 玩家补的档期 `YYYY-MM-DD`，可为空。

    Returns:
        `Match`。
    """
    wanted = normalize(name)
    if not wanted:
        return Match(reason="not_found")
    date = date.strip() if _DATE_RE.match(date.strip()) else ""

    def hits(pool_list):
        """在候选里按规范化后的池名与档期过滤。

        Args:/n    pool_list: 候选池。

        Returns:/n    池名相同、且档期相同（没写档期则不限）的条目。
        """
        return [
            entry
            for entry in pool_list
            if normalize(entry.name) == wanted and (not date or entry.date == date)
        ]

    found = hits(index.entries)
    if len(found) == 1:
        return Match(entry=found[0])
    if len(found) > 1:
        return Match(reason="ambiguous", candidates=tuple(found))

    if index.listed and hits(index.eligible):
        return Match(reason="not_listed")
    if wanted in index.blocked:
        return Match(reason="out_of_scope")
    return Match(reason="not_found")


def pool_ids(index: Index) -> tuple[str, ...]:
    """索引里全部可抽池的 id。

    Args:
        index: 历史索引。

    Returns:
        id 元组。
    """
    return tuple(entry.pool_id for entry in index.entries)
