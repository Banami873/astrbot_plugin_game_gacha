"""一次多抽：解析顺序、按批提交、摘要版式。

这一片最容易错的地方不是「能不能抽 30 次」，而是**两处歧义**：

1. 末尾数字可能是次数，也可能是池名的一部分（`中坚甄选12`）。断言因此不看「抽了几次」，
   而看「抽的是哪个池」——后者错了会真的扣掉 10 抽去一个玩家没点的池。
2. 摘要里的「第 n 抽」必须是**整单**序号。按批重新数的话，第二批的第一个又变回第 1 抽。

方舟用与 `test_pull.py` 同一套假快照（一个或两个测试池 + 真实名册）；星铁用真数据，
时钟钉在 067-1 窗口内，理由见 `test_hsr_service.py` 的开头。
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from test_isolation import FakeEvent, run

NOW_END = 4102444800  # 2100-01-01
FIXED_NOW = 1_795_000_000
UID = "10001"
PLATFORM = "qq_official"


class FakeSnapshot:
    """只实现 `active()`，`choose_pool` 要的就是这个。"""

    def __init__(self, pools):
        self.pools = tuple(pools)

    def active(self, now: int):
        return [pool for pool in self.pools if pool.is_active(now)]


def _pool(pools_pkg, **kwargs):
    base = dict(
        pool_id="NORM_TEST",
        rule_type="NORMAL",
        open_time=0,
        end_time=NOW_END,
        category="常驻",
        name="测试池",
    )
    base.update(kwargs)
    return pools_pkg.Pool(**base)


@pytest.fixture()
def build_plugin(pkg, make_ark_plugin, store, real_roster, pools_pkg, pool):
    """装好方舟 runtime 的外壳；`config` 由用例给，默认开多抽、上限 10。"""
    from conftest import PLUGIN_DIR

    pity_mod = pkg("core.pity")
    banners = pkg("games.ark.banners").BannerBook({})

    def build(*, multi=True, multi_pull=None, pools=None, **config):
        built = make_ark_plugin(
            store=store,
            snapshot=FakeSnapshot(pools if pools is not None else [pool]),
            roster=real_roster,
            category_map=pools_pkg.FALLBACK_CATEGORY_MAP,
            unimplemented=frozenset(),
            channel_rules=pools_pkg.ChannelRules(
                dict(pools_pkg.DEFAULT_CHANNEL_MAP),
                dict(pools_pkg.DEFAULT_CHANNEL_BY_RULE_TYPE),
            ),
            pity_groups=pity_mod.load_pity_groups(
                PLUGIN_DIR / "resources" / "ark" / "pity_groups.json"
            ),
            banners=banners,
            up_rules=pools_pkg.load_up_share(
                PLUGIN_DIR / "resources" / "ark" / "pool_rules.json"
            ),
            limited=pkg("games.ark.limited").LimitedIndex(),
            _load_error="",
            _roster_error="",
        )
        built.config = {
            "multi_pull": {"enabled": multi, "max": 10, **(multi_pull or {})},
            **config,
        }
        return built

    return build


def _ark(plugin, message: str) -> str:
    return run(plugin.games["ark"].run("十连", FakeEvent(message=message)))


def _ark_verb(plugin, verb: str, message: str) -> str:
    return run(plugin.games["ark"].run(verb, FakeEvent(message=message)))


def _tickets(store) -> int:
    return int(store.get_user(UID, "qq")["tickets"])


def _pulls(store) -> int:
    return store.read_pull_state(
        UID, "qq", pool_id="NORM_TEST", group_key="standard"
    ).pool_pulls


class TestSplitCount:
    """解析是纯函数，边界直接对着它测。"""

    def test_tail_number_becomes_count(self, pkg):
        batch = pkg("core.batch")
        split = batch.split_count(
            ["常驻", "3"], enabled=True, max_count=10, base=10, verb="十连"
        )
        assert split.words == ("常驻",)
        assert split.count == 3 and not split.error and not split.range_error

    def test_non_numeric_tail_is_kept(self, pkg):
        batch = pkg("core.batch")
        split = batch.split_count(
            ["历史", "标准寻访·175"],
            enabled=True,
            max_count=10,
            base=10,
            verb="十连",
        )
        assert split.words == ("历史", "标准寻访·175") and split.count == 1

    def test_out_of_range_is_deferred(self, pkg):
        """越界先不报：这个数字也许只是池名的一部分（`甄选 12`）。"""
        batch = pkg("core.batch")
        split = batch.split_count(
            ["甄选", "12"], enabled=True, max_count=10, base=10, verb="十连"
        )
        assert split.token == "12" and split.count == 1
        assert not split.error and "1–10" in split.range_error

    def test_zero_and_negative(self, pkg):
        batch = pkg("core.batch")
        for token in ("0", "-3"):
            split = batch.split_count(
                ["常驻", token], enabled=True, max_count=10, base=10, verb="十连"
            )
            assert split.range_error, token

    def test_disabled_reports_immediately(self, pkg):
        batch = pkg("core.batch")
        split = batch.split_count(
            ["常驻", "3"], enabled=False, max_count=10, base=1, verb="单抽"
        )
        assert split.error == "管理员没开多抽，一次只能抽 1 抽。"
        assert split.words == ("常驻",), "关着也要吃掉数字，别拿它去找池"


class TestArkMultiPull:
    def test_ten_by_three(self, build_plugin, store):
        text = _ark(build_plugin(), "十连 常驻 3")

        assert "【结果 · 十连 ×3】" in text
        assert "共 30 抽 · 剩余 0 抽" in text
        assert _tickets(store) == 0
        assert _pulls(store) == 30, "水位要一次走 30，不是每批各算各的"

    def test_single_by_five(self, build_plugin, store):
        plugin = build_plugin()
        text = _ark_verb(plugin, "单抽", "单抽 常驻 5")

        assert "单抽 ×5" in text
        assert "共 5 抽 · 剩余 25 抽" in text
        assert _pulls(store) == 5

    def test_over_max_is_refused(self, build_plugin, store):
        text = _ark(build_plugin(), "十连 常驻 11")

        assert "次数得是 1–10" in text
        assert _tickets(store) == 30 and _pulls(store) == 0

    def test_zero_is_refused(self, build_plugin, store):
        text = _ark(build_plugin(), "十连 常驻 0")
        assert "次数得是 1–10" in text
        assert _pulls(store) == 0

    def test_insufficient_rejects_the_whole_order(self, build_plugin, store):
        """需要 40 抽只有 30：整单拒绝，连一条结果都不该产生。"""
        text = _ark(build_plugin(), "十连 常驻 4")

        assert "需要 40 抽，你还有 30 抽" in text
        assert _tickets(store) == 30
        assert _pulls(store) == 0
        assert store.inventory_of(UID, "qq") == {}

    def test_digit_that_belongs_to_the_pool_name(self, build_plugin, store, pools_pkg):
        """`甄选 12` 该命中 `中坚甄选12`，而不是抽 12 次。"""
        twelve = _pool(pools_pkg, pool_id="A", name="中坚甄选12")
        thirteen = _pool(pools_pkg, pool_id="B", name="中坚甄选13")
        plugin = build_plugin(pools=[twelve, thirteen])

        text = _ark(plugin, "十连 甄选 12")

        assert "中坚甄选12" in text
        assert "×12" not in text
        assert _tickets(store) == 20, "只该抽一批（10 抽）"

    def test_disabled_keeps_v05_behaviour(self, build_plugin, store):
        text = _ark(build_plugin(multi=False), "十连 常驻 3")

        assert text == "管理员没开多抽，一次只能抽 10 抽。"
        assert _tickets(store) == 30 and _pulls(store) == 0


class TestImageMode:
    """「多抽时只回复文字摘要」关掉：每批一张图，末尾一行汇总；出图坏了退回文字。"""

    @staticmethod
    def _stub(pkg, monkeypatch, result):
        commands = pkg("games.ark.commands")

        async def fake_image(rt, drafts, *, single=False):
            return result

        monkeypatch.setattr(commands.render_glue, "render_result_image", fake_image)

    def test_one_image_per_batch_then_summary(self, build_plugin, pkg, monkeypatch):
        self._stub(pkg, monkeypatch, Path("/tmp/pull.png"))
        text = _ark(build_plugin(multi_pull={"text": False}), "十连 常驻 3")

        assert text.count("[图片]") == 3
        assert text.index("[图片]") < text.index("【结果 · 十连 ×3】")
        assert "共 30 抽" in text

    def test_image_failure_falls_back_to_text(self, build_plugin, pkg, monkeypatch):
        self._stub(pkg, monkeypatch, None)
        text = _ark(build_plugin(multi_pull={"text": False}), "十连 常驻 2")

        assert "[图片]" not in text
        assert "【结果 · 十连 ×2】" in text


class TestSummaryLayout:
    """摘要版式：整单序号、次高星截断、计数行。"""

    def test_indexes_are_global_and_secondary_is_truncated(self, pkg):
        batch = pkg("core.batch")
        items = [(6, "银灰")]
        items += [(5, f"五星{i}") for i in range(10)]
        items += [(4, "四星"), (3, "三星")]

        text = batch.render_summary(
            head="【结果 · 十连 ×3】",
            total=30,
            tickets=0,
            items=items,
            top_star=6,
            water_line="水位 6★ 3/99",
        )

        lines = text.splitlines()
        assert lines[1] == "共 30 抽 · 剩余 0 抽"
        assert lines[2] == "6★ 银灰（第 1 抽）"
        assert lines[3].startswith("5★ 五星0（第 2 抽）、五星1（第 3 抽）")
        assert "五星7（第 9 抽）" in lines[3]
        assert "五星8" not in lines[3], "次高星只列前 8 条"
        assert lines[4] == "5★×10（另 2 件未列）  4★×1  3★×1"
        assert lines[5] == "水位 6★ 3/99"

    def test_secondary_limit_is_configurable_but_top_star_is_not(self, pkg):
        """摘要上限只裁次高星；最高星无论多少条都全列。"""
        batch = pkg("core.batch")
        items = [(6, f"六星{i}") for i in range(12)]
        items += [(5, f"五星{i}") for i in range(10)]

        text = batch.render_summary(
            head="【结果 · 十连 ×10】",
            total=100,
            tickets=0,
            items=items,
            top_star=6,
            secondary_limit=3,
        )
        lines = text.splitlines()
        assert "六星11（第 12 抽）" in lines[2], "最高星必须全列，不受上限裁剪"
        assert lines[3].startswith(
            "5★ 五星0（第 13 抽）、五星1（第 14 抽）、五星2（第 15 抽）"
        )
        assert "五星3" not in lines[3]
        assert "5★×10（另 7 件未列）" in lines[4]

    def test_config_limit_reaches_the_ark_summary(self, build_plugin, pkg, monkeypatch):
        """配置值要真的传到 render_summary，不能只改了 schema 却没接线。"""
        batch = pkg("core.batch")
        seen = {}
        original = batch.render_summary

        def spy(**kwargs):
            seen["secondary_limit"] = kwargs.get("secondary_limit")
            return original(**kwargs)

        monkeypatch.setattr(batch, "render_summary", spy)
        _ark(build_plugin(multi_pull={"summary_limit": 2}), "十连 常驻 3")
        assert seen["secondary_limit"] == 2

    def test_sandbox_head_sits_on_its_own_line(self, pkg):
        batch = pkg("core.batch")
        head = batch.title("十连", 2, history=True, sandbox=True)
        assert head.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert "历史" in head.splitlines()[1]


# ---- 星铁 -----------------------------------------------------------------


class FakeShell:
    """外壳替身：身份、锁、配置。星铁写自己的 `hsr.db`，所以只给这三样。"""

    def __init__(self, runtime, config):
        self.games = {"ark": self, "hsr": runtime}
        self.config = config
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        runtime.shell = self

    def _identity(self, event):
        return event.get_sender_id(), event.get_platform_name()

    def _lock_for(self, uid: str, platform: str) -> asyncio.Lock:
        return self._locks.setdefault((uid, platform), asyncio.Lock())


class HsrEvent:
    def __init__(self, message: str = ""):
        self.sender_id = UID
        self.platform = PLATFORM
        self.message_str = message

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

    def image_result(self, path: str) -> str:
        return f"[图片] {path}"


@pytest.fixture()
def hsr(pkg, tmp_path: Path):
    runtime_mod = pkg("games.hsr.runtime")
    runtime = runtime_mod.HsrRuntime(clock=lambda: FIXED_NOW)
    asyncio.run(runtime.load(tmp_path))
    assert runtime.ready, runtime.error
    FakeShell(runtime, {"multi_pull": {"enabled": True, "max": 10}})
    return runtime


def _hsr_run(runtime, verb: str, args) -> str:
    async def collect():
        return [
            chunk
            async for chunk in runtime.run(verb, HsrEvent(verb + " " + " ".join(args)), args)
        ]

    return "\n".join(asyncio.run(collect()))


def _hsr_pity_keys(runtime) -> set[str]:
    conn = sqlite3.connect(runtime.store.db_path)
    try:
        rows = conn.execute(
            "SELECT DISTINCT group_key FROM hsr_pity WHERE uid = ? AND platform = ?",
            (UID, PLATFORM),
        ).fetchall()
    finally:
        conn.close()
    return {row[0] for row in rows}


class TestHsrMultiPull:
    def test_ten_by_three(self, hsr):
        text = _hsr_run(hsr, "十连", ["3"])

        assert "【结果 · 十连 ×3】" in text
        assert "共 30 抽 · 剩余 0 抽" in text
        assert _hsr_pity_keys(hsr) == {"character"}
        assert int(hsr.store.get_user(UID, PLATFORM)["tickets"]) == 0

    def test_over_max_is_refused(self, hsr):
        text = _hsr_run(hsr, "十连", ["11"])

        assert "次数得是 1–10" in text
        assert _hsr_pity_keys(hsr) == set()
        assert int(hsr.store.get_user(UID, PLATFORM)["tickets"]) == 30

    def test_insufficient_rejects_the_whole_order(self, hsr):
        text = _hsr_run(hsr, "十连", ["4"])

        assert "需要 40 抽，你还有 30 抽" in text
        assert _hsr_pity_keys(hsr) == set()
        assert hsr.store.inventory_of(UID, PLATFORM) == {}
