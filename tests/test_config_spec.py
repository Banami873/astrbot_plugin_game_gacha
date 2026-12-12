"""`core/config_spec.py`：schema 读得对不对。

这层没有业务规则，只有「原文怎么写，读出来就是什么样」。所以断言的写法是**往返**：从
schema 原文取一遍、从访问器取一遍，两者必须一样；不在这里抄一份键表或默认值，否则又
多出一份需要同步的副本。

读不存在的键要抛错，这是本模块唯一刻意的严格处：拼错的键若静默返回 None，配置就会
安静地不生效。
"""

from __future__ import annotations

import json

import pytest


@pytest.fixture(scope="module")
def spec(pkg):
    return pkg("core.config_spec")


@pytest.fixture(scope="module")
def schema(spec):
    return spec.load()


def _walk(node, prefix=""):
    """schema 原文里的 (点号路径, 配置项)。"""
    for key, entry in node.items():
        path = f"{prefix}{key}"
        yield path, entry
        if entry.get("type") == "object" and isinstance(entry.get("items"), dict):
            yield from _walk(entry["items"], path + ".")


def test_schema_path_is_the_manifest(spec, plugin_dir):
    assert spec.SCHEMA_PATH == plugin_dir / "_conf_schema.json"
    assert spec.SCHEMA_PATH.exists()


def test_load_matches_the_file(spec, schema, plugin_dir):
    on_disk = json.loads((plugin_dir / "_conf_schema.json").read_text("utf-8"))
    assert schema == on_disk


def test_load_is_cached(spec):
    assert spec.load() is spec.load()


def test_every_path_resolves(spec, schema):
    for path, entry in _walk(schema):
        assert spec.entry_of(path) is entry, path
        assert spec.kind_of(path) == entry["type"], path


def test_leaves_are_exactly_the_non_object_entries(spec, schema):
    on_disk = {
        path for path, entry in _walk(schema) if entry.get("type") != "object"
    }
    assert set(spec.leaves()) == on_disk
    assert len(spec.leaves()) == len(set(spec.leaves())), "叶子键重复"


def test_default_of_matches_the_declared_default(spec, schema):
    for path, entry in _walk(schema):
        if entry.get("type") == "object":
            continue
        assert spec.default_of(path) == entry.get("default"), path


def test_object_has_no_default(spec, schema):
    for path, entry in _walk(schema):
        if entry.get("type") != "object":
            continue
        with pytest.raises(KeyError):
            spec.default_of(path)


def test_bounds_of_matches_the_declared_range(spec, schema):
    for path, entry in _walk(schema):
        if entry.get("type") == "object":
            continue
        low, high = entry.get("min"), entry.get("max")
        if low is None or high is None:
            assert spec.bounds_of(path) is None, path
        else:
            assert spec.bounds_of(path) == (low, high), path
            assert low < high, f"{path} 的区间是空的"


def test_options_of_matches_the_declared_options(spec, schema):
    for path, entry in _walk(schema):
        declared = entry.get("options")
        if not isinstance(declared, list):
            assert spec.options_of(path) == (), path
        else:
            assert spec.options_of(path) == tuple(declared), path


def test_missing_key_names_the_path(spec):
    with pytest.raises(KeyError) as caught:
        spec.default_of("timeouts.sandbox_tl")
    assert "timeouts.sandbox_tl" in str(caught.value)

    with pytest.raises(KeyError):
        spec.bounds_of("没有这个键")
    with pytest.raises(KeyError):
        spec.options_of("多抽")


def test_list_default_is_a_copy(spec):
    key = "history.pools_ark"
    first = spec.default_of(key)
    first.append("手改的名字")
    assert spec.default_of(key) == []
