"""命令行层：游戏词在第几位、默认值怎么兜底、`/抽卡` 怎么分动作。

这一层最容易出的错不是异常，而是「悄悄抽错游戏」——所以每个用例都断言**打到哪个运行
时、收到哪些参数**，而不只看回复文本。游戏本体一律用假的：这里测的是路由，不是抽卡。
"""

from __future__ import annotations

import asyncio

import pytest


class FakeGame:
    """只认动作名、把调用记下来的运行时。"""

    def __init__(self, game_id: str, prefix: str, name: str, reply: str = ""):
        self.game_id = game_id
        self.prefix = prefix
        self.display_name = name
        self.reply = reply or f"{name}收到"
        self.calls: list[tuple[str, list[str]]] = []
        self.silent = False

    async def run(self, action, event, args=None):
        self.calls.append((action, list(args or [])))
        if self.silent:
            return
        yield event.plain_result(self.reply)

    def action_table(self):
        return {"十连": None, "单抽": None, "签到": None, "仓库": None, "星缘相邀": None}

    def help_text(self) -> str:
        return f"{self.display_name}的规则"


class Event:
    def __init__(self, message: str, uid: str = "10001", platform: str = "qq"):
        self.message_str = message
        self._uid = uid
        self._platform = platform

    def get_sender_id(self) -> str:
        return self._uid

    def get_platform_name(self) -> str:
        return self._platform

    def plain_result(self, text: str) -> str:
        return text


class Shell:
    def __init__(self, defaults_mod, tmp_path, games):
        self.games = {game.game_id: game for game in games}
        self.defaults = defaults_mod.Defaults(
            tmp_path / "default_game.json", labels=self._game_labels
        )

    def _game_labels(self) -> dict[str, str]:
        return {gid: game.prefix for gid, game in self.games.items()}

    @staticmethod
    def _identity(event) -> tuple[str, str]:
        return event.get_sender_id(), event.get_platform_name() or "unknown"


def collect(gen) -> str:
    async def drain() -> list[str]:
        return [chunk async for chunk in gen]

    return "\n".join(asyncio.run(drain()))


@pytest.fixture()
def cli(pkg):
    return pkg("cli")


@pytest.fixture()
def shell_help(pkg):
    return pkg("help")


@pytest.fixture()
def ark():
    return FakeGame("ark", "方舟", "明日方舟", reply="方舟收到")


@pytest.fixture()
def hsr():
    return FakeGame("hsr", "星铁", "星穹铁道", reply="星铁收到")


@pytest.fixture()
def shell(pkg, tmp_path, ark, hsr):
    return Shell(pkg("core.defaults"), tmp_path, [ark, hsr])


class TestSplitGame:
    def test_only_the_first_word_can_be_a_game(self, cli):
        spec, rest = cli.split_game(["星铁", "光锥", "火花"])
        assert spec.game_id == "hsr" and rest == ["光锥", "火花"]

    def test_a_later_game_word_is_part_of_the_pool_name(self, cli):
        spec, rest = cli.split_game(["光锥", "火花", "星铁"])
        assert spec is None and rest == ["光锥", "火花", "星铁"]

    def test_unknown_word_is_not_guessed(self, cli):
        spec, rest = cli.split_game(["崩坏"])
        assert spec is None and rest == ["崩坏"]


class TestDispatch:
    def test_explicit_game_wins(self, cli, shell, ark, hsr):
        text = collect(cli.dispatch(shell, Event("十连 星铁 光锥 火花"), "十连"))
        assert text == "星铁收到"
        assert hsr.calls == [("十连", ["光锥", "火花"])]
        assert ark.calls == []

    def test_default_game_is_used_when_omitted(self, cli, shell, ark, hsr):
        shell.defaults.set("10001", "qq", "ark")
        collect(cli.dispatch(shell, Event("十连 常驻"), "十连"))
        assert ark.calls == [("十连", ["常驻"])]
        assert hsr.calls == []

    def test_no_default_asks_which_game(self, cli, shell, ark, hsr):
        """没写游戏也没有默认值时**不抽**，先问一句（答完补跑在 04 的用例里）。"""
        text = collect(cli.dispatch(shell, Event("十连 常驻"), "十连"))
        assert text == "你要抽哪个？回「方舟」或「星铁」（300 秒内有效）"
        assert ark.calls == [] and hsr.calls == []

    def test_prompt_text_follows_configured_ttl(self, cli, shell):
        """文案里的秒数跟着配置走，管理员改了 TTL 不会误导玩家。"""
        shell.config = {"timeouts": {"session_ttl": 90}}
        text = collect(cli.dispatch(shell, Event("十连 常驻"), "十连"))
        assert text == "你要抽哪个？回「方舟」或「星铁」（90 秒内有效）"

    def test_the_question_remembers_what_was_asked(self, cli, shell):
        """反问期间那句指令得留着，答完要按原参数补跑（不带上游戏词）。"""
        collect(cli.dispatch(shell, Event("十连 常驻"), "十连"))
        pending = cli.pending_table(shell)[("10001", "qq")]
        assert pending.verb == "十连" and pending.args == ["常驻"]

    def test_explicit_game_does_not_write_the_default(self, cli, shell):
        collect(cli.dispatch(shell, Event("十连 星铁"), "十连"))
        assert shell.defaults.get("10001", "qq") is None

    def test_game_word_also_accepts_the_id(self, cli, shell, hsr):
        collect(cli.dispatch(shell, Event("十连 hsr"), "十连"))
        assert hsr.calls == [("十连", [])]

    def test_missing_runtime_says_so(self, cli, shell):
        """默认值指向一个没装上的游戏：说清楚，并给出换一个的办法。"""
        shell.defaults.set("10001", "qq", "hsr")
        shell.games.pop("hsr")
        text = collect(cli.dispatch(shell, Event("十连"), "十连"))
        assert "还没装载好" in text and "/默认游戏" in text


class TestActionEntry:
    def test_action_name_goes_to_the_game(self, cli, shell, hsr):
        collect(cli.dispatch_action(shell, Event("抽卡 星铁 星缘相邀 三月七 流萤")))
        assert hsr.calls == [("星缘相邀", ["三月七", "流萤"])]

    def test_action_can_be_a_general_verb_too(self, cli, shell, hsr):
        """`/抽卡 星铁 十连` 合法：动作表里有就叫得动（见 `docs/ARCHITECTURE.md` 第四节）。"""
        collect(cli.dispatch_action(shell, Event("抽卡 星铁 十连 愚戏众星")))
        assert hsr.calls == [("十连", ["愚戏众星"])]

    def test_default_game_applies_here_too(self, cli, shell, ark):
        shell.defaults.set("10001", "qq", "ark")
        collect(cli.dispatch_action(shell, Event("抽卡 自选 限定 3 7 13")))
        assert ark.calls == [("自选", ["限定", "3", "7", "13"])]

    def test_without_action_lists_that_games_actions(self, cli, shell):
        text = collect(cli.dispatch_action(shell, Event("抽卡 星铁")))
        assert "用法：/抽卡 星铁 <动作>" in text and "星缘相邀" in text

    def test_without_game_or_default_asks_first(self, cli, shell):
        """`/抽卡` 是路由类指令，没游戏也没默认时同样先问（见 `docs/ARCHITECTURE.md` 第四节）。"""
        text = collect(cli.dispatch_action(shell, Event("抽卡")))
        assert "你要抽哪个" in text

    def test_with_game_but_no_action_lists_that_games_actions(self, cli, shell):
        """定到了游戏但没给动作：这时才有必要列动作表。"""
        text = collect(cli.dispatch_action(shell, Event("抽卡 方舟")))
        assert "用法：/抽卡 方舟 <动作>" in text


class TestSignIn:
    def test_one_message_two_sections(self, cli, shell, ark, hsr):
        ark.reply = "签到成功 +10"
        hsr.reply = "今天已经领过了"
        text = collect(cli.sign_in_all(shell, Event("抽卡签到")))
        assert text == "◆ 明日方舟\n签到成功 +10\n\n◆ 星穹铁道\n今天已经领过了"
        assert ark.calls == [("签到", [])] and hsr.calls == [("签到", [])]

    def test_a_silent_game_does_not_break_the_whole_reply(self, cli, shell, hsr):
        hsr.silent = True
        text = collect(cli.sign_in_all(shell, Event("抽卡签到")))
        assert "◆ 星穹铁道\n（没有回应）" in text


class TestHelp:
    def test_three_sections(self, cli, shell, shell_help):
        text = cli.render_help(shell)
        assert "■ 通用入口" in text
        assert "◆ 明日方舟" in text and "◆ 星穹铁道" in text
        for doc in shell_help.COMMANDS:
            assert doc.usage in text

    def test_shows_the_personal_default(self, cli, shell):
        shell.defaults.set("10001", "qq", "hsr")
        assert "你的默认游戏：星铁" in cli.render_help(shell, Event("抽卡帮助"))

    def test_single_game_section(self, cli, shell):
        text = collect(cli.help_command(shell, Event("抽卡帮助 星铁")))
        assert "星穹铁道" in text and "明日方舟" not in text
