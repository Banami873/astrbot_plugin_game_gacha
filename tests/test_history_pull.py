"""抽历史池与三档落库。

这一片的风险不在「能不能抽」，在**抽完之后写到了哪里**：沙盒一行都不许写、隔离档只许
写历史、同一存档写主档但水位不许串到现行池。所以断言都落在库上（余额、仓库、水位行），
不落在文案上——文案对了库写错，比文案错难查得多。

只看库不看文案：文案对了库写错，比文案错难查得多。两游戏的落库语义共用
`core/saves.py`，但水位与仓库各在各的库里，所以两边都得跑一遍。
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from astrbot.api.star import StarTools

UID = "10002"
PLATFORM = "qq_official"
SHADOW = f"{UID}#history"


class StubEvent:
    def __init__(self, message: str = ""):
        self.sender_id = UID
        self.platform = PLATFORM
        self.message_str = message
        self.stopped = False
        self.llm_allowed = True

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
        return f"[image]{path}"

    def stop_event(self) -> None:
        self.stopped = True

    def should_call_llm(self, flag: bool) -> None:
        self.llm_allowed = flag


class AdminEvent(StubEvent):
    """`/抽数修改` 的门槛是 `is_admin()`，其余与普通消息一样。"""

    def is_admin(self) -> bool:
        return True


@pytest.fixture(scope="module")
def make_plugin(pkg, tmp_path_factory):
    def make(history=None, multi=None, **config):
        """`history` / `multi_pull` 两块按面板上的 object 形状传，其余配置项平铺。"""
        data_dir = Path(tmp_path_factory.mktemp("history-pull"))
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
                    "history": {
                        "enabled": True,
                        # 默认全开：这一组测的是落库，不是名单制（名单制在 04 里测过）。
                        "scope_ark": "all",
                        "scope_hsr": "all",
                        **(history or {}),
                    },
                    "multi_pull": {**(multi or {})},
                    **config,
                },
            )
            asyncio.run(instance.initialize())
        finally:
            monkeypatch.undo()
        return instance

    return make


def _current_pool_name(plugin, pkg) -> str:
    """挑一个当前开着、且不需要先自选的方舟池，用池名抽。

    写死「常驻」会随快照漂：快照里某段时间只有中坚寻访，这条用例就红在一个与它要
    验证的东西（隐性沙盒退出）无关的地方。
    """
    game = plugin.games["ark"]
    service = pkg("games.ark.service")
    for pool in game.active_pools(int(time.time())):
        if service.choice_pool(game, pool) is None:
            return pool.display_name
    raise AssertionError("当前没有不需要自选的进行中卡池，这一组用例跑不了")


def _history_name(plugin, pkg, game_id="ark") -> str:
    """从索引里挑一个一定能抽的历史池全称（数据刷新也不会没有）。"""
    game = plugin.games[game_id]
    if game_id == "ark":
        history = pkg("games.ark.history")
        index = history.build(
            game.snapshot,
            game.banners,
            int(time.time()),
            pkg("core.settings").Settings.of(plugin),
        )
        assert index.entries, "随包数据里没有历史池，这一组用例跑不了"
        return index.entries[0].name

    history = pkg("games.hsr.history")
    index = history.build(
        game.pools, int(time.time()), pkg("core.settings").Settings.of(plugin)
    )
    assert index.entries, "随包数据里没有历史池，这一组用例跑不了"
    # 星铁同名多期不去重，裸名字可能命中两期——带上档期就唯一了。
    entry = index.entries[0]
    return f"{entry.name}@{entry.date}"


def _run(plugin, verb: str, args, game_id="ark") -> str:
    words = [str(word) for word in args]
    event = StubEvent(verb + " " + " ".join(words))
    game = plugin.games[game_id]

    async def collect() -> list[str]:
        return [chunk async for chunk in game.run(verb, event, words)]

    return "\n".join(asyncio.run(collect()))


def _pull(plugin, args, game_id="ark") -> str:
    return _run(plugin, "十连", args, game_id)


def _register(plugin, game_id="ark") -> None:
    """先建档：没建档时余额恒为 0，之后所有「扣了多少」的对比都会失真。"""
    game = plugin.games[game_id]
    if game_id == "ark":
        game._register(StubEvent(""))
    else:
        game.register(StubEvent(""))


def _tickets(plugin, uid=UID, game_id="ark") -> int:
    row = plugin.games[game_id].store.get_user(uid, PLATFORM)
    return int(row["tickets"]) if row else 0


def _inventory(plugin, uid=UID, game_id="ark") -> dict:
    return plugin.games[game_id].store.inventory_of(uid, PLATFORM)


def _pity(plugin, uid=UID) -> dict:
    return plugin.games["ark"].store.pity_groups_of(uid, PLATFORM)


def _hsr_pity_keys(plugin, uid=UID) -> set[str]:
    """星铁没有「列出所有水位组」的读法，这一条只给测试用：直接看表更可靠。"""
    with plugin.games["hsr"].store._session() as conn:
        rows = conn.execute(
            "SELECT group_key FROM hsr_pity WHERE uid = ? AND platform = ?",
            (uid, PLATFORM),
        ).fetchall()
    return {str(row["group_key"]) for row in rows}


def _sandbox_store(plugin, game_id="ark"):
    """取某人当前的沙盒临时档（没进沙盒时是 None）。"""
    return (getattr(plugin, "_sandbox_archives", None) or {}).get(
        (UID, PLATFORM, game_id)
    )



class TestSandboxMode:
    """显式 / 隐性是两种状态，不能混成一个布尔值。"""

    def test_toggle_is_explicit_enter_can_be_implicit(self, make_plugin, pkg):
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        key = (UID, PLATFORM)
        sandbox.drop(plugin, key)
        assert not sandbox.active(plugin, key) and not sandbox.is_explicit(plugin, key)

        sandbox.toggle(plugin, key)
        assert sandbox.active(plugin, key) and sandbox.is_explicit(plugin, key)
        sandbox.drop(plugin, key)

        sandbox.enter(plugin, key, explicit=False)
        assert sandbox.active(plugin, key) and not sandbox.is_explicit(plugin, key)
        sandbox.enter(plugin, key, explicit=True)  # 显式指令升级隐性状态
        assert sandbox.is_explicit(plugin, key)

        sandbox.drop(plugin, key)
        assert not sandbox.active(plugin, key) and not sandbox.is_explicit(plugin, key)


class TestSandbox:
    def test_nothing_is_written(self, make_plugin, pkg):
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin)
        name = _history_name(plugin, pkg)

        sandbox.toggle(plugin, (UID, PLATFORM))
        before = _tickets(plugin)
        text = _pull(plugin, ["历史", name])

        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert _tickets(plugin) == before, "沙盒不扣主档抽数"
        assert _inventory(plugin) == {}, "沙盒不写主档仓库"
        assert _pity(plugin) == {}, "沙盒不留主档水位"
        # 结果、水位写进临时档，跨指令可查。
        archive = _sandbox_store(plugin)
        assert archive is not None and archive.inventory_of(UID, PLATFORM), "临时档要有货"
        assert archive.pity_groups_of(UID, PLATFORM), "临时档要有水位"
        sandbox.toggle(plugin, (UID, PLATFORM))  # 退出，别影响同模块后面的用例

    def test_water_accumulates_across_pulls(self, make_plugin, pkg):
        """在沙盒里连抽两次，水位与仓库在临时档跨指令累加，而不是每条指令重置。"""
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin)
        name = _history_name(plugin, pkg)
        sandbox.toggle(plugin, (UID, PLATFORM))

        _pull(plugin, ["历史", name])
        first_store = _sandbox_store(plugin)
        first_count = sum(first_store.inventory_of(UID, PLATFORM).values())
        assert first_store.pity_groups_of(UID, PLATFORM), "第一次抽后临时档要有水位"
        _pull(plugin, ["历史", name])
        second_store = _sandbox_store(plugin)
        assert second_store is first_store, "同一段沙盒里应复用同一份临时档"
        second_count = sum(second_store.inventory_of(UID, PLATFORM).values())
        assert second_count == first_count + 10, (first_count, second_count)
        sandbox.toggle(plugin, (UID, PLATFORM))

    def test_exit_burns_the_archive(self, make_plugin, pkg):
        """退出沙盒时临时档句柄与文件都没了，再进是全新一份。"""
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin)
        name = _history_name(plugin, pkg)
        sandbox.toggle(plugin, (UID, PLATFORM))
        _pull(plugin, ["历史", name])
        assert _sandbox_store(plugin) is not None

        sandbox.toggle(plugin, (UID, PLATFORM))
        assert _sandbox_store(plugin) is None, "退出后不再持有临时档"
        sandbox.toggle(plugin, (UID, PLATFORM))
        fresh = _sandbox_store(plugin)
        assert fresh is None or fresh.inventory_of(UID, PLATFORM) == {}, "再进是空档"
        sandbox.toggle(plugin, (UID, PLATFORM))

    def test_default_save_mode_opens_sandbox_automatically(self, make_plugin, pkg):
        """默认档位（落库方式 = 沙盒）：抽历史池自动进沙盒，不必先发指令。

        回归用户报的 bug：配置是沙盒，抽历史池却写进了主存档。
        """
        plugin = make_plugin()  # 不传落库方式，走默认「沙盒」；也不开指令沙盒
        sandbox = pkg("core.sandbox")
        _register(plugin)
        name = _history_name(plugin, pkg)

        before = _tickets(plugin)
        text = _pull(plugin, ["历史", name])

        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert sandbox.active(plugin, (UID, PLATFORM)), "配置沙盒档位应自动进入沙盒状态"
        assert not sandbox.is_explicit(plugin, (UID, PLATFORM)), "配置自动开的是隐性沙盒"
        assert _tickets(plugin) == before, "沙盒档位不该扣主档抽数"
        assert _inventory(plugin) == {}, "沙盒档位不该写主档仓库"
        assert _sandbox_store(plugin) is not None, "结果写进临时档"
        sandbox.drop(plugin, (UID, PLATFORM))

    def test_explicit_sandbox_covers_current_pool(self, make_plugin, pkg):
        """显式 /沙盒 抽当期池：不扣主档、写临时档、带沙盒抬头，抽完仍在沙盒里。"""
        plugin = make_plugin()
        game = plugin.games["ark"]
        choice = pkg("games.ark.pools").choose_pool(
            game.snapshot, int(time.time()), ["常驻"]
        )
        if choice.pool is None:
            pytest.skip("常驻池不可用")

        sandbox = pkg("core.sandbox")
        _register(plugin)
        sandbox.toggle(plugin, (UID, PLATFORM))
        before = _tickets(plugin)
        text = _pull(plugin, ["常驻"])

        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert sandbox.active(plugin, (UID, PLATFORM)), "显式沙盒抽完仍留在沙盒里"
        assert sandbox.is_explicit(plugin, (UID, PLATFORM))
        assert _tickets(plugin) == before, "显式沙盒不扣主档抽数"
        assert _inventory(plugin) == {}, "不写主档仓库"
        archive = _sandbox_store(plugin)
        assert archive is not None and archive.inventory_of(UID, PLATFORM), "结果写进临时档"
        sandbox.toggle(plugin, (UID, PLATFORM))

    def test_implicit_sandbox_exits_on_current_pool(self, make_plugin, pkg):
        """配置自动开的隐性沙盒抽当期池即退出，照常扣主档抽数、照常落库。"""
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin)
        name = _history_name(plugin, pkg)

        _pull(plugin, ["历史", name])  # 落库方式 = 沙盒 → 隐性进入
        assert sandbox.active(plugin, (UID, PLATFORM))
        assert not sandbox.is_explicit(plugin, (UID, PLATFORM))
        before = _tickets(plugin)

        text = _pull(plugin, [_current_pool_name(plugin, pkg)])
        assert not sandbox.active(plugin, (UID, PLATFORM)), "抽当期池应自动退出沙盒"
        assert _sandbox_store(plugin) is None, "临时档已焚"
        assert _tickets(plugin) == before - 10, "当期池照常扣 10 抽"
        assert _inventory(plugin), "当期池照常写主档仓库"
        assert "（抽当期卡池，沙盒已自动退出，本次照常计费）" in text
        assert "【沙盒·临时档，退出即焚】" not in text


class TestIsolated:
    def test_shadow_gets_the_result(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "isolated", "tickets": "separate"})
        _register(plugin)
        name = _history_name(plugin, pkg)
        main_before = _tickets(plugin)

        text = _pull(plugin, ["历史", name])

        shadow = f"{UID}#history"
        assert _inventory(plugin) == {}, "隔离档不该写主档仓库"
        assert _inventory(plugin, shadow), "历史档应该有货"
        assert _tickets(plugin) == main_before, "独立抽数时主档余额不动"
        assert _tickets(plugin, shadow) < 30, "历史档的账应该被扣"
        assert "失败" not in text

    def test_shared_tickets_pay_from_main(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "isolated", "tickets": "shared"})
        _register(plugin)
        name = _history_name(plugin, pkg)
        main_before = _tickets(plugin)

        _pull(plugin, ["历史", name])

        assert _inventory(plugin) == {}
        assert _inventory(plugin, f"{UID}#history"), "结果仍进历史档"
        assert _tickets(plugin) == main_before - 10, "共用抽数时扣主档"


class TestSameSave:
    def test_water_does_not_leak_into_current_pools(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "shared"})
        name = _history_name(plugin, pkg)

        _pull(plugin, ["历史", name])

        assert _inventory(plugin), "同一存档要写主档"
        groups = _pity(plugin)
        assert groups, "历史池要有自己的水位行"
        assert all(key.startswith("history:") for key in groups), groups


class TestFreeToggles:
    def test_global_free_covers_everything(self, make_plugin, pkg):
        # 这条测「免抽但仍入库」：档位必须非沙盒，否则结果本来就不写。
        plugin = make_plugin(global_free=True, history={"save": "shared"})
        _register(plugin)
        name = _history_name(plugin, pkg)
        before = _tickets(plugin)

        _pull(plugin, ["历史", name])

        assert _tickets(plugin) == before
        assert _inventory(plugin), "免费只是不扣抽，结果照样入库"

    def test_history_free_only_covers_history(self, make_plugin, pkg):
        plugin = make_plugin(history={"free": True})
        _register(plugin)
        game = plugin.games["ark"]
        choice = pkg("games.ark.pools").choose_pool(
            game.snapshot, int(time.time()), []
        )
        name = _history_name(plugin, pkg)

        before = _tickets(plugin)
        _pull(plugin, ["历史", name])
        assert _tickets(plugin) == before

        if choice.pool is None:
            pytest.skip("现在没有进行中的限定/联动池，现行池的对照跑不了")
        before = _tickets(plugin)
        _pull(plugin, [])
        assert _tickets(plugin) < before, "现行池不该被历史免费放过"


class TestScope:
    def test_disabled_says_one_line(self, pkg, tmp_path):
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(
            StarTools, "get_data_dir", staticmethod(lambda name=None: tmp_path)
        )
        try:
            plugin = pkg("main").GameGachaPlugin(None, {"enable_image": False, "allow_network": False})
            asyncio.run(plugin.initialize())
        finally:
            monkeypatch.undo()
        text = _pull(plugin, ["历史", "随便什么池"])
        assert text == "管理员还没开放历史卡池。"

    def test_not_listed_names_the_reason(self, make_plugin, pkg):
        plugin = make_plugin(history={"scope_ark": "list", "pools_ark": []})
        text = _pull(plugin, ["历史", "劫尽古今"])
        assert "不在开放名单里" in text or "历史池里没有" in text


class TestHsr:
    """星铁侧同一套语义，但水位是另一张表、另一套桶键。"""

    def test_sandbox_writes_to_archive(self, make_plugin, pkg):
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin, "hsr")
        name = _history_name(plugin, pkg, "hsr")

        sandbox.toggle(plugin, (UID, PLATFORM))
        before = _tickets(plugin, game_id="hsr")
        text = _pull(plugin, ["历史", name], "hsr")

        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert _tickets(plugin, game_id="hsr") == before, "不扣主档抽数"
        assert _inventory(plugin, game_id="hsr") == {}, "不写主档仓库"
        assert _hsr_pity_keys(plugin) == set(), "不留主档水位"
        archive = _sandbox_store(plugin, "hsr")
        assert archive is not None and archive.inventory_of(UID, PLATFORM), "临时档要有货"
        sandbox.toggle(plugin, (UID, PLATFORM))

    def test_default_save_mode_opens_sandbox_automatically(self, make_plugin, pkg):
        """默认档位（落库方式 = 沙盒）：星铁历史池也自动进沙盒、写临时档。"""
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin, "hsr")
        name = _history_name(plugin, pkg, "hsr")

        before = _tickets(plugin, game_id="hsr")
        text = _pull(plugin, ["历史", name], "hsr")

        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert sandbox.active(plugin, (UID, PLATFORM)), "配置沙盒档位应自动进入沙盒"
        assert not sandbox.is_explicit(plugin, (UID, PLATFORM)), "配置自动开的是隐性沙盒"
        assert _tickets(plugin, game_id="hsr") == before
        assert _inventory(plugin, game_id="hsr") == {}
        assert _sandbox_store(plugin, "hsr") is not None
        sandbox.drop(plugin, (UID, PLATFORM))

    def test_explicit_sandbox_covers_current_pool(self, make_plugin, pkg):
        """星铁显式沙盒抽当期池也不扣主档、写临时档。"""
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin, "hsr")
        sandbox.toggle(plugin, (UID, PLATFORM))
        before = _tickets(plugin, game_id="hsr")

        text = _pull(plugin, [], "hsr")

        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert sandbox.active(plugin, (UID, PLATFORM))
        assert _tickets(plugin, game_id="hsr") == before
        assert _inventory(plugin, game_id="hsr") == {}
        archive = _sandbox_store(plugin, "hsr")
        assert archive is not None and archive.inventory_of(UID, PLATFORM)
        sandbox.toggle(plugin, (UID, PLATFORM))

    def test_implicit_sandbox_exits_on_current_pool(self, make_plugin, pkg):
        """星铁隐性沙盒抽当期池即退出，照常扣主档抽数。"""
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin, "hsr")
        name = _history_name(plugin, pkg, "hsr")

        _pull(plugin, ["历史", name], "hsr")
        assert sandbox.active(plugin, (UID, PLATFORM))
        assert not sandbox.is_explicit(plugin, (UID, PLATFORM))
        before = _tickets(plugin, game_id="hsr")

        text = _pull(plugin, [], "hsr")
        assert not sandbox.active(plugin, (UID, PLATFORM))
        assert _sandbox_store(plugin, "hsr") is None
        assert _tickets(plugin, game_id="hsr") == before - 10
        assert "（抽当期卡池，沙盒已自动退出，本次照常计费）" in text

    def test_isolated_shadow(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "isolated", "tickets": "separate"})
        _register(plugin, "hsr")
        name = _history_name(plugin, pkg, "hsr")
        main_before = _tickets(plugin, game_id="hsr")

        _pull(plugin, ["历史", name], "hsr")

        assert _inventory(plugin, game_id="hsr") == {}
        assert _inventory(plugin, SHADOW, "hsr"), "历史档应该有货"
        assert _tickets(plugin, game_id="hsr") == main_before
        assert _tickets(plugin, SHADOW, "hsr") < 30

    def test_water_key_is_per_pool(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "shared"})
        _register(plugin, "hsr")
        name = _history_name(plugin, pkg, "hsr")
        pool_name, _, date = name.partition("@")
        index = pkg("games.hsr.history").build(
            plugin.games["hsr"].pools,
            int(time.time()),
            pkg("core.settings").Settings.of(plugin),
        )
        entry = pkg("games.hsr.history").resolve(index, pool_name, date).entry
        assert entry is not None

        _pull(plugin, ["历史", name], "hsr")

        assert _inventory(plugin, game_id="hsr"), "同一存档要写主档"
        assert _hsr_pity_keys(plugin) == {f"history:{entry.pool_id}"}


class TestShadowSignin:
    def test_both_accounts_get_the_reward(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "isolated", "tickets": "separate"})
        _register(plugin)
        name = _history_name(plugin, pkg)
        _pull(plugin, ["历史", name])  # 先让历史档存在
        main_before = _tickets(plugin)
        shadow_before = _tickets(plugin, SHADOW)

        text = _run(plugin, "签到", [])

        assert _tickets(plugin) == main_before + 10
        assert _tickets(plugin, SHADOW) == shadow_before + 10
        assert "历史档签到" in text

    def test_absent_shadow_is_not_created(self, make_plugin):
        plugin = make_plugin(history={"save": "isolated", "tickets": "separate"})
        _register(plugin)

        _run(plugin, "签到", [])

        assert _tickets(plugin, SHADOW) == 0, "签到不该凭空建历史档"

    def test_shared_tickets_do_not_sign_shadow(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "isolated", "tickets": "shared"})
        _register(plugin)
        _pull(plugin, ["历史", _history_name(plugin, pkg)])
        shadow_before = _tickets(plugin, SHADOW)

        _run(plugin, "签到", [])

        assert _tickets(plugin, SHADOW) == shadow_before


class TestAdjustScope:
    def test_history_word_targets_shadow(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "isolated", "tickets": "separate"})
        _register(plugin)
        _pull(plugin, ["历史", _history_name(plugin, pkg)])
        main_before = _tickets(plugin)
        shadow_before = _tickets(plugin, SHADOW)

        event = AdminEvent("抽数修改 100 历史")
        game = plugin.games["ark"]

        async def collect():
            return [chunk async for chunk in game.run("抽数修改", event, ["100", "历史"])]

        text = "\n".join(asyncio.run(collect()))

        assert _tickets(plugin) == main_before, "带「历史」时主档不该动"
        assert _tickets(plugin, SHADOW) == shadow_before + 100
        assert "历史档" in text


class TestWarehouseView:
    """`/仓库` 读当前落库档位对应的账，不另开切换入口。"""

    def test_sandbox_pull_is_visible_and_exit_returns_to_main(self, make_plugin, pkg):
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin)
        name = _history_name(plugin, pkg)
        main_before = _inventory(plugin)

        sandbox.toggle(plugin, (UID, PLATFORM))
        _pull(plugin, ["历史", name])
        # 回 0 看全部：默认 6★ 档可能一粒没有，看不出本局所得。
        text = _run(plugin, "仓库", ["0"])

        archive = _sandbox_store(plugin)
        assert archive is not None
        archive_inv = archive.inventory_of(UID, PLATFORM)
        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert f"共 {len(archive_inv)} 名" in text, text
        roster = plugin.games["ark"].roster
        for cid in list(archive_inv)[:3]:
            assert roster.name_of(cid) in text, f"沙盒抽到的 {cid} 没出现在仓库文案里"
        assert _inventory(plugin) == main_before, "看沙盒仓库不该碰主档"

        sandbox.toggle(plugin, (UID, PLATFORM))
        assert "【沙盒·临时档" not in _run(plugin, "仓库", [])

    def test_sandbox_without_pull_is_empty(self, make_plugin, pkg):
        """沙盒从空库起步：主档有货也不搬进来，仓库只列本局所得。"""
        plugin = make_plugin()
        with plugin.games["ark"].store._session() as conn:
            conn.execute(
                "INSERT INTO inventory (uid, platform, char_id, count, first_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (UID, PLATFORM, "seed-char", 1, "2026-11-27T00:00:00+08:00"),
            )
        sandbox = pkg("core.sandbox")
        sandbox.toggle(plugin, (UID, PLATFORM))

        text = _run(plugin, "仓库", ["0"])

        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        assert "还没有获得任何干员" in text, text
        assert "seed-char" not in text, "主档货不该搬进沙盒"
        assert _sandbox_store(plugin) is not None
        assert _inventory(plugin) == {"seed-char": 1}, "看沙盒仓库不该碰主档"
        sandbox.toggle(plugin, (UID, PLATFORM))

    def test_hsr_sandbox_warehouse_only_lists_archive(self, make_plugin, pkg):
        """星铁同口径：沙盒仓库只列本局所得，不混入主档。"""
        plugin = make_plugin()
        sandbox = pkg("core.sandbox")
        _register(plugin, "hsr")
        name = _history_name(plugin, pkg, "hsr")

        sandbox.toggle(plugin, (UID, PLATFORM))
        _pull(plugin, ["历史", name], "hsr")
        text = _run(plugin, "仓库", ["0"], "hsr")

        archive = _sandbox_store(plugin, "hsr")
        assert archive is not None
        archive_inv = archive.inventory_of(UID, PLATFORM)
        assert archive_inv, "沙盒临时档要有货"
        assert text.splitlines()[0] == "【沙盒·临时档，退出即焚】"
        roster = plugin.games["hsr"].roster
        for cid in list(archive_inv)[:2]:
            assert roster.name_of(cid) in text, f"沙盒抽到的 {cid} 没出现在仓库文案里"
        assert _inventory(plugin, game_id="hsr") == {}, "主档仓库不变"
        sandbox.toggle(plugin, (UID, PLATFORM))

    def test_isolated_shadow_is_visible_in_both_games(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "isolated"})
        for game_id in ("ark", "hsr"):
            _register(plugin, game_id)
            _pull(plugin, ["历史", _history_name(plugin, pkg, game_id)], game_id)

            assert _inventory(plugin, game_id=game_id) == {}, game_id
            assert _inventory(plugin, uid=SHADOW, game_id=game_id), game_id
            text = _run(plugin, "仓库", [], game_id)
            assert text.splitlines()[0] == "【历史档·只记历史池的结果】", game_id

    def test_isolated_warehouse_follows_last_pull(self, make_plugin, pkg):
        """隔离档只在最近抽历史池时读历史档；抽当期池回主档（issue 16）。"""
        plugin = make_plugin(history={"save": "isolated"})
        sandbox = pkg("core.sandbox")
        _register(plugin)
        name = _history_name(plugin, pkg)

        # 没抽过：主档视图，没有来源页眉。
        assert "【历史档" not in _run(plugin, "仓库", ["0"])

        _pull(plugin, ["历史", name])
        text = _run(plugin, "仓库", ["0"])
        assert text.splitlines()[0] == "【历史档·只记历史池的结果】", text
        assert _inventory(plugin) == {}, "历史池结果不进主档"
        assert _inventory(plugin, uid=SHADOW), "历史池结果进历史档"

        choice = pkg("games.ark.pools").choose_pool(
            plugin.games["ark"].snapshot, int(time.time()), ["常驻"]
        )
        if choice.pool is None:
            pytest.skip("常驻池不可用")
        _pull(plugin, ["常驻"])
        text = _run(plugin, "仓库", ["0"])
        assert "【历史档" not in text, text
        assert _inventory(plugin), "当期池结果进主档"

        sandbox.drop(plugin, (UID, PLATFORM))

    def test_hsr_isolated_warehouse_follows_last_pull(self, make_plugin, pkg):
        """星铁同口径：抽历史池看历史档、抽当期池回主档。"""
        plugin = make_plugin(history={"save": "isolated"})
        sandbox = pkg("core.sandbox")
        _register(plugin, "hsr")
        name = _history_name(plugin, pkg, "hsr")

        assert "【历史档" not in _run(plugin, "仓库", ["0"], "hsr")

        _pull(plugin, ["历史", name], "hsr")
        text = _run(plugin, "仓库", ["0"], "hsr")
        assert text.splitlines()[0] == "【历史档·只记历史池的结果】", text
        assert _inventory(plugin, game_id="hsr") == {}
        assert _inventory(plugin, uid=SHADOW, game_id="hsr")

        _pull(plugin, ["常驻"], "hsr")
        text = _run(plugin, "仓库", ["0"], "hsr")
        assert "【历史档" not in text, text
        assert _inventory(plugin, game_id="hsr"), "当期池结果进主档"

        sandbox.drop(plugin, (UID, PLATFORM))

    def test_history_view_is_per_game_and_sandbox_does_not_touch(self, make_plugin, pkg):
        """沙盒抽卡不改历史视图；方舟抽当期池也不把星铁的历史视图清掉。"""
        plugin = make_plugin(history={"save": "isolated"})
        sandbox = pkg("core.sandbox")
        _register(plugin)
        _register(plugin, "hsr")
        hsr_name = _history_name(plugin, pkg, "hsr")

        _pull(plugin, ["历史", hsr_name], "hsr")
        assert "【历史档" in _run(plugin, "仓库", ["0"], "hsr")

        sandbox.toggle(plugin, (UID, PLATFORM))
        _pull(plugin, ["历史", _history_name(plugin, pkg)])
        sandbox.toggle(plugin, (UID, PLATFORM))
        assert "【历史档" not in _run(plugin, "仓库", ["0"]), "沙盒抽卡不该留下历史视图"

        choice = pkg("games.ark.pools").choose_pool(
            plugin.games["ark"].snapshot, int(time.time()), ["常驻"]
        )
        if choice.pool is None:
            pytest.skip("常驻池不可用")
        _pull(plugin, ["常驻"])
        assert "【历史档" in _run(plugin, "仓库", ["0"], "hsr"), "两游戏的历史视图不该串"

        sandbox.drop(plugin, (UID, PLATFORM))

    def test_shared_save_uses_main_and_no_scope_word(self, make_plugin, pkg):
        plugin = make_plugin(history={"save": "shared"})
        _register(plugin)
        _pull(plugin, ["历史", _history_name(plugin, pkg)])

        assert _inventory(plugin)
        text = _run(plugin, "仓库", [])
        assert "【沙盒·临时档" not in text and "【历史档" not in text
        assert "没有这一档" in _run(plugin, "仓库", ["主档"])

