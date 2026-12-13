"""方舟的指令体：解析参数、读写存档、拼回复。

`main.py` 只保留指令名与转调——AstrBot 用 `handler.__module__` 找插件，定义在子模块里
的 `@filter.command` 会被静默跳过（见 AGENTS.md「运行」一节），所以带装饰器的方法必须
留在入口文件。这里收的是方法体：它们拿方舟的运行时 `rt` 和事件对象，产出
`event.plain_result(...)`，由外壳 yield 出去。

`rt` 是 `ArkRuntime`，这里只用到它的这几样东西：

- 存档与数据：`store`、`snapshot`、`roster`、`banners`、`limited`、`discounts`；
- 规则表：`up_rules`、`select_rules`、`reward_rules`、`pick_rules`、`pity_groups`、
  `channel_rules`；
- 方舟自己的两件：`_register(event)`（建档 + 新人礼）、`_not_ready_text()`；
- 跨游戏的外壳服务：`rt.shell._identity(event)`、`rt.shell._lock_for(uid, platform)`。

测试会造一个只塞了 `store` 与 `snapshot` 的 runtime 直接驱动这些函数，所以读装载结果
一律按「可能还没就绪」处理：`_choices`、`reward_rules` 这类字段缺失时按空值走，而不是
抛 AttributeError——「没初始化」不该表现成「功能坏了」。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

import re
from typing import Sequence

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At

from ...app import pull as pull_flow
from ...app import warehouse as warehouse_flow
from ...core import batch as batch_module
from ...core import economy
from ...core import history_view
from ...core import pity as pity_module
from ...core import sandbox
from ...core import saves
from ...core import session as session_mod
from ...core import settings as settings_module
from . import choice as choice_module
from . import engine as ark_engine
from . import exchange as exchange_module
from . import history as history_module
from . import maintenance as ark_maintenance
from . import pools as pool_module
from . import service as ark_service
from . import warehouse as warehouse_module
from .render import glue as render_glue
from .views import (
    choice_line,
    render_adjust,
    render_choice_candidates,
    render_choice_locked,
    render_choice_locked_already,
    render_choice_preview,
    render_choice_problem,
    render_choice_required,
    render_choice_usage,
    render_contract_line,
    render_exchange_candidates,
    render_exchange_closed,
    render_exchange_insufficient,
    render_exchange_ok,
    render_exchange_unavailable,
    render_exchange_usage,
    render_guarantee_note,
    render_gift_note,
    render_newbie_notice,
    render_pool_list,
    render_pool_problem,
    render_pull_brief,
    render_pulls,
    render_select_note,
    render_signin,
    render_warehouse,
)

CHOICE_COLLECT = "collect"
CHOICE_CONFIRM = "confirm"

# 抽历史池的关键词。必须紧跟在游戏词之后，写在别处不算。
# 关键字与版式共用一个来源，别在两处各写一遍。
HISTORY_WORD = history_view.HISTORY_WORD

# `历史 <全称> [YYYY-MM-DD]` 的档期。次数在切片 06 里加到它前面。
_DATE_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")

# 这条会话在共用会话表里怎么被认出来。`label` / `reopen` 是给外壳拼「已取消 / 已超时」
# 用的，所以必须是人话与可照抄的指令。
ARK_OWNER = "ark"
ARK_CHOICE_LABEL = "方舟 自选"
ARK_CHOICE_REOPEN = "/抽卡 方舟 自选"

# 仓库会话：与自选共用那张表，靠 `kind` 分开。`kind` 的值由 `app/warehouse.py` 定。
WAREHOUSE_LABEL = "仓库"
WAREHOUSE_REOPEN = "/仓库"

# 仓库菜单的通用流程需要知道方舟这一套档位名与错误句示例。
_WAREHOUSE_SPEC = warehouse_flow.Spec(
    owner=ARK_OWNER,
    label=WAREHOUSE_LABEL,
    reopen=WAREHOUSE_REOPEN,
    default_tab=warehouse_module.DEFAULT_TAB,
    tab_of_word=warehouse_module.tab_of_word,
    tab_keys=frozenset(warehouse_module.TAB_STARS) | {warehouse_module.TAB_ALL},
    hint="可选：6星 / 5星 / 4星 / 3星 / 全部",
    example="/仓库 5星 2",
)


def _sessions(rt) -> dict:
    """这个人手上那张会话表的整体。

    Args:
        rt: 方舟运行时。

    Returns:
        会话表；运行时没有外壳指针时返回空字典，不让读会话变成异常。
    """
    shell = getattr(rt, "shell", None)
    return session_mod.table(shell) if shell is not None else {}


def _open_choice(rt, key, pool_id: str, stage: str, six=(), five=()) -> str:
    """开一条自选会话，或换掉当前那条。

    Args:
        rt: 方舟运行时。
        key: `(uid, platform)` 二元组。
        pool_id: 池 id。
        stage: 会话阶段，取 `CHOICE_COLLECT` 或 `CHOICE_CONFIRM`。
        six: 已选的 6★ id。
        five: 已选的 5★ id。

    Returns:
        要追加在回复末尾的「已取消上一个」提示；没有旧会话可取消时返回空串。运行时没有外壳
        指针时也返回空串。
    """
    shell = getattr(rt, "shell", None)
    if shell is None:
        return ""
    new = session_mod.Session(
        owner=ARK_OWNER,
        kind="choice",
        label=ARK_CHOICE_LABEL,
        reopen=ARK_CHOICE_REOPEN,
        expires=session_mod.new_expiry(
            ttl=settings_module.Settings.of(shell).session_ttl
        ),
        stage=stage,
        pool_id=pool_id,
        payload={"six": tuple(six), "five": tuple(five)},
    )
    return session_mod.takeover_note(session_mod.open(shell, key, new))


def _words(event: AstrMessageEvent, args: Sequence[str] | None) -> list[str]:
    """指令名之后的词。

    Args:
        event: AstrBot 消息事件。
        args: 外壳转发进来时已剥掉游戏词的词列表；None 表示从消息里自己切。

    Returns:
        词列表。直接调这些函数时（旧测试、兼容别名还没接手的路径）从消息里切掉第一个词，
        行为与旧版逐字一致。
    """
    if args is not None:
        return [str(word) for word in args]
    return event.message_str.strip().split()[1:]


async def cmd_help(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """看指令与规则说明。用法：`/抽卡帮助`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 未使用。

    Returns:
        异步生成器，产出一条消息。
    """
    notice = rt._register(event)
    # 文案由 runtime 给（`help_text()`），星铁走 `/抽卡帮助 星铁` 那条同构的路。
    # 帮助最后一行是版权声明；notice 自带换行，不再手动加。
    yield event.plain_result(rt.help_text() + notice)


async def cmd_pool_query(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """查看当前进行中的卡池。用法：`/卡池查询 [限定|常驻|限时|中坚|联动|全部]`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 可选的类别词。

    Returns:
        异步生成器，产出一条消息；卡池快照没装载时给带处理指引的提示。
    """
    notice = rt._register(event)
    if rt.snapshot is None:
        reason = rt._load_error or "未知原因"
        yield event.plain_result(
            f"卡池数据未就绪：{reason}\n"
            "请管理员在 AstrBot 根目录执行：\n"
            ".venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_data.py"
        )
        return

    words = _words(event, args)
    wanted = words[0] if words else None
    uid, platform = rt.shell._identity(event)
    now = pool_module.timestamp_of()
    text = render_pool_list(
        rt.snapshot,
        now,
        wanted=wanted,
        known_categories=pool_module.CATEGORY_ORDER,
        up_text=ark_service.up_text_map(rt),
        boost_text=ark_service.boost_text_map(rt),
        choice_text=_choice_text_map(rt, uid, platform, now),
    )
    yield event.plain_result(text + notice)


async def cmd_history(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """看开放的历史池。用法：`/历史卡池 [年份] [类别]`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 可选的年份与类别词，顺序随玩家。

    Returns:
        异步生成器，产出一条消息。

    查看是目录：开关关着也要列得出池名，管理员才知道该把什么写进配置。抽卡权限另走历史池的
    解析，这里不授予任何东西。
    """
    notice = rt._register(event)
    if rt.snapshot is None or rt.banners is None:
        yield event.plain_result(rt._not_ready_text())
        return

    # 查看是目录：开关关着也要列得出池名，管理员才知道该把什么写进配置。
    # 抽卡权限另走 history.resolve()，这里不授予任何东西。
    settings = settings_module.Settings.of(rt.shell)
    enabled = settings.history_enabled

    key = rt.shell._identity(event)
    words = _words(event, args)
    now = pool_module.timestamp_of()
    index = history_module.build(rt.snapshot, rt.banners, now, settings)
    year, category, problem = _history_args(words, index, browse=True)
    if problem:
        yield event.plain_result(problem + notice)
        return

    in_sandbox = sandbox.active(rt.shell, key)
    if category:
        text = history_view.render_category(
            index, year, category, game_word=rt.prefix, sandbox=in_sandbox,
            browse=True, enabled=enabled,
            category_limit=settings.category_limit,
        )
    else:
        text = history_view.render_page(
            index, year, game_word=rt.prefix, order=history_module.CATEGORY_ORDER,
            sandbox=in_sandbox, browse=True, enabled=enabled,
            preview_limit=settings.preview_limit,
        )
    yield event.plain_result(text + notice)


def _history_target(index, rest: Sequence[str], game_word: str):
    """把 `历史 <全称> [档期]` 解析成一个历史池。

    Args:
        index: 历史池索引。
        rest: `历史` 之后的词。
        game_word: 玩家写下的游戏词，用在报错文案里。

    Returns:
        `(entry, problem)`：认出来时 `problem` 为空串，否则为空 entry 加一段用法说明。

    池名可能是 `标准寻访·175` 这种带数字的，也可能是多段词，所以全称按「去掉末尾档期之后的
    全部词」拼回去比对，不做前缀匹配——历史池名里数字多，前缀一次能命中几十个。
    """
    parts = [str(word).strip() for word in rest if str(word).strip()]
    date = ""
    if parts and _DATE_RE.match(parts[-1]):
        date = parts.pop()
    name = " ".join(parts).strip()
    if not name:
        return None, (
            f"用法：/十连 {game_word} 历史 <卡池全称> [YYYY-MM-DD]（/单抽 同理）\n"
            f"看有哪些：/历史卡池 {game_word}"
        )
    if "@" in name:
        head, _, tail = name.partition("@")
        if _DATE_RE.match(tail.strip()):
            name, date = head.strip(), tail.strip()
    match = history_module.resolve(index, name, date)
    if match.ok:
        return match.entry, ""
    return None, history_view.render_match_problem(
        match,
        name,
        game_word=game_word,
        scope_words="限定 / 联动 / 单UP",
        year=index.latest_year(),
    )


def _history_exchange_target(index, words: Sequence[str], game_word: str):
    """把 `历史 <全称> [档期] [干员名]` 拆成池与干员名。

    Args:
        index: 历史池索引。
        words: `历史` 之后的词，已摘掉档位。
        game_word: 玩家写下的游戏词。

    Returns:
        `(entry, 干员名, problem)`。

    池名可能是多段词，干员名也可能被玩家拆成两段，所以不能按词数猜边界：从整串开始逐段缩短
    交给 `_history_target`，第一个认出来的就是池，剩下的是干员名。
    """
    problem = ""
    for end in range(len(words), 0, -1):
        entry, problem = _history_target(index, words[:end], game_word)
        if entry is not None:
            return entry, " ".join(str(word) for word in words[end:]), ""
    return None, "", problem


def _history_keep(rt, settings, now) -> tuple[str, ...]:
    """当前开放的历史池 id，给清理函数当保留集。

    Args:
        rt: 方舟运行时。
        settings: 插件设置。
        now: 当前时刻（Unix 时间戳）。

    Returns:
        池 id 元组；历史功能关着时返回空元组。

    抽现行池时也要传：历史契约只因抽历史池才攒下，但清理发生在每次抽卡前。漏掉这里，玩家
    第一次抽历史池攒的契约会在下一次抽现行池时凭空消失。
    """
    if not settings.history_enabled:
        return ()
    index = history_module.build(rt.snapshot, rt.banners, now, settings)
    return tuple(entry.pool_id for entry in index.entries)


def _history_args(words: Sequence[str], index, *, browse: bool = False):
    """解析历史池列表的参数。

    Args:
        words: 指令之后的词。
        index: 历史池索引，用来认年份。
        browse: 是否为「只看不抽」的列表语境。

    Returns:
        `(year, category, problem)`。年份与类别的顺序随玩家，多写或写错都在 `problem` 里给用法。
    """
    return history_view.parse_args(
        words,
        index,
        aliases=history_module.CATEGORY_ALIASES,
        browse=browse,
        usage="/历史卡池 [年份] [限定|联动|单UP]",
        empty_hint=(
            "现在没有符合范围的历史池。\n"
            "（范围：限定 / 联动 / 初次单UP；复刻与常驻不开放）"
        ),
    )


def _choice_text_map(rt, uid: str, platform: str, now: int) -> dict[str, str]:
    """每个自选池一行状态，给 `/卡池查询` 用。

    Args:
        rt: 方舟运行时。
        uid: 用户 id。
        platform: 平台名。
        now: 当前时刻（Unix 时间戳）。

    Returns:
        池 id → 状态文案；存档或名册未装载时返回空字典。未选定的池写「自选未选定」并给一条
        可照抄的指令。
    """
    if rt.store is None or rt.roster is None:
        return {}
    mapping: dict[str, str] = {}
    for pool in _choice_live(rt, now):
        picked = rt.store.choice_of(uid, platform, pool.pool_id)
        mapping[pool.pool_id] = (
            "自选未选定（/抽卡 方舟 自选 选人）"
            if picked is None
            else "自选 " + choice_line(picked[0], picked[1], rt.roster.name_of)
        )
    return mapping


async def cmd_inventory(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """看自己已获得的干员与潜能。用法：`/仓库 [档位 | 页码]`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 可选的档位与页码。

    Returns:
        异步生成器，产出一条消息。带页码时只回一页、不开会话；不带时开会话，供后续裸消息翻页。
    """
    notice = rt._register(event)
    if rt.store is None or rt.roster is None:
        yield event.plain_result(rt._not_ready_text())
        return

    key = rt.shell._identity(event)
    parsed = warehouse_flow.parse_args(_words(event, args), _WAREHOUSE_SPEC)
    if parsed.problem:
        yield event.plain_result(parsed.problem + notice)
        return

    text = _warehouse_text(rt, key, parsed.tab, parsed.page)
    if parsed.one_shot:
        yield event.plain_result(text + notice)
        return
    note = warehouse_flow.open_session(
        rt.shell, key, _WAREHOUSE_SPEC, parsed.tab, parsed.page
    )
    yield event.plain_result(text + note + notice)


def _warehouse_text(rt, key, tab: str, page: int) -> str:
    """取一页仓库并排版。

    Args:
        rt: 方舟运行时。
        key: `(uid, platform)` 二元组。
        tab: 档位键，`0` 表示全部。
        page: 页码，从 1 开始。

    Returns:
        整页文本；页码越界时在页尾说明已回到第 1 页。

    取数、排序与版式是方舟的，读哪本账与分页是 `app/warehouse.py` 的通用流程。
    """
    settings = settings_module.Settings.of(rt.shell)
    view = warehouse_flow.select_view(
        store=rt.store, shell=rt.shell, key=key, game_id=rt.game_id, settings=settings
    )
    entries = warehouse_module.build(
        view.store.inventory_of(view.uid, view.platform), rt.roster.get
    )
    stats = warehouse_module.star_counts(entries)
    chosen = warehouse_module.filter_entries(entries, tab)
    sliced = warehouse_flow.slice_page(chosen, page, settings.warehouse_page_size)
    note = (
        f"没有第 {page} 页（共 {sliced.total_pages} 页），已回到第 1 页。"
        if sliced.adjusted
        else ""
    )
    head = saves.warehouse_head(view.scope)
    text = render_warehouse(_page_obj(sliced), tab=tab, stats=stats, adjusted_note=note)
    return head + "\n" + text if head else text


def _page_obj(sliced):
    """通用分页结果转成方舟版式认的 `Page`。

    Args:
        sliced: `app/warehouse.py` 的分页结果。

    Returns:
        `Page`。版式的入参与它的用例都按 `Page` 的字段写，所以这里只做一次转接，不把版式改成
        认通用结构。
    """
    return warehouse_module.Page(
        entries=sliced.rows,
        number=sliced.number,
        total_pages=sliced.total_pages,
        total=sliced.total,
        requested=sliced.requested,
        adjusted=sliced.adjusted,
    )


async def on_warehouse_free_text(rt, event, current):
    """仓库会话里的裸消息：档位号、翻页词、退出。

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        current: 会话表里取出的那一项。

    Returns:
        异步生成器，产出要发回的消息片段。

    认不出的消息放行给 LLM，不由本会话消费。
    """
    key = rt.shell._identity(event)
    async for chunk in warehouse_flow.handle_free_text(
        event,
        current,
        shell=rt.shell,
        key=key,
        spec=_WAREHOUSE_SPEC,
        render=lambda tab, page: _warehouse_text(rt, key, tab, page),
    ):
        yield chunk


async def cmd_sign_in(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """每日签到领抽数。用法：`/抽卡签到`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 未使用。

    Returns:
        异步生成器，产出一条消息。隔离档独立抽数时，历史档也一起签一次。
    """
    if rt.store is None:
        yield event.plain_result("数据尚未就绪，请稍后再试。")
        return
    uid, platform = rt.shell._identity(event)
    register = economy.ensure_user(
        rt.store, uid, platform, bonus=rt.newbie_bonus
    )
    today = economy.local_day()
    result = economy.sign_in(
        rt.store,
        uid,
        platform,
        today=today,
        reward=rt.signin_reward,
    )
    # 隔离档 + 独立抽数时，历史档也是自己的一本账，跟着签一次。
    shadow_result = saves.shadow_signin(
        settings_module.Settings.of(rt.shell),
        rt.store,
        uid,
        platform,
        today=today,
        reward=rt.signin_reward,
    )
    text = render_signin(result) + saves.shadow_signin_note(shadow_result)
    if register.created:
        text += "\n" + render_newbie_notice(register.bonus)
    yield event.plain_result(text)


async def cmd_adjust_tickets(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """管理员给成员加减抽数。用法：`/抽数修改 <整数，可为负> [@成员] [历史]`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 变动值、可选的 @成员，以及尾词 `历史`。

    Returns:
        异步生成器，产出一条消息。

    尾词 `历史` 指历史档，只在隔离档里存在；写错了当普通词报用法。变动值超过上限时要求分
    几次发。
    """
    if rt.store is None:
        yield event.plain_result("数据尚未就绪，请稍后再试。")
        return
    if not event.is_admin():
        yield event.plain_result("这条只能管理员用。")
        return

    words = _words(event, args)
    # 尾词 `历史` 指历史档：只在隔离档里存在，写错了就当普通词报用法。
    shadow = HISTORY_WORD in words
    if shadow:
        words = [word for word in words if word != HISTORY_WORD]
    if not words:
        yield event.plain_result("用法：/抽数修改 <整数，可为负> [@成员] [历史]")
        return
    try:
        delta = int(words[0])
    except ValueError:
        yield event.plain_result(
            f"「{words[0]}」不是整数。用法：/抽数修改 <整数，可为负> [@成员] [历史]"
        )
        return
    max_adjust = settings_module.Settings.of(rt.shell).max_adjust
    if abs(delta) > max_adjust:
        yield event.plain_result(
            f"单次改动不能超过 {max_adjust}，请分几次发。"
        )
        return

    self_uid, platform = rt.shell._identity(event)
    who = _target_of(event) or self_uid
    target_uid = saves.shadow_uid(who) if shadow else who
    result = economy.adjust(
        rt.store,
        target_uid,
        platform,
        delta,
        bonus=rt.newbie_bonus,
        max_adjust=max_adjust,
    )
    label = "你" if who == self_uid else f"成员 {who}"
    if shadow:
        label += "（历史档）"
    yield event.plain_result(render_adjust(result, label, delta))


def _target_of(event: AstrMessageEvent) -> str | None:
    """取被 @ 的成员 id。

    Args:
        event: AstrBot 消息事件。

    Returns:
        成员 id；没 @ 或只 @全体时返回 None，表示作用于自己。
    """
    for component in event.get_messages():
        if isinstance(component, At) and str(component.qq) != "all":
            return str(component.qq)
    return None


async def pull(rt, event: AstrMessageEvent, times: int, args: Sequence[str] | None = None):
    """单抽与十连共用的抽卡流程。

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        times: 每批抽数，1 或 10。
        args: 剥掉游戏词之后的词列表。

    Returns:
        异步生成器，产出要发回的消息片段。

    顺序由 `app/pull.py` 排，这里提供方舟的规则与文案。
    """
    async for chunk in pull_flow.run(_ArkPull(rt, event, times, args), event):
        yield chunk


class _ArkPull:
    """方舟在一次抽卡里要提供的四件事：定池、自选门、抽与入账、文案与出图。

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        times: 每批抽数。
        args: 剥掉游戏词之后的词列表。

    `app/pull.py` 只按顺序调这四个方法，不含方舟的任何规则。先入账再出图的分界在 `draw` 与
    `reply` 之间：前者提交事务，后者才出图。
    """

    def __init__(self, rt, event: AstrMessageEvent, times: int, args):
        """记下运行时、事件与批内抽数。

        Args:
            rt: 方舟运行时。
            event: AstrBot 消息事件。
            times: 每批抽数。
            args: 剥掉游戏词之后的词列表，可为 None。
        """
        self.rt = rt
        self.shell = rt.shell
        self.store = rt.store
        self.game_id = rt.game_id
        self.newbie_bonus = getattr(rt, "newbie_bonus", 0)
        self.times = times
        self.args = args
        self.settings = None
        self.choice_pool = None
        self.picked = None
        self._sandbox_rt = None

    def prepare(self, event: AstrMessageEvent) -> pull_flow.Prepared:
        """定池：拆次数、认历史池或现行池、给出这次抽几批。

        Args:
            event: AstrBot 消息事件。

        Returns:
            `Prepared`。定不到池时只带 `problem`，由通用流程原样回给玩家。

        被拆词吃掉的数字可能是池名的一部分（`甄选 12` 实为「中坚甄选12」），所以定不到池时会
        把那个数字拼回去再试一次；拼回去能认出来，就把越界提示一并撤销。
        """
        rt = self.rt
        notice = rt._register(event)
        if rt.store is None or rt.snapshot is None or rt.roster is None:
            return pull_flow.Prepared(problem=rt._not_ready_text())

        now = pool_module.timestamp_of()
        words = _words(event, self.args)
        uid, platform = rt.shell._identity(event)
        settings = settings_module.Settings.of(rt.shell)
        verb = "单抽" if self.times == 1 else "十连"
        split = batch_module.split_count(
            words,
            enabled=settings.multi_enabled,
            max_count=settings.multi_max,
            base=self.times,
            verb=verb,
            game_word=rt.prefix,
        )
        if split.error:
            return pull_flow.Prepared(problem=split.error)

        def resolve(candidate: Sequence[str]):
            """把词解析成历史池或现行池。

            Args:
                candidate: 词列表。

            Returns:
                `(index, entry, pool, problem)`。历史池认出来时 `index` 与 `entry` 有值；现行池只有
                `pool`；都不成立时 `problem` 给文案。

            `历史` 必须紧跟在游戏词之后，写在别处仍然只是个普通词。
            """
            if candidate and str(candidate[0]) == HISTORY_WORD:
                # `历史` 必须紧跟在游戏词之后：写在别处仍然只是个普通词。
                if not settings.history_enabled:
                    return None, None, None, history_view.render_disabled()
                built = history_module.build(rt.snapshot, rt.banners, now, settings)
                found, problem = _history_target(built, candidate[1:], rt.prefix)
                return built, found, (found.pool if found else None), problem
            choice = pool_module.choose_pool(rt.snapshot, now, list(candidate))
            if choice.pool is not None:
                return None, None, choice.pool, ""
            return (
                None,
                None,
                None,
                render_pool_problem(choice.reason, choice.query, choice.candidates, now),
            )

        index, entry, pool, problem = resolve(split.words)
        count = split.count
        range_error = split.range_error
        if pool is None and split.token:
            # 「抽历史池的写法」第 4 步：被吃掉的数字可能是池名的一部分（`甄选 12` → `中坚甄选12`）。
            retry_index, retry_entry, retry_pool, _ = resolve(
                list(split.words) + [split.token]
            )
            if retry_pool is not None:
                index, entry, pool, count = retry_index, retry_entry, retry_pool, 1
                problem = ""
                # 这个数字是池名的一部分，不是次数——越界提示必须一起撤销。
                range_error = ""
        if pool is None:
            return pull_flow.Prepared(problem=range_error or problem)
        if range_error:
            # 池子认出来了、数字确实只能是次数，才报越界——顺序反过来会把 `甄选 12` 挡死。
            return pull_flow.Prepared(problem=range_error)

        self.settings = settings
        return pull_flow.Prepared(
            uid=uid,
            platform=platform,
            settings=settings,
            now=now,
            notice=notice,
            verb=verb,
            times=self.times,
            count=count,
            pool=pool,
            entry=entry,
        )

    def _pull_rt(self, prepared: pull_flow.Prepared, plan) -> object:
        """挑这次抽卡写哪份存档。

        Args:
            prepared: 定池结果。
            plan: 抽卡计划。

        Returns:
            沙盒时返回一份空库的运行时，否则返回 `self.rt`。

        沙盒也走完整的入账流程，水位与仓库写临时档，主档不动。
        """
        if not plan.sandbox:
            return self.rt
        if self._sandbox_rt is None:
            self._sandbox_rt = sandbox.rt_for(
                self.rt,
                (prepared.uid, prepared.platform),
                factory=sandbox.fresh_factory(type(self.rt.store)),
            )
        return self._sandbox_rt

    def before_draw(self, prepared, plan) -> str | None:
        """自选池的门：没选定就不许抽。

        Args:
            prepared: 定池结果。
            plan: 抽卡计划。

        Returns:
            拦截文案；可以抽时返回 None。

        这个判断在用户锁之外：只读一行，不必串行。
        """
        self.choice_pool = ark_service.choice_pool(self.rt, prepared.pool)
        if self.choice_pool is None:
            return None
        picked = self._pull_rt(prepared, plan).store.choice_of(
            prepared.uid, prepared.platform, prepared.pool.pool_id
        )
        if picked is None:
            return render_choice_required(prepared.pool.display_name, self.choice_pool)
        self.picked = picked
        return None

    def draw(self, prepared, plan):
        """锁内：清理过期数据、算一批、在一个事务里入账。

        Args:
            prepared: 定池结果。
            plan: 抽卡计划。

        Returns:
            `batch_module.run_batches` 的汇总结果。

        沙盒连清理都不做：它承诺不落库，删几行过期水位也是落库。历史池每期各算一组水位，现行池
        按池型分组。历史池按开池时刻裁候选，当期池传 0、整份名册照旧。
        """
        rt = self.rt
        if not plan.sandbox:
            # 沙盒连清理都不做：它承诺「不落库」，顺手删几行过期水位也是落库。
            ark_maintenance.purge_expired_pity(
                rt.store,
                uid=prepared.uid,
                platform=prepared.platform,
                groups=rt.pity_groups,
                snapshot=rt.snapshot,
                now=prepared.now,
            )
            ark_maintenance.purge_finished_limited(
                rt.store,
                uid=prepared.uid,
                platform=prepared.platform,
                snapshot=rt.snapshot,
                now=prepared.now,
                sessions=_sessions(rt),
                keep=_history_keep(rt, self.settings, prepared.now),
            )
        # 历史池每期各算一组水位；现行池仍按池型分组。
        group_key = (
            pity_module.history_group_key(prepared.pool.pool_id)
            if prepared.history
            else rt.pity_groups.group_key_of(prepared.pool)
        )
        pull_rt = self._pull_rt(prepared, plan)
        return batch_module.run_batches(
            prepared.count,
            lambda: ark_service.draw_and_commit(
                pull_rt,
                plan.store_uid,
                prepared.platform,
                prepared.pool,
                prepared.times,
                group_key,
                picked=self.picked,
                free=plan.free,
                ticket_uid=plan.ticket_uid,
                # 「历史池的可出干员」：历史池按开池时刻裁候选；当期池传 0，整份名册照旧。
                as_of=prepared.pool.open_time if prepared.history else 0,
            ),
        )

    async def reply(self, prepared, plan, result, auto_exited: bool) -> pull_flow.Reply:
        """入账之后：拼文案、出图。

        Args:
            prepared: 定池结果。
            plan: 抽卡计划。
            result: 本轮的入账汇总。
            auto_exited: 沙盒是否因到期自动退出。

        Returns:
            `Reply`，含文字与可选的图片路径。

        先入账再出图：出图失败只让图消失，抽数与水位不回滚，此时把完整文字发出去。一次多抽只发
        一条摘要，不逐条列；玩家想知道的是「出了谁、在第几抽、还剩多少」。
        """
        rt = self.rt
        outcomes = result.outcomes
        outcome = outcomes[-1]
        contracts, expiry = ark_service.contract_display(
            getattr(rt, "reward_rules", None),
            prepared.pool,
            outcome.contracts,
            prepared.now,
            warn_seconds=prepared.settings.contract_warn_hours * 3600,
        )
        choice_note = (
            f"本池自选：{choice_line(self.picked[0], self.picked[1], rt.roster.name_of)}"
            if self.picked is not None
            else ""
        )
        display = (
            prepared.entry.name
            if prepared.entry is not None
            else prepared.pool.display_name
        )
        up_missing = (
            rt.banners.get(prepared.pool.pool_id) is None and self.choice_pool is None
        )
        head = history_view.render_sandbox_head() + "\n" if plan.no_write else ""
        tail = "\n" + saves.sandbox_auto_exit_note(auto_exited) if auto_exited else ""

        if prepared.count > 1:
            # 一次多抽：只发一条摘要。逐条列 30 抽会刷屏，而且玩家真正想看的
            # 是「出了谁、在第几抽、还剩多少」，不是 30 行星级。
            drafts = [draft for item in outcomes for draft in item.batch.drafts]
            gifts = next((item.batch.gift for item in outcomes if item.batch.gift), None)
            extra = [
                choice_note,
                render_select_note(drafts),
                render_guarantee_note(drafts),
                render_gift_note(gifts),
                render_contract_line(contracts, expiry) if contracts is not None else "",
                "（UP 名单未获取，本批按同星级均分概率）" if up_missing else "",
            ]
            summary = batch_module.render_summary(
                head=batch_module.title(
                    prepared.verb, prepared.count, history=prepared.history, sandbox=plan.no_write
                ),
                total=prepared.total,
                tickets=outcome.commit.tickets,
                items=[(draft.star, draft.name) for draft in drafts],
                top_star=6,
                water_line=(
                    f"水位 6★ {outcome.batch.six_counter}/{ark_engine.HARD_PITY}"
                ),
                extra=extra,
                secondary_limit=self.settings.multi_summary_limit,
            ) + tail
            if not self.settings.multi_text:
                paths = []
                try:
                    for item in outcomes:
                        paths.append(
                            await render_glue.render_result_image(
                                rt, item.batch.drafts, single=prepared.times == 1
                            )
                        )
                except Exception as exc:  # noqa: BLE001 —— 出图坏了不许影响已入账的结果
                    logger.warning(
                        f"[astrbot_plugin_game_gacha] 方舟多抽出图失败，降级为文字：{exc}"
                    )
                    paths = []
                if paths and all(path is not None for path in paths):
                    return pull_flow.Reply(
                        summary + prepared.notice, tuple(str(path) for path in paths)
                    )
            return pull_flow.Reply(summary + prepared.notice)

        text = head + render_pulls(
            display,
            outcome.batch.drafts,
            outcome.commit.counts,
            cost=prepared.times,
            tickets=outcome.commit.tickets,
            six_counter=outcome.batch.six_counter,
            hard_pity=ark_engine.HARD_PITY,
            up_missing=up_missing,
            contracts=contracts,
            contract_expiry=expiry,
            gift=outcome.batch.gift,
            choice_note=choice_note,
        ) + tail
        # 事务已经提交：出图成功发图 + 一行水位，失败就把完整文字发出去。
        image_path = await render_glue.render_result_image(
            rt, outcome.batch.drafts, single=prepared.times == 1
        )
        if image_path is None:
            return pull_flow.Reply(text + prepared.notice)
        brief = head + render_pull_brief(
            display,
            cost=prepared.times,
            tickets=outcome.commit.tickets,
            six_counter=outcome.batch.six_counter,
            hard_pity=ark_engine.HARD_PITY,
            up_missing=up_missing,
            select_note=render_select_note(outcome.batch.drafts),
            guarantee_note=render_guarantee_note(outcome.batch.drafts),
            gift_note=render_gift_note(outcome.batch.gift),
            choice_note=choice_note,
            contract_line=(
                render_contract_line(contracts, expiry)
                if contracts is not None
                else ""
            ),
        ) + tail + prepared.notice
        return pull_flow.Reply(brief, (str(image_path),))


async def cmd_contract_exchange(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """用寻访数据契约换干员。用法：`/兑换 方舟 <75|200|300> [干员名]`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 档位与可选的干员名；开头写 `历史` 时再跟卡池全称、档期。

    Returns:
        异步生成器，产出一条消息。

    兑换前先把过期池结算掉：池结束后契约作废，留着行会让「有契约」的判断失真；正在开放的历史
    池必须豁免，否则刚攒的契约每次兑换前都被清一次。余额先于目标判断——契约不够时连「换谁」
    都没意义。兑换与抽卡共用同一把用户锁：两者都改这一个用户的存档，交错执行会让契约数对不上。
    """
    notice = rt._register(event)
    if rt.store is None or rt.snapshot is None or rt.roster is None:
        yield event.plain_result(rt._not_ready_text())
        return

    now = pool_module.timestamp_of()
    uid, platform = rt.shell._identity(event)
    words = _words(event, args)
    settings = settings_module.Settings.of(rt.shell)
    keep = _history_keep(rt, settings, now)

    history_entry = None
    if words and words[0] == HISTORY_WORD:
        # `/兑换 方舟 历史 <全称> [档期] [档位] [干员]`：档位夹在池名与干员之间，
        # 先摘掉它再把剩下的词交给历史解析器（全称里可能带数字，不能按末位猜）。
        if not settings.history_enabled:
            yield event.plain_result(history_view.render_disabled() + notice)
            return
        rest = [str(word) for word in words[1:]]
        tier_at = next(
            (i for i, word in enumerate(rest) if exchange_module.parse_tier(word) is not None),
            None,
        )
        tier = exchange_module.parse_tier(rest[tier_at]) if tier_at is not None else None
        name_words = (
            rest[:tier_at] + rest[tier_at + 1:] if tier_at is not None else rest
        )
        index = history_module.build(rt.snapshot, rt.banners, now, settings)
        history_entry, operator_query, problem = _history_exchange_target(
            index, name_words, rt.prefix
        )
        if problem:
            yield event.plain_result(problem + notice)
            return
    else:
        tier = exchange_module.parse_tier(words[0]) if words else None

    # 先把过期池结算掉：池结束后契约作废，留着行会让「有契约」的判断失真。
    # 正在开放的历史池必须豁免，否则刚攒的契约每次兑换前都被清一次。
    ark_maintenance.purge_finished_limited(
        rt.store,
        uid=uid,
        platform=platform,
        snapshot=rt.snapshot,
        now=now,
        sessions=_sessions(rt),
        keep=keep,
    )
    found = ark_service.exchange_pool(
        rt, uid, platform, now,
        pool=history_entry.pool if history_entry is not None else None,
    )
    if found is None:
        yield event.plain_result(render_exchange_closed() + notice)
        return
    pool, contracts = found

    if tier is None:
        yield event.plain_result(
            render_exchange_usage(
                contracts, history=history_entry.date if history_entry else ""
            )
            + notice
        )
        return
    # 余额先于目标判断：契约不够时连「换谁」都没意义，先报缺口省一轮对话。
    if contracts < tier:
        yield event.plain_result(render_exchange_insufficient(tier, contracts))
        return

    offer = ark_service.exchange_offer(rt, pool, tier, now)
    if not offer.ok:
        yield event.plain_result(render_exchange_unavailable(tier, offer.reason))
        return

    text = (
        operator_query
        if history_entry is not None
        else (" ".join(str(word) for word in words[1:]) if len(words) > 1 else "")
    )
    match = exchange_module.resolve(text, offer.candidates, rt.roster.name_of)
    if not match.ok:
        # 没对上人时列出全部候选；对上多个时只列那几个，让玩家补字有的放矢。
        options = match.options or offer.candidates
        yield event.plain_result(
            render_exchange_candidates(
                tier,
                [rt.roster.name_of(char_id) for char_id in options],
                label=offer.label,
                estimated=[
                    rt.roster.name_of(char_id) for char_id in offer.estimated
                ],
                query=text,
            )
        )
        return

    name = rt.roster.name_of(match.char_id)
    # 与抽卡共用一把锁：兑换与抽卡都会改这一个用户的存档，交错执行会让契约数对不上。
    async with rt.shell._lock_for(uid, platform):
        result = rt.store.exchange_contracts(
            uid,
            platform,
            pool_id=pool.pool_id,
            cost=tier,
            char_id=match.char_id,
            when=economy.now_iso(),
        )
    if not result.ok:
        if result.reason == "missing":
            yield event.plain_result(render_exchange_closed())
        else:
            yield event.plain_result(
                render_exchange_insufficient(tier, result.contracts)
            )
        return
    yield event.plain_result(
        render_exchange_ok(
            name, tier, result.contracts, result.count, offer.label,
            history=history_entry.date if history_entry else "",
        )
        + notice
    )

# ---- 自选池------------------------------------------


async def cmd_choice(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """自选本期出率提升的干员。用法：`/抽卡 方舟 自选 [类别] [池名] [序号或名字...]`

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        args: 可选的类别、池名与名单；也可只写「确认」或「取消」。

    Returns:
        异步生成器，产出一条消息。

    不带名单时列候选并开会话；带名单时只给预览，等玩家回「确认」才写库。已经锁定过就只说这件
    事，不再列候选，避免让人以为还能改。
    """
    notice = rt._register(event)
    if rt.store is None or rt.snapshot is None or rt.roster is None:
        yield event.plain_result(rt._not_ready_text())
        return

    now = pool_module.timestamp_of()
    key = rt.shell._identity(event)
    uid, platform = key
    words = _words(event, args)
    text = " ".join(words)

    if words and choice_module.is_cancel(text):
        session_mod.drop(rt.shell, key)
        yield event.plain_result("已取消本次自选，本池还没有锁定任何干员。" + notice)
        return
    if words and choice_module.is_confirm(text):
        yield event.plain_result(_choice_confirm(rt, key) + notice)
        return

    pool, rest, problem = _choice_target(rt, words, now)
    if pool is None:
        yield event.plain_result(problem + notice)
        return

    choice = ark_service.choice_pool(rt, pool)
    locked = rt.store.choice_of(uid, platform, pool.pool_id)
    if locked is not None:
        # 提交即锁定：已经选过就只说这件事，不再列候选，免得让人以为还能改。
        yield event.plain_result(
            render_choice_locked_already(
                choice, rt.roster.name_of, locked[0], locked[1]
            )
            + notice
        )
        return

    if not rest:
        note = _open_choice(rt, key, pool.pool_id, CHOICE_COLLECT)
        yield event.plain_result(
            render_choice_candidates(choice, rt.roster.name_of) + note + notice
        )
        return

    yield event.plain_result(
        _choice_submit(
            rt, key, pool, choice, choice_module.split_tokens(" ".join(rest))
        )
        + notice
    )


async def on_choice_free_text(rt, event: AstrMessageEvent, current):
    """接住自选会话里的裸消息（序号、名字、确认、取消）。

    Args:
        rt: 方舟运行时。
        event: AstrBot 消息事件。
        current: 会话表里取出的那一条，外壳已判过「本人的、未过期的」。

    Returns:
        异步生成器，产出要发回的消息片段。

    认不出的消息要放行：什么都不产、也不中止事件，群里的正常聊天不该因为某人挂着一个自选会话
    就被吃掉。仓库会话的裸消息也从这里转给仓库流程。
    """
    key = rt.shell._identity(event)
    text = (event.message_str or "").strip()
    if not text or text.startswith("/"):
        return
    if getattr(current, "kind", "") == warehouse_flow.KIND:
        async for chunk in on_warehouse_free_text(rt, event, current):
            yield chunk
        return
    if rt.store is None or rt.snapshot is None or rt.roster is None:
        return

    pool = rt.snapshot.by_id(current.pool_id)
    choice = ark_service.choice_pool(rt, pool) if pool is not None else None
    if choice is None:
        session_mod.drop(rt.shell, key)
        return

    if choice_module.is_cancel(text):
        session_mod.drop(rt.shell, key)
        _consume(event)
        yield event.plain_result("已取消本次自选。")
        return
    if choice_module.is_confirm(text):
        _consume(event)
        yield event.plain_result(_choice_confirm(rt, key))
        return
    if not choice_module.looks_like_picks(text, choice, rt.roster.name_of):
        # 不像选人：放行给 LLM。宁可少接一次，也不要把正常聊天吃掉。
        return
    _consume(event)
    yield event.plain_result(
        _choice_submit(rt, key, pool, choice, choice_module.split_tokens(text))
    )


def _choice_live(rt, now: int) -> list:
    """此刻在开、且属于自选池的那几个。

    Args:
        rt: 方舟运行时。
        now: 当前时刻（Unix 时间戳）。

    Returns:
        池列表；快照未装载时返回空列表。
    """
    snapshot = getattr(rt, "snapshot", None)
    if snapshot is None:
        return []
    return [
        pool
        for pool in snapshot.active(now)
        if ark_service.choice_pool(rt, pool) is not None
    ]


def _choice_hits(pool, prefix: str) -> bool:
    """池名是否命中用户写的片段。

    Args:
        pool: 池对象。
        prefix: 用户输入的池名片段。

    Returns:
        显示名或 PRTS 原名以它开头、或包含它时返回 True。口径与 `pools._prefix_matches` 一致。
    """
    names = [pool.display_name]
    raw = getattr(pool, "name", "")
    if raw and raw != pool.display_name:
        names.append(raw)
    return any(name.startswith(prefix) or prefix in name for name in names)


def _choice_ambiguous(rt, pools) -> str:
    """同时开着多个自选池时，给可照抄的写法。

    Args:
        rt: 方舟运行时。
        pools: 候选池。

    Returns:
        说明文本。示例只用类别词（两个字），不要求玩家背池名里的数字。池子没有可用类别词时退回
        池名，但仍给一条现成写法。
    """
    now = pool_module.timestamp_of()
    names = "、".join(f"{pool.display_name}（{pool.remaining_text(now)}）" for pool in pools)
    lines = [f"当前开着 {len(pools)} 个自选池：{names}。", "写类别就行："]

    def example(pool, scope: str) -> str:
        """拼一条针对某个池的示例指令。

        Args:
            pool: 池对象。
            scope: 写进指令的限定词，类别词或池名。

        Returns:
            一行可照抄的指令。
        """
        choice = ark_service.choice_pool(rt, pool)
        if choice is None:
            return f"  /抽卡 方舟 自选 {scope}"
        return "  " + _choice_example(choice, scope)

    for pool in pools:
        category = getattr(pool, "category", "")
        if not category or category == pool_module.OTHER_CATEGORY:
            continue
        lines.append(example(pool, category))
    if len(lines) == 2:
        # 池子没有可用类别词（配置里没登记）：退回池名，但仍给一条现成写法。
        lines.append(example(pools[0], pools[0].display_name))
    return "\n".join(lines)


def _choice_target(rt, tokens: Sequence[str], now: int):
    """从参数里剥出目标池与剩下的名字、序号。

    Args:
        rt: 方舟运行时。
        tokens: 剥掉指令词之后的词列表。
        now: 当前时刻（Unix 时间戳）。

    Returns:
        `(pool, rest, 错误文案)`。

    剥离从长到短试前缀：`自选 中坚甄选15 3 7 13 14 15` 里只有把「中坚甄选15」整段当前缀才唯一
    命中，短一截就变成名字了。一上来就是序号时不猜池名——池名里含数字，逐个缩前缀总有一次会
    误命中。
    """
    live = _choice_live(rt, now)
    if not live:
        return None, (), render_choice_usage()
    if len(live) == 1:
        pool = live[0]
        rest = list(tokens)
        # 只有一个池时也允许写池名：玩家不会因为我们「知道只有一个」就不写。
        # 纯数字不能当池名试——「中坚甄选15」含数字，会把「1」这个序号吞掉。
        if rest and not rest[0].isdigit() and _choice_hits(rt, pool, rest[0]):
            rest = rest[1:]
        return pool, tuple(rest), ""

    words = list(tokens)
    category = (
        words[0] if words and words[0] in pool_module.CATEGORY_ORDER else ""
    )
    rest = words[1:] if category else words
    scoped = [pool for pool in live if not category or pool.category == category]
    if not scoped:
        return None, (), _choice_ambiguous(rt, live)
    if not rest:
        return None, (), _choice_ambiguous(rt, scoped)
    if rest[0].isdigit():
        # 一上来就是序号，说明没写池名。别去猜「13789」是哪个池的名字——
        # 「中坚甄选15」里含数字，逐个缩前缀总有一次会误命中。
        return None, (), _choice_ambiguous(rt, scoped)
    for size in range(len(rest), 0, -1):
        prefix = "".join(rest[:size])
        hits = [pool for pool in scoped if _choice_hits(rt, pool, prefix)]
        if len(hits) == 1:
            return hits[0], tuple(rest[size:]), ""
        if len(hits) > 1:
            return None, (), _choice_ambiguous(rt, hits)
    return None, (), _choice_ambiguous(rt, scoped)


def _consume(event: AstrMessageEvent) -> None:
    """把消息从 LLM 那里截下来，会话吃掉的裸消息不该再让模型回一遍。

    Args:
        event: AstrBot 消息事件。
    """
    event.stop_event()
    event.should_call_llm(False)


def _choice_example(choice, scope: str = "") -> str:
    """给一条一定合法的示例指令。

    Args:
        choice: 自选池对象，带 `rule` 与 `six_range`。
        scope: 池的限定词，类别词或池名。

    Returns:
        一行可照抄的指令，6★ 段给 `rule.six` 个序号、5★ 段给 `rule.five` 个。

    不用「3 7 13 14 15」这种实数：池子不同名额不同，照抄会撞越界。
    """
    six = list(range(1, choice.rule.six + 1))
    base = len(choice.six_range)
    five = [base + offset for offset in range(1, choice.rule.five + 1)]
    head = "/抽卡 方舟 自选" + (f" {scope}" if scope else "")
    return head + " " + " ".join(str(index) for index in (*six, *five))


def _choice_submit(rt, key: tuple[str, str], pool, choice, tokens: Sequence[str]) -> str:
    """解析名单并给预览。这里不写库——要等玩家回「确认」。

    Args:
        rt: 方舟运行时。
        key: `(uid, platform)` 二元组。
        pool: 池对象。
        choice: 自选池对象。
        tokens: 名单词。

    Returns:
        预览文本；解析失败时给三句式说明（错在哪、你给了什么、一条可照抄的写法）。
    """
    picked = choice_module.parse(tokens, choice, rt.roster.name_of)
    if picked.options:
        return render_choice_problem(
            "这几个名字能对上好几个人",
            picked.options,
            example=_choice_example(choice),
        )
    if not picked.ok:
        return render_choice_problem(
            picked.problem,
            given=picked.given,
            gap=picked.gap,
            example=_choice_example(choice),
        )
    _open_choice(rt, key, pool.pool_id, CHOICE_CONFIRM, picked.six, picked.five)
    return render_choice_preview(
        choice, picked.six, picked.five, rt.roster.name_of
    )


def _choice_confirm(rt, key: tuple[str, str]) -> str:
    """「确认」这一步：把预览里的名单落库。

    Args:
        rt: 方舟运行时。
        key: `(uid, platform)` 二元组。

    Returns:
        锁定结果文案；没有待确认的会话时说明该先做什么。
    """
    session = session_mod.get(rt.shell, key) if getattr(rt, "shell", None) else None
    if session is None or session.owner != ARK_OWNER:
        return "没有待确认的自选——先 /抽卡 方舟 自选 看候选并选人。"
    if session.stage != CHOICE_CONFIRM:
        return "还没收到名单——先回复序号或名字，例如「3 7 13 14 15」。"
    return _choice_lock(rt, key, session)


def _choice_lock(rt, key: tuple[str, str], session) -> str:
    """把会话里的名单写进存档。

    Args:
        rt: 方舟运行时。
        key: `(uid, platform)` 二元组。
        session: 当前会话，带 `pool_id` 与 `payload`。

    Returns:
        锁定文案。池已结束时会话作废；并发下别人先写进去了，就按库里的那份回，不谎报自己写成功。
    """
    uid, platform = key
    six = tuple(session.payload.get("six") or ())
    five = tuple(session.payload.get("five") or ())
    pool = rt.snapshot.by_id(session.pool_id) if rt.snapshot else None
    choice = ark_service.choice_pool(rt, pool) if pool is not None else None
    now = pool_module.timestamp_of()
    if choice is None or not pool.is_active(now):
        session_mod.drop(rt.shell, key)
        return "这个池已经结束了，自选作废。"
    wrote = rt.store.lock_choice(
        uid,
        platform,
        pool_id=session.pool_id,
        six=six,
        five=five,
        when=economy.now_iso(),
    )
    session_mod.drop(rt.shell, key)
    if not wrote:
        # 并发下别人先写进去了：按库里的那份回，不谎报我们写成功了。
        existing = rt.store.choice_of(uid, platform, session.pool_id) or (
            (),
            (),
        )
        return render_choice_locked_already(
            choice, rt.roster.name_of, existing[0], existing[1]
        )
    return render_choice_locked(choice, six, five, rt.roster.name_of)
