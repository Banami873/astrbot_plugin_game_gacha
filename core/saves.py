"""历史池「落哪本账、从哪本账扣抽」。

判定顺序命中即停，且**沙盒排在最前**——沙盒是玩家当下明确表达的意图，配置只是管理员
的默认意见，玩家刚说了「试抽」，不该被 `global_free=false` 推翻。

本模块只产出 `Plan`：一个抽卡流程拿着它决定读哪个 uid、扣不扣抽、要不要提交。
它不碰数据库、不拼文案——`ensure_shadow` 与 `shadow_signin` 是仅有的两个例外，因为
「历史档要不要建号 / 要不要跟着签到」本身就是落库语义的一部分，散到两个游戏里各写
一遍必然写歪。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import economy
from .settings import SAVE_SANDBOX

__all__ = [
    "Plan",
    "REASON_GLOBAL",
    "REASON_HISTORY",
    "REASON_SANDBOX",
    "SANDBOX_AUTO_EXIT_NOTE",
    "SANDBOX_HEAD",
    "SCOPE_MAIN",
    "SCOPE_SANDBOX",
    "SCOPE_SHADOW",
    "SHADOW_HEAD",
    "SHADOW_SUFFIX",
    "ensure_shadow",
    "history_view_active",
    "is_shadow",
    "mark_history_view",
    "plan_for",
    "sandbox_auto_exit_note",
    "shadow_signin",
    "shadow_signin_note",
    "shadow_uid",
    "warehouse_head",
    "warehouse_scope",
]

SHADOW_SUFFIX = "#history"

# 免费的三个来源，直接写成文案的一部分（抬头要用）。
REASON_SANDBOX = "沙盒"
REASON_GLOBAL = "全局免费"
REASON_HISTORY = "历史免费"

# 隐性沙盒抽当期池、自动退出时的尾巴。
SANDBOX_AUTO_EXIT_NOTE = "（抽当期卡池，沙盒已自动退出，本次照常计费）"

# `/仓库` 看哪本账。与 plan_for 同一判定顺序：沙盒 > 隔离 > 主档。
SCOPE_SANDBOX = "sandbox"
SCOPE_SHADOW = "shadow"
SCOPE_MAIN = "main"
SANDBOX_HEAD = "【沙盒·临时档，退出即焚】"
# 历史档只记抽历史池的结果，主档的账一行不进来。页眉把这件事说清，玩家才知道
# `/仓库` 现在看的是哪一本账。
SHADOW_HEAD = "【历史档·只记历史池的结果】"


def shadow_uid(uid: str) -> str:
    """历史档的键。

    Args:
        uid: 主档 uid。

    Returns:
        主档 uid 加后缀 `#history`。同一张库、platform 不变，不需要改表结构。
    """
    return f"{uid}{SHADOW_SUFFIX}"


def is_shadow(uid: str) -> bool:
    """这个 uid 是不是历史档。

    Args:
        uid: 任意 uid，主档或历史档。

    Returns:
        以 `#history` 结尾时为 True。
    """
    return str(uid).endswith(SHADOW_SUFFIX)


def ensure_shadow(store, uid: str, platform: str, *, bonus: int) -> str:
    """首次用到历史档时建号并发新人礼，已有则什么都不发。

    Args:
        store: 通用存档对象。
        uid: 主档 uid。
        platform: 平台标识。
        bonus: 新人礼抽数。

    Returns:
        历史档 uid，见 `shadow_uid()`。
    """
    target = shadow_uid(uid)
    economy.ensure_user(store, target, platform, bonus=bonus)
    return target


def shadow_signin(settings, store, uid: str, platform: str, *, today: str, reward: int):
    """给历史档顺带签一次到。

    两个门槛：抽数共用的档位里历史档没有自己的账，签了也没人看；历史档还没建过时也不给它
    凭空建号——签到不该是「我还没抽过历史池，但库里多了一个历史档」的原因，建号留给第一次
    抽卡（`ensure_shadow`）。

    Args:
        settings: 本次指令的配置快照。
        store: 通用存档对象。
        uid: 主档 uid。
        platform: 平台标识。
        today: 当天日期 `YYYY-MM-DD`。
        reward: 签到抽数。

    Returns:
        `SigninResult`；历史档未建、或抽数共用的档位下返回 None。
    """
    if not (settings.saves_to_shadow and settings.shadow_tickets):
        return None
    target = shadow_uid(uid)
    if store.get_user(target, platform) is None:
        return None
    return economy.sign_in(store, target, platform, today=today, reward=reward)


def shadow_signin_note(result) -> str:
    """历史档那次签到的附注。

    Args:
        result: `shadow_signin()` 的返回值，可以是 None。

    Returns:
        以换行开头的一行文案；没签时返回空串，调用方可以直接拼接。
    """
    if result is None:
        return ""
    if result.already:
        return f"\n历史档今天也签过了，现在有 {result.tickets} 抽。"
    return f"\n历史档签到：+{result.gained} 抽，现在有 {result.tickets} 抽。"


@dataclass(frozen=True)
class Plan:
    """一次抽卡的落库方案。

    `store_uid` 决定仓库、水位、契约写谁；`ticket_uid` 决定从谁的余额里扣。两者在「隔离 +
    共用抽数」时不同：结果进历史档，账从主档走。

    Args:
        store_uid: 结果写进谁的档案，可能是历史档 uid。
        ticket_uid: 从谁的余额扣抽，可能是主档 uid。
        free: 本次不扣抽。
        shadow: 结果写历史档。
        reason: 免费的来源文案（沙盒 / 全局免费 / 历史免费），用于抬头。
        no_write: 不写主档。指令沙盒与配置档位 `history.save = sandbox` 都置这一位。
        sandbox: 结果写进沙盒临时档。`no_write` 为真时它也一定为真；单列出来是为了让调用方
            据此切换存档对象。
    """

    store_uid: str
    ticket_uid: str
    free: bool = False
    shadow: bool = False
    reason: str = ""
    # 不写主档（沙盒）：调用方据此不碰主库、加沙盒抬头。
    # 指令沙盒与配置档位 history.save = sandbox 都归到这一位，别让两个判断源分叉。
    no_write: bool = False
    # 结果写进沙盒临时档而非丢弃：水位、契约、仓库、副产物跨指令累加，退出即焚。
    # no_write 为真时 sandbox 为真；留下这个字段是为了让调用方据此切 store。
    sandbox: bool = False

    @property
    def deducts(self) -> bool:
        """本次是否扣抽。"""
        return not self.free


def plan_for(settings, uid: str, *, history: bool, sandbox: bool = False) -> Plan:
    """按「是否耗抽的优先级」给出落库方案。

    `sandbox` 是玩家显式发 `/沙盒` 开的临时状态，对历史池与当期池都生效；配置档位
    `history.save = sandbox` 也要求历史池结果不入库。两者都置 `no_write` 且不扣抽——沙盒档位
    下「不扣、不写」是一体的。隐性沙盒由调用方在抽当期池前 `sandbox.drop()` 掉，所以传进来的
    `sandbox=False`。

    Args:
        settings: 本次指令的配置快照。
        uid: 主档 uid。
        history: 这次抽的是不是历史池。
        sandbox: 玩家是否显式开着沙盒。

    Returns:
        `Plan`。判定顺序命中即停：显式沙盒 > 沙盒档位 > 全局免费 > 历史免费 > 隔离档 > 主档。
    """
    if not history:
        if sandbox:
            return Plan(
                store_uid=uid, ticket_uid=uid, free=True,
                reason=REASON_SANDBOX, no_write=True, sandbox=True,
            )
        free = bool(settings.global_free)
        return Plan(
            store_uid=uid,
            ticket_uid=uid,
            free=free,
            reason=REASON_GLOBAL if free else "",
        )
    if sandbox or settings.save == SAVE_SANDBOX:
        return Plan(
            store_uid=uid, ticket_uid=uid, free=True,
            reason=REASON_SANDBOX, no_write=True, sandbox=True,
        )
    if settings.global_free:
        return Plan(store_uid=uid, ticket_uid=uid, free=True, reason=REASON_GLOBAL)
    if settings.history_free:
        return Plan(store_uid=uid, ticket_uid=uid, free=True, reason=REASON_HISTORY)
    if settings.saves_to_shadow:
        target = shadow_uid(uid)
        # 「共用」时账仍走主档：一本存档只应该有一本账，历史档只是结果抽屉。
        ticket_uid = target if settings.shadow_tickets else uid
        return Plan(store_uid=target, ticket_uid=ticket_uid, shadow=True)
    return Plan(store_uid=uid, ticket_uid=uid)


def sandbox_auto_exit_note(exited: bool) -> str:
    """隐性沙盒抽当期池、自动退出时的尾巴。

    Args:
        exited: 这次是否退出了隐性沙盒。

    Returns:
        `SANDBOX_AUTO_EXIT_NOTE` 那句文案；没退出时返回空串。
    """
    return SANDBOX_AUTO_EXIT_NOTE if exited else ""


# 最近一次非沙盒抽卡是不是历史池（见 issue 16）。隔离档下 `/仓库` 据此选历史档还是
# 主档：当期池写在主档，配置是隔离也不该把刚抽到的东西藏起来。按
# `(uid, platform, game_id)` 记在外壳上——两个游戏各看各的仓库，方舟抽当期池不能把星铁的
# 历史视图一起清掉。纯内存、重启即回主档。
def _history_view(shell) -> set[tuple[str, str, str]]:
    """最近一次非沙盒抽卡是不是历史池。键为 `(uid, platform, game_id)`，纯内存。"""
    current = getattr(shell, "_history_view", None)
    if current is None:
        current = set()
        shell._history_view = current
    return current


def mark_history_view(
    shell, key: tuple[str, str], game_id: str, *, history: bool
) -> None:
    """非沙盒抽卡成功后调一次：历史池进隔离视图，当期池退回主档视图。

    沙盒抽卡不调——它写自己的临时档，退出沙盒后不该把视图留在历史档。

    Args:
        shell: 插件外壳，视图集合挂在 `_history_view` 上。
        key: `(uid, platform)` 二元组。
        game_id: 游戏 id，两款游戏各看各的视图。
        history: 这次抽的是不是历史池。
    """
    full = (key[0], key[1], game_id)
    if history:
        _history_view(shell).add(full)
    else:
        _history_view(shell).discard(full)


def history_view_active(shell, key: tuple[str, str], game_id: str) -> bool:
    """这人的 `/仓库` 现在是不是在看历史档。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        game_id: 游戏 id。

    Returns:
        最近一次非沙盒抽卡是历史池时返回 True。进程重启后恒为 False。
    """
    return (key[0], key[1], game_id) in _history_view(shell)


def warehouse_scope(
    settings, *, sandbox_active: bool, history_pull_active: bool = False
) -> str:
    """`/仓库` 该读哪本账。

    优先级固定沙盒 > 历史视图 > 主档，与抽卡方案同一判定顺序，两边不分叉。这里
    只判来源，不碰存档对象：临时档的建法按游戏不同，由各自 `commands.py` 用
    `sandbox.store_for` 接。

    Args:
        settings: 本次指令的配置快照。
        sandbox_active: 这人是否在沙盒里。
        history_pull_active: 最近一次非沙盒抽卡是否历史池。

    Returns:
        `SCOPE_SANDBOX` / `SCOPE_SHADOW` / `SCOPE_MAIN` 之一。
    """
    if sandbox_active:
        return SCOPE_SANDBOX
    if history_pull_active and settings.saves_to_shadow:
        return SCOPE_SHADOW
    return SCOPE_MAIN


def warehouse_head(scope: str) -> str:
    """仓库页眉的来源行。

    Args:
        scope: `warehouse_scope()` 的返回值。

    Returns:
        沙盒或历史档的页眉文案；主档返回空串，版式不变。
    """
    return {SCOPE_SANDBOX: SANDBOX_HEAD, SCOPE_SHADOW: SHADOW_HEAD}.get(scope, "")
