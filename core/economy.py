"""抽数经济：建号、签到、管理员加减抽数。

只碰 `users` 表，且只通过 `Store` 的方法碰——写库的只有 `core/store.py`（通用表）
与 `games/ark/store.py`（方舟各表），业务代码不自己拼 SQL。
这里负责判定（今天签过没有、该发多少、扣到负数怎么算），写入的原子性交给 SQL。

「今天」由调用方传入 `YYYY-MM-DD`，不让本模块自己读时钟：签到按自然日算，测试要能把
日期写死；线上由 `local_day()` 取游戏时区（UTC+8）的当天。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from . import config_spec

__all__ = [
    "CST",
    "DEFAULT_NEWBIE_BONUS",
    "DEFAULT_SIGNIN_REWARD",
    "MAX_ADJUST",
    "AdjustResult",
    "RegisterResult",
    "SigninResult",
    "User",
    "adjust",
    "ensure_user",
    "format_delta",
    "local_day",
    "now_iso",
    "sign_in",
]

# 与 games/ark/pools.py 的 CST 同值。刻意各写一份而不是互相 import：core 不认游戏，
# 而方舟那边也不该为了一个时区依赖经济模块。
CST = timezone(timedelta(hours=8))

# 纯函数的缺省参数，取值来自 schema：不在这里另存一份数字，改默认值只改 `_conf_schema.json`。
# 调用点从 `Settings` 读入后显式传入，这几个常量只给「没接外壳」的调用与单测用。
DEFAULT_SIGNIN_REWARD = config_spec.default_of("signin_reward")
DEFAULT_NEWBIE_BONUS = config_spec.default_of("newbie_bonus")
MAX_ADJUST = config_spec.default_of("max_adjust")


def local_day(moment: datetime | None = None) -> str:
    """游戏时区（UTC+8）的当天日期。

    Args:
        moment: 要换算的时刻，不传就取当前时刻。

    Returns:
        形如 `2026-11-15` 的字符串，用作 `last_signin` 的取值。
    """
    return (moment or datetime.now(CST)).astimezone(CST).strftime("%Y-%m-%d")


def now_iso(moment: datetime | None = None) -> str:
    """带时区的 ISO 时间戳。

    Args:
        moment: 要换算的时刻，不传就取当前时刻。

    Returns:
        形如 `2026-11-15T20:30:00+08:00` 的字符串，精确到秒，用作 `created_at`。
    """
    return (moment or datetime.now(CST)).astimezone(CST).isoformat(timespec="seconds")


@dataclass(frozen=True)
class User:
    """一个用户的抽数档案。

    Args:
        uid: 平台内的用户 id。
        platform: 平台标识，与 uid 一起构成主键。
        tickets: 当前抽数，不会被写成负数。
        created_at: 建档时刻，格式见 `now_iso()`。
        last_signin: 上次签到的日期 `YYYY-MM-DD`；从未签到时为 None。
    """

    uid: str
    platform: str
    tickets: int
    created_at: str
    last_signin: str | None


@dataclass(frozen=True)
class RegisterResult:
    """建号结果。

    Args:
        user: 建号后的档案，一定存在于库中。
        created: 这次调用是否真的建了号。False 表示用户早就存在。
        bonus: 本次发出的新人礼抽数；用户已存在时为 0。
    """

    user: User
    created: bool
    bonus: int


@dataclass(frozen=True)
class SigninResult:
    """签到结果。

    Args:
        already: 今天是否已经签过。True 时抽数没变。
        tickets: 签到后的抽数余额。
        gained: 本次实际增加的抽数；重复签到时为 0。
    """

    already: bool
    tickets: int
    gained: int


@dataclass(frozen=True)
class AdjustResult:
    """改抽数的结果。

    Args:
        applied: 实际改动量，可能小于请求的 `delta`：扣到 0 就停。
        tickets: 改动后的余额。
    """

    applied: int
    tickets: int


def _to_user(row: dict[str, Any]) -> User:
    """把 `users` 表的一行转成 `User`。"""
    return User(
        uid=str(row["uid"]),
        platform=str(row["platform"]),
        tickets=int(row["tickets"]),
        created_at=str(row["created_at"]),
        last_signin=row["last_signin"],
    )


def ensure_user(
    store,
    uid: str,
    platform: str,
    *,
    bonus: int = DEFAULT_NEWBIE_BONUS,
    moment: datetime | None = None,
) -> RegisterResult:
    """保证用户存在，第一次见到时发新人礼。

    Args:
        store: 通用存档对象，提供 `get_user` 与 `insert_user`。
        uid: 平台内的用户 id。
        platform: 平台标识。
        bonus: 新人礼抽数，默认 `DEFAULT_NEWBIE_BONUS`。
        moment: 建档时刻，测试传入固定值以控制 `created_at`。

    Returns:
        `RegisterResult`，其中 `user` 一定存在于库中。并发调用时只有插入成功的那一次带
        新人礼，由 `INSERT OR IGNORE` 的 rowcount 决定。

    Raises:
        RuntimeError: 插入后读不回来，只可能是库被外部删除。其余异常原样抛出，不静默
        吞掉——吞掉会让用户以为抽数丢了。
    """
    existing = store.get_user(uid, platform)
    if existing is not None:
        return RegisterResult(_to_user(existing), False, 0)
    created = store.insert_user(uid, platform, bonus, now_iso(moment))
    row = store.get_user(uid, platform)
    if row is None:  # 刚插进去又读不到，只能是库被外部删了
        raise RuntimeError(f"用户 {uid}@{platform} 建档后读不回来")
    return RegisterResult(_to_user(row), created, bonus if created else 0)


def sign_in(
    store,
    uid: str,
    platform: str,
    *,
    today: str,
    reward: int = DEFAULT_SIGNIN_REWARD,
) -> SigninResult:
    """当日签到，发 `reward` 抽。

    Args:
        store: 通用存档对象，提供 `try_signin`。
        uid: 平台内的用户 id。
        platform: 平台标识。
        today: 当天日期 `YYYY-MM-DD`，由调用方用 `local_day()` 取。
        reward: 签到抽数，默认 `DEFAULT_SIGNIN_REWARD`。

    Returns:
        `SigninResult`。同一 `today` 内重复调用只有第一次加抽数，之后 `already` 为 True、
        `gained` 为 0。

    Raises:
        不抛异常。用户不存在时先建号；重复签到是常见动作，按正常结果返回。
    """
    ensure_user(store, uid, platform)
    ok, tickets = store.try_signin(uid, platform, today, reward)
    if ok:
        return SigninResult(already=False, tickets=tickets, gained=reward)
    return SigninResult(already=True, tickets=tickets, gained=0)


def adjust(
    store,
    uid: str,
    platform: str,
    delta: int,
    *,
    bonus: int = DEFAULT_NEWBIE_BONUS,
    max_adjust: int = MAX_ADJUST,
) -> AdjustResult:
    """加或减抽数，余额不会变成负数。

    目标用户可以从未与插件交互过：管理员发抽数本身就是首次交互，所以这里顺带建号，
    新人礼照发。

    Args:
        store: 通用存档对象，提供 `change_tickets`。
        uid: 平台内的用户 id。
        platform: 平台标识。
        delta: 改动量，正数加、负数减。
        bonus: 顺带建号时发的新人礼抽数。
        max_adjust: 单次改动的绝对值上限，由调用方从配置读入。

    Returns:
        `AdjustResult`，其中 `applied` 是实际改动量，扣到 0 就停。

    Raises:
        ValueError: `abs(delta)` 超过 `max_adjust`，防止管理员多打一个 0。
    """
    if abs(delta) > max_adjust:
        raise ValueError(f"单次改动绝对值不能超过 {max_adjust}")
    ensure_user(store, uid, platform, bonus=bonus)
    applied, tickets = store.change_tickets(uid, platform, delta)
    return AdjustResult(applied=applied, tickets=tickets)


def format_delta(applied: int) -> str:
    """把实际改动量写成带符号的字符串。

    Args:
        applied: 实际改动量。

    Returns:
        `+100` 或 `-5`；改动量为 0 时返回「没有变化」。
    """
    if applied == 0:
        return "没有变化"
    return f"{applied:+d}"
