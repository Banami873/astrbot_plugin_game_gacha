"""SQLite 存档的通用部分：连接、通用表、事务边界。

本模块只放与具体游戏无关的东西——`meta`（元数据）、`users`（抽数与签到）、
`inventory`（得到过什么），以及「一次事务要么全成立要么全不成立」这套原语。
抽卡涉及的「扣抽数 + 记水位 + 入仓库」必须落在同一个事务里，所以写库只走这里。

游戏自己的表不在这里：明日方舟的五张表（水位、池内计数、选调、限定/契约、自选名单）
在 `games/ark/store.py`，它继承本模块的 `Store` 加上自己的表与读写方法。
新增游戏时照此办理，core 不需要知道它记了哪些账。

所有表都以 `(uid, platform)` 为前缀。原先的表格只写了 `uid`，但 「用户隔离」要求同一个号在
不同平台是两个人；主键少了 platform 会让两边共用一份存档，这里以 「用户隔离」为准。

公开：Store、Transaction、adopt_legacy_db、table_names
不做什么：不认识任何一款游戏的表；不决定一次抽卡扣多少抽（那是经济模块的事）；不拼
文案。游戏要加自己的表，继承 `Store` 并覆写 `SCHEMA`，别改这里。
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from astrbot.api import logger

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

__all__ = ["Store", "Transaction", "adopt_legacy_db", "table_names"]

# 建表语句用 IF NOT EXISTS，重复调用是幂等的，插件重载时可以直接再跑一遍。
_SCHEMA: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    # 主键是 (uid, platform) 而不是 uid：同一个 QQ 号在 QQ 与 Telegram 上是两个人，
    # 用 uid 单主键会让两边共用一份抽数（同一个号在不同平台是两个人）。
    # tickets 带 CHECK：钳制逻辑在 SQL 里做（见 `change_tickets`），这里兜最后一道。
    """
    CREATE TABLE IF NOT EXISTS users (
        uid         TEXT    NOT NULL,
        platform    TEXT    NOT NULL,
        tickets     INTEGER NOT NULL DEFAULT 0 CHECK (tickets >= 0),
        created_at  TEXT    NOT NULL,
        last_signin TEXT,
        PRIMARY KEY (uid, platform)
    )
    """,
    # count 是累计获得次数，不封顶：潜能 = min(count - 1, 5) 是展示层的事，
    # 把上限写进库里会让「又抽到一个满潜的」变成静默丢弃。
    """
    CREATE TABLE IF NOT EXISTS inventory (
        uid       TEXT    NOT NULL,
        platform  TEXT    NOT NULL,
        char_id   TEXT    NOT NULL,
        count     INTEGER NOT NULL DEFAULT 1 CHECK (count >= 1),
        first_at  TEXT    NOT NULL,
        PRIMARY KEY (uid, platform, char_id)
    )
    """,
)


def table_names(schema: Sequence[str] = _SCHEMA) -> tuple[str, ...]:
    """`schema` 里声明了哪些表。

    只给自检与测试用：`tools/selfcheck.py` 拿它核对「声明的表」与「库里真建出来的表」。默认是
    core 自己的三张；游戏层把自己的建表语句传进来，核对整份存档。表数随功能增长，任何地方都
    不该写死 3 或 8。

    Args:
        schema: 建表语句序列，默认是 core 的三张表。

    Returns:
        表名元组，按语句出现顺序。
    """
    pattern = r"CREATE TABLE IF NOT EXISTS\s+(\w+)"
    return tuple(re.findall(pattern, "\n".join(schema), re.IGNORECASE))


def adopt_legacy_db(path: Path, legacy: Path) -> bool:
    """把旧名字的存档文件认到新名字下。

    游戏改过存档文件名时用：新文件不在、旧文件在，就把旧文件改名过去。只在启动装载时
    调一次，玩家数据一行不丢。两个都在时不动——那说明新文件已经在用，旧文件是残留。

    Args:
        path: 现在要用的存档路径。
        legacy: 旧名字的存档路径。

    Returns:
        真的搬了返回 True；不需要搬或搬不动返回 False。

    搬不动（权限、文件被占用）只返回 False，让调用方照常在新路径建库——比整个游戏装载
    失败要好，玩家会看到空档而不是「插件坏了」。
    """
    try:
        if path.exists() or not legacy.exists():
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        legacy.replace(path)
        return True
    except OSError as exc:
        logger.error(
            f"{_LOG} 旧存档 {legacy.name} 改名失败，将在 {path.name} 新建："
            f"{type(exc).__name__}: {exc}"
        )
        return False


class Transaction:
    """一次抽卡事务的句柄：扣抽数、入仓库、退出时核对条数。

    只做每个游戏都要的那一段——余额扣减与仓库累加。游戏自己的表（水位、契约、选调）用
    `conn` 写在同一个事务里：异常或条数对不上时一起回滚。

    给游戏模块用，不给指令层用；指令层拿到的应该是 `commit_pulls` 的结果对象。

    Args:
        conn: 事务内的 SQLite 连接。
        uid: 结果写谁的仓库。
        platform: 平台标识。
        cost: 本次抽数，用于退出时核对入库条数。
        when: 入账时刻，写进 `inventory.first_at`。
    """

    def __init__(
        self, conn: sqlite3.Connection, *, uid: str, platform: str, cost: int, when: str
    ):
        self.conn = conn
        self.uid = uid
        self.platform = platform
        self.cost = cost
        self.when = when
        # 扣款是否成功。失败时 `tickets` 是没动过的余额，调用方据此回报「抽数不够」。
        self.charged = False
        self.tickets = 0
        self.counts: dict[str, int] = {}
        self.added = 0

    def add_items(self, item_ids: Sequence[str]) -> dict[str, int]:
        """把这些 id 计入仓库。

        Args:
            item_ids: 本次抽到的物品 id，按抽卡顺序，允许重复。

        Returns:
            `{物品 id: 累计次数}`。同一件出现两次会记到 2。

        只负责入账与统计，不校验条数：校验在退出事务时统一做，调用方不必各自比较。
        """
        for item_id in item_ids:
            self.conn.execute(
                "INSERT INTO inventory (uid, platform, char_id, count, first_at) "
                "VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(uid, platform, char_id) DO UPDATE SET count = count + 1",
                (self.uid, self.platform, item_id, self.when),
            )
        self.added += len(item_ids)
        for item_id in item_ids:
            row = self.conn.execute(
                "SELECT count FROM inventory "
                "WHERE uid = ? AND platform = ? AND char_id = ?",
                (self.uid, self.platform, item_id),
            ).fetchone()
            if row is not None:
                self.counts[item_id] = int(row["count"])
        return self.counts


class Store:
    """一个存档库的句柄。

    连接不长期持有：本地 SQLite 开连接在亚毫秒级，而长期持仓会让插件重载时留下未关闭的文件
    句柄，Windows 上会锁住库文件。

    Args:
        db_path: 库文件路径。目录不存在时在首次连接时创建。
    """

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
    def _connect(self) -> sqlite3.Connection:
        """开一个连接，设好行工厂与 WAL。WAL 让读写不互相阻塞，进程被杀也不会留下损坏的库。"""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        # WAL 让读写不互相阻塞；抽卡是写密集但单用户的场景，够用且不怕进程被杀。
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        """一次事务：正常退出提交，异常回滚，无论如何关闭连接。"""
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        """建齐本版本需要的表。重复调用无副作用。

        Raises:
            sqlite3.Error: 库文件不可写。
        """
        with self._session() as conn:
            for statement in _SCHEMA:
                conn.execute(statement)

    def get_meta(self, key: str) -> str | None:
        """读一条元数据。

        Args:
            key: 元数据键。

        Returns:
            值字符串；不存在时返回 None，不抛异常。
        """
        with self._session() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        """写入或覆盖一条元数据。

        Args:
            key: 元数据键。
            value: 值，按字符串存。
        """
        with self._session() as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # ---- users ----------------------------------------------------------

    def get_user(self, uid: str, platform: str) -> dict[str, Any] | None:
        """读一个用户。

        Args:
            uid: 用户 id。
            platform: 平台标识。

        Returns:
            含 `uid` / `platform` / `tickets` / `created_at` / `last_signin` 的字典；
            不存在时返回 None。
        """
        with self._session() as conn:
            row = conn.execute(
                "SELECT uid, platform, tickets, created_at, last_signin "
                "FROM users WHERE uid = ? AND platform = ?",
                (uid, platform),
            ).fetchone()
        return dict(row) if row else None

    def insert_user(
        self, uid: str, platform: str, tickets: int, created_at: str
    ) -> bool:
        """建号并发放初始抽数。

        用 `INSERT OR IGNORE` 而不是先查后插：用户连点两下时两条指令会并发走到这里，先查后插会
        让两边都认为「还没建号」，从而各发一次新人礼。

        Args:
            uid: 用户 id。
            platform: 平台标识。
            tickets: 建号时发放的抽数。
            created_at: 建档时刻，格式见 `economy.now_iso()`。

        Returns:
            本次是否真的插入了。False 表示用户早已存在。
        """
        with self._session() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO users (uid, platform, tickets, created_at) "
                "VALUES (?, ?, ?, ?)",
                (uid, platform, tickets, created_at),
            )
            return cursor.rowcount == 1

    def try_signin(self, uid: str, platform: str, day: str, reward: int) -> tuple[bool, int]:
        """当天首次签到时加抽数并记日期。

        「今天签过没有」写在 UPDATE 的 WHERE 里，一条语句完成判定与写入：先读后写的话，同一用户
        并发两次签到可能都读到「没签过」，于是领到两份。

        Args:
            uid: 用户 id。
            platform: 平台标识。
            day: 当天日期 `YYYY-MM-DD`。
            reward: 签到抽数。

        Returns:
            `(是否签到成功, 签到后的余额)`；用户不存在时返回 `(False, 0)`，调用方应先建号。
        """
        with self._session() as conn:
            cursor = conn.execute(
                "UPDATE users SET tickets = tickets + ?, last_signin = ? "
                "WHERE uid = ? AND platform = ? "
                "AND (last_signin IS NULL OR last_signin <> ?)",
                (reward, day, uid, platform, day),
            )
            row = conn.execute(
                "SELECT tickets FROM users WHERE uid = ? AND platform = ?",
                (uid, platform),
            ).fetchone()
        if row is None:  # 用户不存在，调用方应先 ensure_user
            return False, 0
        return cursor.rowcount == 1, int(row["tickets"])

    def change_tickets(self, uid: str, platform: str, delta: int) -> tuple[int, int]:
        """加减抽数。

        余额不为负由 SQL 的 `MAX(0, ...)` 保证：扣 1000 而只有 5 抽时落到 0，实际改动量是 −5 而不是
        −1000，调用方据此回报才不会骗人。

        Args:
            uid: 用户 id。
            platform: 平台标识。
            delta: 改动量，正数加、负数减。

        Returns:
            `(实际改动量, 新余额)`；用户不存在时返回 `(0, 0)`。
        """
        with self._session() as conn:
            row = conn.execute(
                "SELECT tickets FROM users WHERE uid = ? AND platform = ?",
                (uid, platform),
            ).fetchone()
            if row is None:
                return 0, 0
            before = int(row["tickets"])
            conn.execute(
                "UPDATE users SET tickets = MAX(0, tickets + ?) "
                "WHERE uid = ? AND platform = ?",
                (delta, uid, platform),
            )
            after = conn.execute(
                "SELECT tickets FROM users WHERE uid = ? AND platform = ?",
                (uid, platform),
            ).fetchone()
        final = int(after["tickets"])
        return final - before, final

    def inventory_of(self, uid: str, platform: str) -> dict[str, int]:
        """整个仓库。

        Args:
            uid: 用户 id。
            platform: 平台标识。

        Returns:
            `{物品 id: 累计次数}`，按物品 id 排序。给 `/仓库` 与测试用。
        """
        with self._session() as conn:
            rows = conn.execute(
                "SELECT char_id, count FROM inventory "
                "WHERE uid = ? AND platform = ? ORDER BY char_id",
                (uid, platform),
            ).fetchall()
        return {str(row["char_id"]): int(row["count"]) for row in rows}

    # ---- 抽卡事务 --------------------------------------------------------

    @contextmanager
    def transaction(
        self,
        uid: str,
        platform: str,
        *,
        cost: int,
        when: str,
        free: bool = False,
        payer: str | None = None,
    ) -> Iterator[Transaction]:
        """开一次抽卡事务。

        ```
        with store.transaction(uid, platform, cost=10, when=now) as tx:
            if not tx.charged:
                return「抽数不够」          # 余额在 tx.tickets，库里什么都没动
            conn = tx.conn                # 写本游戏自己的表
            tx.add_items(item_ids)        # 入仓库
        ```

        Args:
            uid: 结果写谁的仓库。
            platform: 平台标识。
            cost: 本次抽数，必须为正。
            when: 入账时刻，写进 `inventory.first_at`。
            free: 不扣抽（沙盒 / 全局免费 / 历史免费，见「是否耗抽的优先级」），余额原样带回。
            payer: 从谁的余额扣，缺省等于 `uid`。只有「隔离档 + 共用抽数」会不同：结果进历史档，
                账从主档走。不按 `#history` 后缀在库里认，那是上层约定。

        Yields:
            `Transaction`。`charged` 为假时余额不足，库里没有任何改动。

        Raises:
            ValueError: `cost` 不为正；或退出时入库条数与 `cost` 不符，整块回滚。
            调用方抛出的任何异常同样回滚。
        """
        if cost <= 0:
            raise ValueError(f"抽数必须为正，收到 {cost}")
        payer = payer or uid
        with self._session() as conn:
            tx = Transaction(
                conn, uid=uid, platform=platform, cost=cost, when=when
            )
            if free:
                # 免费也要把 `charged` 置真：后面的条数校验与入库照旧，只是没扣款。
                tx.charged = True
            else:
                cursor = conn.execute(
                    "UPDATE users SET tickets = tickets - ? "
                    "WHERE uid = ? AND platform = ? AND tickets >= ?",
                    (cost, payer, platform, cost),
                )
                tx.charged = cursor.rowcount == 1
            row = conn.execute(
                "SELECT tickets FROM users WHERE uid = ? AND platform = ?",
                (payer, platform),
            ).fetchone()
            tx.tickets = int(row["tickets"]) if row else 0
            yield tx
            if tx.charged and tx.added != cost:
                raise ValueError(
                    f"结果 {tx.added} 条与抽数 {cost} 不一致，拒绝入账"
                )
