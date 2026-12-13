"""`/历史卡池` 指令面。

这一层只管「看得见什么」：池名照列，只有真正可抽的池带「可抽」标记，查看页按年份翻、
末尾给可照抄的抽法或配置提示。抽历史池之后怎么落库、扣不扣抽，这里不碰。

断言一律对着**配置出来的索引**写，不对着某一年某张卡池写死——随包数据每月刷新，
写死年份等于给未来的自己埋一个每月坏一次的用例。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from astrbot.api.star import StarTools

UID = "10001"
PLATFORM = "qq_official"


class StubEvent:
    def __init__(self, message: str = "", admin: bool = False):
        self.sender_id = UID
        self.platform = PLATFORM
        self.message_str = message
        self.stopped = False
        self.llm_allowed = True
        self.admin = admin

    def get_sender_id(self) -> str:
        return self.sender_id

    def get_platform_name(self) -> str:
        return self.platform

    def is_admin(self) -> bool:
        return self.admin

    def get_messages(self) -> list:
        return []

    def plain_result(self, text: str) -> str:
        return text

    def stop_event(self) -> None:
        self.stopped = True

    def should_call_llm(self, flag: bool) -> None:
        self.llm_allowed = flag


@pytest.fixture(scope="module")
def make_plugin(pkg, tmp_path_factory):
    """按配置造一个装好数据的插件。历史池默认关，但查看页不受这个开关影响。

    `history` / `multi_pull` 两块按面板上的 object 形状传，其余配置项平铺。
    """

    def make(history=None, multi=None, **config):
        data_dir = Path(tmp_path_factory.mktemp("history"))
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(
            StarTools, "get_data_dir", staticmethod(lambda name=None: data_dir)
        )
        try:
            instance = pkg("main").GameGachaPlugin(
                None,
                {
                    "enable_image": False,
                    "allow_network": False,
                    "history": {**(history or {})},
                    "multi_pull": {**(multi or {})},
                    **config,
                },
            )
            asyncio.run(instance.initialize())
        finally:
            monkeypatch.undo()
        return instance

    return make


@pytest.fixture(scope="module")
def opened(make_plugin):
    """历史池全开、范围「全部」：不依赖管理员名单，看到的就是数据本身的分布。"""
    return make_plugin(
        history={
            "enabled": True,
            "scope_ark": "all",
            "scope_hsr": "all",
        }
    )


@pytest.fixture(scope="module")
def index_of(pkg):
    """按与指令一致的参数重建索引，用例才好在「有哪些池」上做断言。"""
    ark_history = pkg("games.ark.history")
    hsr_history = pkg("games.hsr.history")
    settings_mod = pkg("core.settings")

    def build(plugin, game_id: str):
        settings = settings_mod.Settings.of(plugin)
        now = int(time.time())
        if game_id == "ark":
            game = plugin.games["ark"]
            return ark_history.build(game.snapshot, game.banners, now, settings)
        return hsr_history.build(plugin.games["hsr"].pools, now, settings, "hsr")

    return build


def _ask(plugin, game_id: str, args) -> str:
    """走 `run("历史卡池")`：与 `/历史卡池 <游戏> …` 同一条路。"""
    words = [str(word) for word in args]
    event = StubEvent("历史卡池 " + " ".join(words))

    async def collect() -> list[str]:
        return [chunk async for chunk in plugin.games[game_id].run("历史卡池", event, words)]

    return "\n".join(asyncio.run(collect()))


def _dispatch(plugin, pkg, message: str) -> str:
    """走外壳那条路：`/历史卡池 方舟 2024` → 拆游戏词 → 方舟动作表。"""
    event = StubEvent(message)

    async def collect() -> list[str]:
        return [chunk async for chunk in pkg("cli").dispatch(plugin, event, "历史卡池")]

    return "\n".join(asyncio.run(collect()))


def _sandbox_cmd(plugin, pkg, message: str = "/沙盒", admin: bool = False) -> str:
    """走独立的 `/沙盒` 指令（全局开关，与游戏无关）。"""
    event = StubEvent(message, admin=admin)

    async def collect() -> list[str]:
        return [chunk async for chunk in pkg("cli").sandbox_command(plugin, event)]

    return "\n".join(asyncio.run(collect()))


class TestBrowseDisabled:
    @pytest.mark.parametrize("game_id,game_word", [("ark", "方舟"), ("hsr", "星铁")])
    def test_lists_everything_without_drawable_mark(self, make_plugin, index_of, game_id, game_word):
        """总开关关着也能抄名字：列全部候选，但不写「未开放」，也没有一条说能抽。"""
        plugin = make_plugin()
        index = index_of(plugin, game_id)
        year = index.years(browse=True)[0]
        text = _ask(plugin, game_id, [str(year)])

        total = len(index.by_year(year, browse=True))
        assert f"【历史卡池 · {game_word} · {year}】{total} 个（仅查看）" in text
        assert "\n · " in text, "池名照列，抄全称的用途要保留"
        assert "未开放" not in text
        assert "〔可抽〕" not in text and "〔名单外〕" not in text
        assert "抽法：" not in text
        assert "沙盒：" not in text, "一条都抽不了时不带沙盒行"
        assert "名单校验" not in text, "关闭时不泄露管理员配置"

    def test_category_page_also_drops_sandbox_when_nothing_drawable(self, make_plugin, index_of):
        """类别页同一口径：没得抽就不挂沙盒入口。"""
        plugin = make_plugin()
        index = index_of(plugin, "ark")
        year = index.years(browse=True)[0]
        category = next(
            word for word in ("限定", "联动", "单UP") if index.by_year(year, word, browse=True)
        )
        text = _ask(plugin, "ark", [str(year), category])

        assert f"【历史卡池 · 方舟 · {year} · {category}】" in text
        assert "未开放" not in text
        assert "抽法：" not in text
        assert "沙盒：" not in text

    def test_can_flip_years_with_an_empty_list(self, make_plugin, index_of):
        """名单为空不该把目录变成「没有可抽的池」。"""
        plugin = make_plugin()
        index = index_of(plugin, "ark")
        years = index.years(browse=True)
        if len(years) < 2:
            pytest.skip("数据里没有两年池，翻年用例没意义")
        text = _ask(plugin, "ark", [str(years[-1])])
        assert f"【历史卡池 · 方舟 · {years[-1]}】" in text
        assert len(index.by_year(years[-1], browse=True)) > 0


class TestBrowseListed:
    def test_empty_list_has_no_marks_and_no_sandbox(self, make_plugin, index_of):
        plugin = make_plugin(history={"enabled": True})
        index = index_of(plugin, "ark")
        year = index.years(browse=True)[0]
        text = _ask(plugin, "ark", [str(year)])

        total = len(index.by_year(year, browse=True))
        assert f"（名单制 · 可抽 0 / 共 {total}）" in text
        assert "〔名单外〕" not in text and "〔可抽〕" not in text
        assert "未开放" not in text
        assert "抽法：" not in text
        assert "方舟历史池名单" in text
        assert "沙盒：" not in text

    def test_listed_pool_gets_the_only_pull_hint(self, make_plugin, opened, pkg, index_of):
        history = pkg("games.ark.history")
        source = index_of(opened, "ark")
        year = source.years(browse=True)[0]
        entry = next(
            item
            for category in history.CATEGORY_ORDER
            for item in source.by_year(year, category, browse=True)[:5]
        )
        plugin = make_plugin(
            history={
                "enabled": True,
                "pools_ark": [f"{entry.name}@{entry.date}"],
            }
        )
        text = _ask(plugin, "ark", [str(year)])

        assert f"· {entry.name}（{entry.date}）〔可抽〕" in text
        assert "〔名单外〕" not in text
        assert f"抽法：/十连 方舟 历史 {entry.name}" in text
        assert "名单外 " in text and "方舟历史池名单" in text
        assert "沙盒：/沙盒" in text, "有可抽池时沙盒入口照旧"

    def test_bad_name_warning_only_when_enabled(self, make_plugin, index_of):
        bogus = ["绝不存在的池名"]
        off = make_plugin(history={"pools_ark": bogus})
        on = make_plugin(history={"enabled": True, "pools_ark": bogus})
        assert "名单校验" not in _ask(off, "ark", [])
        assert "名单校验：1 项对不上" in _ask(on, "ark", [])


class TestYearPage:
    def test_reachable_through_the_generic_entry(self, opened, pkg, index_of):
        """`/历史卡池 方舟 2024`：游戏词在第二个位置，其余照旧交给游戏。"""
        year = index_of(opened, "ark").years()[0]
        text = _dispatch(opened, pkg, f"历史卡池 方舟 {year}")
        assert f"【历史卡池 · 方舟 · {year}】" in text

    def test_page_lists_groups_and_hints(self, opened, index_of):
        year = index_of(opened, "ark").years()[0]
        text = _ask(opened, "ark", [str(year)])

        assert f"【历史卡池 · 方舟 · {year}】" in text
        assert "抽法：/十连 方舟 历史 " in text
        assert f"看全某一类：/历史卡池 方舟 {year} 限定" in text
        assert "上一年：" in text
        assert "沙盒：/沙盒" in text

    def test_preview_is_capped_per_group(self, opened, index_of):
        """每组最多 25 条——年份页是目录，不是清单。"""
        year = index_of(opened, "ark").years()[0]
        text = _ask(opened, "ark", [str(year)])
        assert 0 < text.count("\n · ") <= 25 * len(index_of(opened, "ark").counts(year))

    def test_preview_limit_comes_from_config(self, make_plugin, index_of):
        """`preview_limit` 改小之后每组跟着少列，数量由配置决定。"""
        plugin = make_plugin(
            history={"enabled": True, "scope_ark": "all"}, preview_limit=1
        )
        index = index_of(plugin, "ark")
        year = index.years(browse=True)[0]
        text = _ask(plugin, "ark", [str(year)])
        groups = [word for word in index.counts(year) if index.by_year(year, word, browse=True)]
        assert 0 < text.count("\n · ") <= len(groups)
        if any(len(index.by_year(year, word, browse=True)) > 1 for word in groups):
            assert "只列前 1" in text

    def test_empty_year_points_at_the_latest_one(self, opened, index_of):
        index = index_of(opened, "ark")
        if index.by_year(2019):
            pytest.skip("数据里真有 2019 年的池，这条用例没意义")
        text = _ask(opened, "ark", ["2019"])
        assert "0 个" in text
        assert f"最近有：/历史卡池 方舟 {index.latest_year()}" in text


class TestCategoryPage:
    def test_shows_all_of_that_category(self, opened, index_of):
        index = index_of(opened, "ark")
        year = index.latest_year("限定")
        entries = index.by_year(year, "限定")
        text = _ask(opened, "ark", [str(year), "限定"])

        assert f"【历史卡池 · 方舟 · {year} · 限定】{len(entries)} 个" in text
        assert entries[0].name in text
        assert f"回年份页：/历史卡池 方舟 {year}" in text

    def test_category_limit_comes_from_config(self, make_plugin, index_of):
        """`category_limit` 改小之后类别页跟着少列。"""
        plugin = make_plugin(
            history={"enabled": True, "scope_ark": "all"}, category_limit=1
        )
        index = index_of(plugin, "ark")
        year = index.latest_year("限定")
        entries = index.by_year(year, "限定", browse=True)
        if len(entries) < 2:
            pytest.skip("数据里这一类不足 2 个池，截断用例没意义")
        text = _ask(plugin, "ark", [str(year), "限定"])
        assert f"还有 {len(entries) - 1} 条未显示" in text
        assert entries[0].name in text
        assert entries[1].name not in text

    def test_word_order_does_not_matter(self, opened, index_of):
        """顺序随玩家：`限定 2024` 与 `2024 限定` 等价。"""
        year = index_of(opened, "ark").latest_year("限定")
        first = _ask(opened, "ark", [str(year), "限定"]).split("\n")[0]
        second = _ask(opened, "ark", ["限定", str(year)]).split("\n")[0]
        assert first == second

    def test_unknown_word_reports_usage(self, opened):
        text = _ask(opened, "ark", ["昨天"])
        assert "不认识「昨天」" in text
        assert "用法：/历史卡池 [年份] [限定|联动|单UP]" in text

    def test_hsr_uses_its_own_categories(self, opened, index_of):
        year = index_of(opened, "hsr").years()[0]
        text = _ask(opened, "hsr", [str(year)])
        assert f"【历史卡池 · 星铁 · {year}】" in text
        assert "抽法：/十连 星铁 历史 " in text
        assert "沙盒：/沙盒" in text


class TestSandbox:
    def test_ttl_comes_from_config(self, make_plugin, pkg):
        """沙盒有效期按配置算：改小之后很快到期。"""
        plugin = make_plugin(timeouts={"sandbox_ttl": 15})
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.drop(plugin, key)
        sandbox.enter(plugin, key)
        now = time.monotonic()
        assert sandbox.active(plugin, key, now=now) is True
        assert sandbox.active(plugin, key, now=now + 16) is False
        sandbox.drop(plugin, key)

    def test_two_calls_toggle(self, opened, pkg):
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.drop(opened, key)

        assert "已进入沙盒" in _sandbox_cmd(opened, pkg)
        assert sandbox.active(opened, key) is True

        assert "已退出沙盒" in _sandbox_cmd(opened, pkg)
        assert sandbox.active(opened, key) is False

    def test_explicit_open_and_close(self, opened, pkg):
        """带「开/关/状态」显式指定，不必靠裸发切换。"""
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.drop(opened, key)

        assert "已进入沙盒" in _sandbox_cmd(opened, pkg, "/沙盒 开")
        assert "已开启" in _sandbox_cmd(opened, pkg, "/沙盒 状态")
        assert "已退出沙盒" in _sandbox_cmd(opened, pkg, "/沙盒 关")
        assert sandbox.active(opened, key) is False

    def test_expires_after_ten_minutes(self, opened, pkg):
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.enter(opened, key)

        now = time.monotonic()
        assert sandbox.active(opened, key, now=now) is True
        assert sandbox.active(opened, key, now=now + sandbox.TTL_SECONDS + 1) is False
        assert sandbox.remaining(opened, key, now=now) <= sandbox.TTL_SECONDS
        sandbox.drop(opened, key)

    def test_admin_only_refuses_plain_member(self, make_plugin, pkg):
        """权限配成「管理员」：普通成员裸发与显式「开」都进不去。"""
        plugin = make_plugin(sandbox_access="admin")
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.drop(plugin, key)

        assert "只能管理员用" in _sandbox_cmd(plugin, pkg)
        assert sandbox.active(plugin, key) is False
        assert "只能管理员用" in _sandbox_cmd(plugin, pkg, "/沙盒 开")
        assert sandbox.active(plugin, key) is False

    def test_admin_only_lets_admin_enter(self, make_plugin, pkg):
        """管理员不受这一项限制：显式进得去，裸发切换也照常退出。"""
        plugin = make_plugin(sandbox_access="admin")
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.drop(plugin, key)

        assert "已进入沙盒" in _sandbox_cmd(plugin, pkg, "/沙盒 开", admin=True)
        assert sandbox.active(plugin, key) is True
        assert "已退出沙盒" in _sandbox_cmd(plugin, pkg, admin=True)
        assert sandbox.active(plugin, key) is False

    def test_admin_only_still_allows_leaving_and_status(self, make_plugin, pkg):
        """权限收紧后，普通成员手上开着的沙盒要能查、能退，不能只能等它到期。"""
        plugin = make_plugin(sandbox_access="admin")
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.enter(plugin, key, explicit=True)

        assert "已开启" in _sandbox_cmd(plugin, pkg, "/沙盒 状态")
        assert "已退出沙盒" in _sandbox_cmd(plugin, pkg)
        assert sandbox.active(plugin, key) is False

        sandbox.enter(plugin, key, explicit=True)
        assert "已退出沙盒" in _sandbox_cmd(plugin, pkg, "/沙盒 关")
        assert sandbox.active(plugin, key) is False

    def test_history_page_no_longer_takes_sandbox_word(self, opened):
        """开关已独立成 /沙盒：历史卡池不再吞「沙盒」这个词。"""
        text = _ask(opened, "ark", ["沙盒"])
        assert "不认识「沙盒」" in text
