"""首次反问：问一句、记住、补跑；到点提醒；别吞别人的裸消息。

这一组用例守的是**跨两条通道的一次往返**：反问从指令体里发出，回答却从裸消息通道回来。
所以每条用例都跑真实的 `asyncio` 事件循环（提醒是 `asyncio.create_task` 挂的），而不是
把协程 `asyncio.run` 一遍就算数。

三条容易出错的边界，各有一条用例钉着：

1. 数字**不是**回答——方舟的自选会话也用裸消息收「1/2/3」，两套状态抢同一条消息会互吞；
2. 只有「整条消息就是一个游戏词」才算回答，`星铁 光锥` 这种是命令不是回答；
3. 到点之后那句「星铁」按普通消息处理，不写默认，也不再回一句「超时」——提醒已经发过了。
"""

from __future__ import annotations

import asyncio
import dataclasses
import time

import pytest


class FakeGame:
    """只认动作名、把调用记下来的运行时。"""

    def __init__(self, game_id: str, prefix: str, name: str):
        self.game_id = game_id
        self.prefix = prefix
        self.display_name = name
        self.calls: list[tuple[str, list[str]]] = []

    async def run(self, action, event, args=None):
        self.calls.append((action, list(args or [])))
        yield event.plain_result(f"{self.prefix}抽了{action}")

    def action_table(self):
        return {"十连": None, "单抽": None, "签到": None}

    def help_text(self) -> str:
        return f"{self.display_name}的规则"


class Event:
    def __init__(self, message: str, umo: str = "qq:GroupMessage:9001"):
        self.message_str = message
        self.unified_msg_origin = umo
        self.stopped = False

    def get_sender_id(self) -> str:
        return "10001"

    def get_platform_name(self) -> str:
        return "qq"

    def plain_result(self, text: str) -> str:
        return text

    def stop_event(self) -> None:
        self.stopped = True


class FakeContext:
    """记下主动发出的每条消息。`fail=True` 时抛异常（平台不支持主动消息）。"""

    def __init__(self, fail: bool = False):
        self.sent: list[tuple[str, str]] = []
        self.fail = fail

    async def send_message(self, umo, chain) -> bool:
        if self.fail:
            raise RuntimeError("该平台不支持主动消息")
        self.sent.append((umo, chain.chain[0].text))
        return True


class Shell:
    def __init__(self, defaults_mod, tmp_path, games, context=None):
        self.games = {game.game_id: game for game in games}
        self.defaults = defaults_mod.Defaults(
            tmp_path / "default_game.json", labels=self._game_labels
        )
        self.context = context if context is not None else FakeContext()
        self.config: dict = {}
        self._pending: dict = {}

    def _game_labels(self) -> dict[str, str]:
        return {gid: game.prefix for gid, game in self.games.items()}

    @staticmethod
    def _identity(event) -> tuple[str, str]:
        return event.get_sender_id(), event.get_platform_name() or "unknown"


async def drain(gen) -> list[str]:
    return [chunk async for chunk in gen]


async def wait_until(predicate, timeout: float = 2.0) -> bool:
    """等某个条件成立（提醒任务在后台跑，没法 await 它本身）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return False


@pytest.fixture()
def cli(pkg):
    return pkg("cli")


@pytest.fixture()
def ark():
    return FakeGame("ark", "方舟", "明日方舟")


@pytest.fixture()
def hsr():
    return FakeGame("hsr", "星铁", "星穹铁道")


@pytest.fixture()
def shell(pkg, tmp_path, ark, hsr):
    return Shell(pkg("core.defaults"), tmp_path, [ark, hsr])


async def ask(cli, shell, message: str = "十连 常驻") -> str:
    """发一条没写游戏的指令，返回反问那句。"""
    chunks = await drain(cli.dispatch(shell, Event(message), message.split()[0]))
    assert len(chunks) == 1
    return chunks[0]


def short_session_ttl(cli, monkeypatch, seconds: float = 0.05):
    """把会话有效期改短，免去用例真的等 300 秒。

    面板只收整数秒，所以直接在配置读入口上替换快照，不走夹取。
    """
    original = cli.settings_module.Settings.of

    def read(shell):
        return dataclasses.replace(original(shell), session_ttl=seconds)

    monkeypatch.setattr(cli.settings_module.Settings, "of", read)


class TestAskAndReplay:
    @pytest.mark.asyncio
    async def test_answer_sets_default_and_replays_the_command(self, cli, shell, hsr):
        """新号 `/十连 常驻` → 被问 → 回「星铁」→ 回执 + 星铁十连结果。"""
        assert await ask(cli, shell) == "你要抽哪个？回「方舟」或「星铁」（300 秒内有效）"
        assert hsr.calls == []

        answer = Event("星铁")
        chunks = await drain(cli.answer_pending(shell, answer))

        assert chunks == ["已设为星铁", "星铁抽了十连"]
        # 补跑带的是**原来的参数**，不掺游戏词
        assert hsr.calls == [("十连", ["常驻"])]
        assert answer.stopped, "回答必须 stop_event，否则自选会话还会再回一句"
        assert shell.defaults.get("10001", "qq") == "hsr"
        assert cli.pending_table(shell) == {}

    @pytest.mark.asyncio
    async def test_the_default_is_on_disk_after_answering(self, cli, shell):
        await ask(cli, shell)
        await drain(cli.answer_pending(shell, Event("星铁")))
        assert '"hsr"' in shell.defaults.path.read_text(encoding="utf-8")

    @pytest.mark.asyncio
    async def test_the_next_command_does_not_ask_again(self, cli, shell, hsr):
        await ask(cli, shell)
        await drain(cli.answer_pending(shell, Event("星铁")))
        hsr.calls.clear()

        chunks = await drain(cli.dispatch(shell, Event("十连 常驻"), "十连"))
        assert chunks == ["星铁抽了十连"]
        assert hsr.calls == [("十连", ["常驻"])]

    @pytest.mark.asyncio
    async def test_the_game_id_is_an_answer_too(self, cli, shell, hsr):
        await ask(cli, shell)
        await drain(cli.answer_pending(shell, Event("hsr")))
        assert shell.defaults.get("10001", "qq") == "hsr"
        assert hsr.calls == [("十连", ["常驻"])]

    @pytest.mark.asyncio
    async def test_leading_slash_is_tolerated(self, cli, shell):
        """玩家十有八九会把游戏词当指令发（`/星铁`）。"""
        await ask(cli, shell)
        await drain(cli.answer_pending(shell, Event("/星铁")))
        assert shell.defaults.get("10001", "qq") == "hsr"

    @pytest.mark.asyncio
    async def test_action_entry_replays_its_action(self, cli, shell, hsr):
        """`/抽卡 十连 常驻` 也能补跑：`抽卡` 时第一个参数是动作名。"""
        chunks = await drain(cli.dispatch_action(shell, Event("抽卡 十连 常驻")))
        assert "你要抽哪个" in chunks[0]

        chunks = await drain(cli.answer_pending(shell, Event("星铁")))
        assert chunks == ["已设为星铁", "星铁抽了十连"]
        assert hsr.calls == [("十连", ["常驻"])]

    @pytest.mark.asyncio
    async def test_bare_action_entry_replays_the_usage(self, cli, shell):
        """`/抽卡` 答完之后没动作可跑，就给那个游戏的用法。"""
        await drain(cli.dispatch_action(shell, Event("抽卡")))
        chunks = await drain(cli.answer_pending(shell, Event("方舟")))
        assert chunks[0] == "已设为方舟"
        assert "用法：/抽卡 方舟 <动作>" in chunks[1]


class TestNotAnAnswer:
    @pytest.mark.asyncio
    async def test_a_number_is_not_an_answer(self, cli, shell, ark, hsr):
        """「1」留给方舟自选会话：不消费、不写默认、不拦消息。"""
        await ask(cli, shell)
        answer = Event("1")
        assert await drain(cli.answer_pending(shell, answer)) == []
        assert not answer.stopped
        assert shell.defaults.get("10001", "qq") is None
        assert ("10001", "qq") in cli.pending_table(shell)
        assert ark.calls == [] and hsr.calls == []

    @pytest.mark.asyncio
    async def test_a_multi_word_message_is_a_command_not_an_answer(self, cli, shell):
        await ask(cli, shell)
        assert await drain(cli.answer_pending(shell, Event("星铁 光锥"))) == []
        assert shell.defaults.get("10001", "qq") is None

    @pytest.mark.asyncio
    async def test_an_unrelated_word_is_ignored(self, cli, shell):
        await ask(cli, shell)
        assert await drain(cli.answer_pending(shell, Event("今天吃什么"))) == []
        assert shell.defaults.get("10001", "qq") is None

    @pytest.mark.asyncio
    async def test_nothing_to_answer_when_no_one_asked(self, cli, shell):
        """没在等回答时，这条通道完全是透明的（群里的每条消息都会经过它）。"""
        assert await drain(cli.answer_pending(shell, Event("星铁"))) == []
        assert shell.defaults.get("10001", "qq") is None

    @pytest.mark.asyncio
    async def test_never_asks_for_an_explicit_game_help_or_sign_in(
        self, cli, shell, hsr
    ):
        await drain(cli.dispatch(shell, Event("十连 星铁"), "十连"))
        await drain(cli.help_command(shell, Event("抽卡帮助")))
        await drain(cli.sign_in_all(shell, Event("抽卡签到")))
        assert cli.pending_table(shell) == {}


class TestTimeout:
    @pytest.mark.asyncio
    async def test_the_reminder_is_sent_and_the_answer_is_forgotten(
        self, cli, shell, monkeypatch
    ):
        short_session_ttl(cli, monkeypatch)
        await ask(cli, shell)

        assert await wait_until(lambda: not cli.pending_table(shell))
        assert len(shell.context.sent) == 1
        umo, text = shell.context.sent[0]
        assert umo == "qq:GroupMessage:9001"
        assert text == (
            "还没选，默认游戏没设置。之后发 /单抽、/十连 会再问；"
            "也可以发 /默认游戏 方舟 直接设。"
        )

        # 提醒之后才回「星铁」：按普通消息处理，不写默认，也不再回一句「超时」。
        chunks = await drain(cli.answer_pending(shell, Event("星铁")))
        assert chunks == []
        assert shell.defaults.get("10001", "qq") is None

    @pytest.mark.asyncio
    async def test_asking_again_restarts_the_clock(self, cli, shell, monkeypatch):
        short_session_ttl(cli, monkeypatch)
        await ask(cli, shell, "十连")
        first = cli.pending_table(shell)[("10001", "qq")]
        await ask(cli, shell, "单抽")

        second = cli.pending_table(shell)[("10001", "qq")]
        assert second is not first
        await asyncio.sleep(0)  # 让 cancel() 落地，任务才会变成 cancelled
        assert first.task.cancelled() or first.task.done()
        assert await wait_until(lambda: not cli.pending_table(shell))
        assert len(shell.context.sent) == 1, "旧的那次不该再提醒一遍"

    @pytest.mark.asyncio
    async def test_a_command_that_picks_a_game_clears_the_pending(
        self, cli, shell, monkeypatch
    ):
        """等待期间发 `/十连 星铁`：悬案作废，到点不提醒。"""
        short_session_ttl(cli, monkeypatch)
        await ask(cli, shell)
        pending = cli.pending_table(shell)[("10001", "qq")]

        await drain(cli.dispatch(shell, Event("十连 星铁"), "十连"))
        assert cli.pending_table(shell) == {}
        await asyncio.sleep(0)
        assert pending.task.cancelled() or pending.task.done()

        await asyncio.sleep(0.1)
        assert shell.context.sent == []

    @pytest.mark.asyncio
    async def test_expired_answer_is_dropped_even_before_the_reminder_fires(
        self, cli, shell
    ):
        """提醒任务还没跑到、但已经过点了：这句「星铁」也不算数。"""
        await ask(cli, shell)
        pending = cli.pending_table(shell)[("10001", "qq")]
        pending.expires = time.monotonic() - 1

        assert await drain(cli.answer_pending(shell, Event("星铁"))) == []
        assert cli.pending_table(shell) == {}
        assert shell.defaults.get("10001", "qq") is None

    @pytest.mark.asyncio
    async def test_a_failing_send_does_not_blow_up(self, cli, shell, monkeypatch):
        """平台不支持主动消息：静默放弃，pending 照样清掉。"""
        short_session_ttl(cli, monkeypatch)
        shell.context = FakeContext(fail=True)
        await ask(cli, shell)
        assert await wait_until(lambda: not cli.pending_table(shell))
        assert shell.context.sent == []


class TestLifecycle:
    @pytest.mark.asyncio
    async def test_setting_the_default_manually_cancels_the_pending(
        self, cli, shell, pkg, monkeypatch
    ):
        """等待期间 `/默认游戏 方舟`：直接设好，到点不再提醒。"""
        short_session_ttl(cli, monkeypatch)
        await ask(cli, shell)
        pending = cli.pending_table(shell)[("10001", "qq")]

        main_mod = pkg("main")
        await drain(main_mod._default_game(shell, Event("默认游戏 方舟")))

        assert cli.pending_table(shell) == {}
        await asyncio.sleep(0)
        assert pending.task.cancelled() or pending.task.done()
        await asyncio.sleep(0.1)
        assert shell.context.sent == []
        assert shell.defaults.get("10001", "qq") == "ark"

    @pytest.mark.asyncio
    async def test_resetting_the_default_also_cancels_it(self, cli, shell, pkg):
        await ask(cli, shell)
        pending = cli.pending_table(shell)[("10001", "qq")]
        main_mod = pkg("main")
        await drain(main_mod._default_game(shell, Event("默认游戏 重置")))
        assert cli.pending_table(shell) == {}
        await asyncio.sleep(0)
        assert pending.task.cancelled() or pending.task.done()

    @pytest.mark.asyncio
    async def test_terminate_leaves_no_task_behind(self, cli, shell, pkg):
        """插件卸载后不能有还在计时的提醒任务（否则重载后它对着旧对象发消息）。"""
        await ask(cli, shell)
        pending = cli.pending_table(shell)[("10001", "qq")]
        task = pending.task
        assert task is not None

        main_mod = pkg("main")
        plugin = main_mod.GameGachaPlugin.__new__(main_mod.GameGachaPlugin)
        plugin.games = {}
        plugin._pending = shell._pending
        await plugin.terminate()

        await asyncio.sleep(0)
        assert task.cancelled()
        assert plugin._pending == {}
        leftover = [
            item
            for item in asyncio.all_tasks()
            if item is not asyncio.current_task() and not item.done()
        ]
        assert leftover == [], f"terminate 后还有任务在跑：{leftover}"
