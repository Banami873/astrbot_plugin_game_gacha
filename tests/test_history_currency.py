"""历史限定池的契约、300 井与兑换。

关键不是「兑换能不能成功」，而是**契约在两次抽卡之间是否还在**：历史池在快照里全是
已结束的，清理逻辑若不豁免，第一次攒的契约会在下一次抽卡前被清成 0，功能等于没有。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from test_isolation import FakeEvent, run

UID = "10001"
PLATFORM = "qq"
POOL_NAME = "劫尽古今"
HIST_POOL_ID = "HIST_LIMITED"
CUR_POOL_ID = "CUR_LIMITED"


class FakeSnapshot:
    def __init__(self, pools):
        self.pools = tuple(pools)

    def by_id(self, pool_id: str):
        return next((pool for pool in self.pools if pool.pool_id == pool_id), None)

    def active(self, now: int):
        return [pool for pool in self.pools if pool.is_active(now)]


@pytest.fixture()
def well_target(real_roster):
    members = real_roster.of_rarity(6, channels=("limited",))
    assert members, "干员快照里没有限定 6★"
    return members[0].char_id


@pytest.fixture()
def env(
    pkg, make_ark_plugin, store, real_roster, pools_pkg, banners_mod, limited_mod,
    pity_mod, store_mod, well_target,
):
    up5 = real_roster.of_rarity(5)[0].char_id
    hist = pools_pkg.Pool(
        pool_id=HIST_POOL_ID, rule_type="LIMITED",
        open_time=1_600_000_000, end_time=1_610_000_000,
        category="限定", name=POOL_NAME,
        limit_param={"limitedCharId": well_target},
    )
    current = pools_pkg.Pool(
        pool_id=CUR_POOL_ID, rule_type="LIMITED",
        open_time=0, end_time=4_102_444_800,
        category="限定", name="现行限定池",
    )
    banner = banners_mod.Banner(
        pool_id=HIST_POOL_ID, name=POOL_NAME, section="限时寻访",
        up6=(well_target,), up5=(up5,),
    )
    plugin = make_ark_plugin(
        store=store,
        snapshot=FakeSnapshot([hist, current]),
        roster=real_roster,
        banners=banners_mod.BannerBook({HIST_POOL_ID: banner}),
        reward_rules=pools_pkg.LimitedRewardRules(
            well={"LIMITED": 300}, contracts={"LIMITED": 1}
        ),
        limited=limited_mod.LimitedIndex(),
        channel_rules=pools_pkg.ChannelRules(
            dict(pools_pkg.DEFAULT_CHANNEL_MAP),
            dict(pools_pkg.DEFAULT_CHANNEL_BY_RULE_TYPE),
        ),
        pity_groups=pity_mod.PityGroups(),
        _load_error="", _roster_error="",
    )
    plugin.config = {
        "enable_image": False,
        "allow_network": False,
        "history": {
            "enabled": True,
            "scope_ark": "all",
            # 本文件测契约/井要读落库结果；默认档位「沙盒」不入库，必须显式改成同一存档。
            "save": "shared",
        },
    }
    return SimpleNamespace(
        plugin=plugin, store=store, store_mod=store_mod, roster=real_roster, hist=hist,
        up6=well_target, up5=up5, game=plugin.games["ark"],
    )


def _seed(store, tickets=100):
    store.insert_user(UID, PLATFORM, tickets, "2026-11-22T00:00:00+08:00")


def _history_pull(env):
    return run(env.game.run(
        "十连", FakeEvent(message=f"十连 历史 {POOL_NAME}"),
        ["历史", POOL_NAME],
    ))


class TestContracts:
    def test_two_history_pulls_keep_contracts(self, env):
        """两次抽历史池之间会各跑一次清理；保留集不生效时第二只读到 0。"""
        _seed(env.store)
        _history_pull(env)
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 10
        _history_pull(env)
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 20

    def test_current_pool_pull_does_not_wipe_history_contracts(self, env):
        """抽现行池也会跑清理，历史契约不能跟着一起消失。"""
        _seed(env.store)
        _history_pull(env)
        run(env.game.run("十连", FakeEvent(message="十连"), []))
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 10

    def test_unlisted_pool_is_still_purged(self, env, pkg):
        """保留集只含开放的历史池；没开的那一期照旧清理。"""
        _seed(env.store)
        maintenance = pkg("games.ark.maintenance")
        env.store.commit_pulls(
            UID, PLATFORM, pool_id=HIST_POOL_ID, group_key="standard",
            cost=1, six_counter=0, char_ids=("char_x",), when="2026-11-22T00:00:00+08:00",
            limited=env.store_mod.LimitedDelta(contracts=1),
        )
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 1
        maintenance.purge_finished_limited(
            env.store, uid=UID, platform=PLATFORM, snapshot=env.game.snapshot,
            now=2_000_000_000, sessions={}, keep=(),
        )
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 0


class TestWell:
    def test_300th_pull_gifts_once_and_marks_claimed(self, env, pkg, pity_mod):
        """跨过 300 送一次井，之后不再送；契约同时攒到 300。"""
        _seed(env.store, tickets=400)
        env.store.commit_pulls(
            UID, PLATFORM, pool_id=HIST_POOL_ID, group_key=pity_mod.history_group_key(HIST_POOL_ID),
            cost=299, six_counter=0, char_ids=["char_seed"] * 299,
            when="2026-11-22T00:00:00+08:00",
            limited=env.store_mod.LimitedDelta(contracts=299),
        )
        _history_pull(env)
        assert env.store.inventory_of(UID, PLATFORM).get(env.up6) == 1
        state = env.store.read_pull_state(
            UID, PLATFORM, pool_id=HIST_POOL_ID,
            group_key=pity_mod.history_group_key(HIST_POOL_ID),
        )
        assert state.well_claimed is True
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 309  # 299 + 十连 10

        _history_pull(env)
        assert env.store.inventory_of(UID, PLATFORM).get(env.up6) == 1


class TestExchange:
    def test_exchange_history_pool_by_full_name(self, env):
        """`/兑换 方舟 历史 <全称> 300 <干员>`：契约减少、仓库增加、标题带档期。"""
        _seed(env.store, tickets=400)
        env.store.commit_pulls(
            UID, PLATFORM, pool_id=HIST_POOL_ID, group_key="standard",
            cost=300, six_counter=0, char_ids=["char_seed"] * 300,
            when="2026-11-22T00:00:00+08:00",
            limited=env.store_mod.LimitedDelta(contracts=300),
        )
        name = env.roster.name_of(env.up6)
        text = run(env.game.run(
            "兑换",
            FakeEvent(message=f"兑换 历史 {POOL_NAME} 300 {name}"),
            ["历史", POOL_NAME, "300", name],
        ))
        assert "历史" in text and "2020-09-13" in text
        assert name in text
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 0
        assert env.store.inventory_of(UID, PLATFORM).get(env.up6) == 1

    def test_wrong_candidate_lists_options(self, env):
        """写错名字时列出候选，而不是扣掉契约。"""
        _seed(env.store, tickets=400)
        env.store.commit_pulls(
            UID, PLATFORM, pool_id=HIST_POOL_ID, group_key="standard",
            cost=300, six_counter=0, char_ids=["char_seed"] * 300,
            when="2026-11-22T00:00:00+08:00",
            limited=env.store_mod.LimitedDelta(contracts=300),
        )
        text = run(env.game.run(
            "兑换",
            FakeEvent(message=f"兑换 历史 {POOL_NAME} 300 不存在的人"),
            ["历史", POOL_NAME, "300", "不存在的人"],
        ))
        assert env.roster.name_of(env.up6) in text
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 300

    def test_pools_do_not_share_contracts(self, env):
        """历史池与现行池的契约各记各的，兑换历史池不动现行池。"""
        _seed(env.store)
        env.store.commit_pulls(
            UID, PLATFORM, pool_id=CUR_POOL_ID, group_key="standard",
            cost=10, six_counter=0, char_ids=["char_seed"] * 10,
            when="2026-11-22T00:00:00+08:00",
            limited=env.store_mod.LimitedDelta(contracts=10),
        )
        _history_pull(env)
        assert env.store.contracts_of(UID, PLATFORM, CUR_POOL_ID) == 10
        assert env.store.contracts_of(UID, PLATFORM, HIST_POOL_ID) == 10
