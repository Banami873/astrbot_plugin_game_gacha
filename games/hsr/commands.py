"""星铁的指令体：解析参数、拼回复。

`main.py` 只保留指令名与转调——AstrBot 用 `handler.__module__` 找插件，定义在子模块里
的 `@filter.command` 会被静默跳过（见 AGENTS.md「运行」一节），所以带装饰器的方法必须
留在入口文件。这里收的是方法体：它们拿星铁的运行时 `rt`（`HsrRuntime`）与事件对象，
产出 `event.plain_result(...)`，由外壳 yield 出去。

与方舟的指令体同形：第一个参数都是运行时，跨游戏的东西走 `rt.shell`（身份、每用户锁）。
**不用** `rt.shell._register()`——那个写的是方舟的 `ark.db`，星铁的抽数与仓库在自己的
`hsr.db` 里，混用就会串账。星铁的建档是 `rt.register(event)`。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

import re
from typing import Sequence

from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import At

from ...app import warehouse as warehouse_flow
from ...core import economy
from ...core import history_view
from ...core import sandbox
from ...core import saves
from ...core import session as session_mod
from ...core import settings as settings_module
from . import history as history_module
from . import views
from .roster import LightCone

# `/抽数修改 … 历史` 的尾词。与 `service.pull` 认的是同一个词。
HISTORY_WORD = history_view.HISTORY_WORD


def _words(event: AstrMessageEvent, args: Sequence[str] | None) -> list[str]:
    """取指令名之后的词。

    `run` 转发时给的是已剥掉游戏词的 `args`；否则从消息里切，去掉指令名本身。
    """
    if args is not None:
        return [str(word) for word in args]
    return event.message_str.strip().split()[1:]


async def pull(rt, event: AstrMessageEvent, times: int, args: Sequence[str] | None = None):
    """单抽与十连共用。整个流程在 `HsrRuntime.pull` 里，这里只转调。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        times: 这一抽几抽（单抽 1、十连 10）。
        args: 剥掉游戏词之后的词列表，可为 None。

    Yields:
        要发出去的内容。
    """
    async for chunk in rt.pull(rt.shell, event, times, args):
        yield chunk


async def cmd_pool(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """看正在开的跃迁。用法：`/卡池查询 星铁`。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 词列表，当前不解释。

    Yields:
        池列表；数据未就绪或一张池都没开时是一句说明。
    """
    if not rt.ready:
        yield event.plain_result(views.render_not_ready(rt.error))
        return

    notice = rt.register(event)
    now = rt.clock()
    active = rt.active_pools(now)
    if not active:
        yield event.plain_result(views.render_no_pool(now) + notice)
        return
    yield event.plain_result(views.render_pool(active, now) + notice)


async def cmd_history(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """看开放的星铁历史跃迁。用法：`/历史卡池 星铁 [年份] [角色|光锥]`。

    查看是目录：总开关关着也要列得出跃迁名，管理员才知道该把什么写进配置。抽卡权限
    另走 `history.resolve()`，这里不授予任何东西。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 年份与类别。

    Yields:
        年份页或类别页文本。
    """
    if not rt.ready:
        yield event.plain_result(views.render_not_ready(rt.error))
        return

    # 查看是目录：开关关着也要列得出跃迁名，管理员才知道该把什么写进配置。
    # 抽卡权限另走 history.resolve()，这里不授予任何东西。
    settings = settings_module.Settings.of(rt.shell)
    enabled = settings.history_enabled

    notice = rt.register(event)
    key = rt.shell._identity(event)
    words = _words(event, args)

    index = history_module.build(rt.pools, rt.clock(), settings, rt.game_id)
    year, category, problem = history_view.parse_args(
        words,
        index,
        aliases=history_module.CATEGORY_ALIASES,
        browse=True,
        usage="/历史卡池 星铁 [年份] [角色|光锥]",
        empty_hint=(
            "现在没有符合范围的历史跃迁。\n"
            "（范围：首次角色 / 首次光锥；复刻与常驻不开放）"
        ),
    )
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
            index,
            year,
            game_word=rt.prefix,
            order=history_module.CATEGORY_ORDER,
            sandbox=in_sandbox,
            browse=True, enabled=enabled,
            preview_limit=settings.preview_limit,
        )
    yield event.plain_result(text + notice)


async def cmd_sign_in(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """每日签到领抽数。用法：`/签到 星铁`。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 词列表，当前不解释。

    Yields:
        签到结果；隔离档且抽数独立时，历史档的签到结果附在后面。
    """
    if rt.store is None:
        yield event.plain_result(views.render_not_ready(rt.error))
        return

    notice = rt.register(event)
    uid, platform = rt.shell._identity(event)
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
    yield event.plain_result(
        views.render_signin(result) + saves.shadow_signin_note(shadow_result) + notice
    )


async def cmd_adjust_tickets(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """管理员给成员加减抽数。用法：`/抽数修改 星铁 <整数，可为负> [@成员] [历史]`。

    尾词「历史」指历史档：它只在隔离档里存在。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 改动量与可选尾词。

    Yields:
        改动结果；非管理员、参数不是整数、超出单次上限时各回一句。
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
        yield event.plain_result("用法：/抽数修改 星铁 <整数，可为负> [@成员] [历史]")
        return
    try:
        delta = int(words[0])
    except ValueError:
        yield event.plain_result(
            f"「{words[0]}」不是整数。用法：/抽数修改 星铁 <整数，可为负> [@成员] [历史]"
        )
        return
    max_adjust = settings_module.Settings.of(rt.shell).max_adjust
    if abs(delta) > max_adjust:
        yield event.plain_result(f"单次改动不能超过 {max_adjust}，请分几次发。")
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
    yield event.plain_result(views.render_adjust(result, label, delta))


async def cmd_help(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """看星铁的指令与规则。用法：`/抽卡帮助 星铁`。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 词列表，当前不解释。

    Yields:
        帮助文本。
    """
    text = rt.help_text() + rt.register(event)
    yield event.plain_result(text)


async def cmd_exchange(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """星芒与余烬兑换。用法：`/兑换 星铁 [星芒|余烬|光锥 名字]`。

    不带参数时列余额与可换的光锥；`光锥` 后接名字换一张常驻 5★ 光锥。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 兑换方式或光锥名。

    Yields:
        兑换结果或余额页。
    """
    if rt.store is None or rt.roster is None:
        yield event.plain_result(views.render_not_ready(rt.error))
        return
    notice = rt.register(event)
    uid, platform = rt.shell._identity(event)
    month = economy.local_day()[:7]
    args = _words(event, args)
    stardust, embers, ember_month, used, cone_month = rt.store.currency(uid, platform)

    if not args:
        cones = [(cid, rt.roster.name_of(cid)) for cid in (rt.rules.standard_cone5 if rt.rules else ())]
        yield event.plain_result(views.render_exchange(
            stardust, embers,
            ember_used=used if ember_month == month else 0,
            cone_month=month if cone_month == month else "",
            candidates=[name for _, name in cones],
        ) + notice)
        return

    method = args[0]
    if method in ("星芒", "stardust"):
        ok = rt.store.exchange_tickets(uid, platform, "stardust", month)
    elif method in ("余烬", "embers"):
        ok = rt.store.exchange_tickets(uid, platform, "embers", month)
    elif method == "光锥" and len(args) > 1:
        cones = [(cid, rt.roster.name_of(cid)) for cid in (rt.rules.standard_cone5 if rt.rules else ())]
        ids = _resolve_ids(args[1:], cones)
        if not ids:
            yield event.plain_result(views.render_exchange_bad("cone") + notice)
            return
        ok = rt.store.exchange_cone(uid, platform, ids[0], month, economy.now_iso())
        if ok:
            yield event.plain_result(views.render_exchange_cone(rt.roster.name_of(ids[0])) + notice)
            return
        remaining = rt.store.currency(uid, platform)
        yield event.plain_result(views.render_exchange(
            remaining[0], remaining[1],
            ember_used=remaining[3], cone_month=remaining[4] or "",
            candidates=[name for _, name in cones],
        ) + notice)
        return
    else:
        yield event.plain_result(views.render_exchange_bad("usage") + notice)
        return

    if ok:
        user = rt.store.get_user(uid, platform)
        tickets = int(user["tickets"]) if user else 0
        yield event.plain_result(views.render_exchange_tickets(method, tickets) + notice)
    else:
        yield event.plain_result(views.render_exchange_bad(method) + notice)


async def cmd_warehouse(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """星魂、叠影与货币余额。用法：`/仓库 星铁 [档位 | 页码]`。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 档位词或页码。

    Yields:
        仓库页；不带档位时开菜单会话，之后可回档位词翻页。
    """
    if rt.store is None or rt.roster is None:
        yield event.plain_result(views.render_not_ready(rt.error))
        return
    notice = rt.register(event)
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


def _warehouse_rows(rt, store, uid: str, platform: str):
    """全部持有物，排序规则：星级降序、次数降序、名字升序；同星级里角色在光锥前。"""
    rows = []
    for cid, count in store.inventory_of(uid, platform).items():
        if count <= 0:
            continue
        entry = rt.roster.get(cid)
        rows.append(
            (
                rt.roster.name_of(cid),
                isinstance(entry, LightCone),
                int(getattr(entry, "rarity", 0) or 0),
                int(count),
            )
        )
    rows.sort(key=lambda row: (-row[2], -row[3], row[0], row[1]))
    return rows


def _filter_rows(rows, tab: str):
    """按档位过滤持有物；档位不是字符或星级时返回全部。"""
    if tab == views.WAREHOUSE_CONES:
        return [row for row in rows if row[1]]
    if tab == views.WAREHOUSE_CHARS:
        return [row for row in rows if not row[1]]
    star = views.WAREHOUSE_TABS.get(tab)
    return [row for row in rows if row[2] == star] if star else list(rows)


def _warehouse_text(rt, key, tab: str, page: int) -> str:
    """取一页仓库并排版。

    取数、排序、版式是星铁的；读哪本账与分页走 `app/warehouse.py`。
    """
    settings = settings_module.Settings.of(rt.shell)
    view = warehouse_flow.select_view(
        store=rt.store, shell=rt.shell, key=key, game_id=rt.game_id, settings=settings
    )
    rows = _warehouse_rows(rt, view.store, view.uid, view.platform)
    stats: dict[int, int] = {}
    for _name, _cone, star, _count in rows:
        stats[star] = stats.get(star, 0) + 1
    chosen = _filter_rows(rows, tab)
    sliced = warehouse_flow.slice_page(chosen, page, settings.warehouse_page_size)
    stardust, embers, *_ = view.store.currency(view.uid, view.platform)
    head = saves.warehouse_head(view.scope)
    text = views.render_warehouse(
        list(sliced.rows),
        tab=tab,
        stats=stats,
        stardust=stardust,
        embers=embers,
        page=sliced.number,
        total_pages=sliced.total_pages,
    )
    return head + "\n" + text if head else text


async def on_warehouse_free_text(rt, event, current):
    """仓库会话里的裸消息：档位词、翻页词、退出，其余放行给 LLM。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        current: 这人当前的会话对象。

    Yields:
        翻页或换档后的页面文本。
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


def _norm_name(text: str) -> str:
    """比对用的名字归一化：去掉空格与分隔点。"""
    return str(text).replace(" ", "").replace("•", "").replace("·", "")


def _invite_candidates(rt) -> list[tuple[str, str]]:
    """星缘相邀的 13 位候选：`(id, 中文名)`。名册未就绪时返回空列表。"""
    if rt.roster is None:
        return []
    return [(cid, rt.roster.name_of(cid)) for cid in views.STAR_INVITE_POOL]


_SPLIT = re.compile(r"[\s,，、;；/|+]+")

# 常驻自选在共用会话表里的身份。`label` / `reopen` 是外壳拼「已取消 / 已超时」用的。
HSR_OWNER = "hsr"
CLAIM_KIND = "claim"
CLAIM_PICK = "pick"
CLAIM_LABEL = "星铁 常驻自选"
CLAIM_REOPEN = "/抽卡 星铁 常驻自选"

# 星缘相邀也占一条会话：列出 13 位编号时开，设好即关。
#
# 它一度是「无会话」的（解析失败直接重发指令），可版式里写着「回 7 个序号即可改名单」——
# 玩家照着回，裸消息却没人接，落进 LLM 变成闲聊。文案承诺了什么就得真能收。
STAR_INVITE_KIND = "star_invite"
STAR_INVITE_LABEL = "星铁 星缘相邀"
STAR_INVITE_REOPEN = "/抽卡 星铁 星缘相邀"

# 仓库会话。与方舟同名 `kind` 也没关系：会话表按 `owner` 分派，两个游戏各认各的。
WAREHOUSE_LABEL = "仓库"
WAREHOUSE_REOPEN = "/仓库 星铁"
# 从档位表推导：数字键是星级，类别档是文字词；不再写死数字集合，免得改表漏改这里。
_WAREHOUSE_TAB_KEYS = frozenset(
    {views.WAREHOUSE_ALL, views.WAREHOUSE_CHARS, views.WAREHOUSE_CONES}
    | set(views.WAREHOUSE_TABS)
)

# 仓库菜单的通用流程需要知道星铁这一套档位名与错误句示例。
_WAREHOUSE_SPEC = warehouse_flow.Spec(
    owner=HSR_OWNER,
    label=WAREHOUSE_LABEL,
    reopen=WAREHOUSE_REOPEN,
    default_tab=views.WAREHOUSE_DEFAULT_TAB,
    tab_of_word=views.warehouse_tab_of,
    tab_keys=_WAREHOUSE_TAB_KEYS,
    hint="可选：5星 / 4星 / 3星 / 角色 / 光锥 / 全部",
    example="/仓库 星铁 5星 2",
)


def _consume(event: AstrMessageEvent) -> None:
    """把这条消息从 LLM 那里截下来。"""
    event.stop_event()
    event.should_call_llm(False)


def _open_claim(rt, key: tuple[str, str], item_id: str) -> str:
    """开一条常驻自选会话，返回「已取消上一个」提示。

    `item_id` 为空表示刚看完菜单、还没选人，此时会话只等着收一个序号。
    """
    new = session_mod.Session(
        owner=HSR_OWNER,
        kind=CLAIM_KIND,
        label=CLAIM_LABEL,
        reopen=CLAIM_REOPEN,
        expires=session_mod.new_expiry(
            ttl=settings_module.Settings.of(rt.shell).session_ttl
        ),
        stage=CLAIM_PICK,
        payload={"item": item_id},
    )
    return session_mod.takeover_note(session_mod.open(rt.shell, key, new))


def _tokens(text: str) -> list[str]:
    """把一条消息切成 token。序号与名字共用分隔符，`·` 不算分隔（角色名里本来就有）。"""
    return [token for token in _SPLIT.split((text or "").strip()) if token]


def _resolve_ids(tokens: Sequence[str], allowed: Sequence[tuple[str, str]]):
    """序号或名字转成候选 id，返回 `(ids, error)`。

    序号从 1 起，与展示顺序一致；序号与名字可以混写。重复、越界、对不上都整单失败——不猜、
    不保留部分结果。
    """
    by_name: dict[str, str] = {}
    for cid, name in allowed:
        by_name[cid] = cid
        by_name[_norm_name(name)] = cid
    out: list[str] = []
    total = len(allowed)
    for token in tokens:
        if token.isdigit():
            number = int(token)
            if not 1 <= number <= total:
                return None, f"{number} 号不在 1–{total} 范围内"
            cid = allowed[number - 1][0]
        else:
            cid = by_name.get(token) or by_name.get(_norm_name(token))
            if cid is None:
                return None, f"「{token}」不在候选范围内"
        if cid in out:
            name = next(name for candidate, name in allowed if candidate == cid)
            return None, f"{name} 选了两次"
        out.append(cid)
    return out, ""


def _open_star_invite(rt, key) -> str:
    """开一条星缘相邀会话，返回「已取消上一个」提示。"""
    new = session_mod.Session(
        owner=HSR_OWNER,
        kind=STAR_INVITE_KIND,
        label=STAR_INVITE_LABEL,
        reopen=STAR_INVITE_REOPEN,
        expires=session_mod.new_expiry(
            ttl=settings_module.Settings.of(rt.shell).session_ttl
        ),
    )
    return session_mod.takeover_note(session_mod.open(rt.shell, key, new))


def _mentions_candidates(tokens: Sequence[str], allowed: Sequence[tuple[str, str]]) -> bool:
    """这条消息是不是在回菜单：认序号，也认名册里对得上的名字。

    认不出就放行给 LLM——群里永远有人在聊角色，不能因为开着菜单就把聊天吃掉。
    """
    names = {_norm_name(name) for _cid, name in allowed}
    return any(token.isdigit() or _norm_name(token) in names for token in tokens)


async def cmd_star_invite(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """设置或查看星缘相邀的 7 位角色。用法：`/抽卡 星铁 星缘相邀 [7 位序号或名字 | 重置]`。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 7 个序号或名字，或「重置」。

    Yields:
        菜单、设置结果或错误说明。不带参数时同时开会话，之后可回 7 个序号。
    """
    if rt.store is None or rt.roster is None:
        yield event.plain_result(views.render_not_ready(rt.error))
        return
    notice = rt.register(event)
    key = rt.shell._identity(event)
    uid, platform = key
    allowed = _invite_candidates(rt)
    args = _words(event, args)

    if not args:
        ids = rt.store.star_invite(uid, platform)
        default = not ids
        chosen = ids or (rt.rules.standard5 if rt.rules else ())
        names = [name for cid, name in allowed if cid in chosen]
        note = _open_star_invite(rt, key)
        yield event.plain_result(
            views.render_star_invite(allowed, names, default=default) + note + notice
        )
        return

    if args[0].strip() == "重置":
        rt.store.clear_star_invite(uid, platform)
        session_mod.drop(rt.shell, key)
        yield event.plain_result(views.render_star_invite_reset() + notice)
        return

    size = views.STAR_INVITE_SIZE
    ids, error = _resolve_ids(args, allowed)
    if error:
        yield event.plain_result(
            views.render_star_invite_bad(error, f"{len(args)} 位") + notice
        )
        return
    if len(ids) != size:
        gap = f"还差 {size - len(ids)} 位" if len(ids) < size else f"多了 {len(ids) - size} 位"
        yield event.plain_result(
            views.render_star_invite_bad(
                f"要从 {len(allowed)} 位里选 {size} 位", f"{len(ids)} 位", gap
            )
            + notice
        )
        return
    rt.store.set_star_invite(uid, platform, ids)
    # 设好就关：菜单的目的已经达成，再留着只会跟后面的裸消息抢话。
    session_mod.drop(rt.shell, key)
    names = [name for cid, name in allowed if cid in ids]
    yield event.plain_result(views.render_star_invite_set(names) + notice)


async def on_star_invite_free_text(rt, event, current):
    """星缘相邀会话里的裸消息：一条消息回 7 个序号，也可以写名字或混写。

    成功即关会话；少选、越界、重名都保留会话并说明错在哪，玩家改一个数字重发即可。
    「取消」「退出」直接关；认不准的纯文字放行给 LLM。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        current: 这人当前的会话对象。

    Yields:
        设置结果或错误说明。
    """
    text = (event.message_str or "").strip()
    if not text or text.startswith("/"):
        return
    key = rt.shell._identity(event)
    allowed = _invite_candidates(rt)
    if rt.store is None or not allowed:
        session_mod.drop(rt.shell, key)
        return
    if session_mod.is_cancel(text):
        session_mod.drop(rt.shell, key)
        _consume(event)
        yield event.plain_result("星缘相邀已关闭。")
        return
    if text in {"重置", "恢复默认"}:
        # 版式末尾写着「恢复默认：/抽卡 星铁 星缘相邀 重置」，顺手也认裸词。
        uid, platform = key
        rt.store.clear_star_invite(uid, platform)
        session_mod.drop(rt.shell, key)
        _consume(event)
        yield event.plain_result(views.render_star_invite_reset())
        return

    tokens = _tokens(text)
    if not _mentions_candidates(tokens, allowed):
        return

    size = views.STAR_INVITE_SIZE
    ids, error = _resolve_ids(tokens, allowed)
    _consume(event)
    ttl = settings_module.Settings.of(rt.shell).session_ttl
    if error:
        current.expires = session_mod.new_expiry(ttl=ttl)
        yield event.plain_result(views.render_star_invite_bad(error, f"{len(tokens)} 位"))
        return
    if len(ids) != size:
        current.expires = session_mod.new_expiry(ttl=ttl)
        gap = f"还差 {size - len(ids)} 位" if len(ids) < size else f"多了 {len(ids) - size} 位"
        yield event.plain_result(
            views.render_star_invite_bad(
                f"要从 {len(allowed)} 位里选 {size} 位", f"{len(ids)} 位", gap
            )
        )
        return

    uid, platform = key
    rt.store.set_star_invite(uid, platform, ids)
    session_mod.drop(rt.shell, key)
    names = [name for cid, name in allowed if cid in ids]
    yield event.plain_result(views.render_star_invite_set(names))


async def cmd_standard_claim(rt, event: AstrMessageEvent, args: Sequence[str] | None = None):
    """查看 300 抽进度或领取常驻 5★。用法：`/抽卡 星铁 常驻自选 [序号或名字]`。

    不带参数时列菜单；满 300 抽且未领时同时开会话，版式里那句「回序号选择」才真能收到。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        args: 序号或名字。

    Yields:
        菜单、预览或错误说明。
    """
    if rt.store is None or rt.roster is None:
        yield event.plain_result(views.render_not_ready(rt.error))
        return
    notice = rt.register(event)
    uid, platform = rt.shell._identity(event)
    pulls, claimed = rt.store.milestone(uid, platform)
    candidates = [(cid, rt.roster.name_of(cid)) for cid in (rt.rules.standard5 if rt.rules else ())]
    args = _words(event, args)

    if not args:
        # 满 300 未领时，菜单本身也是「等你回序号」的入口：只列不放会话，版式里那句
        # 「回序号选择」就又是一句空头承诺（星缘相邀踩过同一个坑）。
        note = ""
        if not claimed and pulls >= views.STANDARD_MILESTONE:
            note = _open_claim(rt, (uid, platform), "")
        yield event.plain_result(
            views.render_standard_menu(pulls, claimed, candidates) + note + notice
        )
        return

    ids, error = _resolve_ids(args, candidates)
    if error:
        # 三句式：错在哪 / 你给了什么 / 一条可照抄的写法。会话不因此作废。
        yield event.plain_result(
            "常驻自选：" + error + "\n"
            f"你给的是「{args[0]}」；要 1 位常驻 5★\n"
            "例如：/抽卡 星铁 常驻自选 2"
            + notice
        )
        return
    if claimed:
        yield event.plain_result(views.render_standard_menu(pulls, True, candidates) + notice)
        return
    if pulls < views.STANDARD_MILESTONE:
        yield event.plain_result(views.render_standard_gap(pulls) + notice)
        return
    if len(ids) != 1:
        yield event.plain_result(
            "常驻自选：一次只能领 1 位\n"
            f"你给的是 {len(ids)} 位；要 1 位常驻 5★\n"
            "例如：/抽卡 星铁 常驻自选 2" + notice
        )
        return

    note = _open_claim(rt, (uid, platform), ids[0])
    yield event.plain_result(views.render_standard_preview(rt.roster.name_of(ids[0])) + note + notice)


async def on_free_text(rt, event, current):
    """会话里的裸消息：序号、名字、「确认」、「取消」。

    `current` 由外壳取出并判过本人与过期；这里按 `kind` 再分一次，三个菜单各认各的词。认不出的
    消息一律放行给 LLM，会话保留。

    Args:
        rt: 星铁运行时。
        event: AstrBot 消息事件。
        current: 这人当前的会话对象。

    Yields:
        要发出去的内容；不认的消息不 yield。
    """
    kind = getattr(current, "kind", "")
    if kind == warehouse_flow.KIND:
        async for chunk in on_warehouse_free_text(rt, event, current):
            yield chunk
        return
    if kind == STAR_INVITE_KIND:
        async for chunk in on_star_invite_free_text(rt, event, current):
            yield chunk
        return
    if kind != CLAIM_KIND:
        return
    text = (event.message_str or "").strip()
    if not text or text.startswith("/"):
        return
    key = rt.shell._identity(event)
    uid, platform = key

    if session_mod.is_cancel(text):
        session_mod.drop(rt.shell, key)
        _consume(event)
        yield event.plain_result(views.render_standard_cancelled())
        return
    if session_mod.is_confirm(text):
        item = str(current.payload.get("item") or "")
        _consume(event)
        if not item:
            # 从菜单进来的会话还没选人：说清下一步，别把会话收掉（收掉就得重发指令）。
            current.expires = session_mod.new_expiry(
                ttl=settings_module.Settings.of(rt.shell).session_ttl
            )
            yield event.plain_result("还没选人，先回一个序号（1–N），如「2」。")
            return
        yield event.plain_result(_claim(rt, key, item))
        return

    candidates = [(cid, rt.roster.name_of(cid)) for cid in (rt.rules.standard5 if rt.rules else ())]
    tokens = _tokens(text)
    ids, error = _resolve_ids(tokens, candidates)
    if error or len(ids) != 1:
        # 带数字的显然是在回菜单：吃掉并说清错在哪，会话保留。纯文字对不上就是聊天，
        # 放行给 LLM——宁可少接一次，也不要把正常聊天吃掉（与方舟同一策略）。
        if not any(token.isdigit() for token in tokens):
            return
        _consume(event)
        detail = error or f"一次只能领 1 位，你给了 {len(ids)} 位"
        yield event.plain_result(
            f"常驻自选：{detail}\n要 1 位常驻 5★\n例如：/抽卡 星铁 常驻自选 2"
        )
        return
    _consume(event)
    current.payload["item"] = ids[0]
    current.stage = CLAIM_PICK
    yield event.plain_result(views.render_standard_preview(rt.roster.name_of(ids[0])))


def _claim(rt, key: tuple[str, str], item_id: str) -> str:
    """落库并作废会话。

    并发下别人抢先时如实说「已经领过了」，不谎报成功。
    """
    uid, platform = key
    session_mod.drop(rt.shell, key)
    if rt.store.claim_standard(uid, platform, item_id, economy.now_iso()):
        return views.render_standard_claim(rt.roster.name_of(item_id))
    return "这一份奖励已经领过了。"


def _target_of(event: AstrMessageEvent) -> str | None:
    """取被 @ 的成员 id；没 @ 或 @全体时返回 None，表示作用于自己。"""
    for component in event.get_messages():
        if isinstance(component, At) and str(component.qq) != "all":
            return str(component.qq)
    return None
