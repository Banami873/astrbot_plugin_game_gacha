"""星铁的运行时：装载数据、实现协议、把动作转给指令体。

与 `games/ark/runtime.py` 同形：`game_id` / `prefix` / `display_name` / `load` /
`help_text` / `action_table` / `run`，可选 `refresh` 与 `on_free_text`。`main.py` 只认
协议，按 `game_id` 取对象调用。

`run(action, event, args)` 是唯一业务入口，动作表见 `action_table()`。抽一次卡的编排
（定池 → 算一批 → 入账 → 文案与出图）在 `service.py`，本文件只做装载与转发——
方舟也是这么分的，两边的 `runtime.py` 因此能一行对一行地读。

几条与方舟不同的地方，写在这里免得后来人以为是漏了：

- **存档是自己的**：星铁写 `hsr.db`，方舟写 `ark.db`。所以建档、扣抽数、签到都不能
  借用外壳的 `_register`——那个写的是方舟的库。
- **不带词就抽限定**：`/十连 星铁` 等于 `/十连 星铁 限定`。限定池没开时回一句明确的
  提示，**不**退化到常驻或复刻。写关键词（`复刻` / `光锥` / `联动` / `常驻`）就只在
  该类里找，后面接池名、合集名或 UP 名；只写名字也行，先看限定、再放开到全部在开池。
  `choose_pool` 的四种失败原因见 `games/hsr/pools.py::choose_pool`。
- **水位按池型分桶**：角色 / 光锥 / 联动角色 / 联动光锥 / 常驻各一条，互不影响。

公开：HsrRuntime。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，
抽卡编排交给 `service.py`，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import AsyncIterator, Sequence

from astrbot.api import logger

from ...core import economy
from ...core import assets as core_assets
from ...core import settings as settings_module
from ... import font_fill
from . import commands
from . import engine
from . import help as help_module
from . import history as history_module
from . import pools as pool_module
from . import roster as roster_module
from . import service as service_module
from . import views
from .store import Store

# 出图是可选增强：缺 PIL / numpy 时整块渲染层都不该让抽卡起不来。
try:
    from .render import glue as render_glue
except Exception as _render_error:  # noqa: BLE001
    render_glue = None
    _RENDER_ERROR = f"{type(_render_error).__name__}: {_render_error}"
else:
    _RENDER_ERROR = ""

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环，也不该为了一个日志前缀
# 把外壳拖进业务模块。
_LOG = "[astrbot_plugin_game_gacha]"

# 随包资源（名册、卡池、概率参数），由 `tools/build_hsr_data.py` 生成或核对。
RESOURCE_DIR = Path(__file__).resolve().parents[2] / "resources" / "hsr"
# 字体自动补齐（font_fill.schedule）读的配置。
FONTS_JSON = RESOURCE_DIR / "ui" / "fonts.json"

# 运行时要读的三份数据，按同一层取：包内是冷启动基线，刷新写数据目录的覆盖层。
SNAPSHOT_FILES = ("pools.json", "roster.json", "pool_rules.json")
SNAPSHOT_LAYER = "snapshot"

DB_NAME = "hsr.db"


class HsrRuntime:
    """一个游戏实例：数据、规则与存档句柄。

    构造时不碰磁盘；`load()` 才读数据、建表。装载失败只把原因记在 `error` 里，插件照常启动——
    用户发指令时看到一句明确的提示，比整个插件注册失败好排查。

    Args:
        resource_dir: 随包资源目录，缺省为 `resources/hsr`。
        clock: 取当前时刻的零参函数，返回 unix 秒。测试传入固定时钟。
    """

    game_id = "hsr"
    # 玩家在参数里写的游戏词（`/十连 星铁 …`）。由 `games/hsr/__init__.py` 报给注册表。
    prefix = "星铁"
    display_name = "星穹铁道"

    def __init__(
        self,
        resource_dir: Path | str | None = None,
        *,
        clock=None,
    ):
        self.resource_dir = Path(resource_dir) if resource_dir else RESOURCE_DIR
        # 时钟可注入：卡池在不在开取决于「现在几点」，测试不能跟着真实时间走。
        self.clock = clock or (lambda: int(time.time()))
        self.store: Store | None = None
        self.roster: roster_module.Roster | None = None
        self.pools: tuple[pool_module.Pool, ...] = ()
        self.rules: engine.Rules | None = None
        self.error = ""
        # `load()` 记下的 AstrBot 数据目录（放 hsr.db、素材与刷新 state）；定时刷新用它。
        self.data_dir: Path | None = None
        # 外壳（插件）在装载前绑上来：身份与每用户锁都是跨游戏的，归它管。
        self.shell = None
        # 出图状态由 `setup_renderer` 填；默认关，测试与降级路径都不依赖渲染层。
        self.image_enabled = False
        self.renderer = None
        # 后台预热的任务句柄（asyncio 只弱引用任务，必须持强引用）。
        self._preload_task = None
        # 奖励数值由外壳从配置注入；这里给默认值，单测可以直接用。
        self.signin_reward = economy.DEFAULT_SIGNIN_REWARD
        self.newbie_bonus = economy.DEFAULT_NEWBIE_BONUS

    # ---- 数据的两层 ------------------------------------------------------

    def _baseline_layer(self) -> tuple[Path, Path, Path]:
        """包内那一层：`resources/hsr/` 下的三份数据。

        Returns:
            `(卡池, 名册, 概率参数)` 三个路径。
        """
        return tuple(self.resource_dir / name for name in SNAPSHOT_FILES)

    def _runtime_layer(self) -> tuple[Path, Path, Path]:
        """运行时刷新的落点：`<data>/assets/hsr/snapshot/` 下三份数据。

        包内 `resources/hsr/` 只作冷启动基线，重建由 `tools/build_hsr_data.py` 负责。
        运行时**不写包内**：否则每刷一次 git 工作区就脏一批，市场安装的插件目录也未必可写。

        Returns:
            `(卡池, 名册, 概率参数)` 三个路径；还没装载（无 `data_dir`）时就是包内那三个。
        """
        if self.data_dir is None:
            return self._baseline_layer()
        layer = core_assets.assets_dir(self.data_dir, self.game_id) / SNAPSHOT_LAYER
        return tuple(layer / name for name in SNAPSHOT_FILES)

    def _snapshot_layer(self) -> tuple[Path, Path, Path]:
        """读哪一层：覆盖层三份齐全、且不旧于基线，才整层用覆盖层。

        三份必须同层——新卡池配旧名册会让 id 与角色对不上，比读到旧数据更难查。
        新旧按落盘时间比：运行时刷新把三份一起写进覆盖层，谁后写谁赢；发版换了基线后
        基线更新，老用户那份旧覆盖层自然让位。

        Returns:
            `(卡池, 名册, 概率参数)` 三个读取路径。
        """
        baseline = self._baseline_layer()
        if self.data_dir is None:
            return baseline
        runtime_layer = self._runtime_layer()
        if not all(path.is_file() for path in runtime_layer):
            return baseline
        try:
            if runtime_layer[0].stat().st_mtime < baseline[0].stat().st_mtime:
                return baseline
        except OSError:
            return baseline
        return runtime_layer

    # ---- 装载 ------------------------------------------------------------

    @property
    def ready(self) -> bool:
        """数据是否齐备。缺任何一样都不许抽：半份数据抽出来的结果没人能解释。"""
        return (
            self.store is not None
            and self.roster is not None
            and self.rules is not None
            and bool(self.pools)
        )

    async def load(self, data_dir: Path | str) -> None:
        """建库并读数据。失败只记日志，不抛异常。

        `data_dir` 是 AstrBot 给插件的数据目录（放 `hsr.db`、素材、缓存与刷新出来的覆盖层）；
        包内的 `resources/hsr/` 只读，两层的选择见 `_snapshot_layer()`。

        Args:
            data_dir: 数据目录，`hsr.db` 建在这里。
        """
        try:
            store = Store(Path(data_dir) / DB_NAME)
            store.ensure_schema()
            # 先记下数据目录：读哪一层取决于覆盖层在不在、新不新。
            self.data_dir = Path(data_dir)
            pools_path, roster_path, rules_path = self._snapshot_layer()
            roster = roster_module.load_roster(roster_path)
            pools = pool_module.load_pools(pools_path)
            rules = engine.Rules.from_payload(
                json.loads(rules_path.read_text(encoding="utf-8"))
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            logger.error(
                f"{_LOG} 星铁数据装载失败：{self.error}（资源目录 {self.resource_dir}）"
            )
            return
        if not pools:
            self.error = "卡池快照里没有可用的角色活动跃迁"
            logger.error(f"{_LOG} 星铁数据装载失败：{self.error}")
            return

        self.store = store
        self.roster = roster
        self.pools = tuple(pools)
        self.rules = rules
        self.error = ""
        counts: dict[str, int] = {}
        for pool in self.pools:
            counts[pool.kind] = counts.get(pool.kind, 0) + 1
        detail = "、".join(f"{kind} {n}" for kind, n in sorted(counts.items()))
        logger.info(
            f"{_LOG} 星铁已装载：卡池 {len(self.pools)} 期（{detail}），"
            f"角色 {len(roster.characters)} 名，光锥 {len(roster.light_cones)} 件"
        )
        if render_glue is None:
            logger.warning(f"{_LOG} 星铁出图不可用，一律文字：{_RENDER_ERROR}")
            return
        render_glue.setup_renderer(self, data_dir)
        # 字体补齐是锦上添花：出图关着 / 不联网时它自己会跳过，失败也不影响装载。
        font_fill.schedule(self)

    # ---- 协议 ------------------------------------------------------------

    def _reload_data(self) -> None:
        """热重载数据面（名册、卡池、概率参数）。`hsr.db` 与渲染器不动。

        供定时刷新在写盘成功后调用。失败往上抛，由刷新层保留旧数据并报告，本方法不做半吊子回滚。
        """
        pools_path, roster_path, rules_path = self._snapshot_layer()
        roster = roster_module.load_roster(roster_path)
        pools = pool_module.load_pools(pools_path)
        rules = engine.Rules.from_payload(
            json.loads(rules_path.read_text(encoding="utf-8"))
        )
        if not pools:
            raise ValueError("卡池快照里没有可用的角色活动跃迁")
        self.roster = roster
        self.pools = tuple(pools)
        self.rules = rules
        logger.info(f"{_LOG} 星铁数据已热重载：卡池 {len(self.pools)} 期")

    async def refresh(self) -> str:
        """定时刷新的协议入口，由外壳调度器每天调用。

        实际工作与报告格式在 `games/hsr/refresh/checkpoint.py::checkpoint`；本方法只做转发，让调度器认协议而
        不认识星铁。

        Returns:
            给管理员看的一行报告。
        """
        from . import refresh as refresh_module

        summary = await refresh_module.checkpoint(self)
        # 新池到了：补一轮预热，缺的图不用等重启。补充是异步的，不拖住这条回报。
        if render_glue is not None:
            render_glue.start_preload(self)
        return summary

    def active_pools(self, now: int) -> Sequence[pool_module.Pool]:
        """现在能抽的池。

        Args:
            now: 当前时刻，unix 秒（UTC）。

        Returns:
            限时池看窗口，群星与长期开放的联动永远算在内。
        """
        return pool_module.usable_pools(self.pools, now)

    def preload_targets(
        self, now: int | None = None
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """预热用的两份 id：角色与光锥分开，当期池能出的在前。

        Args:
            now: 当前时刻（Unix 时间戳）；不给时用运行时自己的时钟。

        Returns:
            `(角色 id, 光锥 id)`，都去重；名册或规则表没装载时两份都为空。

        「这池能出谁」与抽卡共用 `engine.candidates_of` 的口径。历史池在配置里开着时才把
        能抽的那几张也加进来，关着就只下当期。
        """
        if self.roster is None or self.rules is None:
            return (), ()
        moment = self.clock() if now is None else int(now)
        characters: list[str] = []
        cones: list[str] = []
        seen: set[str] = set()

        def collect(pool) -> None:
            for item_id in engine.candidates_of(pool, self.roster, self.rules):
                if item_id in seen:
                    continue
                seen.add(item_id)
                item = self.roster.get(item_id)
                if item is None:
                    continue
                target = cones if isinstance(item, roster_module.LightCone) else characters
                target.append(item_id)

        for pool in self.active_pools(moment):
            collect(pool)
        settings = self._settings_snapshot()
        if settings is not None and settings.history_enabled:
            index = history_module.build(self.pools, moment, settings, self.game_id)
            for entry in index.entries:
                collect(entry.pool)
        return tuple(characters), tuple(cones)

    def _settings_snapshot(self):
        """读一份配置快照；外壳没绑上（单测直接塞运行时）时返回 None。"""
        shell = self.shell
        if shell is None or getattr(shell, "config", None) is None:
            return None
        try:
            return settings_module.Settings.of(shell)
        except Exception:  # noqa: BLE001 — 配置写坏只该让历史池不算数
            return None

    def stop_preload(self) -> None:
        """卸载插件时停掉卡面预热。"""
        if render_glue is not None:
            render_glue.stop_preload(self)

    def help_text(self) -> str:
        """`/抽卡帮助 星铁` 的正文。

        Returns:
            帮助文本。
        """
        settings = settings_module.Settings.of(getattr(self, "shell", None))
        return help_module.render_help(
            signin_reward=self.signin_reward,
            newbie_bonus=self.newbie_bonus,
            sandbox_ttl=settings.sandbox_ttl,
        )

    # ---- 动作表（`run` 的唯一真相源） ------------------------------------

    def action_table(self):
        """动作名 → `(event, args)` 的处理函数。

        `args` 是剥掉游戏词之后的词列表，本对象不解释。星铁独有的 `星缘相邀` 与 `常驻自选` 也在
        这张表里——它们是动作，不走通用命令。

        Returns:
            动作表字典。
        """
        return {
            "帮助": lambda event, args: commands.cmd_help(self, event, args),
            "签到": lambda event, args: commands.cmd_sign_in(self, event, args),
            "单抽": lambda event, args: service_module.pull(self, event, 1, args),
            "十连": lambda event, args: service_module.pull(self, event, 10, args),
            "卡池查询": lambda event, args: commands.cmd_pool(self, event, args),
            "仓库": lambda event, args: commands.cmd_warehouse(self, event, args),
            "兑换": lambda event, args: commands.cmd_exchange(self, event, args),
            "抽数修改": lambda event, args: commands.cmd_adjust_tickets(
                self, event, args
            ),
            "星缘相邀": lambda event, args: commands.cmd_star_invite(self, event, args),
            "常驻自选": lambda event, args: commands.cmd_standard_claim(
                self, event, args
            ),
            "历史卡池": lambda event, args: commands.cmd_history(self, event, args),
        }

    async def run(self, action: str, event, args=None) -> AsyncIterator:
        """协议入口：执行一个动作。

        Args:
            action: 动作名，取自 `action_table()`。
            event: AstrBot 消息事件。
            args: 剥掉游戏词之后的词列表。

        Yields:
            要发出去的内容。动作名不认识时 yield 一句提示。
        """
        handler = self.action_table().get(action)
        if handler is None:
            yield event.plain_result(f"{self.display_name}没有「{action}」这个动作")
            return
        async for chunk in handler(event, args):
            yield chunk

    async def on_free_text(self, event, current) -> AsyncIterator:
        """会话里的裸消息（常驻自选的序号与确认）。

        `current` 由外壳从全插件唯一的会话表里取出，并已判过本人与是否过期；这里只认
        `kind == "claim"` 的那一条。

        Args:
            event: AstrBot 消息事件。
            current: 这人当前的会话对象。

        Yields:
            要发出去的内容。
        """
        async for chunk in commands.on_free_text(self, event, current):
            yield chunk

    def register(self, event) -> str:
        """保证这个人在星铁库里已建档。

        不能用外壳的 `_register`：那个写的是方舟的 `ark.db`，两个游戏的抽数分开记（见 `docs/ARCHITECTURE.md` 第三节），
        共用建档函数会串账。

        Args:
            event: AstrBot 消息事件，用来取 `(uid, platform)`。

        Returns:
            新人礼提示，调用方拼在回复末尾；已存在或未就绪时返回空串。
        """
        if self.store is None:
            return ""
        uid, platform = self.shell._identity(event)
        result = economy.ensure_user(
            self.store, uid, platform, bonus=self.newbie_bonus
        )
        if not result.created:
            return ""
        return "\n" + views.render_newbie_notice(result.bonus)

    async def pull(self, game, event, times: int, args=None) -> AsyncIterator:
        """抽 `times` 次，转给 `games/hsr/service.py`。

        Args:
            game: 插件外壳。装载时已绑过同一个引用，这里再绑一次是为了让「拿假外壳顶替插件」的
                测试也能走通。
            event: AstrBot 消息事件。
            times: 这次抽几抽（单抽 1、十连 10）。
            args: 剥掉游戏词之后的词列表。

        Yields:
            要发出去的内容。

        新代码走 `run("单抽"/"十连", …)`，本方法保留给测试与内部调用。
        """
        if game is not None:
            self.shell = game
        async for chunk in service_module.pull(self, event, times, args):
            yield chunk
