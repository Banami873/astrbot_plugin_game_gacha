"""`docs/API.md` 与代码互相钉住。

这份文档是包外的唯一契约：别人只该用这里列的名字。文档漂移有两种，两种都要红：

- **文档写了代码里没有的**：照着文档写的人会 `AttributeError`；
- **代码公开了文档没写的**：`__all__` 里加了名字、文档没跟上，等于没公开。

第三个检查是「有没有整块模块漏写」：`core/` 与 `app/` 里凡是声明了 `__all__` 的模块，
API.md 必须有一节。

`games/ark/` 与 `games/hsr/` 的子模块不在检查范围：它们包外不该直接 import，契约只有
运行时协议那两节。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

# 「## 十三、core/assets.py — 素材与缓存目录」→ core/assets.py
_SECTION = re.compile(r"^## [一二三四五六七八九十]+、([\w/]+\.py)")
_NAME = re.compile(r"^(?:async\s+)?([A-Za-z_]\w*)")
_NUMBER = re.compile(r"^## ([一二三四五六七八九十]+)、", re.M)
_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

# 文档把几个名字并在一行（`User / RegisterResult / SigninResult`），解析只取第一个。
# 这里登记这类行首名字，免得第二个以后的名字被当成「文档没写」。
_GROUPED = {"core/economy.py": ("User",)}


def _sections(api_path: Path) -> dict[str, list[str]]:
    """把 API.md 切成「模块路径 → 代码块里列出的名字」。

    Args:
        api_path: `docs/API.md` 的路径。

    Returns:
        键是相对插件根的文件路径，值是文档声称公开的名字，按出现顺序。
    """
    out: dict[str, list[str]] = {}
    current: str | None = None
    in_block = False
    for line in api_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            match = _SECTION.match(line)
            current = match.group(1) if match else None
            if current:
                out[current] = []
            in_block = False
            continue
        if line.startswith("```"):
            in_block = line.strip() == "```python"
            continue
        if not in_block or current is None:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        name = _NAME.match(stripped)
        if name:
            out[current].append(name.group(1))
    return out


def _module(pkg, rel_path: str):
    """按文档里的相对路径取模块。"""
    return pkg(rel_path.removesuffix(".py").replace("/", "."))


def _chinese_number(text: str) -> int:
    """把「十三」「二十」这类编号翻成数字。"""
    if text == "十":
        return 10
    if "十" not in text:
        return _DIGITS[text]
    head, _, tail = text.partition("十")
    return (_DIGITS[head] if head else 1) * 10 + (_DIGITS[tail] if tail else 0)


def test_documented_names_exist(pkg, plugin_dir):
    """文档列出的每个名字都真实存在，且在模块的 `__all__` 里。"""
    problems = []
    for rel_path, names in _sections(plugin_dir / "docs" / "API.md").items():
        module = _module(pkg, rel_path)
        exported = set(getattr(module, "__all__", ()))
        for name in names:
            if name in _GROUPED.get(rel_path, ()):
                continue
            if not hasattr(module, name):
                problems.append(f"{rel_path} 写了 {name}，模块里没有")
            elif name not in exported:
                problems.append(f"{rel_path} 的 {name} 没进 __all__")
    assert not problems, "\n".join(problems)


def test_public_modules_are_documented(pkg, plugin_dir):
    """`core/` 与 `app/` 里声明了 `__all__` 的模块，API.md 都得有一节。"""
    documented = set(_sections(plugin_dir / "docs" / "API.md"))
    missing = []
    for folder in ("core", "app"):
        for path in sorted((plugin_dir / folder).glob("*.py")):
            if path.name == "__init__.py":
                continue
            rel = f"{folder}/{path.name}"
            if getattr(_module(pkg, rel), "__all__", None) and rel not in documented:
                missing.append(rel)
    assert not missing, "API.md 少了这些模块：" + "、".join(missing)


def test_every_documented_module_loads(pkg, plugin_dir):
    """文档里写的路径都能 import——模块改名后这里先红。"""
    for rel_path in _sections(plugin_dir / "docs" / "API.md"):
        _module(pkg, rel_path)


def test_sections_are_numbered_in_order(plugin_dir):
    """小节编号从一到最后一节连续，重排时不留下重复的「十三」。"""
    text = (plugin_dir / "docs" / "API.md").read_text(encoding="utf-8")
    values = [_chinese_number(token) for token in _NUMBER.findall(text)]
    assert values == list(range(1, len(values) + 1)), f"编号不是从一连续排下来：{values}"


@pytest.mark.parametrize("rel_path", ["core/assets.py", "games/__init__.py"])
def test_new_contracts_are_listed(plugin_dir, rel_path):
    """这一版新增的契约面（素材目录、旧 id 别名）必须写在文档里。"""
    assert rel_path in _sections(plugin_dir / "docs" / "API.md")


def test_public_names_have_docstrings(pkg, plugin_dir):
    """`__all__` 里的函数与类都写摘要，有参数的还写 `Args:`。

    只查公开面：包外唯一能用的就是这些名字，读的人不需要再翻实现。
    """
    import inspect

    problems = []
    for rel_path in _sections(plugin_dir / "docs" / "API.md"):
        module = _module(pkg, rel_path)
        for name in getattr(module, "__all__", ()):
            obj = getattr(module, name, None)
            if obj is None or getattr(obj, "__module__", None) != module.__name__:
                continue
            if not (inspect.isfunction(obj) or inspect.isclass(obj)):
                continue
            if not (obj.__doc__ or "").strip():
                problems.append(f"{rel_path}.{name} 没有文档字符串")
                continue
            if not inspect.isfunction(obj):
                continue
            params = [
                p for p in inspect.signature(obj).parameters.values()
                if p.name not in ("self", "cls")
                and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
            ]
            if params and "Args:" not in obj.__doc__:
                problems.append(f"{rel_path}.{name} 有参数但没写 Args:")
    assert not problems, "\n".join(problems)
