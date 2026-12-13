"""历史卡池的版式。

两个游戏的索引形状一致（`years / by_year / counts / latest_year / listed / eligible`），
所以版式放一份，游戏只传自己的类别顺序与游戏词。这里不出现任何池名或池型语义。

**查看与抽卡分家**：本模块列的是 `eligible`（范围内全部池），只给真正能抽的池打
`〔可抽〕`，不授予权限；真正的抽卡定位仍走各游戏 `history.resolve()` 的 `entries`。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import re
from datetime import datetime

from .economy import CST

__all__ = [
    "CATEGORY_LIMIT",
    "DIVIDER",
    "HISTORY_WORD",
    "PREVIEW_LIMIT",
    "parse_args",
    "render_category",
    "render_disabled",
    "render_empty_year",
    "render_match_problem",
    "render_page",
    "render_sandbox",
    "render_sandbox_head",
    "render_sandbox_state",
    "warnings_line",
]

PREVIEW_LIMIT = 25
CATEGORY_LIMIT = 50
DIVIDER = "━━━━━━━━━━"

# 抽历史池的关键字。两个游戏的 `pull` 与 `/抽数修改` 都认它，所以放在这里——
# 各写一份拼错一次就会静默退化成「按池名找现行池」。
HISTORY_WORD = "历史"


def render_disabled() -> str:
    """抽历史池被开关拦下时的说法。

    查看指令不用这句：`/历史卡池` 在开关关闭时照列候选，只标注可否抽。

    Returns:
        一行提示。
    """
    return "管理员还没开放历史卡池。"


def render_match_problem(
    match,
    name: str,
    *,
    game_word: str,
    scope_words: str,
    verb: str = "十连",
    year: int | None = None,
) -> str:
    """抽历史池时定位失败的说法。

    Args:
        match: 各游戏 `history.resolve()` 的匹配结果，需有 `reason` 与 `candidates`。
        name: 玩家写的池名原文，回显在提示里。
        game_word: 指令里的游戏词，拼示例用。
        scope_words: 允许抽的范围描述，用在「不算历史池」的提示里。
        verb: 命令名，拼示例用。
        year: 玩家指定的年份，没有则 None。

    Returns:
        四种情形各一句：多期同名的列出前 3 期与日期；不在名单里的指向 `/历史卡池`；
        范围外的说明只能抽哪些；其余按「没有这个池」处理。
    """
    if match.reason == "ambiguous":
        picked = match.candidates[:3]
        listed = " / ".join(f"{entry.name}（{entry.date}）" for entry in picked)
        return (
            f"「{name}」有 {len(match.candidates)} 期：{listed}。"
            f"补一个日期即可，例如：/{verb} {game_word} 历史 {picked[0].name} {picked[0].date}"
        )
    if match.reason == "not_listed":
        tail = f" {year}" if year else ""
        return f"「{name}」不在开放名单里；可发 /历史卡池 {game_word}{tail} 看看有哪些。"
    if match.reason == "out_of_scope":
        return f"「{name}」不算历史池（复刻与常驻不开放），只能抽{scope_words}。"
    tail = f" {year}" if year else ""
    return f"历史池里没有「{name}」；可发 /历史卡池 {game_word}{tail} 看看。"


def render_sandbox_head() -> str:
    """沙盒抽历史池时结果的第一行。

    Returns:
        「【沙盒·临时档，退出即焚】」这一行，获取结果时拼在抬头前面。

    文案归 `saves.SANDBOX_HEAD` 所有——`/仓库` 的页眉与这里必须是同一句，所以不另抄一份。
    """
    from . import saves

    return saves.SANDBOX_HEAD


def render_sandbox(entered: bool) -> str:
    """`/沙盒` 切换后的回执。

    Args:
        entered: 切换后是否在沙盒里。

    Returns:
        进入时说明不扣主档抽数、临时档累加、10 分钟未抽自动退出；退出时说明临时档已清空。
    """
    if entered:
        return "已进入沙盒：历史池与当期池都不扣主档抽数，抽卡结果在临时档累加，10 分钟没抽自动退出（/沙盒 退出）。"
    return "已退出沙盒，临时档已清空；之后抽历史池按配置落库。"


def render_sandbox_state(active: bool, game_word: str = "") -> str:
    """历史卡池页末行的沙盒状态。

    Args:
        active: 这人当前是否在沙盒里。
        game_word: 指令里的游戏词，留作各游戏定制文案用，当前不参与拼接。

    Returns:
        已开启时提示如何退出；未开启时提示 `/沙盒` 的用途。
    """
    if active:
        return "沙盒：已开启（发 /沙盒 退出，临时档会清空）"
    return "沙盒：/沙盒（临时试抽，结果在临时档累加）"


def warnings_line(warnings) -> str:
    """名单校验结果那一行。

    Args:
        warnings: 各游戏给出的名单校验问题，可为空。

    Returns:
        形如「名单校验：3 项对不上（…）」的一行；没有问题时返回空串，调用方跳过。
    """
    items = tuple(warnings or ())
    if not items:
        return ""
    shown = "、".join(items[:5])
    more = f" 等 {len(items)} 项" if len(items) > 5 else ""
    return f"名单校验：{len(items)} 项对不上（{shown}{more}）"


def _state(index, entry, enabled: bool) -> str:
    """只给可抽的池打 `可抽`；其余照列名字但不写状态。

    权限口径与抽卡路径同源，标注本身不授予权限。
    """
    return "可抽" if enabled and entry in index.entries else ""


def _draw_line(state: str) -> str:
    """把状态词包成`〔可抽〕`；状态为空时返回空串。"""
    return f"〔{state}〕" if state else ""


def _head(
    index, year: int, game_word: str, category: str = "", *, browse: bool, enabled: bool
) -> str:
    """年份页与类别页的标题行：年份、类别、池数与开放范围。"""
    total = len(index.by_year(year, category, browse=browse))
    open_count = len(index.by_year(year, category)) if enabled else 0
    title = f"【历史卡池 · {game_word} · {year}"
    if category:
        title += f" · {category}"
    if not enabled:
        scope = "仅查看"
    elif browse and index.listed:
        scope = f"名单制 · 可抽 {open_count} / 共 {total}"
    elif index.listed:
        scope = "名单制"
    else:
        scope = "全部开放"
    return f"{title}】{total} 个（{scope}）"


def _line(entry, state: str = "") -> str:
    """一个池的列表项：名字、日期、可选的可抽标记。"""
    return f" · {entry.name}（{entry.date}）{_draw_line(state)}"


def _no_draw_line(index, enabled: bool, game_word: str) -> str:
    """这一页一个都不能抽时的原因，并给出可照抄的配置键。"""
    if not enabled:
        return (
            "当前不能抽：管理员还没开放历史卡池；"
            "在插件配置的「历史卡池 → 开放历史卡池」里打开后才可抽。"
        )
    if index.listed:
        return (
            f"当前不能抽：这些池都不在名单里；把全称写进"
            f"「历史卡池 → {game_word}历史池名单」，"
            f"或把「{game_word}历史池开放范围」改成「全部」。"
        )
    return "当前不能抽：范围内没有可抽的历史池。"


def _drawable(index, entries, enabled: bool) -> list:
    """这一页真正能抽的池；抽法、沙盒行与配置提示都以此为准。"""
    return [entry for entry in entries if enabled and entry in index.entries]


def _foot(
    index,
    entries,
    game_word: str,
    *,
    enabled: bool,
    browse: bool,
) -> list[str]:
    """页尾：抽法只指向可抽池；没有可抽池时改给原因与配置键。"""
    drawable = _drawable(index, entries, enabled)
    lines = [""]
    if drawable:
        lines.append(f"抽法：/十连 {game_word} 历史 {drawable[0].name}")
    else:
        lines.append(_no_draw_line(index, enabled, game_word))
    if browse and enabled and index.listed and drawable:
        hidden = len(entries) - len(drawable)
        if hidden:
            lines.append(
                f"名单外 {hidden} 个：把全称写进「历史卡池 → {game_word}历史池名单」即可开放。"
            )
    return lines


def render_empty_year(
    index,
    year: int,
    game_word: str,
    category: str = "",
    *,
    browse: bool = False,
    enabled: bool = True,
) -> str:
    """这一年或这一类没有符合范围的池时的页面。

    Args:
        index: 游戏侧的历史索引，需有 `latest_year` / `warnings`。
        year: 玩家要看的年份。
        game_word: 指令里的游戏词。
        category: 类别名，空串表示没限定类别。
        browse: 按全部候选算，还是只按范围内可抽的算。
        enabled: 历史池总开关。关闭时不显示名单校验行。

    Returns:
        多行文本：标题、0 个、一句说明，以及最近一个有池的年份与指令示例。
    """
    tail = f" · {category}" if category else ""
    lines = [f"【历史卡池 · {game_word} · {year}{tail}】0 个"]
    lines.append("这一年没有符合范围的历史池。")
    latest = index.latest_year(category, browse=browse)
    if latest is not None:
        lines.append(f"最近有：/历史卡池 {game_word} {latest}{(' ' + category) if category else ''}")
    if enabled:
        line = warnings_line(getattr(index, "warnings", ()))
        if line:
            lines.append(line)
    return "\n".join(lines)


def render_page(
    index,
    year: int,
    *,
    game_word: str,
    order,
    sandbox: bool = False,
    browse: bool = False,
    enabled: bool = True,
    preview_limit: int = PREVIEW_LIMIT,
) -> str:
    """年份页。

    每组先列 `preview_limit` 条与总数，末尾给抽法、缩小范围与翻年。

    Args:
        index: 游戏侧的历史索引，需有 `by_year` / `years` / `listed` / `entries`。
        year: 要看的年份。
        game_word: 指令里的游戏词。
        order: 类别显示顺序。
        sandbox: 这人是否在沙盒里，决定页尾是否带沙盒状态。
        browse: 按全部候选算，还是只按范围内可抽的算。
        enabled: 历史池总开关，关着时只标注「仅查看」。
        preview_limit: 每组先列几条，由调用方从配置传入。

    Returns:
        多行文本。这一年一个池都没有时转给 `render_empty_year()`。
    """
    lines = [
        _head(index, year, game_word, browse=browse, enabled=enabled),
        DIVIDER,
    ]
    shown_any = False
    for category in order:
        entries = index.by_year(year, category, browse=browse)
        if not entries:
            continue
        shown_any = True
        lines.append(f"{category} {len(entries)}")
        for entry in entries[:preview_limit]:
            lines.append(_line(entry, _state(index, entry, enabled)))
        if len(entries) > preview_limit:
            lines.append(f" …（只列前 {preview_limit}）")
    if not shown_any:
        return render_empty_year(index, year, game_word, browse=browse, enabled=enabled)

    visible = index.by_year(year, browse=browse)
    drawable = _drawable(index, visible, enabled)
    lines.extend(_foot(index, visible, game_word, enabled=enabled, browse=browse))
    lines.append(f"看全某一类：/历史卡池 {game_word} {year} {order[0]}")
    older = [item for item in index.years(browse=browse) if item < year]
    older_line = f"上一年：/历史卡池 {game_word} {older[0]}" if older else "上一年：没有了"
    foot = (
        older_line + " ｜ " + render_sandbox_state(sandbox, game_word)
        if drawable
        else older_line
    )
    lines.append(foot)
    if enabled:
        line = warnings_line(getattr(index, "warnings", ()))
        if line:
            lines.append(line)
    return "\n".join(lines)


def render_category(
    index,
    year: int,
    category: str,
    *,
    game_word: str,
    sandbox: bool = False,
    browse: bool = False,
    enabled: bool = True,
    category_limit: int = CATEGORY_LIMIT,
) -> str:
    """类别页：该年该类全部，最多 `category_limit` 条。

    Args:
        index: 游戏侧的历史索引。
        year: 要看的年份。
        category: 类别名。
        game_word: 指令里的游戏词。
        sandbox: 这人是否在沙盒里。
        browse: 按全部候选算，还是只按范围内可抽的算。
        enabled: 历史池总开关。
        category_limit: 最多列几条，由调用方从配置传入。

    Returns:
        多行文本；该类为空时转给 `render_empty_year()`。
    """
    entries = index.by_year(year, category, browse=browse)
    if not entries:
        return render_empty_year(
            index, year, game_word, category, browse=browse, enabled=enabled
        )
    lines = [
        _head(index, year, game_word, category, browse=browse, enabled=enabled),
        DIVIDER,
    ]
    for entry in entries[:category_limit]:
        lines.append(_line(entry, _state(index, entry, enabled)))
    if len(entries) > category_limit:
        lines.append(f"还有 {len(entries) - category_limit} 条未显示")
    drawable = _drawable(index, entries, enabled)
    lines.extend(_foot(index, entries, game_word, enabled=enabled, browse=browse))
    lines.append(f"回年份页：/历史卡池 {game_word} {year}")
    if drawable:
        lines.append(render_sandbox_state(sandbox, game_word))
    if enabled:
        line = warnings_line(getattr(index, "warnings", ()))
        if line:
            lines.append(line)
    return "\n".join(lines)


def parse_args(
    words,
    index,
    *,
    aliases,
    usage: str,
    empty_hint: str,
    browse: bool = False,
) -> tuple[int | None, str, str]:
    """读玩家写的 `[年份] [类别]`，顺序随玩家。

    年份写 `20xx`，类别走各游戏的别名表；两者都不写就落今年的页，今年没池再退到最近一个有池
    的年份——历史池的年份分布稀疏，让人先看到空页没有意义。

    Args:
        words: 去掉游戏词与「历史」之后的词序列。
        index: 游戏侧的历史索引，需有 `eligible` / `entries` / `latest_year` / `by_year`。
        aliases: 类别别名表，别名词 → 类别名。
        usage: 用法提示，拼进「不认识这个词」的回报里。
        empty_hint: 一个候选池都没有时的说法。
        browse: 按全部候选算；True 时名单为空也不会把目录变成「没有可抽的池」。

    Returns:
        `(年份, 类别, 问题)`。问题非空即应直接回报给玩家，此时年份为 None。
    """
    year = None
    category = ""
    for word in words:
        text = str(word).strip()
        if re.fullmatch(r"20\d{2}", text):
            year = int(text)
            continue
        mapped = aliases.get(text)
        if mapped:
            category = mapped
            continue
        return None, "", f"不认识「{text}」。用法：{usage}"

    source = index.eligible if browse else index.entries
    if not source:
        return None, "", empty_hint

    if year is None:
        year = index.latest_year(category, browse=browse) if category else datetime.now(CST).year
        if not category and not index.by_year(year, browse=browse):
            year = index.latest_year(browse=browse)
    if year is None:
        return None, "", "这几类里没有可抽的历史池。"
    return year, category, ""
