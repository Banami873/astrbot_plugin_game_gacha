"""星铁历史池：首发角色/光锥、同名多期靠档期。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

CST = timezone(timedelta(hours=8))


def ts(year, month, day) -> int:
    return int(datetime(year, month, day, 12, 0, tzinfo=CST).timestamp())


@pytest.fixture()
def modules(pkg):
    return pkg("games.hsr.history"), pkg("games.hsr.pools")


def _pool(pools, pool_id, name, kind="character", featured=True, start=(2026, 2, 10), permanent=False):
    opened = ts(*start)
    return pools.Pool(
        pool_id=pool_id,
        open_time=opened,
        end_time=opened + 20 * 86400,
        kind=kind,
        name=name,
        featured=featured,
        permanent=permanent,
    )


@pytest.fixture()
def sample(modules, pkg):
    history, pools = modules
    items = (
        _pool(pools, "char-1", "火光", "character", True, (2026, 2, 10)),
        _pool(pools, "char-1-rerun", "火光", "character", False, (2026, 8, 10)),
        _pool(pools, "cone-1", "流光定影", "light_cone", True, (2026, 5, 1)),
        _pool(pools, "cone-2", "流光定影", "light_cone", True, (2026, 8, 26)),
        _pool(pools, "char-old", "远辞畴昔", "character", True, (2025, 3, 1)),
        _pool(pools, "standard", "群星跃迁", "standard", False, (2024, 1, 1), permanent=True),
    )
    return history, items


def _settings(pkg, scope="list", pools=()):
    """星铁视角的配置：范围与名单都挂在 `hsr` 这个 id 下。"""
    return pkg("core.settings").Settings(
        scopes={"hsr": scope}, pools={"hsr": tuple(pools)}
    )


def test_only_featured_character_and_cone(modules, sample, pkg):
    history, items = sample
    index = history.build(items, ts(2026, 12, 1), _settings(pkg, "all"))
    names = {entry.name for entry in index.entries}
    assert names == {"火光", "流光定影", "远辞畴昔"}
    assert len(index.entries) == 4  # 流光定影 两期都要保留
    assert history.resolve(index, "群星跃迁").reason == "out_of_scope"


def test_same_name_needs_date(modules, sample, pkg):
    history, items = sample
    index = history.build(items, ts(2026, 12, 1), _settings(pkg, "all"))
    ambiguous = history.resolve(index, "流光定影")
    assert ambiguous.reason == "ambiguous" and len(ambiguous.candidates) == 2

    hit = history.resolve(index, "流光定影", "2026-08-26")
    assert hit.ok and hit.entry.pool_id == "cone-2"
    # 指定的是复刻那一期：名字在 blocked 里，报「不算历史池」而不是「找不到」。
    assert history.resolve(index, "火光", "2026-08-10").reason == "out_of_scope"


def test_list_scope(modules, sample, pkg):
    history, items = sample
    index = history.build(
        items, ts(2026, 12, 1),
        _settings(pkg, "list", ("火光@2026-02-10", "不存在")),
    )
    assert [entry.pool_id for entry in index.entries] == ["char-1"]
    assert index.warnings == ("不存在",)
    assert history.resolve(index, "远辞畴昔").reason == "not_listed"


def test_year_views(modules, sample, pkg):
    history, items = sample
    index = history.build(items, ts(2026, 12, 1), _settings(pkg, "all"))
    assert index.years() == (2026, 2025)
    assert index.counts(2026) == {"角色": 1, "光锥": 2}
    assert [entry.date for entry in index.by_year(2026, "光锥")] == ["2026-08-26", "2026-05-01"]
    assert history.pool_ids(index)[0] == "cone-2"
