"""文档里的配置表是产物：落后于 schema 就红。

两份文档各四块表，夹在 `<!-- BEGIN config:… -->` 与 `<!-- END config:… -->` 之间。这里不
比较整份文档（标记外的文字是手写的），只比较每一块：生成器现在算出来的内容，必须与库内
文件里那一块一字不差。

`tools/build_conf_docs.py --check` 是同一件事的命令行版本；这里再断一次，是因为 `pytest`
经常是唯一的提交前动作，光靠「记得跑脚本」守不住。
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def schema(pkg):
    return pkg("core.config_spec").load()


def _blocks(text: str, conf_docs_mod) -> dict[str, str]:
    return {
        match.group(1): match.group("body").strip("\n")
        for match in conf_docs_mod._BLOCK.finditer(text)
    }


def test_documents_carry_every_block(conf_docs_mod, plugin_dir):
    """四块表都要在，标记不能被手改掉——少了标记，生成器就再也不管那一段了。"""
    expected = {"config:top", *(f"config:{name}" for name in conf_docs_mod.SECTIONS)}
    for doc in conf_docs_mod.DOCUMENTS:
        found = _blocks((plugin_dir / doc).read_text(encoding="utf-8"), conf_docs_mod)
        assert set(found) == expected, f"{doc} 缺块：{sorted(expected - set(found))}"


def test_blocks_match_the_generator(conf_docs_mod, plugin_dir, schema):
    """每一块都与现场生成的结果一致。"""
    stale = []
    for doc in conf_docs_mod.DOCUMENTS:
        found = _blocks((plugin_dir / doc).read_text(encoding="utf-8"), conf_docs_mod)
        for name, body in conf_docs_mod.render(doc, schema).items():
            if found.get(name) != body:
                stale.append(f"{doc} 的 {name} 与 schema 不一致")
    assert not stale, "\n".join(stale) + "\n跑一次 tools/build_conf_docs.py"


def test_every_key_is_listed(conf_docs_mod, plugin_dir, schema):
    """schema 的每个非 object 键都要在 README 的表里出现，否则生成器漏了某一段。"""
    text = (plugin_dir / "README.md").read_text(encoding="utf-8")
    missing = [
        key for key, entry in schema.items() if entry.get("type") != "object" and f"`{key}`" not in text
    ]
    for section in conf_docs_mod.SECTIONS:
        for key in schema[section]["items"]:
            if f"`{key}`" not in text:
                missing.append(f"{section}.{key}")
    assert not missing, "README 的配置表里没有：" + "、".join(missing)


def test_check_mode_passes(conf_docs_mod, capsys):
    """命令行 `--check` 与上面几条结论一致。"""
    assert conf_docs_mod.main(["--check"]) == 0
    assert "一致" in capsys.readouterr().out


def test_check_mode_reports_a_hand_edit(conf_docs_mod, plugin_dir):
    """手改一块表之后，`--check` 要指出来是哪一块。"""
    text = (plugin_dir / "README.md").read_text(encoding="utf-8")
    blocks = conf_docs_mod.render("README.md", conf_docs_mod._plugin_module("core.config_spec").load())
    blocks["config:top"] = blocks["config:top"].replace("| `enable_image` |", "| `enable_image` | 开 |")
    _, changed = conf_docs_mod._splice(text, blocks)
    assert changed == ["config:top"]
