"""方舟历史池：哪些算、叫什么、怎么找。

范围收窄到三类——限定、联动、初次单 UP。复刻与常驻不开：它们的名字在历史里会重复，
而且「错过就没了」的语义不成立。星铁那份同构，在 `games/hsr/history.py`。

本模块是纯函数：拿快照、名单、当前时刻与设置，返回一个只读索引。不读库、不抽卡。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import pools as pool_module
from .banners import CATEGORY_LIMITED, CATEGORY_LINKAGE

CST = timezone(timedelta(hours=8))

# 「初次单 UP」的对外叫法。用 `SINGLE` 的规则名做内部判据，对外一律说人话。
CATEGORY_SINGLE = "单UP"

CATEGORY_ORDER: tuple[str, ...] = (CATEGORY_LIMITED, CATEGORY_LINKAGE, CATEGORY_SINGLE)
CATEGORY_ALIASES = {
    "限定": CATEGORY_LIMITED,
    "联动": CATEGORY_LINKAGE,
    "单up": CATEGORY_SINGLE,
    "单UP": CATEGORY_SINGLE,
    "单抽": CATEGORY_SINGLE,
}

# 只有这三类算历史池。`NORMAL` 是联合行动、`SPECIAL` / `ATTAIN` 是特殊池型，
# `DOUBLE` / `CLASSIC*` 是常驻轮换——都不属于「错过就没了」。
ALLOWED_RULE_TYPES: frozenset[str] = frozenset({"LIMITED", "LINKAGE", "SINGLE"})

# 复刻标记：PRTS 把复刻写成「XXX·复刻」。名字里带这个后缀的整池排除。
REPRINT_SUFFIX = "·复刻"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BRACKET_RE = re.compile(r"^【[^】]*】\s*")


def normalize(name: str) -> str:
    """比对用的名字归一化：去空白、去 `【…】` 前缀、去复刻后缀。

    Args:
        name: 池名原文。

    Returns:
        归一化后的名字。
    """
    text = _BRACKET_RE.sub("", str(name or "")).strip()
    if text.endswith(REPRINT_SUFFIX):
        text = text[: -len(REPRINT_SUFFIX)]
    return "".join(text.split())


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
        年份，整数。
    """
    return datetime.fromtimestamp(pool.open_time, CST).year


def category_of(pool) -> str:
    """池属于哪一类。

    Args:
        pool: 池对象，需有 `rule_type`。

    Returns:
        限定、联动、中坚等类别名。
    """
    if pool.rule_type == "LIMITED":
        return CATEGORY_LIMITED
    if pool.rule_type == "LINKAGE":
        return CATEGORY_LINKAGE
    return CATEGORY_SINGLE


@dataclass(frozen=True)
class HistoryPool:
    """一个可抽的历史池。

    Args:
        pool: 对应的池对象。
        name: 展示全称。
        date: 档期 `YYYY-MM-DD`，游戏时区。
        category: 类别名。
        listed: 是否在管理员名单里。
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
            形如「标准寻访·175（2024-01-01）」。
        """
        return f"{self.name}（{self.date}）"


@dataclass(frozen=True)
class Index:
    """一份历史池索引。

    `entries` 是可以抽的池，`eligible` 是查看页要列的全部候选。

    Args:
        entries: 名单制过滤后可抽的池。
        eligible: 范围内全部候选。
        blocked: 不算历史池的名字。
        warnings: 名单里对不上的项。
        listed: 是否走名单制。
        game_id: 游戏 id。
    """

    entries: tuple[HistoryPool, ...] = ()
    eligible: tuple[HistoryPool, ...] = ()
    blocked: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    listed: bool = False
    game_id: str = "ark"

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
            category: 类别，空串表示不限；别名会先归一化。
            browse: True 时按全部候选算。

        Returns:
            池记录元组。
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
            年份；一条都没有时返回 None。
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
    """一次定池的结果。

    `reason` 非空时 `entry` 为 None。

    Args:
        entry: 定到的池。
        reason: 没定到的原因。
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
    """名单项拆成 `(name, date)`。日期为空表示该名下所有期。"""
    items = []
    for raw in settings.pools_for(game_id):
        text = str(raw).strip()
        if not text:
            continue
        name, _, date = text.partition("@")
        date = date.strip()
        items.append((normalize(name), date if _DATE_RE.match(date) else ""))
    return items


def build(snapshot, banners, now: int, settings=None, game_id: str = "ark") -> Index:
    """扫一遍快照，产出历史池索引。

    只收已结束、有三类池型之一、名字不是复刻、且能取到 UP 名单的池；同名多期只留最早一期
    （未标复刻的老复刻靠这条排掉）。返回顺序是档期从新到旧。

    Args:
        snapshot: 卡池快照。
        banners: 名单快照。
        now: 当前时刻，unix 秒（UTC）。
        settings: 本次指令的配置快照；None 表示不做名单过滤。
        game_id: 游戏 id，取名单用。

    Returns:
        `Index`。
    """
    if snapshot is None:
        return Index(game_id=game_id)

    all_eligible: list[HistoryPool] = []
    blocked: list[str] = []
    seen: set[str] = set()
    for pool in snapshot.pools:
        if pool.end_time > now:
            continue
        name = pool.display_name
        norm = normalize(name)
        if pool.rule_type not in ALLOWED_RULE_TYPES:
            blocked.append(norm)
            continue
        if str(name).endswith(REPRINT_SUFFIX):
            blocked.append(norm)
            continue
        banner = banners.get(pool.pool_id) if banners is not None else None
        if banner is None or not banner.has_up():
            # 没有 UP 名单的池抽起来是均分，不是当年那个池——宁可不开。
            continue
        if norm in seen:
            # 同名多期：保留最早一期（首次），后面的按复刻处理。
            blocked.append(norm)
            continue
        seen.add(norm)
        all_eligible.append(
            HistoryPool(pool=pool, name=name, date=date_of(pool), category=category_of(pool))
        )

    all_eligible.sort(key=lambda entry: (entry.pool.open_time, entry.pool.pool_id), reverse=True)

    listed = settings is not None and not settings.allows_all(game_id)
    warnings: list[str] = []
    entries = all_eligible
    if listed:
        pairs = _listed_entries(settings, game_id)
        entries = []
        for name, date in pairs:
            hits = [
                entry
                for entry in all_eligible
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
        eligible=tuple(all_eligible),
        blocked=tuple(blocked),
        warnings=tuple(warnings),
        listed=listed,
        game_id=game_id,
    )


def resolve(index: Index, name: str, date: str = "") -> Match:
    """按全称定位一个历史池，可带档期。

    比对是全等，不做前缀匹配：历史池的池名里全是 `标准寻访·175` 这种带数字的名字，前缀匹配会
    把 `标准寻访` 命中成几十个。找不到时依次区分「范围外」与「名单外」。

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


def available_years(index: Index) -> tuple[int, ...]:
    """索引里有池的年份。

    Args:
        index: 历史索引。

    Returns:
        年份元组，从新到旧。
    """
    return index.years()


def pool_ids(index: Index) -> tuple[str, ...]:
    """当前开放的历史池 id。

    Args:
        index: 历史索引。

    Returns:
        id 元组，给「清理时保留契约与井」用。
    """
    return tuple(entry.pool_id for entry in index.entries)


def floor_year(index: Index) -> int | None:
    """索引里最老的一年。

    Args:
        index: 历史索引。

    Returns:
        年份；一个池都没有时返回 None。
    """
    years = index.years()
    return years[-1] if years else None
