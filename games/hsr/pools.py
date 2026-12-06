"""星铁的卡池：角色活动、光锥活动、联动、常驻四种。

骨架（内部 id、开池、结束）继承 `core/pool.py`——「开池含、结束不含」四个游戏都一样，
不必各写一遍。池型、UP 名单、池名是星铁自己的语义，留在这里。

四种池的区别只在两处：**概率参数**（见 `engine.Params`）与**抽什么**。角色池抽角色、
光锥池抽光锥、群星两者各半；联动是「角色/光锥」两套规则各自独立保底。

卡池数据随包（`resources/hsr/pools.json`），由 `tools/build_hsr_data.py` 从 B站 wiki 抓。
`pool_id` 带池型前缀（`char-067-1` / `cone-067-1` / `standard`），官方不复用期数，
所以池过期也不清表；三 UP 的复刻合集会拆成 `-1/-2/-3` 三张单 UP 池，与游戏里一致。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from ...core.pool import PoolBase
from .roster import Item

KIND_CHARACTER = "character"
KIND_LIGHT_CONE = "light_cone"
KIND_STANDARD = "standard"
KIND_COLLAB_CHARACTER = "collab_character"
KIND_COLLAB_LIGHT_CONE = "collab_light_cone"

KINDS = (
    KIND_CHARACTER,
    KIND_LIGHT_CONE,
    KIND_COLLAB_CHARACTER,
    KIND_COLLAB_LIGHT_CONE,
    KIND_STANDARD,
)
CONE_KINDS = frozenset({KIND_LIGHT_CONE, KIND_COLLAB_LIGHT_CONE})
CHARACTER_KINDS = frozenset({KIND_CHARACTER, KIND_COLLAB_CHARACTER})


@dataclass(frozen=True)
class Scope:
    """选池作用域：一组池型，外加可选的「是不是新 UP」。

    `featured` 为 None 表示不看这个标记（「角色」「光锥」这类泛指），True / False 则把范围收到
    「当期新池」或「复刻池」——这两者在数据里只差 `featured` 一个字段。

    Args:
        label: 对外的叫法，回显给玩家。
        kinds: 覆盖的池型集合。
        hint: 帮助文案里的说明。
        featured: 是否只收新 UP 池；None 表示不限。
    """

    label: str
    kinds: frozenset[str]
    hint: str = ""
    featured: bool | None = None

    def covers(self, pool: "Pool") -> bool:
        """这个池在不在作用域里。

        Args:
            pool: 待判定的池。

        Returns:
            池型在内，且 `featured` 不限或与池一致时返回 True。
        """
        if pool.kind not in self.kinds:
            return False
        return self.featured is None or pool.featured is self.featured


# 池型关键词。玩家写 `/十连 星铁 光锥` 与写池名是同一个意思；只认**完全相等**（且必须在
# 最前面），不做模糊匹配，免得「联动」这种词把某个池名里恰好带这两个字的池也吸进来。
SCOPES: dict[str, Scope] = {
    "限定": Scope("限定", frozenset({KIND_CHARACTER}), "当期的新角色跃迁", featured=True),
    "复刻": Scope("复刻", frozenset({KIND_CHARACTER}), "复刻的角色跃迁", featured=False),
    "角色": Scope("角色", CHARACTER_KINDS, "角色活动跃迁与联动角色跃迁"),
    "光锥": Scope("光锥", CONE_KINDS, "光锥活动跃迁与联动光锥跃迁"),
    # 「联动」默认指联动角色池——群里问「抽联动」十次有九次是要角色；
    # 要抽联动光锥写全「联动光锥」，或者先写「光锥」再写光锥名。
    "联动": Scope("联动", frozenset({KIND_COLLAB_CHARACTER}), "联动角色跃迁"),
    "联动角色": Scope("联动角色", frozenset({KIND_COLLAB_CHARACTER}), "联动角色跃迁"),
    "联动光锥": Scope(
        "联动光锥", frozenset({KIND_COLLAB_LIGHT_CONE}), "光锥联动跃迁"
    ),
    "常驻": Scope("常驻", frozenset({KIND_STANDARD}), "群星跃迁"),
    "群星": Scope("群星", frozenset({KIND_STANDARD}), "群星跃迁"),
}

# 不带任何词时抽什么：**当期限定**。限定池没开就报错，不退化到常驻或复刻——
# 玩家发 `/十连 星铁` 的意思永远是「抽这一期的新角色」，不是「随便抽一个」。
DEFAULT_SCOPE = "限定"


@dataclass(frozen=True)
class Pool(PoolBase):
    """一期跃迁。

    `kind` 决定概率参数与候选来源；`permanent` 为真的常开池（群星、长期开放的联动）用一个
    远期的 `end_time` 占位，文案上不显示起止。

    Args:
        kind: 池型，`KINDS` 之一。
        name: 池名。
        series: 复刻合集名，拆开的三张池仍可用合集名一起搜到。
        up5: 5★ UP 名单，活动池恰好一人，常驻池为空。
        up4: 4★ UP 名单，最多三人。
        featured: 是否「新角色 / 新光锥」那一张。`限定` 作用域只收它；同作用域有多张时也优先它。
        permanent: 是否常开池。
        owner: 光锥池的持有角色，让玩家能写角色名选光锥池；角色池与常驻池为 None。
    """

    kind: str = KIND_CHARACTER
    name: str = ""
    series: str = ""
    up5: tuple[Item, ...] = ()
    up4: tuple[Item, ...] = ()
    # 「新角色 / 新光锥」那一张（wiki 的卡池类型 1）。`限定` 作用域就是它；同一作用域里
    # 有多张时也优先它——这是本插件唯一「替玩家选」的地方，规则写在帮助里。
    featured: bool = False
    permanent: bool = False
    # 光锥池的持有角色（专属光锥的主人）。只有光锥池有，由抓取时按「同期同号」配好，
    # 让玩家能写角色名选光锥池。角色池、常驻池一律为 None。
    owner: Item | None = None

    @property
    def up5_ids(self) -> tuple[str, ...]:
        """5★ UP 的 id 元组。"""
        return tuple(item.item_id for item in self.up5)

    @property
    def up4_ids(self) -> tuple[str, ...]:
        """4★ UP 的 id 元组。"""
        return tuple(item.item_id for item in self.up4)


def _parse_items(raw: Any, rarity: int) -> tuple[Item, ...]:
    """把一段 UP 名单解析成 `Item`，星级由调用方给。"""
    items: list[Item] = []
    for row in raw or ():
        items.append(
            Item(item_id=str(row["id"]), name=str(row["name"]), rarity=rarity)
        )
    return tuple(items)


def _parse_owner(raw: Any) -> Item | None:
    """光锥池的持有角色。缺字段或写坏了都当没有：这条只是便利，不该让整池作废。"""
    if not isinstance(raw, Mapping):
        return None
    item_id = str(raw.get("id") or "").strip()
    name = str(raw.get("name") or "").strip()
    if not item_id or not name:
        return None
    return Item(item_id=item_id, name=name, rarity=5)


def parse_pools(payload: Mapping[str, Any]) -> tuple[Pool, ...]:
    """从卡池快照解析，按开池时间倒序。

    Args:
        payload: `pools.json` 的内容，`pools` 段是池列表。

    Returns:
        池元组，新池在前。单条脏数据（池型不认识、UP 人数不对、缺时间）只丢这一条；
        活动池必须恰好 1 个 5★ UP，4★ UP 不超过 3 个；常驻池按规则清空 UP 名单。
    """
    pools: list[Pool] = []
    for raw in payload.get("pools") or ():
        try:
            kind = str(raw.get("kind") or KIND_CHARACTER)
            if kind not in KINDS:
                continue
            up5 = _parse_items(raw.get("up5"), 5)
            up4 = _parse_items(raw.get("up4"), 4)
            if kind == KIND_STANDARD:
                up5, up4 = (), ()
            elif len(up5) != 1:
                continue
            if len(up4) > 3:
                continue
            pools.append(
                Pool(
                    pool_id=str(raw["pool_id"]),
                    open_time=int(raw["start_time"]),
                    end_time=int(raw["end_time"]),
                    kind=kind,
                    name=str(raw.get("name") or (up5[0].name if up5 else "未命名")),
                    series=str(raw.get("series") or ""),
                    up5=up5,
                    up4=up4,
                    featured=bool(raw.get("featured")),
                    permanent=bool(raw.get("permanent")),
                    owner=_parse_owner(raw.get("owner")),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    pools.sort(key=lambda pool: (pool.open_time, pool.pool_id), reverse=True)
    return tuple(pools)


def load_pools(path: Path | str) -> tuple[Pool, ...]:
    """读卡池快照。

    Args:
        path: `pools.json` 的路径。

    Returns:
        池元组。

    Raises:
        FileNotFoundError: 文件不存在。
        ValueError: 不是合法 JSON。
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_pools(payload)


def usable_pools(pools: Sequence[Pool], now: int) -> tuple[Pool, ...]:
    """现在能抽的池。

    Args:
        pools: 全部池。
        now: 当前时刻，unix 秒（UTC）。

    Returns:
        限时池看窗口，常开池只要 `is_active` 成立就仍在其中。
    """
    return tuple(pool for pool in pools if pool.is_active(now))


@dataclass(frozen=True)
class PoolChoice:
    """「这一抽该用哪个池」的判定结果。

    `reason` 非空时 `pool` 为 None，取值四种：`none` 一张池都没开；`no_scope` 点名的那一类没开，
    不改抽别的类别；`unknown` 给了名字但范围内没匹配上，应列出候选；`ambiguous` 匹配到多张且
    没有唯一「新 UP」，应列出候选让玩家补字。

    Args:
        pool: 定到的池；没定到为 None。
        candidates: 供玩家挑的候选，不含已经结束的限时池。
        reason: 没定到的原因。
        scope: 作用域的对外叫法，文案用。
        query: 玩家写的那段名字，文案用。
    """

    pool: Pool | None
    candidates: tuple[Pool, ...] = ()
    reason: str = ""
    scope: str = ""
    query: str = ""

    @property
    def ok(self) -> bool:
        """是否定到了池。"""
        return self.pool is not None


# 常见同音写法 → 官方写法。只放「换成官方字之后不会和别的名字撞车」的几对：中文池名与
# UP 名里没有以「啊」为实义字的，所以把「啊」并到「阿」是安全的。加新的一对之前先想
# 一遍会不会让原本分得清的两个名字变成同一个。
_FOLD = (("啊", "阿"),)


def _norm(text: str) -> str:
    """比对用的归一化：去掉空格与分隔点，再抹平几个常见同音写法。"""
    text = text.replace(" ", "").replace("•", "").replace("·", "")
    for wrong, right in _FOLD:
        text = text.replace(wrong, right)
    return text


def _match(
    pools: Sequence[Pool], text: str, *, with_owner: bool = False
) -> tuple[Pool, ...]:
    """按池名、合集名、5★ UP 名依次找，光锥作用域里再多找一层「持有角色」。

    四层按从具体到概括排列。最后一层只在光锥作用域里开：全池乱找会把 `/十连 星铁 火花` 判成
    歧义——角色池与她的光锥池同时命中，而玩家写角色名想抽的永远是角色。
    """
    needle = _norm(text)
    if not needle:
        return ()
    hits = tuple(pool for pool in pools if needle in _norm(pool.name))
    if hits:
        return hits
    hits = tuple(pool for pool in pools if pool.series and needle in _norm(pool.series))
    if hits:
        return hits
    hits = tuple(
        pool for pool in pools if any(needle in _norm(item.name) for item in pool.up5)
    )
    if hits or not with_owner:
        return hits
    return tuple(
        pool
        for pool in pools
        if pool.owner is not None and needle in _norm(pool.owner.name)
    )


def _preferred(hits: Sequence[Pool]) -> Pool | None:
    """多张命中时能不能定下来：唯一一张「新 UP」池就用它，否则不猜。"""
    if len(hits) == 1:
        return hits[0]
    featured = [pool for pool in hits if pool.featured]
    return featured[0] if len(featured) == 1 else None


def _resolve(hits: Sequence[Pool], scope: str, query: str) -> PoolChoice:
    """在命中集合里定一张：唯一、或唯一「新 UP」就定，否则把候选交回去。"""
    chosen = _preferred(hits)
    if chosen is None:
        return PoolChoice(None, tuple(hits), "ambiguous", scope, query)
    return PoolChoice(chosen, tuple(hits), "", scope, query)


def _choose_by_name(usable: Sequence[Pool], name: str) -> PoolChoice:
    """没有关键词、只写了一个名字：限定优先，其次全池。

    前半句让 `/十连 星铁 阿哈` 落在本期新角色上——光锥「当第一声「阿哈」响起」里也有这两个字，
    一上来全池找会被判成歧义。后半句让 `Saber`、`银狼` 这种限定里没有的名字照样能用。
    """
    default = SCOPES[DEFAULT_SCOPE]
    hits = _match(tuple(pool for pool in usable if default.covers(pool)), name)
    if hits:
        return _resolve(hits, default.label, name)
    hits = _match(usable, name)
    if not hits:
        return PoolChoice(None, usable, "unknown", "", name)
    return _resolve(hits, "", name)


def choose_pool(pools: Sequence[Pool], now: int, query: str = "") -> PoolChoice:
    """挑一个池：`[/十连 星铁] [作用域] [池名 / 合集名 / UP 名]`。

    规则一句话：不写词等价于「限定」；写了关键词就只在该范围内按名字找；范围空了就报错。

    Args:
        pools: 全部池。
        now: 当前时刻，unix 秒（UTC）。
        query: 「星铁」之后玩家写的词。

    Returns:
        `PoolChoice`。四步判定：

        1. 第一个词恰好是池型关键词（`限定` / `复刻` / `角色` / `光锥` / `联动` / `联动光锥` /
           `常驻` / `群星`）时它就是作用域，其余算名字，名字只在这个作用域里找。`光锥` 里
           名字还可以写「谁的光锥」，`光锥 火花` 等价于 `光锥 花花世界迷人眼`；别的类别不认
           角色名，免得把角色池抢过去。
        2. 没有关键词也没有名字：作用域取 `限定`，即 `/十连 星铁` 等于 `/十连 星铁 限定`。
        3. 没有关键词但有名字：限定优先，其次全池。限定里没有才放开，是兜底而不是改写作用域。
        4. 作用域里一张池都没有时返回 `no_scope`，绝不改抽别的类别；带名字没匹配上返回
           `unknown`。
    """
    usable = usable_pools(pools, now)
    if not usable:
        return PoolChoice(None, (), "none")

    text = (query or "").strip()
    tokens = text.split()
    scope = SCOPES.get(tokens[0]) if tokens else None
    # 关键词后面那段才算名字。「真意之汇 拂晓之前」这种带空格的全名，`_norm` 之后与
    # 「真意之汇•拂晓之前」等价，所以这里只需要把词拼回去。
    name = " ".join(tokens[1:]) if scope is not None else text

    if scope is None and not name:
        # 什么都不写 ≡ 限定。
        scope = SCOPES[DEFAULT_SCOPE]

    if scope is None:
        return _choose_by_name(usable, name)

    scoped = tuple(pool for pool in usable if scope.covers(pool))
    if not scoped:
        # 关键词点名的那一类没开。**这里不退化**——「限定」没开就说没有，不去抽常驻。
        return PoolChoice(None, usable, "no_scope", scope.label)
    if not name:
        return _resolve(scoped, scope.label, "")

    hits = _match(scoped, name, with_owner=scope.kinds <= CONE_KINDS)
    if not hits:
        return PoolChoice(None, scoped, "unknown", scope.label, name)
    return _resolve(hits, scope.label, name)
