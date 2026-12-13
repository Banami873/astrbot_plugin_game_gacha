"""配置读取：把 `_conf_schema.json` 翻成有类型的值。

默认值、取值范围、下拉取值只写在 schema 里（读的那一层在 `core/config_spec.py`）。本模块
做两件事：按字段名取出值，把写坏的值收回到合法范围。

**所有配置值都经 `Settings.of(shell)` 取**：指令、装配、定时任务都一样。别处不要再写
`shell.config[...]`，也不要自带默认值——同一个键在一处读成「沙盒」、在另一处读成「隔离」
这种事故，光靠「记得对」是防不住的。

两条口径：

- **配置值写坏时回落 schema 的默认值**，不让指令不可用：0 / 负数 / 非整数 / 不在 options
  里的取值，都算「没填」。唯一例外是 `contract_warn_hours`——它的 0 是合法的「不提醒」。
- **元数据缺失时直接报错**：字段名拼错、schema 少一项，都是提交时的错误，由
  `config_spec` 抛 `KeyError`，这里不兜成某个内置值。

`multi_pull` / `history` / `timeouts` 三块是 object，取值写成 `multi_enabled` 这种扁平字段名，
对应关系在 `FIELD_PATHS` 里。名单与范围按游戏分开：键写成 `history.scope_<game_id>` /
`history.pools_<game_id>`，本模块按前缀扫出来放进两张表，因此这里不出现任何一款游戏的名字。

公开：见 `__all__`。不做什么：只做上面说的那两件事，不判断能不能抽、不碰存档、不拿时间。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

from astrbot.api import logger

from . import config_spec

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

__all__ = [
    "DEFAULT_CATEGORY_LIMIT",
    "DEFAULT_CONTRACT_WARN_HOURS",
    "DEFAULT_MAX_ADJUST",
    "DEFAULT_MULTI_MAX",
    "DEFAULT_NEWBIE_BONUS",
    "DEFAULT_PREVIEW_LIMIT",
    "DEFAULT_RENDER_BUDGET",
    "DEFAULT_SANDBOX_TTL",
    "DEFAULT_SESSION_TTL",
    "DEFAULT_SIGNIN_REWARD",
    "DEFAULT_SUMMARY_LIMIT",
    "DEFAULT_WAREHOUSE_PAGE_SIZE",
    "SANDBOX_ACCESS_ADMIN",
    "SANDBOX_ACCESS_EVERYONE",
    "SANDBOX_ACCESS_MODES",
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
SAVE_MODES = config_spec.options_of("history.save")

# 历史档的抽数从哪来。只在「隔离」档生效；同一存档永远共用。
TICKETS_SHARED = "shared"
TICKETS_SEPARATE = "separate"
TICKET_MODES = config_spec.options_of("history.tickets")

# 历史池可抽范围。两个游戏的 `scope_<id>` 共用这一组取值。
SCOPE_LIST = "list"
SCOPE_ALL = "all"
SCOPES: tuple[str, ...] = (SCOPE_LIST, SCOPE_ALL)

# `/沙盒` 谁能用。所有人是默认（与加这一项之前的行为一致）；限管理员时普通成员进不去，
# 已经开着的沙盒仍能退出，见 `cli.sandbox_command`。
SANDBOX_ACCESS_EVERYONE = "everyone"
SANDBOX_ACCESS_ADMIN = "admin"
SANDBOX_ACCESS_MODES = config_spec.options_of("sandbox_access")

# 历史池那块里按游戏分的两项（前缀后面就是 `game_id`）。
HISTORY_SECTION = "history"
SCOPE_PREFIX = "scope_"
POOLS_PREFIX = "pools_"


# 单项默认值直接取 schema 的说法，本模块不再另存一份数字。
DEFAULT_MULTI_MAX = config_spec.default_of("multi_pull.max")
DEFAULT_WAREHOUSE_PAGE_SIZE = config_spec.default_of("warehouse_page_size")
DEFAULT_SUMMARY_LIMIT = config_spec.default_of("multi_pull.summary_limit")
DEFAULT_PREVIEW_LIMIT = config_spec.default_of("preview_limit")
DEFAULT_CATEGORY_LIMIT = config_spec.default_of("category_limit")
DEFAULT_MAX_ADJUST = config_spec.default_of("max_adjust")
DEFAULT_SIGNIN_REWARD = config_spec.default_of("signin_reward")
DEFAULT_NEWBIE_BONUS = config_spec.default_of("newbie_bonus")
DEFAULT_SESSION_TTL = config_spec.default_of("timeouts.session_ttl")
DEFAULT_SANDBOX_TTL = config_spec.default_of("timeouts.sandbox_ttl")
DEFAULT_RENDER_BUDGET = config_spec.default_of("timeouts.render_budget")
DEFAULT_CONTRACT_WARN_HOURS = config_spec.default_of("timeouts.contract_warn_hours")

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


def _raw(root: Mapping, path: str) -> Any:
    """按点号路径从配置里取值。

    Args:
        root: 外壳上的配置。
        path: 点号路径，如 `timeouts.session_ttl`。

    Returns:
        配置里写的值；路径上任何一段缺失或不是映射时返回 None（各字段回落默认）。
    """
    node: Any = root
    for part in path.split("."):
        if not isinstance(node, Mapping):
            return None
        node = node.get(part)
    return node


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


def _as_bounded(value, default: int, bounds: tuple[int, int] | None) -> int:
    """整数项：坏值回落默认，超界夹到边界。

    Args:
        value: 面板里的值。
        default: 非法值回落的默认。
        bounds: schema 声明的 `(min, max)`；None 表示这一项没有范围（签到与新人礼
            就是），此时只做整数转换。

    Returns:
        落在 `[min, max]` 内的整数。下界为 0 时 0 是合法值（契约提醒用它表示关闭）；
        下界为 1 时 0 与负数一样当「没填」，夹到 1 会让管理员以为 0 真的生效了。
    """
    number = _as_int(value, default)
    if bounds is None:
        return number
    low, high = bounds
    if number < 0 or (number == 0 and low > 0):
        return default
    return min(high, max(low, number))


def _as_enum(value, allowed: tuple[str, ...], default: str) -> str:
    """取值必须在允许集合里，否则回落默认值。"""
    text = str(value or "").strip()
    return text if text in allowed else default


def _as_str(value, default: str) -> str:
    """字符串项：None 回落默认，其余转成字符串（空串是合法值）。"""
    return default if value is None else str(value)


def _as_list(value) -> tuple[str, ...]:
    """名单项。list 原样去空白；字符串按逗号/换行拆。"""
    if isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value]
    elif isinstance(value, str):
        items = [part.strip() for part in _LIST_SPLIT.split(value)]
    else:
        items = []
    return tuple(item for item in items if item)


def _read(value, path: str):
    """按 schema 给这一项声明的类型，把配置值读成有类型的值。

    Args:
        value: 配置里写的值，可能缺失或类型不对。
        path: 点号路径，用来向 schema 要类型、默认值与范围。

    Returns:
        布尔 / 整数 / 元组 / 枚举字符串 / 字符串之一。
    """
    kind = config_spec.kind_of(path)
    default = config_spec.default_of(path)
    if kind == "bool":
        return _as_bool(value, default)
    if kind == "int":
        return _as_bounded(value, default, config_spec.bounds_of(path))
    if kind == "list":
        return _as_list(value)
    options = config_spec.options_of(path)
    if options:
        return _as_enum(value, options, default)
    return _as_str(value, default)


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
    """一次配置快照，字段与 `_conf_schema.json` 的项一一对应。

    Args:
        enable_image: 是否出图。
        image_quality: 单抽立绘的画质，`high` / `medium` / `low`。
        signin_reward: 每日签到发几抽。
        newbie_bonus: 新人礼发几抽。
        global_free: 全局免费，任何池都不扣抽。
        sandbox_access: `/沙盒` 谁可以用，`SANDBOX_ACCESS_EVERYONE` / `SANDBOX_ACCESS_ADMIN` 之一。
        warehouse_page_size: `/仓库` 每页条数。
        preview_limit: 历史池按年份列时每组条数。
        category_limit: 历史池细看时最多列几条。
        max_adjust: 单次抽数修改上限。
        check_times: 每日检查更新的时刻，逗号分隔；留空表示不自动检查。
        allow_network: 是否允许联网。
        history_enabled: 历史池总开关。关着只拦抽卡，`/历史卡池` 仍列候选。
        history_free: 历史池免费。
        save: 落库档位，`SAVE_SANDBOX` / `SAVE_ISOLATED` / `SAVE_SHARED` 之一。
        tickets: 历史档抽数来源，`TICKETS_SHARED` / `TICKETS_SEPARATE` 之一；只在隔离档有意义。
        scopes: 游戏 id → `list` 或 `all`，决定历史池可抽范围。
        pools: 游戏 id → 池名列表，`scopes` 为 `list` 时用它。
        multi_enabled: 多抽开关。
        multi_max: 一次最多的批数。
        multi_text: 多抽是否回文字摘要。
        multi_summary_limit: 多抽摘要里次高星最多列几条。
        session_ttl: 反问与菜单会话共用的有效期（秒）。
        sandbox_ttl: 沙盒有效期（秒）。
        render_budget: 出图等待预算（秒）。
        contract_warn_hours: 方舟契约提醒提前量（小时）；0 表示关闭。

    整数项的边界与全部默认值都由 schema 给出：`FIELD_PATHS` 只说明字段名对到哪个键，
    写坏的值回落默认、超界夹到边界，规则在 `_as_bounded` 与 `_as_enum`。
    """

    # 字段名 → schema 里的点号键。加一项配置 = 在 schema 里加一项 + 这里加一行。
    FIELD_PATHS: ClassVar[Mapping[str, str]] = {
        "enable_image": "enable_image",
        "image_quality": "image_quality",
        "signin_reward": "signin_reward",
        "newbie_bonus": "newbie_bonus",
        "global_free": "global_free",
        "sandbox_access": "sandbox_access",
        "warehouse_page_size": "warehouse_page_size",
        "preview_limit": "preview_limit",
        "category_limit": "category_limit",
        "max_adjust": "max_adjust",
        "check_times": "check_times",
        "allow_network": "allow_network",
        "history_enabled": "history.enabled",
        "history_free": "history.free",
        "save": "history.save",
        "tickets": "history.tickets",
        "multi_enabled": "multi_pull.enabled",
        "multi_max": "multi_pull.max",
        "multi_text": "multi_pull.text",
        "multi_summary_limit": "multi_pull.summary_limit",
        "session_ttl": "timeouts.session_ttl",
        "sandbox_ttl": "timeouts.sandbox_ttl",
        "render_budget": "timeouts.render_budget",
        "contract_warn_hours": "timeouts.contract_warn_hours",
    }

    enable_image: bool = config_spec.default_of("enable_image")
    image_quality: str = config_spec.default_of("image_quality")
    signin_reward: int = DEFAULT_SIGNIN_REWARD
    newbie_bonus: int = DEFAULT_NEWBIE_BONUS
    global_free: bool = config_spec.default_of("global_free")
    sandbox_access: str = SANDBOX_ACCESS_EVERYONE
    warehouse_page_size: int = DEFAULT_WAREHOUSE_PAGE_SIZE
    preview_limit: int = DEFAULT_PREVIEW_LIMIT
    category_limit: int = DEFAULT_CATEGORY_LIMIT
    max_adjust: int = DEFAULT_MAX_ADJUST
    check_times: str = config_spec.default_of("check_times")
    allow_network: bool = config_spec.default_of("allow_network")
    history_enabled: bool = config_spec.default_of("history.enabled")
    history_free: bool = config_spec.default_of("history.free")
    save: str = SAVE_SANDBOX
    tickets: str = TICKETS_SEPARATE
    multi_enabled: bool = config_spec.default_of("multi_pull.enabled")
    multi_max: int = DEFAULT_MULTI_MAX
    multi_text: bool = config_spec.default_of("multi_pull.text")
    multi_summary_limit: int = DEFAULT_SUMMARY_LIMIT
    session_ttl: int = DEFAULT_SESSION_TTL
    sandbox_ttl: int = DEFAULT_SANDBOX_TTL
    render_budget: int = DEFAULT_RENDER_BUDGET
    contract_warn_hours: int = DEFAULT_CONTRACT_WARN_HOURS
    # 游戏 id → 「名单」/「全部」，游戏 id → 池名列表。
    scopes: Mapping[str, str] = field(default_factory=dict)
    pools: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def of(cls, shell) -> "Settings":
        """从外壳的配置里读一份快照。

        缺项、类型写坏都按 schema 的默认值走，不让指令不可用。

        Args:
            shell: 插件外壳，配置挂在 `config` 上。

        Returns:
            `Settings`。整数项与下拉项都会被收回到 schema 声明的范围里。

        游戏改过名时，外壳上的 `game_aliases` 把旧键搬到新键下（见 `_per_game`）。

        Raises:
            KeyError: `FIELD_PATHS` 里的键在 schema 里不存在。这是提交时的错误，
                不回落成内置值。
        """
        root = _root(shell)
        values = {
            name: _read(_raw(root, path), path) for name, path in cls.FIELD_PATHS.items()
        }
        scopes, pools = _per_game(
            _section(shell, HISTORY_SECTION), getattr(shell, "game_aliases", None)
        )
        return cls(scopes=scopes, pools=pools, **values)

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
    def sandbox_admin_only(self) -> bool:
        """`/沙盒` 是否只给管理员用。

        Returns:
            权限配成「管理员」时返回 True；其余取值都是所有人。
        """
        return self.sandbox_access == SANDBOX_ACCESS_ADMIN

    @property
    def saves_to_shadow(self) -> bool:
        """结果是否写历史档，即落库档位为「隔离」。"""
        return self.save == SAVE_ISOLATED

    @property
    def shadow_tickets(self) -> bool:
        """历史档是否自己记账（独立抽数）。同一存档时这个值无意义。"""
        return self.save == SAVE_ISOLATED and self.tickets == TICKETS_SEPARATE
