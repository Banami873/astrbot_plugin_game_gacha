"""卡池查询的文字呈现。

刻意不 import `core`：只靠传入对象自带的 `display_name` / `local_window` /
`remaining_text` 取信息，于是这里能在测试里单独跑，也方便以后换版式而不碰查询逻辑。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence

DIVIDER = "━" * 18

# 与 games/ark/pools.py 的 CATEGORY_ORDER 同值；单独写一份是为了不反向依赖查询层。
CATEGORY_ORDER: tuple[str, ...] = ("限定", "常驻", "限时", "中坚", "联动", "其他")


class PoolLike(Protocol):
    """渲染一个池所需的最小接口。

    渲染只调这三个成员，不关心它是不是 `games/ark/pools.py` 的 `Pool`——于是测试塞一个
    轻量对象也能跑，换版式也不用碰查询逻辑。
    """

    def local_window(self) -> tuple[str, str]:
        """起止时间的两段文本。

        Returns:
            `(开始, 结束)`，按游戏时区渲染。
        """
        ...

    def remaining_text(self, now: int) -> str:
        """剩余时间文案。

        Args:
            now: 当前时刻（Unix 时间戳）。

        Returns:
            形如「3 天 5 小时」；已结束时给「已结束」。
        """
        ...

    @property
    def display_name(self) -> str:
        """给人看的池名。

        Returns:
            不是内部 id 的显示名。
        """
        ...


class SnapshotLike(Protocol):
    """渲染卡池列表所需的最小接口。

    要求能按类别分组、给出快照时间，其余字段一概不问。
    """

    def grouped(self, now: int) -> dict[str, list[Any]]:
        """按类别分组的在开池。

        Args:
            now: 当前时刻（Unix 时间戳）。

        Returns:
            类别 → 池列表。
        """
        ...

    def fetched_text(self) -> str:
        """快照时间文案。

        Returns:
            形如 `11-15 10:07`；没有时间戳时给「时间未知」。
        """
        ...


class SigninLike(Protocol):
    """签到结果里渲染用到的字段。

    Args:
        already: 今天是否已经领过。
        tickets: 领完之后的抽数余额。
        gained: 本次领到几抽。
    """
    already: bool
    tickets: int
    gained: int


class AdjustLike(Protocol):
    """抽数修改结果里渲染用到的字段。

    Args:
        applied: 实际变动的抽数，可为负；0 表示没有变动。
        tickets: 变动之后的余额。
    """
    applied: int
    tickets: int


class DraftLike(Protocol):
    """一条抽取结果。渲染只用到星级、名字与 id（id 用来查潜能），不关心保底与选调字段。"""

    char_id: str
    name: str
    star: int


def render_newbie_notice(bonus: int) -> str:
    """首次建档时附在回复末尾的横幅。

    Args:
        bonus: 新人礼送的抽数。

    Returns:
        一行提示；调用方负责补前导换行。
    """
    return f"[新人礼] 首次使用，已发放 {bonus} 抽。"


def render_signin(result: SigninLike) -> str:
    """签到结果。

    Args:
        result: 签到结果对象。

    Returns:
        结果文案。重复签到按「今天已经领过了」写，不复述「失败」二字——用户只是忘了自己
        早上领过。
    """
    if result.already:
        return f"今天已经领过了，现在有 {result.tickets} 抽。"
    return f"签到成功：+{result.gained} 抽，现在有 {result.tickets} 抽。"


def render_adjust(result: AdjustLike, label: str, requested: int) -> str:
    """管理员改次数的回报。

    Args:
        result: 修改结果。
        label: 被改的是谁的抽数，写进正文。
        requested: 请求的变动值。

    Returns:
        结果文案。`applied` 与 `requested` 不同时必须写清差异，否则管理员会以为扣掉的抽数
        凭空消失了。
    """
    if result.applied == 0:
        tail = "" if requested == 0 else "（余额已经是 0，没有再扣）"
        return f"{label}的抽数没有变化{tail}，现在有 {result.tickets} 抽。"
    text = f"{label}的抽数 {result.applied:+d}，现在有 {result.tickets} 抽。"
    if result.applied != requested:
        text += f"\n（请求 {requested:+d}，余额不能为负，实际 {result.applied:+d}）"
    return text


def render_pool_list(
    snapshot: SnapshotLike,
    now: int,
    wanted: str | None = None,
    known_categories: Sequence[str] = CATEGORY_ORDER,
    up_text: Mapping[str, str] | None = None,
    boost_text: Mapping[str, str] | None = None,
    choice_text: Mapping[str, str] | None = None,
) -> str:
    """把当前可抽的卡池渲染成一段文本。

    Args:
        snapshot: 卡池快照。
        now: 当前时刻（Unix 时间戳）。
        wanted: 只显示这个类别；None 或「全部」表示不限。
        known_categories: 认得的类别，用于「当前有：…」那句提示。
        up_text: 池 id → 「UP 6★ A、B」；缺键表示这个池没拿到名单。
        boost_text: 池 id → 「往期 5 倍 A、B、C」，限定池剩余 30% 里加权的那三名往期限定。
        choice_text: 自选池的池 id → 自选状态那一行；其它池不传键。

    Returns:
        文本，一定以标题与快照时间开头；已结束的池不会出现，剩余时间不会是负数。

    `wanted` 是类别名而该类下没有在开的池时，明确说明并列出当前有池的类别，而不是悄悄显示
    全部——静默会让用户以为筛选生效了。缺键的池要明说「UP 名单未获取」，否则玩家会以为 UP
    概率没生效却说不清为什么。`boost_text` 与 `up_text` 分开传而不是拼成一行：两条信息各自
    独立，任何一条缺失都不该影响另一条显示。
    """
    grouped = snapshot.grouped(now)
    header = ["[明日方舟 · 当前卡池]", f"数据：{snapshot.fetched_text()} 快照", DIVIDER]
    up_text = up_text or {}
    boost_text = boost_text or {}

    if wanted and wanted != "全部":
        if wanted not in grouped:
            available = "、".join(name for name in known_categories if name in grouped)
            hint = f"当前有：{available}" if available else "当前没有进行中的卡池"
            return "\n".join(header + [f"没有「{wanted}」类别的进行中卡池。", hint])
        grouped = {wanted: grouped[wanted]}

    if not grouped:
        return "\n".join(header + ["当前没有进行中的卡池，数据可能未更新。"])

    blocks: list[str] = []
    for name, pools in grouped.items():
        lines = [f"【{name}】{len(pools)} 个"]
        for pool in pools:
            start, end = pool.local_window()
            remaining = pool.remaining_text(now)
            # 「长期开放」本身不是剩余时长，前面再挂个「剩」读起来不通。
            tail = remaining if remaining.startswith("长期开放") else f"剩 {remaining}"
            lines.append(f"· {pool.display_name}")
            lines.append(f"  {start} → {end} · {tail}")
            listing = up_text.get(getattr(pool, "pool_id", ""), "")
            lines.append(f"  {listing}" if listing else "  UP 名单未获取（按均分概率）")
            chosen = (choice_text or {}).get(getattr(pool, "pool_id", ""), "")
            if chosen:
                lines.append(f"  {chosen}")
            boosted = boost_text.get(getattr(pool, "pool_id", ""), "")
            if boosted:
                lines.append(f"  {boosted}")
        blocks.append("\n".join(lines))
    return "\n".join(header) + "\n" + "\n\n".join(blocks)


# ---- 抽卡结果 ------------------------------------------------------------

# 星级的通用写法：几星就几个 ★。单抽与十连共用，避免两处各写一套。
STAR_MARK = "★"

# 潜能上限。第 6 个重复之后不再往上加，但「又抽到一个」本身仍要显示出来。
MAX_POTENTIAL = 5

# 十连与单抽的标题分开：单抽只出一条，用「寻访结果」会显得空。
TITLE_SINGLE = "【寻访结果】"
TITLE_TEN = "【寻访结果 · 十连】"


def _potential_suffix(count: int) -> str:
    """重复获得时挂在名字后面的潜能标注。

    Args:
        count: 这个干员在库里的累计获得次数。

    Returns:
        「（潜能 3）」这样的后缀；第一次获得时返回空串。满潜之后仍显示重复获得，只是不再加数。
    """
    if count <= 1:
        return ""
    potential = min(count - 1, MAX_POTENTIAL)
    full = "，满潜" if count - 1 >= MAX_POTENTIAL else ""
    return f"（潜能 {potential}{full}）"


SELECT_MARK = "（选调）"


def _select_threshold(draft: object) -> int:
    """这一条是不是选调锁定的。

    Args:
        draft: 一条抽取结果，可为任何对象。

    Returns:
        命中的档位阈值；不是选调锁定的返回 0。

    用 `getattr` 而不是要求 `DraftLike` 带这个字段：文案层刻意不 import 抽卡层，测试里塞个
    `SimpleNamespace` 也该能渲染。
    """
    value = getattr(draft, "select_threshold", 0)
    return value if isinstance(value, int) and value > 0 else 0


def render_select_note(drafts: Sequence[object]) -> str:
    """选调生效时的单独一行说明。

    Args:
        drafts: 本批结果。

    Returns:
        形如「选调生效：150 抽档锁定 灰烬」；没有命中时返回空串，调用方据此不加空行。

    为什么单独一行而不是只靠行内那个「（选调）」：行内标记只说明这一抽被锁定，看不出是 150 档
    还是 300 档的保底用掉了。玩家下一次想知道「300 档还在不在」时，这一行才是答案。
    """
    hits = [draft for draft in drafts if _select_threshold(draft)]
    if not hits:
        return ""
    return " · ".join(
        f"选调生效：{_select_threshold(draft)} 抽档锁定 {getattr(draft, 'name', '')}"
        for draft in hits
    )


def _guarantee_label(draft: object) -> str:
    """这一条是不是被保底机制强制出来的。

    Args:
        draft: 一条抽取结果，可为任何对象。

    Returns:
        来源标签，如「联动保底」；不是保底产出时返回空串。

    与选调分开：选调只改 6★ 里是谁，联动保底连星级都改。两件事在文案上必须能分开，否则玩家
    会以为「抽到了 UP」和「保底给的 UP」是一回事。
    """
    value = getattr(draft, "guarantee", "")
    return value if isinstance(value, str) else ""


def render_guarantee_note(drafts: Sequence[object]) -> str:
    """保底生效时的单独一行说明。

    Args:
        drafts: 本批结果。

    Returns:
        形如「联动保底生效：灰烬」；没有命中时返回空串。

    行内标记只说「这一抽是保底给的」，看不出是哪种保底，也看不出这一批里有没有别的。
    """
    hits = [draft for draft in drafts if _guarantee_label(draft)]
    if not hits:
        return ""
    return " · ".join(
        f"{_guarantee_label(draft)}生效：{getattr(draft, 'name', '')}" for draft in hits
    )


def render_gift_note(gift: object | None) -> str:
    """300 井赠送那一行。

    Args:
        gift: 赠送的干员；None 表示本批没有赠送。

    Returns:
        说明文案；没有赠送时返回空串。

    礼物不在这批结果里（抽卡事务要求结果条数等于扣的抽数），也不在结果图上，所以这句是唯一
    告知途径。
    """
    if gift is None:
        return ""
    label = getattr(gift, "guarantee", "") or "300 井"
    return f"{label}：额外获得 {getattr(gift, 'name', '')}（已入库，不占抽数）"


def render_contract_line(contracts: int, expiry: str = "") -> str:
    """寻访数据契约那一行。

    Args:
        contracts: 契约份数。
        expiry: 失效时刻文案；非空时追加「将于 X 失效」。

    Returns:
        一行文案。

    单独一行而不是并进「剩余 N 抽」：契约按池作废，跟着池的结束时间走，和抽数余额是两回事，
    混在一行里读者会以为契约也跟着余额一起用。
    """
    line = f"寻访数据契约 {contracts} 份"
    if expiry:
        line += f" · 本池剩余不多，将于 {expiry} 失效"
    return line


def render_pulls(
    pool_name: str,
    drafts: Sequence[DraftLike],
    counts: Mapping[str, int],
    *,
    cost: int,
    tickets: int,
    six_counter: int | None = None,
    hard_pity: int = 99,
    up_missing: bool = False,
    contracts: int | None = None,
    contract_expiry: str = "",
    gift: object | None = None,
    choice_note: str = "",
) -> str:
    """一次抽取或一次十连的文字结果。

    Args:
        pool_name: 池名。
        drafts: 本批结果。
        counts: 干员 id → 库里的累计获得次数，用来算潜能；缺键时按「本次刚获得」处理。
        cost: 本批抽数。
        tickets: 剩余抽数。
        six_counter: 抽完之后的 6★ 水位；None 表示不显示距硬保底的距离。
        hard_pity: 6★ 硬保底抽数。
        up_missing: UP 名单是否缺失。
        contracts: 契约份数；None 表示本池不产契约，此时不出现契约行。
        contract_expiry: 契约失效时刻文案。
        gift: 井赠送的干员；None 表示没有。
        choice_note: 自选池的「本池自选：…」；非自选池传空串。

    Returns:
        完整结果文本，末尾一定带余额。

    星级按实际结果升序展示（低星在前，与游戏列表一致）。`up_missing` 为真时补一句「UP 名单
    未获取」：这一批按均分概率出，与公告不一致，不说明的话玩家会以为插件算错了概率。`contracts`
    传 0 会显示「0 份」，那只有限定池才会这样，且是真实状态（刚抽完刚好兑换过）。
    """
    title = TITLE_TEN if len(drafts) > 1 else TITLE_SINGLE
    lines = [f"{title}{pool_name}", DIVIDER]
    if choice_note:
        lines.append(choice_note)
    for draft in drafts:
        mark = STAR_MARK * max(1, min(6, draft.star))
        suffix = _potential_suffix(counts.get(draft.char_id, 1))
        if _select_threshold(draft):
            suffix += SELECT_MARK
        label = _guarantee_label(draft)
        if label:
            suffix += f"（{label}）"
        lines.append(f"{mark} {draft.name}{suffix}")
    lines.append(DIVIDER)

    star_counts: dict[int, int] = {}
    for draft in drafts:
        star_counts[draft.star] = star_counts.get(draft.star, 0) + 1
    summary = " · ".join(
        f"{star}★ {star_counts[star]}" for star in sorted(star_counts, reverse=True)
    )
    lines.append(f"{cost} 抽：{summary}")
    select_note = render_select_note(drafts)
    if select_note:
        lines.append(select_note)
    guarantee_note = render_guarantee_note(drafts)
    if guarantee_note:
        lines.append(guarantee_note)
    gift_note = render_gift_note(gift)
    if gift_note:
        lines.append(gift_note)
    tail = f"剩余 {tickets} 抽"
    if six_counter is not None:
        tail += f" · 距 6★ 硬保底还有 {max(1, hard_pity - six_counter)} 抽"
    lines.append(tail)
    if contracts is not None:
        lines.append(render_contract_line(contracts, contract_expiry))
    if up_missing:
        lines.append("（UP 名单未获取，本批按同星级均分概率）")
    return "\n".join(lines)


def render_pull_brief(
    pool_name: str,
    *,
    cost: int,
    tickets: int,
    six_counter: int | None = None,
    hard_pity: int = 99,
    up_missing: bool = False,
    select_note: str = "",
    guarantee_note: str = "",
    gift_note: str = "",
    contract_line: str = "",
    choice_note: str = "",
) -> str:
    """出图成功时配的那段文字。

    Args:
        pool_name: 池名。
        cost: 本批抽数。
        tickets: 剩余抽数。
        six_counter: 抽完之后的 6★ 水位；None 表示不显示距硬保底的距离。
        hard_pity: 6★ 硬保底抽数。
        up_missing: UP 名单是否缺失。
        select_note: 选调那几句。
        guarantee_note: 保底那几句。
        gift_note: 井赠送那一句。
        contract_line: 契约那一行。
        choice_note: 自选池的「本池自选：…」。

    Returns:
        一段文字。

    结果本身在图里，文字只补图上没有的信息：池名、剩余抽数、离硬保底还差多少，不重复列抽到了
    谁——那就和图的内容打架了。后五个参数对应的话图上都不画，是唯一的告知途径，命中时不能省。
    """
    lines = [f"【寻访结果】{pool_name} · {cost} 抽"]
    if choice_note:
        lines.append(choice_note)
    tail = f"剩余 {tickets} 抽"
    if six_counter is not None:
        tail += f" · 距 6★ 硬保底还有 {max(1, hard_pity - six_counter)} 抽"
    lines.append(tail)
    if select_note:
        lines.append(select_note)
    if guarantee_note:
        lines.append(guarantee_note)
    if gift_note:
        lines.append(gift_note)
    if contract_line:
        lines.append(contract_line)
    if up_missing:
        lines.append("（UP 名单未获取，本批按同星级均分概率）")
    return "\n".join(lines)


# ---- 契约兑换 ------------------------------------------------------------

def render_exchange_usage(contracts: int | None = None, *, history: str = "") -> str:
    """契约兑换的用法说明。

    Args:
        contracts: 当前持有的契约数；None 表示不报这一句。
        history: 历史池档期；非空时标题与用法都标「历史」，避免玩家拿现行池的写法去套。

    Returns:
        说明文本。
    """
    lines = [
        f"【寻访数据契约 · 历史 {history}】" if history else "【寻访数据契约 · 兑换】",
        (
            "用法：/兑换 方舟 历史 <卡池全称> <75|200|300> [干员名]"
            if history else "用法：/兑换 方舟 <75|200|300> [干员名]"
        ),
        DIVIDER,
        "· 75：换当期 5★ UP，不用写名字",
        "· 200：换本系列到年限的往期限定 6★，要写名字",
        "· 300：换本期 6★，要写名字",
        "兑换不推进水位、不产生新契约；契约随池结束作废。",
    ]
    if contracts is not None:
        lines.append(f"你当前有 {contracts} 份契约。")
    return "\n".join(lines)


def render_exchange_closed() -> str:
    """没有可兑换的限定池时说什么。

    Returns:
        说明文本。

    同时覆盖「从没抽过限定池」与「池已结束、契约刚被惰性清掉」两种情形——对用户来说结果
    一样：手上没有可用的契约。
    """
    return (
        "当前没有进行中的限定寻访，也就没有可用的契约。\n"
        "契约随池结束作废，下一期重新累积。"
    )


def render_exchange_ok(
    name: str, tier: int, contracts: int, count: int = 1, label: str = "",
    *, history: str = "",
) -> str:
    """兑换成功的文案。

    Args:
        name: 换到的干员名。
        tier: 档位，即成本份数。
        contracts: 兑换之后的契约余额。
        count: 该干员在库里的累计获得次数。
        label: 档位的人话说明，如「当期 5★ UP」。
        history: 历史池档期，写进标题让读者知道换的是哪一期的契约。

    Returns:
        结果文本。重复兑换同一人时挂潜能，写法与抽卡结果一致。只写数字 75 时玩家看不出这一档
        换的是什么，所以 `label` 不能省。
    """
    title = f"【契约兑换 · {tier}"
    if history:
        title += f" · 历史 {history}"
    head = f"{title}】{label}".rstrip()
    lines = [
        head,
        DIVIDER,
        f"获得 {name}{_potential_suffix(count)}",
        f"剩余寻访数据契约 {contracts} 份",
    ]
    return "\n".join(lines)


def render_exchange_insufficient(tier: int, have: int) -> str:
    """契约不够时说什么。

    Args:
        tier: 档位，即需要的份数。
        have: 当前持有的份数。

    Returns:
        文案，明确给出「需要多少、有多少」。
    """
    return (
        f"契约不够：这一档需要 {tier} 份，你有 {have} 份。\n"
        "契约只能从限定寻访累积，池结束后作废。"
    )


def render_exchange_unavailable(tier: int, reason: str) -> str:
    """这一档现在换不了时说什么。

    Args:
        tier: 档位。
        reason: 换不了的原因，如名单未获取、本系列还没人到年限。

    Returns:
        一行文案。
    """
    return f"{tier} 档现在换不了：{reason}。"


def render_exchange_candidates(
    tier: int,
    names: Sequence[str],
    *,
    label: str = "",
    estimated: Sequence[str] = (),
    query: str = "",
) -> str:
    """要求补名字时列出候选。

    Args:
        tier: 档位。
        names: 候选干员名。
        label: 档位的人话说明。
        estimated: 降价日靠估算的那几位。
        query: 用户写的名字；非空表示没对上一个或对上多个，要把原因说清。

    Returns:
        候选列表文本，末尾给一条可照抄的写法。

    `estimated` 不标出来，玩家会以为官方就是这个日期。只说「请补名字」会让人以为自己的输入被
    忽略了。
    """
    head = f"【契约兑换 · {tier}】{label}".rstrip()
    lines = [head, DIVIDER]
    if query:
        lines.append(f"没有唯一匹配「{query}」的目标，可选：")
    else:
        lines.append(f"候选 {len(names)} 名，在指令后面写上名字：")
    guessed = set(estimated)
    for name in names:
        lines.append(f"· {name}（按估算日期）" if name in guessed else f"· {name}")
    if names:
        lines.append(f"例：/兑换 方舟 {tier} {names[0]}")
    return "\n".join(lines)


# ---- 潜能仓库 ------------------------------------------------------------

def _warehouse_suffix(count: int) -> str:
    """仓库里挂在名字后面的潜能说明。

    Args:
        count: 这个干员在库里的累计获得次数。

    Returns:
        「潜能 3（获得 4 次）」这样的后缀；只获得过一次时返回空串。

    与抽卡结果里的 `_potential_suffix` 分开：那边是「这一抽又抽到一个」，说潜能就够；仓库是查阅，
    要连获得次数一起说，否则看不出离满潜还差几次。
    """
    if count <= 1:
        return ""
    potential = min(count - 1, MAX_POTENTIAL)
    full = "，满潜" if count - 1 >= MAX_POTENTIAL else ""
    return f"  潜能 {potential}（获得 {count} 次{full}）"


def _warehouse_header(stats: Mapping[int, int]) -> str:
    """仓库页眉统计。

    Args:
        stats: 星级 → 人数。

    Returns:
        形如「【潜能仓库】共 137 名 · 6★ 42 · 5★ 58」。按全量算，玩家据此判断要不要切档。
    """
    total = sum(stats.values())
    parts = [f"{star}★ {stats[star]}" for star in (6, 5, 4, 3, 2, 1) if stats.get(star)]
    return f"【潜能仓库】共 {total} 名" + (" · " + " · ".join(parts) if parts else "")


def _warehouse_menu(tab: str, stats: Mapping[int, int]) -> str:
    """仓库的档位菜单。

    Args:
        tab: 当前档位。
        stats: 星级 → 人数。

    Returns:
        菜单文本。只列有数据的档，但键不挪——`4` 永远是 4★。
    """
    parts = []
    for key, star in (("5", 5), ("4", 4), ("3", 3)):
        if stats.get(star):
            parts.append(f"回 {key} 看 {star}★")
    if tab != "0" and sum(stats.values()):
        parts.append("回 0 看全部")
    return " · ".join(parts)


def render_warehouse(
    page: Any,
    *,
    tab: str = "0",
    stats: Mapping[int, int] | None = None,
    adjusted_note: str = "",
) -> str:
    """潜能仓库的一页：页眉统计 + 行 + 页尾（页码、菜单、翻页提示）。

    Args:
        page: 一页数据，带 `entries` / `empty` / `number` / `total_pages` / `total`。
        tab: 当前档位；`0` 表示全部。
        stats: 全量星级计数；None 表示按本页估算。
        adjusted_note: 追加在页尾的额外说明。

    Returns:
        整页文本。

    空仓库不画表头——一屏「共 0 名」不如一句「还没抽到」有用。只有「全部」档才分段头：单星级
    档里段头是废话，还占掉一行。
    """
    counts = dict(stats or {})
    label = warehouse_tab_label(tab)
    if getattr(page, "empty", False) and not counts:
        return (
            "【潜能仓库】\n"
            "还没有获得任何干员。先 /单抽 或 /十连 抽几次，抽到的干员会自动入库。"
        )
    if getattr(page, "empty", False):
        lines = [_warehouse_header(counts), DIVIDER, f"这一档还没有干员。回 0 看全部。"]
        return "\n".join(lines)

    lines = [_warehouse_header(counts or _count_stars(page.entries)), DIVIDER]
    blocks: list[str] = []
    body: list[str] = []
    current: int | None = None
    for entry in page.entries:
        # 只有「全部」档才分段头：单星级档里段头是废话，还占掉一行。
        if tab == "0" and entry.star != current:
            if body:
                blocks.append("\n".join(body))
            current = entry.star
            body = [f"{entry.star}★" if entry.star else "星级未知"]
        body.append(f"· {entry.name}{_warehouse_suffix(entry.count)}")
    if body:
        blocks.append("\n".join(body))

    footer = []
    if page.total_pages > 1:
        footer.append(f"第 {page.number}/{page.total_pages} 页 · {label} {page.total} 名")
    else:
        footer.append(f"{label} {page.total} 名")
    menu = _warehouse_menu(tab, counts or _count_stars(page.entries))
    if menu:
        footer.append(menu)
    if adjusted_note:
        footer.append(adjusted_note)
    elif page.number < page.total_pages:
        footer.append("回「下一页」翻页，「退出」结束。")
    elif page.total_pages > 1:
        footer.append("已经是最后一页。「退出」结束。")

    return "\n".join(lines) + "\n" + "\n\n".join(blocks) + "\n\n" + "\n".join(footer)


def _count_stars(entries: Sequence[Any]) -> dict[int, int]:
    """按星级统计一批条目。

    Args:
        entries: 带 `star` 的条目。

    Returns:
        星级 → 个数。
    """
    counts: dict[int, int] = {}
    for entry in entries:
        counts[entry.star] = counts.get(entry.star, 0) + 1
    return counts


def warehouse_tab_label(tab: str) -> str:
    """档位的人话名。

    Args:
        tab: 档位键，`0` 表示全部。

    Returns:
        「6★」这样的标签；认不出的键返回「全部」。与 `warehouse.TAB_STARS` 同一张表，避开循环
        import 就在这里抄一份。
    """
    return {"6": "6★", "5": "5★", "4": "4★", "3": "3★"}.get(tab, "全部")


# ---- 自选池 --------------------------------------------------------------

def _choice_names(ids: Sequence[str], name_of: Any) -> str:
    """把 id 串成名字。

    Args:
        ids: 干员 id 序列。
        name_of: id → 名字的查询函数。

    Returns:
        「安洁莉娜、夜莺」；空名单给「（无）」，避免出现「6★ 」这种半句。
    """
    names = [name_of(char_id) for char_id in ids]
    return "、".join(names) if names else "（无）"


def choice_line(six: Sequence[str], five: Sequence[str], name_of: Any) -> str:
    """自选名单那一段的纯内容。

    Args:
        six: 选中的 6★ id。
        five: 选中的 5★ id。
        name_of: id → 名字的查询函数。

    Returns:
        「6★ A、B · 5★ C、D」。前缀由调用方加——列表用「自选」、结果页用「本池自选：」，两处
        措辞不同，把前缀写进这里就得再拆一次。
    """
    parts: list[str] = []
    if six:
        parts.append(f"6★ {_choice_names(six, name_of)}")
    if five:
        parts.append(f"5★ {_choice_names(five, name_of)}")
    return " · ".join(parts) if parts else "（无）"


def render_choice_candidates(
    choice: Any,
    name_of: Any,
    six: Sequence[str] = (),
    five: Sequence[str] = (),
) -> str:
    """列出可选的候选。

    Args:
        choice: 自选池对象，带 `title` / `slots_text` / `six_range` / `five_range` / `rule`。
        name_of: id → 名字的查询函数。
        six: 已选的 6★ id。
        five: 已选的 5★ id。

    Returns:
        候选列表文本。6★ 在前、5★ 在后，编号连续；已选的带 `*`。

    一行 3 个，不做列对齐——中文宽度不等，硬凑空格只会在手机上错位。
    """
    picked = set(six) | set(five)
    lines = [
        f"【{getattr(choice, 'title', '自选')} · 自选】本池要选 {choice.slots_text}",
        DIVIDER,
    ]
    for star, ids in ((6, choice.six_range), (5, choice.five_range)):
        if not ids:
            continue
        slots = choice.rule.slots(star)
        lines.append(f"{'★' * star}（选 {slots} 名，每人 {choice.rule.per_char(star):.2%}）")
        row: list[str] = []
        for offset, char_id in enumerate(ids, start=1):
            index = offset if star >= 6 else len(choice.six_range) + offset
            mark = "*" if char_id in picked else ""
            row.append(f"{index} {name_of(char_id)}{mark}")
            if len(row) == 3:
                lines.append("  " + " · ".join(row))
                row = []
        if row:
            lines.append("  " + " · ".join(row))
    if picked:
        lines.append("")
        lines.append(f"已选：{choice_line(six, five, name_of)}")
    lines.append("")
    lines.append(
        "回复序号或名字（可混用），如「3 7 13 14 15」；名额正好才会进入确认。"
        "带 * 的是已选。"
    )
    return "\n".join(lines)


def render_choice_preview(
    choice: Any, six: Sequence[str], five: Sequence[str], name_of: Any
) -> str:
    """提交名单之后的预览。

    Args:
        choice: 自选池对象。
        six: 选中的 6★ id。
        five: 选中的 5★ id。
        name_of: id → 名字的查询函数。

    Returns:
        预览文本。这里还没有写库，要等玩家回「确认」。
    """
    lines = [
        f"【{getattr(choice, 'title', '自选')} · 确认】",
        DIVIDER,
        "自选 " + choice_line(six, five, name_of),
        "",
        "确认后本池的 UP 不可变更（与游戏内一致）。",
        "回复「确认」锁定；回复「取消」放弃，或重新发一次名单。",
    ]
    return "\n".join(lines)


def render_choice_locked(
    choice: Any, six: Sequence[str], five: Sequence[str], name_of: Any
) -> str:
    """自选已锁定的文案。

    Args:
        choice: 自选池对象。
        six: 锁定的 6★ id。
        five: 锁定的 5★ id。
        name_of: id → 名字的查询函数。

    Returns:
        确认文本。
    """
    lines = [
        f"【{getattr(choice, 'title', '自选')} · 已锁定】",
        DIVIDER,
        "自选 " + choice_line(six, five, name_of),
        "本池自选已生效，寻访结果按此分配；本期不可变更。",
    ]
    return "\n".join(lines)


def render_choice_required(pool_name: str, choice: Any) -> str:
    """未自选就抽卡时的拦截文案。

    Args:
        pool_name: 池名。
        choice: 自选池对象，带 `slots_text` 与 `total`。

    Returns:
        拦截文本，含一条可照抄的指令。
    """
    return "\n".join(
        [
            f"「{pool_name}」需要先自选才能寻访。",
            f"本池要选 {choice.slots_text}，共 {choice.total} 名候选。",
            "发 /抽卡 方舟 自选 看候选并开始选择。",
        ]
    )


def render_choice_locked_already(choice: Any, name_of: Any, six: Sequence[str], five: Sequence[str]) -> str:
    """已锁定之后再次自选时的回复。

    Args:
        choice: 自选池对象。
        name_of: id → 名字的查询函数。
        six: 已锁定的 6★ id。
        five: 已锁定的 5★ id。

    Returns:
        回复文本，说明本期不可变更并列出已锁定的名单。
    """
    return "本池自选已锁定，不可变更。\n自选 " + choice_line(six, five, name_of)


def render_choice_problem(
    text: str, options: Sequence[str] = (), *, given: str = "", gap: str = "", example: str = ""
) -> str:
    """自选解析失败的文案，三句式：错在哪、你给了什么、一条可照抄的写法。

    Args:
        text: 错在哪。
        options: 名字能对上多个时列出这几个。
        given: 用户给的原文。
        gap: 还差什么，如名额不够。
        example: 可照抄的示例。

    Returns:
        文案。本轮失败一律不保留部分结果，玩家重发完整一条。
    """
    lines = [f"自选：{text}"]
    if given:
        lines.append(f"你给的是 {given}" + (f"；{gap}" if gap else ""))
    elif gap:
        lines.append(gap)
    if options:
        lines.append("这几个名字都能对上，补几个字区分：" + "、".join(options))
    if example:
        lines.append(f"例如：{example}")
    return "\n".join(lines)


def render_choice_usage() -> str:
    """没有进行中的自选池时说什么。

    Returns:
        说明文本。
    """
    return (
        "当前没有进行中的自选池（中坚甄选 / 定向甄选）。\n"
        "常规寻访不需要自选，直接 /单抽 或 /十连。"
    )


def render_pool_problem(
    reason: str,
    query: str,
    candidates: Sequence[PoolLike],
    now: int,
    known_categories: Sequence[str] = CATEGORY_ORDER,
) -> str:
    """定池失败时说什么。

    Args:
        reason: 失败原因，取值见 `games/ark/pools.py` 的 `CHOICE_*`。
        query: 用户输入里用于消歧的那一段。
        candidates: 要列给用户挑的池。
        now: 当前时刻（Unix 时间戳）。
        known_categories: 认得的类别。

    Returns:
        文案。每条都给出可执行的下一步（补字、换类别、或去查当前池），不只说「失败」。
    """
    if reason == "none_active":
        return "当前没有进行中的卡池，数据可能未更新。"
    if reason == "numeric":
        return (
            "本插件不使用卡池编号——池子结束后编号会顺延，抽错池就是这么来的。\n"
            "请用池名指定，例如：/单抽 限定 海渊"
        )

    listing = "\n".join(
        f"· {pool.display_name}（{pool.remaining_text(now)}）" for pool in candidates[:8]
    )
    if reason == "no_limited":
        # 不带词 = 抽限定。限定没开就停在这里，绝不退化成「最新的池子」。
        tail = f"当前进行中：\n{listing}\n" if listing else ""
        return (
            "现在没有限定池在开，也不会自动改抽常驻。\n"
            f"{tail}"
            "要抽别的带上类别：/十连 常驻 · /十连 限时 · /十连 中坚 · /十连 联动"
        )
    if reason == "no_category":
        # 「限定」把联动也算在内，得说清楚为什么两类都没有——否则玩家会以为联动被漏了。
        head = (
            "当前没有限定池在开，联动池也没开（写「限定」时联动也算在内）。"
            if query == "限定"
            else f"当前没有「{query}」类别的进行中卡池。"
        )
        tail = f"当前进行中：\n{listing}" if listing else "/卡池查询 看看现在有什么。"
        return f"{head}\n{tail}"

    if not candidates:
        return "没有匹配到进行中的卡池。"
    if reason == "no_match":
        return f"没有名称含「{query}」的进行中卡池。\n当前进行中：\n{listing}"
    return f"「{query}」匹配到 {len(candidates)} 个卡池，请补几个字再试：\n{listing}"
