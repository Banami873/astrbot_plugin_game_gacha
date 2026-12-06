"""运行时协议完整性（ADR 0002）。

协议分三组：身份三（`game_id` / `prefix` / `display_name`）、必选四（`load` /
`help_text` / `action_table` / `run`）、可选三（`on_free_text` / `refresh` /
`stop_preload`）。

这里钉两件事：只实现前两组的游戏能跑帮助与未知动作；会话的主人接不了裸消息时，外壳
把会话丢掉而不是把消息吞掉。缺 `action_table` 会在玩家发 `/抽卡帮助` 时才崩，缺
`on_free_text` 会让消息永远没人接——两种都不会在装载时暴露。
"""

from __future__ import annotations

import asyncio

PLATFORM = "qq_official"
UID = "10001"


class StubEvent:
    def __init__(self, message: str = ""):
        self.sender_id = UID
        self.platform = PLATFORM
        self.message_str = message

    def get_sender_id(self) -> str:
        return self.sender_id

    def get_platform_name(self) -> str:
        return self.platform

    def plain_result(self, text: str) -> str:
        return text

    def stop_event(self) -> None:
        pass

    def should_call_llm(self, flag: bool) -> None:
        pass


class Shell:
    """只提供外壳里与协议有关的两样：注册表与身份。"""

    def __init__(self, games=None):
        self.games = games or {}

    def _identity(self, event):
        return (UID, PLATFORM)


def _collect(agen) -> list[str]:
    async def run() -> list[str]:
        return [chunk async for chunk in agen]

    return asyncio.run(run())


def test_minimal_game_serves_help_and_unknown_action():
    """最小游戏：身份三 + 必选四，没有可选三。"""

    class Minimal:
        game_id = "minimal"
        prefix = "测试"
        display_name = "最小游戏"

        async def load(self, data_dir):
            return None

        def help_text(self) -> str:
            return "这是帮助"

        def action_table(self):
            return {"帮助": self._help}

        async def run(self, action, event, args=None):
            handler = self.action_table().get(action)
            if handler is None:
                yield event.plain_result(
                    f"{self.display_name}没有「{action}」这个动作"
                )
                return
            async for chunk in handler(event, args):
                yield chunk

        async def _help(self, event, args=None):
            yield event.plain_result(self.help_text())

    game = Minimal()
    assert _collect(game.run("帮助", StubEvent())) == ["这是帮助"]

    unknown = _collect(game.run("不存在的动作", StubEvent()))
    assert unknown == ["最小游戏没有「不存在的动作」这个动作"]

    for name in ("on_free_text", "refresh", "stop_preload"):
        assert not hasattr(game, name), f"最小游戏不该有 {name}"


def test_session_without_free_text_is_dropped(pkg):
    """会话的主人接不了裸消息时，丢掉会话，让后面的消息回到 LLM。"""
    cli = pkg("cli")
    session_mod = pkg("core.session")
    shell = Shell({"minimal": object()})
    key = (UID, PLATFORM)
    session_mod.open(
        shell,
        key,
        session_mod.Session(
            owner="minimal",
            kind="whatever",
            label="测试会话",
            reopen="/测试",
            expires=session_mod.new_expiry(),
        ),
    )

    assert _collect(cli.dispatch_session(shell, StubEvent("5"))) == []
    assert session_mod.get(shell, key) is None
