"""外壳的定时刷新调度器：到点叫醒各游戏的 `refresh()`，其余一概不碰。

职责边界：

- 本模块只认**协议**：`games` 注册表里每个运行时的可选第七样 `async refresh() -> str`。
  谁实现了就轮到谁，没实现的跳过——调度器不认识任何游戏。
- 抓取的阻塞 IO 由各游戏自己在 `to_thread` 里处理；本模块只负责「什么时候叫」。
- 任务强引用归外壳（asyncio 只弱引用任务，不持会被 GC，首次检查静默失败——参考
  实现踩过的坑）；`terminate()` 必须取消。
- `allow_network=false` 或 `check_times` 为空/全非法时不启动，启动日志说明原因。
- 启动即先跑一轮检查（部署后不用等到凌晨），然后睡到下一个配置时刻。
- 手动入口 `/抽卡更新 [游戏]` 复用同一个 `run_checks`，共用一把锁；本模块只提供
  「跑一轮并返回结果」，消息怎么拼由 `cli.py` 决定。
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass
from typing import Awaitable, Callable

from astrbot.api import logger

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

DEFAULT_CHECK_TIMES = "04:00,12:00"


@dataclass(frozen=True)
class CheckOutcome:
    """一个游戏这一轮的检查结果。

    Args:
        game_id: 游戏注册键。
        label: 给人看的游戏名。
        text: 一行摘要，成功与失败都写在这里。
        ok: True 表示这一轮成功，False 表示 `text` 记的是失败说明。

    定时调度器只把结果写日志；手动指令把同样的结果拼成一条消息回给管理员。
    两者共用 `run_checks`，「手动查」与「定时查」不可能跑出两套行为。
    """

    game_id: str
    label: str
    text: str
    ok: bool = True


def refresh_lock(plugin) -> asyncio.Lock:
    """取全插件唯一的刷新锁，定时检查点与手动入口共用。

    Args:
        plugin: 插件外壳，锁挂在它的 `_refresh_lock` 上。

    Returns:
        `asyncio.Lock`；第一次调用时懒建。

    两个入口都能写快照与热重载，同时跑会交错写盘，所以要共用同一个锁。
    懒建的意思是没触发过任何检查的进程里不占东西。
    """
    lock = getattr(plugin, "_refresh_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        plugin._refresh_lock = lock
    return lock


def busy(plugin) -> bool:
    """判断是否已有一轮检查在跑。

    Args:
        plugin: 插件外壳。

    Returns:
        有检查持锁时返回 True，手动入口据此不排队；空闲返回 False。
    """
    return refresh_lock(plugin).locked()



def parse_check_times(raw: str) -> list[tuple[int, int]]:
    """解析 `check_times` 配置。

    Args:
        raw: 逗号分隔的 `HH:MM` 串，如 `"04:00,12:00"`。

    Returns:
        时刻列表 `[(时, 分)]`，按写下的顺序去重；空串或全非法时返回空列表，
        外壳据此不起定时任务。

    `4:00` 这种不带前导零的写法也认。个别非法项记 warning 后跳过，其余照用。
    """
    out: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            hour_text, minute_text = part.split(":")
            hour, minute = int(hour_text), int(minute_text)
        except ValueError:
            logger.warning(f"{_LOG} check_times 里的「{part}」不是 HH:MM，已跳过")
            continue
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            logger.warning(f"{_LOG} check_times 里的「{part}」不在 0:00–23:59 内，已跳过")
            continue
        if (hour, minute) not in seen:
            seen.add((hour, minute))
            out.append((hour, minute))
    return out


def seconds_until(times: list[tuple[int, int]], now: dt.datetime) -> float:
    """算距下一个检查点还有几秒。

    Args:
        times: 已解析的时刻列表，调用方保证非空。
        now: 当前时刻。

    Returns:
        秒数，下限 1.0；今天的点都过了就算到明天最近的一个。
    """
    candidates = []
    for hour, minute in times:
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += dt.timedelta(days=1)
        candidates.append(target)
    return max(1.0, (min(candidates) - now).total_seconds())


async def run_checks(plugin, only: set[str] | None = None) -> list[CheckOutcome]:
    """跑一个检查点：逐游戏串行调可选的 `refresh()`。

    Args:
        plugin: 插件外壳，游戏表在它的 `games` 上。
        only: 只查这几个 `game_id`，只给手动入口用；None 表示注册表里全部。

    Returns:
        每个被检查游戏的结果列表，供调用方拼消息；调度器不看返回值，照旧只写日志。

    单个游戏抓不到数据或抛异常只记日志，不拖垮下一个——这是两游戏互不 import 在调度
    层的延续。没实现 `refresh()` 的游戏记一条「已跳过」，不中断这一轮。
    """
    outcomes: list[CheckOutcome] = []
    async with refresh_lock(plugin):
        for game_id, game in plugin.games.items():
            if only is not None and game_id not in only:
                continue
            label = getattr(game, "display_name", game_id)
            refresh = getattr(game, "refresh", None)
            if not callable(refresh):
                # 调度路径照旧静默跳过（加第三个游戏不实现 refresh 也不崩）；
                # 手动路径需要一句解释，由调用方决定要不要写进消息。
                outcomes.append(
                    CheckOutcome(game_id, label, "该游戏没有检查点，已跳过", ok=True)
                )
                continue
            try:
                summary = await refresh()
            except Exception as exc:  # noqa: BLE001 —— 单游戏失败不影响下一个
                logger.error(f"{_LOG} {game_id} 刷新异常：{type(exc).__name__}: {exc}")
                outcomes.append(
                    CheckOutcome(
                        game_id,
                        label,
                        f"检查失败：{type(exc).__name__}: {exc}",
                        ok=False,
                    )
                )
                continue
            logger.info(f"{_LOG} {summary}")
            outcomes.append(CheckOutcome(game_id, label, summary, ok=True))
    return outcomes


async def _loop(
    plugin,
    times: list[tuple[int, int]],
    *,
    clock: Callable[[], dt.datetime] | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> None:
    """启动即跑一轮，然后睡到下一个配置时刻再跑，如此往复。

    Args:
        plugin: 插件外壳。
        times: 已解析的时刻列表，非空。
        clock: 取当前时刻的函数；None 用 `datetime.now`。
        sleep: 等待函数；None 用 `asyncio.sleep`。

    Returns:
        无返回值；任务由 `start()` 创建与取消。

    `clock` 与 `sleep` 只给测试注入，生产路径一律用默认值。
    """
    clock = clock or dt.datetime.now
    sleep = sleep or asyncio.sleep
    await run_checks(plugin)
    while True:
        delay = seconds_until(times, clock())
        logger.info(
            f"{_LOG} 下次自动检查："
            f"{(clock() + dt.timedelta(seconds=delay)).strftime('%m-%d %H:%M')}"
        )
        await sleep(delay)
        await run_checks(plugin)


def start(plugin, *, clock=None, sleep=None) -> asyncio.Task | None:
    """起定时刷新任务。

    Args:
        plugin: 插件外壳。
        clock: 取当前时刻的函数；只给测试注入。
        sleep: 等待函数；只给测试注入。

    Returns:
        任务句柄，外壳持强引用：asyncio 只弱引用任务，不持会被 GC，
        首次检查静默失败。`allow_network=false` 或 `check_times` 为空、
        全非法时返回 None，并记一条启动日志说明原因。
    """
    if not plugin._cfg_bool("allow_network", True):
        logger.info(f"{_LOG} allow_network=false，定时刷新不启动")
        return None
    raw = plugin._cfg_str("check_times", DEFAULT_CHECK_TIMES)
    times = parse_check_times(raw)
    if not times:
        logger.info(f"{_LOG} check_times 为空（{raw!r}），定时刷新不启动")
        return None
    logger.info(f"{_LOG} 定时刷新已启动：每日 {raw} 自动检查卡池更新")
    return asyncio.create_task(_loop(plugin, times, clock=clock, sleep=sleep))


def stop(plugin) -> None:
    """取消定时任务（`terminate()` 调用）。

    Args:
        plugin: 插件外壳。

    Returns:
        无返回值。

    重复调用无害；取消后句柄置空，外壳不再指向旧任务。
    """
    task = getattr(plugin, "_refresh_task", None)
    if task is not None and not task.done():
        task.cancel()
    plugin._refresh_task = None
