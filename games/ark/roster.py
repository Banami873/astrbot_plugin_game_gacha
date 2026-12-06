"""可抽取干员的字典：id、名字、星级、基础池。

**方舟专属**：星级范围 3–6、四种基础池（`channels`）都是方舟的概念，所以本模块
归在 `games/ark/` 而不是 `core/`。`core/` 只保证「一次抽取产出 (星级, 物品 id)」
这个形状，不解释星级叫什么、有几档。

抽卡内核只认「星级」和「候选 id 列表」，不知道自己抽到的人叫什么——名字来自这份
字典。字典随包（`resources/ark/snapshot/characters.json`），由 `tools/build_data.py`
从官方 `character_table.json` 与 PRTS 干员一览裁剪而来。

为什么单独一份而不是塞进卡池快照：干员与卡池是两个独立变化的维度，官方表里也没有
「某个池能出哪些人」的字段（除了名单池）。本期按「同星级等概率」抽取，等 UP 权重
接进来（issue 05）时，这里仍然只负责回答「这个星级有哪些人」。

「基础池」是这里唯一需要当心的概念：一个干员可以同时在多个基础池里出现（标准与中坚
重叠 62 人），而限定、联动互不重叠。抽卡时按池的类型取交集，标准池里就抽不到联动干员。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Collection, Mapping, Sequence

# 寻访能出的星级范围。2 星只来自公开招募，不进寻访；1 星是活动赠送。
MIN_RARITY = 3
MAX_RARITY = 6

# 四种基础池。名字与 `tools/build_data.py` 里的 `CHANNEL_BY_METHOD` 一一对应，
# 也是 `resources/ark/pool_rules.json` 中 `channels_by_category` 使用的键。
CHANNEL_STANDARD = "standard"
CHANNEL_LIMITED = "limited"
CHANNEL_CLASSIC = "classic"
CHANNEL_LINKAGE = "linkage"

ALL_CHANNELS: frozenset[str] = frozenset(
    {CHANNEL_STANDARD, CHANNEL_LIMITED, CHANNEL_CLASSIC, CHANNEL_LINKAGE}
)


@dataclass(frozen=True)
class Character:
    """一个可抽取的干员。

    Args:
        char_id: 官方 id。
        name: 中文名。
        rarity: 星级，方舟是 1–6。
        channels: 能出现的基础池集合，如 `{"standard"}`。
        limited: 是否限定干员，由卡池表的 `limitParam` 反推，与基础池里的标记互为印证。
        name_en: 英文名，只给渲染层用。
        profession: 职业，只给渲染层画图标用。
        camp: 阵营，只给渲染层画 logo 用。
    """

    char_id: str
    name: str
    rarity: int
    limited: bool = False
    channels: frozenset[str] = field(default_factory=frozenset)
    name_en: str = ""
    profession: str = ""
    camp: str = ""


@dataclass(frozen=True)
class Roster:
    """整份干员字典。查询都是纯计算，不碰 IO。

    Args:
        characters: 全部干员，按星级降序、id 升序。
    """

    characters: tuple[Character, ...] = ()

    def __len__(self) -> int:
        return len(self.characters)

    def get(self, char_id: str) -> Character | None:
        """按 id 取干员。

        Args:
            char_id: 官方 id。

        Returns:
            干员；不存在时返回 None，不抛异常。
        """
        for character in self.characters:
            if character.char_id == char_id:
                return character
        return None

    def name_of(self, char_id: str) -> str:
        """给 id 取名字。

        Args:
            char_id: 官方 id。

        Returns:
            中文名；字典里没有时退回 id 本身——显示一个难看的 id 比显示「未知干员」更容易查出
            是哪份数据没跟上。
        """
        character = self.get(char_id)
        return character.name if character else char_id

    def of_rarity(
        self, rarity: int, *, channels: Collection[str] = ()
    ) -> tuple[Character, ...]:
        """取某一星级的干员。

        `channels` 非空时只留基础池有交集的干员：标准池传 `("standard",)`，限定池传
        `("limited", "standard")`。「这个池能出哪些人」因此由数据决定，而不是靠每个调用方记得
        把联动与中坚滤掉。

        Args:
            rarity: 星级。
            channels: 允许的基础池，空表示不筛。

        Returns:
            按 id 排序的元组，保证同一种子下结果可复现。
        """
        wanted = set(channels)
        return tuple(
            sorted(
                (
                    character
                    for character in self.characters
                    if character.rarity == rarity
                    and (not wanted or wanted & character.channels)
                ),
                key=lambda character: character.char_id,
            )
        )

    def rarities(self) -> tuple[int, ...]:
        """字典里出现过的星级。

        Returns:
            从高到低的元组，文案与自检用。
        """
        return tuple(sorted({c.rarity for c in self.characters}, reverse=True))


def _parse_character(raw: Mapping[str, Any]) -> Character:
    """把一条记录读成 `Character`。缺关键字段时抛，由调用方跳过该条。"""
    rarity = int(raw["rarity"])
    if not MIN_RARITY <= rarity <= MAX_RARITY:
        raise ValueError(f"星级 {rarity} 不在寻访范围内")
    marked = raw.get("channels")
    channels = frozenset(str(channel) for channel in marked or () if channel) & ALL_CHANNELS
    return Character(
        char_id=str(raw["id"]),
        name=str(raw["name"]),
        rarity=rarity,
        limited=bool(raw.get("limited", False)),
        channels=channels,
        name_en=str(raw.get("name_en") or "").strip(),
        profession=str(raw.get("profession") or "").strip(),
        camp=str(raw.get("camp") or "").strip(),
    )


def parse_roster(payload: Mapping[str, Any]) -> Roster:
    """从快照正文解析干员字典。

    Args:
        payload: `characters.json` 的内容。

    Returns:
        `Roster`，可能为空，但不会含星级越界或字段缺失的条目——单条脏数据只丢这一条。
    """
    parsed: list[Character] = []
    for raw in payload.get("characters") or ():
        try:
            parsed.append(_parse_character(raw))
        except (KeyError, TypeError, ValueError):
            continue
    parsed.sort(key=lambda c: (-c.rarity, c.char_id))
    return Roster(tuple(parsed))


def load_roster(path: Path | str) -> Roster:
    """读干员字典文件。

    Args:
        path: `characters.json` 的路径。

    Returns:
        `Roster`。

    Raises:
        FileNotFoundError: 文件不存在，提示用户去跑抓取脚本。
        ValueError: 不是合法 JSON，提示管理员查文件。
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_roster(payload)


def source_text(payload: Mapping[str, Any]) -> str:
    """快照来源与时间的单行描述。

    Args:
        payload: 快照正文。

    Returns:
        一行文本，给自检与日志用。
    """
    stamp = str(payload.get("fetched_at") or "时间未知")
    source = str(payload.get("source") or "来源未知")
    return f"{source} @ {stamp}"


def counts_by_rarity(characters: Sequence[Character]) -> dict[int, int]:
    """按星级统计人数。

    Args:
        characters: 干员序列。

    Returns:
        `{星级: 人数}`，给自检输出用。
    """
    counts: dict[int, int] = {}
    for character in characters:
        counts[character.rarity] = counts.get(character.rarity, 0) + 1
    return counts
