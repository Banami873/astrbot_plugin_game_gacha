"""沙盒：「不扣主档抽数、结果写临时档」的临时状态。

**显式 / 隐性**是两个不同的来源：玩家发 `/沙盒` 是显式，覆盖历史池与当期池；配置档位
`history.save = sandbox` 抽历史池自动开的是隐性，只服务历史池，抽当期池就自动退出。
`_sandbox_explicit` 只记前者，两条路径不能混成一个布尔值。

与 `core/session.py` 的会话不是一回事：会话是「等你回一句话」，沙盒是「接下来几次抽卡
换个落库方式」。所以它不占会话表，也不会被开会话顶掉。

只在内存：进程重启就没了。TTL 600 秒——够连抽几轮，又不至于让人第二天还在沙盒里。

默认存活 600 秒，管理员可在面板改；每次进入与抽卡后续期都按当时的配置算。

沙盒有自己的**临时存档**（一份独立 SQLite 库，从空库起步、不复制主档）：抽卡照常走完整的
commit 流程，水位、契约、仓库、副产物全部真实累加，只是写进临时库而不是主库。退出 / 超时 /
卸载时删库，主档一行不碰；沙盒里看仓库列出的就是本局抽到的东西。`core` 不认识任何游戏的
Store——`store_for()` 收一个工厂函数，由各游戏用自己建表后的 Store 应答。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import copy
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

__all__ = [
    "TTL_SECONDS",
    "active",
    "clear_all",
    "drop",
    "enter",
    "fresh_factory",
    "is_explicit",
    "reap",
    "remaining",
    "rt_for",
    "set_root",
    "store_for",
    "table",
    "toggle",
    "touch",
]

# 默认存活秒数，与面板 `timeouts.sandbox_ttl` 的默认值一致。每次进入与续期按配置读。
TTL_SECONDS = 600.0


def table(shell) -> dict[tuple[str, str], float]:
    """取外壳上的沙盒表，没有就建一张。

    Args:
        shell: 插件外壳，表挂在 `_sandbox` 上。

    Returns:
        键为 `(uid, platform)`、值为到期时刻（`time.monotonic()` 口径）的字典，由调用方原地修改。
    """
    current = getattr(shell, "_sandbox", None)
    if current is None:
        current = {}
        shell._sandbox = current
    return current


def _explicit(shell) -> set[tuple[str, str]]:
    """显式进入的键集合。配置自动开的隐性状态不进来——抽当期池要据此自动退出。"""
    current = getattr(shell, "_sandbox_explicit", None)
    if current is None:
        current = set()
        shell._sandbox_explicit = current
    return current


def _archives(shell) -> dict[tuple[str, str, str], Any]:
    """临时存档表：键 `(uid, platform, game_id)`，值为那局的存档对象。"""
    current = getattr(shell, "_sandbox_archives", None)
    if current is None:
        current = {}
        shell._sandbox_archives = current
    return current


def _root(shell) -> Path:
    """临时库的根目录。首次调用时在系统临时目录下建一个，调用方不必显式设置。"""
    root = getattr(shell, "_sandbox_root", None)
    if root is None:
        root = Path(tempfile.mkdtemp(prefix="astrbot_gacha_sandbox_"))
        shell._sandbox_root = root
    return root


def set_root(shell, root: Path | str) -> None:
    """指定沙盒临时库的根目录。

    Args:
        shell: 插件外壳。
        root: 目录路径。不存在时由 `store_for()` 在首次建库前创建。

    切换根目录不迁移已有的临时档，旧目录留给调用方清理。
    """
    shell._sandbox_root = Path(root)


def store_for(
    shell,
    key: tuple[str, str],
    game_id: str,
    factory: Callable[[Path], Any],
) -> Any:
    """取这人这游戏的沙盒存档，没有就用 `factory` 建一份。

    `factory` 负责在给定路径上建齐表的对象（`Store(path)` 后调 `ensure_schema()`）；
    core 只要求它能读写，不判断它是方舟还是星铁的库。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        game_id: 取自注册表，用来区分同一人两款游戏的临时档。
        factory: 收一个路径、返回存档对象的可调用。

    Returns:
        存档对象。同一 `(uid, platform, game_id)` 多次调用返回同一个实例。
    """
    full = (key[0], key[1], game_id)
    archives = _archives(shell)
    found = archives.get(full)
    if found is not None:
        return found
    root = _root(shell)
    root.mkdir(parents=True, exist_ok=True)
    # 文件名把 uid 与 game 编进去：不同用户、不同游戏各一份，互不串档。
    safe_uid = "".join(c if c.isalnum() or c in "-_" else "_" for c in key[0])
    safe_platform = "".join(c if c.isalnum() or c in "-_" else "_" for c in key[1])
    path = root / f"{safe_uid}__{safe_platform}__{game_id}.db"
    found = factory(path)
    archives[full] = found
    return found


def active(shell, key: tuple[str, str], now: float | None = None) -> bool:
    """这人这游戏是否在沙盒里且未到期。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        now: 当前时刻，来自 `time.monotonic()`。测试传入固定值以控制时间。

    Returns:
        在沙盒里且 `now` 早于截止时刻时返回 True；恰好等于截止时刻返回 False；
        未开启过沙盒也返回 False。到期的行不在这里删除，由 `reap()` 统一清理。
    """
    expires = table(shell).get(key)
    if expires is None:
        return False
    return (time.monotonic() if now is None else now) < expires


def rt_for(
    rt,
    key: tuple[str, str],
    *,
    factory: Callable[[Path], Any],
    game_id: str | None = None,
) -> Any:
    """给这次抽卡一份 store 指向临时档的 runtime 浅拷贝。

    浅拷贝只换 `store`，快照、规则、出图器与原件共享（它们是只读的）。不原地改 `rt.store`：
    runtime 是全局单例，多用户并发时会串档。

    Args:
        rt: 游戏 runtime。
        key: `(uid, platform)` 二元组。
        factory: 建空沙盒存档的可调用，见 `store_for()`。
        game_id: 覆盖 `rt.game_id`，用于临时档命名。

    Returns:
        runtime 的浅拷贝，其 `store` 指向沙盒存档；建不出存档时返回原件。
    """
    import copy

    gid = game_id or getattr(rt, "game_id", "")
    store = store_for(rt.shell, key, gid, factory)
    if store is None:
        return rt
    clone = copy.copy(rt)
    clone.store = store
    return clone


def fresh_factory(store_type):
    """造一个建空库的 factory：只建表，不复制主档。

    沙盒是试抽环境，`/仓库` 里只列本局抽到的东西；整库复制主档会让沙盒仓库看起来与主档
    一样，玩家分不出刚才十发出了什么。水位、契约、井与仓库共用这一份临时档，起点都是零。

    Args:
        store_type: 存档类，构造签名为 `store_type(path)`，需有 `ensure_schema()`。

    Returns:
        可调用，收一个路径、返回建好表的存档对象。
    """

    def build(path: Path):
        """建一份只含表结构的空存档。

        Args:/n    path: 临时库文件路径。

        Returns:/n    建好表的存档对象。
        """
        store = store_type(path)
        store.ensure_schema()
        return store

    return build


def toggle(shell, key: tuple[str, str]) -> bool:
    """切换沙盒状态。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。

    Returns:
        切换后是否在沙盒里。过期的旧状态按未开启处理，此时返回 True——玩家再发一次是进入，
        不是退出。
    """
    if active(shell, key):
        drop(shell, key)
        return False
    enter(shell, key, explicit=True)
    return True


def enter(shell, key: tuple[str, str], *, explicit: bool = False) -> None:
    """进入沙盒；已经在里面就续期。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        explicit: 玩家显式发指令进入时传 True。配置档位自动开时传 False，这类沙盒
            抽当期池会自动退出，见 `is_explicit()`。
    """
    from .settings import Settings

    table(shell)[key] = time.monotonic() + Settings.of(shell).sandbox_ttl
    if explicit:
        _explicit(shell).add(key)
    else:
        _explicit(shell).discard(key)


def is_explicit(shell, key: tuple[str, str]) -> bool:
    """这次沙盒是不是玩家显式开的。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。

    Returns:
        显式开启且未到期时返回 True。配置自动开的隐性沙盒返回 False。
    """
    return key in _explicit(shell) and active(shell, key)


def touch(shell, key: tuple[str, str]) -> None:
    """抽卡后续期，来源（显式/隐性）不变。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。不在沙盒里时什么也不做。
    """
    if active(shell, key):
        from .settings import Settings

        table(shell)[key] = time.monotonic() + Settings.of(shell).sandbox_ttl


def drop(shell, key: tuple[str, str]) -> None:
    """退出沙盒：清状态、清显式标记、删临时档。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。本来不在沙盒里也不报错。
    """
    table(shell).pop(key, None)
    _explicit(shell).discard(key)
    _discard_archives(shell, key)


def reap(shell, now: float | None = None) -> None:
    """清掉所有已过期的沙盒及其临时档。

    每次抽卡前扫一遍，不依赖定时器。

    Args:
        shell: 插件外壳。
        now: 当前时刻，来自 `time.monotonic()`；不传就现取。
    """
    moment = time.monotonic() if now is None else now
    deadlines = table(shell)
    for key, expires in list(deadlines.items()):
        if moment >= expires:
            deadlines.pop(key, None)
            _explicit(shell).discard(key)
            _discard_archives(shell, key)


def _discard_archives(shell, key: tuple[str, str]) -> None:
    """丢掉这人的所有临时档：先从表里摘掉，再删文件。

    摘表先于删文件：删失败（文件被占用）时，下次进入会建一份新的，`store_for()` 不会再拿到
    这只旧句柄。
    """
    archives = _archives(shell)
    doomed = [k for k in archives if k[0] == key[0] and k[1] == key[1]]
    for full in doomed:
        archives.pop(full, None)
    root = _root(shell)
    safe_uid = "".join(c if c.isalnum() or c in "-_" else "_" for c in key[0])
    safe_platform = "".join(c if c.isalnum() or c in "-_" else "_" for c in key[1])
    prefix = f"{safe_uid}__{safe_platform}__"
    try:
        for path in root.glob(prefix + "*.db"):
            path.unlink(missing_ok=True)
            # SQLite 的 WAL / SHM 伴随文件也要一并清掉，否则残留会污染下次同名沙盒。
            for suffix in ("-wal", "-shm"):
                side = Path(str(path) + suffix)
                side.unlink(missing_ok=True)
    except OSError:
        pass


def clear_all(shell) -> None:
    """插件卸载时清空：状态、临时档句柄、磁盘上的临时目录。

    Args:
        shell: 插件外壳。
    """
    table(shell).clear()
    _explicit(shell).clear()
    _archives(shell).clear()
    root = getattr(shell, "_sandbox_root", None)
    if root is not None:
        shutil.rmtree(root, ignore_errors=True)
        if getattr(shell, "_sandbox_root", None) == root:
            shell._sandbox_root = None


def remaining(shell, key: tuple[str, str], now: float | None = None) -> int:
    """沙盒剩余时间。

    Args:
        shell: 插件外壳。
        key: `(uid, platform)` 二元组。
        now: 当前时刻，来自 `time.monotonic()`。

    Returns:
        剩余整秒数；已到期或未开启时返回 0。
    """
    expires = table(shell).get(key)
    if expires is None:
        return 0
    left = expires - (time.monotonic() if now is None else now)
    return max(0, int(left))
