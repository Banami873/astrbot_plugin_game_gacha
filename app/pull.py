"""抽卡编排：定池之后到发消息之前的顺序。

六步：定池（游戏侧）→ 落库方案 → 抽与入账 → 出图 → 文字。这里负责第 2 到第 5 步的
**顺序**，每一步做什么由游戏侧提供。

「交易与渲染顺序」就在第 3 步与第 4 步之间：事务先提交，图后画。图画不出来只少一张图，抽数与水位
不回滚。这条顺序以前埋在两百多行的函数中间，现在是一行注释加一次 `await`。

公开：Prepared、Reply、run(flow, event)
不做什么：不选池、不算概率、不拼文案、不判断档位含义、不认识任何一款游戏。
"""

from __future__ import annotations

from dataclasses import dataclass

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent

from ..core import sandbox, saves

__all__ = ["Prepared", "Reply", "run"]


@dataclass(frozen=True)
class Prepared:
    """定池之后的结果。`problem` 非空表示这次抽不了，直接回那句话。

    Args:
        uid: 用户 id。
        platform: 平台标识。
        settings: 本次指令的配置快照。
        now: 当前时刻，unix 秒（UTC）。
        notice: 抽卡前要给玩家看的一行提示，如「已切到沙盒」。
        verb: 命令名，如「十连」。
        times: 批数。
        count: 每批抽数。
        pool: 定到的当期池；抽历史池时为 None。
        entry: 定到的历史池条目；抽当期池时为 None。
        problem: 非空时这次抽不了，内容就是回给玩家的那句话。
    """

    uid: str = ""
    platform: str = ""
    settings: object = None
    now: int = 0
    notice: str = ""
    verb: str = ""
    times: int = 1
    count: int = 1
    pool: object = None
    entry: object = None
    problem: str = ""

    @property
    def history(self) -> bool:
        """这次抽的是不是历史池。"""
        return self.entry is not None

    @property
    def total(self) -> int:
        """这次一共抽多少抽，即 `times * count`。"""
        return self.times * self.count


@dataclass(frozen=True)
class Reply:
    """这次抽卡要发出去的东西。图在前、文字在后，与两条抽卡路径原本的顺序一致。

    Args:
        text: 要发的文字。
        images: 要发的图片路径，按发送顺序。
    """

    text: str = ""
    images: tuple[str, ...] = ()


async def run(flow, event: AstrMessageEvent):
    """按固定顺序跑完一次抽卡，边跑边把要发的内容 yield 出去。

    `flow` 是游戏侧的对象，提供 `shell`、`store`、`game_id`、`newbie_bonus` 与四个方法：
    `prepare(event)`、`before_draw(prepared, plan)`、`draw(prepared, plan)`、
    `reply(prepared, plan, result, auto_exited)`。

    Args:
        flow: 游戏侧的抽卡流程对象。
        event: AstrBot 消息事件。

    Yields:
        文字结果或图片结果，直接交给调用方转发。

    契约：`draw()` 在用户锁里提交事务，提交完成后才调 `reply()` 出图。出图抛异常只让
    图消失，抽数与水位不回滚。
    """
    prepared = flow.prepare(event)
    if prepared.problem:
        yield event.plain_result(prepared.problem)
        return

    plan, auto_exited, refuse = _saves_for(flow, prepared)
    if refuse:
        yield event.plain_result(refuse)
        return

    # 游戏自己的前置门槛（方舟是「这个池要先自选」）。拒绝时不消耗随机数、不扣抽。
    reject = flow.before_draw(prepared, plan)
    if reject:
        yield event.plain_result(reject)
        return

    # 第 3 步：抽与入账。事务在锁里提交完成，出图是下一步的事。
    async with flow.shell._lock_for(prepared.uid, prepared.platform):
        result = flow.draw(prepared, plan)
    if result.error:
        yield event.plain_result(result.error)
        return

    _mark_after(flow, prepared, plan)

    # 第 4、5 步：出图与文案。这里抛异常只让图消失，不回滚上一步。
    reply = await flow.reply(prepared, plan, result, auto_exited)
    for path in reply.images:
        try:
            yield event.image_result(str(path))
        except Exception as exc:  # noqa: BLE001 —— 有的适配器不支持发图
            logger.warning(f"发图失败，降级为文字：{exc}")
            yield event.plain_result(reply.text)
            return
    yield event.plain_result(reply.text)


def _saves_for(flow, prepared: Prepared):
    """第 2 步：扣哪本账、写哪本账。

    判定顺序命中即停：显式沙盒 > 隐性沙盒 > 全局免费 > 历史免费 > 按档位扣。定额不够
    时整单拒绝，不抽到第二批才说没钱。
    """
    shell = flow.shell
    key = (prepared.uid, prepared.platform)
    settings = prepared.settings
    sandbox.reap(shell)
    in_sandbox = sandbox.active(shell, key)
    explicit = in_sandbox and sandbox.is_explicit(shell, key)

    # 隐性沙盒（配置档位自动开）只服务历史池：抽当期池先自动退出，本次照常计费。
    # 显式 /沙盒 不受此限——玩家明确说了试抽，当期池也按沙盒走。
    auto_exited = False
    if not prepared.history and in_sandbox and not explicit:
        sandbox.drop(shell, key)
        in_sandbox = False
        auto_exited = True

    plan = saves.plan_for(settings, prepared.uid, history=prepared.history, sandbox=in_sandbox)
    # 配置档位就是「沙盒」时，抽历史池隐性进入沙盒——玩家不必先发一条指令。
    if plan.sandbox and not in_sandbox:
        sandbox.enter(shell, key, explicit=False)

    if plan.shadow:
        saves.ensure_shadow(
            flow.store, prepared.uid, prepared.platform, bonus=flow.newbie_bonus or 0
        )

    if prepared.count > 1 and plan.deducts:
        # 余额一次算清：不够就整单拒绝，别抽到第 2 批才说没钱。
        row = flow.store.get_user(plan.ticket_uid, prepared.platform)
        available = int(row["tickets"]) if row else 0
        if available < prepared.total:
            return plan, auto_exited, f"需要 {prepared.total} 抽，你还有 {available} 抽。"

    return plan, auto_exited, ""


def _mark_after(flow, prepared: Prepared, plan) -> None:
    """入账之后要留的痕迹：沙盒续期，或记下「最近抽的是不是历史池」。"""
    key = (prepared.uid, prepared.platform)
    if plan.sandbox:
        # 沙盒有 TTL：抽一次续一次（配置自动开的也已 enter）。
        sandbox.touch(flow.shell, key)
    else:
        # 隔离档下 /仓库 跟着最近抽池类型走；沙盒抽卡不碰这个标记（见「仓库看哪本账」）。
        saves.mark_history_view(flow.shell, key, flow.game_id, history=prepared.history)
