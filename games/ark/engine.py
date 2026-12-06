"""《明日方舟》的抽卡语义：基础概率、软保底、星级内选人、新池前 N 抽保底。

`core/engine.py` 只管纯数学（算权重、抽一个星级、推计数），不知道 2/8/50/40 是什么；
方舟的那一组数字、以及「哪个星级里有哪些人能抽」在这里组装。

水位**按组**存，组键由 `core/pity.py` 从 `resources/ark/pity_groups.json` 翻译，
本模块不判断「这是不是限定池」——它只接收调用方算好的 `group_key`。

已接：水位分组、新池前 10 抽必出 5★、UP 名额与份额、限定池的 6★ 范围与
5 倍权重（剩余 30% 那部分）、选调（累计口径 / 连续口径，判定与计数在 `select.py`）、
联动保底（判定与计数在 `linkage.py`）、限定池 300 井（赠送不进结果条数）。
未接：寻访数据契约的兑换（issue 08）——契约本身已按「寻访数据契约」在存档层记账。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Sequence

from ...core import engine as core_engine
from .roster import Character, Roster
from . import linkage as linkage_module
from . import select as select_module
from .limited import PoolScope, filter_members

# 基础概率：6★ 2%、5★ 8%、4★ 50%、3★ 40%。
BASE_RATES: dict[int, float] = {6: 0.02, 5: 0.08, 4: 0.50, 3: 0.40}

# 方舟最高星级。core 不知道一套概率封顶几星（星铁、FGO、蔚蓝档案都是 5★），所以要显式告诉它。
TOP_STAR = 6

# 「六星概率递增」：前 50 抽恒为基础概率，第 51 抽起每抽 +2%，第 99 抽封顶。
SOFT_PITY_START = 50
SOFT_PITY_STEP = 0.02
HARD_PITY = 99

# 「新池前 10 抽保底」：前 N 抽内必出 5★ 以上。N 取官方字段 `guarantee5Count`（459 池全是 10），
# 这里只是「保底算几星」的下限——低于它就是没达成。
FIRST10_MIN_STAR = 5


@dataclass(frozen=True)
class Draft:
    """一次抽取的结果。

    名字在这里定下来，渲染层不用再查干员字典。

    Args:
        char_id: 干员 id。
        name: 显示名。
        star: 星级。
        select_threshold: 非 0 表示这一抽是选调锁定的，值是命中的档位阈值（如 150）。
        guarantee: 非空表示这一抽由保底机制产生，值是来源标签（如「联动保底」）。

    `select_threshold` 与 `guarantee` 分开记录，因为来源不同：选调只改「6★ 里是谁」，
    联动保底连星级都改。文案各自标注；渲染层不画这两个标记，图上只看出的是谁。
    """

    char_id: str
    name: str
    star: int
    select_threshold: int = 0
    guarantee: str = ""


@dataclass(frozen=True)
class Batch:
    """一批抽取的结果，以及抽完之后要写回存档的计数。

    Args:
        drafts: 本批抽出的干员。
        six_counter: 抽完之后的水位（6★ 计数）。
        pool_pulls: 本池累计抽数，含本批。
        first10_hit: 本池的 5★ 保底是否已经达成。
        select_state: 随抽卡事务一起写回的选调进度。
        linkage_state: 同样写回的联动保底进度。
        gift: 300 井赠送的干员；None 表示本批没有赠送。

    `pool_pulls` 与水位不是一回事：水位按池类分组跨池继承，池内抽数只属于这一个池，用来
    判断前 N 抽保底还剩几次机会。`gift` 不放进 `drafts`——抽卡事务要求「结果条数 == 扣的
    抽数」，放进去整批会被拒；渲染层要单独把它说出来，否则玩家不知道多了一个人。
    """

    drafts: tuple[Draft, ...]
    six_counter: int
    pool_pulls: int = 0
    first10_hit: bool = False
    select_state: select_module.SelectState = select_module.SelectState()
    linkage_state: linkage_module.LinkageState = linkage_module.LinkageState()
    gift: Draft | None = None

    def star_counts(self) -> dict[int, int]:
        """按星级统计本批各出了几个。

        Returns:
            星级 → 个数。没出过的星级不出现在字典里。
        """
        counts: dict[int, int] = {}
        for draft in self.drafts:
            counts[draft.star] = counts.get(draft.star, 0) + 1
        return counts


def guarantee_count_of(pool) -> int:
    """本池「前 N 抽必出 5★」的 N。

    Args:
        pool: 池对象，读 `guarantee5_avail` 与 `guarantee5_count`。

    Returns:
        抽数；官方关掉这项保底时返回 0，表示本池不做前 N 抽保底。

    N 取自官方字段 `guarantee5Count`，不写死 10：官方若把新池改成 20 抽，改数据即可，
    不用动代码。
    """
    return pool.guarantee5_count if pool.guarantee5_avail else 0


@dataclass(frozen=True)
class UpTargets:
    """本池的 UP 名单与份额，决定星级内怎么分。

    Args:
        six: 6★ 的 UP 名单。
        five: 5★ 的 UP 名单。
        four: 4★ 的 UP 名单。
        six_share: 6★ 里落在 `six` 上的份额。0.7 表示其余 6★ 分剩下的 30%，1.0 表示池内人选只有名单上这些。
        five_share: 5★ 里落在 `five` 上的份额，口径同 `six_share`。
        boost: 剩余份额里额外加权的人，即限定池的「同类最近三名限定」。
        boost_factor: `boost` 里每个人的权重倍数，其余人仍是 1 倍。
        six_range: 6★ 的可出范围（自选池）；非空时范围外的人一次都抽不到。
        five_range: 5★ 的可出范围，口径同 `six_range`。

    名单为空或份额为 0 时按等概率分配，这是「UP 名单未获取」的运行方式。`six_range` 与
    `six` 表达的不是一回事：`six` 是「其中加权的那几个」，`six_range` 是「全体候选」。
    中坚甄选 6★ 只出 12 名甄选对象，但只有自选的 2 名各占 25%、其余 10 名各 5%；只靠
    `six` 写不出后者，因为「其余人」取的是通道里的所有人，范围外的中坚干员会进来。
    """

    six: tuple[str, ...] = ()
    five: tuple[str, ...] = ()
    four: tuple[str, ...] = ()
    six_share: float = 0.0
    five_share: float = 0.0
    boost: tuple[str, ...] = ()
    boost_factor: float = 1.0
    six_range: tuple[str, ...] = ()
    five_range: tuple[str, ...] = ()

    def range_of(self, star: int) -> tuple[str, ...]:
        """该星级的可出范围。

        Args:
            star: 星级。6 及以上取 `six_range`，5 取 `five_range`。

        Returns:
            干员 id 元组；空元组表示不限，按通道取候选。
        """
        if star >= 6:
            return self.six_range
        if star == 5:
            return self.five_range
        return ()

    def ids_of(self, star: int) -> tuple[str, ...]:
        """该星级的 UP 名单。

        Args:
            star: 星级。6 及以上取 `six`，5 取 `five`，4 取 `four`。

        Returns:
            干员 id 元组；空元组表示这个星级没有 UP 名单。
        """
        if star >= 6:
            return self.six
        if star == 5:
            return self.five
        if star == 4:
            return self.four
        return ()

    def share_of(self, star: int) -> float:
        """该星级 UP 名单分走的份额。

        Args:
            star: 星级。6 及以上取 `six_share`，5 取 `five_share`。

        Returns:
            0 到 1 的份额；0 表示按等概率分配。

        4★ 及以下恒为 0：PRTS 只给「5★&4★」一列，区分二者要靠星级表，而 4★ 的权重差异
        对体验影响极小，本期按等概率。
        """
        if star >= 6:
            return self.six_share
        if star == 5:
            return self.five_share
        # 4★ 及以下不做 UP 加成：PRTS 只给「5★&4★」一列，区分二者要靠星级表，
        # 而 4★ 的权重差异对体验影响极小，本期按等概率。
        return 0.0

    def boost_of(self, star: int) -> tuple[str, ...]:
        """星级内的加权名单。

        Args:
            star: 星级。

        Returns:
            干员 id 元组。只有 6★ 返回 `boost`，其余星级返回空元组——往期权重提升只存在于 6★。
        """
        return self.boost if star >= 6 else ()


def member_weights(
    members: Sequence[Character],
    up_ids: Sequence[str],
    share: float,
    *,
    boost_ids: Sequence[str] = (),
    boost_factor: float = 1.0,
) -> list[float]:
    """星级内每个人的权重：UP 分走 `share`，其余人分走 `1-share` 并可按倍数加权。

    Args:
        members: 该星级在本池的候选。
        up_ids: UP 名单的 id，可以含不在 `members` 里的 id。
        share: UP 名单分走的份额，0 到 1。
        boost_ids: 另外加权的人。
        boost_factor: `boost_ids` 里每个人的权重倍数。

    Returns:
        与 `members` 等长的权重序列，顺序一致。

    算法在 `core/engine.member_weights`，它只认 id；这里把干员摊成 id 再对齐回人数，
    core 不需要认识干员。四条份额规则（常驻与限定 50%、限定 70%、自选 100%）的差别
    只在 `share` 的数字，由调用方传进来。
    """
    return core_engine.member_weights(
        [member.char_id for member in members],
        up_ids,
        share,
        boost_ids=boost_ids,
        boost_factor=boost_factor,
    )


def _choose_member(
    members: Sequence[Character],
    up_ids: Sequence[str],
    share: float,
    rng: core_engine.RandomLike,
    *,
    boost_ids: Sequence[str] = (),
    boost_factor: float = 1.0,
) -> Character:
    """星级内按权重选一个人。

    Args:
        members: 该星级在本池的候选，不可为空。
        up_ids: UP 名单的 id。
        share: UP 名单分走的份额。
        rng: 随机源。
        boost_ids: 另外加权的人。
        boost_factor: `boost_ids` 里每个人的权重倍数。

    Returns:
        `members` 里的一位。名单与本池候选不交叉时按等概率选，不会因为 UP 名单属于别的池
        （数据错配）而抽不出人。

    权重规则见 `member_weights`。限定池的「同类最近三名限定 5 倍权重」走同一个入口，
    官方原文是「获得的 6★ 不是当期出率提升干员的场合」，等价于「剩余 30% 里加权」。
    全部等权时走 `core_engine.pick_member` 的快路径，保证同一随机种子下与旧行为一致。
    """
    weights = member_weights(
        members,
        up_ids,
        share,
        boost_ids=boost_ids,
        boost_factor=boost_factor,
    )
    if all(weight == weights[0] for weight in weights):
        # 等权时走更快的那条（也保证同一随机种子下与旧行为完全一致）。
        return core_engine.pick_member(members, rng)
    return core_engine.pick_member_weighted(members, weights, rng)


def candidates(
    roster: Roster,
    pool,
    star: int,
    *,
    channels: Collection[str],
    scope: PoolScope | None = None,
    range_ids: Collection[str] = (),
    as_of: int = 0,
    index=None,
) -> tuple[Character, ...]:
    """某一星级在本池的候选。

    Args:
        roster: 干员名册。
        pool: 池对象，读 `char_ids`（官方整池名单）。
        star: 星级。
        channels: 基础池通道（标准 / 中坚 / 联动），只取属于这些通道的人。
        scope: 限定池的 6★ 范围（同系列且已解限）；非限定池传 None。
        range_ids: 自选池该星级的可出范围；空表示不限。
        as_of: 历史池的开池时刻（Unix 时间戳）；0 表示当期池，不裁剪。
        index: 提供首见时刻的索引，`as_of` 非 0 时必需。

    Returns:
        干员元组。三处窄化都可能把这一档筛空，筛空时退回上一步的集合：范围筛空退回通道全集，
        时点筛空退回未裁剪的集合，`char_ids` 筛空退回 `members`。

    `channels` 不是可选优化而是正确性的一部分：不按基础池过滤，等于把标准、中坚、联动
    三类人混进同一个池，联动干员会从标准池里冒出来。名单池（`char_ids` 非空，如卫戍寻访
    的 10 名 6★）只在这些人之内抽，名单里没有该星级的人时退回基础池全量——池子只限定了
    6★，5★ 及以下仍按常规出。`as_of` 非零时连 UP 也按开池时点裁剪：名单快照偶有错配
    （2020 年的池挂上当年 9 月才实装的干员），不守时点等于把未来干员放回来。
    """
    members = roster.of_rarity(star, channels=channels)
    scoped = filter_members(members, scope if star >= 6 else None)
    if not scoped and members:
        # 范围把这一档筛空了（限定数据缺失、系列判不出来）：退回「不筛」。
        # 多放进几个人只影响手感，筛空会让整池抽不出 6★——与「数据双源与降级」的降级链同一个取舍。
        scoped = members
    members = scoped
    if range_ids:
        wanted = set(range_ids)
        narrowed = tuple(c for c in members if c.char_id in wanted)
        # 范围与通道完全不交叉（快照没跟上、范围里全是别的池的人）时退回通道：
        # 自选池一旦抽不出该星级，整池就废了，比多出几个人难看得多。
        if narrowed:
            members = narrowed
    if as_of and index is not None:
        # UP 放行也守时点：名单错配时宁可少一个加成，也不能放进穿越干员。
        narrowed = tuple(
            c for c in members if index.available_at(c.char_id, as_of)
        )
        # 裁空说明这份快照的时点数据对不上（名单缺了那个星级）：宁可放行全部，也不让
        # 历史池抽不出人——与 `scope` 裁空时的降级同一个取舍。
        if narrowed:
            members = narrowed
    if not pool.char_ids:
        return members
    listed = set(pool.char_ids)
    narrowed = tuple(c for c in members if c.char_id in listed)
    return narrowed or members


def draw_batch(
    roster: Roster,
    pool,
    *,
    counter: int,
    times: int,
    rng: core_engine.RandomLike,
    channels: Collection[str],
    pool_pulls: int = 0,
    first10_hit: bool = False,
    up: UpTargets | None = None,
    scope: PoolScope | None = None,
    select: select_module.SelectBook | None = None,
    select_state: select_module.SelectState | None = None,
    linkage: linkage_module.LinkageBook | None = None,
    linkage_state: linkage_module.LinkageState | None = None,
    well_at: int = 0,
    well_target: str = "",
    well_claimed: bool = False,
    as_of: int = 0,
    index=None,
) -> Batch:
    """连抽若干次，返回结果与抽完之后要写回存档的计数。

    Args:
        roster: 干员名册。
        pool: 池对象。
        counter: 抽之前的水位（6★ 计数）。
        times: 抽数，必须为正。
        rng: 随机源。
        channels: 基础池通道。
        pool_pulls: 本池抽之前已经抽了几次。
        first10_hit: 本池的 5★ 保底是否已经达成。
        up: 本池的 UP 名单与份额；None 表示没有 UP。
        scope: 限定池的 6★ 范围；非限定池传 None。
        select: 选调规则（累计口径或连续口径）；None 表示这个池没有选调。
        select_state: 这份存档里的选调进度。
        linkage: 联动保底规则；None 表示这个池没有联动保底。
        linkage_state: 这份存档里的联动保底进度。
        well_at: 300 井的抽数门槛；0 表示本池没有井。
        well_target: 井赠送的干员 id。
        well_claimed: 本池的井是否已经领过。
        as_of: 历史池的开池时刻；0 表示当期池。
        index: 提供首见时刻的索引。

    Returns:
        `Batch`。`drafts` 恰好 `times` 条；水位按每次结果推进（出 6★ 归零，否则 +1）；
        本池前 N 抽内必有一条 5★ 以上，除非 `first10_hit` 已为真或官方关掉了这项保底。

    Raises:
        ValueError: `times` 不为正，或名册为空，或某个星级在本基础池一个人都没有。最后一种
            说明干员快照缺了整档，此时让指令报错好过静默发一张空白。

    前 N 抽保底只看池内第几抽，与水位无关：`pool_pulls` 是抽之前已经抽了几次，「第 N 抽」
    正好是 `pool_pulls + 1 == N` 那一次。`first10_hit` 一旦为真，本池再没有这条保底——即
    每个池只有第一次十连受保护，达成之后第 N 抽往后全按概率走，全 3★ 也不补。

    三条规则的顺序是硬约定：前 N 抽保底抬星级下限 → 联动保底把星级直接抬到 6★ → 选调在
    摇出 6★ 之后决定是谁。选调命中时直接落锁定目标，不再走 UP 份额那套权重，否则累计 150
    抽后仍有 50% 抽到非 UP，规则就失效了。`select.note` 与 `linkage.note` 在每抽末尾推进
    计数，数的是寻访次数，所以 3★ 也计入。300 井用「本池累计抽数走到 `well_at` 的那一刻」
    判定，而不是「这一抽是不是第 300 抽」：十连从 295 抽到 305 时，中间那一次就跨过去了。
    """
    if times <= 0:
        raise ValueError(f"抽数必须为正，收到 {times}")
    if not len(roster):
        raise ValueError("干员数据为空，无法抽取")

    guarantee = guarantee_count_of(pool)
    targets = up or UpTargets()
    current = max(0, counter)
    pulls = max(0, pool_pulls)
    hit = first10_hit
    book = select
    picked = select_state or select_module.SelectState()
    link = linkage
    linked = linkage_state or linkage_module.LinkageState()
    drafts: list[Draft] = []
    claimed = well_claimed
    gift: Draft | None = None
    for _ in range(times):
        table = core_engine.weights(
            current,
            rates=BASE_RATES,
            step=SOFT_PITY_STEP,
            soft_start=SOFT_PITY_START,
            top_star=TOP_STAR,
        )
        star = core_engine.pick_star(table, rng)
        # 这是本池第 N 抽，前面还没出过 5★ 以上：兜底。第 N 抽之后不再强制，
        # 否则一个前 N 抽没记账的旧存档会在之后每一抽都白送 5★。
        if not hit and guarantee and pulls + 1 == guarantee:
            star = core_engine.raise_floor(
                star, floor=FIRST10_MIN_STAR, top_star=TOP_STAR, weights_=table, rng=rng
            )

        # 联动保底：把星级直接抬到 6★，比「前 N 抽必出 5★」更强，所以排在它之后。
        # 它改的是星级本身，与选调（只改 6★ 里是谁）不是一回事。
        force, forced_target = (
            link.force_six(linked, pulls) if link is not None else (False, "")
        )
        if force:
            star = 6

        pool_chars = candidates(
            roster,
            pool,
            star,
            channels=channels,
            scope=scope,
            range_ids=targets.range_of(star),
            as_of=as_of,
            index=index,
        )
        if not pool_chars:
            raise ValueError(f"干员数据里没有 {star}★ 干员，请重新生成快照")

        # 锁定目标必须在本池候选里。不在（名单与本池基础池不交叉）就当作没锁，但星级仍然
        # 是 6★——规则要的是「必得联动 6★」，不是「必得一个不在池里的人」。
        if forced_target and not any(c.char_id == forced_target for c in pool_chars):
            forced_target = ""
        if force and not forced_target:
            # 旧代不点名：从 UP 名单里挑一个。挑不到说明名单与本池不交叉，
            # 这一抽就不标保底了，否则文案会写「联动保底」却没落在任何人身上。
            wanted = set(targets.six)
            picks = [c for c in pool_chars if c.char_id in wanted]
            if picks:
                forced_target = picks[rng.randrange(len(picks))].char_id
            else:
                force = False

        # 5★ 选调（只有新代有）：与出没出 5★ 无关，先取候选。
        five_lock: tuple[str, ...] = ()
        five_locked = False
        if star == 5 and link is not None:
            five_lock = link.five_targets(linked, pulls)

        # 选调：本抽之前已经累计够档，这一抽的 6★ 就必须是锁定目标。
        locked_id = ""
        threshold = 0
        if star >= 6 and not forced_target and book is not None:
            outcome = book.hit(picked, pulls, rng)
            if outcome is not None:
                hit_info, advanced = outcome
                if any(c.char_id == hit_info.char_id for c in pool_chars):
                    locked_id = hit_info.char_id
                    threshold = hit_info.threshold
                    picked = advanced
                # 锁的人不在本池候选里（名单与本池基础池不交叉）时什么都不做：
                # 存档不置位，这一抽按正常权重走，下个 6★ 还会再试一次。

        if locked_id:
            chosen = next(c for c in pool_chars if c.char_id == locked_id)
        elif forced_target:
            chosen = next(c for c in pool_chars if c.char_id == forced_target)
        else:
            five_picks = (
                [c for c in pool_chars if c.char_id in set(five_lock)] if five_lock else []
            )
            if five_picks:
                chosen = five_picks[rng.randrange(len(five_picks))]
                five_locked = True
            else:
                chosen = _choose_member(
                    pool_chars,
                    targets.ids_of(star),
                    targets.share_of(star),
                    rng,
                    boost_ids=targets.boost_of(star),
                    boost_factor=targets.boost_factor,
                )
        drafts.append(
            Draft(
                char_id=chosen.char_id,
                name=chosen.name,
                star=star,
                select_threshold=threshold,
                guarantee=(
                    "联动保底"
                    if forced_target
                    else ("联动 5★ 选调" if five_locked else "")
                ),
            )
        )
        if star >= FIRST10_MIN_STAR:
            hit = True
        pulls += 1
        if book is not None:
            # 连续口径的计数：每抽一次推进一步（UP 归零、其余 +1），与出没出 6★ 无关。
            picked = book.note(picked, star, chosen.char_id)
        if link is not None:
            linked = link.note(linked, star, chosen.char_id)
        current = core_engine.advance(star, current, top_star=TOP_STAR)
        # 300 井：本池累计抽数走到阈值那一刻赠送。与这一抽本身无关——它不产契约、不动水位，
        # 只是多进仓库一个人。目标不在干员表里（数据缺失）时不赠送也不置位，下次还能补。
        if well_at and not claimed and pulls == well_at and well_target:
            member = roster.get(well_target)
            if member is not None:
                gift = Draft(
                    char_id=member.char_id,
                    name=member.name,
                    star=member.rarity,
                    guarantee="300 井",
                )
                claimed = True
    return Batch(tuple(drafts), current, pulls, hit, picked, linked, gift)


def distance_text(counter: int) -> str:
    """距离 6★ 硬保底还有几抽。

    Args:
        counter: 当前水位。

    Returns:
        形如「还有 47 抽」的文案。
    """
    return f"还有 {core_engine.distance_to_hard_pity(counter, hard_pity=HARD_PITY)} 抽"


def draft_ids(batch: Batch) -> Sequence[str]:
    """本批结果的干员 id 序列，给存档层入账。

    Args:
        batch: 一批抽卡结果。

    Returns:
        id 列表，顺序与 `batch.drafts` 一致。
    """
    return [draft.char_id for draft in batch.drafts]
