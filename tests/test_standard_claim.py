"""常驻自选：300 抽奖励的编号候选 + 两段式领取。

一次性、不可逆，所以领取必须过「确认」这一关：预览只写会话、不写库；确认才入仓库。
未满 300 时回序号直接拒绝，不建会话——「选完才被告知领不了」是最烦的一种。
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
def plugin(pkg, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        StarTools, "get_data_dir", staticmethod(lambda name=None: tmp_path)
    )
    instance = pkg("main").GameGachaPlugin(None, {"enable_image": False, "allow_network": False})
    asyncio.run(instance.initialize())
    return instance


@pytest.fixture()
def hsr(plugin):
    return plugin.games["hsr"]


def _ask(hsr, message: str) -> str:
    event = StubEvent(message)

    async def collect() -> list[str]:
        return [chunk async for chunk in hsr.run("常驻自选", event, message.split()[1:])]

    return "\n".join(asyncio.run(collect()))


def _say(hsr, message: str) -> tuple[str, StubEvent]:
    """模拟会话里的裸消息：从会话表取当前会话，再投给运行时。"""
    event = StubEvent(message)
    current = hsr.shell._sessions[(UID, PLATFORM)]

    async def collect() -> list[str]:
        return [chunk async for chunk in hsr.on_free_text(event, current)]

    return "\n".join(asyncio.run(collect())), event


def _set_pulls(store, pulls: int) -> None:
    with store._session() as conn:
        conn.execute(
            "INSERT INTO hsr_standard_milestone (uid, platform, pulls) VALUES (?, ?, ?)",
            (UID, PLATFORM, pulls),
        )


def _session(hsr):
    return getattr(hsr.shell, "_sessions", {}).get((UID, PLATFORM))


def test_menu_lists_numbers_and_gap(plugin, hsr):
    _set_pulls(hsr.store, 137)
    text = _ask(hsr, "常驻自选")
    assert "137/300" in text
    assert "还差 163 抽" in text
    assert " 1 " in text and " 2 " in text


def test_under_milestone_number_is_rejected_without_session(plugin, hsr):
    _set_pulls(hsr.store, 137)
    before = hsr.store.inventory_of(UID, PLATFORM)
    text = _ask(hsr, "常驻自选 2")
    assert "还差 163 抽，暂时领不了" in text
    assert _session(hsr) is None
    assert hsr.store.milestone(UID, PLATFORM) == (137, False)
    assert hsr.store.inventory_of(UID, PLATFORM) == before


def test_preview_does_not_write_then_confirm_does(plugin, hsr):
    _set_pulls(hsr.store, 300)
    preview = _ask(hsr, "常驻自选 2")
    assert "将领取：" in preview and "确认" in preview
    assert hsr.store.milestone(UID, PLATFORM) == (300, False)
    picked = _session(hsr).payload["item"]
    assert hsr.store.inventory_of(UID, PLATFORM).get(picked, 0) == 0

    text, event = _say(hsr, "确认")
    assert "已加入仓库" in text
    assert event.stopped and event.llm_allowed is False
    assert hsr.store.milestone(UID, PLATFORM) == (300, True)
    assert hsr.store.inventory_of(UID, PLATFORM)[picked] == 1
    assert _session(hsr) is None
    assert "已领取" in _ask(hsr, "常驻自选")


def test_cancel_keeps_reward(plugin, hsr):
    _set_pulls(hsr.store, 300)
    _ask(hsr, "常驻自选 2")
    text, _ = _say(hsr, "取消")
    assert "已取消领取，300 抽奖励还在" in text
    assert _session(hsr) is None
    assert hsr.store.milestone(UID, PLATFORM) == (300, False)


def test_out_of_range_keeps_session(plugin, hsr):
    _set_pulls(hsr.store, 300)
    _ask(hsr, "常驻自选 2")
    item = _session(hsr).payload["item"]
    text, _ = _say(hsr, "99")
    assert "99 号不在 1–" in text
    assert _session(hsr).payload["item"] == item


def test_menu_opens_session_at_milestone(plugin, hsr):
    """菜单上写着「回序号选择」，那这条会话就得真开起来。"""
    _set_pulls(hsr.store, 300)
    _ask(hsr, "常驻自选")
    assert _session(hsr) is not None

    text, _ = _say(hsr, "2")
    assert "将领取：" in text
    assert _session(hsr).payload["item"]

    done, _ = _say(hsr, "确认")
    assert "已加入仓库" in done
    assert _session(hsr) is None


def test_menu_below_milestone_has_no_session(plugin, hsr):
    _set_pulls(hsr.store, 137)
    _ask(hsr, "常驻自选")
    assert _session(hsr) is None


def test_confirm_before_picking_keeps_session(plugin, hsr):
    _set_pulls(hsr.store, 300)
    _ask(hsr, "常驻自选")
    text, _ = _say(hsr, "确认")
    assert "还没选人" in text
    assert _session(hsr) is not None
