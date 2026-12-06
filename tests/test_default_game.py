"""每人一份默认游戏：盘上格式、原子写、损坏降级，以及 `/默认游戏` 的三条分支。

这一层最怕的不是写错，而是「写得半对」——存档里多一个不存在的 game_id、或者写盘写到
一半留下半个 JSON，都会在下一次启动时变成一句没人看得懂的报错。所以这里既测正常路径，
也测「替换失败」「文件损坏」「手改成 fgo」这三种坏天气。
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


class _Recorder:
    """替掉模块里的 logger，断言「坏天气确实留了话」。"""

    def __init__(self):
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, message, *args, **kwargs):  # noqa: ANN001
        self.errors.append(str(message))

    def warning(self, message, *args, **kwargs):  # noqa: ANN001
        self.warnings.append(str(message))

    def info(self, message, *args, **kwargs):  # noqa: ANN001
        return None

    def debug(self, message, *args, **kwargs):  # noqa: ANN001
        return None


LABELS = {"ark": "方舟", "hsr": "星铁"}


@pytest.fixture()
def defaults_mod(pkg):
    return pkg("core.defaults")


@pytest.fixture()
def store(defaults_mod, tmp_path: Path):
    """一个指向临时文件的表，认方舟与星铁两款游戏。"""
    return defaults_mod.Defaults(tmp_path / "default_game.json", labels=LABELS)


class TestStore:
    def test_roundtrip(self, store):
        assert store.get("10001", "qq") is None
        assert store.set("10001", "qq", "hsr") is True
        assert store.get("10001", "qq") == "hsr"

    def test_same_person_across_groups_and_private(self, store):
        """键只含 (uid, platform)：换群、私聊读到的都是同一个值。"""
        store.set("10001", "qq", "hsr")
        assert store.get("10001", "qq") == "hsr"

    def test_other_platform_is_another_person(self, store):
        store.set("10001", "qq", "hsr")
        assert store.get("10001", "telegram") is None

    def test_survives_restart(self, defaults_mod, tmp_path: Path):
        path = tmp_path / "default_game.json"
        defaults_mod.Defaults(path, labels=LABELS).set("10001", "qq", "hsr")
        reopened = defaults_mod.Defaults(path, labels=LABELS)
        assert reopened.get("10001", "qq") == "hsr"

    def test_write_only_touches_one_entry(self, store, tmp_path: Path):
        path = tmp_path / "default_game.json"
        store.set("10001", "qq", "hsr")
        store.set("10002", "qq", "ark")
        payload = json.loads(path.read_text("utf-8"))
        assert payload["version"] == 1
        assert payload["users"]["qq:10001"]["game"] == "hsr"
        assert payload["users"]["qq:10002"]["game"] == "ark"
        assert set(payload["users"]) == {"qq:10001", "qq:10002"}

    def test_unknown_game_is_rejected(self, store):
        assert store.set("10001", "qq", "fgo") is False
        assert store.get("10001", "qq") is None

    def test_clear_reports_whether_anything_was_there(self, store):
        assert store.clear("10001", "qq") is False
        store.set("10001", "qq", "hsr")
        assert store.clear("10001", "qq") is True
        assert store.get("10001", "qq") is None

    def test_describe_for_both_states(self, store):
        assert "还没设置" in store.describe("10001", "qq")
        store.set("10001", "qq", "hsr")
        text = store.describe("10001", "qq")
        assert text.startswith("星铁（") and "设置）" in text


class TestDisk:
    def test_no_file_until_first_write(self, tmp_path: Path, defaults_mod):
        path = tmp_path / "default_game.json"
        defaults_mod.Defaults(path, labels=LABELS)
        assert not path.exists()

    def test_replace_failure_keeps_old_file_and_memory_value(
        self, defaults_mod, store, tmp_path: Path, monkeypatch
    ):
        """写盘中途失败：盘上还是上一版完整 JSON，本次会话里新值照样生效。"""
        path = tmp_path / "default_game.json"
        store.set("10001", "qq", "ark")
        before = path.read_text("utf-8")

        def boom(*args, **kwargs):
            raise OSError("模拟写到一半被打断")

        monkeypatch.setattr(defaults_mod.os, "replace", boom)
        assert store.set("10001", "qq", "hsr") is True
        # 内存里已经改了，指令层不用等下一次重启
        assert store.get("10001", "qq") == "hsr"
        # 盘上仍是完整、可解析的旧版本
        assert path.read_text("utf-8") == before
        assert json.loads(path.read_text("utf-8"))["users"]["qq:10001"]["game"] == "ark"
        # 临时文件不留在目录里
        assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []

    def test_corrupt_file_is_quarantined(self, defaults_mod, tmp_path: Path, monkeypatch):
        recorder = _Recorder()
        monkeypatch.setattr(defaults_mod, "logger", recorder)
        path = tmp_path / "default_game.json"
        path.write_text("{ 这不是 JSON", encoding="utf-8")

        store = defaults_mod.Defaults(path, labels=LABELS)

        assert store.get("10001", "qq") is None
        assert not path.exists()
        assert [p.name for p in tmp_path.iterdir() if ".bad-" in p.name], "损坏的文件要留证"
        assert recorder.errors

    def test_wrong_shape_is_quarantined(self, defaults_mod, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(defaults_mod, "logger", _Recorder())
        path = tmp_path / "default_game.json"
        path.write_text('["不是对象"]', encoding="utf-8")
        store = defaults_mod.Defaults(path, labels=LABELS)
        assert store.get("10001", "qq") is None
        assert not path.exists()

    def test_unknown_game_in_file_reads_as_unset(self, defaults_mod, tmp_path: Path, monkeypatch):
        """手改成 fgo：读出来是「没设置」，并且日志里说清是哪一条。"""
        recorder = _Recorder()
        monkeypatch.setattr(defaults_mod, "logger", recorder)
        path = tmp_path / "default_game.json"
        path.write_text(
            json.dumps({"version": 1, "users": {"qq:10001": {"game": "fgo", "at": ""}}}),
            encoding="utf-8",
        )
        store = defaults_mod.Defaults(path, labels=LABELS)
        assert store.get("10001", "qq") is None
        assert any("fgo" in line for line in recorder.warnings)

    def test_labels_are_read_lazily(self, defaults_mod, tmp_path: Path):
        """注册表在运行期可能少一个游戏：传函数时当场取值，不缓存旧结论。"""
        games = {"ark": "方舟", "hsr": "星铁"}
        store = defaults_mod.Defaults(tmp_path / "d.json", labels=lambda: dict(games))
        store.set("10001", "qq", "hsr")
        games.pop("hsr")
        assert store.get("10001", "qq") is None
        # 原值仍留着：指令层要能说「它还没装载好」而不是「你没设置过」
        assert store.get_raw("10001", "qq") == "hsr"


# ---- `/默认游戏` ----------------------------------------------------------


class Shell:
    """够 `_default_game` 用就行：注册表、默认值表、身份。"""

    def __init__(self, defaults_mod, path: Path):
        self.games = {
            "ark": SimpleNamespace(prefix="方舟"),
            "hsr": SimpleNamespace(prefix="星铁"),
        }
        self.defaults = defaults_mod.Defaults(path, labels=self._game_labels)

    def _game_labels(self) -> dict[str, str]:
        return {game_id: game.prefix for game_id, game in self.games.items()}

    @staticmethod
    def _identity(event) -> tuple[str, str]:
        return event.get_sender_id(), event.get_platform_name() or "unknown"


class Event:
    def __init__(self, message: str, uid: str = "10001", platform: str = "qq"):
        self.message_str = message
        self._uid = uid
        self._platform = platform

    def get_sender_id(self) -> str:
        return self._uid

    def get_platform_name(self) -> str:
        return self._platform

    def plain_result(self, text: str) -> str:
        return text


def _collect(gen) -> str:
    async def drain() -> list[str]:
        return [chunk async for chunk in gen]

    return "\n".join(asyncio.run(drain()))


@pytest.fixture()
def cmd(pkg):
    return pkg("main")._default_game


@pytest.fixture()
def shell(defaults_mod, tmp_path: Path):
    return Shell(defaults_mod, tmp_path / "default_game.json")


class TestCommand:
    def test_no_argument_before_setting(self, cmd, shell):
        text = _collect(cmd(shell, Event("/默认游戏")))
        assert "还没设置" in text and "可用：方舟、星铁" in text

    def test_set_by_prefix_then_read_back(self, cmd, shell):
        assert "已设为星铁" in _collect(cmd(shell, Event("/默认游戏 星铁")))
        assert "星铁" in _collect(cmd(shell, Event("/默认游戏")))

    def test_set_by_game_id(self, cmd, shell):
        assert "已设为方舟" in _collect(cmd(shell, Event("/默认游戏 ark")))
        assert shell.defaults.get("10001", "qq") == "ark"

    def test_set_by_legacy_game_id(self, cmd, shell):
        """改名前的 `arknights` 还认：敲惯旧词的人不必重新学。"""
        assert "已设为方舟" in _collect(cmd(shell, Event("/默认游戏 arknights")))
        assert shell.defaults.get("10001", "qq") == "ark"

    def test_unknown_game_lists_the_available_ones(self, cmd, shell):
        text = _collect(cmd(shell, Event("/默认游戏 崩坏")))
        assert "没有叫「崩坏」的游戏" in text and "可用：方舟、星铁" in text
        assert shell.defaults.get("10001", "qq") is None

    @pytest.mark.parametrize("word", ["重置", "清除", "取消"])
    def test_reset_words_clear_the_value(self, cmd, shell, word):
        shell.defaults.set("10001", "qq", "hsr")
        assert "已清除" in _collect(cmd(shell, Event(f"/默认游戏 {word}")))
        assert shell.defaults.get("10001", "qq") is None

    def test_reset_when_nothing_is_set(self, cmd, shell):
        assert "本来就没设置" in _collect(cmd(shell, Event("/默认游戏 重置")))

    def test_each_person_has_their_own_value(self, cmd, shell):
        _collect(cmd(shell, Event("/默认游戏 星铁", uid="A")))
        _collect(cmd(shell, Event("/默认游戏 方舟", uid="B")))
        assert shell.defaults.get("A", "qq") == "hsr"
        assert shell.defaults.get("B", "qq") == "ark"
        assert "方舟" in _collect(cmd(shell, Event("/默认游戏", uid="B")))

    def test_without_registry_says_not_ready(self, cmd, shell):
        shell.games = {}
        assert "还没就绪" in _collect(cmd(shell, Event("/默认游戏")))
