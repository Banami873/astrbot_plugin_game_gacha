"""水位分组：池 → 「连续未出 6★ 的次数」存在哪一组。

六星水位不是全局一对计数器。PRTS 的规则是：标准寻访之间**继承**，中坚寻访自成一套，
限定 / 联动 / 跨年欢庆则是**每池独立、结束清零**（见 `docs/RULES.md` 第二节）。所以存档里的 `pity` 表
按 `group_key` 分行，而这里负责把池翻译成那个键。

映射全部来自 `resources/ark/pity_groups.json`，代码里不出现任何池型字面量：官方一年能加好
几种池型，写死的字典迟早在某个新池上悄悄退化成「所有池共用一组」。

本模块里「组」分两种：

- **共享组**（`shared`）：组名就是键，如 `standard`、`classic`。跨池继承，永不清零。
- **按池组**（`per_pool`）：键写成 `<前缀>:<池 id>`，如 `limited:<某期限定池 id>`。
  池结束后对应行就该消失——否则用户半年后看到「距 6★ 保底还有 3 抽」却是上一期限定池
  攒下的。清理是**惰性**的：下次抽卡时顺手删掉自己那些过期组，不做定时任务。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol

__all__ = [
    "DEFAULT_GROUP",
    "GROUP_SEPARATOR",
    "HISTORY_PREFIX",
    "PityGroups",
    "SnapshotLike",
    "StoreLike",
    "history_group_key",
    "is_history_group",
    "load_pity_groups",
    "purge_expired",
]

# 按池组的键用冒号连接前缀与池 id。冒号不会出现在官方池 id 里（形如 `NORM_79_0_3`），
# 反解时按第一个冒号切一定安全。
GROUP_SEPARATOR = ":"

# 没有任何配置可用时的落点。所有池共用一组，代价是限定池会继承标准池的水位；但这比
# 「每个池各算各的」温和得多——后者会让用户每见一个新池就白丢一次垫抽。
DEFAULT_GROUP = "standard"

# 历史池的水位组前缀。历史池一律已结束，若按池组反解就会被「池已结束」判成
# 过期、每抽一次就被清一次，所以这组**故意不被 `pool_id_of` 认出来**：当成共享组处理，
# `is_expired` 恒为假，清理逻辑一行都不用改。历史池之间也不共享——前缀后面跟池 id。
HISTORY_PREFIX = "history"


def history_group_key(pool_id: str) -> str:
    """历史池的水位组键。

    Args:
        pool_id: 历史池 id。

    Returns:
        形如 `history:<池 id>` 的键。历史池之间不共享水位。
    """
    return f"{HISTORY_PREFIX}{GROUP_SEPARATOR}{pool_id}"


def is_history_group(group_key: str) -> bool:
    """这个键是不是历史池的水位组。

    Args:
        group_key: `pity` 表里的组键。

    Returns:
        前缀为 `history` 时返回 True。
    """
    return str(group_key).split(GROUP_SEPARATOR)[0] == HISTORY_PREFIX


class SnapshotLike(Protocol):
    """只需要按 id 查池。清理过期组时要判断那个池是否还开着。"""

    def by_id(self, pool_id: str) -> Any | None:
        """按 id 取池；快照里没有这个 id 时返回 None。"""
        ...


class StoreLike(Protocol):
    """清理与读取需要的两个存档方法。用协议而不是直接 import `Store`，是为了让本模块的
    测试能传入内存实现，不必真的建库。
    """

    def pity_groups_of(self, uid: str, platform: str) -> Mapping[str, int]:
        """取这个用户手上所有水位组键，只要键不要值。"""
        ...

    def delete_pity_groups(
        self, uid: str, platform: str, group_keys: Iterable[str]
    ) -> int:
        """删掉指定的水位组，返回实际删除的行数。"""
        ...


@dataclass(frozen=True)
class PityGroups:
    """池型 → 水位组的映射。装配一次，之后每次抽卡只是查表。

    Args:
        shared: 共享组，组名就是键，如 `standard`。跨池继承，永不清零。
        per_pool: 按池组，值为键前缀，如 `limited`。池结束即应清理。
        default_key: 池型未登记时的落点，默认 `DEFAULT_GROUP`。
    """

    shared: Mapping[str, str] = field(default_factory=dict)
    per_pool: Mapping[str, str] = field(default_factory=dict)
    default_key: str = DEFAULT_GROUP

    def group_key_of(self, pool: Any) -> str:
        """这个池的水位存到哪个键。

        `per_pool` 优先于 `shared`：跨年欢庆寻访归在中坚类里，但它是限定复刻池，水位必须
        与中坚分开、池结束即清零。

        Args:
            pool: 卡池对象，需有 `rule_type` 与 `pool_id`。

        Returns:
            按池组返回 `<前缀>:<池 id>`；否则返回共享组名；池型未登记时返回 `default_key`。
        """
        prefix = self.per_pool.get(pool.rule_type)
        if prefix:
            return f"{prefix}{GROUP_SEPARATOR}{pool.pool_id}"
        return self.shared.get(pool.rule_type, self.default_key)

    def pool_id_of(self, group_key: str) -> str | None:
        """按池组的键反解出池 id。

        Args:
            group_key: `pity` 表里的组键。

        Returns:
            按池组返回池 id；共享组、历史组或格式不对时返回 None。
        """
        prefix, separator, pool_id = group_key.partition(GROUP_SEPARATOR)
        if not separator or not pool_id:
            return None
        return pool_id if prefix in self.per_pool.values() else None

    def is_expired(self, group_key: str, snapshot: SnapshotLike, now: int) -> bool:
        """这个水位组的池子是不是已经结束。

        Args:
            group_key: `pity` 表里的组键。
            snapshot: 能按 id 查池的快照。
            now: 当前时刻，unix 秒（UTC）。

        Returns:
            共享组恒为 False。按池组在快照里查不到该 id，或池的 `end_time <= now` 时返回 True。
        """
        pool_id = self.pool_id_of(group_key)
        if pool_id is None:
            return False
        pool = snapshot.by_id(pool_id)
        if pool is None:
            return True
        return pool.end_time <= now

    def unmapped_rule_types(self, rule_types: Iterable[str]) -> tuple[str, ...]:
        """找出没在配置里登记的池型。

        启动自检用：漏配会让这些池静默落到 `default_key`，与其他池串水位。

        Args:
            rule_types: 待检查的池型集合，空串会被忽略。

        Returns:
            未登记池型的元组，按字典序排列；全部登记过时返回空元组。
        """
        known = set(self.shared) | set(self.per_pool)
        return tuple(sorted({t for t in rule_types if t and t not in known}))


def load_pity_groups(path: Path | str) -> PityGroups:
    """读水位分组配置。

    Args:
        path: `pity_groups.json` 的路径。

    Returns:
        `PityGroups`。文件缺失、JSON 损坏或顶层不是对象时返回默认实例：分组配错只会让
        水位继承得不合规则，比插件起不来更容易发现和修复。

    Raises:
        不抛异常。
    """

    def _section(raw: Mapping[str, Any], key: str) -> dict[str, str]:
        value = raw.get(key)
        if not isinstance(value, dict):
            return {}
        return {
            str(name): str(group)
            for name, group in value.items()
            if isinstance(group, str) and group
        }

    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise TypeError("配置顶层不是对象")
        default = raw.get("default")
        return PityGroups(
            shared=_section(raw, "shared"),
            per_pool=_section(raw, "per_pool"),
            default_key=str(default) if isinstance(default, str) and default else DEFAULT_GROUP,
        )
    except (OSError, ValueError, TypeError):
        return PityGroups()


def purge_expired(
    store: StoreLike,
    *,
    uid: str,
    platform: str,
    groups: PityGroups,
    snapshot: SnapshotLike,
    now: int,
) -> tuple[str, ...]:
    """删掉这个用户手上已过期的按池水位组。

    只清自己那几行，不做全表扫描；共享组永远不删，它们正是跨池继承的载体。

    Args:
        store: 存档对象，提供 `pity_groups_of` 与 `delete_pity_groups`。
        uid: 平台内的用户 id。
        platform: 平台标识。
        groups: 水位分组规则。
        snapshot: 能按 id 查池的快照。
        now: 当前时刻，unix 秒（UTC）。

    Returns:
        被删掉的组键元组；没有过期组时返回空元组。

    Raises:
        不吞异常。清理失败时旧行多留一会儿，只多占几十字节，不会算错水位。
    """
    keys = tuple(store.pity_groups_of(uid, platform))
    dead = tuple(key for key in keys if groups.is_expired(key, snapshot, now))
    if dead:
        store.delete_pity_groups(uid, platform, dead)
    return dead
