"""外壳的命令行层：把一条指令拆成「游戏 + 动作 + 参数」，再交给对应运行时。

v0.4 的分水岭就在这一层。在它之前，指令名自己说明是哪个游戏（`/星铁十连`）；在它之后，
指令名只说「做什么」，游戏写在**第二个词**（`/十连 星铁 光锥 火花`），省略就用这个人自己
的默认游戏。规则：

```text
words = 指令名之后的部分
if words 的第一个词是游戏词: 吃掉它，剩下的原样交给该游戏
else:                        用默认游戏；没有默认就问一句，答完补跑（第四节）
```

三条不变量：

1. **只有第一个词**会被当游戏词。`/十连 光锥 火花 星铁` 里的「星铁」是池名的一部分。
2. **外壳不解释参数**，只负责剥掉游戏词；`args` 原样交给 `runtime.run(action, event, args)`。
3. **显式写游戏不写默认值**，也不触发追问。

本模块不 import 任何具体游戏：游戏清单从 `shell.games`（注册表）与 `shell._game_labels()`
来，游戏词靠 `games.find_game()` 翻。
"""

from __future__ import annotations

import asyncio
import time
import unicodedata
from dataclasses import dataclass
from typing import Sequence

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain
from astrbot.api.message_components import Plain

from . import games as games_pkg
from . import help as shell_help
from . import updater
from .core import history_view
from .core import sandbox as sandbox_mod
from .core import session as session_mod
from .core.settings import Settings

# 帮助里指令名的对齐宽度下限（终端显示列数，一个汉字两列）。实际宽度按最长用法现算。
_MIN_WIDTH = 26


# ---- 词法 ----------------------------------------------------------------


def words_of(event: AstrMessageEvent) -> list[str]:
    """取指令名之后的词。

    Args:
        event: AstrBot 消息事件。

    Returns:
        词列表，`/十连 星铁 光锥 火花` → `["星铁", "光锥", "火花"]`；
        没有消息文本时返回空列表。
    """
    return (getattr(event, "message_str", "") or "").strip().split()[1:]


def split_game(words: Sequence[str]):
    """切掉首个游戏词，返回 `(spec, rest)`。

    Args:
        words: 指令名之后的词。

    Returns:
        首个词是游戏词时返回它的 `GameSpec` 与其余的词；
        否则 `spec` 为 None，`rest` 原样返回。

    不做子串匹配：`/十连 崩坏` 里的「崩坏」不是任何游戏的 `prefix`，
    它应当作池名交给游戏自己解析（拆词与选游戏见 `docs/ARCHITECTURE.md` 第一节）。
    """
    rest = list(words)
    if rest:
        spec = games_pkg.find_game(rest[0])
        if spec is not None:
            return spec, rest[1:]
    return None, rest


def labels(shell) -> dict[str, str]:
    """取 `game_id` → 游戏词，按注册顺序。

    Args:
        shell: 插件外壳。

    Returns:
        字典；外壳没有 `_game_labels` 时返回空字典。
    """
    getter = getattr(shell, "_game_labels", None)
    return dict(getter()) if callable(getter) else {}


def resolve(shell, event: AstrMessageEvent, words: Sequence[str]):
    """定下这条指令属于哪个游戏：显式游戏词优先，其次这个人的默认游戏。

    Args:
        shell: 插件外壳，默认游戏表挂在它的 `defaults` 上。
        event: AstrBot 消息事件，用来取身份。
        words: 指令名之后的词，首个词可能是游戏词。

    Returns:
        `(game_id | None, 游戏词, rest)`；
        显式游戏词与默认游戏都定不出时 `game_id` 为 None、
        游戏词为空串，`rest` 是剥掉游戏词之后的参数。

    默认游戏设了但那个游戏现在没注册（包坏了）时，游戏词写成「你设的默认游戏」，
    由 `run()` 回「还没装载好」。
    """
    spec, rest = split_game(words)
    if spec is not None:
        return spec.game_id, spec.prefix, rest

    store = getattr(shell, "defaults", None)
    if store is None:
        return None, "", rest
    uid, platform = shell._identity(event)
    game_id = store.get_raw(uid, platform)
    if game_id is None:
        return None, "", rest
    # 设了但那个游戏现在没注册（包坏了）：给个能看懂的名字，由 `run` 回「还没装载好」。
    return game_id, labels(shell).get(game_id, "你设的默认游戏"), rest


# ---- 首次反问 ------------------------------------------------------------
#
# 没写游戏词、也没有默认值时，与其让玩家先去查 `/默认游戏` 怎么写，不如就地问他一句：
# 「你要抽哪个？」，答完**把刚才那条指令补跑一遍**。状态只在内存里活 session_ttl 秒（默认 300，
# 可在配置面板改）——这个值一旦落盘就成了「默认游戏」，而它现在还不是（见 `docs/ARCHITECTURE.md` 第四节）。


@dataclass
class PendingDefault:
    """一次「等玩家说抽哪个」的悬案。

    Args:
        verb: 通用命令名，或 `抽卡`；为 `抽卡` 时 `args` 的第一个是动作名。
        args: 剥掉游戏词之后剩下的参数。
        umo: 会话 id，到点主动提醒用。
        expires: 截止时刻，取自 `time.monotonic()`。
        task: 到点提醒任务；没有事件循环时为 None。

    状态只在内存里活 session_ttl 秒（默认 300，可在配置面板改），不落盘——落盘就成了「默认游戏」，
    而它现在还不是（见 `docs/ARCHITECTURE.md` 第四节）。
    """

    verb: str  # 通用命令名，或 "抽卡"
    args: list[str]  # 剥掉游戏词之后剩下的参数（"抽卡" 时第一个是动作名）
    umo: str  # 会话 id，到点主动提醒用
    expires: float  # time.monotonic() 的截止时刻
    task: asyncio.Task | None = None


def pending_table(shell) -> dict[tuple[str, str], PendingDefault]:
    """取外壳上的 `_pending` 表，没有就建。

    Args:
        shell: 插件外壳。

    Returns:
        反问表，键是 `(uid, platform)`，值是 `PendingDefault`。

    懒建：没触发过反问的进程里一个字典都不占。
    """
    table = getattr(shell, "_pending", None)
    if table is None:
        table = {}
        shell._pending = table
    return table


def _pending_key(shell, event: AstrMessageEvent) -> tuple[str, str]:
    """取反问表的键，与外壳的身份键同一口径。"""
    return shell._identity(event)


def drop_pending(shell, key: tuple[str, str]) -> PendingDefault | None:
    """清掉某个人的悬案，并取消它的提醒任务。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。

    Returns:
        被清掉的那份悬案；这个人手上没有悬案时返回 None。

    只取消不 await：调用点可能在指令体里，等它会白等一个调度周期。
    句柄不置空——取消幂等，留着还能在用例里断言「它确实被取消了」。
    """
    pending = pending_table(shell).pop(key, None)
    if pending is not None and pending.task is not None:
        # 只是取消，不 await：调用点可能在指令体里，等它会白等一个调度周期。
        # 句柄不置空——取消幂等，留着还能在用例里断言「它确实被取消了」。
        pending.task.cancel()
    return pending


def clear_pending(shell, event: AstrMessageEvent) -> None:
    """指令自己定到了游戏，清掉这个人的反问悬案。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件，用来取身份。

    Returns:
        无返回值。

    不删会让到点的提醒再发一条「还没选」，而这条指令已经跑完了。
    """
    drop_pending(shell, _pending_key(shell, event))


def cancel_all_pending(shell) -> None:
    """插件卸载时收掉所有反问与它们的提醒任务。

    Args:
        shell: 插件外壳。

    Returns:
        无返回值。

    留着提醒任务会在重载后对着旧对象发消息。
    """
    for key in list(pending_table(shell)):
        drop_pending(shell, key)


def prompt_text(shell) -> str:
    """取反问文案。

    Args:
        shell: 插件外壳。

    Returns:
        一句反问，列出**注册表里全部**游戏词；
        没有可用游戏时返回「当前没有可用游戏」。

    只列注册表里的词，不只列玩家可能喜欢的那个。
    """
    available = list(labels(shell).values())
    if not available:
        return "当前没有可用游戏。"
    ttl = Settings.of(shell).session_ttl
    return f"你要抽哪个？回「{'」或「'.join(available)}」（{ttl} 秒内有效）"


def timeout_text(shell) -> str:
    """取到点没答的那句提醒。

    Args:
        shell: 插件外壳。

    Returns:
        提醒文案；有游戏时举一个具体游戏词，让玩家能直接发 `/默认游戏 <词>`，
        不必再查帮助。
    """
    available = list(labels(shell).values())
    head = "还没选，默认游戏没设置。之后发 /单抽、/十连 会再问"
    if not available:
        return head + "。"
    return f"{head}；也可以发 /默认游戏 {available[0]} 直接设。"


async def send_text(shell, umo: str, text: str) -> bool:
    """主动发一条纯文本。

    Args:
        shell: 插件外壳，从它的 `context` 发。
        umo: 会话 id；空串表示没有回得去的会话。
        text: 正文；空串不发。

    Returns:
        发出返回 True；没有上下文、会话 id 或正文为空、平台不支持、
        发送抛异常时返回 False。

    失败只记日志：提醒发不出去不该影响任何主流程。
    """
    context = getattr(shell, "context", None)
    if context is None or not umo or not text:
        return False
    try:
        await context.send_message(umo, MessageChain([Plain(text=text)]))
        return True
    except Exception as exc:  # noqa: BLE001 —— 提醒发不出去不该影响任何主流程
        logger.warning(
            f"[astrbot_plugin_game_gacha] 主动提醒发送失败：{type(exc).__name__}: {exc}"
        )
        return False


def begin_prompt(shell, event: AstrMessageEvent, verb: str, args) -> str:
    """记下这条指令、回一句反问、挂一个到点提醒。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件，用来取身份与会话 id。
        verb: 通用命令名，或 `抽卡`。
        args: 剥掉游戏词之后的参数。

    Returns:
        反问文案，由调用方直接回给玩家。

    同一人再次触发就覆盖旧的（取消旧任务、按新指令重新计时）：
    一个人手上同时有两条「等回答」的指令没有意义，后一条才是他现在想做的事。
    反问与菜单会话互斥：两者都靠裸消息回复，同时存在必然抢消息。
    """
    key = _pending_key(shell, event)
    drop_pending(shell, key)
    session_mod.drop(shell, key)
    ttl = Settings.of(shell).session_ttl
    pending = PendingDefault(
        verb=verb,
        args=list(args),
        umo=getattr(event, "unified_msg_origin", "") or "",
        expires=time.monotonic() + ttl,
    )
    pending_table(shell)[key] = pending
    _schedule_reminder(shell, key, pending)
    return prompt_text(shell)


def _schedule_reminder(shell, key, pending: PendingDefault) -> None:
    """挂到点提醒。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        pending: 要提醒的那份悬案，任务句柄写回它的 `task`。

    Returns:
        无返回值。

    没有会话 id（测试桩事件）或没有运行中的事件循环时不挂——没有人可提醒。
    """
    if not pending.umo:
        return
    try:
        pending.task = asyncio.create_task(_remind(shell, key, pending))
    except RuntimeError:  # 没有运行中的事件循环
        pending.task = None


async def _remind(shell, key, pending: PendingDefault) -> None:
    """等到截止时刻，清掉自己那份悬案并主动发一条提醒。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        pending: 自己盯的那份悬案。

    Returns:
        无返回值。

    到点时这一份可能已被新指令覆盖或已被回答：只清 `key` 上仍是 `pending` 的那一份，
    不误删别人的。
    """
    await asyncio.sleep(max(0.0, pending.expires - time.monotonic()))
    # 到点时这一份可能已被新指令覆盖或已被回答：只清自己那一份。
    if pending_table(shell).get(key) is not pending:
        return
    pending_table(shell).pop(key, None)
    await send_text(shell, pending.umo, timeout_text(shell))


def prompt(shell, event: AstrMessageEvent, verb: str, args) -> str:
    """取没游戏词、也没默认值时该回的那一句。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。
        verb: 这条指令的通用命令名，或 `抽卡`。
        args: 剥掉游戏词之后的参数。

    Returns:
        反问文案；默认游戏表还没就绪或没有可用游戏时，返回解释原因的那一句，不记悬案。

    能问就问，问不了就说清楚为什么——不让玩家先去查 `/默认游戏` 怎么写。
    """
    if getattr(shell, "defaults", None) is None:
        return "默认游戏还没就绪，请稍后再试。"
    if not labels(shell):
        return "当前没有可用游戏。"
    return begin_prompt(shell, event, verb, args)


async def answer_pending(shell, event: AstrMessageEvent):
    """接住玩家回的游戏词：写默认、回执，再把刚才那条指令补跑一遍。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。

    Returns:
        异步生成器，产出回执与原指令的回复；没在等回答、
        回答已过期或不是一个游戏词时不产出内容。

    只认**单个**词，且必须与某个游戏的 `prefix` / `game_id` 全等。
    数字一律不认——方舟的自选会话也用裸消息收「1/2/3」，
    两套状态抢同一条消息会互相吞（见 `docs/ARCHITECTURE.md` 第四节）。这里 `stop_event()` 拦下消息，
    不拦会让「星铁」被自选会话当成名单里的一员再回一句。
    """
    store = getattr(shell, "defaults", None)
    if store is None:
        return
    key = _pending_key(shell, event)
    pending = pending_table(shell).get(key)
    if pending is None:
        return
    if time.monotonic() >= pending.expires:
        # 提醒任务可能还排在队列里没跑到：这里先按过期处理，不认这句回答。
        drop_pending(shell, key)
        return

    words = (getattr(event, "message_str", "") or "").strip().split()
    if len(words) != 1:
        return
    spec = games_pkg.find_game(words[0].lstrip("/"))
    if spec is None:
        return

    drop_pending(shell, key)
    # 外卖掉这条消息：两个 `@filter.regex(r".+")` 按类体定义顺序跑，不拦住的话
    # 「星铁」还会被自选会话当成名单里的一员再回一句。
    stop = getattr(event, "stop_event", None)
    if callable(stop):
        stop()

    uid, platform = key
    if not store.set(uid, platform, spec.game_id):
        yield event.plain_result(f"{spec.prefix}还没装载好，可发 /默认游戏 换一个游戏。")
        return
    yield event.plain_result(f"已设为{spec.prefix}")
    async for chunk in _replay(shell, event, spec, pending):
        yield chunk


async def _replay(shell, event: AstrMessageEvent, spec, pending: PendingDefault):
    """按刚定下的游戏，把悬案里那条指令补跑一遍。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。
        spec: 刚定下的游戏。
        pending: 原指令；`verb` 为 `抽卡` 时 `args` 的第一个是动作名。

    Returns:
        异步生成器，产出原指令的回复；`/抽卡` 没写动作时产出该游戏的用法。
    """
    if pending.verb == "抽卡":
        if not pending.args:
            yield event.plain_result(
                usage_text(shell, game_id=spec.game_id, label=spec.prefix)
            )
            return
        action, rest = pending.args[0], list(pending.args[1:])
    else:
        action, rest = pending.verb, list(pending.args)
    async for chunk in run(shell, event, spec.game_id, spec.prefix, action, rest):
        yield chunk


# ---- 会话 ----------------------------------------------------------------
#
# 一次「等你回一句话」的悬挂状态只有一张表（`core/session.py`）。裸消息按表里的 `owner`
# 直接投给那个运行时，**不再按注册顺序问一遍「这条是不是你的」**——v0.4 就是那样，先开
# 方舟自选再开星铁领取时，`3` 会被方舟吃掉。


def consume(event: AstrMessageEvent) -> None:
    """把这条消息从 LLM 那里截下来。

    Args:
        event: AstrBot 消息事件。

    Returns:
        无返回值。

    会话吃掉的裸消息不该再让模型回一遍。
    """
    stop = getattr(event, "stop_event", None)
    if callable(stop):
        stop()
    llm = getattr(event, "should_call_llm", None)
    if callable(llm):
        llm(False)


def session_of(shell, event: AstrMessageEvent):
    """取这个人手上的会话。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件，用来取身份。

    Returns:
        会话对象；这个人没有会话时返回 None。
    """
    return session_mod.get(shell, shell._identity(event))


async def dispatch_session(shell, event: AstrMessageEvent):
    """接住会话里的裸消息，按会话表的 `owner` 投给那个运行时。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。

    Returns:
        异步生成器，产出会话拥有者的回复；没有会话、
        消息以 `/` 开头或会话主人已不在时不产出内容。

    三层判断的顺序不能换：没有会话就放行（群里每条消息都会进来一次，
    开销必须只有一次字典读）；`/` 开头的是新指令，放行；
    过期的提示重开并吃掉。谁收消息由会话表的 `owner` 说了算，
    不按注册顺序逐个问——那样先注册的会把别人的消息吃掉。
    """
    key = shell._identity(event)
    current = session_mod.get(shell, key)
    if current is None:
        return
    text = (getattr(event, "message_str", "") or "").strip()
    if not text or text.startswith("/"):
        return
    if not current.alive():
        session_mod.drop(shell, key)
        consume(event)
        yield event.plain_result(
            f"{current.label}已超时，请重新发 {current.reopen}"
        )
        return

    game = (getattr(shell, "games", None) or {}).get(current.owner)
    handler = getattr(game, "on_free_text", None) if game is not None else None
    if handler is None:
        # 会话的主人已经不在了（包坏了 / 被卸载）：丢掉它，别让消息永远被吞。
        session_mod.drop(shell, key)
        return
    async for chunk in handler(event, current):
        yield chunk


# ---- 转调 ----------------------------------------------------------------


async def run(shell, event: AstrMessageEvent, game_id: str, label: str, action: str, args):
    """把动作交给某个运行时。

    Args:
        shell: 插件外壳，运行时表在它的 `games` 上。
        event: AstrBot 消息事件。
        game_id: 目标游戏的注册键。
        label: 玩家看到的游戏词，写进「还没装载好」的文案。
        action: 动作名，由游戏自己认。
        args: 剥掉游戏词与动作名之后的参数。

    Returns:
        异步生成器，产出该游戏的回复；游戏没装载时产出一条说明。

    游戏没装上是可能的（`GAME` 写坏、依赖缺失），这里不抛异常。
    """
    game = (getattr(shell, "games", None) or {}).get(game_id)
    if game is None:
        yield event.plain_result(f"{label}还没装载好，可发 /默认游戏 换一个游戏。")
        return
    async for chunk in game.run(action, event, args):
        yield chunk


async def dispatch(shell, event: AstrMessageEvent, verb: str, words=None):
    """通用命令的入口：`/十连 星铁 光锥 火花`、`/仓库 方舟`。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。
        verb: 通用命令名，同时作为交给运行时的动作名。
        words: 指令名之后的词；None 表示从事件里切。

    Returns:
        异步生成器，产出回复；定不出游戏时产出一条反问。

    指令写明游戏或已有默认值时，之前那桩悬案作废——不删会让到点再提醒一次。
    """
    words = words_of(event) if words is None else list(words)
    game_id, label, rest = resolve(shell, event, words)
    if game_id is None:
        yield event.plain_result(prompt(shell, event, verb, rest))
        return
    # 指令自己写明了游戏（或已有默认）：之前那桩悬案作废，到点不该再提醒。
    clear_pending(shell, event)
    async for chunk in run(shell, event, game_id, label, verb, rest):
        yield chunk


async def dispatch_action(shell, event: AstrMessageEvent, words=None):
    """`/抽卡 [游戏] <动作> [参数…]` 的入口：外壳只切词，动作名由游戏自己认。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。
        words: 指令名之后的词；None 表示从事件里切。

    Returns:
        异步生成器，产出该动作的回复；连游戏都没定时反问，有游戏没动作时产出用法。
    """
    words = words_of(event) if words is None else list(words)
    game_id, label, rest = resolve(shell, event, words)
    if game_id is None:
        # 连游戏都没定：先问一句，答完再按 `/抽卡 <游戏> <动作>` 补跑。
        yield event.plain_result(prompt(shell, event, "抽卡", rest))
        return
    clear_pending(shell, event)
    if not rest:
        yield event.plain_result(usage_text(shell, game_id=game_id, label=label))
        return
    action, args = rest[0], rest[1:]
    async for chunk in run(shell, event, game_id, label, action, args):
        yield chunk
# ---- 签到 ----------------------------------------------------------------


def _text_of(chunk) -> str:
    """从一条回复里取出文本。

    Args:
        chunk: 一条回复，可以是 `str`，也可以是带 `get_plain_text()` 的结果对象。

    Returns:
        文本；取不出来时返回空串。

    测试里的桩事件直接产出 `str`，真事件是结果对象。
    """
    if isinstance(chunk, str):
        return chunk
    getter = getattr(chunk, "get_plain_text", None)
    if callable(getter):
        try:
            return getter()
        except Exception:  # noqa: BLE001 —— 取不出来就当空文本，不能让签到整条失败
            return ""
    return str(chunk)


async def sign_in_all(shell, event: AstrMessageEvent):
    """`/抽卡签到`：按注册顺序给每个游戏签一次，拼成**一条**消息。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。

    Returns:
        异步生成器，产出一条合并后的消息；没有可用游戏时产出一条说明。

    合并不是为了省一次点击：「每天一次」这件事本身跨游戏，
    玩家不该为了不漏签去记住哪个游戏今天签过。某一节取不到文本只影响那一节。
    """
    table = getattr(shell, "games", None) or {}
    if not table:
        yield event.plain_result("当前没有可用游戏。")
        return

    sections: list[str] = []
    for game in table.values():
        texts = [_text_of(chunk) async for chunk in game.run("签到", event)]
        body = "\n".join(text for text in texts if text).strip() or "（没有回应）"
        sections.append(f"◆ {game.display_name}\n{body}")
    yield event.plain_result("\n\n".join(sections))


# ---- 手动检查更新 --------------------------------------------------------
#
# `/抽卡更新 [游戏]` 是定时检查点的手动入口：跑的动作与 `updater` 每天
# 跑的那一轮完全相同，只是把「哪边更新了」回给发指令的人。**不新增抓取逻辑**，
# 也不在这里认识任何游戏字段——逐游戏调可选的 `refresh()`，谁实现了就轮到谁。


def _manual_task(shell) -> asyncio.Task | None:
    """取还没跑完的手动检查任务。

    Args:
        shell: 插件外壳。

    Returns:
        任务句柄；没有任务或已跑完时返回 None。

    外壳持强引用防 GC。
    """
    task = getattr(shell, "_manual_refresh_task", None)
    return task if task is not None and not task.done() else None


def cancel_update(shell) -> None:
    """卸载时取消还没跑完的手动检查（`terminate()` 调用）。

    Args:
        shell: 插件外壳。

    Returns:
        无返回值。

    重复调用无害。
    """
    task = getattr(shell, "_manual_refresh_task", None)
    if task is not None and not task.done():
        task.cancel()
    shell._manual_refresh_task = None


async def _run_update(shell, umo: str, only: set[str] | None) -> None:
    """后台跑一轮检查，把结果推回发指令的会话。

    Args:
        shell: 插件外壳。
        umo: 会话 id；空串表示发不出去。
        only: 只查这几个 `game_id`；None 表示注册表里全部。

    Returns:
        无返回值。任何异常都只让这一条消息变成「失败说明」，不冒泡到事件循环。

    抓取是阻塞 IO，各 `refresh()` 内部已经丢进线程；这里只等结果、拼消息。
    """
    started = time.monotonic()
    try:
        outcomes = await updater.run_checks(shell, only=only)
    except Exception as exc:  # noqa: BLE001 —— 手动检查失败只该回一句话
        logger.error(
            f"[astrbot_plugin_game_gacha] 手动检查异常：{type(exc).__name__}: {exc}"
        )
        await send_text(shell, umo, f"更新检查失败：{type(exc).__name__}: {exc}")
        return
    elapsed = max(0.0, time.monotonic() - started)
    lines = [f"卡池更新检查完成（{elapsed:.1f} 秒）"]
    if not outcomes:
        lines.append("没有可检查的游戏。")
    for outcome in outcomes:
        lines += ["", f"◆ {outcome.label}", outcome.text]
    await send_text(shell, umo, "\n".join(lines))


async def update_command(shell, event: AstrMessageEvent):
    """`/抽卡更新 [游戏]`：管理员立刻跑一次卡池检查并抓取（数据与出图映射）。

    Args:
        shell: 插件外壳，联网开关在它的配置上。
        event: AstrBot 消息事件，可带一个游戏词。

    Returns:
        异步生成器，产出一条回执；无权限、配置关了联网、没有可用游戏、
        游戏词认不出或已有一轮在跑时各产出一条说明，不启动检查。

    先回执再后台跑：方舟全量重建要联网抓十几页，阻塞在指令里会把整条消息卡住。
    同一时刻只允许一轮，定时任务正在跑时直接说明，不排队。
    """
    if not event.is_admin():
        yield event.plain_result("这条只能管理员用。")
        return
    if not Settings.of(shell).allow_network:
        yield event.plain_result(
            "配置里关掉了联网（allow_network=false），没法检查更新。"
        )
        return

    table = getattr(shell, "games", None) or {}
    if not table:
        yield event.plain_result("当前没有可用游戏。")
        return

    words = words_of(event)
    only: set[str] | None = None
    targets = table
    if words:
        spec = games_pkg.find_game(words[0])
        if spec is None or spec.game_id not in table:
            yield event.plain_result(f"没有叫「{words[0]}」的游戏。")
            return
        only = {spec.game_id}
        targets = {spec.game_id: table[spec.game_id]}

    if updater.busy(shell) or _manual_task(shell) is not None:
        yield event.plain_result("已经在检查了，等这一轮跑完再发一次。")
        return

    names = "、".join(
        getattr(game, "display_name", game_id) for game_id, game in targets.items()
    )
    umo = getattr(event, "unified_msg_origin", "") or ""
    shell._manual_refresh_task = asyncio.create_task(_run_update(shell, umo, only))
    yield event.plain_result(f"开始检查卡池更新（{names}），跑完回在本会话。")


# ---- 沙盒 ----------------------------------------------------------------

# `/沙盒` 的参数词。显式进入要过权限（`sandbox_access`），退出与查状态不用：
# 权限改成「管理员」之后，普通成员手上那个沙盒还开着的，得能自己退出去。
_SANDBOX_STATUS_WORDS = ("状态", "查询", "?")
_SANDBOX_OPEN_WORDS = ("开", "进入", "开启", "on")
_SANDBOX_CLOSE_WORDS = ("关", "退出", "关闭", "off")
_SANDBOX_DENIED = "这条只能管理员用。"


async def sandbox_command(shell, event: AstrMessageEvent):
    """`/沙盒`：全局开关，不分游戏。裸发切换，带「开/关/状态」显式指定。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件，第二个词可取 `开` / `关` / `状态`。

    Returns:
        异步生成器，产出一条沙盒状态；权限配成「管理员」且发指令的不是管理员时，
        进入的请求产出一条拒绝说明。

    显式沙盒里抽历史池与当期池都不扣主档抽数，水位/契约/仓库写进临时档，
    跨指令累加，退出即焚。配置档位自动开的隐性沙盒抽当期池会自动退出。
    **退出与查状态不受权限拦**：否则普通成员手上开着的沙盒只能等它到期。
    """
    key = shell._identity(event)
    sandbox_mod.reap(shell)
    text = (getattr(event, "message_str", "") or "").strip().split()
    word = text[1] if len(text) > 1 else ""
    settings = Settings.of(shell)

    if word in _SANDBOX_STATUS_WORDS:
        active = sandbox_mod.active(shell, key)
        state = "已开启" if active else "未开启"
        left = sandbox_mod.remaining(shell, key)
        tail = f"，还剩 {left // 60} 分 {left % 60} 秒" if active else ""
        yield event.plain_result(f"沙盒：{state}{tail}。\n{history_view.render_sandbox_state(active)}")
        return

    if word in _SANDBOX_OPEN_WORDS:
        if settings.sandbox_admin_only and not event.is_admin():
            yield event.plain_result(_SANDBOX_DENIED)
            return
        entered = True
        # 已开着也调用一次：配置自动开的隐性状态会被显式指令升级为显式。
        sandbox_mod.enter(shell, key, explicit=True)
    elif word in _SANDBOX_CLOSE_WORDS:
        entered = False
        sandbox_mod.drop(shell, key)
    else:
        # 裸发（或没认出参数）：切换。在里面就是退出，退出永远放行；
        # 不在里面才是进入，要过权限。
        if (
            settings.sandbox_admin_only
            and not sandbox_mod.active(shell, key)
            and not event.is_admin()
        ):
            yield event.plain_result(_SANDBOX_DENIED)
            return
        entered = sandbox_mod.toggle(shell, key)

    yield event.plain_result(history_view.render_sandbox(entered))


# ---- 帮助 ----------------------------------------------------------------


def _width(text: str) -> int:
    """数一个字符串在等宽终端里占几列：全角字符算两列。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    """把一行补到 `width` 列宽，至少留一个空格作为列间隔。"""
    return text + " " * max(1, width - _width(text))


def _usage_width() -> int:
    """取帮助里用法列的对齐宽度：`_MIN_WIDTH` 与最长用法加两列中的较大者。"""
    return max(_MIN_WIDTH, max(_width(doc.usage) for doc in shell_help.COMMANDS) + 2)


def usage_text(shell, game_id: str | None = None, label: str = "") -> str:
    """取 `/抽卡` 的用法。

    Args:
        shell: 插件外壳。
        game_id: 只看这个游戏的动作用法；None 表示按游戏分列全部。
        label: 写进用法文案的游戏词，只有给了 `game_id` 时才读。

    Returns:
        用法文案；没有可用游戏时返回「当前没有可用游戏」。
    """
    table = getattr(shell, "games", None) or {}
    if game_id is not None:
        game = table.get(game_id)
        actions = list(game.action_table()) if game is not None else []
        head = f"用法：/抽卡 {label} <动作> [参数…]"
        return head + ("\n动作：" + "、".join(actions) if actions else "")
    if not table:
        return "当前没有可用游戏。"
    lines = ["用法：/抽卡 [游戏] <动作> [参数…]"]
    for game in table.values():
        prefix = getattr(game, "prefix", "")
        actions = "、".join(game.action_table())
        lines.append(f"{prefix}：{actions}")
    return "\n".join(lines)


def render_help(shell, event: AstrMessageEvent | None = None) -> str:
    """拼出合并帮助：通用入口一节加每款游戏一节。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件，用来标出这个人的默认游戏；None 时只给设置提示。

    Returns:
        帮助全文；没有可用游戏时返回「当前没有可用游戏」。

    每款游戏那一节用它的 `help_text()` 原文，本模块不改写规则文案。
    """
    table = getattr(shell, "games", None) or {}
    if not table:
        return "当前没有可用游戏。"

    width = _usage_width()
    lines = ["【抽卡模拟器】", "", "■ 通用入口"]
    lines += [_pad(doc.usage, width) + doc.summary for doc in shell_help.COMMANDS]
    lines += [
        "",
        "· 第 2 个词写游戏（" + " / ".join(labels(shell).values()) + "），不写就用你的默认",
    ]

    store = getattr(shell, "defaults", None)
    if store is not None and event is not None:
        uid, platform = shell._identity(event)
        lines.append(f"· 你的默认游戏：{store.describe(uid, platform)}")
    else:
        lines.append("· 发 /默认游戏 方舟 设你的默认游戏（每人一份，跨群通用）")

    for game in table.values():
        lines += ["", f"◆ {game.display_name}", "", game.help_text().strip()]
    return "\n".join(lines)


def _help_section(shell, game_id: str) -> str | None:
    """取某款游戏的那一节帮助。

    Args:
        shell: 插件外壳。
        game_id: 游戏注册键。

    Returns:
        `◆ 名字` 加它自己的规则长文；游戏没注册时返回 None。
    """
    game = (getattr(shell, "games", None) or {}).get(game_id)
    if game is None:
        return None
    return f"◆ {game.display_name}\n{game.help_text().strip()}"


async def help_command(shell, event: AstrMessageEvent, words=None):
    """`/抽卡帮助 [游戏]`：带游戏词只给那一节。

    Args:
        shell: 插件外壳。
        event: AstrBot 消息事件。
        words: 指令名之后的词；None 表示从事件里切。

    Returns:
        异步生成器，产出一条消息；写了游戏但没装载时产出一条说明。
    """
    words = words_of(event) if words is None else list(words)
    if words:
        spec = games_pkg.find_game(words[0])
        if spec is not None:
            section = _help_section(shell, spec.game_id)
            if section is None:
                yield event.plain_result(f"{spec.prefix}还没装载好。")
                return
            yield event.plain_result(section)
            return
    yield event.plain_result(render_help(shell, event))
