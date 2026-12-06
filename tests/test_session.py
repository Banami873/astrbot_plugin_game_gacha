"""会话表：单会话、超时、按 `owner` 投递、与反问互斥。

这一层只测「谁收这条裸消息」和「什么时候不该收」，不测任何游戏语义——各游戏的
认人名/序号规则在 `test_choice.py` / `test_standard_claim.py` 里。
"""

from __future__ import annotations

import time

import pytest

from test_isolation import FakeEvent, run


@pytest.fixture()
def plugin(make_ark_plugin):
    """只要外壳：会话与转调都不读存档。"""
    return make_ark_plugin()


class _Task:
    """只记「被取消过」的最小任务替身。"""

    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _Game:
    """一个只会回一句话的游戏运行时。"""

    def __init__(self, reply: str = "收到") -> None:
        self.reply = reply
        self.seen: list[tuple[str, object]] = []

    async def on_free_text(self, event, current):
        self.seen.append((event.message_str, current))
        yield event.plain_result(self.reply)


def _session(session_mod, *, owner: str = "ark", ttl: float = 300.0, **fields):
    return session_mod.Session(
        owner=owner,
        kind=fields.pop("kind", "choice"),
        label=fields.pop("label", "方舟 自选"),
        reopen=fields.pop("reopen", "/抽卡 方舟 自选"),
        expires=time.time() + ttl,
        **fields,
    )


def test_open_replaces_and_returns_old(session_mod, plugin):
    key = ("10001", "qq")
    first = _session(session_mod, label="仓库")
    session_mod.open(plugin, key, first)
    second = _session(session_mod, label="方舟 自选")

    assert session_mod.open(plugin, key, second) is first
    assert session_mod.get(plugin, key) is second
    assert session_mod.takeover_note(first) == "（已取消上一个：仓库）"


def test_open_cancels_pending_prompt(session_mod, plugin):
    """反问与会话互斥：开会话必须把「你要抽哪个？」收掉。"""
    key = ("10001", "qq")
    task = _Task()
    plugin._pending = {key: type("P", (), {"task": task})()}

    session_mod.open(plugin, key, _session(session_mod))

    assert plugin._pending == {}
    assert task.cancelled


def test_bare_message_without_session_passes_through(cli, plugin):
    event = FakeEvent(message="3")
    assert run(cli.dispatch_session(plugin, event)) == ""


def test_slash_command_passes_through(cli, plugin, session_mod):
    key = ("10001", "qq")
    game = _Game()
    plugin.games = {"ark": game}
    session_mod.open(plugin, key, _session(session_mod))

    assert run(cli.dispatch_session(plugin, FakeEvent(message="/十连 方舟"))) == ""
    assert game.seen == []
    # 指令不该顺手作废会话：玩家可能发错了，回来还能接着选。
    assert session_mod.get(plugin, key) is not None


def test_expired_session_reports_reopen(cli, plugin, session_mod):
    key = ("10001", "qq")
    session_mod.open(plugin, key, _session(session_mod, ttl=-1))

    text = run(cli.dispatch_session(plugin, FakeEvent(message="3")))

    assert "方舟 自选已超时，请重新发 /抽卡 方舟 自选" in text
    assert session_mod.get(plugin, key) is None


def test_message_goes_to_owner_only(cli, plugin, session_mod):
    """同时挂着两个游戏时，裸消息只给会话表上写着的那个（v0.4 的误吞）。"""
    ark, hsr = _Game("方舟收到"), _Game("星铁收到")
    plugin.games = {"ark": ark, "hsr": hsr}
    session_mod.open(
        plugin,
        ("10001", "qq"),
        _session(session_mod, owner="hsr", label="星铁 常驻自选"),
    )

    text = run(cli.dispatch_session(plugin, FakeEvent(message="2")))

    assert text == "星铁收到"
    assert ark.seen == []
    assert len(hsr.seen) == 1


def test_missing_owner_drops_session(cli, plugin, session_mod):
    """会话的主人没注册（包坏了 / 被卸载）：丢掉会话，别让这条消息永远被吞。"""
    key = ("10001", "qq")
    session_mod.open(plugin, key, _session(session_mod, owner="gone"))

    assert run(cli.dispatch_session(plugin, FakeEvent(message="3"))) == ""
    assert session_mod.get(plugin, key) is None


def test_cancel_all_clears_table(session_mod, plugin):
    session_mod.open(plugin, ("a", "qq"), _session(session_mod))
    session_mod.cancel_all(plugin)
    assert session_mod.table(plugin) == {}
