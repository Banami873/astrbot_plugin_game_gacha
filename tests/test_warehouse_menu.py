"""方舟仓库：档位菜单、翻页词、空档与一次性参数。

仓库是高频「看一眼」动作，所以两条口径单独钉住：**首屏直接给名单**（不是先给统计再等
一次回复），**裸消息只认数字与四个词**（其余放行给 LLM，别把聊天吃掉）。
"""

from __future__ import annotations

import asyncio

import pytest

from test_isolation import FakeEvent, run

UID = "10001"
PLATFORM = "qq"


class WarehouseEvent(FakeEvent):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stopped = False
        self.llm_allowed = True

    def stop_event(self) -> None:
        self.stopped = True

    def should_call_llm(self, flag: bool) -> None:
        self.llm_allowed = flag


@pytest.fixture()
def ark(store, real_roster, make_ark_plugin):
    plugin = make_ark_plugin(
        store=store, roster=real_roster, snapshot=None, _load_error="", _roster_error=""
    )
    return plugin, plugin.games["ark"]


def _seed(store, roster, *, six: int, five: int, when: str = "2026-11-19T00:00:00+08:00"):
    store.insert_user(UID, PLATFORM, 50, when)
    picks = tuple(c.char_id for c in roster.of_rarity(6, channels=("standard",)))[:six]
    picks += tuple(c.char_id for c in roster.of_rarity(5, channels=("standard",)))[:five]
    store.commit_pulls(
        UID, PLATFORM, pool_id="P", group_key="standard", cost=len(picks),
        six_counter=len(picks), char_ids=picks, when=when,
    )


def _say(plugin, message: str) -> str:
    return run(plugin.on_choice_free_text(WarehouseEvent(message=message)))


def _open(plugin, ark, message: str = "/仓库") -> str:
    return run(ark.run("仓库", WarehouseEvent(message=message)))


def _session(plugin):
    return getattr(plugin, "_sessions", {}).get((UID, PLATFORM))


def test_first_screen_lists_default_tab_with_stats_and_menu(ark, store, real_roster):
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=15)
    text = _open(plugin, runtime)
    assert "共 18 名" in text and "6★ 3" in text and "5★ 15" in text
    assert "6★ 3 名" in text
    assert "回 5 看 5★" in text and "回 0 看全部" in text
    assert _session(plugin).tab == "6"


def test_digit_is_the_star_itself(ark, store, real_roster):
    """回 6 看 6★、回 5 看 5★、回 3 看 3★；不再用顺序号。"""
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=15)
    _open(plugin, runtime)

    assert "6★ 3 名" in _say(plugin, "6")
    assert "5★ 15 名" in _say(plugin, "5")
    assert "这一档还没有干员。回 0 看全部。" in _say(plugin, "3")


def test_all_tab_is_still_zero(ark, store, real_roster):
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=2)
    _open(plugin, runtime)
    text = _say(plugin, "0")
    assert "全部 5 名" in text
    assert _session(plugin).tab == "0"


def test_switch_tab_and_page_words(ark, store, real_roster):
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=15)
    _open(plugin, runtime)

    first = _say(plugin, "5")
    assert "第 1/2 页 · 5★ 15 名" in first
    assert "回「下一页」翻页" in first

    second = _say(plugin, "下一页")
    assert "第 2/2 页" in second
    assert "已经是最后一页" in second

    back = _say(plugin, "上一页")
    assert "第 1/2 页" in back


def test_back_and_exit(ark, store, real_roster):
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=15)
    _open(plugin, runtime)
    _say(plugin, "5")
    _say(plugin, "下一页")

    text = _say(plugin, "返回")
    assert "第 1/2 页" in text
    assert "回 5 看 5★" in text

    assert "仓库已关闭" in _say(plugin, "退出")
    assert _session(plugin) is None


def test_empty_tab_keeps_menu_without_that_entry(ark, store, real_roster):
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=0)
    text = _open(plugin, runtime)
    assert "回 4 看 4★" not in text  # 没有 4★，菜单不列

    empty = _say(plugin, "3")
    assert "这一档还没有干员。回 0 看全部。" in empty


def test_one_shot_tab_does_not_open_a_session(ark, store, real_roster):
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=15)
    text = _open(plugin, runtime, "/仓库 5星")
    assert "5★ 15 名" in text
    assert _session(plugin) is None


def test_other_chat_passes_through_and_keeps_session(ark, store, real_roster):
    plugin, runtime = ark
    _seed(store, real_roster, six=3, five=0)
    _open(plugin, runtime)
    event = WarehouseEvent(message="今天天气不错")
    assert run(plugin.on_choice_free_text(event)) == ""
    assert event.stopped is False
    assert _session(plugin) is not None
