"""配置元数据：`_conf_schema.json` 是唯一真相源。

默认值、可取值范围、下拉取值与面板上的一行说明只写在那份文件里。本模块把它读成有类型
的值，别处一律经这里取，不再各存一份常量、也不在调用点自带默认值。

为什么不反过来（Python 定默认值、再生成 schema）：schema 是 AstrBot 加载配置时唯一认的
文件——面板的控件、条件显示、写进 `<插件>_config.json` 的初始值都由它决定。以它为源，
改一项只改一处；以 Python 为源，则要在提交前记得跑生成器，忘了就是静默漂移。

四条约定：

- **键是点号路径**，如 `timeouts.sandbox_ttl`。`multi_pull` 这类 object 是「节」，不是键。
- **读不存在的键抛 `KeyError`**，消息里带路径。拼错的键不该静默变成「没配」。
- **文件缺失或解析失败抛 `RuntimeError`**：插件本来就依赖这份文件，AstrBot 在加载
  schema 时也会失败，在这里早一点说清楚是哪一份、哪里坏。
- **返回的是副本**：`default_of` 给 list 时返回新列表，调用方改它不会污染缓存。

本模块不判断配置值合不合法：配置写坏时回落默认、超界夹到边界，是 `core/settings.py`
的事。这里只回答「schema 说它该是什么」。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

__all__ = [
    "SCHEMA_PATH",
    "bounds_of",
    "default_of",
    "entry_of",
    "kind_of",
    "leaves",
    "load",
    "options_of",
]

# 插件根目录下的那份 manifest。`core/` 的上一层就是根。
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "_conf_schema.json"


@lru_cache(maxsize=1)
def load() -> Mapping[str, Any]:
    """读 schema 原文。

    Returns:
        顶层字典，键是配置节的键名。

    Raises:
        RuntimeError: 文件不在、读不出来或不是 JSON 对象。
    """
    try:
        payload = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"配置 schema 不在：{SCHEMA_PATH}") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            f"配置 schema 读不出来（{SCHEMA_PATH}）：{type(exc).__name__}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"配置 schema 的顶层不是对象：{SCHEMA_PATH}")
    return payload


@lru_cache(maxsize=1)
def _index() -> dict[str, Mapping[str, Any]]:
    """点号路径 → 配置项。object 型的节也收进来，供 `kind_of` 与遍历用。

    只往 `type: object` 里递归：`list` 型也有 `items`，但那是元素的类型说明，不是子节。
    """
    found: dict[str, Mapping[str, Any]] = {}

    def walk(node: Mapping[str, Any], prefix: str) -> None:
        for key, entry in node.items():
            if not isinstance(entry, Mapping):
                continue
            path = f"{prefix}{key}"
            found[path] = entry
            if entry.get("type") == "object" and isinstance(entry.get("items"), Mapping):
                walk(entry["items"], path + ".")

    walk(load(), "")
    return found


def _is_section(entry: Mapping[str, Any]) -> bool:
    """是不是 object 型的节。"""
    return entry.get("type") == "object"


def entry_of(key: str) -> Mapping[str, Any]:
    """取一项的 schema 原文。

    Args:
        key: 点号路径，如 `timeouts.session_ttl`。

    Returns:
        该项的 schema 字典；调用方只读，别改它。

    Raises:
        KeyError: `key` 不在 schema 里。
    """
    try:
        return _index()[key]
    except KeyError:
        raise KeyError(f"配置键 {key} 不在 _conf_schema.json 里") from None


def kind_of(key: str) -> str:
    """取一项的类型（`bool` / `int` / `string` / `list` / `object` 等）。

    Args:
        key: 点号路径。

    Returns:
        schema 里写的 `type`。

    Raises:
        KeyError: `key` 不在 schema 里。
    """
    return str(entry_of(key).get("type") or "")


def default_of(key: str) -> Any:
    """取一项的默认值。

    Args:
        key: 点号路径。

    Returns:
        默认值。`list` 型返回新列表，改它不影响缓存。

    Raises:
        KeyError: `key` 不在 schema 里，或它是个 object（节本身没有默认值）。
    """
    entry = entry_of(key)
    if _is_section(entry):
        raise KeyError(f"配置键 {key} 是 object，没有默认值")
    value = entry.get("default")
    if isinstance(value, list):
        return list(value)
    if isinstance(value, dict):
        return dict(value)
    return value


def bounds_of(key: str) -> tuple[int, int] | None:
    """取一项的可取值范围。

    Args:
        key: 点号路径。

    Returns:
        `(min, max)`；schema 里没写这两个字段时返回 None。

    Raises:
        KeyError: `key` 不在 schema 里。
    """
    entry = entry_of(key)
    low, high = entry.get("min"), entry.get("max")
    if low is None or high is None:
        return None
    return int(low), int(high)


def options_of(key: str) -> tuple[str, ...]:
    """取下拉项的取值集合。

    Args:
        key: 点号路径。

    Returns:
        取值元组，顺序与面板一致；不是下拉项时返回空元组。

    Raises:
        KeyError: `key` 不在 schema 里。
    """
    options = entry_of(key).get("options")
    if not isinstance(options, list):
        return ()
    return tuple(str(item) for item in options)


def leaves() -> tuple[str, ...]:
    """列出所有叶子键（不含 object 型的节）。

    Returns:
        点号路径元组，按 schema 里的顺序。`history.scope_ark` 这类按游戏展开的键也在其中。
    """
    return tuple(
        path for path, entry in _index().items() if not _is_section(entry)
    )
