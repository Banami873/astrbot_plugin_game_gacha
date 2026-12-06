"""方舟历史池索引：三类范围、复刻排除、全等定位与名单制。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

CST = timezone(timedelta(hours=8))


def ts(year, month, day) -> int:
    return int(datetime(year, month, day, 12, 0, tzinfo=CST).timestamp())


@pytest.fixture()
def modules(pkg):
    return pkg("games.ark.history"), pkg("games.ark.pools"), pkg("games.ark.banners")


def _pool(pools, pool_id, name, rule, start, end=None, category="限时"):
    opened = ts(*start)
    return pools.Pool(
        pool_id=pool_id,
        open_time=opened,
        end_time=ts(*end) if end else opened + 20 * 86400,
        rule_type=rule,
        category=category,
        name=name,
    )


def _banner(banners, pool_id, name):
    return banners.Banner(pool_id=pool_id, name=name, section="限时寻访", up6=("char_1",))


@pytest.fixture()
def sample(modules):
    history, pools, banners = modules
    entries = [
        _pool(pools, "LIMITED_70_0_1", "劫尽古今", "LIMITED", (2026, 2, 10)),
        _pool(pools, "LIMITED_70_0_2", "劫尽古今·复刻", "LIMITED", (2026, 6, 1)),
        _pool(pools, "LINKAGE_1", "石白深蓝之夜", "LINKAGE", (2026, 9, 4)),
        _pool(pools, "SINGLE_1", "幽境狩人", "SINGLE", (2026, 6, 1)),
        _pool(pools, "SINGLE_OLD", "旧单UP", "SINGLE", (2025, 3, 1)),
        _pool(pools, "DOUBLE_1", "标准寻访·175", "DOUBLE", (2026, 1, 1), category="常驻"),
        _pool(pools, "NORMAL_1", "联合行动24", "NORMAL", (2026, 5, 1)),
        _pool(pools, "SINGLE_NOUP", "无名单单UP", "SINGLE", (2026, 4, 1)),
    ]
    snapshot = pools.Snapshot(pools=tuple(entries))
    book = banners.BannerBook(
        by_pool={
            "LIMITED_70_0_1": _banner(banners, "LIMITED_70_0_1", "劫尽古今"),
            "LIMITED_70_0_2": _banner(banners, "LIMITED_70_0_2", "劫尽古今·复刻"),
            "LINKAGE_1": _banner(banners, "LINKAGE_1", "石白深蓝之夜"),
            "SINGLE_1": _banner(banners, "SINGLE_1", "幽境狩人"),
            "SINGLE_OLD": _banner(banners, "SINGLE_OLD", "旧单UP"),
            "DOUBLE_1": _banner(banners, "DOUBLE_1", "标准寻访·175"),
            "NORMAL_1": _banner(banners, "NORMAL_1", "联合行动24"),
        }
    )
    return history, snapshot, book


def _settings(settings_mod, scope="list", pools=()):
    """方舟视角的配置：范围与名单都挂在 `arknights` 这个 id 下。"""
    return settings_mod.Settings(
        scopes={"ark": scope}, pools={"ark": tuple(pools)}
    )


def test_scope_excludes_reruns_and_regular(modules, sample, pkg):
    history, snapshot, book = sample
    index = history.build(
        snapshot, book, ts(2026, 12, 1),
        _settings(pkg("core.settings"), "all"),
    )
    names = {entry.name for entry in index.entries}
    assert names == {"劫尽古今", "石白深蓝之夜", "幽境狩人", "旧单UP"}
    assert "无名单单UP" not in names


def test_all_scope_keeps_everything_eligible(modules, sample, pkg):
    history, snapshot, book = sample
    index = history.build(
        snapshot, book, ts(2026, 12, 1),
        _settings(pkg("core.settings"), "all"),
    )
    assert len(index.entries) == 4


def test_list_scope_and_warnings(modules, sample, pkg):
    history, snapshot, book = sample
    index = history.build(
        snapshot, book, ts(2026, 12, 1),
        _settings(pkg("core.settings"), "list", ("劫尽古今", "不存在的池")),
    )
    assert [entry.name for entry in index.entries] == ["劫尽古今"]
    assert index.listed is True
    assert index.warnings == ("不存在的池",)


def test_resolve_exact_and_dedupe(modules, sample, pkg):
    history, snapshot, book = sample
    # 造一个同名两期：方舟按「同名保最早」处理，后面的视作复刻。
    pools = pkg("games.ark.pools")
    extra = _pool(pools, "SINGLE_DUP", "幽境狩人", "SINGLE", (2026, 8, 1))
    snap = pools.Snapshot(pools=tuple(snapshot.pools) + (extra,))
    book2 = pkg("games.ark.banners").BannerBook(
        by_pool=dict(book.by_pool, SINGLE_DUP=book.get("SINGLE_1"))
    )
    index = history.build(
        snap, book2, ts(2026, 12, 1),
        _settings(pkg("core.settings"), "all"),
    )
    hit = history.resolve(index, "幽境狩人")
    assert hit.ok and hit.entry.date == "2026-06-01"

    # 前缀不匹配：历史池名里全是数字，前缀会一次命中几十个。
    assert history.resolve(index, "幽境").reason == "not_found"
    assert history.resolve(index, "标准寻访·175").reason == "out_of_scope"


def test_resolve_distinguishes_not_listed(modules, sample, pkg):
    history, snapshot, book = sample
    index = history.build(
        snapshot, book, ts(2026, 12, 1),
        _settings(pkg("core.settings"), "list", ("劫尽古今",)),
    )
    assert history.resolve(index, "劫尽古今").ok
    assert history.resolve(index, "幽境狩人").reason == "not_listed"
    assert history.resolve(index, "标准寻访·175").reason == "out_of_scope"


def test_year_views(modules, sample, pkg):
    history, snapshot, book = sample
    index = history.build(snapshot, book, ts(2026, 12, 1), _settings(pkg("core.settings"), "all"))
    assert index.years() == (2026, 2025)
    assert [entry.name for entry in index.by_year(2026)] == ["石白深蓝之夜", "幽境狩人", "劫尽古今"]
    assert [entry.name for entry in index.by_year(2026, "限定")] == ["劫尽古今"]
    assert index.counts(2026) == {"限定": 1, "联动": 1, "单UP": 1}
    assert history.pool_ids(index) == ("LINKAGE_1", "SINGLE_1", "LIMITED_70_0_1", "SINGLE_OLD")
