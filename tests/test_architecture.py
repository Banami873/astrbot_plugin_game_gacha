"""core / app / games 的边界守卫。

`core/` 是与游戏无关的内核：概率数学、存档的通用表、卡池骨架。`app/` 是两款游戏共用的
流程（仓库菜单、抽卡编排）。一旦有人把某一款游戏的规则塞回去，抽卡逻辑就会重新长成
「只有那款游戏能用」的样子，而这件事没有任何一条普通用例会失败——它只是「以后加第三
款游戏时才发现地基是斜的」。所以用几条检查代替「靠人记得」：

1. `core/` 不许 import `games/`（哪怕只是拿一个常量）；
2. `core/` 的**代码**里不许出现方舟专有词；
3. `app/` 不许 import 任何具体游戏，代码里也不许出现方舟或星铁专有词；
4. 方舟 runtime 接的存档必须是方舟那一份，不能是 core 的通用句柄；
5. 外壳不许再长出任何游戏的字段；
6. 跨包 import 的名字必须在对方模块的 `__all__` 里——调用方只需要读公开面，不必翻实现。

注意第 2 条只看代码：注释与文档字符串不查。core 里的注释大量在解释「为什么方舟的
东西放在 games 而不在这里」，那些文字是要留着的。

第 4、5 条是踩过的坑：`main.py` 曾把 `Store` 从 `core.store` 导入，于是 `initialize()`
建出来的是通用句柄——库里三张表、`choice_of` 之类的方法一个都没有。所有用例都用
`__new__` 造实例、绕开 `initialize`，所以 594 条全部通过而线上第一条 `/十连 中坚` 就崩。
那次之后方舟的字段整体搬进了 `games/ark/runtime.py`，第 5 条就是防止它们游回外壳。
"""

from __future__ import annotations

import ast
import io
import tokenize
from dataclasses import dataclass
from pathlib import Path

# 出现在 core 的代码里就说明方舟语义回流的词。标识符类（英文）与文案类（中文）各列几个，
# 不求穷举——真正的守卫是第 1 条的 import 检查，这一条是补充。
#
# 英文写全名 `arknights`，不写 `ark`：三个字母太短，`mark` / `dark` / `park` 都会命中，
# 守卫会从「抓回流」变成「抓所有带这三个字母的单词」。
ARK_TERMS = (
    "干员",
    "寻访",
    "中坚",
    "联动",
    "潜能",
    "契约",
    "arknights",
    "gachaRuleType",
    "limited_char_id",
    "guarantee5",
)

# 星铁的专有词。第二个游戏接进来之后，同一套判据要守两条线：core 里不许有方舟语义，
# 也不许有星铁语义——否则「通用核心」又变成「先做了哪个游戏就长成哪个样子」。
HSR_TERMS = (
    "跃迁",
    "星铁",
    "星穹",
    "命途",
    "光锥",
    "星轨",
    "hsr",
)

# core/ 下的模块；新增 core 文件不需要改这里，用 glob 现取。
CORE_DIR = "core"

# 曾经长在 `main.py` 上、现在归 `games/<游戏>/runtime.py` 的字段。这串名字回到外壳，
# 就说明「外壳只认注册表」这条又破了。
GAME_FIELDS = (
    "store",
    "snapshot",
    "roster",
    "banners",
    "limited",
    "discounts",
    "category_map",
    "unimplemented",
    "channel_rules",
    "pity_groups",
    "up_rules",
    "select_rules",
    "reward_rules",
    "pick_rules",
)


def _core_files(plugin_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in (plugin_dir / CORE_DIR).glob("*.py")
        if "__pycache__" not in str(path)
    )


def _docstring_spans(tree: ast.AST) -> list[tuple[int, int]]:
    """所有文档字符串占据的行区间（1-based，闭区间）。"""
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        body = getattr(node, "body", [])
        if not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            spans.append((first.lineno, getattr(first, "end_lineno", first.lineno)))
    return spans


def code_only(source: str) -> str:
    """去掉注释与文档字符串后的源码。

    只删这两类：注释是给人解释边界的，文档字符串同理；别的字符串（报错文案）保留，
    因为「干员数据为空」这种话出现在 core 里同样是回流。
    """
    spans = _docstring_spans(ast.parse(source))

    def in_docstring(row: int) -> bool:
        return any(start <= row <= end for start, end in spans)

    pieces: list[str] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            continue
        if token.type == tokenize.STRING and in_docstring(token.start[0]):
            continue
        pieces.append(token.string)
    return "\n".join(pieces)


def imported_modules(source: str) -> list[str]:
    """源码里出现的所有 import 目标（`import a.b` 与 `from a.b import c` 都算）。"""
    modules: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")
    return modules


def game_imports(source: str) -> list[str]:
    """指向 games 包的 import。相对导入的 `module` 是点号串，按段判断而不是看前缀。"""
    hits = []
    for module in imported_modules(source):
        if any(part == "games" for part in module.split(".")):
            hits.append(module)
    return hits


def ark_wording(source: str) -> list[str]:
    """代码里出现的方舟专有词。"""
    text = code_only(source)
    return [term for term in ARK_TERMS if term in text]


def hsr_wording(source: str) -> list[str]:
    """代码里出现的星铁专有词。"""
    text = code_only(source)
    return [term for term in HSR_TERMS if term in text]


def _game_files(plugin_dir: Path, game: str) -> list[Path]:
    return sorted(
        path
        for path in (plugin_dir / "games" / game).rglob("*.py")
        if "__pycache__" not in str(path)
    )


def cross_game_imports(plugin_dir: Path, game: str, other: str) -> dict[str, list[str]]:
    """`games/<game>/` 里那些指向另一个游戏的 import。"""
    hits: dict[str, list[str]] = {}
    for path in _game_files(plugin_dir, game):
        found = [
            module
            for module in imported_modules(path.read_text(encoding="utf-8"))
            if other in module.split(".")
        ]
        if found:
            hits[str(path.relative_to(plugin_dir))] = found
    return hits


def test_core_does_not_import_games(plugin_dir: Path):
    offenders = {
        path.name: game_imports(path.read_text(encoding="utf-8"))
        for path in _core_files(plugin_dir)
    }
    offenders = {name: hits for name, hits in offenders.items() if hits}
    assert not offenders, f"core 里出现了指向 games 的 import：{offenders}"


def test_core_code_has_no_arknights_wording(plugin_dir: Path):
    offenders = {
        path.name: ark_wording(path.read_text(encoding="utf-8"))
        for path in _core_files(plugin_dir)
    }
    offenders = {name: hits for name, hits in offenders.items() if hits}
    assert not offenders, f"core 的代码里出现了方舟专有词：{offenders}"


def test_core_code_has_no_hsr_wording(plugin_dir: Path):
    offenders = {
        path.name: hsr_wording(path.read_text(encoding="utf-8"))
        for path in _core_files(plugin_dir)
    }
    offenders = {name: hits for name, hits in offenders.items() if hits}
    assert not offenders, f"core 的代码里出现了星铁专有词：{offenders}"


def test_games_do_not_import_each_other(plugin_dir: Path):
    """两个游戏平级：各自完整，共用的只有 core。

    允许互相 import 的后果不是报错，而是「改方舟顺手动了星铁」——两个模块从此只能一起改。
    """
    assert not cross_game_imports(plugin_dir, "ark", "hsr")
    assert not cross_game_imports(plugin_dir, "hsr", "ark")


def test_runtime_uses_the_game_store(pkg):
    """方舟 runtime 建库必须用方舟的 `Store`，不是 core 的通用句柄。

    通用句柄只有三张表、没有 `choice_of` / `read_pull_state` 这些方法，接错了的
    表现不是「报错」而是「抽卡到一半 AttributeError」，或者在空库上只剩三张表。

    建库这一步从 `main.py` 挪到了 `games/ark/runtime.py`，检查跟着挪——守的
    一直是「谁建库、用哪个 Store」，不是某个文件里有没有这个名字。
    """
    runtime_mod = pkg("games.ark.runtime")
    game_store = pkg("games.ark.store")
    assert runtime_mod.Store is game_store.Store


def test_shell_has_no_game_fields(plugin_dir: Path):
    """外壳不许再长出方舟的字段。

    `self.store` / `self.snapshot` 这些名字回到 `main.py`，就意味着外壳又开始认识
    某个游戏的装载结果；接着「外壳改了一行、业务没跟上」就会重新变成可能。字段该挂在
    `games/<游戏>/runtime.py` 上，外壳只留 `self.games` 这本注册表。
    """
    tree = ast.parse((plugin_dir / "main.py").read_text(encoding="utf-8"))
    hits = sorted(
        {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "self"
            and node.attr in GAME_FIELDS
        }
    )
    assert not hits, f"外壳又长出了游戏字段：{hits}（应挂到 games/<游戏>/ 上）"


def test_guard_catches_game_import(tmp_path: Path):
    """守卫本身要能红：否则它只是装饰。"""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "from ...games.ark import engine\n", encoding="utf-8"
    )
    # 相对导入的层级记在 `level` 上，`module` 只剩点分路径
    assert game_imports(sample.read_text(encoding="utf-8")) == ["games.ark"]


def test_guard_catches_wording_but_ignores_comments(tmp_path: Path):
    source = (
        "# 干员字典在 games/ark/roster.py，这里故意不提\n"
        '"""文档字符串里写「寻访」也不算违规。"""\n'
        "POOL = '干员'\n"
    )
    assert ark_wording(source) == ["干员"]


# ---- 层边界：app 不许 import 具体游戏；跨包只调对方 __all__ 里的名字 ----------


def _source_files(plugin_dir: Path) -> list[Path]:
    """插件里所有要检查的源码。测试目录不在边界内（用例可以直接看内部模块）。"""
    files: list[Path] = []
    for path in sorted(plugin_dir.rglob("*.py")):
        rel = path.relative_to(plugin_dir)
        if "__pycache__" in rel.parts or rel.parts[0] == "tests":
            continue
        files.append(path)
    return files


def _pkg_segments(path: Path, plugin_dir: Path) -> list[str]:
    """文件所在的包，例如 `core/store.py` → `["core"]`，`main.py` → `[]`。"""
    parts = list(path.relative_to(plugin_dir).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    elif parts:
        parts.pop()
    return parts


def _target_segments(source_pkg: list[str], level: int, module: str) -> list[str]:
    """把相对导入还原成包段。`level` 是点号个数：1 指当前包，2 指父包。"""
    if level == 0:
        return module.split(".") if module else []
    base = source_pkg[: max(0, len(source_pkg) - (level - 1))]
    return base + (module.split(".") if module else [])


def _module_file(plugin_dir: Path, segments: list[str]) -> Path | None:
    if not segments:
        return None
    base = plugin_dir.joinpath(*segments)
    if base.is_dir():
        return base / "__init__.py"
    candidate = base.with_suffix(".py")
    return candidate if candidate.exists() else None


def _exported(path: Path) -> set[str] | None:
    """模块的 `__all__`；没有声明时返回 `None`。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == "__all__"
            for target in node.targets
        ):
            continue
        if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
            return {
                element.value
                for element in node.value.elts
                if isinstance(element, ast.Constant)
                and isinstance(element.value, str)
            }
    return None


def _same_package(source: list[str], target: list[str]) -> bool:
    if source[:1] != target[:1]:
        return False
    # 两个游戏是平级包：`games/ark` 与 `games/hsr` 不算同一个包。
    if source[:1] == ["games"]:
        return source[1:2] == target[1:2]
    return True


@dataclass(frozen=True)
class ImportHit:
    """一条跨包 import。`names` 是 `from X import names` 里的那些名字。"""

    path: str
    target: str
    names: tuple[str, ...]


def cross_package_imports(plugin_dir: Path) -> list[ImportHit]:
    """所有跨包、且带了具体名字的 import。

    只挑 `from X import a, b`：`import X` 与 `from . import x` 不会把内部名字挖出来，
    不在这一条的管辖内。绝对导入（`from pathlib import Path`）是标准库或第三方，跳过。
    """
    hits: list[ImportHit] = []
    for path in _source_files(plugin_dir):
        source_pkg = _pkg_segments(path, plugin_dir)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or node.level == 0:
                continue
            target = _target_segments(source_pkg, node.level, node.module or "")
            if not target or _same_package(source_pkg, target):
                continue
            names = tuple(alias.name for alias in node.names)
            hits.append(
                ImportHit(
                    path=str(path.relative_to(plugin_dir)),
                    target=".".join(target),
                    names=names,
                )
            )
    return hits


def test_app_does_not_import_games(plugin_dir: Path):
    """`app/` 里出现具体游戏，就说明那段流程没能做到「只差数据与文案」。"""
    offenders = {
        hit.path: hit.target
        for hit in cross_package_imports(plugin_dir)
        if hit.path.startswith("app" + "/") and hit.target.split(".")[0] == "games"
    }
    assert not offenders, f"app 里出现了指向具体游戏的 import：{offenders}"


def test_app_code_has_no_game_wording(plugin_dir: Path):
    offenders: dict[str, list[str]] = {}
    for path in sorted((plugin_dir / "app").rglob("*.py")):
        if "__pycache__" in str(path):
            continue
        source = path.read_text(encoding="utf-8")
        found = ark_wording(source) + hsr_wording(source)
        if found:
            offenders[str(path.relative_to(plugin_dir))] = found
    assert not offenders, f"app 的代码里出现了某一款游戏的专有词：{offenders}"


def test_cross_package_imports_use_public_names(plugin_dir: Path):
    """跨包 import 的每个名字都要在对方的 `__all__` 里。

    这条守的不是「写得对不对」，而是「维护者需要读多少」：公开面之外的调用会把人逼进
    实现细节。报错里直接给正确写法。
    """
    problems: list[str] = []
    for hit in cross_package_imports(plugin_dir):
        target_file = _module_file(plugin_dir, hit.target.split("."))
        if target_file is None:
            problems.append(f"{hit.path}：找不到模块 {hit.target}")
            continue
        exported = _exported(target_file)
        for name in hit.names:
            if name == "*":
                problems.append(f"{hit.path}：不许 `from {hit.target} import *`")
                continue
            if exported is None:
                if _module_file(plugin_dir, hit.target.split(".") + [name]) is not None:
                    continue  # 拿的是子模块，不是模块里的名字
                problems.append(
                    f"{hit.path}：`{hit.target}` 没有声明 __all__，"
                    f"跨包用的 `{name}` 无从判断是否公开"
                )
                continue
            if name in exported:
                continue
            if _module_file(plugin_dir, hit.target.split(".") + [name]) is not None:
                continue
            problems.append(
                f"{hit.path}：`{name}` 不在 `{hit.target}` 的 __all__ 里；"
                "要么改用公开名，要么在对方模块把它公开"
            )
    assert not problems, "\n".join(problems)

