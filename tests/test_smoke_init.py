"""冒烟：插件真的能初始化，并能抽出一批。

这条用例存在的理由是踩出来的：`main.py` 曾把 `Store` 从 `core.store` 导入，于是
`initialize()` 建的是通用句柄（三张表、没有 `choice_of`）。当时 594 条用例全部通过——
因为它们都用 `__new__` 造实例、绕开 `__init__`，而 `tools/selfcheck.py` 又直接
import `games.ark.store` 自己建表。**没有任何一条用例走过 `initialize()`。**

所以这里不测某个函数，测「真实路径」：按插件的 `__init__` 与 `initialize()` 建一遍，
再发一条 `/十连`，断言抽数被扣、仓库里有十件。另外两件事也在这条路径上守：

- 方舟的字段挂在 `plugin.games["ark"]` 上（`games/ark/runtime.py`），外壳只持有注册表；
- 注册表里塞一个只实现协议的假游戏，`initialize()` 照样装它、按 `run` 驱动它。

两条约束：
1. 数据目录换到临时目录（`StarTools.get_data_dir` 打桩），绝不碰线上 `ark.db`；
2. 出图关掉（`enable_image=False`），否则会去下载 318 人的立绘。
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path

import pytest

from astrbot.api.star import StarTools


class StubEvent:
    """指令用到的那几个方法，其余一律不碰。"""

    def __init__(self, message: str = "", sender_id: str = "10001"):
        self.sender_id = sender_id
        self.platform = "qq_official"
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


def _collect(command, event) -> str:
    async def run() -> list[str]:
        return [chunk async for chunk in command(event)]

    return "\n".join(asyncio.run(run()))


def _collect_action(game, action: str, args: list[str], event) -> str:
    """按协议走 `run(action, event, args)`，绕开指令拆词。

    冒烟用例要验的是「真实初始化路径能抽」，不是拆词；池名里可能带空格，走拆词会
    把池名切断。
    """

    async def run() -> list[str]:
        return [chunk async for chunk in game.run(action, event, args)]

    return "\n".join(asyncio.run(run()))


def _current_pools(game):
    return list(game.active_pools(int(time.time())))


def _pick_pool(game, ark_service, *, needs_choice: bool):
    """挑一个当前开着的池：`needs_choice` 为真挑自选池，为假挑可直接抽的池。

    不写死类别——快照随官方更新，池类别与在场情况每天都在变。以前写死「常驻」，
    某天常驻池全关了，用例就红，而业务一行没错。
    """
    for pool in _current_pools(game):
        if (ark_service.choice_pool(game, pool) is not None) is needs_choice:
            return pool
    return None


@pytest.fixture()
def plugin(pkg, tmp_path: Path, monkeypatch):
    """按真实路径建好的插件实例：临时数据目录、关出图。"""
    monkeypatch.setattr(
        StarTools, "get_data_dir", staticmethod(lambda name=None: tmp_path)
    )
    main_mod = pkg("main")
    instance = main_mod.GameGachaPlugin(None, {"enable_image": False, "allow_network": False})
    asyncio.run(instance.initialize())
    return instance


def test_initialize_builds_the_full_schema(plugin):
    """建库走的是方舟那一份：八张表齐全，方舟方法都在。"""
    db = plugin.games["ark"].store.db_path
    assert db.exists()
    assert hasattr(plugin.games["ark"].store, "choice_of")
    assert hasattr(plugin.games["ark"].store, "read_pull_state")

    conn = sqlite3.connect(db)
    try:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    finally:
        conn.close()
    assert {
        "meta",
        "users",
        "inventory",
        "pity",
        "pool_state",
        "pool_select",
        "limited_state",
        "pool_choice",
    } <= names


def test_ten_pull_charges_and_stores(plugin, pkg):
    """抽十次：扣十抽、仓库多十件。这条断言的就是「抽卡真的跑完了一遍」。

    池从当前活跃池里挑，不写死类别——写死「常驻」时，常驻池一关这条就红，
    而业务一行没错。
    """
    game = plugin.games["ark"]
    ark_service = pkg("games.ark.service")
    pool = _pick_pool(game, ark_service, needs_choice=False)
    if pool is None:
        pytest.skip("当前没有可直接抽的池（维护期或数据未更新）")

    event = StubEvent(f"十连 方舟 {pool.display_name}")
    game._register(event)  # 建档并发新人礼，否则 before 无行可读
    before = game.store.get_user("10001", "qq_official")["tickets"]
    text = _collect_action(game, "十连", [pool.display_name], event)
    after = game.store.get_user("10001", "qq_official")["tickets"]

    assert "10 抽" in text
    assert before - after == 10
    # 仓库按 (干员, 重复次数) 记，所以数总份数而不是键数——出重复是正常的
    assert sum(game.store.inventory_of("10001", "qq_official").values()) == 10


def test_choice_gate_is_reachable(plugin, pkg):
    """自选池要先自选：这句话本身证明 `choice_of` 这条路能走通（崩点就在这里）。

    没有自选池时跳过——这类池只在「中坚甄选 / 定向甄选」期间存在，不是每天都开。
    `choice_of` 的读写另有 `tests/test_choice.py` 覆盖，跳过不会留下空档。
    """
    game = plugin.games["ark"]
    ark_service = pkg("games.ark.service")
    pool = _pick_pool(game, ark_service, needs_choice=True)
    if pool is None:
        pytest.skip("当前没有自选池；choice_of 的路径由 test_choice.py 覆盖")

    event = StubEvent(f"十连 方舟 {pool.display_name}")
    game._register(event)
    text = _collect_action(game, "十连", [pool.display_name], event)
    assert "需要先自选" in text


class FakeGame:
    """只实现协议（六样 + `run`）的假游戏：不读数据、不建库。

    它存在的意义是证明「外壳不认识任何游戏的字段」——只要协议齐全，`initialize()`
    就该把它当游戏装载、当游戏驱动，不许追问 `store` 在哪。
    """

    game_id = "fake"
    prefix = "假游戏"
    display_name = "假游戏"

    def __init__(self):
        self.loaded_with = None
        self.pulled = 0

    async def load(self, data_dir) -> None:
        self.loaded_with = data_dir

    def help_text(self) -> str:
        return "假游戏帮助"

    async def run(self, action, event, args=None):
        """唯一业务入口：外壳只说动作与参数，动作怎么解释归游戏。"""
        if action != "十连":
            yield event.plain_result(f"假游戏不会「{action}」")
            return
        times = 10
        self.pulled += times
        yield event.plain_result(f"假游戏抽了 {times} 次")


def test_initialize_loads_any_registered_game(pkg, tmp_path: Path, monkeypatch):
    """注册表里塞一个只有协议的对象，`initialize()` 照样装它、照样能驱动。"""
    monkeypatch.setattr(
        StarTools, "get_data_dir", staticmethod(lambda name=None: tmp_path)
    )
    main_mod = pkg("main")
    plugin = main_mod.GameGachaPlugin(None, {"enable_image": False, "allow_network": False})
    fake = FakeGame()
    plugin.games["fake"] = fake

    asyncio.run(plugin.initialize())

    # 装载：外壳把数据目录给了它，也没要求它长得像方舟
    assert fake.loaded_with == tmp_path
    assert fake.shell is plugin and fake.signin_reward > 0
    # 另一个游戏照常装载，没被这个假的挤掉
    assert plugin.games["ark"].store is not None

    # 驱动：按协议 `run` 一遍
    event = StubEvent("假游戏十连")
    text = _collect(lambda ev: fake.run("十连", ev), event)
    assert "假游戏抽了 10 次" in text and fake.pulled == 10


def test_every_registered_game_implements_the_protocol(plugin):
    """两个真游戏都必须有协议全套——缺一样，外壳的通用转发就会半路崩。"""
    for game_id, game in plugin.games.items():
        assert game.game_id, f"{game_id} 没有 game_id"
        assert game.prefix, f"{game_id} 没有 prefix"
        assert game.display_name, f"{game_id} 没有 display_name"
        for name in ("load", "help_text", "run"):
            assert callable(getattr(game, name, None)), f"{game_id} 缺 {name}"
