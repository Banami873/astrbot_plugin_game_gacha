"""`/抽卡更新 [游戏]`：手动检查点的权限、离线、选游戏、并发与结果回推。

与定时调度共用 `updater.run_checks`——这里钉住的是「入口」的行为：谁能用、什么时候
不跑、结果长什么样；抓取本身仍由各游戏的 `refresh()` 负责（另有 test_refresh_*）。
"""

from __future__ import annotations

import asyncio

from data.plugins.astrbot_plugin_game_gacha import cli


class FakeGame:
    """运行时的替身：只暴露协议里与本指令有关的三样。"""

    def __init__(self, label: str, summary: str = "无更新", error: Exception | None = None,
                 with_refresh: bool = True):
        self.display_name = label
        self.summary = summary
        self.error = error
        self.calls = 0
        if with_refresh:
            self.refresh = self._refresh

    async def _refresh(self) -> str:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.summary


class FakeContext:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def send_message(self, umo: str, chain) -> None:
        text = "".join(getattr(part, "text", "") for part in chain.chain)
        self.sent.append((umo, text))


class FakeShell:
    def __init__(self, games: dict, config: dict | None = None) -> None:
        self.games = games
        self.config = config or {}
        self.context = FakeContext()
        self._manual_refresh_task = None

    def _cfg_bool(self, key: str, default: bool) -> bool:
        value = self.config.get(key, default)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)


class FakeEvent:
    def __init__(self, text: str, admin: bool = True) -> None:
        self.message_str = text
        self.unified_msg_origin = "umo-1"
        self._admin = admin

    def is_admin(self) -> bool:
        return self._admin

    def plain_result(self, text: str) -> str:
        return text


def _drain(gen) -> list[str]:
    async def collect() -> list[str]:
        return [chunk async for chunk in gen]

    return asyncio.run(collect())


def _run_update(shell: FakeShell, event: FakeEvent) -> list[str]:
    """发一次指令，在同一个事件循环里等后台任务落地，返回回执文本。"""

    async def scenario() -> list[str]:
        replies = [chunk async for chunk in cli.update_command(shell, event)]
        task = shell._manual_refresh_task
        if task is not None:
            await task
        return replies

    return asyncio.run(scenario())


class TestPermissionAndOffline:
    def test_non_admin_is_refused_before_any_fetch(self):
        game = FakeGame("明日方舟")
        shell = FakeShell({"ark": game})
        replies = _drain(cli.update_command(shell, FakeEvent("抽卡更新", admin=False)))
        assert replies == ["这条只能管理员用。"]
        assert game.calls == 0
        assert shell._manual_refresh_task is None

    def test_offline_refuses(self):
        game = FakeGame("明日方舟")
        shell = FakeShell({"ark": game}, {"allow_network": False})
        replies = _drain(cli.update_command(shell, FakeEvent("抽卡更新")))
        assert "allow_network=false" in replies[0]
        assert game.calls == 0
        assert shell._manual_refresh_task is None

    def test_no_games_registered(self):
        shell = FakeShell({})
        assert _drain(cli.update_command(shell, FakeEvent("抽卡更新"))) == [
            "当前没有可用游戏。"
        ]

    def test_unknown_game_word(self):
        game = FakeGame("明日方舟")
        shell = FakeShell({"ark": game})
        replies = _drain(cli.update_command(shell, FakeEvent("抽卡更新 原神")))
        assert "没有叫「原神」的游戏" in replies[0]
        assert game.calls == 0


class TestRunAndReport:
    def test_both_games_and_one_message(self):
        ark = FakeGame("明日方舟", "方舟无更新（官方表 304、PRTS 页无修订）")
        hsr = FakeGame("崩坏：星穹铁道", "星铁已更新：卡池 61 期；星铁站点映射无漂移")
        shell = FakeShell({"ark": ark, "hsr": hsr})

        replies = _run_update(shell, FakeEvent("抽卡更新"))

        assert "明日方舟" in replies[0] and "崩坏：星穹铁道" in replies[0]
        assert ark.calls == 1 and hsr.calls == 1
        assert len(shell.context.sent) == 1
        umo, text = shell.context.sent[0]
        assert umo == "umo-1"
        assert text.splitlines()[0].startswith("卡池更新检查完成（")
        assert "◆ 明日方舟" in text and "方舟无更新" in text
        assert "◆ 崩坏：星穹铁道" in text and "星铁已更新" in text

    def test_single_game_only_checks_that_one(self):
        ark = FakeGame("明日方舟")
        hsr = FakeGame("崩坏：星穹铁道")
        shell = FakeShell({"ark": ark, "hsr": hsr})

        replies = _run_update(shell, FakeEvent("抽卡更新 星铁"))

        assert "崩坏：星穹铁道" in replies[0] and "明日方舟" not in replies[0]
        assert hsr.calls == 1 and ark.calls == 0
        text = shell.context.sent[0][1]
        assert "◆ 崩坏：星穹铁道" in text and "◆ 明日方舟" not in text

    def test_one_game_error_does_not_hide_the_other(self):
        bad = FakeGame("明日方舟", error=RuntimeError("wiki 炸了"))
        good = FakeGame("崩坏：星穹铁道", "星铁无更新")
        shell = FakeShell({"ark": bad, "hsr": good})

        _run_update(shell, FakeEvent("抽卡更新"))

        text = shell.context.sent[0][1]
        assert "检查失败：RuntimeError: wiki 炸了" in text
        assert "星铁无更新" in text

    def test_game_without_refresh_is_explained(self):
        plain = FakeGame("明日方舟", with_refresh=False)
        shell = FakeShell({"ark": plain})

        _run_update(shell, FakeEvent("抽卡更新"))

        assert "该游戏没有检查点" in shell.context.sent[0][1]


class TestNoDoubleRun:
    def test_running_task_blocks_a_second_request(self):
        game = FakeGame("明日方舟")
        shell = FakeShell({"ark": game})

        async def pending() -> None:
            await asyncio.sleep(3600)

        async def scenario() -> str:
            shell._manual_refresh_task = asyncio.create_task(pending())
            try:
                replies = [chunk async for chunk in cli.update_command(
                    shell, FakeEvent("抽卡更新")
                )]
            finally:
                shell._manual_refresh_task.cancel()
                try:
                    await shell._manual_refresh_task
                except asyncio.CancelledError:
                    pass
            return replies[0]

        assert "已经在检查了" in asyncio.run(scenario())
        assert game.calls == 0
