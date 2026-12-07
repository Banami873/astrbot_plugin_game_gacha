"""预热与两棵素材树：下到哪里、什么时候下、出图时谁让路。

钉四件事：

1. 十连要用的图进 `assets/`，只在单抽大图里用的进 `cache/`；
2. 出图期间预热停下，出图结束再继续；
3. 出图有总时限，到点不再等下载；
4. 预热名单按「当期在前、历史在后」，历史池关着就只下当期。

第 4 条用一份手写的小名册与一个假池，不依赖仓库里的快照日期——快照会过期，
用例不该跟着它红。
"""

from __future__ import annotations

import threading
import time

import pytest

from test_render_fallback import _Character, _png_bytes, _Response


def _png(size=(800, 800)) -> bytes:
    """一张能解出来的图，尺寸按需。"""
    return _png_bytes(size)


class TestTwoTrees:
    """十连卡上的图留 assets，单抽大图放 cache。"""

    def test_half_and_art_land_in_different_trees(
        self, portraits_mod, net_mod, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(portraits_mod, "MIN_INTERVAL", 0.0)
        monkeypatch.setattr(
            net_mod.urllib.request, "urlopen", lambda *a, **k: _Response(_png())
        )
        store = portraits_mod.PortraitStore(
            tmp_path / "assets", cache_root=tmp_path / "cache", allow_network=True
        )
        store.half(_Character())
        store.art(_Character())
        assert (tmp_path / "assets" / portraits_mod.KIND_HALF / "char_103_angel.png").is_file()
        assert (tmp_path / "cache" / portraits_mod.KIND_ART / "char_103_angel.png").is_file()

    def test_preload_leaves_single_pull_art_alone(
        self, portraits_mod, net_mod, tmp_path, monkeypatch
    ):
        """预热只下 ten 连要用的那套；单抽大图没人要就不下。"""
        calls: list[str] = []

        def fake_urlopen(request, *args, **kwargs):
            calls.append(request.full_url)
            return _Response(_png((180, 360)))

        monkeypatch.setattr(portraits_mod, "MIN_INTERVAL", 0.0)
        monkeypatch.setattr(net_mod.urllib.request, "urlopen", fake_urlopen)
        store = portraits_mod.PortraitStore(
            tmp_path / "assets", cache_root=tmp_path / "cache", allow_network=True
        )
        counts = store.ensure_many(
            [_Character()], kinds=(portraits_mod.KIND_HALF,)
        )
        assert counts == {portraits_mod.KIND_HALF: 1}
        assert all("char_portrait" in url for url in calls), calls
        assert not (tmp_path / "cache" / portraits_mod.KIND_ART).exists()


class TestRenderGate:
    """出图期间预热让路，出图有总时限。"""

    def test_preload_sees_a_running_render(self, pkg):
        assets = pkg("core.assets")
        with assets.render_scope(seconds=5):
            assert assets.rendering() is True
            assert assets.wait_until_idle(timeout=0.05) is False
        assert assets.rendering() is False
        assert assets.wait_until_idle(timeout=0.05) is True

    def test_preload_unblocks_when_render_finishes(self, pkg):
        """另一个线程等让路：出图一结束就该放行，不是等满超时。"""
        assets = pkg("core.assets")
        released: list[float] = []

        def worker():
            started = time.monotonic()
            assert assets.wait_until_idle(timeout=2.0) is True
            released.append(time.monotonic() - started)

        with assets.render_scope(seconds=5):
            thread = threading.Thread(target=worker)
            thread.start()
            time.sleep(0.1)
        thread.join(2.0)
        assert released and released[0] < 1.0

    def test_budget_expires_downloads(self, pkg, portraits_mod, net_mod, tmp_path, monkeypatch):
        """总时限到了就认麻烦，不把消息卡在网络上。"""
        calls: list[str] = []

        def fake_urlopen(request, *args, **kwargs):
            calls.append(request.full_url)
            return _Response(_png())

        monkeypatch.setattr(portraits_mod, "MIN_INTERVAL", 0.0)
        monkeypatch.setattr(net_mod.urllib.request, "urlopen", fake_urlopen)
        store = portraits_mod.PortraitStore(
            tmp_path / "assets", cache_root=tmp_path / "cache", allow_network=True
        )
        with pkg("core.assets").render_scope(seconds=0):
            assert store.half(_Character()) is None
        assert calls == [], "时限已到还在发请求"

    def test_deadline_does_not_leak_between_threads(self, pkg, portraits_mod, tmp_path):
        """时限挂在出图那个线程上：预热线程照常下载，不会被抽卡的时限掐掉。"""
        assets = pkg("core.assets")
        seen: list[bool] = []
        with assets.render_scope(seconds=0):
            thread = threading.Thread(target=lambda: seen.append(assets.expired()))
            thread.start()
            thread.join(2.0)
        assert seen == [False]
        assert assets.expired() is False


class TestArkTargets:
    """方舟的预热名单。"""

    def _runtime(self, pkg, characters, pools):
        runtime = pkg("games.ark.runtime").ArkRuntime(None)
        runtime.roster = pkg("games.ark.roster").Roster(characters=tuple(characters))
        runtime.active_pools = lambda now: tuple(pools)
        return runtime

    def test_current_pools_only_when_history_closed(self, pkg):
        character = pkg("games.ark.roster").Character
        pools = pkg("games.ark.pools")
        pool = pools.Pool(
            pool_id="NORM_TEST",
            rule_type="NORMAL",
            open_time=0,
            end_time=4102444800,
            category="常驻",
            name="测试池",
        )
        runtime = self._runtime(
            pkg,
            [
                character(char_id="6A", name="甲", rarity=6, channels=frozenset({"standard"})),
                character(char_id="3C", name="丙", rarity=3, channels=frozenset({"standard"})),
                character(char_id="6B", name="乙", rarity=6, channels=frozenset({"limited"})),
            ],
            [pool],
        )
        assert runtime.preload_targets(now=0) == ("6A", "3C")

    def test_history_pools_come_after_current(self, pkg, monkeypatch):
        character = pkg("games.ark.roster").Character
        pools = pkg("games.ark.pools")
        history_mod = pkg("games.ark.history")
        current = pools.Pool(
            pool_id="NORM_TEST",
            rule_type="NORMAL",
            open_time=0,
            end_time=4102444800,
            category="常驻",
            name="当期池",
            char_ids=("6A",),
        )
        old = pools.Pool(
            pool_id="LIMITED_OLD",
            rule_type="LIMITED",
            open_time=1_600_000_000,
            end_time=1_601_000_000,
            category="限定",
            name="往期限定",
        )
        entry = history_mod.HistoryPool(
            pool=old, name="往期限定", date="2020-09-01", category="限定"
        )
        monkeypatch.setattr(
            history_mod, "build", lambda *a, **k: history_mod.Index(entries=(entry,))
        )
        shell = type("Shell", (), {"config": {"history": {"enabled": True, "scope_ark": "all"}}})()
        runtime = self._runtime(
            pkg,
            [
                character(char_id="6A", name="甲", rarity=6, channels=frozenset({"standard"})),
                character(char_id="6B", name="乙", rarity=6, channels=frozenset({"standard"})),
            ],
            [current],
        )
        runtime.shell = shell
        assert runtime.preload_targets(now=1_700_000_000) == ("6A", "6B")

    def test_targets_are_unique_and_empty_without_data(self, pkg):
        pools = pkg("games.ark.pools")
        pool = pools.Pool(
            pool_id="NORM_TEST",
            rule_type="NORMAL",
            open_time=0,
            end_time=4102444800,
            category="常驻",
            name="测试池",
        )
        character = pkg("games.ark.roster").Character
        runtime = self._runtime(
            pkg,
            [character(char_id="6A", name="甲", rarity=6, channels=frozenset({"standard"}))],
            [pool, pool],
        )
        assert runtime.preload_targets(now=0) == ("6A",)
        assert pkg("games.ark.runtime").ArkRuntime(None).preload_targets(now=0) == ()


class TestHsrTargets:
    """星铁的预热名单：角色与光锥分开，UP 在前。"""

    def _runtime(self, pkg, *, pools, rules):
        roster = pkg("games.hsr.roster")
        runtime = pkg("games.hsr.runtime").HsrRuntime()
        runtime.roster = roster.Roster(
            characters=(
                roster.Character(item_id="1001", name="甲", rarity=5),
                roster.Character(item_id="1002", name="乙", rarity=5),
                roster.Character(item_id="1101", name="丙", rarity=4),
            ),
            light_cones=(
                roster.LightCone(item_id="2001", name="光锥甲", rarity=5),
                roster.LightCone(item_id="2101", name="光锥乙", rarity=3),
            ),
        )
        runtime.rules = rules
        runtime.active_pools = lambda now: tuple(pools)
        return runtime

    def test_split_into_characters_and_cones(self, pkg):
        pools = pkg("games.hsr.pools")
        roster = pkg("games.hsr.roster")
        rules = pkg("games.hsr.engine").Rules(
            standard5=("1001",), standard_cone5=("2001",)
        )
        pool = pools.Pool(
            pool_id="char-001-1",
            open_time=0,
            end_time=4102444800,
            kind=pools.KIND_CHARACTER,
            name="测试跃迁",
            up5=(roster.Character(item_id="1002", name="乙", rarity=5),),
            up4=(),
        )
        runtime = self._runtime(pkg, pools=[pool], rules=rules)
        characters, cones = runtime.preload_targets(now=0)
        assert characters == ("1002", "1001", "1101")
        assert cones == ("2101",)
        assert not set(characters) & set(cones)

    def test_current_only_when_history_closed(self, pkg):
        """历史池关着，只下当期池可能出的东西，名册里没人抽得到的先不下。"""
        pools = pkg("games.hsr.pools")
        roster = pkg("games.hsr.roster")
        rules = pkg("games.hsr.engine").Rules(
            standard5=("1001",), standard_cone5=("2001",)
        )
        pool = pools.Pool(
            pool_id="char-001-1",
            open_time=0,
            end_time=4102444800,
            kind=pools.KIND_CHARACTER,
            name="测试跃迁",
            up5=(roster.Character(item_id="1002", name="乙", rarity=5),),
            up4=(),
        )
        runtime = self._runtime(pkg, pools=[pool], rules=rules)
        characters, cones = runtime.preload_targets(now=0)
        assert "1002" in characters
        assert "2001" not in cones

    def test_empty_without_data(self, pkg):
        runtime = pkg("games.hsr.runtime").HsrRuntime()
        assert runtime.preload_targets(now=0) == ((), ())
