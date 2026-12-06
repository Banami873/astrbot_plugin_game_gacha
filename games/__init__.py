"""游戏注册表：各游戏包自报身份，外壳按协议取用。

加一个游戏 = 在 `games/` 下建一个目录，在该包的 `__init__.py` 里写一个 `GAME`。本文件
与 `main.py` 都不用改——唯一绕不开的是 `main.py` 里那批 `@filter.command` 字面量
（AstrBot 按 `handler.__module__` 找插件，装饰器不能写在子模块里）。

**不靠 import 副作用注册**：热重载时子模块已在 `sys.modules` 里，模块级别的
`register(...)` 调用不会重跑，注册表会空。这里改成「导入子包，读它的 `GAME` 属性」，
每次问都拿得到，代价只是一次字典查找。

公开：GameSpec、specs、build、find_game
不做什么：不实例化游戏运行时（`GAME.create(shell)` 由调用方决定何时调）、不认识任何
一款游戏的字段、不判断默认游戏是谁（那是 `cli.py` 的事）。
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass
from typing import Any, Callable

from astrbot.api import logger

__all__ = ["GameSpec", "aliases", "build", "find_game", "specs"]

# 与 `main.PLUGIN_NAME` 同值。不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"


@dataclass(frozen=True)
class GameSpec:
    """一个游戏的自报身份。

    Args:
        game_id: 注册表键，也是存档里记的值。
        prefix: 玩家在参数里写的游戏词（`方舟` / `星铁`）。
        display_name: 帮助与消息里显示的全名。
        create: 拿外壳造运行时的工厂。
        legacy_ids: 这个游戏用过的旧 `game_id`，改名时留一条，让
            `default_game.json` 与 `scope_<id>` 这类按 id 存下来的值还能认。

    `prefix` 与 `game_id` 都能当参数用（见 `docs/adr/0002-runtime-protocol.md`）。运行时需要外壳上的身份、
    每用户锁与配置，所以 `create` 构造时就得拿到外壳。
    """

    game_id: str
    prefix: str
    display_name: str
    create: Callable[[object], Any]
    legacy_ids: tuple[str, ...] = ()


def specs() -> tuple[GameSpec, ...]:
    """扫 `games/` 下的子包，按包名字典序取它们自报的 `GameSpec`。

    Returns:
        `GameSpec` 元组，按包名字典序；一个都没扫到时返回空元组。

    单个包导入失败只记日志并跳过：一个游戏写坏了不该让另一个抽不了卡。
    没写 `GAME` 的子包也跳过——`games/` 下允许放共用工具。
    同一个 `game_id` 声明两次时保留先出现的那个，后者记 error 后跳过。
    """
    found: list[GameSpec] = []
    seen: dict[str, str] = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda item: item.name):
        if not info.ispkg:
            continue
        try:
            module = importlib.import_module(f"{__name__}.{info.name}")
        except Exception as exc:  # noqa: BLE001 —— 一个包坏掉不能拖垮注册表
            logger.error(
                f"{_LOG} 游戏包 games/{info.name} 导入失败，已跳过："
                f"{type(exc).__name__}: {exc}"
            )
            continue
        spec = getattr(module, "GAME", None)
        if not isinstance(spec, GameSpec):
            logger.debug(f"{_LOG} games/{info.name} 没有声明 GAME，跳过")
            continue
        if spec.game_id in seen:
            logger.error(
                f"{_LOG} games/{info.name} 与 games/{seen[spec.game_id]} 都声明了 "
                f"game_id={spec.game_id}，后者被跳过"
            )
            continue
        seen[spec.game_id] = info.name
        found.append(spec)
    return tuple(found)


def build(shell) -> dict[str, Any]:
    """按注册顺序造出 `{game_id: 运行时}`。

    Args:
        shell: 插件外壳，交给每个游戏的 `create`。

    Returns:
        注册键到运行时的字典；某个游戏构造失败只记日志，跳过它。
    """
    table: dict[str, Any] = {}
    for spec in specs():
        try:
            table[spec.game_id] = spec.create(shell)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                f"{_LOG} {spec.game_id} 构造失败，已跳过："
                f"{type(exc).__name__}: {exc}"
            )
    return table


def aliases() -> dict[str, str]:
    """旧 `game_id` → 现在的 `game_id`。

    Returns:
        所有游戏自报的 `legacy_ids` 摊平成的字典；没声明过旧 id 时是空字典。

    存过 `game_id` 的地方只有两处：`default_game.json` 里的值，与配置面板的
    `history.scope_<id>` / `pools_<id>` 键。游戏改名时这两处会指向一个注册表里没有的
    id，本表让它们还能读到自己的配置，而不是静默回默认值。
    """
    table: dict[str, str] = {}
    for spec in specs():
        for old in spec.legacy_ids:
            table.setdefault(old, spec.game_id)
    return table


def find_game(word: str) -> GameSpec | None:
    """把一个词翻成游戏。

    Args:
        word: 玩家写下的一个词；比较前去掉两侧空白，且不分大小写。

    Returns:
        匹配的 `GameSpec`；依次比 `prefix`、`game_id`、`legacy_ids`，全等才算，
        没匹配返回 None。

    不做子串、不做拼音：`/十连 崩坏` 应当作池名去解析，
    而不是被猜成「崩坏：星穹铁道」。玩家要用游戏词，就写得和帮助里一模一样。

    旧 `game_id` 也认：改过名的游戏，之前敲惯 `/十连 arknights` 的人不必重新学。
    """
    needle = (word or "").strip().casefold()
    if not needle:
        return None
    for spec in specs():
        accepted = (spec.prefix, spec.game_id, *spec.legacy_ids)
        if needle in {name.casefold() for name in accepted}:
            return spec
    return None
