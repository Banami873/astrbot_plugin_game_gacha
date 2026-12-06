"""《明日方舟》的实现：抽卡规则、卡池数据、出图与文案。

本包对外只多一样东西：`GAME` 这个自报身份，供 `games/__init__.py` 发现。注册表是
「读属性」而不是「import 副作用」，所以这里不需要任何登记调用。
"""

from __future__ import annotations

from .. import GameSpec
from .runtime import ArkRuntime


def _create(shell):
    """造运行时并把外壳绑上：身份与每用户锁都在外壳上，构造时就得拿到。"""
    return ArkRuntime(shell)


GAME = GameSpec(
    game_id=ArkRuntime.game_id,
    prefix=ArkRuntime.prefix,
    display_name=ArkRuntime.display_name,
    create=_create,
    # 1.0 之前这个包叫 games/arknights、game_id 是 "arknights"。存下来的默认游戏与
    # 配置面板的 scope_arknights / pools_arknights 还带着旧名，由 games.aliases() 接。
    legacy_ids=("arknights",),
)
