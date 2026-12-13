"""配置面：一次读成 Settings。

面板把「一次多抽」「历史卡池」「时效与预算」各收在一个 object 里，所以用例传的是嵌套
字典：`_Shell(history={"save": "isolated"})`。名字仍是 `history.scope_<game_id>` 这一层
按前缀扫出来的，加游戏只加配置项。
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def settings_mod(pkg):
    return pkg("core.settings")


class _Shell:
    def __init__(self, **config):
        self.config = config


def test_defaults(settings_mod):
    s = settings_mod.Settings.of(_Shell())
    assert s.history_enabled is False
    assert s.global_free is False and s.history_free is False
    assert s.save == settings_mod.SAVE_SANDBOX
    assert s.tickets == settings_mod.TICKETS_SEPARATE
    assert s.scope_for("ark") == settings_mod.SCOPE_LIST
    assert s.pools_for("ark") == ()
    assert s.scope_for("hsr") == settings_mod.SCOPE_LIST
    assert s.multi_enabled is False
    assert s.multi_max == 10
    assert s.multi_text is True
    assert s.warehouse_page_size == 12
    assert s.multi_summary_limit == 8
    assert s.session_ttl == 300
    assert s.sandbox_ttl == 600 and s.render_budget == 15
    assert s.contract_warn_hours == 72
    assert s.preview_limit == 25 and s.category_limit == 50
    assert s.max_adjust == 100000


def test_missing_sections_fall_back(settings_mod):
    """两块 object 缺了、或被写坏成别的类型：整块当没配，各字段回落默认。"""
    for broken in ({}, {"history": True, "multi_pull": "开"}):
        s = settings_mod.Settings.of(_Shell(**broken))
        assert s.history_enabled is False
        assert s.save == settings_mod.SAVE_SANDBOX
        assert s.multi_enabled is False and s.multi_max == 10


def test_flat_legacy_keys_are_ignored(settings_mod):
    """改版前的扁平键（`history_save` 这类）不再生效，也不会读串到别的项。"""
    s = settings_mod.Settings.of(
        _Shell(history_save="isolated", multi_pull_max=3, history_enabled=True)
    )
    assert s.save == settings_mod.SAVE_SANDBOX
    assert s.multi_max == 10
    assert s.history_enabled is False


def test_bad_values_fall_back(settings_mod):
    s = settings_mod.Settings.of(
        _Shell(
            history={
                "save": "随便",
                "tickets": "随便",
                "scope_ark": "随便",
            }
        )
    )
    assert s.save == settings_mod.SAVE_SANDBOX
    assert s.tickets == settings_mod.TICKETS_SEPARATE
    assert s.scope_for("ark") == settings_mod.SCOPE_LIST


def test_max_is_clamped(settings_mod):
    assert settings_mod.Settings.of(_Shell(multi_pull={"max": 0})).multi_max == 10
    assert settings_mod.Settings.of(_Shell(multi_pull={"max": "101"})).multi_max == 100
    assert settings_mod.Settings.of(_Shell(multi_pull={"max": "7"})).multi_max == 7


def test_display_limits_are_clamped(settings_mod):
    """仓库页大小与摘要上限同一套口径：0/负数/非整数回落，超过 100 夹到 100。"""
    assert settings_mod.Settings.of(_Shell(warehouse_page_size=5)).warehouse_page_size == 5
    assert settings_mod.Settings.of(_Shell(warehouse_page_size="20")).warehouse_page_size == 20
    assert settings_mod.Settings.of(_Shell(warehouse_page_size=0)).warehouse_page_size == 12
    assert settings_mod.Settings.of(_Shell(warehouse_page_size=-3)).warehouse_page_size == 12
    assert settings_mod.Settings.of(_Shell(warehouse_page_size="abc")).warehouse_page_size == 12
    assert settings_mod.Settings.of(_Shell(warehouse_page_size=101)).warehouse_page_size == 100

    def limit(value):
        return settings_mod.Settings.of(
            _Shell(multi_pull={"summary_limit": value})
        ).multi_summary_limit

    assert limit(2) == 2
    assert limit(0) == 8
    assert limit(-1) == 8
    assert limit("x") == 8
    assert limit(101) == 100


def test_timeout_knobs_are_clamped(settings_mod):
    """三个秒数旋钮同一套规则：0/负数/非整数回落默认，超界夹到边界。"""

    def read(key, value):
        return getattr(
            settings_mod.Settings.of(_Shell(timeouts={key: value})), key
        )

    for key, default, low, high in (
        ("session_ttl", 300, 5, 1800),
        ("sandbox_ttl", 600, 15, 86400),
        ("render_budget", 15, 1, 300),
    ):
        assert read(key, low) == low
        assert read(key, high) == high
        assert read(key, high + 1) == high
        assert read(key, 0) == default
        assert read(key, -1) == default
        assert read(key, "abc") == default


def test_contract_warn_hours_zero_means_off(settings_mod):
    """契约提醒的 0 是合法的关闭值，不回落默认；负数仍回落。"""
    read = lambda value: settings_mod.Settings.of(
        _Shell(timeouts={"contract_warn_hours": value})
    ).contract_warn_hours
    assert read(0) == 0
    assert read(72) == 72
    assert read(336) == 336
    assert read(400) == 336
    assert read(-1) == 72
    assert read("abc") == 72


def test_display_and_adjust_limits_are_clamped(settings_mod):
    """三个顶层上限：0/负数/非整数回落默认，超上界夹到边界。"""

    def read(key, value):
        return getattr(settings_mod.Settings.of(_Shell(**{key: value})), key)

    for key, default, low, high in (
        ("preview_limit", 25, 1, 100),
        ("category_limit", 50, 1, 100),
        ("max_adjust", 100000, 1, 999999999),
    ):
        assert read(key, low) == low
        assert read(key, high) == high
        assert read(key, high + 1) == high
        assert read(key, 0) == default
        assert read(key, -1) == default
        assert read(key, "abc") == default


def test_pool_list_accepts_list_and_string(settings_mod):
    listed = settings_mod.Settings.of(
        _Shell(history={"pools_ark": ["劫尽古今", " 将雪投火 "]})
    )
    assert listed.pools_for("ark") == ("劫尽古今", "将雪投火")

    texted = settings_mod.Settings.of(
        _Shell(
            history={
                "pools_ark": "劫尽古今, 将雪投火\n\n石白深蓝之夜@2026-09-04"
            }
        )
    )
    assert texted.pools_for("ark") == ("劫尽古今", "将雪投火", "石白深蓝之夜@2026-09-04")


def test_scope_is_per_game(settings_mod):
    """两类名单各归各的游戏：一个放开不该把另一个也放开。"""
    s = settings_mod.Settings.of(
        _Shell(history={"scope_ark": "all", "scope_hsr": "list"})
    )
    assert s.allows_all("ark") is True
    assert s.allows_all("hsr") is False


def test_pools_are_per_game(settings_mod):
    """键里的游戏 id 决定归属；不认识的 id 也存在，只是没人读它。"""
    s = settings_mod.Settings.of(_Shell(history={"pools_hsr": ["火光@2026-02-10"]}))
    assert s.pools_for("hsr") == ("火光@2026-02-10",)
    assert s.pools_for("ark") == ()
    assert s.pools_for("没这个游戏") == ()


def test_shadow_tickets_only_for_isolated(settings_mod):
    isolated = settings_mod.Settings.of(
        _Shell(history={"save": "isolated", "tickets": "separate"})
    )
    assert isolated.saves_to_shadow and isolated.shadow_tickets

    shared = settings_mod.Settings.of(
        _Shell(history={"save": "shared", "tickets": "separate"})
    )
    assert not shared.saves_to_shadow and not shared.shadow_tickets


class TestPlanFor:
    """落库方案：沙盒档位必须真的不入库，优先级高于免费开关。"""

    @pytest.fixture()
    def saves_mod(self, pkg):
        return pkg("core.saves")

    def test_default_sandbox_is_no_write(self, settings_mod, saves_mod):
        settings = settings_mod.Settings.of(_Shell())  # 默认沙盒
        plan = saves_mod.plan_for(settings, "u", history=True)
        assert plan.no_write and plan.free
        assert plan.store_uid == "u" and plan.ticket_uid == "u"

    def test_sandbox_beats_free_switches(self, settings_mod, saves_mod):
        settings = settings_mod.Settings.of(
            _Shell(
                global_free=True,
                history={"save": "sandbox", "free": True},
            )
        )
        plan = saves_mod.plan_for(settings, "u", history=True)
        assert plan.no_write and plan.reason == saves_mod.REASON_SANDBOX

    def test_instruction_sandbox_is_no_write(self, settings_mod, saves_mod):
        # 配置不是沙盒，但玩家用指令进了沙盒——同样不入库。
        settings = settings_mod.Settings.of(_Shell(history={"save": "shared"}))
        plan = saves_mod.plan_for(settings, "u", history=True, sandbox=True)
        assert plan.no_write and plan.free

    def test_explicit_sandbox_covers_current_pool(self, settings_mod, saves_mod):
        # 显式 /沙盒 对当期池也生效：不扣抽、不写主档。
        settings = settings_mod.Settings.of(_Shell())
        plan = saves_mod.plan_for(settings, "u", history=False, sandbox=True)
        assert plan.no_write and plan.free and plan.sandbox
        assert plan.reason == saves_mod.REASON_SANDBOX

    def test_implicit_state_does_not_cover_current_pool(self, settings_mod, saves_mod):
        # 隐性沙盒由调用方抽当期池前 drop 掉，这里收到 sandbox=False：照常扣。
        settings = settings_mod.Settings.of(_Shell())
        plan = saves_mod.plan_for(settings, "u", history=False, sandbox=False)
        assert not plan.no_write
        assert plan.deducts

    def test_isolated_and_shared_are_not_no_write(self, settings_mod, saves_mod):
        isolated = settings_mod.Settings.of(
            _Shell(history={"save": "isolated", "tickets": "separate"})
        )
        assert not saves_mod.plan_for(isolated, "u", history=True).no_write
        shared = settings_mod.Settings.of(_Shell(history={"save": "shared"}))
        assert not saves_mod.plan_for(shared, "u", history=True).no_write
