"""字体的两层：运行时目录 `<data>/assets/fonts/` 优先，包内作兜底。

钉四件事：

1. 方舟按「运行时 → 包内本游戏 → 包内共享」找；
2. 星铁同顺序，槽位值支持回退链；
3. 链首缺字时**整个槽位**让给链上第二套，不逐字符混排；
4. 槽位没配、文件也都没有时走内置兜底，不抛异常。
"""

from __future__ import annotations

import json

import pytest

PLUGIN = "data.plugins.astrbot_plugin_game_gacha"


def _ark_assets(pkg, tmp_path, chain, *, data_files=(), package_files=(), shared_files=()):
    """搭一个方舟素材仓库：包内 `resources/ark/fonts` + 共享 `resources/fonts`。"""
    res = tmp_path / "resources"
    fonts = res / "ark" / "fonts"
    (fonts / "ui").mkdir(parents=True)  # 无关，只是让目录结构像真的
    (fonts / "fonts.json").write_text(
        json.dumps({"default": chain, "slots": {}}), encoding="utf-8"
    )
    for name in package_files:
        (fonts / name).write_bytes(b"package")
    (res / "fonts").mkdir(exist_ok=True)
    for name in shared_files:
        (res / "fonts" / name).write_bytes(b"shared")
    assets = pkg("games.ark.render.assets")
    instance = assets.Assets(res / "ark", data_dir=tmp_path / "data")
    layer = instance.data_font_dir
    assert layer is not None
    layer.mkdir(parents=True, exist_ok=True)
    for name in data_files:
        (layer / name).write_bytes(b"runtime")
    return instance, fonts, layer


class TestArkFontChain:
    def test_runtime_layer_comes_first(self, pkg, tmp_path):
        instance, fonts, layer = _ark_assets(
            pkg,
            tmp_path,
            ["a.ttf", "b.ttf"],
            data_files=["a.ttf"],
            package_files=["b.ttf"],
        )
        assert instance.font_chain("default") == [layer / "a.ttf", fonts / "b.ttf"]

    def test_package_used_when_runtime_empty(self, pkg, tmp_path):
        instance, fonts, _layer = _ark_assets(
            pkg, tmp_path, ["a.ttf"], package_files=["a.ttf"]
        )
        assert instance.font_chain("default") == [fonts / "a.ttf"]

    def test_shared_package_dir_is_last_resort(self, pkg, tmp_path):
        instance, _fonts, _layer = _ark_assets(
            pkg, tmp_path, ["a.ttf"], shared_files=["a.ttf"]
        )
        assert instance.font_chain("default") == [tmp_path / "resources" / "fonts" / "a.ttf"]

    def test_missing_font_gives_empty_chain(self, pkg, tmp_path):
        instance, _fonts, _layer = _ark_assets(pkg, tmp_path, ["ghost.ttf"])
        assert instance.font_chain("default") == []

    def test_without_data_dir_only_package(self, pkg, tmp_path):
        res = tmp_path / "resources" / "ark"
        (res / "fonts").mkdir(parents=True)
        (res / "fonts" / "fonts.json").write_text(
            json.dumps({"default": ["a.ttf"], "slots": {}}), encoding="utf-8"
        )
        (res / "fonts" / "a.ttf").write_bytes(b"package")
        instance = pkg("games.ark.render.assets").Assets(res)
        assert instance.data_font_dir is None
        assert instance.font_chain("default") == [res / "fonts" / "a.ttf"]


def _hsr_assets(pkg, tmp_path, fonts_doc, *, data_files=(), package_files=()):
    """搭一个星铁素材仓库：`resources/hsr/ui` 放 fonts.json，包内字体也在那儿。"""
    res = tmp_path / "resources"
    ui = res / "hsr" / "ui"
    ui.mkdir(parents=True)
    (ui / "fonts.json").write_text(json.dumps(fonts_doc), encoding="utf-8")
    for name in package_files:
        (ui / name).write_bytes(b"package")
    assets = pkg("games.hsr.render.assets")
    instance = assets.Assets(res)
    instance.configure(data_dir=tmp_path / "data")
    instance.font_layer.mkdir(parents=True, exist_ok=True)
    for name in data_files:
        (instance.font_layer / name).write_bytes(b"runtime")
    return instance, ui


class TestHsrFontChain:
    def test_runtime_layer_comes_first(self, pkg, tmp_path):
        instance, ui = _hsr_assets(
            pkg,
            tmp_path,
            {"default": ["zh.woff2", "harm.ttf"], "slots": {}},
            data_files=["zh.woff2"],
            package_files=["harm.ttf"],
        )
        assert instance.font_chain("default") == [
            instance.font_layer / "zh.woff2",
            ui / "harm.ttf",
        ]
        assert instance.font_path("default") == instance.font_layer / "zh.woff2"

    def test_slot_value_can_be_a_chain(self, pkg, tmp_path):
        instance, ui = _hsr_assets(
            pkg,
            tmp_path,
            {"default": "harm.ttf", "slots": {"name": ["zh.woff2", "harm.ttf"]}},
            package_files=["harm.ttf"],
        )
        # 只有链尾存在时链也只有一项，取它
        assert instance.font_chain("name") == [ui / "harm.ttf"]

    def test_missing_primary_falls_back_for_whole_slot(self, pkg, tmp_path):
        instance, ui = _hsr_assets(
            pkg,
            tmp_path,
            {"default": ["zh.woff2", "harm.ttf"], "slots": {"name": ["zh.woff2", "harm.ttf"]}},
            package_files=["zh.woff2", "harm.ttf"],
        )
        instance.missing_chars = lambda path, chars: ["姬"]  # 链首缺字
        assert instance.verify_text_coverage({"姬"}) == ["姬"]
        assert instance.font_path("name") == ui / "harm.ttf"

    def test_covered_slot_keeps_primary(self, pkg, tmp_path):
        instance, ui = _hsr_assets(
            pkg,
            tmp_path,
            {"default": ["zh.woff2", "harm.ttf"], "slots": {"name": ["zh.woff2", "harm.ttf"]}},
            package_files=["zh.woff2", "harm.ttf"],
        )
        instance.missing_chars = lambda path, chars: []
        assert instance.verify_text_coverage({"姬"}) == []
        assert instance.font_path("name") == ui / "zh.woff2"

    def test_recheck_can_restore_primary(self, pkg, tmp_path):
        """字体补齐后再装载一次，上一次的「换链」判定要失效。"""
        instance, ui = _hsr_assets(
            pkg,
            tmp_path,
            {"default": ["zh.woff2", "harm.ttf"], "slots": {"name": ["zh.woff2", "harm.ttf"]}},
            package_files=["zh.woff2", "harm.ttf"],
        )
        instance.missing_chars = lambda path, chars: ["姬"]
        instance.verify_text_coverage({"姬"})
        assert instance.font_path("name") == ui / "harm.ttf"

        instance.missing_chars = lambda path, chars: []
        instance.verify_text_coverage({"姬"})
        assert instance.font_path("name") == ui / "zh.woff2"

    def test_icon_slot_uses_bundled_icon_font(self, pkg, tmp_path):
        instance, _ui = _hsr_assets(
            pkg,
            tmp_path,
            {"default": ["zh.woff2", "harm.ttf"], "slots": {"star": "hsr-icon.ttf"}},
        )
        assert instance.font_path("star").name == "hsr-icon.ttf"

    def test_unknown_slot_falls_back_without_raising(self, pkg, tmp_path):
        instance, _ui = _hsr_assets(pkg, tmp_path, {"default": "ghost.ttf", "slots": {}})
        # 配置里没有、盘上也没有：退回内置候选链的最后一项，不抛异常
        assert instance.font_path("default").name.endswith(".ttf")
