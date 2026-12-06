"""一次多抽：从词尾读次数，按批跑，汇总成一条摘要。

两件事刻意放在这里而不是各游戏里：

- **解析顺序**。数字既可能是次数，也可能是池名的一部分（`中坚甄选12`）。所以
  `split_count` 只负责「摘掉末位数字」，摘错不报错——由调用方在找不到池时把这个数字
  拼回去再找一次（见「抽历史池的写法」的第 4 步）。判定「次数越界」的文案也只先存着，等回落失败
  才发，否则 `甄选 12` 会被一句「次数得是 1–10」挡死。
- **按批循环**。每批一次事务，中途失败停在那一批并如实说前几批已入账。两个游戏只有
  `draw()` 不同，循环本身没有理由写两遍。

摘要版式同理：布置在 `render_summary`，星级门槛由游戏传 `top_star`（方舟 6、星铁 5）。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import history_view

__all__ = [
    "SECONDARY_LIMIT",
    "Run",
    "Split",
    "render_partial",
    "render_range",
    "render_summary",
    "run_batches",
    "split_count",
    "title",
    "total_tickets",
]

# 次高星最多列几条。再多就并进计数行——100 抽里 4★ 能有几十件，全列会把消息刷没。
SECONDARY_LIMIT = 8

_INT_RE = re.compile(r"[+-]?\d+")


@dataclass(frozen=True)
class Split:
    """`split_count` 的结果。

    Args:
        words: 摘掉末位数字之后剩下的词。
        count: 读出的次数，默认 1。
        token: 被摘掉的那个数字原文。
        error: 立刻要报的错误（多抽没开）。非空时调用方不得再拿这个数字去找池。
        range_error: 先存着的错误（次数 0 或越界）。找不到池时把数字拼回去重试，仍失败才报。
    """

    words: tuple[str, ...] = ()
    count: int = 1
    token: str = ""
    error: str = ""
    range_error: str = ""


def split_count(
    words,
    *,
    enabled: bool,
    max_count: int,
    base: int,
    verb: str,
    game_word: str = "",
) -> Split:
    """从词尾读次数。

    Args:
        words: 玩家指令拆出的词序列。
        enabled: 管理员是否开了多抽。关着时数字照样摘掉，并立刻返回 `error`。
        max_count: 允许的最大次数。
        base: 一批多少抽（单抽 1、十连 10），只用在错误文案里。
        verb: 命令名，拼错误示例用。
        game_word: 指令里的游戏词，拼错误示例用。

    Returns:
        `Split`。末位不是整数时原样返回词序列，次数为 1。
    """
    items = [str(word) for word in words]
    if not items:
        return Split()
    last = items[-1].strip()
    if not _INT_RE.fullmatch(last):
        return Split(tuple(items))

    rest = tuple(items[:-1])
    if not enabled:
        # 关着时也要吃掉这个数字：留着它去找池，会命中「中坚甄选12」这种名字，
        # 玩家会以为多抽其实开了。
        return Split(rest, token=last, error=f"管理员没开多抽，一次只能抽 {base} 抽。")
    try:
        count = int(last)
    except ValueError:  # 正则已挡住，留个兜底免得 int 抛出把整条指令打断
        return Split(tuple(items))
    if count < 1 or count > max_count:
        return Split(
            rest,
            token=last,
            range_error=render_range(max_count, verb=verb, game_word=game_word),
        )
    return Split(rest, count=count, token=last)


def render_range(max_count: int, *, verb: str, game_word: str = "") -> str:
    """次数越界时的文案。

    Args:
        max_count: 允许的最大次数。
        verb: 命令名。
        game_word: 指令里的游戏词，空串表示省略。

    Returns:
        形如「次数得是 1–10；例如：/十连 星铁 3」的一行。
    """
    example = "/" + " ".join(part for part in (verb, game_word, "3") if part)
    return f"次数得是 1–{max_count}；例如：{example}"


@dataclass(frozen=True)
class Run:
    """按批循环的结果。

    Args:
        outcomes: 每批一次的结果对象，按批次顺序。
        error: 失败时的文案；没失败为空串。
        failed_at: 出错那一批的序号，从 1 起；0 表示全部成功。
    """

    outcomes: tuple = ()
    error: str = ""
    failed_at: int = 0


def run_batches(count: int, draw) -> Run:
    """跑 `count` 批，每批一次事务。

    Args:
        count: 批数。
        draw: 零参可调用，返回带 `.error` 的结果对象。

    Returns:
        `Run`。前几批成功、第 k 批失败时原样报「前 k-1 批已入账」，已提交的批次不回滚。
    """
    outcomes = []
    for index in range(1, count + 1):
        outcome = draw()
        if outcome.error:
            if index == 1:
                return Run(tuple(outcomes), outcome.error, index)
            return Run(tuple(outcomes), render_partial(index), index)
        outcomes.append(outcome)
    return Run(tuple(outcomes))


def render_partial(index: int) -> str:
    """中途失败时的文案。

    Args:
        index: 出错那一批的序号，从 1 起。

    Returns:
        形如「第 3 批写入失败，前 2 批已入账；本次没有扣第 3 批的抽数。」的一行。
    """
    return (
        f"第 {index} 批写入失败，前 {index - 1} 批已入账；"
        f"本次没有扣第 {index} 批的抽数。"
    )


def total_tickets(base: int, count: int) -> int:
    """这次多抽一共要扣多少抽。

    Args:
        base: 一批多少抽。
        count: 批数。

    Returns:
        `base * count`。
    """
    return base * count


def title(verb: str, count: int, *, history: bool = False, sandbox: bool = False) -> str:
    """摘要的抬头。

    Args:
        verb: 命令名，如「十连」。
        count: 批数。
        history: 是否历史池，是则抬头加「· 历史」。
        sandbox: 是否沙盒，是则在抬头前加沙盒提示行。

    Returns:
        抬头文本；带沙盒时是两行，沙盒行在前。
    """
    head = f"【结果 · {verb} ×{count}"
    if history:
        head += " · 历史"
    head += "】"
    if sandbox:
        return history_view.render_sandbox_head() + "\n" + head
    return head


def render_summary(
    *,
    head: str,
    total: int,
    tickets: int,
    items,
    top_star: int,
    water_line: str = "",
    extra=(),
    secondary_limit: int = SECONDARY_LIMIT,
) -> str:
    """一次多抽的文字摘要。

    `items` 按抽卡顺序给 `(star, name)`，序号就是它在整单里的第几抽——分批提交时若按每批
    重新数，第二批的第一个又变回「第 1 抽」。

    Args:
        head: 抬头，由 `title()` 生成。
        total: 总抽数。
        tickets: 抽完后的余额。
        items: `(星级, 名字)` 序列，按抽卡顺序。
        top_star: 最高星级的星数，方舟 6、星铁 5。
        water_line: 水位行，空串表示不显示。
        extra: 附加行，空元素跳过。
        secondary_limit: 次高星最多列几条；最高星始终全列。0 或负数时用
            `SECONDARY_LIMIT`。

    Returns:
        多行文本：抬头、`共 N 抽 · 剩余 M 抽`、各星级条目、可选的水位与附加行。
    """
    groups: dict[int, list[tuple[int, str]]] = {}
    for index, (star, name) in enumerate(items, 1):
        groups.setdefault(int(star), []).append((index, name))

    lines = [head, f"共 {total} 抽 · 剩余 {tickets} 抽"]
    top = groups.get(top_star, ())
    if top:
        lines.append(f"{top_star}★ " + _entries(top))
    second_star = top_star - 1
    second = groups.get(second_star, ())
    hidden = 0
    if second:
        limit = secondary_limit if secondary_limit > 0 else SECONDARY_LIMIT
        shown = second[:limit]
        hidden = len(second) - len(shown)
        lines.append(f"{second_star}★ " + _entries(shown))

    counts = []
    if hidden:
        counts.append(f"{second_star}★×{len(second)}（另 {hidden} 件未列）")
    for star in sorted(groups, reverse=True):
        if star >= second_star:
            continue
        counts.append(f"{star}★×{len(groups[star])}")
    if counts:
        lines.append("  ".join(counts))
    if water_line:
        lines.append(water_line)
    lines.extend(line for line in extra if line)
    return "\n".join(lines)


def _entries(rows) -> str:
    """把 `(序号, 名字)` 连成「名字（第 N 抽）」用顿号分隔的一行。"""
    return "、".join(f"{name}（第 {index} 抽）" for index, name in rows)
