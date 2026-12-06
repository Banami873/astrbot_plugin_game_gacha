"""星铁的文案：抽卡结果、卡池、签到、仓库、兑换。

只拼字符串，不读时钟、不查库——所有数字由调用方算好传进来，文案才好在测试里逐字断言。

池型不同，标题与「UP」那几行就不同：群星跃迁没有 UP，光锥池的 5★ 是光锥。这些判断
集中在 `KIND_LABEL` 与 `render_pulls` 开头，别的函数不必各写一份。

帮助（动作清单与规则说明）在 `help.py`：与方舟 `games/ark/help.py` 同形，两个游戏
各留一份，共用的只有 `core/`。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/`
的通用数学，仓库与抽卡的顺序交给 `app/`，帮助文案交给 `help.py`。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Mapping, Sequence

from .engine import Pulled, count_by_star, distance_to_hard
from .store import (
    EMBER_MONTH_LIMIT, EMBERS_PER_TICKET, STARDUST_PER_CONE,
    STARDUST_PER_TICKET, STANDARD_MILESTONE,
)
from .pools import (
    KIND_CHARACTER,
    KIND_COLLAB_CHARACTER,
    KIND_COLLAB_LIGHT_CONE,
    KIND_LIGHT_CONE,
    KIND_STANDARD,
    SCOPES,
    Pool,
)

CST = timezone(timedelta(hours=8))

DIVIDER = "━" * 18
STAR_MARK = "★"

KIND_LABEL = {
    KIND_CHARACTER: "角色活动跃迁",
    KIND_LIGHT_CONE: "光锥活动跃迁",
    KIND_COLLAB_CHARACTER: "角色联动跃迁",
    KIND_COLLAB_LIGHT_CONE: "光锥联动跃迁",
    KIND_STANDARD: "群星跃迁",
}

# 卡池一览里的顺序：先限时活动，再联动，最后常驻。
KIND_ORDER = (
    KIND_CHARACTER,
    KIND_LIGHT_CONE,
    KIND_COLLAB_CHARACTER,
    KIND_COLLAB_LIGHT_CONE,
    KIND_STANDARD,
)

# 星缘相邀：4.2 起 13 位候选里选 7 位，影响角色活动/联动池 5★ 歪掉的候选。
# 前 7 位是常驻，接着三位是 3.2 加入，最后三位是 4.2 加入（官方更新说明）。
STAR_INVITE_POOL = (
    "1003", "1004", "1101", "1104", "1107", "1209", "1211",
    "1102", "1205", "1208", "1221", "1302", "1006",
)
STAR_INVITE_SIZE = 7

def _title(pool: Pool) -> str:
    """抽卡结果的标题行：池型与池名。"""
    return f"【星穹铁道 · {KIND_LABEL.get(pool.kind, '跃迁')}】{pool.name}"


# ---- 时间 ----------------------------------------------------------------


def _stamp(ts: int) -> str:
    """unix 秒转 `2026/11/11 10:00`，游戏时区，与游戏内公告一致。"""
    return datetime.fromtimestamp(int(ts), CST).strftime("%Y/%m/%d %H:%M")


def window_text(start_time: int, end_time: int) -> str:
    """卡池起止。

    Args:
        start_time: 开池时刻，unix 秒。
        end_time: 结束时刻，unix 秒。

    Returns:
        形如 `2026/11/11 10:00 – 2026/12/08 15:00` 的一行。
    """
    return f"{_stamp(start_time)} – {_stamp(end_time)}"


def remaining_text(end_time: int, now: int) -> str:
    """剩余时间。

    Args:
        end_time: 结束时刻，unix 秒。
        now: 当前时刻，unix 秒。

    Returns:
        形如「17 天 6 小时」；已结束时返回「已结束」，不出现负数。
    """
    left = int(end_time) - int(now)
    if left <= 0:
        return "已结束"
    days, rest = divmod(left, 86400)
    hours = rest // 3600
    if days:
        return f"{days} 天 {hours} 小时"
    if hours:
        return f"{hours} 小时"
    return "不足 1 小时"


# ---- 抽卡结果 ------------------------------------------------------------


def render_pulls(
    pool: Pool,
    pulled: Sequence[Pulled],
    *,
    cost: int,
    tickets: int,
    pity,
    rules,
) -> str:
    """单抽或十连的完整文字结果。

    星级按结果升序排列；末尾一定带余额与距 5★ 硬保底的抽数（硬保底按池型取，光锥池是 80）。
    本批出了 5★ 就说明是否本期 UP，歪了则预告下次必中——这一句是玩家判断要不要继续抽的唯一
    依据。群星跃迁没有 UP，这几行不出现。

    Args:
        pool: 这次抽的池。
        pulled: 本批结果。
        cost: 本批抽数。
        tickets: 抽完后的余额。
        pity: 抽完之后的水位。
        rules: 池型参数，取硬保底阈值。

    Returns:
        多行文本。
    """
    lines = [_title(pool), DIVIDER]
    for item in pulled:
        mark = STAR_MARK * max(1, min(5, item.star))
        lines.append(f"{mark} {item.name}")
    lines.append(DIVIDER)

    counts = count_by_star(pulled)
    summary = " · ".join(
        f"{star}★ {counts[star]}" for star in sorted(counts, reverse=True)
    )
    lines.append(f"{cost} 抽：{summary}")

    params = rules.params(pool.kind)
    hard = distance_to_hard(pity, params)
    lines.append(f"剩余 {tickets} 抽 · 距 5★ 硬保底还有 {hard} 抽")

    if pool.kind != KIND_STANDARD:
        five_stars = [item for item in pulled if item.star == 5]
        if five_stars:
            up = [item for item in five_stars if item.is_up]
            if up:
                lines.append("本期 UP：" + "、".join(item.name for item in up))
            else:
                lines.append("下次 5★ 必出本期 UP")
    return "\n".join(lines)


def render_pull_brief(
    pulled: Sequence[Pulled], *, tickets: int, pity, rules, pool_kind: str
) -> str:
    """出图时跟在图片后面的水位简报。

    图里已经能一眼看出星级，所以只留水位与本批 UP，不重复整段结果。

    Args:
        pulled: 本批结果。
        tickets: 抽完后的余额。
        pity: 抽完之后的水位。
        rules: 池型参数。
        pool_kind: 池型，决定文案与是否出现 UP 行。

    Returns:
        一行文本。
    """
    params = rules.params(pool_kind)
    line = f"剩余 {tickets} 抽 · 距 5★ 硬保底还有 {distance_to_hard(pity, params)} 抽"
    if pool_kind != KIND_STANDARD:
        five_stars = [item for item in pulled if item.star == 5]
        if five_stars:
            up = [item for item in five_stars if item.is_up]
            line += " · " + (
                "本期 UP：" + "、".join(item.name for item in up)
                if up else "下次 5★ 必出本期 UP"
            )
    return line


def render_insufficient(tickets: int, cost: int) -> str:
    """抽数不够时的说明。

    Args:
        tickets: 当前余额。
        cost: 本次需要多少抽。

    Returns:
        一行文本，说明差多少以及可以怎么补。
    """
    return f"抽数不够：这次要 {cost} 抽，你现在只有 {tickets} 抽。签到或找管理员要。"


# ---- 卡池 ----------------------------------------------------------------


def _pool_block(pool: Pool, now: int) -> list[str]:
    """一个池三行：名字、UP 名单或常驻说明、起止与剩余。"""
    rows = [f"· {pool.name}"]
    if pool.kind == KIND_STANDARD:
        rows.append("5★ 常驻角色与常驻光锥各半 · 4★ 常驻角色与光锥 · 无 UP")
    else:
        up5 = "、".join(item.name for item in pool.up5) or "（无）"
        # 光锥池标出持有角色：玩家才知道能直接写角色名来抽（`/十连 星铁 光锥 火花`）。
        if pool.owner is not None:
            up5 = f"{up5}（{pool.owner.name}的专武）"
        up4 = "、".join(item.name for item in pool.up4) or "（本期无 UP）"
        rows.append(f"5★ {up5} · 4★ {up4}")
    if pool.permanent:
        rows.append("长期开放")
    else:
        rows.append(
            f"{window_text(pool.open_time, pool.end_time)}"
            f"（剩 {remaining_text(pool.end_time, now)}）"
        )
    return rows


def render_pool(pools: Sequence[Pool], now: int) -> str:
    """现在能抽的池，按池型分组。

    Args:
        pools: 现在能抽的池。
        now: 当前时刻，unix 秒。

    Returns:
        多行文本。限时池带窗口，常开池写「长期开放」。
    """
    lines = ["【星穹铁道 · 跃迁一览】", DIVIDER]
    for kind in KIND_ORDER:
        group = [pool for pool in pools if pool.kind == kind]
        if not group:
            continue
        if len(lines) > 2:
            lines.append("")
        lines.append(f"◆ {KIND_LABEL[kind]}")
        for pool in group:
            lines.append("")
            lines += _pool_block(pool, now)
    return "\n".join(lines)


def render_no_pool(now: int) -> str:
    """一张池都没开时的说明。

    带当前时间，方便判断是数据没更新还是真的没开。

    Args:
        now: 当前时刻，unix 秒。

    Returns:
        多行文本。
    """
    return (
        "【星穹铁道 · 跃迁】\n"
        f"现在（{_stamp(now)}）一张卡池都没有在开。\n"
        "卡池数据是随包快照，新一期要管理员跑 tools/build_hsr_data.py 更新。"
    )


def _scope_hint(label: str) -> str:
    """作用域的一句解释，用于「这一类没开」的文案。"""
    for scope in SCOPES.values():
        if scope.label == label and scope.hint:
            return scope.hint
    return ""


def render_no_scope(scope: str, now: int) -> str:
    """点名的那一类池没开。

    不退化：说清没有，再给等价写法。

    Args:
        scope: 作用域名。
        now: 当前时刻，unix 秒。

    Returns:
        多行文本。
    """
    hint = _scope_hint(scope)
    what = f"{scope}池" + (f"（{hint}）" if hint else "")
    return "\n".join(
        [
            f"【星穹铁道 · {scope or '跃迁'}】",
            f"现在（{_stamp(now)}）没有在开的{what}。",
            "不会自动改抽常驻或别的池。换个类别或带池名再试：",
            "· /十连 星铁 限定　· /十连 星铁 复刻 名字",
            "· /十连 星铁 光锥 名字　· /十连 星铁 联动 名字　· /十连 星铁 常驻",
            "/卡池查询 星铁 看现在有哪些。",
        ]
    )


def _pool_lines(pools: Sequence[Pool], now: int) -> list[str]:
    """候选池的精简列表：一行一张，带剩余时间，够玩家照着抄名字。"""
    return [
        f"· {pool.name}（{'长期开放' if pool.permanent else remaining_text(pool.end_time, now)}）"
        for pool in pools
    ]


def render_no_match(
    scope: str, query: str, pools: Sequence[Pool], now: int
) -> str:
    """给了名字但该范围内没对上。

    列出该范围的候选，不跨类别找。`scope` 为空表示限定与全池都没对上，此时列的是全部在开的池。

    Args:
        scope: 作用域名，可为空。
        query: 玩家写的名字。
        pools: 候选池。
        now: 当前时刻，unix 秒。

    Returns:
        多行文本。
    """
    where = f"{scope}池里" if scope else "在开的池里"
    lines = [f"{where}没有对得上「{query}」的名字。"]
    if not pools:
        return "\n".join(lines + ["/卡池查询 星铁 看现在有哪些。"])
    lines.append("这一类的候选：" if scope else "现在在开的：")
    lines += _pool_lines(pools[:8], now)
    if len(pools) > 8:
        lines.append(f"……还有 {len(pools) - 8} 个，/卡池查询 星铁 看全部。")
    lines.append(f"例如：/十连 星铁 {pool_query_hint(scope, pools[0].name)}")
    lines.append("也可以先写类别收窄范围：光锥 / 联动 / 常驻")
    return "\n".join(lines)


def pool_query_hint(scope: str, name: str) -> str:
    """给一句能直接照抄的指令参数。

    Args:
        scope: 作用域名，可为空。
        name: 池名。

    Returns:
        形如 `光锥 流光定影`；无作用域时只返回池名。
    """
    return f"{scope} {name}" if scope else name


def render_pool_ambiguous(
    pools: Sequence[Pool], now: int, query: str = "", scope: str = ""
) -> str:
    """多个候选时不替玩家猜。

    列出候选，并给一条能直接照抄的指令。

    Args:
        pools: 候选池。
        now: 当前时刻，unix 秒。
        query: 玩家写的名字。
        scope: 作用域名。

    Returns:
        多行文本。
    """
    head = f"{scope}池有 {len(pools)} 个可选，请带池名：" if scope else (
        f"现在有 {len(pools)} 个池可选，请带池名："
    )
    lines = [head, ""]
    for index, pool in enumerate(pools):
        if index:
            lines.append("")
        lines += _pool_block(pool, now)
    hint = f"例如：/十连 星铁 {pool_query_hint(scope, pools[0].name)}" if pools else ""
    if query:
        hint = f"「{query}」对上了多个池，补几个字。" + hint
    lines += ["", hint]
    return "\n".join(lines)


def render_choice_problem(choice, now: int) -> str:
    """选池没定下来时的统一出口，四种原因各给一条可执行的下一步。

    Args:
        choice: `pools.choose_pool()` 的返回值。
        now: 当前时刻，unix 秒。

    Returns:
        多行文本。
    """
    if choice.reason == "none":
        return render_no_pool(now)
    if choice.reason == "no_scope":
        return render_no_scope(choice.scope, now)
    if choice.reason == "unknown":
        return render_no_match(choice.scope, choice.query, choice.candidates, now)
    return render_pool_ambiguous(
        choice.candidates, now, choice.query, choice.scope
    )


# ---- 签到与改抽数 --------------------------------------------------------


def render_signin(result) -> str:
    """签到结果。

    重复签到不是错误，语气上不复述「失败」。

    Args:
        result: `economy.SigninResult`。

    Returns:
        一行文本。
    """
    if result.already:
        return f"星穹铁道：今天已经领过了，现在有 {result.tickets} 抽。"
    return f"星穹铁道：签到成功 +{result.gained} 抽，现在有 {result.tickets} 抽。"


def render_adjust(result, label: str, requested: int) -> str:
    """管理员改抽数的回执。

    Args:
        result: `economy.AdjustResult`。
        label: 对谁的称呼，如「你」或「成员 xxx」。
        requested: 请求的改动量。

    Returns:
        一行文本。实际改动量小于请求值时说明原因。
    """
    if result.applied == requested:
        change = f"{requested:+d}"
    elif result.applied == 0:
        change = "没有变化（已经是 0 抽）"
    else:
        change = f"只改了 {result.applied:+d}（请求 {requested:+d}，余额不能为负）"
    return f"星穹铁道：{label}的抽数{change}，现在有 {result.tickets} 抽。"


def render_newbie_notice(bonus: int) -> str:
    """首次建档时附在回复末尾的横幅。

    Args:
        bonus: 发放的抽数。

    Returns:
        一行文本。
    """
    return f"[新人礼] 星穹铁道首次使用，已发放 {bonus} 抽。"


# ---- 星缘相邀与常驻自选 -------------------------------------------------


def _numbered(candidates: Sequence[tuple[str, str]], per_line: int = 3) -> list[str]:
    """候选排成编号网格，序号从 1 起，与候选顺序严格一致。"""
    cells = [f"{index:>2} {name}" for index, (_, name) in enumerate(candidates, 1)]
    return [
        "  " + "  ".join(cells[start : start + per_line])
        for start in range(0, len(cells), per_line)
    ]


def render_star_invite(
    candidates: Sequence[tuple[str, str]],
    selected: Sequence[str],
    *,
    default: bool = False,
) -> str:
    """星缘相邀的编号候选与当前 7 位。

    Args:
        candidates: `(id, 名字)` 序列，13 位。
        selected: 当前选中的名字。
        default: True 表示玩家没设置过，显示的是随包默认名单。

    Returns:
        多行文本。
    """
    head = "【星穹铁道 · 星缘相邀】" + ("（当前为默认名单）" if default else "")
    lines = [head, "角色活动/联动跃迁 5★ 歪了会从这 7 位里出：", ""]
    lines += _numbered(candidates)
    lines += [
        "",
        "已选：" + "、".join(selected),
        "回 7 个序号即可改名单，如「1 2 3 4 5 6 7」；名字也可以。",
        "回「取消」退出；恢复默认：/抽卡 星铁 星缘相邀 重置",
    ]
    return "\n".join(lines)


def render_star_invite_set(names: Sequence[str]) -> str:
    """设置成功的回执。

    Args:
        names: 选中的 7 个名字。

    Returns:
        多行文本。
    """
    return "星缘相邀已更新：\n" + "\n".join(f"· {name}" for name in names)


def render_star_invite_reset() -> str:
    """恢复默认名单的回执。

    Returns:
        一行文本。
    """
    return "星缘相邀已恢复默认：7 位常驻 5★ 角色。"


def render_star_invite_bad(problem: str, given: str, more: str = "") -> str:
    """名单不合法时的说法，三句式：错在哪、你给了什么、一条可照抄的写法。

    Args:
        problem: 错在哪。
        given: 玩家给了多少位。
        more: 补充说明，如还差几位。

    Returns:
        多行文本。
    """
    lines = [f"星缘相邀：{problem}", f"你给的是 {given}" + (f"；{more}" if more else "")]
    lines += ["例如：/抽卡 星铁 星缘相邀 1 2 3 4 5 6 7"]
    return "\n".join(lines)


def render_standard_menu(
    pulls: int, claimed: bool, candidates: Sequence[tuple[str, str]]
) -> str:
    """群星跃迁 300 抽的进度与编号候选。

    未满 300 也照列候选，玩家想知道能领谁；末尾写差多少，不让人选完才被告知领不了。

    Args:
        pulls: 累计抽数。
        claimed: 是否已领取。
        candidates: `(id, 名字)` 序列。

    Returns:
        多行文本。
    """
    head = (
        f"【星穹铁道 · 常驻自选】群星跃迁累计 "
        f"{min(pulls, STANDARD_MILESTONE)}/{STANDARD_MILESTONE}"
    )
    if claimed:
        # 存的是「领没领」不是「领了谁」：领取是一次性写入，没有 id 可回显。
        return "\n".join([head, "已领取（不可重复领取）"])

    lines = [head, DIVIDER]
    cells = [f"{index:>2} {name}" for index, (_, name) in enumerate(candidates, 1)]
    lines += ["  " + "  ".join(cells[start : start + 3]) for start in range(0, len(cells), 3)]
    lines += ["", "满 300 可领 1 位（一次性，不扣抽数）。"]
    if pulls < STANDARD_MILESTONE:
        lines += [f"还差 {STANDARD_MILESTONE - pulls} 抽。"]
    else:
        lines += ["回序号选择，如「2」。"]
    return "\n".join(lines)


def render_standard_preview(name: str) -> str:
    """选好人、等着确认时的预览。

    Args:
        name: 要领取的角色名。

    Returns:
        一行文本，说明回「确认」入仓库。
    """
    return f"将领取：{name}。回「确认」入仓库，回「取消」放弃。"


def render_standard_cancelled() -> str:
    """取消领取时的回执。

    Returns:
        一行文本，说明奖励还在。
    """
    return "已取消领取，300 抽奖励还在。"


def render_standard_gap(pulls: int) -> str:
    """未满 300 抽却回了序号时的说明，不建会话。

    Args:
        pulls: 累计抽数。

    Returns:
        一行文本。
    """
    return f"还差 {STANDARD_MILESTONE - pulls} 抽，暂时领不了。"


def render_standard_claim(name: str) -> str:
    """领取成功的回执。

    Args:
        name: 领到的角色名。

    Returns:
        一行文本。
    """
    return f"群星跃迁 300 抽奖励已领取：{name} 已加入仓库。"


# ---- 星芒/余烬兑换与仓库 -------------------------------------------------


def render_exchange(
    stardust: int, embers: int, *, ember_used: int = 0,
    cone_month: str = "", candidates: Sequence[str] = (),
) -> str:
    """兑换面板：价格与本月额度都写明。

    Args:
        stardust: 星芒余额。
        embers: 余烬余额。
        ember_used: 本月已用余烬额度次数。
        cone_month: 本月光锥额度已用的月份标识，空串表示可用。
        candidates: 可兑换的光锥名。

    Returns:
        多行文本。
    """
    return "\n".join([
        "【星穹铁道 · 凝滞虚影兑换】",
        DIVIDER,
        f"未熄的星芒 {stardust} · 未熄的余烬 {embers}",
        "",
        f"· 星芒 {STARDUST_PER_TICKET} → 1 抽（无限）：/兑换 星铁 星芒",
        f"· 余烬 {EMBERS_PER_TICKET} → 1 抽（本月 {ember_used}/{EMBER_MONTH_LIMIT}）：/兑换 星铁 余烬",
        f"· 星芒 {STARDUST_PER_CONE} → 常驻 5★ 光锥（每月 1 次）：/兑换 星铁 光锥 名字",
        "  " + "、".join(candidates) if candidates else "",
        f"本月光锥额度：{'已用' if cone_month else '可用'}",
    ])


def render_exchange_tickets(method: str, tickets: int) -> str:
    """用货币换抽数的回执。

    Args:
        method: `stardust` 或 `embers`。
        tickets: 兑换后的余额。

    Returns:
        一行文本。
    """
    name = "星芒" if method == "stardust" else "余烬"
    return f"兑换成功：花掉{name}，+1 抽，现在有 {tickets} 抽。"


def render_exchange_cone(name: str) -> str:
    """换到光锥的回执。

    Args:
        name: 光锥名。

    Returns:
        一行文本。
    """
    return f"兑换成功：{name} 已加入仓库（本月额度已用）。"


def render_exchange_bad(method: str) -> str:
    """兑换失败时的说明。

    Args:
        method: `stardust` / `embers` / `cone` / `usage`。

    Returns:
        一行文本，说明是货币不够、额度用完，还是用法写错。
    """
    if method == "embers":
        return "余烬不够，或这个月的 5 次额度已用完。"
    if method == "stardust":
        return "星芒不够 20。"
    return "用法：/兑换 星铁 星芒 | 余烬 | 光锥 名字（/兑换 星铁 看余额）"


# 仓库档位：5=5★ 4=4★ 3=3★，角色 / 光锥用文字词，0=全部。
# 数字就是星级；类别档不占数字，否则会和 5★/4★ 撞号。
WAREHOUSE_TABS: dict[str, int] = {"5": 5, "4": 4, "3": 3}
WAREHOUSE_ALL = "0"
WAREHOUSE_CHARS = "角色"
WAREHOUSE_CONES = "光锥"
WAREHOUSE_DEFAULT_TAB = "5"
WAREHOUSE_STAR_WORDS: dict[str, str] = {
    "5星": "5", "4星": "4", "3星": "3", "全部": WAREHOUSE_ALL,
}
# 一页条数不在这里写死：走 `core/settings.py` 的 `warehouse_page_size`（默认 12），
# 两个游戏共用；`commands.py::_warehouse_text` 每次现读。


def warehouse_tab_of(word: str) -> str | None:
    """把档位词转成档位号。

    Args:
        word: 玩家写的词。

    Returns:
        档位号；不认识时返回 None。
    """
    text = (word or "").strip()
    if text in WAREHOUSE_TABS or text in (WAREHOUSE_ALL, WAREHOUSE_CHARS, WAREHOUSE_CONES):
        return text
    return WAREHOUSE_STAR_WORDS.get(text)


def warehouse_tab_label(tab: str) -> str:
    """档位的显示名。

    Args:
        tab: 档位号。

    Returns:
        `5★` / `角色` / `光锥` / `全部` 之一。
    """
    star = WAREHOUSE_TABS.get(tab)
    if star:
        return f"{star}★"
    if tab == WAREHOUSE_CHARS:
        return "角色"
    if tab == WAREHOUSE_CONES:
        return "光锥"
    return "全部"


def render_warehouse(
    rows: Sequence[tuple[str, bool, int, int]],
    *,
    tab: str = WAREHOUSE_DEFAULT_TAB,
    stats: Mapping[int, int] | None = None,
    stardust: int = 0,
    embers: int = 0,
    page: int = 1,
    total_pages: int = 1,
) -> str:
    """星铁仓库的一页。

    只获得过 1 次的也列（E0 / S0）：玩家问「我有没有这个角色」，仓库要答得上来。

    Args:
        rows: `(名字, 是否光锥, 星级, 累计获得次数)`，已筛好、切好页、排好序。
        tab: 当前档位。
        stats: 各星级件数。
        stardust: 星芒余额。
        embers: 余烬余额。
        page: 当前页码。
        total_pages: 总页数。

    Returns:
        多行文本。一件都没有时返回一句提示。
    """
    counts = dict(stats or {})
    label = warehouse_tab_label(tab)
    covered = _warehouse_stats(counts)
    if not counts:
        return "【星穹铁道 · 仓库】\n还没有获得任何东西。先 /十连 星铁 抽几次。"

    lines = [f"【星穹铁道 · 仓库】共 {sum(counts.values())} 件{covered}", DIVIDER]
    if not rows:
        lines.append(f"这一档还没有{('光锥' if tab == WAREHOUSE_CONES else '角色') if tab in (WAREHOUSE_CHARS, WAREHOUSE_CONES) else '物品'}。回 0 看全部。")
        return "\n".join(lines)

    for name, is_cone, _star, count in rows:
        rank = min(5 if is_cone else 6, max(0, count - 1))
        mark = f"S{rank}" if is_cone else f"E{rank}"
        kind = "叠影" if is_cone else "星魂"
        lines.append(f"· {name}　{kind} {mark}（获得 {count} 次）")

    lines += ["", f"未熄的星芒 {stardust} · 未熄的余烬 {embers}", ""]
    if total_pages > 1:
        lines.append(f"第 {page}/{total_pages} 页 · {label} {len(rows)} 件")
    else:
        lines.append(f"{label} {len(rows)} 件")
    menu = _warehouse_menu(tab, counts)
    if menu:
        lines.append(menu)
    if total_pages > 1:
        lines.append(
            "回「下一页」翻页，「退出」结束。"
            if page < total_pages
            else "已经是最后一页。「退出」结束。"
        )
    else:
        lines.append("回「退出」结束。")
    return "\n".join(lines)


def _warehouse_stats(counts: Mapping[int, int]) -> str:
    """标题里那一串各星级件数。"""
    parts = [f"{star}★ {counts[star]}" for star in (5, 4, 3) if counts.get(star)]
    return " · " + " · ".join(parts) if parts else ""


def _warehouse_menu(tab: str, counts: Mapping[int, int]) -> str:
    """页尾的档位提示。只列有数据的档，键不挪：`4` 永远是 4★。"""
    parts = []
    for key, star in (("4", 4), ("3", 3)):
        if counts.get(star):
            parts.append(f"回 {key} 看 {star}★")
    parts.append(f"回「{WAREHOUSE_CHARS}」看角色")
    parts.append(f"回「{WAREHOUSE_CONES}」看光锥")
    if tab != WAREHOUSE_ALL:
        parts.append("回 0 看全部")
    return " · ".join(parts)


# ---- 帮助与异常 ----------------------------------------------------------


def render_not_ready(reason: str) -> str:
    """数据没装载时的说明，给出原因与更新命令，不抛异常。

    Args:
        reason: `HsrRuntime.error` 的内容。

    Returns:
        多行文本。
    """
    return (
        f"星铁数据还没装载（{reason or '未知原因'}），先让管理员看日志。\n"
        "更新数据：.venv/Scripts/python.exe "
        "data/plugins/astrbot_plugin_game_gacha/tools/build_hsr_data.py"
    )
