"""每人一份默认游戏：跟着人走，跨群、跨私聊都一样。

为什么不住在 `ark.db` / `hsr.db`：那两份是**某个游戏**的存档，方舟装不上就读不到默认
值；而这个值是跨游戏的，谁先装好都该读得到。为什么不进插件配置：配置面板是管理员配的，
这个值每个玩家自己配。

文件形态：

```json
{"version": 1, "users": {"qq:123456": {"game": "hsr", "at": "2026-11-22T10:12:00+08:00"}}}
```

三条实现约定：

- **整份重写 + 原子替换**：改一条就写整份，`tempfile` 建在同目录再 `os.replace`。进程在
  写盘中途被杀，旧文件仍是一份完整 JSON（不会留下半个文件让下次启动读不出来）。
- **写失败不致命**：只记日志，内存里的值仍生效——本次会话能用，重启回退到上一次成功
  写入的状态。
- **不认识的值按未设置**：文件被手改成 `"game": "fgo"` 时，读出来是「没有默认」并留一条
  warn，而不是让指令拿着一个不存在的 `game_id` 去注册表里空转。

本模块不许 import `games/`：游戏清单由外壳注入（`labels`），core 不认识任何一款游戏。

公开：见 `__all__`。不做什么：只做上面说的那一件事，别的留给调用方。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Callable, Mapping

from astrbot.api import logger

from . import economy

__all__ = [
    "FILE_NAME",
    "VERSION",
    "Defaults",
]

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环。
_LOG = "[astrbot_plugin_game_gacha]"

VERSION = 1
FILE_NAME = "default_game.json"


def _key(uid: str, platform: str) -> str:
    """表键：与 `users` 表的主键同形（平台在前）。

    平台必须参与：同一个号在 QQ 与别处的 id 可能相同，但那是两个人。
    """
    return f"{platform}:{uid}"


class Defaults:
    """`default_game.json` 的读写句柄。

    Args:
        path: 文件路径。不存在时不报错，第一次写入时才建。
        labels: `game_id` → 玩家看到的游戏词的映射，或返回它的零参函数（推荐传函数：
            注册表在运行期可能变）。传 None 表示不校验，只有单元测试会这么用。
        legacy: 旧 `game_id` → 现在的 `game_id`。游戏改过名时，文件里存着旧 id 的行
            按新 id 读出来，玩家不必重设；写回时一律写新 id。
    """

    def __init__(
        self,
        path: Path | str,
        labels: Mapping[str, str] | Callable[[], Mapping[str, str]] | None = None,
        legacy: Mapping[str, str] | None = None,
    ):
        self.path = Path(path)
        self._labels = labels
        self._legacy = dict(legacy or {})
        # 表键 → {"game": game_id, "at": ISO 时间}。只存认识的值。
        self._users: dict[str, dict[str, str]] = {}
        self._load()

    # ---- 读 --------------------------------------------------------------

    def labels(self) -> dict[str, str]:
        """当前的「`game_id` → 游戏词」表。

        Returns:
            字典副本。传入的是函数时每次现取，注册表变了也能跟上。
        """
        source = self._labels
        if source is None:
            return {}
        if callable(source):
            source = source()
        return dict(source or {})

    def get(self, uid: str, platform: str) -> str | None:
        """这个人的默认游戏。

        Args:
            uid: 用户 id。
            platform: 平台标识。

        Returns:
            `game_id`；没设置、或设的游戏当前不在 `labels` 里时返回 None。
        """
        game = self.get_raw(uid, platform)
        return game if game and game in self.labels() else None

    def get_raw(self, uid: str, platform: str) -> str | None:
        """表里存的原值，不校验游戏还在不在。

        给「设了但那个游戏现在没装上」留一条区分：`get()` 把它当未设置，而指令层要说的是
        「它还没装载好」。

        Args:
            uid: 用户 id。
            platform: 平台标识。

        Returns:
            存下的 `game_id`；没有这一行时返回 None。
        """
        row = self._users.get(_key(uid, platform))
        return (row.get("game") or None) if row else None

    def describe(self, uid: str, platform: str) -> str:
        """给文案用的一句话。

        Args:
            uid: 用户 id。
            platform: 平台标识。

        Returns:
            形如「星铁（2026-11-22 设置）」；未设置时返回「还没设置（第一次抽卡时会问）」。
        """
        game = self.get(uid, platform)
        if game is None:
            return "还没设置（第一次抽卡时会问）"
        label = self.labels().get(game, game)
        day = (self._users.get(_key(uid, platform), {}).get("at") or "")[:10]
        return f"{label}（{day} 设置）" if day else label

    # ---- 写 --------------------------------------------------------------

    def set(self, uid: str, platform: str, game_id: str) -> bool:
        """写入默认游戏。

        Args:
            uid: 用户 id。
            platform: 平台标识。
            game_id: 要写入的游戏 id。

        Returns:
            写入成功返回 True；`game_id` 不在 `labels` 里时不写，返回 False。
        """
        if game_id not in self.labels():
            return False
        self._users[_key(uid, platform)] = {
            "game": game_id,
            "at": economy.now_iso(),
        }
        self._save()
        return True

    def clear(self, uid: str, platform: str) -> bool:
        """清掉这个人的默认值。

        Args:
            uid: 用户 id。
            platform: 平台标识。

        Returns:
            原来有值并已删除返回 True；本来没有返回 False。
        """
        removed = self._users.pop(_key(uid, platform), None) is not None
        if removed:
            self._save()
        return removed

    # ---- 盘 --------------------------------------------------------------

    def _load(self) -> None:
        """整份读进内存。文件不在、坏了、结构不对，都按空表启动。"""
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._quarantine(exc)
            return
        users = payload.get("users") if isinstance(payload, dict) else None
        if not isinstance(users, dict):
            self._quarantine("users 字段缺失或不是对象")
            return

        known = self.labels()
        changed = False
        for key, row in users.items():
            if not isinstance(row, dict):
                continue
            game = row.get("game")
            if not isinstance(game, str) or not game:
                continue
            if game in self._legacy:
                # 游戏改过名：按新 id 读出来，顺手把文件改写成新 id。
                game = self._legacy[game]
                changed = True
            if known and game not in known:
                # 只在读盘时警告一次：每次查询都喊一遍会把日志刷满。
                logger.warning(
                    f"{_LOG} 默认游戏表里 {key} 指向不存在的游戏「{game}」，按未设置处理"
                )
                continue
            self._users[str(key)] = {"game": game, "at": str(row.get("at") or "")}
        if changed:
            self._save()

    def _quarantine(self, reason) -> None:
        """把读不出来的文件改名留证，然后按空表启动。"""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = self.path.with_name(f"{self.path.name}.bad-{stamp}")
        try:
            self.path.replace(target)
        except OSError as exc:
            logger.error(
                f"{_LOG} 默认游戏文件损坏且改名失败（{reason}）："
                f"{type(exc).__name__}: {exc}"
            )
            return
        logger.error(
            f"{_LOG} 默认游戏文件损坏（{reason}），已改名为 {target.name}，"
            "本次按「没有默认」启动"
        )

    def _save(self) -> None:
        """整份重写并原子替换。写失败只记日志，内存里的值保留。"""
        payload = {"version": VERSION, "users": self._users}
        temp_name = ""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temp_name = tempfile.mkstemp(
                prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent)
            )
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(temp_name, self.path)
        except OSError as exc:
            logger.error(
                f"{_LOG} 默认游戏写盘失败（本次会话内仍生效）："
                f"{type(exc).__name__}: {exc}"
            )
            if temp_name:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
