"""抽卡内核：概率表、计数推进、按权重抽取。

三段式（见 `docs/MODULES.md`）：`weights` 算出各星级权重、`pick_star` 按权重落到一个星级、
`advance` 推进水位计数。三者都是纯函数——不读时钟、不碰数据库、不用全局随机源：
随机数发生器由调用方注入，测试才能用固定种子复现同一批结果。

另外两个同形的件：`member_weights` 管「同一星级内怎么分」（UP 占份额、其余按倍数），
`raise_floor` 管「不足某个下限时抬上去」（每池前 N 抽、每十连必出）。

本模块不知道「方舟」，也不知道星级叫什么、有几档、最高是几星。基础概率、软保底起点、
最高星级这些数字全部由调用方传入，方舟的那一份在 `games/ark/engine.py`。

公开：RandomLike、DEFAULT_TOP_STAR、six_rate、weights、advance、pick_star、
      pick_member、pick_member_weighted、distance_to_hard_pity、member_weights、
      raise_floor
不做什么：不读时钟、不碰数据库、不用全局随机源、不拼文案。随机数发生器一律由调用方
注入，测试才能用固定序列复现同一批结果。
"""

from __future__ import annotations

from typing import Mapping, Protocol, Sequence, TypeVar

__all__ = [
    "DEFAULT_TOP_STAR",
    "RandomLike",
    "advance",
    "distance_to_hard_pity",
    "member_weights",
    "pick_member",
    "pick_member_weighted",
    "pick_star",
    "raise_floor",
    "six_rate",
    "weights",
]

# `weights` / `advance` 的默认最高星级。方舟是 6★，星铁与蔚蓝档案 5★ 封顶、FGO 是 5★
# 且从者礼装同为 5★，所以调用方**应当**显式传自己的最高星级；这里给 6 只是为了让既有
# 调用不必一次性全改。
DEFAULT_TOP_STAR = 6

T = TypeVar("T")


class RandomLike(Protocol):
    """随机源需要的最小接口。

    这样测试可以传入固定序列的假随机源，不必去猜 `random.Random(seed)` 在某个 Python 版本里
    的具体取值。
    """

    def random(self) -> float:
        """取 [0,1) 的浮点数。"""
        ...

    def randrange(self, stop: int) -> int:
        """取 `[0, stop)` 的整数。"""
        ...


def six_rate(
    counter: int,
    *,
    base: float = 0.02,
    step: float = 0.02,
    soft_start: int = 50,
) -> float:
    """算这一抽的最高星级概率。

    Args:
        counter: 本抽之前连续未出最高星级的次数。
        base: 基础概率，默认 0.02。
        step: 软保底起点之后每一抽增加的概率，默认 0.02。
        soft_start: 前多少抽维持基础概率，默认 50；第 51 抽起开始增加。

    Returns:
        概率，落在 [0, 1]，第 99 抽时到 1.0。`counter` 为负时按 0 计算：水位不该出现负数，
        脏数据造出来时也不该算出负概率。
    """
    extra = max(0, counter - (soft_start - 1))
    return min(1.0, max(0.0, base + step * extra))


def weights(
    counter: int,
    *,
    rates: Mapping[int, float] | None = None,
    step: float = 0.02,
    soft_start: int = 50,
    top_star: int = DEFAULT_TOP_STAR,
) -> dict[int, float]:
    """按水位算出各星级权重。

    Args:
        counter: 本抽之前连续未出最高星级的次数。
        rates: 基础概率表，缺省为 `{6: 0.02, 5: 0.08, 4: 0.5, 3: 0.4}`。
        step: 软保底每抽的增幅，默认 0.02。
        soft_start: 软保底起点，默认 50。
        top_star: 这套概率里的最高星级，方舟 6、星铁与 FGO 5。

    Returns:
        形如 `{6: 0.02, 5: 0.08, 4: 0.5, 3: 0.4}` 的字典，各档之和为 1（浮点误差内），每档
        都大于 0。最高星级被抬高后，其余各档按原比例分剩下的概率，所以「2/8/50/40」在任意
        水位下都保持 8:50:40 的相对关系。

    Raises:
        ValueError: `rates` 里没有 `top_star` 这一档（调用方传错了最高星级），或除它以外的
        基础概率之和为 0（剩余概率无处可分）。
    """
    table = dict(rates) if rates is not None else {6: 0.02, 5: 0.08, 4: 0.50, 3: 0.40}
    if top_star not in table:
        raise ValueError(f"基础概率表缺少最高星级 {top_star}")
    top = six_rate(counter, base=table[top_star], step=step, soft_start=soft_start)
    others = {star: p for star, p in table.items() if star != top_star}
    total = sum(others.values())
    if total <= 0:
        raise ValueError("除最高星级外的基础概率之和必须大于 0")
    rest = 1.0 - top
    result = {top_star: top}
    for star, p in others.items():
        result[star] = rest * p / total
    return result


def advance(star: int, counter: int, *, top_star: int = DEFAULT_TOP_STAR) -> int:
    """推进水位。

    Args:
        star: 这一抽出的星级。
        counter: 本抽之前的水位。
        top_star: 最高星级，达到或超过它即归零。

    Returns:
        出最高星级时为 0，否则为 `counter + 1`。出最高星后是 0 而不是 1——差这一格会让硬
        保底晚一抽。`counter` 为负时按 0 计算。
    """
    if star >= top_star:
        return 0
    return max(0, counter) + 1


def pick_star(weights_: Mapping[int, float], rng: RandomLike) -> int:
    """按权重落一个星级。

    从高星往低星累加，取第一个越过的区间。

    Args:
        weights_: 各星级权重，来自 `weights()`。
        rng: 随机源。

    Returns:
        `weights_` 里存在的键。权重之和不足 1（脏数据）时返回最低星级，不抛异常——抽卡失败
        比抽到低星更让人困惑。
    """
    total = sum(w for w in weights_.values() if w > 0)
    if total <= 0:
        return min(weights_)
    roll = rng.random() * total
    acc = 0.0
    for star in sorted(weights_, reverse=True):
        weight = weights_[star]
        if weight <= 0:
            continue
        acc += weight
        if roll < acc:
            return star
    return min(weights_)


def pick_member(members: Sequence[T], rng: RandomLike) -> T:
    """在候选里等概率取一个。

    Args:
        members: 候选序列。
        rng: 随机源。

    Returns:
        `members` 里的一项。

    Raises:
        ValueError: 候选为空。调用方必须先确认该星级有人可抽，静默返回占位符会让「抽到了谁」
        变成一笔查不清的账。
    """
    if not members:
        raise ValueError("候选为空")
    return members[rng.randrange(len(members))]


def pick_member_weighted(
    members: Sequence[T], weights_: Sequence[float], rng: RandomLike
) -> T:
    """按权重在候选里取一个，用于 UP 占多数、其余按比例分剩余概率。

    Args:
        members: 候选序列。
        weights_: 与 `members` 一一对应的权重。
        rng: 随机源。

    Returns:
        `members` 里的一项。权重长度与候选数不等、或权重全为 0 时退回等概率：配置写错只该让
        UP 加成失效，不该让抽卡失败。

    Raises:
        ValueError: 候选为空。
    """
    if not members:
        raise ValueError("候选为空")
    if len(weights_) != len(members) or sum(w for w in weights_ if w > 0) <= 0:
        return pick_member(members, rng)
    total = sum(w for w in weights_ if w > 0)
    roll = rng.random() * total
    acc = 0.0
    for member, weight in zip(members, weights_):
        if weight <= 0:
            continue
        acc += weight
        if roll < acc:
            return member
    return members[-1]


def distance_to_hard_pity(
    counter: int, *, hard_pity: int = 99
) -> int:
    """距离最高星级硬保底还剩几抽。

    Args:
        counter: 当前水位。
        hard_pity: 硬保底抽数，默认 99。

    Returns:
        剩余抽数，至少为 1；`counter` 已达到 `hard_pity` 时也返回 1。
    """
    return max(1, hard_pity - max(0, counter))


def member_weights(
    item_ids: Sequence[str],
    up_ids: Sequence[str],
    share: float,
    *,
    boost_ids: Sequence[str] = (),
    boost_factor: float = 1.0,
) -> list[float]:
    """星级内每个候选的权重。

    UP 名单分走 `share`，其余候选分走 `1-share`；`boost_ids` 里的候选在剩余份额内按
    `boost_factor` 加权。四款游戏都是这一个句式，差别只在 `share` 的数字：方舟 6★ 50%、
    限定 70%、自选 100%；星铁 50%（光锥 75%）；FGO ★5 的 80%；蔚蓝档案 3★ 的 23%。

    单独拆出来是为了能精确断言倍数：这里 `权重(加权者) / 权重(其他人)` 精确等于
    `boost_factor`，靠抽样只能在 ±15% 的噪声里猜。

    Args:
        item_ids: 候选 id，按池内顺序。
        up_ids: UP 名单；与候选不交叉时退回等权。
        share: UP 名单占的份额，取值 0–1。
        boost_ids: 需要按倍数加权的候选。
        boost_factor: 加权倍数；`boost_ids` 为空时不生效。

    Returns:
        与 `item_ids` 等长的非负权重表。`share >= 1` 时名单内等分、名单外为 0。
    """
    up_wanted = set(up_ids)
    up = [item for item in item_ids if item in up_wanted]
    if not up or share <= 0 or len(up) == len(item_ids):
        # 没有可用名单、或名单等于全池：等权。「名单等于全池」时 share=1 也没意义，
        # 因为剩下的份额无人可给，等权正是官方那种「池内只有名单上这些人」的形态。
        return [1.0] * len(item_ids)
    if share >= 1.0:
        # 剩余份额无人可给：名单内等分，名单外为 0。
        each = 1.0 / len(up)
        return [each if item in up_wanted else 0.0 for item in item_ids]
    boosted = set(boost_ids)
    factor = boost_factor if boosted else 1.0
    rest = [item for item in item_ids if item not in up_wanted]
    rest_raw = [factor if item in boosted else 1.0 for item in rest]
    total_rest = sum(rest_raw)
    up_weight = share / len(up)
    weight_of = {item: up_weight for item in up}
    for item, raw in zip(rest, rest_raw):
        weight_of[item] = (1.0 - share) * raw / total_rest
    return [weight_of[item] for item in item_ids]


def raise_floor(
    star: int,
    *,
    floor: int,
    top_star: int,
    weights_: Mapping[int, float],
    rng: RandomLike,
) -> int:
    """把一次不足 `floor` 的结果抬到 `floor` 以上。

    规则原文是「先按最高星级概率判定，未中则落 `floor`」——方舟前 10 抽必出 5★、蔚蓝档案
    十连必出 2★ 都是这个句式，所以门槛取当前权重表里最高星那一项。这一抽本来就在 `floor`
    以上时直接放过，不再消耗随机数，否则会改变后续的抽样序列。

    Args:
        star: 这一抽原本的星级。
        floor: 本次抽卡的最低星级。
        top_star: 最高星级。
        weights_: 当前权重表，用来取 `top_star` 的概率。
        rng: 随机源。

    Returns:
        要么是传入的 `star`，要么是 `floor` 或 `top_star`，不会低于 `floor`。
    """
    if star >= floor:
        return star
    return top_star if rng.random() < weights_.get(top_star, 0.0) else floor
