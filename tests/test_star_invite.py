"""星缘相邀：13 位编号 + 一条消息设 7 位。

重点是两件事：**序号能认**，以及**失败不落库、不保留半份结果**。后者是本轮纠正过的
口径——玩家可能想换掉已给的某一位，替他留着等于替他做决定。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from astrbot.api.star import StarTools

UID = "10001"
PLATFORM = "qq_official"


class StubEvent:
    def __init__(self, message: str = ""):
        self.sender_id = UID
        self.platform = PLATFORM
        self.message_str = message
        self.stopped = False
        self.llm_allowed = True

    def get_sender_id(self) -> str:
        return self.sender_id

    def get_platform_name(self) -> str:
        return self.platform

    def is_admin(self) -> bool:
        return False

    def get_messages(self) -> list:
        return []

    def plain_result(self, text: str) -> str:
        return text

    def stop_event(self) -> None:
        self.stopped = True

    def should_call_llm(self, flag: bool) -> None:
        self.llm_allowed = flag


@pytest.fixture()
def hsr_views(pkg):
    return pkg("games.hsr.views")


@pytest.fixture()
def plugin(pkg, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        StarTools, "get_data_dir", staticmethod(lambda name=None: tmp_path)
    )
    instance = pkg("main").GameGachaPlugin(None, {"enable_image": False, "allow_network": False})
    asyncio.run(instance.initialize())
    return instance


def _ask(plugin, message: str, args=None) -> str:
    """走 `run("星缘相邀")`：与 `/抽卡 星铁 星缘相邀 …` 同一条路。"""
    event = StubEvent(message)
    words = args if args is not None else message.split()[1:]

    async def collect() -> list[str]:
        return [chunk async for chunk in plugin.games["hsr"].run("星缘相邀", event, words)]

    return "\n".join(asyncio.run(collect()))


def _invite(plugin):
    return plugin.games["hsr"].store.star_invite(UID, PLATFORM)


def _say(plugin, message: str) -> tuple[str, StubEvent]:
    """模拟会话里的裸消息：从会话表取当前会话，再投给运行时。"""
    event = StubEvent(message)
    current = plugin._sessions[(UID, PLATFORM)]

    async def collect() -> list[str]:
        return [chunk async for chunk in plugin.games["hsr"].on_free_text(event, current)]

    return "\n".join(asyncio.run(collect())), event


def _session(plugin):
    return getattr(plugin, "_sessions", {}).get((UID, PLATFORM))


def test_list_is_numbered_and_marks_default(plugin):
    text = _ask(plugin, "星缘相邀")
    assert "（当前为默认名单）" in text
    assert " 1 " in text and "13 " in text
    assert "已选：" in text


def test_numbers_set_seven(plugin, hsr_views):
    text = _ask(plugin, "星缘相邀 1 3 5 7 9 11 13")
    assert "星缘相邀已更新" in text
    assert len(_invite(plugin)) == 7
    # 回显按候选顺序，不按玩家输入顺序。
    assert _invite(plugin)[0] == hsr_views.STAR_INVITE_POOL[0]


def test_failures_do_not_write(plugin):
    """少选 / 越界 / 重名：三种都只说错在哪，库里一行不写。"""
    short = _ask(plugin, "星缘相邀 1 3 5")
    assert "要从 13 位里选 7 位" in short and "你给的是 3 位" in short
    assert "还差 4 位" in short

    out = _ask(plugin, "星缘相邀 1 3 5 7 9 11 99")
    assert "99 号不在 1–13 范围内" in out

    twice = _ask(plugin, "星缘相邀 1 3 5 7 9 11 1")
    assert "选了两次" in twice

    assert _invite(plugin) == ()


def test_mixed_tokens_and_reset(plugin, hsr_views):
    first = plugin.games["hsr"].roster.name_of(hsr_views.STAR_INVITE_POOL[0])
    text = _ask(plugin, f"星缘相邀 {first} 2 3 4 5 6 7")
    assert "星缘相邀已更新" in text
    assert len(_invite(plugin)) == 7

    assert "已恢复默认" in _ask(plugin, "星缘相邀 重置")
    assert _invite(plugin) == ()


def test_list_opens_session(plugin):
    """列出 13 位 = 开会话：版式里写着「回 7 个序号」，裸消息就得有人接。"""
    _ask(plugin, "星缘相邀")
    current = _session(plugin)
    assert current is not None and current.kind == "star_invite"
    assert current.label == "星铁 星缘相邀"


def test_bare_numbers_set_and_close(plugin, hsr_views):
    _ask(plugin, "星缘相邀")
    text, event = _say(plugin, "1 3 5 7 9 11 13")

    assert "星缘相邀已更新" in text
    assert event.stopped and event.llm_allowed is False
    assert len(_invite(plugin)) == 7
    # 设好即关：菜单的目的达成了，不留下一条会抢消息的会话。
    assert _session(plugin) is None


def test_bare_short_keeps_session_and_writes_nothing(plugin):
    _ask(plugin, "星缘相邀")
    text, _ = _say(plugin, "1 3 5")

    assert "要从 13 位里选 7 位" in text and "还差 4 位" in text
    assert _session(plugin) is not None
    assert _invite(plugin) == ()


def test_bare_chat_passes_through(plugin):
    _ask(plugin, "星缘相邀")
    text, event = _say(plugin, "今天天气不错")

    assert text == ""
    assert event.stopped is False and event.llm_allowed is True
    assert _session(plugin) is not None


def test_cancel_closes_session(plugin):
    _ask(plugin, "星缘相邀")
    text, event = _say(plugin, "取消")

    assert "已关闭" in text
    assert event.stopped
    assert _session(plugin) is None


def test_bare_reset(plugin):
    _ask(plugin, "星缘相邀 1 3 5 7 9 11 13")
    _ask(plugin, "星缘相邀")
    text, _ = _say(plugin, "重置")

    assert "已恢复默认" in text
    assert _invite(plugin) == ()
    assert _session(plugin) is None
