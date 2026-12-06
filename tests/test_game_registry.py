"""注册表：谁发现了谁、单个包坏了会怎样、游戏词怎么翻。

这三件事都不该靠「读代码确认」——`games/__init__.py` 的扫描逻辑一旦退化成 import
副作用，热重载后注册表会静默变空，而每一条指令都只会回「没有可用游戏」。所以这里
真的建一个假游戏包、真的建一个坏包，跑一遍。
"""

from __future__ import annotations

import asyncio
import importlib
import shutil
import sys
from pathlib import Path

import pytest


class _Recorder:
    """记下 `logger.error` 的调用，用来断言「跳过时确实留了话」。"""

    def __init__(self):
        self.errors: list[str] = []

    def error(self, message, *args, **kwargs):  # noqa: ANN001 —— 签名跟 logger 一致
        self.errors.append(str(message))

    def debug(self, message, *args, **kwargs):  # noqa: ANN001
        return None

    def info(self, message, *args, **kwargs):  # noqa: ANN001
        return None

    def warning(self, message, *args, **kwargs):  # noqa: ANN001
        return None


@pytest.fixture()
def registry(pkg):
    return pkg("games")


def _make_package(plugin_dir: Path, name: str, body: str) -> Path:
    """在 `games/` 下真的建一个包子目录。调用方负责删。"""
    folder = plugin_dir / "games" / name
    folder.mkdir()
    (folder / "__init__.py").write_text(body, encoding="utf-8")
    importlib.invalidate_caches()
    return folder


def _drop_package(folder: Path, module_name: str) -> None:
    """删目录并清 `sys.modules`：不清理会让后面的用例以为这个游戏还在。"""
    for key in [key for key in sys.modules if key.startswith(module_name)]:
        sys.modules.pop(key, None)
    shutil.rmtree(folder, ignore_errors=True)
    importlib.invalidate_caches()


class TestDiscovery:
    def test_two_real_games_are_discovered_in_name_order(self, registry):
        ids = [spec.game_id for spec in registry.specs()]
        assert ids == ["ark", "hsr"]

    def test_prefixes_are_the_words_players_type(self, registry):
        prefixes = {spec.game_id: spec.prefix for spec in registry.specs()}
        assert prefixes == {"ark": "方舟", "hsr": "星铁"}

    def test_build_binds_shell_and_keeps_order(self, registry):
        shell = object()
        table = registry.build(shell)
        assert list(table) == ["ark", "hsr"]
        assert table["ark"].shell is shell
        assert table["hsr"].shell is shell

    def test_fake_package_is_discovered(self, registry, plugin_dir: Path):
        """塞一个只写 `GAME` 的包进来就能被扫到，删掉即消失。"""
        folder = _make_package(
            plugin_dir,
            "zz_fake_game",
            "from .. import GameSpec\n"
            "GAME = GameSpec(game_id='fake', prefix='测试', display_name='假游戏',"
            " create=lambda shell: object())\n",
        )
        try:
            assert "fake" in [spec.game_id for spec in registry.specs()]
            assert registry.find_game("测试").game_id == "fake"
            assert registry.build(None)["fake"] is not None
        finally:
            _drop_package(folder, "games.zz_fake_game")
        assert "fake" not in [spec.game_id for spec in registry.specs()]

    def test_broken_package_is_skipped_with_a_log(self, registry, plugin_dir: Path, monkeypatch):
        """一个包装不上：另一个照常在，日志里说清是哪个包。"""
        recorder = _Recorder()
        monkeypatch.setattr(registry, "logger", recorder)
        folder = _make_package(
            plugin_dir, "zz_broken_game", "raise RuntimeError('故意炸给你看')\n"
        )
        try:
            ids = [spec.game_id for spec in registry.specs()]
            assert ids == ["ark", "hsr"]
            assert any("zz_broken_game" in line for line in recorder.errors)
            assert any("故意炸给你看" in line for line in recorder.errors)
        finally:
            _drop_package(folder, "games.zz_broken_game")

    def test_package_without_game_is_ignored(self, registry, plugin_dir: Path):
        folder = _make_package(plugin_dir, "zz_plain_module", "VALUE = 1\n")
        try:
            assert [spec.game_id for spec in registry.specs()] == ["ark", "hsr"]
        finally:
            _drop_package(folder, "games.zz_plain_module")


class TestFindGame:
    @pytest.mark.parametrize(
        "word,expected",
        [
            ("方舟", "ark"),
            ("星铁", "hsr"),
            ("ark", "ark"),
            ("hsr", "hsr"),
            ("HSR", "hsr"),
            (" 方舟 ", "ark"),
        ],
    )
    def test_prefix_and_id_both_work(self, registry, word, expected):
        assert registry.find_game(word).game_id == expected

    @pytest.mark.parametrize("word", ["", "   ", "崩坏", "星", "zhe", "方舟十连"])
    def test_no_substring_no_guess(self, registry, word):
        """不做子串、不做拼音：`崩坏` 该留给池名解析，不能被猜成星铁。"""
        assert registry.find_game(word) is None


class _Event:
    """最小事件：只要 `run` 的未知动作分支用得上的那一件事。"""

    def plain_result(self, text: str) -> str:
        return text


def _collect(gen) -> str:
    import asyncio

    async def drain() -> list[str]:
        return [chunk async for chunk in gen]

    return "\n".join(asyncio.run(drain()))


class TestRunProtocol:
    """`run` 是外壳唯一认识的东西，契约必须写明。"""

    def test_action_tables_cover_the_shared_verbs(self, registry):
        for game_id, game in registry.build(None).items():
            names = set(game.action_table())
            missing = {"帮助", "签到", "单抽", "十连", "卡池查询", "仓库", "兑换", "抽数修改"} - names
            assert not missing, f"{game_id} 缺动作：{sorted(missing)}"

    def test_each_game_keeps_its_own_actions(self, registry):
        """星铁的 `星缘相邀` 不该出现在方舟的动作表里，反之亦然。"""
        table = registry.build(None)
        assert "星缘相邀" in table["hsr"].action_table()
        assert "自选" in table["ark"].action_table()
        assert "自选" not in table["hsr"].action_table()
        assert "星缘相邀" not in table["ark"].action_table()

    def test_unknown_action_names_the_game(self, registry):
        for game_id, game in registry.build(None).items():
            text = _collect(game.run("不存在的动作", _Event()))
            assert text == f"{game.display_name}没有「不存在的动作」这个动作"

    def test_run_reaches_the_action_body(self, registry):
        """帮助不需要数据也能答——这条同时证明 `run` 真的转到了指令体。"""
        ark = registry.build(None)["ark"]
        assert "■ 动作" in _collect(ark.run("帮助", _Event()))

    def test_args_are_passed_through_untouched(self, registry, pkg, monkeypatch):
        """外壳不解释参数：给什么转什么，连 `None`（从消息自己切）都原样保留。"""
        ark_commands = pkg("games.ark.commands")
        seen: list[object] = []

        async def fake_inventory(rt, event, args=None):
            seen.append(args)
            yield event.plain_result("ok")

        monkeypatch.setattr(ark_commands, "cmd_inventory", fake_inventory)
        ark = registry.build(None)["ark"]
        _collect(ark.run("仓库", _Event(), ["2"]))
        _collect(ark.run("仓库", _Event()))
        assert seen == [["2"], None]
