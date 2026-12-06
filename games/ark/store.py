"""方舟的存档：五张记方舟机制的表与它们的读写。

在 `core/store.py` 的通用表（`meta` / `users` / `inventory`）之上，方舟还要记这些：

- `pity`：按池类分组的 6★ 水位（软保底从 51 抽起算，见 `pool_rules.json`）；
- `pool_state`：本池抽了几次、前 N 抽保底是否已达成；
- `pool_select`：选调两个门槛的「已用」与 150 档锁定的人；
- `limited_state`：限定/联动的契约份数、300 井领取标记、联动保底计数；
- `pool_choice`：中坚/定向甄选的自选名单（提交即锁）。

这五张表的列名就是方舟机制本身（`select150_used`、`linkage_miss`、`well_claimed`），
换游戏必然要换表，所以它们跟着方舟模块走。`Store` 继承 core 的句柄，调用方拿到的仍然是
「一个存档」：通用读写直接用父类，方舟的账用这里的方法。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from ...core.store import Store as CoreStore
from ...core.store import table_names as _core_table_names

# 建表语句用 IF NOT EXISTS，重复调用是幂等的，插件重载时可以直接再跑一遍。
_SCHEMA: tuple[str, ...] = (
    # six_counter = 连续未出 6★ 的次数。03 阶段 group_key 只有一个占位值，
    # 04 接入 pity_groups.json 后同一用户会同时存在多行。
    """
    CREATE TABLE IF NOT EXISTS pity (
        uid         TEXT    NOT NULL,
        platform    TEXT    NOT NULL,
        group_key   TEXT    NOT NULL,
        six_counter INTEGER NOT NULL DEFAULT 0 CHECK (six_counter >= 0),
        PRIMARY KEY (uid, platform, group_key)
    )
    """,
    # pulls 是「这个池抽了几次」，与水位不同：水位按池类分组，池内计数只属于本池。
    """
    CREATE TABLE IF NOT EXISTS pool_state (
        uid         TEXT    NOT NULL,
        platform    TEXT    NOT NULL,
        pool_id     TEXT    NOT NULL,
        pulls       INTEGER NOT NULL DEFAULT 0 CHECK (pulls >= 0),
        first10_hit INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (uid, platform, pool_id)
    )
    """,
    # 选调进度：一行对应一个池，换期天然从零开始——官方池 id 不复用，所以不清表
    # 也不会串期。两个门槛的「已用」只进不退（写入取 MAX）：一次没命中的批次不能把之前的记录
    # 擦掉，否则这个门槛会反复生效，等于每 50 抽白送一个 UP。
    # `target6_locked` 存 150 档锁定的 char_id，300 档据此避开同一人；空串表示还没锁过人。
    # `up_miss_counter` 是「限时定向选调」（限时连续 150）的计数，issue 14 才写，这里先建列免得改表。
    """
    CREATE TABLE IF NOT EXISTS pool_select (
        uid            TEXT    NOT NULL,
        platform       TEXT    NOT NULL,
        pool_id        TEXT    NOT NULL,
        up_miss_counter INTEGER NOT NULL DEFAULT 0 CHECK (up_miss_counter >= 0),
        select150_used INTEGER NOT NULL DEFAULT 0,
        select300_used INTEGER NOT NULL DEFAULT 0,
        target6_locked TEXT    NOT NULL DEFAULT '',
        PRIMARY KEY (uid, platform, pool_id)
    )
    """,
    # 限定/联动专有的池级计数。与 pool_select 分开是因为它们属于不同池型：一张表里塞
    # 「选调档位」与「契约份数」，读写时都得先判断这一池到底用哪一半。
    # `contracts` 记录「寻访数据契约」的份数，按抽数累加；池结束时整行删掉（等价于归零），
    # 因为池 id 不复用，删行不会误伤下一期。
    # `well_claimed` 是「限定池 300 井」的「已赠送」标记，只进不退——取 MAX 而不是覆盖，
    # 否则一次没跨过 300 的批次会把它擦掉，同一期能反复领。
    # `linkage_miss` 是「联动寻访」新代的连续未出 UP 抽数，**直接覆盖**（它会归零）；
    # `linkage_used` 是旧代「前 N 抽必得」已达成，`up5_obtained` 是本池已获得 UP 5★，
    # 两个都只进不退。
    """
    CREATE TABLE IF NOT EXISTS limited_state (
        uid           TEXT    NOT NULL,
        platform      TEXT    NOT NULL,
        pool_id       TEXT    NOT NULL,
        contracts     INTEGER NOT NULL DEFAULT 0 CHECK (contracts >= 0),
        well_claimed  INTEGER NOT NULL DEFAULT 0,
        linkage_miss  INTEGER NOT NULL DEFAULT 0 CHECK (linkage_miss >= 0),
        linkage_used  INTEGER NOT NULL DEFAULT 0,
        up5_obtained  INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (uid, platform, pool_id)
    )
    """,
    # 自选池锁定的名单。与 pool_select 分开：那张表记的是会归零的阈值计数，
    # 这张表是一次性名单（提交即锁、不可改），两者生命周期与读写语义都不同。
    # `six_ids` / `five_ids` 是逗号分隔的 char_id，顺序即官方 dynMeta 原序——
    # 存在一个字段里而不是建两张表，是因为它们永远一起读、一起写、一起删。
    """
    CREATE TABLE IF NOT EXISTS pool_choice (
        uid       TEXT NOT NULL,
        platform  TEXT NOT NULL,
        pool_id   TEXT NOT NULL,
        six_ids   TEXT NOT NULL DEFAULT '',
        five_ids  TEXT NOT NULL DEFAULT '',
        locked_at TEXT NOT NULL,
        PRIMARY KEY (uid, platform, pool_id)
    )
    """,
)


def table_names() -> tuple[str, ...]:
    """这份存档的全部表名。

    Returns:
        元组，core 的三张表加方舟的五张表。

    自检与测试拿它核对「声明的表」与「库里真建出来的表」，所以必须与 `Store.ensure_schema()`
    实际建出的表一致。
    """
    return (*_core_table_names(), *_core_table_names(_SCHEMA))


def _split_ids(raw: Any) -> tuple[str, ...]:
    """把逗号串拆回 id 元组。

    Args:
        raw: 数据库里的逗号分隔字段，可为 None。

    Returns:
        id 元组。空串给空元组，不产生 `[""]` 这种幽灵 id。
    """
    text = str(raw or "").strip()
    return tuple(part for part in (item.strip() for item in text.split(",")) if part)


@dataclass(frozen=True)
class PullState:
    """抽卡前要读的全部计数。用户没建档时全为 0，而不是抛异常。

    Args:
        tickets: 可用抽数。
        six_counter: 6★ 水位。
        pool_pulls: 本池累计抽数。
        first10_hit: 本池的 5★ 保底是否已经达成。
        select_used: 各档选调是否用过，顺序与 `pool_rules.json` 的阈值表对齐。
        select_locked: 已锁定的干员 id。
        up_miss: 连续未出 UP 的抽数。
        contracts: 寻访数据契约份数。
        well_claimed: 本池的井是否已领。
        linkage_miss: 联动保底连续未出 UP 的抽数。
        linkage_used: 联动保底的旧代是否已达成。
        up5_obtained: 联动 UP 5★ 是否已获得。

    `select_used[0]` 是 150 档，`select_locked` 是 150 档锁过的那名干员——300 档靠它避开
    同一人。`up_miss` 只有累计口径之外的限时单 UP 池会读到非 0。
    """

    tickets: int = 0
    six_counter: int = 0
    pool_pulls: int = 0
    first10_hit: bool = False
    select_used: tuple[bool, ...] = ()
    select_locked: str = ""
    up_miss: int = 0
    contracts: int = 0
    well_claimed: bool = False
    linkage_miss: int = 0
    linkage_used: bool = False
    up5_obtained: bool = False


@dataclass(frozen=True)
class LimitedDelta:
    """限定池与联动池在一批抽卡里产生的增量。

    Args:
        contracts: 本批新增的契约份数。
        well_claimed: 本批是否领到了井。
        gift_ids: 井赠送的干员 id。
        linkage_miss: 本批抽完之后的连续未出 UP 抽数。
        linkage_used: 旧代联动保底是否已达成。
        up5_obtained: 联动 UP 5★ 是否已获得。

    整个对象传 None 表示「这一池不记这些」，于是库里不会为普通池建一行 0 值——常驻池抽
    一百次也不该往 `limited_state` 里写东西。`contracts` 按抽数累加；三个「已达成」只进不退；
    `linkage_miss` 直接覆盖，因为它会在抽到 UP 时归零。`gift_ids` 单独入仓库，不参与「结果
    条数 == 扣的抽数」的校验——它本来就不是抽出来的。
    """

    contracts: int = 0
    well_claimed: bool = False
    gift_ids: tuple[str, ...] = ()
    linkage_miss: int = 0
    linkage_used: bool = False
    up5_obtained: bool = False


@dataclass(frozen=True)
class ExchangeResult:
    """一次契约兑换事务的结果。

    Args:
        ok: 是否兑换成功。
        reason: 失败原因；空串表示成功。
        contracts: 兑换之后的契约余额。
        count: 该干员兑换之后在库里的累计获得次数，展示层拿它算潜能。

    `reason` 取 `insufficient` 表示契约不够，`missing` 表示这一池压根没有契约行——池已结束
    被惰性清理，或者从没抽过。
    """

    ok: bool
    reason: str = ""
    contracts: int = 0
    count: int = 0


@dataclass(frozen=True)
class PullCommit:
    """一次抽卡事务的结果。

    Args:
        committed: 是否真的入账。
        tickets: 入账之后的余额；未入账时是**没有变动**的余额。
        counts: 本次涉及的干员在库里累计获得次数。同一干员在一批里抽到两次会记到 2。
    """

    committed: bool
    tickets: int
    counts: dict[str, int] = field(default_factory=dict)


class _Abort(Exception):
    """事务内主动回滚的哨兵，携带当时的真实余额。

    Args:
        tickets: 读到的余额。

    不对外暴露，调用方只看 `PullCommit.committed`。
    """

    def __init__(self, tickets: int):
        """记下余额。

        Args:
            tickets: 读到的余额。
        """
        super().__init__(str(tickets))
        self.tickets = tickets


class Store(CoreStore):
    """方舟的 `ark.db` 句柄。

    继承 core 的存档类而不是组合：调用方关心的是「这个用户的存档」，`get_user`、
    `change_tickets`、`inventory_of` 这些通用读写不该层层转手。方舟专有的表只在这里读写。
    """

    def ensure_schema(self) -> None:
        """建齐 core 与方舟的表。重复调用无副作用。"""
        super().ensure_schema()
        with self._session() as conn:
            for statement in _SCHEMA:
                conn.execute(statement)

    # ---- 抽卡 ------------------------------------------------------------
    #
    # 抽卡分两步：先 `read_pull_state` 读齐计数（用于判余额、算这一批的结果），
    # 再 `commit_pulls` 在一个事务里落库。两步之间余额可能被别人改掉，所以
    # commit 里的 UPDATE 自带 `tickets >= cost` 条件，扣不动就整批回滚。

    def pity_groups_of(self, uid: str, platform: str) -> dict[str, int]:
        """这个用户所有水位组及其计数。

        Returns:
            组键 → 6★ 水位。清理过期组时用来挑候选。
        """
        with self._session() as conn:
            rows = conn.execute(
                "SELECT group_key, six_counter FROM pity "
                "WHERE uid = ? AND platform = ? ORDER BY group_key",
                (uid, platform),
            ).fetchall()
        return {str(row["group_key"]): int(row["six_counter"]) for row in rows}

    def delete_pity_groups(
        self, uid: str, platform: str, group_keys: Iterable[str]
    ) -> int:
        """删掉指定的水位组。

        Args:
            uid: 用户 id。
            platform: 平台名。
            group_keys: 要删的组键。

        Returns:
            实际删掉的行数。空列表直接返回 0，不拼 `IN ()` 这种非法 SQL。
        """
        keys = [str(key) for key in group_keys]
        if not keys:
            return 0
        placeholders = ",".join("?" for _ in keys)
        with self._session() as conn:
            cursor = conn.execute(
                f"DELETE FROM pity WHERE uid = ? AND platform = ? "
                f"AND group_key IN ({placeholders})",
                (uid, platform, *keys),
            )
            return cursor.rowcount

    def read_pull_state(
        self, uid: str, platform: str, *, pool_id: str, group_key: str
    ) -> PullState:
        """读一次抽卡需要的全部计数。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_id: 池 id。
            group_key: 水位分组键。

        Returns:
            `PullState`。缺行按 0 处理——新用户的第一次抽卡没有存档。
        """
        with self._session() as conn:
            user = conn.execute(
                "SELECT tickets FROM users WHERE uid = ? AND platform = ?",
                (uid, platform),
            ).fetchone()
            pity = conn.execute(
                "SELECT six_counter FROM pity "
                "WHERE uid = ? AND platform = ? AND group_key = ?",
                (uid, platform, group_key),
            ).fetchone()
            pool = conn.execute(
                "SELECT pulls, first10_hit FROM pool_state "
                "WHERE uid = ? AND platform = ? AND pool_id = ?",
                (uid, platform, pool_id),
            ).fetchone()
            sel = conn.execute(
                "SELECT up_miss_counter, select150_used, select300_used, target6_locked "
                "FROM pool_select WHERE uid = ? AND platform = ? AND pool_id = ?",
                (uid, platform, pool_id),
            ).fetchone()
            lim = conn.execute(
                "SELECT contracts, well_claimed, linkage_miss, linkage_used, up5_obtained "
                "FROM limited_state WHERE uid = ? AND platform = ? AND pool_id = ?",
                (uid, platform, pool_id),
            ).fetchone()
        return PullState(
            tickets=int(user["tickets"]) if user else 0,
            six_counter=int(pity["six_counter"]) if pity else 0,
            pool_pulls=int(pool["pulls"]) if pool else 0,
            first10_hit=bool(pool["first10_hit"]) if pool else False,
            select_used=(
                (bool(sel["select150_used"]), bool(sel["select300_used"]))
                if sel
                else ()
            ),
            select_locked=str(sel["target6_locked"]) if sel else "",
            up_miss=int(sel["up_miss_counter"]) if sel else 0,
            contracts=int(lim["contracts"]) if lim else 0,
            well_claimed=bool(lim["well_claimed"]) if lim else False,
            linkage_miss=int(lim["linkage_miss"]) if lim else 0,
            linkage_used=bool(lim["linkage_used"]) if lim else False,
            up5_obtained=bool(lim["up5_obtained"]) if lim else False,
        )

    def limited_pool_ids(self, uid: str, platform: str) -> tuple[str, ...]:
        """这个用户名下已有 `limited_state` 行的池 id。

        Returns:
            池 id 元组，按 id 排序。

        给池结束的惰性结算用：调用方拿它和快照里的结束时间比对，只删真正过期的那几个。直接
        按时间拼一条 `DELETE … WHERE pool_id IN (几百个 id)` 也能做，但那要把 400 多个池 id 全
        变成 SQL 参数，而用户可能一个都没抽过。
        """
        with self._session() as conn:
            rows = conn.execute(
                "SELECT pool_id FROM limited_state WHERE uid = ? AND platform = ? "
                "ORDER BY pool_id",
                (uid, platform),
            ).fetchall()
        return tuple(str(row["pool_id"]) for row in rows)

    def delete_limited_pools(
        self, uid: str, platform: str, pool_ids: Iterable[str]
    ) -> int:
        """删掉这些池的 `limited_state` 行。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_ids: 要删的池 id。

        Returns:
            实际删掉的行数。空列表直接返回 0，不拼非法 SQL。

        池结束后剩余契约作废就靠这一步：池 id 不复用，删行之后这一期的契约再也读不回来，等价于
        归零，而不用维护一个「是否已作废」的标记。
        """
        keys = [str(key) for key in pool_ids]
        if not keys:
            return 0
        placeholders = ",".join("?" for _ in keys)
        with self._session() as conn:
            cursor = conn.execute(
                f"DELETE FROM limited_state WHERE uid = ? AND platform = ? "
                f"AND pool_id IN ({placeholders})",
                (uid, platform, *keys),
            )
            return cursor.rowcount

    # ---- 自选池---------------------------------------------------

    def choice_of(
        self, uid: str, platform: str, pool_id: str
    ) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
        """这一池已锁定的自选名单。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_id: 池 id。

        Returns:
            `(6★ id 元组, 5★ id 元组)`；没有行时返回 None。

        返回 None 而不是两个空元组：`()` 也可能是「配置里这一档本来就没有 5★」，两者在调用方
        的意思完全不同——前者要拦住抽卡，后者是正常的空档。
        """
        with self._session() as conn:
            row = conn.execute(
                "SELECT six_ids, five_ids FROM pool_choice "
                "WHERE uid = ? AND platform = ? AND pool_id = ?",
                (uid, platform, pool_id),
            ).fetchone()
        if row is None:
            return None
        return _split_ids(row["six_ids"]), _split_ids(row["five_ids"])

    def lock_choice(
        self,
        uid: str,
        platform: str,
        *,
        pool_id: str,
        six: Sequence[str],
        five: Sequence[str],
        when: str,
    ) -> bool:
        """写入锁定名单。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_id: 池 id。
            six: 锁定的 6★ id 序列，顺序即官方 `dynMeta` 原序。
            five: 锁定的 5★ id 序列。
            when: 锁定时刻，ISO 文本。

        Returns:
            真的写进去了返回 True；已有行时不覆盖，返回 False。

        官方文案是「选定后本次寻访不可变更」，因此提交即锁定。用「先查再写」也能做，但并发下
        会两边都以为自己是第一个；交给主键冲突判断，这条规则就只有一处实现。
        """
        with self._session() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO pool_choice "
                "(uid, platform, pool_id, six_ids, five_ids, locked_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (uid, platform, pool_id, ",".join(six), ",".join(five), when),
            )
            return cursor.rowcount > 0

    def choice_pool_ids(self, uid: str, platform: str) -> tuple[str, ...]:
        """这个用户名下已有自选记录的池 id。

        Returns:
            池 id 元组，按 id 排序。给惰性清理用，与 `limited_pool_ids` 同构。
        """
        with self._session() as conn:
            rows = conn.execute(
                "SELECT pool_id FROM pool_choice WHERE uid = ? AND platform = ? "
                "ORDER BY pool_id",
                (uid, platform),
            ).fetchall()
        return tuple(str(row["pool_id"]) for row in rows)

    def delete_choice_pools(
        self, uid: str, platform: str, pool_ids: Iterable[str]
    ) -> int:
        """删掉这些池的自选记录。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_ids: 要删的池 id。

        Returns:
            实际删掉的行数。池结束后调用，池 id 不复用，故删行即清空。
        """
        keys = [str(key) for key in pool_ids]
        if not keys:
            return 0
        placeholders = ",".join("?" for _ in keys)
        with self._session() as conn:
            cursor = conn.execute(
                f"DELETE FROM pool_choice WHERE uid = ? AND platform = ? "
                f"AND pool_id IN ({placeholders})",
                (uid, platform, *keys),
            )
            return cursor.rowcount

    def commit_pulls(
        self,
        uid: str,
        platform: str,
        *,
        pool_id: str,
        group_key: str,
        cost: int,
        six_counter: int,
        char_ids: Sequence[str],
        when: str,
        first10_hit: bool = False,
        select_used: tuple[bool, ...] = (),
        select_locked: str = "",
        up_miss: int = 0,
        limited: LimitedDelta | None = None,
        free: bool = False,
        ticket_uid: str | None = None,
    ) -> PullCommit:
        """把一批抽卡结果一次性落库：扣抽数、推进水位、累加仓库、记池内抽数、写选调与契约。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_id: 池 id。
            group_key: 水位分组键。
            cost: 本批抽数，必须为正。
            six_counter: 抽完之后的水位。
            char_ids: 本批抽出的干员 id，条数必须等于 `cost`。
            when: 入账时刻，ISO 文本。
            first10_hit: 本池的 5★ 保底是否已达成。
            select_used: 各档选调是否用过。
            select_locked: 已锁定的干员 id；空串表示本批没有新的锁定。
            up_miss: 本批抽完之后的连续未出 UP 抽数。
            limited: 限定池与联动池的增量；None 表示这一池不记这些。
            free: 免费抽，不扣抽数。
            ticket_uid: 抽数从谁的账上扣；None 表示扣 `uid` 自己的。

        Returns:
            `PullCommit`。要么这几件事全成立，要么一件都不成立：抽数不足、或 `char_ids` 的条数与
            `cost` 不一致时回滚，返回 `committed=False`。

        Raises:
            ValueError: `cost` 不为正，或结果条数与抽数不一致。
            sqlite3.Error: 库打不开等底层错误直接冒出去，由调用方提示用户——静默当成「没抽过」
                会让扣掉的抽数凭空消失。

        `first10_hit` 与两个选调门槛只进不退：库里已有真值时不写回假，否则一次「这批没出 5★」
        会擦掉之前达成的记录，保底就会重复触发。`up_miss` 相反，直接覆盖而不是取 MAX——它本来
        就会在抽到 UP 时归零，取最大会让计数只涨不落，保底从此再也攒不出来。`gift_ids`（井赠送）
        不过 `cost` 校验，但仍进仓库与 `counts`。

        `ticket_uid` 只有「隔离档 + 共用抽数」才与 `uid` 不同：结果进历史档，账从主档走。两者
        分开传而不是在库里认后缀——`#history` 是上层约定，存储层不该认识。
        """
        if cost <= 0:
            raise ValueError(f"抽数必须为正，收到 {cost}")
        if len(char_ids) != cost:
            raise ValueError(f"结果 {len(char_ids)} 条与抽数 {cost} 不一致，拒绝入账")
        payer = ticket_uid or uid
        gifts = tuple(limited.gift_ids) if limited is not None else ()
        try:
            with self._session() as conn:
                if not free:
                    cursor = conn.execute(
                        "UPDATE users SET tickets = tickets - ? "
                        "WHERE uid = ? AND platform = ? AND tickets >= ?",
                        (cost, payer, platform, cost),
                    )
                    if cursor.rowcount != 1:
                        row = conn.execute(
                            "SELECT tickets FROM users WHERE uid = ? AND platform = ?",
                            (payer, platform),
                        ).fetchone()
                        raise _Abort(int(row["tickets"]) if row else 0)

                conn.execute(
                    "INSERT INTO pity (uid, platform, group_key, six_counter) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(uid, platform, group_key) "
                    "DO UPDATE SET six_counter = excluded.six_counter",
                    (uid, platform, group_key, max(0, six_counter)),
                )
                conn.execute(
                    "INSERT INTO pool_state "
                    "(uid, platform, pool_id, pulls, first10_hit) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(uid, platform, pool_id) DO UPDATE SET "
                    "pulls = pulls + excluded.pulls, "
                    "first10_hit = MAX(first10_hit, excluded.first10_hit)",
                    (uid, platform, pool_id, cost, 1 if first10_hit else 0),
                )
                # 选调两个门槛只进不退；`target6_locked` 已有值时不让空串覆盖它——第二批抽卡
                # 传进来的 locked 可能还是空（这一批没触发），写回去会把 150 档锁的人忘了。
                # 连续计数（up_miss_counter）相反：它该跟着最新一批走，包括归零。
                conn.execute(
                    "INSERT INTO pool_select "
                    "(uid, platform, pool_id, up_miss_counter, select150_used, "
                    "select300_used, target6_locked) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(uid, platform, pool_id) DO UPDATE SET "
                    "up_miss_counter = excluded.up_miss_counter, "
                    "select150_used = MAX(select150_used, excluded.select150_used), "
                    "select300_used = MAX(select300_used, excluded.select300_used), "
                    "target6_locked = CASE WHEN excluded.target6_locked <> '' "
                    "THEN excluded.target6_locked ELSE target6_locked END",
                    (
                        uid,
                        platform,
                        pool_id,
                        max(0, up_miss),
                        1 if select_used and select_used[0] else 0,
                        1 if len(select_used) > 1 and select_used[1] else 0,
                        select_locked,
                    ),
                )
                for char_id in (*char_ids, *gifts):
                    conn.execute(
                        "INSERT INTO inventory (uid, platform, char_id, count, first_at) "
                        "VALUES (?, ?, ?, 1, ?) "
                        "ON CONFLICT(uid, platform, char_id) "
                        "DO UPDATE SET count = count + 1",
                        (uid, platform, char_id, when),
                    )

                if limited is not None:
                    # 契约累加；三个「已达成」只进不退；linkage_miss 直接覆盖（它会归零）。
                    conn.execute(
                        "INSERT INTO limited_state "
                        "(uid, platform, pool_id, contracts, well_claimed, "
                        "linkage_miss, linkage_used, up5_obtained) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(uid, platform, pool_id) DO UPDATE SET "
                        "contracts = contracts + excluded.contracts, "
                        "well_claimed = MAX(well_claimed, excluded.well_claimed), "
                        "linkage_miss = excluded.linkage_miss, "
                        "linkage_used = MAX(linkage_used, excluded.linkage_used), "
                        "up5_obtained = MAX(up5_obtained, excluded.up5_obtained)",
                        (
                            uid,
                            platform,
                            pool_id,
                            max(0, limited.contracts),
                            1 if limited.well_claimed else 0,
                            max(0, limited.linkage_miss),
                            1 if limited.linkage_used else 0,
                            1 if limited.up5_obtained else 0,
                        ),
                    )

                counts: dict[str, int] = {}
                for char_id in (*char_ids, *gifts):
                    row = conn.execute(
                        "SELECT count FROM inventory "
                        "WHERE uid = ? AND platform = ? AND char_id = ?",
                        (uid, platform, char_id),
                    ).fetchone()
                    if row is not None:
                        counts[char_id] = int(row["count"])
                after = conn.execute(
                    "SELECT tickets FROM users WHERE uid = ? AND platform = ?",
                    (payer, platform),
                ).fetchone()
                tickets_after = int(after["tickets"]) if after else 0
        except _Abort as abort:
            return PullCommit(committed=False, tickets=abort.tickets, counts={})
        return PullCommit(committed=True, tickets=tickets_after, counts=counts)

    def contracts_of(self, uid: str, platform: str, pool_id: str) -> int:
        """这一池的寻访数据契约份数。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_id: 池 id。

        Returns:
            份数；没有行时是 0，不抛异常。

        单独一个读法而不是复用 `read_pull_state`：兑换入口只需要契约数，顺带读余额、水位、选调
        进度纯属浪费，也容易让调用方误以为兑换会用到它们。
        """
        with self._session() as conn:
            row = conn.execute(
                "SELECT contracts FROM limited_state "
                "WHERE uid = ? AND platform = ? AND pool_id = ?",
                (uid, platform, pool_id),
            ).fetchone()
        return int(row["contracts"]) if row else 0

    def exchange_contracts(
        self, uid: str, platform: str, *, pool_id: str, cost: int, char_id: str, when: str
    ) -> ExchangeResult:
        """用一个档位的契约换一名干员。

        Args:
            uid: 用户 id。
            platform: 平台名。
            pool_id: 池 id。
            cost: 这一档的契约成本，必须为正。
            char_id: 换到的干员 id。
            when: 兑换时刻，ISO 文本。

        Returns:
            `ExchangeResult`。契约不够时 `reason` 为 `insufficient` 并带上当前余额，这一池没有契约
            行时 `reason` 为 `missing`。

        Raises:
            ValueError: `cost` 不为正。

        兑换只动两处：`limited_state.contracts` 减掉成本、`inventory` 加一次获得。刻意不推进水位、
        不写 `pool_state`、不产新契约——兑换不是抽卡，让它影响水位等于变相降低下一个 6★ 的门槛，
        而官方交换所并不改变寻访保底。

        `contracts >= cost` 写在 UPDATE 的 WHERE 里：先读再扣的话，两次并发兑换可能都读到「够用」，
        于是扣出负数，列上的 CHECK 会把它变成一条异常而不是一句提示。
        """
        if cost <= 0:
            raise ValueError(f"兑换成本必须为正，收到 {cost}")
        with self._session() as conn:
            cursor = conn.execute(
                "UPDATE limited_state SET contracts = contracts - ? "
                "WHERE uid = ? AND platform = ? AND pool_id = ? AND contracts >= ?",
                (cost, uid, platform, pool_id, cost),
            )
            if cursor.rowcount != 1:
                row = conn.execute(
                    "SELECT contracts FROM limited_state "
                    "WHERE uid = ? AND platform = ? AND pool_id = ?",
                    (uid, platform, pool_id),
                ).fetchone()
                if row is None:
                    return ExchangeResult(ok=False, reason="missing")
                return ExchangeResult(
                    ok=False, reason="insufficient", contracts=int(row["contracts"])
                )

            conn.execute(
                "INSERT INTO inventory (uid, platform, char_id, count, first_at) "
                "VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(uid, platform, char_id) DO UPDATE SET count = count + 1",
                (uid, platform, char_id, when),
            )
            count_row = conn.execute(
                "SELECT count FROM inventory "
                "WHERE uid = ? AND platform = ? AND char_id = ?",
                (uid, platform, char_id),
            ).fetchone()
            left = conn.execute(
                "SELECT contracts FROM limited_state "
                "WHERE uid = ? AND platform = ? AND pool_id = ?",
                (uid, platform, pool_id),
            ).fetchone()
        return ExchangeResult(
            ok=True,
            contracts=int(left["contracts"]) if left else 0,
            count=int(count_row["count"]) if count_row else 1,
        )
