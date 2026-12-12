"""从 `_conf_schema.json` 生成文档里的配置表。

在 AstrBot 根目录执行：

    .venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_conf_docs.py
    .venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_conf_docs.py --check

表在文档里用成对注释标出来：

    <!-- BEGIN config:top -->
    ...
    <!-- END config:top -->

夹在标记之间的内容整块替换，标记外的文字仍是手写的。四块分别是顶层、`timeouts`、
`multi_pull`、`history`。

两处文档的说明列取的不一样：README 取 schema 的 `description`（短标签，给玩家看），
OPERATIONS 取 `hint`（完整说明，给管理员看）。默认值、区间与下拉取值一律来自 schema，
所以改配置项只改 `_conf_schema.json`，再跑一次本脚本。

`--check` 只比对不写盘，不一致时返回 1；`tests/test_conf_docs.py` 用它守「文档没落后」。
"""

from __future__ import annotations

import argparse
import importlib
import re
import sys
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1]

# 要改的两份文档，以及每块表用哪种写法。
DOCUMENTS: tuple[str, ...] = ("README.md", "docs/OPERATIONS.md")

# 顶层以外的三块 object。顺序就是文档里的顺序。
SECTIONS: tuple[str, ...] = ("timeouts", "multi_pull", "history")

# 标记之间可能还没有内容（新加一块时就是空的），所以不能要求 `<!-- END -->` 前有换行。
_BLOCK = re.compile(
    r"<!-- BEGIN (config:[a-z_]+) -->\n(?P<body>.*?)<!-- END \1 -->",
    re.DOTALL,
)

# 类型词：面板上看到的说法，不是 schema 里的英文。
_TYPE_WORDS = {
    "bool": "布尔",
    "int": "整数",
    "float": "小数",
    "string": "文本",
    "text": "多行文本",
    "list": "列表",
    "object": "组",
}


def _plugin_module(dotted: str):
    """按 AstrBot 的装载方式导入插件内的模块，理由同 `tools/selfcheck.py`。"""
    parents = PLUGIN_DIR.parents
    if len(parents) > 2:
        root = parents[2]
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        try:
            return importlib.import_module(f"data.plugins.{PLUGIN_DIR.name}.{dotted}")
        except ImportError:
            pass
    parent = str(PLUGIN_DIR.parent)
    if parent not in sys.path:
        sys.path.insert(0, str(parent))
    return importlib.import_module(f"{PLUGIN_DIR.name}.{dotted}")


def _cell(text: str) -> str:
    """表格单元格：竖线要转义，换行换成 `<br>`。"""
    return str(text).replace("|", r"\|").replace("\n", "<br>")


def _type_word(entry: dict) -> str:
    """类型列。下拉项写「下拉」，其余按 `type` 翻。"""
    if entry.get("options") and entry.get("type") == "string":
        return "下拉"
    return _TYPE_WORDS.get(str(entry.get("type")), str(entry.get("type")))


def _fmt_default(entry: dict) -> str:
    """默认值列。布尔写开/关，字符串加反引号，列表写「空」。"""
    value = entry.get("default")
    if entry.get("type") == "bool":
        return "开" if value else "关"
    if isinstance(value, list):
        return "空" if not value else "、".join(f"`{item}`" for item in value)
    if isinstance(value, str):
        return f"`{value}`" if value else "空"
    return str(value)


def _fmt_range(entry: dict) -> str:
    """区间列。整数写 `min–max`；下拉把取值列出来；其余写「—」。"""
    low, high = entry.get("min"), entry.get("max")
    if low is not None and high is not None:
        return f"{low}–{high}"
    options = entry.get("options")
    if options:
        return " / ".join(f"`{item}`" for item in options)
    return "—"


_COMMAND = re.compile(r"(?<!`)(/[\u4e00-\u9fff]+)(?!`)")


def _command_ticks(text: str) -> str:
    """把说明里的 `/指令` 包成行内代码，README 里读起来才像指令。"""
    return _COMMAND.sub(r"`\1`", text)


def _readme_text(entry: dict) -> str:
    """README 的说明列：一句话说明，下拉项把取值与中文标签一起列出，整数补上区间。

    README 是给玩家看的，表格保持三列；取值含义（`sandbox` 是沙盒档这类）写在这里，
    完整解释留给 OPERATIONS 的 `hint`。
    """
    text = _command_ticks(str(entry.get("description") or ""))
    options = entry.get("options")
    if options:
        labels = entry.get("labels") or options
        pairs = "、".join(f"`{option}` {label}" for option, label in zip(options, labels))
        text = f"{text}：{pairs}"
    low, high = entry.get("min"), entry.get("max")
    if low is not None and high is not None:
        text = f"{text}，{low}–{high} 之间"
    return text


def _rows(
    keys: list[str], entries: dict, *, doc: str, with_range: bool = False
) -> list[list[str]]:
    """按文档类型写出每一行的单元格。"""
    rows: list[str] = []
    for key in keys:
        entry = entries[key]
        if doc == "README.md":
            rows.append([f"`{key}`", _fmt_default(entry), _cell(_readme_text(entry))])
        else:
            row = [f"`{key}`", _type_word(entry), _fmt_default(entry)]
            if with_range:
                row.append(_fmt_range(entry))
            row.append(_cell(str(entry.get("hint") or entry.get("description") or "")))
            rows.append(row)
    return rows


def _table(header: list[str], rows: list[list[str]]) -> str:
    """拼一张 markdown 表。表头与每行的列数由调用方保持一致。"""
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def render(doc: str, schema: dict) -> dict[str, str]:
    """算出某份文档里四个标记块应有的内容。

    Args:
        doc: 文档的相对路径，`README.md` 或 `docs/OPERATIONS.md`。
        schema: `_conf_schema.json` 的原文。

    Returns:
        标记名 → 块内容（不含标记本身）。README 的表少类型列，OPERATIONS 的全一些。
    """
    top_keys = [key for key, entry in schema.items() if entry.get("type") != "object"]
    blocks: dict[str, str] = {}

    if doc == "README.md":
        blocks["config:top"] = _table(
            ["键", "默认", "说明"], _rows(top_keys, schema, doc=doc)
        )
        for section in SECTIONS:
            keys = list(schema[section]["items"])
            blocks[f"config:{section}"] = _table(
                ["键", "默认", "说明"],
                _rows(keys, schema[section]["items"], doc=doc),
            )
        return blocks

    blocks["config:top"] = _table(
        ["键", "类型", "默认", "说明"], _rows(top_keys, schema, doc=doc)
    )
    for section in SECTIONS:
        keys = list(schema[section]["items"])
        ranged = section == "timeouts"
        header = ["键", "类型", "默认"] + (["区间"] if ranged else []) + ["说明"]
        blocks[f"config:{section}"] = _table(
            header,
            _rows(keys, schema[section]["items"], doc=doc, with_range=ranged),
        )
    return blocks


def _splice(text: str, blocks: dict[str, str]) -> tuple[str, list[str]]:
    """把标记块换成新内容。

    Returns:
        `(新全文, 与旧内容不同的标记名)`。
    """
    changed: list[str] = []

    def swap(match: re.Match) -> str:
        name = match.group(1)
        body = blocks.get(name)
        if body is None:
            return match.group(0)
        if match.group("body").strip("\n") != body:
            changed.append(name)
        return f"<!-- BEGIN {name} -->\n{body}\n<!-- END {name} -->"

    return _BLOCK.sub(swap, text), changed


def build() -> dict[Path, str]:
    """算出两份文档的新全文。不改盘。"""
    schema = _plugin_module("core.config_spec").load()
    out: dict[Path, str] = {}
    for doc in DOCUMENTS:
        path = PLUGIN_DIR / doc
        text, _ = _splice(path.read_text(encoding="utf-8"), render(doc, schema))
        out[path] = text
    return out


def main(argv: list[str] | None = None) -> int:
    """命令入口。

    Args:
        argv: 命令行参数；None 时取 `sys.argv[1:]`。

    Returns:
        0 表示文档已是最新（或已写好）；`--check` 下有差异返回 1。
    """
    parser = argparse.ArgumentParser(description="生成文档里的配置表")
    parser.add_argument(
        "--check", action="store_true", help="只比对，不写盘；有差异返回 1"
    )
    args = parser.parse_args(argv)

    schema = _plugin_module("core.config_spec").load()
    stale: list[str] = []
    for doc in DOCUMENTS:
        path = PLUGIN_DIR / doc
        text = path.read_text(encoding="utf-8")
        updated, changed = _splice(text, render(doc, schema))
        if args.check:
            if changed:
                stale.append(f"{doc}：{'、'.join(changed)}")
            continue
        if changed:
            path.write_text(updated, encoding="utf-8", newline="\n")
            print(f"{doc}：已更新 {'、'.join(changed)}")

    if args.check:
        if stale:
            print("配置表与 schema 不一致，跑一次 tools/build_conf_docs.py：")
            print("\n".join(stale))
            return 1
        print("配置表与 schema 一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
