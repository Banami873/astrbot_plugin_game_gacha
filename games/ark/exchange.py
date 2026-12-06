"""寻访数据契约的三档兑换。

三档的**目标来源各不相同**，所以档位不是一张「数字 → 人数」的表能表达的：

| 档位 | 换谁 | 名单从哪来 |
|---|---|---|
| 75 | 当期 5★ UP | `banners.json` 的 `up5` |
| 200 | 本系列到年限的往期限定 6★ | `limits.json`（`limited.DiscountBoard`） |
| 300 | 本期可兑换的 6★ | `banners.json` 的 `up6` + 本池限定范围 |

本模块是纯函数：不读库、不读配置、不碰网络。候选名单与名字解析都靠传入，所以
`tests/test_exchange.py` 能用几个假名单把三档的边界全跑一遍。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

# 三档的成本（= 需要的契约份数）。数值来自官方交换所，三档同时是「档位名」。
TIER_FIVE = 75
TIER_OLD = 200
TIER_CURRENT = 300

TIERS: tuple[int, ...] = (TIER_FIVE, TIER_OLD, TIER_CURRENT)

TIER_LABELS: dict[int, str] = {
    TIER_FIVE: "当期 5★ UP",
    TIER_OLD: "本系列往期限定 6★",
    TIER_CURRENT: "本期 6★",
}


@dataclass(frozen=True)
class OldCandidate:
    """200 档的一名候选。

    Args:
        char_id: 干员 id。
        estimated: 降价日是估算的，界面要标出来。
    """

    char_id: str
    estimated: bool = False


@dataclass(frozen=True)
class Offer:
    """单个档位兑换的可选目标。

    `candidates` 为空时 `reason` 说明为什么这一档现在换不了（名单未获取、本系列还没人到年限）。
    两者不会同时有值：有候选就一定能换。

    Args:
        tier: 档位，75 / 200 / 300。
        label: 档位的显示名。
        candidates: 可选目标 id。
        estimated: 其中降价日靠估算的那几个。
        reason: 换不了的原因。
    """

    tier: int
    label: str = ""
    candidates: tuple[str, ...] = ()
    estimated: tuple[str, ...] = ()
    reason: str = ""

    @property
    def ok(self) -> bool:
        """这一档现在能不能换。"""
        return bool(self.candidates)

    @property
    def single(self) -> bool:
        """只有一名候选时可以省略名字。"""
        return len(self.candidates) == 1


@dataclass(frozen=True)
class TargetMatch:
    """把玩家写的名字对到候选上。

    `char_id` 非空即命中；为空时看 `options`：非空表示「有几个像的，请补字」，空表示「一个都不像」
    ——两种情况回复不同，混在一起玩家会一直补错字。

    Args:
        char_id: 命中的干员 id。
        options: 多个候选时的可选目标。
    """

    char_id: str = ""
    options: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """是否命中。"""
        return bool(self.char_id)


def _unique(ids: Iterable[str]) -> tuple[str, ...]:
    """保序去重。UP 名单与限定范围会有重叠，重复列出会让候选数看着不对。"""
    seen: dict[str, None] = {}
    for char_id in ids:
        if char_id:
            seen.setdefault(str(char_id), None)
    return tuple(seen)


def parse_tier(text: object) -> int | None:
    """把指令里的第一个参数读成档位。

    Args:
        text: 玩家写的第一个词。

    Returns:
        75 / 200 / 300 之一；其他值返回 None，调用方据此出用法。
    """
    try:
        value = int(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if value in TIERS else None


def offer_for(
    tier: int,
    *,
    up6: Sequence[str] = (),
    up5: Sequence[str] = (),
    limited_scope: Iterable[str] = (),
    old: Sequence[OldCandidate] = (),
    discounted: Iterable[str] = (),
) -> Offer:
    """组装某个档位的候选。

    75 档不排除任何人：当期 5★ UP 通常只有一名，多 UP 池会把两名都列出来让玩家选。200 档排除
    当期 UP 6★，他们在本期属于 300 档，同一期不该出现两个价格。300 档是当期 UP 加上本池限定
    范围里还没降价的往期，已进 200 档的人要排除。

    Args:
        tier: 档位，75 / 200 / 300。
        up6: 当期 6★ UP。
        up5: 当期 5★ UP。
        limited_scope: 本池的限定范围。
        old: 200 档里已经降价的往期候选。
        discounted: 已经降过价的干员 id。

    Returns:
        `Offer`。
    """
    label = TIER_LABELS.get(tier, "")

    if tier == TIER_FIVE:
        ids = _unique(up5)
        return Offer(
            tier=tier,
            label=label,
            candidates=ids,
            reason="" if ids else "本池 UP 5★ 名单未获取",
        )

    if tier == TIER_OLD:
        current = set(up6)
        rows = [item for item in old if item.char_id not in current]
        ids = _unique(item.char_id for item in rows)
        estimated = tuple(item.char_id for item in rows if item.estimated)
        return Offer(
            tier=tier,
            label=label,
            candidates=ids,
            estimated=tuple(_unique(estimated)),
            reason="" if ids else "本系列还没有到年限的往期限定可换",
        )

    if tier == TIER_CURRENT:
        cheap = set(discounted)
        ids = _unique(
            (*up6, *(char_id for char_id in limited_scope if char_id not in cheap))
        )
        return Offer(
            tier=tier,
            label=label,
            candidates=ids,
            reason="" if ids else "本池 UP 6★ 名单未获取",
        )

    return Offer(tier=tier, reason=f"不支持 {tier} 档")


def resolve(
    text: str, candidates: Sequence[str], name_of: Callable[[str], str]
) -> TargetMatch:
    """按名字在候选里找人。

    判定顺序是全名、前缀、包含：全名永远优先，否则「能天使」会把「新约能天使」误当全名；前缀
    优先于包含，否则「斯卡蒂」会先撞上「浊心斯卡蒂」。同一层命中多人时不猜，把命中的报回去让
    玩家补字——猜错一次就是几十份契约。

    Args:
        text: 玩家写的名字，可为空。
        candidates: 候选 id。
        name_of: 取名字的可调用。

    Returns:
        `TargetMatch`。`text` 为空且只有一名候选时直接命中该人，单人池不用写名字。
    """
    pool = _unique(candidates)
    if not pool:
        return TargetMatch()

    wanted = (text or "").strip()
    if not wanted:
        if len(pool) == 1:
            return TargetMatch(char_id=pool[0])
        return TargetMatch(options=pool)

    names = {char_id: name_of(char_id) for char_id in pool}

    exact = [char_id for char_id in pool if names[char_id] == wanted]
    if exact:
        return TargetMatch(char_id=exact[0])

    prefix = [char_id for char_id in pool if names[char_id].startswith(wanted)]
    if len(prefix) == 1:
        return TargetMatch(char_id=prefix[0])
    if prefix:
        return TargetMatch(options=tuple(prefix))

    contains = [char_id for char_id in pool if wanted in names[char_id]]
    if len(contains) == 1:
        return TargetMatch(char_id=contains[0])
    return TargetMatch(options=tuple(contains))
