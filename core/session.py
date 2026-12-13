"""会话：一次「等你回一句话」的悬挂状态。

一张表挂在**外壳**上（`shell._sessions`），键是 `(uid, platform)`，值是一条 `Session`。
游戏不各自持有字典——那正是 v0.4 的病根：方舟一条、星铁一条、反问一条，三条都靠裸消息
回复，`main.py` 按注册顺序分发，谁先认得就谁吃掉。

三条不变量：

1. **同时最多一条**。`open()` 开新的会把旧的顶掉，并把旧的返回给调用方——调用方据此在
   回复末尾补一句「（已取消上一个：…）」。不静默顶替，否则玩家会以为自己还在上一条里。
2. **`label` / `reopen` 由创建方写好**。外壳要用它们拼「已超时，请重新发 X」，但外壳不
   认识任何游戏名，也不该去猜某个 `kind` 该配什么词。
3. **只在内存**。进程重启就没了——会话不是存档，没有「恢复上次的选择」这回事。

本模块不 import 任何游戏，也不出现某个游戏的语义（`owner` 只是注册表里的 `game_id`）。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

__all__ = [
    "CANCEL_WORDS",
    "CONFIRM_WORDS",
    "PAGE_WORDS",
    "Session",
    "TTL_SECONDS",
    "cancel_all",
    "drop",
    "get",
    "is_cancel",
    "is_confirm",
    "new_expiry",
    "open",
    "table",
    "takeover_note",
    "tokens_of",
]

# 一条会话的默认存活秒数，与面板 `timeouts.session_ttl` 的默认值一致。
# 调用点从配置读入后显式传给 `new_expiry()`；这里只作纯函数的缺省参数。
TTL_SECONDS = 300.0

# 三个通用词表。都是界面词，与哪款游戏无关。
CONFIRM_WORDS: frozenset[str] = frozenset({"确认", "确定"})
CANCEL_WORDS: frozenset[str] = frozenset({"取消", "放弃", "退出"})
PAGE_WORDS: frozenset[str] = frozenset({"下一页", "上一页", "返回"})

# 一条自由消息里的分隔符。角色名本身可能含「·」，所以「·」不算分隔。
_SPLIT = re.compile(r"[\s,，、;；/|+]")


@dataclass
class Session:
    """一条待回复的会话。

    `kind` 只用来分派语义，取值由创建方定；外壳只读 `owner` / `label` / `reopen` / `expires`。

    Args:
        owner: 会话属于哪个游戏，取注册表里的 `game_id`。
        kind: 语义标签（`choice` / `claim` / `warehouse`），各游戏自定。
        label: 给人看的名字，如「方舟 自选」，用在顶掉旧会话与超时提示里。
        reopen: 超时后提示玩家重发的指令。
        expires: 截止时刻，来自 `time.time()`，不是 `time.monotonic()`。
        stage: 多步会话走到第几步，由创建方解释。
        pool_id: 会话关联的卡池 id，没有则空串。
        tab: 仓库菜单当前档位，没有则空串。
        page: 仓库菜单当前页码，从 1 起。
        payload: 创建方自用的数据，外壳不读。
    """

    owner: str  # game_id
    kind: str  # 语义标签，各游戏自定
    label: str  # 人话名，如「方舟 自选」
    reopen: str  # 超时后提示玩家重发的指令
    expires: float  # time.time() 的截止时刻
    stage: str = ""
    pool_id: str = ""
    tab: str = ""
    page: int = 1
    payload: dict = field(default_factory=dict)

    def alive(self, now: float | None = None) -> bool:
        """会话是否还没到期。

        Args:
            now: 当前时刻，来自 `time.time()`。测试传入固定值以控制时间。

        Returns:
            未到期返回 True。恰好等于截止时刻时返回 False。
        """
        return (time.time() if now is None else now) < self.expires


def new_expiry(now: float | None = None, ttl: float = TTL_SECONDS) -> float:
    """算一条会话的截止时刻。

    Args:
        now: 当前时刻，来自 `time.time()`；不传就现取。
        ttl: 存活秒数，默认 `TTL_SECONDS`（300 秒）。

    Returns:
        `now + ttl`，调用方存进 `Session.expires`。
    """
    return (time.time() if now is None else now) + ttl


def tokens_of(text: str) -> tuple[str, ...]:
    """把一条消息切成 token。

    序号、名字、翻页词共用一套分隔符：空白、半角与全角逗号、顿号、分号、斜杠、竖线、加号。
    角色名里的「·」不算分隔，所以「阿米娅·近卫」整个是一个 token。

    Args:
        text: 玩家发来的整条消息，允许为空串。

    Returns:
        去掉空段后的 token 元组；输入为空或全是分隔符时返回空元组。
    """
    return tuple(token for token in _SPLIT.split((text or "").strip()) if token)


def is_confirm(text: str) -> bool:
    """这句话是不是「确认」。

    Args:
        text: 玩家回复的整条消息。

    Returns:
        去空白后与 `CONFIRM_WORDS` 任一项完全相同时返回 True。「确认一下」不算。
    """
    return (text or "").strip() in CONFIRM_WORDS


def is_cancel(text: str) -> bool:
    """这句话是不是「取消」。

    Args:
        text: 玩家回复的整条消息。

    Returns:
        去空白后与 `CANCEL_WORDS` 任一项完全相同时返回 True。「先取消吧」不算。
    """
    return (text or "").strip() in CANCEL_WORDS


def table(shell) -> dict[tuple[str, str], Session]:
    """取外壳上的会话表，没有就建一张。

    Args:
        shell: 插件外壳，表挂在它的 `_sessions` 属性上。

    Returns:
        键为 `(uid, platform)`、值为 `Session` 的字典，由调用方原地修改。
    """
    current = getattr(shell, "_sessions", None)
    if current is None:
        current = {}
        shell._sessions = current
    return current


def get(shell, key: tuple[str, str]) -> Session | None:
    """取这人的会话。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。

    Returns:
        会话对象；没有则 None。
    """
    return table(shell).get(key)


def open(shell, key: tuple[str, str], new: Session) -> Session | None:
    """开一条会话，同一人已有的那条被顶掉。

    同时清掉这人的反问（`_pending`）：反问与菜单会话都靠裸消息回复，同时存在会抢消息。
    清理放在这里，因为会话创建只有这一个入口。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        new: 要开的会话。

    Returns:
        被顶掉的旧会话；没有则 None。调用方据它决定是否追加 `takeover_note()`。
    """
    current = table(shell)
    old = current.get(key)
    current[key] = new
    _drop_prompt(shell, key)
    return old


def _drop_prompt(shell, key: tuple[str, str]) -> None:
    """取消这人的反问：从 `_pending` 里摘掉并取消等待中的任务。"""
    pending = getattr(shell, "_pending", None)
    if not pending:
        return
    entry = pending.pop(key, None)
    task = getattr(entry, "task", None)
    if task is not None:
        task.cancel()


def drop(shell, key: tuple[str, str]) -> Session | None:
    """删掉这人的会话。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。

    Returns:
        被删掉的会话；本来就没有则 None。
    """
    return table(shell).pop(key, None)


def cancel_all(shell) -> None:
    """清空整张会话表，插件卸载时调用。

    不清的话，重载后的新对象会读到上一轮的截止时刻，玩家会拿到一条不属于当前进程的会话。

    Args:
        shell: 插件外壳。
    """
    table(shell).clear()


def takeover_note(old: Session | None) -> str:
    """顶掉旧会话时追加给玩家的那一行。

    Args:
        old: 被顶掉的会话，可以为 None。

    Returns:
        形如「（已取消上一个：方舟 自选）」的一行；没有旧会话时返回空串。
    """
    if old is None:
        return ""
    return f"（已取消上一个：{old.label}）"
