"""可抽取的角色与光锥：id、名字、星级。

名册随包（`resources/hsr/roster.json`），由 `tools/build_hsr_data.py` 从 StarRailRes 裁剪。
角色与光锥分成两份：星铁的 3★ 位只出光锥，5★/4★ 位只出角色，两边的候选池不相交，
拆开存比塞一张带 `kind` 列的表更省事。

星级是这里唯一的判定依据——名册不记「谁在哪个池里」，那是卡池的事。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

# 星铁的档位：5★ 角色、4★ 角色、3★ 光锥。没有 1★/2★。
TOP_STAR = 5
LOWEST_STAR = 3


@dataclass(frozen=True)
class Item:
    """抽卡结果落到的那一件东西。抽卡内核只认 id、名字、星级这三样。

    Args:
        item_id: 官方 id，名册与存档里都用它。
        name: 显示名。
        rarity: 星级，3–5。
    """

    item_id: str
    name: str
    rarity: int


@dataclass(frozen=True)
class Character(Item):
    """角色。

    Args:
        path: 命途，展示字段，不参与任何判定。
        element: 属性，展示字段，不参与任何判定。
    """

    path: str = ""
    element: str = ""


@dataclass(frozen=True)
class LightCone(Item):
    """光锥。星铁的 3★ 位只出光锥。

    Args:
        path: 命途，用在单抽页与战果卡的徽章上，不参与抽卡判定。站点映射
            （`light-cone-map.json`）只收录部分光锥，未收录的那些只能从名册取命途，
            留空会让它们整块没有徽章。
    """

    path: str = ""


@dataclass(frozen=True)
class Roster:
    """整份名册。查询都是纯计算，不碰 IO。

    Args:
        characters: 全部角色，按星级降序、id 升序。
        light_cones: 全部光锥，排序同上。
    """

    characters: tuple[Character, ...] = ()
    light_cones: tuple[LightCone, ...] = ()

    def __len__(self) -> int:
        return len(self.characters) + len(self.light_cones)

    def get(self, item_id: str) -> Item | None:
        """按 id 取角色或光锥。

        Args:
            item_id: 官方 id。

        Returns:
            角色或光锥；名册里没有时返回 None，不抛异常。
        """
        for item in (*self.characters, *self.light_cones):
            if item.item_id == item_id:
                return item
        return None

    def name_of(self, item_id: str) -> str:
        """给 id 取名字。

        Args:
            item_id: 官方 id。

        Returns:
            显示名；名册里没有时退回 id 本身，显示难看的 id 比显示「未知」更容易查出问题。
        """
        item = self.get(item_id)
        return item.name if item else item_id

    def characters_of(self, rarity: int) -> tuple[Character, ...]:
        """某一星级的全部角色。

        Args:
            rarity: 星级。

        Returns:
            按 id 数值升序的元组，保证同一种子下可复现。
        """
        return tuple(
            sorted(
                (c for c in self.characters if c.rarity == rarity),
                key=lambda c: int(c.item_id),
            )
        )

    def cones_of(self, rarity: int) -> tuple[LightCone, ...]:
        """某一星级的全部光锥。

        Args:
            rarity: 星级。

        Returns:
            按 id 数值升序的元组。
        """
        return tuple(
            sorted(
                (c for c in self.light_cones if c.rarity == rarity),
                key=lambda c: int(c.item_id),
            )
        )


def _parse_character(raw: Mapping[str, Any]) -> Character:
    """把名册里的一行角色转成 `Character`；星级越界抛 `ValueError`。"""
    rarity = int(raw["rarity"])
    if not LOWEST_STAR <= rarity <= TOP_STAR:
        raise ValueError(f"星级 {rarity} 不在跃迁范围内")
    return Character(
        item_id=str(raw["id"]),
        name=str(raw["name"]),
        rarity=rarity,
        path=str(raw.get("path") or ""),
        element=str(raw.get("element") or ""),
    )


def _parse_cone(raw: Mapping[str, Any]) -> LightCone:
    """把名册里的一行光锥转成 `LightCone`；星级越界抛 `ValueError`。"""
    rarity = int(raw["rarity"])
    if not LOWEST_STAR <= rarity <= TOP_STAR:
        raise ValueError(f"星级 {rarity} 不在跃迁范围内")
    return LightCone(
        item_id=str(raw["id"]),
        name=str(raw["name"]),
        rarity=rarity,
        path=str(raw.get("path") or ""),
    )


def parse_roster(payload: Mapping[str, Any]) -> Roster:
    """从名册正文解析。

    Args:
        payload: `roster.json` 的内容，需有 `characters` 与 `light_cones` 两段。

    Returns:
        `Roster`。单条脏数据只丢这一条，不让整份名册不可用——缺一条角色的后果是候选里少
        一人，整份读不出来会让整个游戏起不来。

    Raises:
        不抛异常。
    """
    characters: list[Character] = []
    for raw in payload.get("characters") or ():
        try:
            characters.append(_parse_character(raw))
        except (KeyError, TypeError, ValueError):
            continue
    cones: list[LightCone] = []
    for raw in payload.get("light_cones") or ():
        try:
            cones.append(_parse_cone(raw))
        except (KeyError, TypeError, ValueError):
            continue
    characters.sort(key=lambda c: (-c.rarity, int(c.item_id)))
    cones.sort(key=lambda c: (-c.rarity, int(c.item_id)))
    return Roster(tuple(characters), tuple(cones))


def load_roster(path: Path | str) -> Roster:
    """读名册文件。

    Args:
        path: `roster.json` 的路径。

    Returns:
        `Roster`。

    Raises:
        FileNotFoundError: 文件不存在。管理员据此去跑抓取脚本。
        ValueError: 不是合法 JSON。要查文件本身。
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_roster(payload)
