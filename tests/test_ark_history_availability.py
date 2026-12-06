"""历史池只能抽到开池时已进常驻池的干员（方舟）。

回归点：当期名册是「现在」的快照，老干员已从中坚池分流、新干员陆续加入标准池。
拿它直接回放 2020 年的池，6★ 候选里会有 71/73 人是开池后才实装的——玩家在历史池
「歪出」了穿越干员。判据按用户拍板：常驻池首见；当期 UP 无条件可出；完全没有 UP
记录的开服老干员视为一直在池。
"""

from __future__ import annotations

POOL_2020 = 1_588_316_400  # 遗愿焰火，2020-05-01
WEINA = "char_1019_siege2"  # 维娜·维多利亚：2024-10 首发，2026-06 才进常驻
BLUE = "char_129_bluep"  # 蓝毒：2019-06 进常驻，后归入中坚
FANG = "char_123_fang"  # 芬：开服 3★，从不进 UP 名单


class TestCandidateFiltering:
    def test_2020_pool_candidates_exclude_future_operators(
        self, pkg, real_banners, real_snapshot, real_roster, pools_pkg
    ):
        """裁完仍有足够候选，且开池后才进常驻的干员一个都不在。"""
        debut_mod = pkg("games.ark.debut")
        ark_engine = pkg("games.ark.engine")
        index = debut_mod.build(real_banners, real_snapshot)
        pool = real_snapshot.by_id("LIMITED_9_0_3")  # 遗愿焰火，2020-05
        assert pool is not None
        channels = debut_mod.channels_at(("limited", "standard"), pool, real_snapshot)

        for star in (6, 5):
            members = ark_engine.candidates(
                real_roster, pool, star, channels=channels, as_of=pool.open_time, index=index
            )
            assert members, f"{star}★ 裁完为空，历史池会抽卡失败"
            future = [c.name for c in members if not index.available_at(c.char_id, pool.open_time)]
            assert future == [], f"{star}★ 仍有未来干员：{future[:5]}"

    def test_mismatched_up_list_does_not_rescue_future_operator(self, pkg, real_roster):
        """名单错配的 UP 也守时点：2020 池挂上 2024 才实装的干员时不能把她放回来。"""
        debut_mod = pkg("games.ark.debut")
        ark_engine = pkg("games.ark.engine")
        future = "char_1019_siege2"  # 维娜：2024 实装，2026 才进常驻
        members = ark_engine.candidates(
            real_roster,
            type("P", (), {"char_ids": ()})(),
            6,
            channels=("standard",),
            as_of=POOL_2020,
            index=debut_mod.DebutIndex(permanent={future: 1_780_516_800}, any_pool={}),
        )
        assert future not in [c.char_id for c in members]

    def test_current_pool_is_untouched(self, pkg, real_roster):
        """不传 as_of 时候选与旧行为完全一致——当期池不能被历史裁剪波及。"""
        ark_engine = pkg("games.ark.engine")
        pool = type("P", (), {"char_ids": ()})()
        before = ark_engine.candidates(real_roster, pool, 6, channels=("standard",))
        after = ark_engine.candidates(
            real_roster, pool, 6, channels=("standard",), as_of=0, index=None
        )
        assert before == after


class TestHistoryDrawIntegration:
    def test_history_pull_never_yields_future_operators(
        self, pkg, make_ark_plugin, store, real_roster, real_banners, real_snapshot,
        banners_mod, pools_pkg, limited_mod, pity_mod,
    ):
        """端到端：抽 2020 年的池，几百抽里一个未来干员都不该出现。"""
        from conftest import PLUGIN_DIR

        debut_mod = pkg("games.ark.debut")
        history_mod = pkg("games.ark.history")
        settings_mod = pkg("core.settings")
        index = debut_mod.build(real_banners, real_snapshot)
        history = history_mod.build(real_snapshot, real_banners, 1_795_000_000)
        entry = next(
            (e for e in history.eligible if e.pool.pool_id == "LIMITED_9_0_3"), None
        )
        assert entry is not None
        pool = entry.pool
        banner = real_banners.get(pool.pool_id)

        plugin = make_ark_plugin(
            store=store,
            snapshot=real_snapshot,
            roster=real_roster,
            banners=real_banners,
            debut=index,
            channel_rules=pools_pkg.ChannelRules(
                dict(pools_pkg.DEFAULT_CHANNEL_MAP),
                dict(pools_pkg.DEFAULT_CHANNEL_BY_RULE_TYPE),
            ),
            limited=limited_mod.LimitedIndex(),
            pity_groups=pity_mod.load_pity_groups(
                PLUGIN_DIR / "resources" / "ark" / "pity_groups.json"
            ),
            up_rules=pools_pkg.load_up_share(
                PLUGIN_DIR / "resources" / "ark" / "pool_rules.json"
            ),
            _load_error="", _roster_error="",
        )
        plugin.config = {
            "enable_image": False,
            "allow_network": False,
            "history": {
                "enabled": True,
                "scope_ark": "all",
                "save": "shared",
            },
        }
        service = pkg("games.ark.service")
        store.insert_user("10099", "qq", 1000, "2026-11-27T00:00:00+08:00")
        # 5 批 × 10 抽：修复前随手就能抽到 2021 年后才进池的人（6★ 候选 71/73 是未来）。
        bad: list[str] = []
        for _ in range(5):
            outcome = service.draw_and_commit(
                plugin.games["ark"], "10099", "qq", pool, 10,
                "history:" + pool.pool_id, as_of=pool.open_time,
            )
            assert outcome.ok, outcome.error
            for draft in outcome.batch.drafts:
                if not index.available_at(draft.char_id, pool.open_time):
                    bad.append(draft.name)
        assert bad == [], f"历史池抽到了未来干员：{bad[:5]}"

    def test_current_pool_pull_keeps_all_operators(self, pkg, make_ark_plugin, store, real_roster, pools_pkg):
        """当期池不带 as_of：整份名册照旧可出，不受历史裁剪影响。"""
        from conftest import PLUGIN_DIR

        pool = pools_pkg.Pool(
            pool_id="CUR", rule_type="LIMITED", open_time=0,
            end_time=4_102_444_800, category="限定", name="当期池",
        )
        pity_mod = pkg("core.pity")
        plugin = make_ark_plugin(
            store=store, snapshot=type("S", (), {"by_id": lambda self, _: pool})(),
            roster=real_roster,
            channel_rules=pools_pkg.ChannelRules(
                dict(pools_pkg.DEFAULT_CHANNEL_MAP),
                dict(pools_pkg.DEFAULT_CHANNEL_BY_RULE_TYPE),
            ),
            limited=pkg("games.ark.limited").LimitedIndex(),
            pity_groups=pity_mod.load_pity_groups(
                PLUGIN_DIR / "resources" / "ark" / "pity_groups.json"
            ),
            up_rules=pools_pkg.load_up_share(
                PLUGIN_DIR / "resources" / "ark" / "pool_rules.json"
            ),
            _load_error="", _roster_error="",
        )
        service = pkg("games.ark.service")
        store.insert_user("10098", "qq", 1000, "2026-11-27T00:00:00+08:00")
        outcome = service.draw_and_commit(
            plugin.games["ark"], "10098", "qq", pool, 10, "limited_0"
        )
        assert outcome.ok, outcome.error
        assert len(outcome.batch.drafts) == 10


class TestDebutIndex:
    def test_future_constant_operator_is_not_available_at_2020(self, pkg, real_banners, real_snapshot):
        """常驻首见晚于开池的干员，在该历史池时点不可出。"""
        index = pkg("games.ark.debut").build(real_banners, real_snapshot)
        assert index.available_at(WEINA, POOL_2020) is False

    def test_early_constant_operator_is_available_at_2020(self, pkg, real_banners, real_snapshot):
        """常驻首见早于开池的干员可出；无 UP 记录的开服老干员也算。"""
        index = pkg("games.ark.debut").build(real_banners, real_snapshot)
        assert index.available_at(BLUE, POOL_2020) is True
        assert index.available_at(FANG, POOL_2020) is True
