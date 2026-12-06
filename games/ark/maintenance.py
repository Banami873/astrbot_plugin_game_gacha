"""方舟存档的惰性结算：清掉用户手上已经过期的水位组、契约与自选记录。

不做定时任务——用户下次抽卡时顺手清。理由是这些数据只影响「这个池还剩多少保底」，
池 id 不复用，过期行读不到也就不会算错；反过来加一个定时任务就要处理「插件没启动的
那几天」。清理失败只告警：多留几行过期水位不该挡住这次抽卡。
"""

from __future__ import annotations

import sqlite3

from astrbot.api import logger

from ...core import pity as pity_module

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"


def purge_expired_pity(store, *, uid: str, platform: str, groups, snapshot, now: int) -> None:
    """清掉这个用户手上已结束的限定、联动与跨年水位组。

    Args:
        store: 方舟存档对象。
        uid: 用户 id。
        platform: 平台标识。
        groups: 水位分组规则。
        snapshot: 能按 id 查池的快照。
        now: 当前时刻，unix 秒（UTC）。

    Raises:
        不吞异常，由调用方决定是否忽略。清理失败最多让旧行多留一会儿，不会算错水位。
    """
    try:
        dirt = pity_module.purge_expired(
            store,
            uid=uid,
            platform=platform,
            groups=groups,
            snapshot=snapshot,
            now=now,
        )
    except sqlite3.Error as exc:
        logger.warning(f"{_LOG} 清理过期水位失败：{exc}")
        return
    if dirt:
        logger.info(f"{_LOG} 已清理过期水位组：{dirt}")


def purge_finished_limited(
    store,
    *,
    uid: str,
    platform: str,
    snapshot,
    now: int,
    sessions: dict,
    keep: tuple[str, ...] | set[str] = (),
) -> None:
    """池结束时的惰性结算：删掉已结束池的 `limited_state` 与 `pool_choice` 行。

    删行而不是把 `contracts` 写成 0：池 id 不复用，删掉之后这一期的契约再也读不回来，等价于
    归零；写 0 还得再留一个「已作废」标记，否则下一次抽卡又读到同一条记录。自选记录同理。

    Args:
        store: 方舟存档对象。
        uid: 用户 id。
        platform: 平台标识。
        snapshot: 能按 id 查池的快照。
        now: 当前时刻，unix 秒（UTC）。
        sessions: 会话表，删掉自选记录时要一并清掉这个池的会话。
        keep: 不能删的池 id，如这次正在抽的那个。
    """
    if store is None or snapshot is None:
        return
    try:
        owned = store.limited_pool_ids(uid, platform)
    except sqlite3.Error as exc:
        logger.warning(f"{_LOG} 结算过期契约失败：{exc}")
        return
    if owned:
        dead = [
            pool_id
            for pool_id in owned
            if pool_id not in keep
            and ((found := snapshot.by_id(pool_id)) is None or found.end_time <= now)
        ]
        if dead:
            try:
                removed = store.delete_limited_pools(uid, platform, dead)
            except sqlite3.Error as exc:
                logger.warning(f"{_LOG} 结算过期契约失败：{exc}")
            else:
                if removed:
                    logger.info(f"{_LOG} 已作废 {removed} 个池的剩余契约：{dead}")

    try:
        chosen = store.choice_pool_ids(uid, platform)
    except sqlite3.Error as exc:
        logger.warning(f"{_LOG} 结算过期自选失败：{exc}")
        return
    if not chosen:
        return
    dead_choices = [
        pool_id
        for pool_id in chosen
        if pool_id not in keep
        and ((found := snapshot.by_id(pool_id)) is None or found.end_time <= now)
    ]
    if not dead_choices:
        return
    try:
        store.delete_choice_pools(uid, platform, dead_choices)
    except sqlite3.Error as exc:
        logger.warning(f"{_LOG} 结算过期自选失败：{exc}")
        return
    # 会话也一起扔掉：池都结束了，再「确认」也没有意义。
    for key, session in list(sessions.items()):
        if session.pool_id in dead_choices and getattr(session, "owner", "") == "ark":
            sessions.pop(key, None)
