"""干员的入池时点：历史池回放时，按开池时刻判断谁当时已经能出。

当期名册是「现在」的快照：老干员被分流进中坚池、新干员陆续加入标准池。直接拿它
回放 2020 年的池，非 UP 候选里会出现 2021–2026 年才实装的干员——玩家在历史池
「歪出」穿越干员。本模块给每名干员派生一个**常驻池首见时刻**，抽历史池时把候选
裁到开池时点之前。

判据（用户 2026-11-27 拍板）：

- **常驻池首见**：干员首次作为常驻标准寻访 / 常驻中坚寻访 UP 出现的档期。它比
  「任意池首见」严——维娜·维多利亚 2024-10 在单 UP 池首发、2026-06 才进常驻，
  用前者会把她错误地放进 2024–2025 其他池的常驻候选。
- **没有常驻首见、但有任意池首见**：只从限时 / 联动 / 限定池出的人（限定与联动
  干员），以及只在限时池当过 UP、尚未进常驻的新干员。用任意池首见当下界，至少
  保证「首发之前不可出」。
- **两种首见都没有**：3★ 与开服期的部分 4★ 从不进 UP 名单，视为开服即在池。

`available_at()` 只回答「该干员在这一时刻有没有可能从常驻侧出」。名单快照偶有错配
（2020 年的池挂上了当年 9 月才实装的温蒂），所以连 UP 也照此时点判断，不单独放行。

`channels_at()` 处理另一个方向的失真：中坚寻访 2023-04 才开，老干员当时都在标准池，
如今快照把他们标记为 `classic`。还原这一点，否则裁完未来干员后早期池直接抽空。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Mapping

from . import banners as banner_module
from . import pools as pool_module
from .roster import CHANNEL_CLASSIC, CHANNEL_STANDARD

# 只有这两节的 UP 算「进了常驻池」。中坚寻访在 2023-04 才开，之前的常驻只有标准一节。
PERMANENT_SECTIONS: frozenset[str] = frozenset(
    {banner_module.SECTION_NORMAL, banner_module.SECTION_CLASSIC}
)


@dataclass(frozen=True)
class DebutIndex:
    """干员首见时刻表。

    缺键表示开服即在池。

    Args:
        standard: 常驻侧首见时刻，`{char_id: unix 秒}`。
        any_pool: 任意池的首见时刻，常驻没有时退回这份。
    """

    permanent: Mapping[str, int]
    any_pool: Mapping[str, int]

    def available_at(self, char_id: str, moment: int) -> bool:
        """这一时刻该干员是否已进入寻访池（常驻侧）。

        Args:
            char_id: 干员 id。
            moment: 开池时刻，unix 秒。

        Returns:
            首见时刻不晚于 `moment` 时返回 True；表里没有这个人时也返回 True（开服即在池）。
        """
        return self.debut_of(char_id) <= moment

    def debut_of(self, char_id: str) -> int:
        """这名干员的首见时刻。

        Args:
            char_id: 干员 id。

        Returns:
            常驻首见优先，没有时退回任意池首见，再没有视为 0。
        """
        moment = self.permanent.get(char_id)
        if moment is not None:
            return moment
        return self.any_pool.get(char_id, 0)


def build(banners, snapshot) -> DebutIndex:
    """从名单快照与卡池快照派生首见表。

    `banners.json` 的条目没有开池时刻，时刻一律取卡池骨架里同 id 的 `open_time`——与抽卡时
    `pool.open_time` 同源，不会因为两份数据各存一份时间而错开一天。骨架里找不到对应池的条目
    跳过：连开池时刻都不知道，宁可不记。

    Args:
        banners: 名单快照。
        snapshot: 卡池快照。

    Returns:
        `DebutIndex`。
    """
    permanent: dict[str, int] = {}
    any_pool: dict[str, int] = {}
    for pool_id, banner in banners.by_pool.items():
        pool = snapshot.by_id(pool_id) if snapshot is not None else None
        if pool is None:
            continue
        moment = int(pool.open_time)
        permanent_hit = banner.section in PERMANENT_SECTIONS
        for char_id in banner.up6 + banner.up5 + banner.up4:
            previous = any_pool.get(char_id)
            if previous is None or moment < previous:
                any_pool[char_id] = moment
            if not permanent_hit:
                continue
            previous = permanent.get(char_id)
            if previous is None or moment < previous:
                permanent[char_id] = moment
    return DebutIndex(permanent=permanent, any_pool=any_pool)


def first_classic_time(snapshot) -> int:
    """中坚寻访首次开池时刻。

    Args:
        snapshot: 卡池快照。

    Returns:
        unix 秒；快照里没有中坚池时返回 0，表示不还原。
    """
    moments = [
        int(pool.open_time)
        for pool in snapshot.pools
        if pool.rule_type in ("CLASSIC", "CLASSIC_DOUBLE")
    ]
    return min(moments) if moments else 0


def channels_at(channels: Collection[str], pool, snapshot) -> tuple[str, ...]:
    """还原开池时刻的基础池归属。

    2023-04 中坚寻访上线前，蓝毒、能天使这类老干员都在常驻标准寻访里；现在的快照把他们标成
    `classic`。历史池只裁未来干员、不还原这一点，2020 年的池裁完 6★ 与 5★ 候选直接为 0。

    Args:
        channels: 现在的基础池集合。
        pool: 要回放的池。
        snapshot: 卡池快照，用中坚首次开池时刻判断是否还原。

    Returns:
        开池时刻的基础池集合。
    """
    wanted = set(channels)
    if CHANNEL_STANDARD not in wanted:
        return tuple(channels)
    first = first_classic_time(snapshot)
    if first and pool.open_time < first:
        return tuple(dict.fromkeys((*channels, CHANNEL_CLASSIC)))
    return tuple(channels)
