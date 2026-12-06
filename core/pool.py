"""卡池骨架：哪个池、什么时候能抽。

四个游戏的池子都躲不开这三件事——内部 id、开池时刻、结束时刻——而且开闭判定一致：
官方表里两个池首尾相接是常态，所以开池含、结束不含。这条判定抽在这里，游戏模块继承
即可，不必各写一遍。

公开：PoolBase
不做什么：不认识池名、池型、UP 名单与保底参数，也不读时钟——`is_active` 的时刻由
调用方传。池名尤其明显：方舟的名字要经 PRTS 兜底、还要补官方前缀
（`games/ark/pools.py` 的 `display_name`），星铁的名字直接来自官方接口，两者
没有公共形状。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["PoolBase"]


@dataclass(frozen=True)
class PoolBase:
    """一个卡池的最小骨架：id、开池与结束时刻。

    Args:
        pool_id: 官方池 id，原样保存，含义由各游戏解释。
        open_time: 开池时刻，unix 秒（UTC）。
        end_time: 结束时刻，unix 秒（UTC）。等于它时算已结束。
    """

    pool_id: str
    open_time: int  # unix 秒，UTC
    end_time: int  # unix 秒，UTC；等于它就算已结束

    def is_active(self, now: int) -> bool:
        """这个池在给定时刻能否抽。

        Args:
            now: 当前时刻，unix 秒（UTC）。时钟由调用方读，本模块不读。

        Returns:
            `open_time <= now < end_time` 时为 True。两个池首尾相接时，前一池结束的那一刻，
            后一池已经开始。
        """
        return self.open_time <= now < self.end_time
