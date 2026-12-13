"""仓库菜单：参数解析、读哪本账、分页、会话接管。

两款游戏的 `/仓库` 走同一条流程，只差三样东西：档位表（哪个档位对应哪些条目）、条目
怎么取、版式怎么排。这三样留在游戏包，其余在这里。

公开：Spec、Args、View、Page、
      parse_args(words, spec) -> Args
      select_view(store=, shell=, key=, game_id=, settings=) -> View
      slice_page(rows, page, per_page) -> Page
      open_session(shell, key, spec, tab, page) -> str
      handle_free_text(event, current, shell=, key=, spec=, render=)
      consume(event)
      close_text() -> str
不做什么：不读库、不排序、不拼版式、不认任何一款游戏的档位名。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from astrbot.api.event import AstrMessageEvent

from ..core import sandbox, saves
from ..core import session as session_mod
from ..core import settings as settings_module

__all__ = [
    "Args",
    "Page",
    "Spec",
    "View",
    "close_text",
    "consume",
    "handle_free_text",
    "open_session",
    "parse_args",
    "select_view",
    "slice_page",
]

# 仓库会话在共用会话表里的 `kind`。两个游戏用同一个值没关系：会话表按 `owner` 分派，
# 各认各的。
KIND = "warehouse"

# 关闭仓库时回的那一句。两款游戏原本各写了一份完全相同的文案。
_CLOSE_TEXT = "仓库已关闭。"

# 一页放几条的兜底值。调用方读配置，配置读坏了才用这个数。
_FALLBACK_PAGE_SIZE = 12


@dataclass(frozen=True)
class Spec:
    """一款游戏的仓库菜单长什么样。

    `tab_of_word` 把玩家写的词变成档位号；`tab_keys` 是裸消息里能直接当档位用的词集合（用于
    菜单会话，不含翻页词）。`hint` 与 `example` 只出现在错误提示里，由游戏侧写好，因为可选的
    档位名两款游戏不同。

    Args:
        owner: 会话归属，取注册表里的 `game_id`。
        label: 会话名，如「方舟 仓库」，用于「已取消上一个」提示。
        reopen: 会话超时后提示玩家重发的指令。
        default_tab: 没写档位时开哪一档。
        tab_of_word: 词 → 档位号；不认识时返回 None。
        tab_keys: 菜单会话里能直接当档位用的词。
        hint: 档位写错时的提示后半句，列出可选档位。
        example: 页码写错时的示例指令。
    """

    owner: str
    label: str
    reopen: str
    default_tab: str
    tab_of_word: Callable[[str], str | None]
    tab_keys: frozenset[str]
    hint: str
    example: str


@dataclass(frozen=True)
class Args:
    """`/仓库` 的参数解析结果。

    `one_shot` 为真表示这条只回一次、不开菜单：带页码时是一次性查询，档位写错时也是一次性
    （回错误句，不留悬挂会话）。

    Args:
        tab: 档位号，空串表示还没定。
        page: 页码，从 1 起。
        problem: 非空时直接回这句，不再往下走。
        one_shot: 是否只回一次而不开会话。
    """

    tab: str = ""
    page: int = 1
    problem: str = ""
    one_shot: bool = True


@dataclass(frozen=True)
class View:
    """这次仓库读哪本账。

    `store` 与 `uid` 一起决定读哪份数据：沙盒临时档、历史档（同库换 uid）或主档。`scope` 供
    调用方取页眉。

    Args:
        store: 要读的存档对象。
        uid: 要读的 uid，可能是历史档 uid。
        platform: 平台标识。
        scope: 来源，`SCOPE_SANDBOX` / `SCOPE_SHADOW` / `SCOPE_MAIN` 之一。
    """

    store: object
    uid: str
    platform: str
    scope: str


@dataclass(frozen=True)
class Page:
    """切好的一页。

    Args:
        rows: 这一页的条目，类型由调用方决定。
        number: 实际显示的页码，越界时为 1。
        total_pages: 总页数，空列表时为 1。
        total: 总条数。
        requested: 玩家请求的页码，越界时与 `number` 不同。
        adjusted: 页码是否被改过，调用方据此加一句说明。
    """

    rows: tuple
    number: int = 1
    total_pages: int = 1
    total: int = 0
    requested: int = 1
    adjusted: bool = False


def close_text() -> str:
    """关掉仓库时回的那一句。

    Returns:
        「仓库已关闭。」两款游戏原本各写了一份完全相同的文案，现在共用这一处。
    """
    return _CLOSE_TEXT


def parse_args(words: Sequence[str], spec: Spec) -> Args:
    """解析 `/仓库` 后面的词。

    裸数字永远是档位（星级），不是页码——同一个指令里的数字只能有一个含义。页码只在带档位词时
    写（`/仓库 5星 2`），这样「回 5 看 5★」在参数与菜单里一致。越界页码不在这里夹，交给
    `slice_page` 回第 1 页并给一句说明。

    Args:
        words: 指令后面拆出的词序列。
        spec: 这款游戏的菜单定义。

    Returns:
        `Args`。没写词时取默认档位并开会话；档位写错时 `problem` 非空。
    """
    if not words:
        return Args(tab=spec.default_tab, page=1, problem="", one_shot=False)
    first = str(words[0]).strip()
    tab = spec.tab_of_word(first)
    if tab is None:
        return Args(problem=f"没有这一档。{spec.hint}", one_shot=True)
    if len(words) == 1:
        # 裸档位号 = 开会话（接着还能翻页）；档位词 = 一次性，给不想用菜单的人。
        return Args(tab=tab, page=1, problem="", one_shot=not first.isdigit())
    second = str(words[1]).strip()
    if not second.isdigit():
        return Args(problem=f"页码得是整数。例如：{spec.example}", one_shot=True)
    return Args(tab=tab, page=int(second), problem="", one_shot=True)


def select_view(
    *, store, shell, key: tuple[str, str], game_id: str, settings
) -> View:
    """这次仓库读哪本账：沙盒临时档 > 隔离历史档 > 主档。

    沙盒临时档按 `(uid, platform, game_id)` 缓存；还没建就建一份空库，列出的只有本局抽到的
    东西。这里只读，不写主档。

    Args:
        store: 主档的存档对象。
        shell: 插件外壳，沙盒状态挂在上面。
        key: `(uid, platform)` 二元组。
        game_id: 游戏 id，沙盒临时档按它分开。
        settings: 本次指令的配置快照。

    Returns:
        `View`，其 `scope` 与 `saves.warehouse_scope()` 的判定同源。
    """
    uid, platform = key
    scope = saves.warehouse_scope(
        settings,
        sandbox_active=sandbox.active(shell, key),
        history_pull_active=saves.history_view_active(shell, key, game_id),
    )
    if scope == saves.SCOPE_SANDBOX:
        temp = sandbox.store_for(
            shell, key, game_id, sandbox.fresh_factory(type(store))
        )
        return View(temp, uid, platform, scope)
    if scope == saves.SCOPE_SHADOW:
        return View(store, saves.shadow_uid(uid), platform, scope)
    return View(store, uid, platform, scope)


def slice_page(rows: Sequence, page: int, per_page: int) -> Page:
    """切页。页码越界一律回到第 1 页，不夹到最后一页。

    翻过头的人想看的其实是「从头再来一遍」，按到最后一页只会再翻一次。空列表也给 1 页，避免
    出现「第 1/0 页」。

    Args:
        rows: 全部条目。
        page: 玩家请求的页码。
        per_page: 每页条数；不为正时用兜底值 12。

    Returns:
        `Page`，`adjusted` 标出页码是否被改过。
    """
    total = len(rows)
    size = per_page if per_page > 0 else _FALLBACK_PAGE_SIZE
    pages = max(1, -(-total // size))
    adjusted = page < 1 or page > pages
    number = 1 if adjusted else page
    start = (number - 1) * size
    return Page(
        rows=tuple(rows[start : start + size]),
        number=number,
        total_pages=pages,
        total=total,
        requested=page,
        adjusted=adjusted,
    )


def open_session(shell, key: tuple[str, str], spec: Spec, tab: str, page: int) -> str:
    """开一条仓库会话。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        spec: 这款游戏的菜单定义。
        tab: 当前档位。
        page: 当前页码。

    Returns:
        「（已取消上一个：…）」的附注，没有旧会话时为空串，调用方直接拼在回复末尾。
    """
    new = session_mod.Session(
        owner=spec.owner,
        kind=KIND,
        label=spec.label,
        reopen=spec.reopen,
        expires=session_mod.new_expiry(
            ttl=settings_module.Settings.of(shell).session_ttl
        ),
        tab=tab,
        page=page,
    )
    return session_mod.takeover_note(session_mod.open(shell, key, new))


async def handle_free_text(
    event: AstrMessageEvent,
    current,
    *,
    shell,
    key: tuple[str, str],
    spec: Spec,
    render: Callable[[str, int], str],
):
    """仓库会话里的裸消息：档位词、翻页词、退出。

    只认 `spec.tab_keys` 里的词与四个翻页词，其余一律放行给 LLM——仓库是看一眼的动作，不该把
    正常聊天吃掉。每条消费掉的消息都要调 `consume()`，否则同一条会再走一遍 LLM。

    Args:
        event: AstrBot 消息事件。
        current: 这人当前的会话对象。
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        spec: 这款游戏的菜单定义。
        render: `(档位, 页码) -> 文本`，由游戏侧提供，负责取数与排版。

    Yields:
        翻页或换档后的页面文本；退出时是「仓库已关闭。」。不认识的词不 yield 任何内容。
    """
    text = (event.message_str or "").strip()
    if not text or text.startswith("/"):
        return
    tab = current.tab or spec.default_tab
    page = current.page or 1

    if text in session_mod.CANCEL_WORDS:
        session_mod.drop(shell, key)
        consume(event)
        yield event.plain_result(_CLOSE_TEXT)
        return

    if text in spec.tab_keys:
        tab, page = text, 1
    elif text == "下一页":
        page += 1
    elif text == "上一页":
        page = max(1, page - 1)
    elif text == "返回":
        page = 1
    else:
        return

    consume(event)
    current.tab, current.page = tab, page
    current.expires = session_mod.new_expiry(
        ttl=settings_module.Settings.of(shell).session_ttl
    )
    yield event.plain_result(render(tab, page))


def consume(event: AstrMessageEvent) -> None:
    """把这条消息从 LLM 那里截下来。

    Args:
        event: AstrBot 消息事件。
    """
    event.stop_event()
    event.should_call_llm(False)
