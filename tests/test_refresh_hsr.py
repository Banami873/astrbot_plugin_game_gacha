"""星铁 refresh 库的比对、校验、检查点与站点体检测试。

原 `tools/build_hsr_data.py` 没有测试，迁入库后补上；v0.3.1 的新行为集中在
`refresh_pools`（全量即检查）与 `check_site`（JS 入口哈希漂移）。
"""

from __future__ import annotations

import asyncio
import json

import pytest


# ---- 最小可用数据（能过 check_structure）-----------------------------------


def _roster() -> dict:
    characters = [
        {"id": "1001", "name": "甲", "rarity": 5, "path": "Knight", "element": "Ice"},
        {"id": "1002", "name": "乙", "rarity": 4, "path": "Mage", "element": "Fire"},
    ] + [
        {"id": f"100{n}", "name": f"常驻{n}", "rarity": 4, "path": "Warrior", "element": "Wind"}
        for n in range(3, 8)
    ]
    light_cones = [
        {"id": "2001", "name": "丙", "rarity": 3},
        {"id": "3001", "name": "丁", "rarity": 5},
    ] + [
        {"id": f"300{n}", "name": f"常驻锥{n}", "rarity": 4}
        for n in range(2, 7)
    ]
    return {"characters": characters, "light_cones": light_cones}


def _pools_doc(fetched_at: str = "2026-11-21 08:00:00") -> dict:
    return {
        "fetched_at": fetched_at,
        "source": "biligame-wiki",
        "pools": [
            {
                "pool_id": "char-1-1",
                "kind": "character",
                "name": "新池",
                "series": "",
                "featured": True,
                "permanent": False,
                "start_time": 1,
                "end_time": 2,
                "up5": [{"id": "1001", "name": "甲"}],
                "up4": [{"id": "1002", "name": "乙"}],
            },
            {
                "pool_id": "cone-1-1",
                "kind": "light_cone",
                "name": "锥池",
                "series": "",
                "featured": False,
                "permanent": False,
                "start_time": 1,
                "end_time": 2,
                "up5": [{"id": "3001", "name": "丁"}],
                "up4": [],
            },
            {"pool_id": "standard", "kind": "standard", "name": "群星跃迁",
             "series": "", "featured": False, "permanent": True,
             "start_time": 0, "end_time": 4_102_444_800, "up5": [], "up4": []},
        ],
    }


def _rules() -> dict:
    rules = json.loads(json.dumps(_mod().sources.DEFAULT_RULES))
    rules["standard5"] = ["1001", "1002", "1003", "1004", "1005", "1006", "1007"]
    rules["standard_cone5"] = ["3001", "3002", "3003", "3004", "3005", "3006", "2001"]
    return rules


def _mod():
    """按包路径拿 refresh 模块（与 conftest 的 package_module 同一套）。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import importlib

    return importlib.import_module(
        "data.plugins.astrbot_plugin_game_gacha.games.hsr.refresh"
    )


def _sub(name):
    """取 refresh 包里的子模块。

    包根的 `checkpoint` 是入口函数（运行时按协议调它），同名模块被它盖住了，
    所以要替换模块内的名字必须按路径取。
    """
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import importlib

    return importlib.import_module(
        f"data.plugins.astrbot_plugin_game_gacha.games.hsr.refresh.{name}"
    )


def _portraits():
    """渲染层的模块级映射常量（rebuild_site_maps 会就地覆盖它们）。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[4]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import importlib

    return importlib.import_module(
        "data.plugins.astrbot_plugin_game_gacha.games.hsr.render.portraits"
    )


def _write_env(tmp_path, mod, *, pools=None, roster=None, rules=None):
    (tmp_path / "pools.json").write_text(
        json.dumps(pools if pools is not None else _pools_doc()), encoding="utf-8"
    )
    (tmp_path / "roster.json").write_text(
        json.dumps(roster if roster is not None else _roster()), encoding="utf-8"
    )
    (tmp_path / "pool_rules.json").write_text(
        json.dumps(rules if rules is not None else _rules()), encoding="utf-8"
    )


# ---- 纯函数 ----------------------------------------------------------------


class TestPureFunctions:
    def test_without_timestamp_ignores_fetched_at(self):
        mod = _mod()
        first = mod.snapshot.without_timestamp(_pools_doc("2026-11-20 08:00:00"))
        second = mod.snapshot.without_timestamp(_pools_doc("2026-11-21 08:00:00"))
        assert first == second

    def test_merge_rules_fills_missing_keeps_existing(self):
        mod = _mod()
        merged = mod.snapshot.merge_rules({"character_event": {"base5": 0.9}}, _rules())
        # 手改过的值不动，缺的段补上
        assert merged["character_event"] == {"base5": 0.9}
        assert merged["standard5"] == ["1001", "1002", "1003", "1004", "1005", "1006", "1007"]

    def test_collect_raises_when_index_page_broken(self, monkeypatch):
        mod = _mod()
        monkeypatch.setattr(mod.parse, "wiki_wikitext", lambda page, timeout=60: "没有引用")
        with pytest.raises(ValueError):
            mod.parse.collect()


# ---- 光锥池的持有角色（同期同号配对）--------------------------------------


def _pair_roster() -> dict:
    """两对配对用的名册：角色甲/乙/丙，光锥丁戊己，命途与各自的主人一致。"""
    return {
        "characters": [
            {"id": "1001", "name": "甲", "rarity": 5, "path": "Knight", "element": "Ice"},
            {"id": "1002", "name": "乙", "rarity": 5, "path": "Mage", "element": "Fire"},
            {"id": "1003", "name": "丙", "rarity": 5, "path": "Rogue", "element": "Wind"},
        ],
        "light_cones": [
            {"id": "3001", "name": "丁", "rarity": 5, "path": "Knight"},
            {"id": "3002", "name": "戊", "rarity": 5, "path": "Mage"},
            {"id": "3003", "name": "己", "rarity": 5, "path": "Rogue"},
        ],
    }


def _pair_pool(pool_id: str, kind: str, name: str, item_id: str, item_name: str) -> dict:
    return {
        "pool_id": pool_id,
        "kind": kind,
        "name": name,
        "series": "",
        "featured": False,
        "permanent": False,
        "start_time": 1,
        "end_time": 2,
        "up5": [{"id": item_id, "name": item_name}],
        "up4": [],
    }


class TestConeOwners:
    """wiki 的光锥模板没有角色字段，持有角色只能靠池 id 的「同期同号」配出来。"""

    def test_pairs_same_phase_and_number(self):
        mod = _mod()
        pools = [
            _pair_pool("char-1-1", "character", "甲", "1001", "甲"),
            _pair_pool("cone-1-1", "light_cone", "丁池", "3001", "丁"),
        ]
        assert mod.parse.attach_cone_owners(pools, _pair_roster()) == []
        assert pools[1]["owner"] == {"id": "1001", "name": "甲"}

    def test_bundle_suffix_pairs_one_by_one(self):
        """拆开的合集靠 `-1/-2` 序号对齐，不能都配到第一个人。"""
        mod = _mod()
        pools = [
            _pair_pool("char-1-2-1", "character", "甲", "1001", "甲"),
            _pair_pool("char-1-2-2", "character", "乙", "1002", "乙"),
            _pair_pool("cone-1-2-1", "light_cone", "丁池", "3001", "丁"),
            _pair_pool("cone-1-2-2", "light_cone", "戊池", "3002", "戊"),
        ]
        assert mod.parse.attach_cone_owners(pools, _pair_roster()) == []
        assert [p.get("owner", {}).get("name") for p in pools[2:]] == ["甲", "乙"]

    def test_collab_prefix_is_part_of_the_key(self):
        """联动期的编号与普通期可能撞号，`collab-` 必须算进配对键。"""
        mod = _mod()
        pools = [
            _pair_pool("char-collab-1-1", "collab_character", "丙", "1003", "丙"),
            _pair_pool("char-1-1", "character", "甲", "1001", "甲"),
            _pair_pool("cone-collab-1-1", "collab_light_cone", "己池", "3003", "己"),
        ]
        assert mod.parse.attach_cone_owners(pools, _pair_roster()) == []
        assert pools[2]["owner"]["name"] == "丙"

    def test_path_mismatch_drops_the_owner(self):
        """命途对不上说明 wiki 可能换了排列顺序：宁可没有持有角色，不给错人。"""
        mod = _mod()
        roster = _pair_roster()
        roster["light_cones"][0]["path"] = "Mage"  # 丁其实是 Mage
        pools = [
            _pair_pool("char-1-1", "character", "甲", "1001", "甲"),
            _pair_pool("cone-1-1", "light_cone", "丁池", "3001", "丁"),
        ]
        problems = mod.parse.attach_cone_owners(pools, roster)
        assert "owner" not in pools[1]
        assert problems and "命途" in problems[0]

    def test_no_counterpart_is_silent(self):
        """角色池那期没抓到不是异常：不标 owner，也不该报跳过。"""
        mod = _mod()
        pools = [_pair_pool("cone-1-1", "light_cone", "丁池", "3001", "丁")]
        assert mod.parse.attach_cone_owners(pools, _pair_roster()) == []
        assert "owner" not in pools[0]

    def test_rerun_clears_a_stale_owner(self):
        mod = _mod()
        pools = [
            _pair_pool("char-1-1", "character", "甲", "1001", "甲"),
            _pair_pool("cone-1-1", "light_cone", "丁池", "3001", "丁"),
        ]
        pools[1]["owner"] = {"id": "9999", "name": "上一次的人"}
        mod.parse.attach_cone_owners(pools, _pair_roster())
        assert pools[1]["owner"] == {"id": "1001", "name": "甲"}

    def test_standard_pool_has_no_key(self):
        mod = _mod()
        assert mod.parse._pair_key("standard") is None
        assert mod.parse._pair_key("cone-068-2-3") == ("", "068", "2", "3")
        assert mod.parse._pair_key("char-collab-040-1") == ("collab-", "040", "1", "")

    def test_check_structure_rejects_unknown_owner(self):
        mod = _mod()
        pools = _pools_doc()
        pools["pools"][1]["owner"] = {"id": "8888", "name": "查无此人"}
        problems = mod.snapshot.check_structure(_roster(), pools, _rules())
        assert any("8888" in line and "owner" in line for line in problems)

    def test_check_structure_accepts_missing_owner(self):
        """旧快照没有 owner 也要能通过——这是向后兼容的那一半。"""
        mod = _mod()
        problems = mod.snapshot.check_structure(_roster(), _pools_doc(), _rules())
        assert not [line for line in problems if "owner" in line]


# ---- 卡池与名册检查点 --------------------------------------------------------


class TestRefreshPools:
    def test_same_content_touches_nothing(self, tmp_path, monkeypatch):
        mod = _mod()
        _write_env(tmp_path, mod)
        monkeypatch.setattr(_sub("checkpoint"), "collect",
            lambda: (_pools_doc("2099-01-01 00:00:00"), _roster(), _rules(), []),
        )
        reloads = []
        summary = _sub("checkpoint").refresh_pools(tmp_path, reload_data=lambda: reloads.append(1))
        assert "无更新" in summary
        assert reloads == []
        # fetched_at 不该被改写
        assert json.loads((tmp_path / "pools.json").read_text(encoding="utf-8"))[
            "fetched_at"
        ] == "2026-11-21 08:00:00"

    def test_changed_content_writes_and_reloads(self, tmp_path, monkeypatch):
        mod = _mod()
        _write_env(tmp_path, mod)
        new_pools = _pools_doc()
        new_pools["pools"][0]["name"] = "更新的池"
        monkeypatch.setattr(_sub("checkpoint"), "collect", lambda: (new_pools, _roster(), _rules(), ["跳过原因"])
        )
        reloads = []
        summary = _sub("checkpoint").refresh_pools(tmp_path, reload_data=lambda: reloads.append(1))
        assert "已更新" in summary
        assert reloads == [1]
        assert (
            json.loads((tmp_path / "pools.json").read_text(encoding="utf-8"))["pools"][0][
                "name"
            ]
            == "更新的池"
        )

    def test_first_run_writes_when_files_missing(self, tmp_path, monkeypatch):
        mod = _mod()
        monkeypatch.setattr(_sub("checkpoint"), "collect", lambda: (_pools_doc(), _roster(), _rules(), [])
        )
        summary = _sub("checkpoint").refresh_pools(tmp_path, reload_data=lambda: None)
        assert "已更新" in summary
        assert (tmp_path / "pools.json").exists()

    def test_bad_structure_rejected(self, tmp_path, monkeypatch):
        mod = _mod()
        _write_env(tmp_path, mod)
        bad_rules = _rules()
        del bad_rules["standard5"]
        new_pools = _pools_doc()
        new_pools["pools"][0]["name"] = "更新的池"
        monkeypatch.setattr(_sub("checkpoint"), "collect", lambda: (new_pools, _roster(), bad_rules, [])
        )
        summary = _sub("checkpoint").refresh_pools(tmp_path, reload_data=lambda: None)
        assert "拒绝写盘" in summary
        # 现有 rules 没被写坏
        assert json.loads((tmp_path / "pool_rules.json").read_text(encoding="utf-8"))[
            "standard5"
        ] == ["1001", "1002", "1003", "1004", "1005", "1006", "1007"]

    def test_collect_failure_is_skip_not_rebuild(self, tmp_path, monkeypatch):
        mod = _mod()

        def boom():
            raise ValueError("wiki 结构变了")

        monkeypatch.setattr(_sub("checkpoint"), "collect", boom)
        summary = _sub("checkpoint").refresh_pools(tmp_path, reload_data=lambda: None)
        assert "检查失败" in summary

    def test_reload_failure_reported_not_raised(self, tmp_path, monkeypatch):
        mod = _mod()
        _write_env(tmp_path, mod)
        new_pools = _pools_doc()
        new_pools["pools"][0]["name"] = "更新的池"
        monkeypatch.setattr(_sub("checkpoint"), "collect", lambda: (new_pools, _roster(), _rules(), []))

        def broken_reload():
            raise AttributeError("旧数据还在")

        summary = _sub("checkpoint").refresh_pools(tmp_path, reload_data=broken_reload)
        assert "热重载失败" in summary

    def test_write_dir_keeps_the_package_baseline_untouched(self, tmp_path, monkeypatch):
        """给了 `write_dir` 就只写覆盖层：包内基线一个字节都不动。"""
        mod = _mod()
        base = tmp_path / "base"
        base.mkdir()
        _write_env(base, mod)
        layer = tmp_path / "data" / "assets" / "hsr" / "snapshot"
        new_pools = _pools_doc()
        new_pools["pools"][0]["name"] = "更新的池"
        monkeypatch.setattr(
            _sub("checkpoint"), "collect", lambda: (new_pools, _roster(), _rules(), [])
        )
        before = (base / "pools.json").read_text(encoding="utf-8")
        before_roster = (base / "roster.json").read_text(encoding="utf-8")

        summary = _sub("checkpoint").refresh_pools(
            base, write_dir=layer, reload_data=lambda: None
        )

        assert "已更新" in summary
        assert (base / "pools.json").read_text(encoding="utf-8") == before
        assert (base / "roster.json").read_text(encoding="utf-8") == before_roster
        assert sorted(path.name for path in layer.iterdir()) == [
            "pool_rules.json",
            "pools.json",
            "roster.json",
        ]
        assert json.loads((layer / "pools.json").read_text(encoding="utf-8"))["pools"][0][
            "name"
        ] == "更新的池"


# ---- 站点映射体检 ------------------------------------------------------------


class TestSiteCheck:
    def _state(self, tmp_path, fingerprint):
        mod = _mod()
        (tmp_path / mod.sources.STATE_NAME).write_text(
            json.dumps({"site_js_hash": fingerprint}), encoding="utf-8"
        )

    def test_no_drift_touches_nothing(self, tmp_path, monkeypatch):
        mod = _mod()
        self._state(tmp_path, "fp-1")
        monkeypatch.setattr(mod.site, "site_fingerprint", lambda: "fp-1")
        called = []
        monkeypatch.setattr(mod.site, "rebuild_site_maps", lambda ui_dir=None: called.append(1))
        summary = mod.site.check_site(tmp_path)
        assert "无漂移" in summary
        assert called == []

    def test_fingerprint_is_stable_and_order_insensitive(self, monkeypatch):
        mod = _mod()
        monkeypatch.setattr(mod.site, "homepage_js_urls", lambda: ["b.js", "a.js"]
        )
        first = mod.site.site_fingerprint()
        monkeypatch.setattr(mod.site, "homepage_js_urls", lambda: ["a.js", "b.js"])
        assert mod.site.site_fingerprint() == first

    def test_drift_rebuilds_and_saves_state(self, tmp_path, monkeypatch):
        mod = _mod()
        self._state(tmp_path, "old-fp")
        monkeypatch.setattr(mod.site, "site_fingerprint", lambda: "new-fp")
        monkeypatch.setattr(mod.site, "rebuild_site_maps", lambda ui_dir=None: "站点卡面 1 张")
        summary = mod.site.check_site(tmp_path)
        assert "已重建" in summary
        state = json.loads((tmp_path / mod.sources.STATE_NAME).read_text(encoding="utf-8"))
        assert state["site_js_hash"] == "new-fp"

    def test_site_down_reports_failure(self, tmp_path, monkeypatch):
        mod = _mod()

        def boom():
            raise RuntimeError("SSL EOF")

        monkeypatch.setattr(mod.site, "site_fingerprint", boom)
        summary = mod.site.check_site(tmp_path)
        assert "体检失败" in summary

    def test_rebuild_failure_keeps_mapping(self, tmp_path, monkeypatch):
        mod = _mod()
        self._state(tmp_path, "old-fp")
        monkeypatch.setattr(mod.site, "site_fingerprint", lambda: "new-fp")

        def boom(ui_dir=None):
            raise RuntimeError("抓不到 JS")

        monkeypatch.setattr(mod.site, "rebuild_site_maps", boom)
        summary = mod.site.check_site(tmp_path)
        assert "重建失败" in summary
        state = json.loads((tmp_path / mod.sources.STATE_NAME).read_text(encoding="utf-8"))
        assert state["site_js_hash"] == "old-fp"

    def test_missing_path_icons_are_named(self, tmp_path, monkeypatch):
        """映射都在、JS 没漂，但命途徽章没了：摘要必须点名。

        这一支是「装完出图没命途」的现场——只报「无漂移」会让人以为素材是齐的。
        """
        mod = _mod()
        self._state(tmp_path, "fp-1")
        monkeypatch.setattr(mod.site, "site_fingerprint", lambda: "fp-1")
        ui = tmp_path / "ui"
        (ui / "path_icons").mkdir(parents=True)
        for name in mod.sources.MAP_NAMES:
            (ui / name).write_text("{}", encoding="utf-8")
        summary = mod.site.check_site(tmp_path, ui)
        assert "无漂移" in summary
        assert "缺命途徽章 9 个" in summary

    def test_missing_maps_force_rebuild(self, tmp_path, monkeypatch):
        """映射文件缺失也算漂移：重建一次才有机会补回光锥卡面与单抽取景。"""
        mod = _mod()
        self._state(tmp_path, "fp-1")
        monkeypatch.setattr(mod.site, "site_fingerprint", lambda: "fp-1")
        called = []
        monkeypatch.setattr(mod.site, "rebuild_site_maps", lambda ui_dir=None: called.append(1) or "修好了"
        )
        ui = tmp_path / "ui"
        ui.mkdir()
        assert "已重建" in mod.site.check_site(tmp_path, ui)
        assert called == [1]

    def test_rebuild_without_splash_map_keeps_other_maps(self, tmp_path, monkeypatch):
        """splash-map 缺失只跳过它自己，另两份照常重建（id→slug 补不出来，别连坐）。"""
        mod = _mod()
        ui = tmp_path / "ui"
        ui.mkdir()
        monkeypatch.setattr(mod.site, "collect_js", lambda: ["JS"])
        monkeypatch.setattr(mod.site, "slug_to_file", lambda sources: {"a": "a.webp"})
        monkeypatch.setattr(mod.site, "light_cone_map", lambda sources: {"2001": {"file": "x"}})
        monkeypatch.setattr(mod.site, "single_splash_offsets", lambda sources: {"1001": {"w": 90}})
        # rebuild 会把结论写回 portraits 的模块级常量，用例结束要还原，否则污染其他用例。
        portraits = _portraits()
        monkeypatch.setattr(portraits, "SPLASH_MAP", portraits.SPLASH_MAP)
        monkeypatch.setattr(portraits, "LC_MAP", portraits.LC_MAP)
        monkeypatch.setattr(portraits, "SINGLE_OFFSET", portraits.SINGLE_OFFSET)

        summary = mod.site.rebuild_site_maps(ui)
        assert "splash-map.json 缺失" in summary
        assert (ui / "light-cone-map.json").exists()
        assert (ui / "splash-single-offset.json").exists()
        assert not (ui / "splash-map.json").exists()

    def test_rebuild_keeps_old_maps_when_parse_comes_back_empty(self, tmp_path, monkeypatch):
        """站点慢、大 chunk 超时时两份表解析为空，旧文件必须留着。"""
        mod = _mod()
        ui = tmp_path / "ui"
        ui.mkdir()
        old_cones = {"2001": {"slug": "甲", "star": 3, "file": "old.webp"}}
        old_single = {"1001": {"w": 90, "t": 120}}
        (ui / "light-cone-map.json").write_text(
            json.dumps(old_cones, ensure_ascii=False), encoding="utf-8"
        )
        (ui / "splash-single-offset.json").write_text(
            json.dumps(old_single, ensure_ascii=False), encoding="utf-8"
        )
        monkeypatch.setattr(mod.site, "collect_js", lambda: ["JS"])
        monkeypatch.setattr(mod.site, "slug_to_file", lambda sources: {})
        monkeypatch.setattr(mod.site, "light_cone_map", lambda sources: {})
        monkeypatch.setattr(mod.site, "single_splash_offsets", lambda sources: {})
        portraits = _portraits()
        monkeypatch.setattr(portraits, "SPLASH_MAP", portraits.SPLASH_MAP)
        monkeypatch.setattr(portraits, "LC_MAP", portraits.LC_MAP)
        monkeypatch.setattr(portraits, "SINGLE_OFFSET", portraits.SINGLE_OFFSET)

        summary = mod.site.rebuild_site_maps(ui)

        assert json.loads((ui / "light-cone-map.json").read_text(encoding="utf-8")) == old_cones
        assert json.loads(
            (ui / "splash-single-offset.json").read_text(encoding="utf-8")
        ) == old_single
        assert "沿用旧表" in summary
        assert portraits.LC_MAP == old_cones


# ---- 端到端：runtime.refresh 走检查点 ---------------------------------------


class TestRuntimeCheckpoint:
    def test_service_refresh_delegates_to_checkpoint(self, tmp_path, monkeypatch):
        """HsrRuntime.refresh 把活转给 refresh.checkpoint（协议第七样）。"""
        import sys
        from pathlib import Path

        root = Path(__file__).resolve().parents[4]
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        import importlib

        runtime_mod = importlib.import_module(
            "data.plugins.astrbot_plugin_game_gacha.games.hsr.runtime"
        )
        mod = _mod()

        runtime = runtime_mod.HsrRuntime(resource_dir=tmp_path)
        runtime.data_dir = tmp_path
        monkeypatch.setattr(
            _sub("checkpoint"),
            "refresh_pools",
            lambda rd, *, reload_data, write_dir=None: "星铁无更新（wiki 卡池与名册比对一致）",
        )
        monkeypatch.setattr(
            _sub("checkpoint"),
            "check_site",
            lambda state_dir, ui_dir=None, *, icons_dir=None: "星铁站点映射无漂移",
        )
        summary = asyncio.run(runtime.refresh())
        assert "星铁无更新" in summary
        assert "无漂移" in summary
