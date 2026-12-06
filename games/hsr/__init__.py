"""《崩坏：星穹铁道》的实现：抽卡规则、卡池数据与文案。

与 `games/ark/` 平级，互不 import——两个游戏的规则、表结构、文案各自完整，
共用的东西在 `core/`。这条边界由 `tests/test_architecture.py` 守着。

本包对外只多一样东西：`GAME` 这个自报身份，供 `games/__init__.py` 发现。
"""

from __future__ import annotations

from .. import GameSpec
from .runtime import HsrRuntime


def _create(shell):
    """造运行时并把外壳绑上。星铁的构造函数另有资源目录与时钟参数，外壳只占一个。"""
    runtime = HsrRuntime()
    runtime.shell = shell
    return runtime


GAME = GameSpec(
    game_id=HsrRuntime.game_id,
    prefix=HsrRuntime.prefix,
    display_name=HsrRuntime.display_name,
    create=_create,
)
