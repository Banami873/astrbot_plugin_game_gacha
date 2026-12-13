"""历史卡池、多抽、显示上限与运行旋钮的配置面。

配置项都在这里读一次，两个游戏拿同一个 `Settings`——同一个键在方舟读成「沙盒」、
在星铁读成「隔离」这种事故，光靠「记得对」是防不住的。仓库每页条数、摘要上限与运行
旋钮同样是两游戏共用的单个值，不按 `game_id` 分。

面板上这些配置收在三个 object 里（`multi_pull`、`history`、`timeouts`），所以这里先取
整块再读字段。名单与范围仍是**按游戏**的，键写成 `history.scope_<game_id>` /
`history.pools_<game_id>`，本模块按前缀扫出来放进两张表，因此这里不出现任何一款游戏的
名字：加游戏只加配置项。

本模块只做「把配置翻成有类型的值」：不判断能不能抽、不碰存档、不拿时间。优先级（沙盒
→ 全局免费 → 历史免费 → 按档位扣）在 `core/saves.py` 与各游戏的抽卡流程里；旋钮的秒数
由带外壳的调用点取了传进纯函数，本模块不代替它们计时。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping

from astrbot.api import logger

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

__all__ = [
    "DEFAULT_CATEGORY_LIMIT",
    "DEFAULT_CONTRACT_WARN_HOURS",
    "DEFAULT_MAX_ADJUST",
    "DEFAULT_MULTI_MAX",
    "DEFAULT_PREVIEW_LIMIT",
    "DEFAULT_RENDER_BUDGET",
    "DEFAULT_SANDBOX_TTL",
    "DEFAULT_SESSION_TTL",
    "DEFAULT_SUMMARY_LIMIT",
    "DEFAULT_WAREHOUSE_PAGE_SIZE",
    "MAX_MAX_ADJUST",
    "MAX_CATEGORY_LIMIT",
    "MAX_CONTRACT_WARN_HOURS",
    "MAX_DISPLAY_LIMIT",
    "MAX_MULTI_MAX",
    "MAX_PREVIEW_LIMIT",
    "MAX_RENDER_BUDGET",
    "MAX_SANDBOX_TTL",
    "MAX_SESSION_TTL",
    "MIN_CATEGORY_LIMIT",
    "MIN_CONTRACT_WARN_HOURS",
    "MIN_MAX_ADJUST",
    "MIN_PREVIEW_LIMIT",
    "MIN_RENDER_BUDGET",
    "MIN_SANDBOX_TTL",
    "MIN_SESSION_TTL",
    "SAVE_ISOLATED",
    "SAVE_MODES",
    "SAVE_SANDBOX",
    "SAVE_SHARED",
    "SCOPES",
    "SCOPE_ALL",
    "SCOPE_LIST",
    "TICKETS_SEPARATE",
    "TICKETS_SHARED",
    "TICKET_MODES",
    "Settings",
]

# 面板上的英文取值：`_conf_schema.json` 的 options 写这些词，中文只在 labels 里出现。
# 三档落库。字符串而不是 Enum：它们要进日志与比对，拼错时一眼能看出来。
SAVE_SANDBOX = "sandbox"
SAVE_ISOLATED = "isolated"
SAVE_SHARED = "shared"
SAVE_MODES: tuple[str, ...] = (SAVE_SANDBOX, SAVE_ISOLATED, SAVE_SHARED)

# 历史档的抽数从哪来。只在「隔离」档生效；同一存档永远共用。
TICKETS_SHARED = "shared"
TICKETS_SEPARATE = "separate"
TICKET_MODES: tuple[str, ...] = (TICKETS_SHARED, TICKETS_SEPARATE)

SCOPE_LIST = "list"
SCOPE_ALL = "all"
SCOPES: tuple[str, ...] = (SCOPE_LIST, SCOPE_ALL)

# 三块 object 型的配置，以及历史池那块里按游戏分的那两项（前缀后面就是 `game_id`）。
MULTI_SECTION = "multi_pull"
HISTORY_SECTION = "history"
TIMEOUT_SECTION = "timeouts"
SCOPE_PREFIX = "scope_"
POOLS_PREFIX = "pools_"

DEFAULT_MULTI_MAX = 10
MAX_MULTI_MAX = 100

# 两处显示上限：两游戏共用一个数，非法值回落默认，超上限夹到 100。
DEFAULT_WAREHOUSE_PAGE_SIZE = 12
DEFAULT_SUMMARY_LIMIT = 8
MAX_DISPLAY_LIMIT = 100

# 运行旋钮：都按整数读，0 / 负数 / 非整数回落默认，超界夹到边界。
# 契约提醒的 0 例外：表示关闭，不用回落；它按小时填，其余按秒。
DEFAULT_SESSION_TTL, MIN_SESSION_TTL, MAX_SESSION_TTL = 300, 5, 1800
DEFAULT_SANDBOX_TTL, MIN_SANDBOX_TTL, MAX_SANDBOX_TTL = 600, 15, 86400
DEFAULT_RENDER_BUDGET, MIN_RENDER_BUDGET, MAX_RENDER_BUDGET = 15, 1, 300
DEFAULT_CONTRACT_WARN_HOURS = 72
MIN_CONTRACT_WARN_HOURS, MAX_CONTRACT_WARN_HOURS = 0, 336
DEFAULT_PREVIEW_LIMIT, MIN_PREVIEW_LIMIT, MAX_PREVIEW_LIMIT = 25, 1, 100
DEFAULT_CATEGORY_LIMIT, MIN_CATEGORY_LIMIT, MAX_CATEGORY_LIMIT = 50, 1, 100
DEFAULT_MAX_ADJUST, MIN_MAX_ADJUST, MAX_MAX_ADJUST = 100000, 1, 999999999

# 名单项的分隔：面板把它当字符串存时，玩家可能用逗号或换行分开。
_LIST_SPLIT = re.compile(r"[,，\n]")


def _root(shell) -> Mapping:
    """外壳上那份配置。没有 `config`（假外壳、配置没传进来）就当空字典。"""
    config = getattr(shell, "config", None)
    return config if isinstance(config, Mapping) else {}


def _section(shell, key: str) -> Mapping:
    """取一块 object 型的配置。缺了、或写坏成别的类型，都当空字典：各字段回落默认。"""
    value = _root(shell).get(key)
    return value if isinstance(value, Mapping) else {}


def _cfg(section, key, default=None):
    """取配置项；块不是映射时返回默认值。"""
    try:
        return section.get(key, default)
    except AttributeError:
        return default


def _as_bool(value, default: bool) -> bool:
    """把配置值读成布尔。字符串认 `true` / `yes` / `on` / `是` / `开`。"""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "是", "开")
    if value is None:
        return default
    return bool(value)


def _as_int(value, default: int) -> int:
    """把配置值读成整数；读不出返回默认值。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_display_limit(value, default: int) -> int:
    """显示上限夹到 1..100；0 / 负数 / 非整数都当「没填」。

    与 `multi_pull.max` 的口径一致：夹到 1 会让管理员以为 0 真的生效了，不如回落默认。
    """
    number = _as_int(value, default)
    if number <= 0:
        return default
    return min(MAX_DISPLAY_LIMIT, number)


def _as_bounded_int(
    value, default: int, low: int, high: int, *, zero_ok: bool = False
) -> int:
    """运行旋钮的整数校验：坏值回落默认，超界夹到边界。

    Args:
        value: 面板里的值。
        default: 非法值回落的默认。
        low: 下界。
        high: 上界。
        zero_ok: `low` 为 0 时是否把 0 当合法值（契约提醒用它表示关闭）。默认否，
            此时 0 与负数一样当「没填」。

    Returns:
        落在 `[low, high]` 内的整数。
    """
    number = _as_int(value, default)
    if number < 0 or (number == 0 and not zero_ok):
        return default
    return min(high, max(low, number))


def _as_enum(value, allowed: tuple[str, ...], default: str) -> str:
    """取值必须在允许集合里，否则回落默认值。"""
    text = str(value or "").strip()
    return text if text in allowed else default


def _as_list(value) -> tuple[str, ...]:
    """名单项。list 原样去空白；字符串按逗号/换行拆。"""
    if isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value]
    elif isinstance(value, str):
        items = [part.strip() for part in _LIST_SPLIT.split(value)]
    else:
        items = []
    return tuple(item for item in items if item)


def _per_game(
    section, aliases: Mapping[str, str] | None = None
) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """把 `history.scope_<id>` / `history.pools_<id>` 拆成两张按游戏的表。

    没有 `keys()` 的块（假外壳、写坏的配置）就当成一个都没配：两份表都空，各游戏按
    「名单制 + 空名单」走，与默认值一致。

    Args:
        section: 配置里的 `history` 块。
        aliases: 旧 `game_id` → 现在的 `game_id`，由外壳从游戏自报的 `legacy_ids` 摊平。
            旧键还在、新键没配时把值搬到新键下，并提醒管理员改面板——不搬的话，改过名的
            游戏会读到「名单制 + 空名单」，历史池悄悄全关。

    Returns:
        `(游戏 id → 范围, 游戏 id → 池名列表)`。
    """
    keys = list(section.keys()) if hasattr(section, "keys") else ()
    scopes: dict[str, str] = {}
    pools: dict[str, tuple[str, ...]] = {}
    for key in keys:
        if key.startswith(SCOPE_PREFIX):
            scopes[key[len(SCOPE_PREFIX) :]] = _as_enum(
                section.get(key), SCOPES, SCOPE_LIST
            )
        elif key.startswith(POOLS_PREFIX):
            pools[key[len(POOLS_PREFIX) :]] = _as_list(section.get(key))
    for old, new in (aliases or {}).items():
        moved = False
        if old in scopes and new not in scopes:
            scopes[new] = scopes.pop(old)
            moved = True
        if old in pools and new not in pools:
            pools[new] = pools.pop(old)
            moved = True
        if moved:
            _warn_legacy_key(old, new)
    return scopes, pools


# 同一条提醒只喊一次：`Settings.of` 每条指令都会走一遍，每次都喊会把日志刷满。
_WARNED: set[tuple[str, str]] = set()


def _warn_legacy_key(old: str, new: str) -> None:
    """提醒管理员面板里的键名已改。搬过来的值照常生效，所以只提示不报错。"""
    if (old, new) in _WARNED:
        return
    _WARNED.add((old, new))
    logger.warning(
        f"{_LOG} 配置里还是旧键 scope_{old} / pools_{old}，"
        f"已按 scope_{new} / pools_{new} 读取；请到配置面板改一次名字"
    )


@dataclass(frozen=True)
class Settings:
    """一次指令内的配置快照，字段与 `_conf_schema.json` 的项一一对应。

    Args:
        history_enabled: 历史池总开关。关着只拦抽卡，`/历史卡池` 仍列候选。
        global_free: 全局免费，任何池都不扣抽。
        history_free: 历史池免费。
        save: 落库档位，`SAVE_SANDBOX` / `SAVE_ISOLATED` / `SAVE_SHARED` 之一。
        tickets: 历史档抽数来源，`TICKETS_SHARED` / `TICKETS_SEPARATE` 之一；只在隔离档有意义。
        scopes: 游戏 id → `list` 或 `all`，决定历史池可抽范围。
        pools: 游戏 id → 池名列表，`scopes` 为 `list` 时用它。
        multi_enabled: 多抽开关。
        multi_max: 一次最多的批数，夹在 1–100。
        multi_text: 多抽是否回文字摘要。
        warehouse_page_size: `/仓库` 每页条数，夹在 1–100。
        multi_summary_limit: 多抽摘要里次高星最多列几条，夹在 1–100。
        session_ttl: 反问与菜单会话共用的有效期（秒），夹在 5–1800。
        sandbox_ttl: 沙盒有效期（秒），夹在 15–86400。
        render_budget: 出图等待预算（秒），夹在 1–300。
        contract_warn_hours: 方舟契约提醒提前量（小时），夹在 0–336；0 表示关闭。
        preview_limit: 历史池按年份列时每组条数，夹在 1–100。
        category_limit: 历史池细看时最多列几条，夹在 1–100。
        max_adjust: 单次抽数修改上限，夹在 1–999999999。
    """

    history_enabled: bool = False
    global_free: bool = False
    history_free: bool = False
    save: str = SAVE_SANDBOX
    tickets: str = TICKETS_SEPARATE
    # 游戏 id → 「名单」/「全部」，游戏 id → 池名列表。
    scopes: Mapping[str, str] = field(default_factory=dict)
    pools: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    multi_enabled: bool = False
    multi_max: int = DEFAULT_MULTI_MAX
    multi_text: bool = True
    warehouse_page_size: int = DEFAULT_WAREHOUSE_PAGE_SIZE
    multi_summary_limit: int = DEFAULT_SUMMARY_LIMIT
    session_ttl: int = DEFAULT_SESSION_TTL
    sandbox_ttl: int = DEFAULT_SANDBOX_TTL
    render_budget: int = DEFAULT_RENDER_BUDGET
    contract_warn_hours: int = DEFAULT_CONTRACT_WARN_HOURS
    preview_limit: int = DEFAULT_PREVIEW_LIMIT
    category_limit: int = DEFAULT_CATEGORY_LIMIT
    max_adjust: int = DEFAULT_MAX_ADJUST

    @classmethod
    def of(cls, shell) -> "Settings":
        """从外壳的配置里读一份快照。

        缺项、类型写坏都按默认值走，不让指令不可用。

        Args:
            shell: 插件外壳，配置挂在 `config` 上。

        Returns:
            `Settings`。`multi_pull.max`、显示上限与运行旋钮都会被夹到合法区间。

        游戏改过名时，外壳上的 `game_aliases` 把旧键搬到新键下（见 `_per_game`）。
        """
        history = _section(shell, HISTORY_SECTION)
        multi = _section(shell, MULTI_SECTION)
        timeouts = _section(shell, TIMEOUT_SECTION)
        root = _root(shell)
        maximum = _as_int(_cfg(multi, "max", DEFAULT_MULTI_MAX), DEFAULT_MULTI_MAX)
        if maximum <= 0:
            # 0 / 负数在面板里没有意义，按「没填」处理；夹到 1 会让管理员以为上限生效了。
            maximum = DEFAULT_MULTI_MAX
        scopes, pools = _per_game(history, getattr(shell, "game_aliases", None))
        return cls(
            history_enabled=_as_bool(_cfg(history, "enabled", False), False),
            global_free=_as_bool(_cfg(root, "global_free", False), False),
            history_free=_as_bool(_cfg(history, "free", False), False),
            save=_as_enum(_cfg(history, "save", SAVE_SANDBOX), SAVE_MODES, SAVE_SANDBOX),
            tickets=_as_enum(
                _cfg(history, "tickets", TICKETS_SEPARATE), TICKET_MODES, TICKETS_SEPARATE
            ),
            scopes=scopes,
            pools=pools,
            multi_enabled=_as_bool(_cfg(multi, "enabled", False), False),
            multi_max=min(MAX_MULTI_MAX, max(1, maximum)),
            multi_text=_as_bool(_cfg(multi, "text", True), True),
            warehouse_page_size=_as_display_limit(
                _cfg(root, "warehouse_page_size", DEFAULT_WAREHOUSE_PAGE_SIZE),
                DEFAULT_WAREHOUSE_PAGE_SIZE,
            ),
            multi_summary_limit=_as_display_limit(
                _cfg(multi, "summary_limit", DEFAULT_SUMMARY_LIMIT),
                DEFAULT_SUMMARY_LIMIT,
            ),
            session_ttl=_as_bounded_int(
                _cfg(timeouts, "session_ttl", DEFAULT_SESSION_TTL),
                DEFAULT_SESSION_TTL,
                MIN_SESSION_TTL,
                MAX_SESSION_TTL,
            ),
            sandbox_ttl=_as_bounded_int(
                _cfg(timeouts, "sandbox_ttl", DEFAULT_SANDBOX_TTL),
                DEFAULT_SANDBOX_TTL,
                MIN_SANDBOX_TTL,
                MAX_SANDBOX_TTL,
            ),
            render_budget=_as_bounded_int(
                _cfg(timeouts, "render_budget", DEFAULT_RENDER_BUDGET),
                DEFAULT_RENDER_BUDGET,
                MIN_RENDER_BUDGET,
                MAX_RENDER_BUDGET,
            ),
            contract_warn_hours=_as_bounded_int(
                _cfg(timeouts, "contract_warn_hours", DEFAULT_CONTRACT_WARN_HOURS),
                DEFAULT_CONTRACT_WARN_HOURS,
                MIN_CONTRACT_WARN_HOURS,
                MAX_CONTRACT_WARN_HOURS,
                zero_ok=True,
            ),
            preview_limit=_as_bounded_int(
                _cfg(root, "preview_limit", DEFAULT_PREVIEW_LIMIT),
                DEFAULT_PREVIEW_LIMIT,
                MIN_PREVIEW_LIMIT,
                MAX_PREVIEW_LIMIT,
            ),
            category_limit=_as_bounded_int(
                _cfg(root, "category_limit", DEFAULT_CATEGORY_LIMIT),
                DEFAULT_CATEGORY_LIMIT,
                MIN_CATEGORY_LIMIT,
                MAX_CATEGORY_LIMIT,
            ),
            max_adjust=_as_bounded_int(
                _cfg(root, "max_adjust", DEFAULT_MAX_ADJUST),
                DEFAULT_MAX_ADJUST,
                MIN_MAX_ADJUST,
                MAX_MAX_ADJUST,
            ),
        )

    def scope_for(self, game_id: str) -> str:
        """这个游戏的历史池范围。

        Args:
            game_id: 游戏 id。

        Returns:
            `list` 或 `all`；配置里没有这个游戏时返回 `list`。
        """
        return self.scopes.get(game_id, SCOPE_LIST)

    def pools_for(self, game_id: str) -> tuple[str, ...]:
        """这个游戏允许抽的历史池名。

        Args:
            game_id: 游戏 id。

        Returns:
            池名元组；配置里没有这个游戏时返回空元组，即一个都不许抽。
        """
        return self.pools.get(game_id, ())

    def allows_all(self, game_id: str) -> bool:
        """这个游戏的历史池是否全部可抽。

        Args:
            game_id: 游戏 id。

        Returns:
            范围为 `all` 时返回 True。
        """
        return self.scope_for(game_id) == SCOPE_ALL

    @property
    def saves_to_shadow(self) -> bool:
        """结果是否写历史档，即落库档位为「隔离」。"""
        return self.save == SAVE_ISOLATED

    @property
    def shadow_tickets(self) -> bool:
        """历史档是否自己记账（独立抽数）。同一存档时这个值无意义。"""
        return self.save == SAVE_ISOLATED and self.tickets == TICKETS_SEPARATE
