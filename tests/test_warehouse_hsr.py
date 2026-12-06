"""星铁仓库：E0/S0 可见、角色/光锥档、货币行与分页。

v0.4 的仓库只列 `count >= 2`，新抽到的角色根本不存在于仓库里。本轮修的就是这条：
**只获得过一次也要列**，并写清 E0 / S0。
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


def _insert(hsr, items) -> None:
    with hsr.store._session() as conn:
        for item_id, count in items:
            conn.execute(
                "INSERT INTO inventory (uid, platform, char_id, count, first_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (UID, PLATFORM, item_id, count, "2026-11-19T00:00:00+08:00"),
            )


def _ask(hsr, message: str) -> str:
    event = StubEvent(message)

    async def collect() -> list[str]:
        return [chunk async for chunk in hsr.run("仓库", event, message.split()[1:])]

    return "\n".join(asyncio.run(collect()))


def _say(plugin, message: str) -> str:
    event = StubEvent(message)

    async def collect() -> list[str]:
        return [chunk async for chunk in plugin.on_choice_free_text(event)]

    return "\n".join(asyncio.run(collect()))


def test_single_obtain_is_visible_with_e0(plugin, hsr):
    char = hsr.roster.characters_of(5)[0]
    cone = hsr.roster.cones_of(5)[0]
    _insert(hsr, [(char.item_id, 1), (cone.item_id, 1)])

    text = _ask(hsr, "仓库")
    assert char.name in text and "星魂 E0" in text
    assert cone.name in text and "叠影 S0" in text


def test_char_and_cone_tabs(plugin, hsr):
    char5 = hsr.roster.characters_of(5)[0]
    char4 = hsr.roster.characters_of(4)[0]
    cone3 = hsr.roster.cones_of(3)[0]
    _insert(hsr, [(char5.item_id, 1), (char4.item_id, 1), (cone3.item_id, 1)])
    _ask(hsr, "仓库")

    chars = _say(plugin, "角色")
    assert char5.name in chars and char4.name in chars
    assert cone3.name not in chars

    cones = _say(plugin, "光锥")
    assert cone3.name in cones and char5.name not in cones


def test_digit_is_the_star_and_six_passes_through(plugin, hsr):
    """星铁没有 6★：回 6 不该被仓库吃掉。"""
    char5 = hsr.roster.characters_of(5)[0]
    char4 = hsr.roster.characters_of(4)[0]
    _insert(hsr, [(char5.item_id, 1), (char4.item_id, 1)])
    _ask(hsr, "仓库")

    five = _say(plugin, "5")
    assert char5.name in five and char4.name not in five
    four = _say(plugin, "4")
    assert char4.name in four and char5.name not in four

    assert _say(plugin, "6") == ""
    assert plugin._sessions[(UID, PLATFORM)].tab == "4"


def test_currency_line_is_constant_across_tabs(plugin, hsr):
    char5 = hsr.roster.characters_of(5)[0]
    _insert(hsr, [(char5.item_id, 1)])
    first = _ask(hsr, "仓库")
    assert "未熄的星芒" in first and "未熄的余烬" in first
    assert "未熄的星芒" in _say(plugin, "角色")


def test_paging(plugin, hsr):
    picks = hsr.roster.characters_of(5)[:13]
    _insert(hsr, [(c.item_id, 1) for c in picks])
    first = _ask(hsr, "仓库")
    assert "第 1/2 页" in first and "回「下一页」翻页" in first

    second = _say(plugin, "下一页")
    assert "第 2/2 页" in second and "已经是最后一页" in second


def test_page_size_follows_config(plugin, hsr):
    """星铁也读同一个 warehouse_page_size，13 件按 5 条一页出 3 页。"""
    plugin.config["warehouse_page_size"] = 5
    picks = hsr.roster.characters_of(5)[:13]
    _insert(hsr, [(c.item_id, 1) for c in picks])

    first = _ask(hsr, "仓库")
    assert "第 1/3 页" in first
    assert "第 2/3 页" in _say(plugin, "下一页")


def test_default_tab_is_five_star(plugin, hsr):
    char5 = hsr.roster.characters_of(5)[0]
    char4 = hsr.roster.characters_of(4)[0]
    _insert(hsr, [(char5.item_id, 1), (char4.item_id, 1)])
    text = _ask(hsr, "仓库")
    assert char5.name in text and char4.name not in text
