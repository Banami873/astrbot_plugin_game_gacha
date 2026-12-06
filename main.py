"""游戏抽卡模拟器：明日方舟与崩坏：星穹铁道。

两个游戏各有一套规则、数据与存档（`ark.db` / `hsr.db`），共用的只有 `core/` 里的数学
与通用表。**本文件不认识任何一款游戏**：`self.games` 是 `games/__init__.py` 扫目录得到的
注册表；指令只声明「做什么动作」，打到哪个游戏由 `cli.py` 按参数与个人默认值决定。

这个文件只做外壳该做的事：注册指令、装载数据、把事件转给业务模块、把回复发出去。
业务分三层——`core/`（与游戏无关的数学、存档、卡池骨架）、`games/<游戏>/`
（规则与文案）、`games/<游戏>/commands.py`（指令体）。指令的**装饰器方法**必须留在
本文件：AstrBot 按 `handler.__module__` 找插件，定义在子模块里的 `@filter.command` 会被
静默跳过（见 AGENTS.md「运行」一节）。

协议（`docs/adr/0002-runtime-protocol.md`）是 `game_id` / `prefix` / `display_name` / `load` / `help_text` /
`run`，可选 `refresh`。外壳自己只剩三样跨游戏的东西：配置项、身份、每用户锁。

**本文件里没有任何游戏名**：13 条指令都是通用命令，选游戏的规则在 `cli.py`（第二个词
是游戏词，省略用这个人的默认游戏，没有默认就先反问一句、答完补跑）。游戏清单来自注册表，
加游戏不需要改这里，也没有任何旧指令名——v0.5 起指令面只有这一套。

两条 `@filter.regex(r".+")` 的顺序是**类体里的定义顺序**：`on_default_answer` 接那句
「你要抽哪个？」的回答，必须排在 `on_choice_free_text` 之前，否则「星铁」会先被自选会话
当成名单里的一员（见 AGENTS.md「约定」）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

from .core import economy
from .core import defaults as defaults_module
from .core import sandbox as sandbox_module
from . import cli
from . import games as games_pkg
from . import updater


PLUGIN_NAME = "astrbot_plugin_game_gacha"
PLUGIN_VERSION = "1.0.0"

# `/默认游戏` 认的「清空」说法。三个都是玩家会顺口说的词，不必只认一个。
RESET_WORDS = ("重置", "清除", "取消")


async def _default_game(shell, event: AstrMessageEvent):
    """处理 `/默认游戏`：读当前值、设一个、或清空。

    Args:
        shell: 插件外壳，默认游戏表挂在它的 `defaults` 上。
        event: AstrBot 消息事件，参数从指令名之后的词里读。

    Returns:
        异步生成器，产出至多一条回复。默认游戏表或游戏清单还没就绪时产出等待提示。

    默认游戏只影响**省略游戏词**时的走向（见 `docs/ARCHITECTURE.md` 第四节），显式写了游戏就不读它。
    手动设或清之后清掉这个人的反问悬案（见 `docs/ARCHITECTURE.md` 第四节），
    不删会让到点再提醒一次「还没选」。
    """
    store = getattr(shell, "defaults", None)
    labels = shell._game_labels()
    if store is None or not labels:
        yield event.plain_result("默认游戏还没就绪，请稍后再试。")
        return

    uid, platform = shell._identity(event)
    words = event.message_str.strip().split()[1:]
    available = "、".join(labels.values())

    if not words:
        yield event.plain_result(
            f"你的默认游戏：{store.describe(uid, platform)}\n可用：{available}"
        )
        return

    word = words[0]
    if word in RESET_WORDS:
        removed = store.clear(uid, platform)
        # 手动设/清之后，之前那句「你要抽哪个？」就不该再提醒了（见 `docs/ARCHITECTURE.md` 第四节）。
        cli.drop_pending(shell, (uid, platform))
        yield event.plain_result(
            "已清除默认游戏，之后抽卡会再问一次。"
            if removed
            else "本来就没设置默认游戏。"
        )
        return

    spec = games_pkg.find_game(word)
    if spec is None or not store.set(uid, platform, spec.game_id):
        yield event.plain_result(f"没有叫「{word}」的游戏。可用：{available}")
        return
    cli.drop_pending(shell, (uid, platform))
    yield event.plain_result(
        f"已设为{spec.prefix}，之后 /单抽、/十连 不写游戏就抽它。"
    )


class GameGachaPlugin(Star):
    """插件外壳：注册指令、装载两个游戏、管每用户锁与生命周期。

    Args:
        context: AstrBot 插件上下文，交给 `Star`。
        config: 插件配置对象；为空时按空配置处理，各项取默认值。

    注册表在构造时就建好，`/抽卡帮助` 这类不碰数据的指令也要能立刻回答。
    指令方法上的 `@filter.command` 必须留在本文件：
    AstrBot 按 `handler.__module__` 找插件，定义在子模块里的装饰器会被静默跳过。
    """

    def __init__(self, context: Context, config: AstrBotConfig = None):
        """建注册表与外壳自己的状态表。

        Returns:
            无返回值。

        注册表在构造时就建好；默认游戏表要读数据目录下的 `default_game.json`，
        留到 `initialize()` 再建。锁表与反问表按用户懒建。
        """
        super().__init__(context)
        self.config = config or {}
        # 注册表在构造时就建好：`/抽卡帮助` 这类不碰数据的指令也要能立刻回答。
        # 加游戏 = 在 `games/` 下建一个自报 `GAME` 的包，这里不用动。
        self.games: dict[str, object] = games_pkg.build(self)
        # 旧 game_id → 现在的 game_id，由各游戏在 `GameSpec.legacy_ids` 里自报。
        # 存过 game_id 的两处（default_game.json 与 `history.scope_<id>`）靠它接住旧值。
        self.game_aliases: dict[str, str] = games_pkg.aliases()
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        # 每人一份的默认游戏。`initialize()` 才建：它要读数据目录下的 default_game.json。
        self.defaults: defaults_module.Defaults | None = None
        # 「你要抽哪个？」还没答的人。纯内存，60 秒有效，键是 (uid, 平台)。
        self._pending: dict[tuple[str, str], object] = {}
        # 定时刷新任务句柄（asyncio 只弱引用任务，必须持强引用）。updater 起停。
        self._refresh_task = None

    async def initialize(self) -> None:
        """按注册表逐个装载游戏，并把跨游戏的三样东西接到运行时上。

        Returns:
            无返回值。单个游戏装载失败只记日志，不抛异常。

        顺序无关紧要：两个游戏各有各的库与资源，谁装不上都不影响另一个。
        这里只做三件事：把两个奖励数值发下去、调 `load()`、把异常记下来，
        加第三个游戏不用改这里。
        """
        data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        logger.info(f"[{PLUGIN_NAME}] v{PLUGIN_VERSION} 启动")
        # 默认游戏表与两个游戏的库无关：它在 data_dir 下自己一份，方舟装不上也读得到。
        self.defaults = defaults_module.Defaults(
            data_dir / defaults_module.FILE_NAME,
            labels=self._game_labels,
            legacy=self.game_aliases,
        )
        for game_id, game in self.games.items():
            # 三样跨游戏的东西交给运行时：外壳自己、两个奖励数值。指令体一律从
            # `rt.shell` 取身份与锁，所以这个引用必须在这里绑上。
            game.shell = self
            game.signin_reward = self.signin_reward
            game.newbie_bonus = self.newbie_bonus
            try:
                await game.load(data_dir)
            except Exception as exc:  # noqa: BLE001 — 一个游戏装不上不能拖垮另一个
                logger.error(
                    f"[{PLUGIN_NAME}] {game_id} 装载失败：{type(exc).__name__}: {exc}"
                )
        # 装载完才起定时刷新：refresh 要用运行时里的数据与 state 路径。
        self._refresh_task = updater.start(self)

    # ---- 配置 ------------------------------------------------------------

    def _cfg_int(self, key: str, default: int) -> int:
        """读一个整数配置项。

        Args:
            key: 配置键名。
            default: 键缺失或值不能转成整数时返回的值。

        Returns:
            整数配置值；转换失败时返回 `default`。

        配置写坏不该让指令不可用，所以这里不抛异常。
        """
        try:
            return int(self.config.get(key, default))
        except (TypeError, ValueError):
            return default

    def _cfg_bool(self, key: str, default: bool) -> bool:
        """读一个布尔配置项。

        Args:
            key: 配置键名。
            default: 键缺失时的取值。

        Returns:
            True 表示开，False 表示关。字符串 `1`、`true`、`yes`、`on`（不分大小写、
            忽略两侧空白）算开，其余字符串算关；非字符串按 `bool()` 判。

        AstrBot 的配置面板可能把布尔写成字符串，这里一并认。
        """
        value = self.config.get(key, default)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)

    def _cfg_str(self, key: str, default: str = "") -> str:
        """读一个字符串配置项。

        Args:
            key: 配置键名。
            default: 键缺失或值为 None 时返回的串。

        Returns:
            配置值的字符串形式；空串是合法值，原样返回。

        面板给了别的类型时转成字符串再用，不报错。
        """
        value = self.config.get(key, default)
        return default if value is None else str(value)

    @property
    def signin_reward(self) -> int:
        """签到一次发的抽数。

        Returns:
            抽数；配置 `signin_reward` 缺失或写坏时取 `economy.DEFAULT_SIGNIN_REWARD`。
        """
        return self._cfg_int("signin_reward", economy.DEFAULT_SIGNIN_REWARD)

    @property
    def newbie_bonus(self) -> int:
        """首次建档送的新人礼抽数。

        Returns:
            抽数；配置 `newbie_bonus` 缺失或写坏时取 `economy.DEFAULT_NEWBIE_BONUS`。
        """
        return self._cfg_int("newbie_bonus", economy.DEFAULT_NEWBIE_BONUS)

    # ---- 身份与锁（跨游戏） ----------------------------------------------

    def _game_labels(self) -> dict[str, str]:
        """取 `game_id` → 玩家看到的游戏词，按注册顺序。

        Returns:
            字典，值是运行时的 `prefix`；运行时没有 `prefix` 时回落成 `game_id`。

        默认游戏表拿它做两件事：校验存进去的值认不认识、把值翻成人话。
        传函数而不是现成的字典，因为注册表可能变（某个游戏装不上就少一项）。
        """
        return {
            game_id: getattr(game, "prefix", game_id)
            for game_id, game in self.games.items()
        }

    @staticmethod
    def _identity(event: AstrMessageEvent) -> tuple[str, str]:
        """取 `(用户 id, 平台)`。

        Args:
            event: AstrBot 消息事件。

        Returns:
            `(uid, platform)` 二元组；平台取不到时用 `"unknown"`。

        平台必须一起参与主键：同一个号在 QQ 与别处的 id 可能相同，但那是两个人。
        """
        return event.get_sender_id(), event.get_platform_name() or "unknown"

    def _lock_for(self, uid: str, platform: str) -> asyncio.Lock:
        """取同一用户的那把抽卡锁。

        Args:
            uid: 用户 id。
            platform: 平台名，与 `uid` 一起构成主键。

        Returns:
            该用户的 `asyncio.Lock`；第一次用到时懒建一项，不预先铺满所有群成员。

        并发两次 `/单抽` 时「读余额 → 扣抽数」会交错，两边都认为够扣，
        所以同一用户的抽卡要串起来；不同用户互不阻塞。
        两个游戏共用同一个锁——同一人被两个游戏串起来无害，少一张表。
        """
        locks = getattr(self, "_locks", None)
        if locks is None:
            locks = self._locks = {}
        return locks.setdefault((uid, platform), asyncio.Lock())

    # ---- 指令 ------------------------------------------------------------
    #
    # 12 条通用命令，**名字里没有任何游戏名**：游戏写在第二个词（`/十连 星铁 …`），
    # 省略就用这个人的默认游戏。拆词、选游戏、转调都在 `cli.py`；本层只声明指令。
    # 指令名写在这里而不是业务模块，是因为 AstrBot 按函数定义所在的模块找插件。
    #

    @filter.command("抽卡帮助")
    async def cmd_help(self, event: AstrMessageEvent):
        """看通用入口与各游戏的规则说明。用法：`/抽卡帮助 [游戏]`

        Args:
            event: AstrBot 消息事件，可带一个游戏词。

        Returns:
            异步生成器，产出一条消息；写了游戏但那个游戏没装载时产出一条说明。

        指令上的 `@filter.command` 必须留在本文件：AstrBot 按 `handler.__module__` 找
        插件，定义在子模块里的装饰器会被静默跳过。
        """
        async for chunk in cli.help_command(self, event):
            yield chunk

    @filter.command("抽卡签到")
    async def cmd_sign_in(self, event: AstrMessageEvent):
        """每日签到：按注册顺序给每个游戏各领一次，拼成一条消息。用法：`/抽卡签到`

        Args:
            event: AstrBot 消息事件。

        Returns:
            异步生成器，产出**一条**合并后的消息；没有可用游戏时产出一条说明。
        """
        async for chunk in cli.sign_in_all(self, event):
            yield chunk

    @filter.command("抽卡更新")
    async def cmd_update_pools(self, event: AstrMessageEvent):
        """管理员立刻检查卡池更新并抓取。用法：`/抽卡更新 [游戏]`

        Args:
            event: AstrBot 消息事件，可带一个游戏词。

        Returns:
            异步生成器，产出一条回执；无权限、配置关了联网、
            游戏词认不出或已有一轮在跑时各产出一条说明，不启动检查。
        """
        async for chunk in cli.update_command(self, event):
            yield chunk

    @filter.command("默认游戏")
    async def cmd_default_game(self, event: AstrMessageEvent):
        """查看或设置省略游戏词时抽哪一个。用法：`/默认游戏 [方舟|星铁|重置]`

        Args:
            event: AstrBot 消息事件，第二个词是游戏词或 `重置` / `清除` / `取消`。

        Returns:
            异步生成器，产出一条回复：当前值、设置成功、已清除，或没有这个游戏词。
        """
        async for chunk in _default_game(self, event):
            yield chunk

    @filter.command("单抽")
    async def cmd_pull_single(self, event: AstrMessageEvent):
        """抽一次。用法：`/单抽 [游戏] [类别] [池名] [次数]`

        Args:
            event: AstrBot 消息事件；游戏词、类别与池名由 `cli.py` 切分。

        Returns:
            异步生成器，产出抽卡结果；定不出游戏时产出一条反问，玩家答完补跑这条指令。
        """
        async for chunk in cli.dispatch(self, event, "单抽"):
            yield chunk

    @filter.command("十连")
    async def cmd_pull_ten(self, event: AstrMessageEvent):
        """抽十次。用法：`/十连 [游戏] [类别] [池名] [次数]`

        Args:
            event: AstrBot 消息事件；游戏词、类别与池名由 `cli.py` 切分。

        Returns:
            异步生成器，产出抽卡结果；定不出游戏时产出一条反问，玩家答完补跑这条指令。
        """
        async for chunk in cli.dispatch(self, event, "十连"):
            yield chunk

    @filter.command("卡池查询")
    async def cmd_pool_query(self, event: AstrMessageEvent):
        """看正在开放的卡池、UP 名单与结束时间。用法：`/卡池查询 [游戏] [类别|全部]`

        Args:
            event: AstrBot 消息事件，可带游戏词与类别词。

        Returns:
            异步生成器，产出卡池列表；卡池数据没装载时产出带处理指引的提示。
        """
        async for chunk in cli.dispatch(self, event, "卡池查询"):
            yield chunk

    @filter.command("历史卡池")
    async def cmd_history(self, event: AstrMessageEvent):
        """看已开放的历史池，按年份翻。用法：`/历史卡池 [游戏] [年份] [类别]`

        Args:
            event: AstrBot 消息事件，可带游戏词、年份与类别词。

        Returns:
            异步生成器，产出历史池目录或某一年的池列表。
        """
        async for chunk in cli.dispatch(self, event, "历史卡池"):
            yield chunk

    @filter.command("沙盒")
    async def cmd_sandbox(self, event: AstrMessageEvent):
        """进出历史池试抽沙盒。用法：`/沙盒 [开|关|状态]`

        Args:
            event: AstrBot 消息事件，第二个词可取 `开` / `关` / `状态`；不写就切换。

        Returns:
            异步生成器，产出一条沙盒状态。
        """
        async for chunk in cli.sandbox_command(self, event):
            yield chunk

    @filter.command("仓库")
    async def cmd_warehouse(self, event: AstrMessageEvent):
        """看已获得的角色与兑换货币。用法：`/仓库 [游戏] [档位|页码]`

        Args:
            event: AstrBot 消息事件，可带游戏词与档位或页码。

        Returns:
            异步生成器，产出仓库内容；沙盒与隔离档下看的是对应的临时仓库。
        """
        async for chunk in cli.dispatch(self, event, "仓库"):
            yield chunk

    @filter.command("兑换")
    async def cmd_exchange(self, event: AstrMessageEvent):
        """用副产物换抽数或角色。用法：`/兑换 [游戏] [参数…]`

        Args:
            event: AstrBot 消息事件，参数原样交给游戏的指令体解释。

        Returns:
            异步生成器，产出兑换结果或该游戏的兑换用法。
        """
        async for chunk in cli.dispatch(self, event, "兑换"):
            yield chunk

    @filter.command("抽数修改")
    async def cmd_adjust_tickets(self, event: AstrMessageEvent):
        """管理员给成员加减抽数。用法：`/抽数修改 [游戏] <整数> [@成员] [历史]`

        Args:
            event: AstrBot 消息事件；整数可写负数，尾词 `历史` 改历史档。

        Returns:
            异步生成器，产出修改结果；非管理员时产出一条拒绝说明。
        """
        async for chunk in cli.dispatch(self, event, "抽数修改"):
            yield chunk

    @filter.command("抽卡")
    async def cmd_action(self, event: AstrMessageEvent):
        """单游戏动作入口，动作名由游戏自己认。用法：`/抽卡 [游戏] <动作> [参数…]`

        Args:
            event: AstrBot 消息事件，第二个词可能是游戏词，之后第一个词是动作名。

        Returns:
            异步生成器，产出该动作的回复；没写动作时产出该游戏的用法。
        """
        async for chunk in cli.dispatch_action(self, event):
            yield chunk

    @filter.regex(r".+")
    async def on_default_answer(self, event: AstrMessageEvent):
        """接住「你要抽哪个？」的回答（`方舟` / `星铁`，写 `game_id` 也认）。

        Args:
            event: AstrBot 消息事件。

        Returns:
            异步生成器，产出回执与补跑的原指令；没在等回答时不产出任何内容，等于放行。

        **必须定义在 `on_choice_free_text` 之前**：两条 `.+` 正则都能匹配同一条消息，
        AstrBot 按类体里的定义顺序跑处理器。这里先看到就先消费并 `stop_event()` 拦下，
        不拦会让「星铁」被自选会话当成名单里的一员再回一句。
        """
        async for chunk in cli.answer_pending(self, event):
            yield chunk

    @filter.regex(r".+")
    async def on_choice_free_text(self, event: AstrMessageEvent):
        """接住会话里的裸消息（方舟的「3 7 13」「确认」、仓库的「2」「下一页」）。

        Args:
            event: AstrBot 消息事件。

        Returns:
            异步生成器，产出会话拥有者给的回复；没有会话、消息以 `/` 开头、
            会话已超时或主人已卸载时不产出内容。

        挂在 `.+` 上是因为玩家要能直接发数字。**谁收这条消息由会话表的 `owner` 说了算
        **：写了哪个游戏就直接给它，不按注册顺序逐个问——那样两条会话同时存在时，
        先注册的会把别人的消息吃掉。
        """
        async for chunk in cli.dispatch_session(self, event):
            yield chunk

    async def terminate(self) -> None:
        """插件卸载时停掉定时刷新、各游戏的后台预热，以及还在计时的反问与会话。

        Returns:
            无返回值。

        这些任务留着会在重载后对着旧对象发消息、往后写盘，所以卸载时必须取消。
        """
        updater.stop(self)
        cli.cancel_update(self)
        cli.cancel_all_pending(self)
        cli.session_mod.cancel_all(self)
        sandbox_module.clear_all(self)
        for game in (getattr(self, "games", None) or {}).values():
            stop = getattr(game, "stop_preload", None)
            if callable(stop):
                stop()
