"""回复文案里不许出现旧指令名。

玩家照着回复里的提示敲指令。提示里写着 `/潜能仓库 2`、`/自选`、`/星铁十连`，而这些名字
在 v0.5 已经不通——等于每一条提示都在把人往墙上引。

扫的是**字符串字面量**（AST），不是源码全文：注释与文档字符串里提到旧名是合理的（比如
说明「v0.5 删了 `/星铁十连`」），但会发给玩家的那句话里不该有。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

RETIRED: tuple[str, ...] = (
    "方舟抽卡帮助", "星铁帮助", "方舟单抽", "星铁单抽", "方舟十连", "星铁十连",
    "方舟卡池查询", "星铁卡池", "方舟潜能仓库", "星铁仓库", "方舟契约兑换", "星铁兑换",
    "方舟抽数修改", "星铁抽数修改", "方舟自选", "星铁星缘相邀", "星铁常驻自选",
    "方舟抽卡签到", "星铁签到",
)

# 旧名的「裸命令」形态（`/自选`、`/潜能仓库`、`/契约兑换`）也要扫：它们不在 19 条全名里，
# 但同样是已经在 v0.5 失效的写法。
FORBIDDEN: tuple[str, ...] = tuple(f"/{name}" for name in RETIRED) + (
    "/自选", "/潜能仓库", "/契约兑换",
)


def _string_literals(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # 文档字符串是给维护者看的，不是发给玩家的；跳过。
            if isinstance(getattr(node, "parent", None), ast.Expr):
                continue
            found.append((node.lineno, node.value))
    return found


def _docstring_lines(path: Path) -> set[int]:
    """模块 / 类 / 函数的文档字符串所在行——它们可以提到旧名。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                if isinstance(first.value.value, str):
                    lines.update(range(first.lineno, first.end_lineno + 1))
    return lines


@pytest.fixture(scope="module")
def offenders(plugin_dir: Path):
    bad = []
    for path in sorted((plugin_dir / "games").rglob("*.py")):
        skip = _docstring_lines(path)
        for lineno, text in _string_literals(path):
            if lineno in skip:
                continue
            for name in FORBIDDEN:
                if name in text:
                    bad.append(f"{path.relative_to(plugin_dir)}:{lineno} 含 {name}")
    return bad


def test_no_retired_command_in_reply_copy(offenders):
    assert offenders == [], "\n".join(offenders)
