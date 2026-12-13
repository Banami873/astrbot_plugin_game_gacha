"""方舟的运行时：数据、规则表、存档句柄与出图组件，加上协议。

与 `games/hsr/service.py` 的 `HsrRuntime` 同形状（`docs/adr/0002-runtime-protocol.md`：`game_id` / `prefix` /
`display_name` / `load` / `help_text` / `run`，可选 `refresh`）。`main.py` 从「认识方舟
的每个字段」变成「按 `game_id` 取对象、按协议调用」，加第三个游戏时外壳不用再改。

`run(action, event, args)` 是唯一业务入口：动作表见 `action_table()`，参数原样转给
`games/ark/commands.py`。`pull` / `active_pools` 不再是协议成员，留着是因为测试和
定时刷新还在用（`active_pools` 给刷新核对在开池，`pull` 是旧调用路径）。

**外壳引用**：身份、每用户锁、配置项是跨游戏的，留在插件上；本对象持一个 `shell` 指针
按需取（`rt.shell._identity` / `rt.shell._lock_for`）。反过来，外壳只认 `self.ark` 一个
入口，不再有 `self.store` / `self.snapshot` 这些名字——那正是上一轮「改了导入却没人发现」
的地方。

**装载顺序不能换**：名单先套到卡池上（池名与类别以 PRTS 为准，见「数据双源与降级」），限定索引再从卡池
骨架推；反过来会得到一份没有池名的快照，而限定范围是从骨架推的，缺了它庆典池会把
2019 年的限定干员也放进来。

公开：不带下划线的顶层函数与类。不做什么：不 import 另一个游戏的包，不重写 `core/` 的通用数学，仓库与抽卡的顺序交给 `app/`。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import AsyncIterator, Sequence

from astrbot.api import logger

from ...core import assets as assets_module
from ...core import economy
from ...core import pity as pity_module
from ...core import settings as settings_module
from ...core import store as store_module
from ... import font_fill
from . import banners as banner_module
from . import commands as ark_commands
from . import debut as debut_module
from . import engine as ark_engine
from . import history as history_module
from . import limited as limited_module
from . import pools as pool_module
from . import roster as roster_module
from . import service as ark_service
from .help import render_help
from .render import glue as render_glue
from .store import Store
from .views import render_newbie_notice

# 与 `main.PLUGIN_NAME` 同值。模块不反向 import main——那会成环，也不该为了一个日志前缀
# 把外壳拖进业务模块。
_LOG = "[astrbot_plugin_game_gacha]"

DB_NAME = "ark.db"
# 1.0 之前的存档文件名。它只管方舟的账，但名字像全局的，改名时留一条：
# 装载发现新文件不在、旧文件在，就把旧文件认过来（见 `core.store.adopt_legacy_db`）。
LEGACY_DB_NAME = "gacha.db"

PLUGIN_DIR = Path(__file__).resolve().parents[2]
# 方舟资源收在 resources/ark/ 下（与 hsr 同层），不再散在 resources 根目录。
RESOURCE_DIR = PLUGIN_DIR / "resources" / "ark"
SNAPSHOT_DIR = RESOURCE_DIR / "snapshot"
SNAPSHOT_PATH = SNAPSHOT_DIR / "gacha_table.json"
CHAR_SNAPSHOT_PATH = SNAPSHOT_DIR / "characters.json"
BANNER_SNAPSHOT_PATH = SNAPSHOT_DIR / "banners.json"
RULES_PATH = RESOURCE_DIR / "pool_rules.json"
PITY_RULES_PATH = RESOURCE_DIR / "pity_groups.json"
LIMITS_PATH = RESOURCE_DIR / "limits.json"
# 字体自动补齐（font_fill.schedule）读的配置。缺文件时按 sources 里填的地址下载。
FONTS_JSON = RESOURCE_DIR / "fonts" / "fonts.json"


class ArkRuntime:
    """方舟的运行时：数据、规则表、存档句柄与出图组件，外加协议实现。

    Args:
        shell: 插件外壳。身份、每用户锁、配置项是跨游戏的，留在外壳上；本对象持一个指针
            按需取（`shell._identity` / `shell._lock_for`）。

    构造时不碰磁盘，字段一律给「空但可用」的默认值——测试只塞 `store` 与 `snapshot` 就能
    驱动指令，不会因为少一个属性变成 AttributeError。`load()` 才读数据、建表、起预热。

    外壳只认一个入口对象，不再有 `self.store` / `self.snapshot` 这些名字，那正是上一轮
    「改了导入却没人发现」的地方。
    """

    game_id = "ark"
    # 玩家在参数里写的游戏词（`/十连 方舟 …`）。由 `games/ark/__init__.py` 报给注册表。
    prefix = "方舟"
    display_name = "明日方舟"

    def __init__(self, shell=None):
        """建一个空实例。

        Args:
            shell: 插件外壳；测试可以传 None，需要身份时再绑。
        """
        self.shell = shell

        # 装载结果。`store` 在 `load()` 里建，其余在装到之前保持空值。
        self.store: Store | None = None
        # AstrBot 数据目录（放 ark.db 与刷新 state），`load()` 记下，定时刷新用它。
        self.data_dir: Path | None = None
        self.snapshot: pool_module.Snapshot | None = None
        self.roster: roster_module.Roster | None = None
        self.banners: banner_module.BannerBook = banner_module.BannerBook({})
        self.debut = debut_module.DebutIndex(permanent={}, any_pool={})
        self.limited: limited_module.LimitedIndex = limited_module.LimitedIndex()
        self.discounts: limited_module.DiscountBoard = limited_module.DiscountBoard()
        self.category_map: dict[str, tuple[str, ...]] = dict(
            pool_module.FALLBACK_CATEGORY_MAP
        )
        self.unimplemented: frozenset[str] = pool_module.DEFAULT_UNIMPLEMENTED
        self.channel_rules: pool_module.ChannelRules = pool_module.ChannelRules(
            dict(pool_module.DEFAULT_CHANNEL_MAP),
            dict(pool_module.DEFAULT_CHANNEL_BY_RULE_TYPE),
        )
        self.pity_groups: pity_module.PityGroups = pity_module.PityGroups()
        self.up_rules = pool_module.UpShareRules({})
        self.select_rules = pool_module.SelectRules()
        self.reward_rules = pool_module.LimitedRewardRules()
        self.pick_rules: dict[str, pool_module.PickRule] = {}
        self._load_error = ""
        self._roster_error = ""

        # 自选的多轮会话不在这里：全插件只有一张会话表（`core/session.py`），挂在
        # 外壳上。落库会让「预览过但没确认」变成半个状态，而「自选池」要求「提交即锁定」
        # ——不存在「选了一半」这种存法。

        # 出图三件：素材/绘制器、立绘缓存、开关。关掉出图时三者都不建，
        # 连 PIL 都不 import——素材与字体也就不会被加载。
        self.renderer = None
        self.portraits = None
        self.image_enabled = False
        self._preload_task = None

        # 奖励数值由外壳从配置注入（`initialize` 里覆盖）；这里给默认值，单测可以直接用。
        self.signin_reward = economy.DEFAULT_SIGNIN_REWARD
        self.newbie_bonus = economy.DEFAULT_NEWBIE_BONUS

    # ---- 装载 ------------------------------------------------------------

    @property
    def ready(self) -> bool:
        """数据齐不齐。

        Returns:
            存档句柄、卡池快照、干员名册三者齐备时返回 True。缺一样都不许抽——半份数据抽出来的
            结果没人能解释。
        """
        return (
            self.store is not None
            and self.snapshot is not None
            and self.roster is not None
        )

    async def load(self, data_dir: Path | str) -> None:
        """建库并装载快照、名册、降价表，最后起出图预热。

        Args:
            data_dir: AstrBot 给插件的数据目录，放 `ark.db`、素材与缓存。

        `data_dir` 是可写的运行状态，快照与规则表从插件目录的 `resources/` 读，两者刻意分开。
        快照或名册缺失、损坏只记错误不抛：插件仍然要能加载，用户发指令时看到一句明确的提示，
        比整个插件注册失败要好排查。
        """
        data_dir = Path(data_dir)
        self.data_dir = data_dir
        db_path = data_dir / DB_NAME
        if store_module.adopt_legacy_db(db_path, data_dir / LEGACY_DB_NAME):
            logger.info(f"{_LOG} 旧存档 {LEGACY_DB_NAME} 已改名为 {DB_NAME}")
        self.store = Store(db_path)
        self.store.ensure_schema()
        self._load_rules()
        self._load_snapshot()
        self._load_roster()
        self._load_discounts()
        render_glue.setup_renderer(self, data_dir)
        # 字体补齐是锦上添花：出图关着 / 不联网时它自己会跳过，失败也不影响装载。
        font_fill.schedule(self)

    def _load_rules(self) -> None:
        """读规则表：类别映射、未实现池型、通道映射、水位分组、UP 份额、选调、限定奖励、自选规则。

        漏配不抛异常，但会退回默认值并记一条 warning——静默按标准寻访抽出来的池子看着正常，
        实际是错的。
        """
        self.category_map = pool_module.load_category_map(RULES_PATH)
        self.unimplemented = pool_module.load_unimplemented_types(RULES_PATH)
        self.channel_rules = pool_module.load_channel_map(RULES_PATH)
        missing = self.channel_rules.categories_missing(self.category_map)
        if missing:
            # 漏配不会崩，但会静默按标准寻访抽——抽出来的池子看着正常，其实是错的。
            logger.warning(f"{_LOG} 类别 {missing} 没有配基础池，将按标准寻访处理")
        self.pity_groups = pity_module.load_pity_groups(PITY_RULES_PATH)
        self.up_rules = pool_module.load_up_share(RULES_PATH)
        self.select_rules = pool_module.load_select_rules(RULES_PATH)
        self.reward_rules = pool_module.load_limited_rewards(RULES_PATH)
        self.pick_rules = pool_module.load_pick_rules(RULES_PATH)

    def _runtime_layer(self) -> tuple[Path, Path, Path]:
        """运行时刷新的落点：`<data>/assets/ark/snapshot/` 下三份快照。

        包内 `resources/ark/snapshot/` 只作冷启动基线，重建由 `tools/build_data.py` 与
        refresh 的 CLI 负责。运行时**不写包内**：否则每刷一次 git 工作区就脏一批，
        市场安装的插件目录也未必可写。

        Returns:
            `(骨架, 干员, 名单)` 三个路径，目录不保证已存在。
        """
        if self.data_dir is None:
            return SNAPSHOT_PATH, CHAR_SNAPSHOT_PATH, BANNER_SNAPSHOT_PATH
        layer = assets_module.assets_dir(self.data_dir, self.game_id) / "snapshot"
        return (
            layer / SNAPSHOT_PATH.name,
            layer / CHAR_SNAPSHOT_PATH.name,
            layer / BANNER_SNAPSHOT_PATH.name,
        )

    def _runtime_limits_path(self) -> Path:
        """降价表的落点：`<data>/assets/ark/limits.json`。

        包内 `resources/ark/limits.json` 只作冷启动基线，由 `tools/build_limits.py` 重建。
        运行时刷新**不写包内**，理由与快照相同：插件目录未必可写，写进去还会让 git 工作区变脏。

        Returns:
            数据目录下的路径，目录不保证已存在。
        """
        if self.data_dir is None:
            return LIMITS_PATH
        return assets_module.assets_dir(self.data_dir, self.game_id) / LIMITS_PATH.name

    def _limits_layer(self) -> Path:
        """读哪一份降价表：数据目录那份不旧于基线时用它，否则用包内基线。

        与快照同一套取舍：发版换了基线后，老用户那份旧覆盖层自然让位；单份文件不必像快照
        那样整层判断，缺了或旧了就退回基线。

        Returns:
            降价表路径。
        """
        if self.data_dir is None:
            return LIMITS_PATH
        layer = self._runtime_limits_path()
        if not layer.is_file():
            return LIMITS_PATH
        try:
            if layer.stat().st_mtime < LIMITS_PATH.stat().st_mtime:
                return LIMITS_PATH
        except OSError:
            return LIMITS_PATH
        return layer

    def _snapshot_layer(self) -> tuple[Path, Path, Path]:
        """读哪一层快照：覆盖层三份齐全、且不旧于基线，才整层用覆盖层。

        三份必须同层——新骨架配旧名单会让池名与干员对不上，比读到旧数据更难查。
        新旧按落盘时间比：运行时刷新把三份一起写进覆盖层，谁后写谁赢；发版换了基线后
        基线更新，老用户那份旧覆盖层自然让位。

        Returns:
            `(骨架, 干员, 名单)` 三个读取路径。
        """
        baseline = (SNAPSHOT_PATH, CHAR_SNAPSHOT_PATH, BANNER_SNAPSHOT_PATH)
        runtime_layer = self._runtime_layer()
        if not all(path.is_file() for path in runtime_layer):
            return baseline
        try:
            if runtime_layer[0].stat().st_mtime < baseline[0].stat().st_mtime:
                return baseline
        except OSError:
            return baseline
        return runtime_layer

    def _load_snapshot(self) -> None:
        # 名单先装、再套到卡池上：池名与类别都以 PRTS 为准，没名单的池保持原样。
        """装载卡池快照、名单、入池时点与限定索引。

        顺序不能换：名单先套到卡池上（池名与类别以 PRTS 为准），入池时点与限定索引再从卡池
        骨架推。反过来会得到一份没有池名的快照，而限定范围是从骨架推的，缺了它庆典池会把
        2019 年的限定干员也放进来。
        """
        gacha_path, _char_path, banner_path = self._snapshot_layer()
        self.banners = banner_module.load_banners(banner_path)
        try:
            self.snapshot = pool_module.load_snapshot(
                gacha_path, self.category_map, self.unimplemented
            )
        except FileNotFoundError:
            self._load_error = f"卡池快照不存在：{gacha_path.name}"
            logger.error(f"{_LOG} {self._load_error}")
            return
        except ValueError as exc:
            self._load_error = f"卡池快照解析失败：{exc}"
            logger.error(f"{_LOG} {self._load_error}")
            return

        self.snapshot = self.banners.apply(self.snapshot)
        # 干员入池时点：名单与卡池都在才建得出，热重载重走本方法会一起刷新。
        self.debut = debut_module.build(self.banners, self.snapshot)
        # 限定池的 6★ 范围（同系列 + 已解限）由官方骨架自己就能推出来，不依赖 PRTS。
        self.limited = limited_module.build_index(self.snapshot.pools)
        logger.info(
            f"{_LOG} 已装载 {len(self.snapshot.pools)} 个卡池，"
            f"快照时间 {self.snapshot.fetched_text()}，"
            f"名单 {len(self.banners)} 条（{self.banners.fetched_text() or '时间未知'}），"
            f"限定干员 {len(self.limited)} 名"
        )
        unmapped = self.pity_groups.unmapped_rule_types(
            pool.rule_type for pool in self.snapshot.pools
        )
        if unmapped:
            # 未登记的池型会落到共享组：不会崩，但「限定池结束清零」这类规则对它失效。
            logger.warning(
                f"{_LOG} 池型 {unmapped} 没配水位分组，"
                f"将并入默认组 {self.pity_groups.default_key}"
            )

    def _load_roster(self) -> None:
        # 干员字典与卡池快照分开装载：缺了干员表只是不能抽卡，查询仍然可用。
        """装载干员字典。

        干员表与卡池快照分开装载：缺了干员表只是不能抽卡，查询仍然可用。
        """
        _gacha_path, char_path, _banner_path = self._snapshot_layer()
        try:
            self.roster = roster_module.load_roster(char_path)
        except FileNotFoundError:
            self._roster_error = f"干员数据不存在：{char_path.name}"
            logger.error(f"{_LOG} {self._roster_error}")
            return
        except ValueError as exc:
            self._roster_error = f"干员数据解析失败：{exc}"
            logger.error(f"{_LOG} {self._roster_error}")
            return
        logger.info(f"{_LOG} 已装载 {len(self.roster)} 名可抽取干员")

    def _load_discounts(self) -> None:
        # 200 档兑换要知道「往期限定从哪天起降价」，这份表由 tools/build_limits.py 生成，
        # 运行时刷新写到数据目录。读不出来只影响这一档：200 档会明说换不了，75 与 300 照常。
        """装载往期限定的降价表，供 200 档契约兑换使用。

        这份表由 `tools/build_limits.py` 生成，运行时刷新改写数据目录那份。读不出来只影响
        200 档：该档会明说换不了，75 与 300 档照常。
        """
        path = self._limits_layer()
        self.discounts = limited_module.load_discounts(path)
        if len(self.discounts):
            logger.info(
                f"{_LOG} 已装载往期限定降价表 {len(self.discounts)} 条"
                f"（{self.discounts.generated_at or '时间未知'}）"
            )
        else:
            logger.warning(f"{_LOG} 没有读到 {path.name}，200 档契约兑换不可用")

    # ---- 协议 ------------------------------------------------------------

    def active_pools(self, now: int) -> Sequence[pool_module.Pool]:
        """当前在开的池。

        Args:
            now: 当前时刻（Unix 时间戳）。

        Returns:
            在开池的元组；快照没装载时返回空序列，不抛异常。
        """
        if self.snapshot is None:
            return ()
        return tuple(self.snapshot.active(now))

    def preload_targets(self, now: int | None = None) -> tuple[str, ...]:
        """预热用的一串干员 id：当期池能出的在前，历史池按配置跟在后面。

        Args:
            now: 当前时刻（Unix 时间戳）；不给时取本机时间。

        Returns:
            去重后的干员 id 元组；名册没装载时返回空元组。

        只收「可能被抽到」的人：当期所有在开池各星级的候选；历史池在配置里开着时才把
        「能抽的那几张」（`scope_list` 的名单或全部）也加进来，关着就只下当期。每个池按
        6★ 到 3★ 排，玩家最在意的先就位。
        """
        if self.roster is None:
            return ()
        moment = int(time.time()) if now is None else int(now)
        order: list[str] = []
        seen: set[str] = set()
        for pool in self.active_pools(moment):
            self._collect_pool_ids(order, seen, pool, as_of=0)
        settings = self._settings_snapshot()
        if settings is not None and settings.history_enabled:
            index = history_module.build(
                self.snapshot, self.banners, moment, settings, self.game_id
            )
            for entry in index.entries:
                self._collect_pool_ids(
                    order, seen, entry.pool, as_of=entry.pool.open_time
                )
        return tuple(order)

    def _collect_pool_ids(
        self, order: list[str], seen: set[str], pool, *, as_of: int
    ) -> None:
        """把一个池各星级的候选按 6★→3★ 加进 `order`，已经在里面的跳过。

        Args:
            order: 累积的 id 顺序。
            seen: 已经收过的 id。
            pool: 池对象。
            as_of: 历史池的开池时刻；当期池传 0。
        """
        channels = self.channel_rules.for_pool(pool)
        if as_of and self.snapshot is not None:
            # 中坚池上线前，后来归入中坚的老干员当时还在标准池，先还原通道再裁。
            channels = debut_module.channels_at(channels, pool, self.snapshot)
        pool_scope = ark_service.scope(self.limited, self.banners, pool)
        for star in (6, 5, 4, 3):
            for character in ark_engine.candidates(
                self.roster,
                pool,
                star,
                channels=channels,
                scope=pool_scope,
                as_of=as_of if self.debut is not None else 0,
                index=self.debut,
            ):
                if character.char_id in seen:
                    continue
                seen.add(character.char_id)
                order.append(character.char_id)

    def _settings_snapshot(self):
        """读一份配置快照；外壳没绑上（单测直接塞运行时）时返回 None。"""
        shell = self.shell
        if shell is None or getattr(shell, "config", None) is None:
            return None
        try:
            return settings_module.Settings.of(shell)
        except Exception:  # noqa: BLE001 — 配置写坏只该让历史池不算数
            return None

    def help_text(self) -> str:
        """帮助文案。

        Returns:
            帮助正文，含签到、新人礼与沙盒时长的当前值。
        """
        settings = settings_module.Settings.of(getattr(self, "shell", None))
        return render_help(
            signin_reward=self.signin_reward,
            newbie_bonus=self.newbie_bonus,
            sandbox_ttl=settings.sandbox_ttl,
        )

    async def pull(self, game, event, times: int, args=None) -> AsyncIterator:
        """抽 `times` 次，转给 `games/ark/commands.py`。

        Args:
            game: 外壳。本对象构造时已拿到同一引用，这里再绑一次是为了让「用假的 runtime 顶替
                方舟」的测试也能走通；传 None 表示保留原引用。
            event: AstrBot 消息事件。
            times: 抽数。
            args: 剥掉游戏词之后的词列表；None 表示从消息里自己切。

        Returns:
            异步生成器，产出要发回的消息片段。

        新代码走 `run("单抽"/"十连", …)`，本方法保留给测试与内部调用。
        """
        if game is not None:
            self.shell = game
        async for chunk in ark_commands.pull(self, event, times, args):
            yield chunk

    # ---- 动作表（`run` 的唯一真相源） ------------------------------------

    def action_table(self):
        """动作名 → `(event, args)` 的出生成器函数。

        Returns:
            动作名到处理函数的映射。加动作只改这张表；`cli.py` 没有兜底，缺了它玩家发
            `/抽卡帮助` 时才会 `AttributeError`。

        `args` 是剥掉游戏词之后的词列表，本对象不解释；None 表示从消息里自己切（旧调用方式，
        兼容别名与旧测试还在用）。
        """
        return {
            "帮助": lambda event, args: ark_commands.cmd_help(self, event, args),
            "签到": lambda event, args: ark_commands.cmd_sign_in(self, event, args),
            "单抽": lambda event, args: ark_commands.pull(self, event, 1, args),
            "十连": lambda event, args: ark_commands.pull(self, event, 10, args),
            "卡池查询": lambda event, args: ark_commands.cmd_pool_query(self, event, args),
            "仓库": lambda event, args: ark_commands.cmd_inventory(self, event, args),
            "兑换": lambda event, args: ark_commands.cmd_contract_exchange(
                self, event, args
            ),
            "抽数修改": lambda event, args: ark_commands.cmd_adjust_tickets(
                self, event, args
            ),
            "自选": lambda event, args: ark_commands.cmd_choice(self, event, args),
            "历史卡池": lambda event, args: ark_commands.cmd_history(self, event, args),
        }

    async def run(self, action: str, event, args=None) -> AsyncIterator:
        """执行一个动作。

        Args:
            action: 动作名，取自 `action_table()`。
            event: AstrBot 消息事件。
            args: 剥掉游戏词之后的词列表；None 表示从消息里自己切。

        Returns:
            异步生成器，产出要发回的消息片段。动作名不在表里时产出一句「没有这个动作」。

        未就绪的文案由各动作自己给，方舟分「卡池没加载」与「干员表没加载」两种，这里不抢答
        ——那两句都带着该执行哪个脚本的指引。
        """
        handler = self.action_table().get(action)
        if handler is None:
            yield event.plain_result(f"{self.display_name}没有「{action}」这个动作")
            return
        async for chunk in handler(event, args):
            yield chunk

    async def on_free_text(self, event, current) -> AsyncIterator:
        """自选会话的裸消息入口。

        Args:
            event: AstrBot 消息事件。
            current: 会话表里取出的那一项，外壳已判过「本人的、未过期的」。

        Returns:
            异步生成器，产出要发回的消息片段。

        这里只认方舟自己的语义。星铁的会话表项指不到方舟，不会走到这。
        """
        async for chunk in ark_commands.on_choice_free_text(self, event, current):
            yield chunk

    async def refresh(self) -> str:
        """检查官方表与 PRTS 有没有更新，有则重建数据并热重载。

        Returns:
            一句结果说明；未装载时返回「方舟尚未装载，跳过刷新」。

        每天定时由外壳调度器调用。抓取是阻塞 IO，丢进线程跑，事件循环不许被网络请求冻结。
        实现（ETag 快查、全量重建、热重载编排）见 `games/ark/refresh/checkpoint.py`。
        """
        import asyncio

        from . import refresh as refresh_module

        if self.data_dir is None:
            return "方舟尚未装载，跳过刷新"

        def reload_data() -> None:
            # 顺序不能换：名单先套卡池（见 `_load_snapshot` 的注释）。
            """热重载入口：按装载顺序重读卡池快照与干员表。"""
            self._load_snapshot()
            self._load_roster()

        gacha_path, char_path, banner_path = self._runtime_layer()
        summary = await asyncio.to_thread(
            refresh_module.refresh_checkpoint,
            self.data_dir,
            gacha_path,
            char_path,
            banner_path,
            limits_path=self._runtime_limits_path(),
            reload_data=reload_data,
            reload_discounts=self._load_discounts,
        )
        # 新池、新干员到了：补一轮预热，缺的图不用等重启。补充是异步的，不拖住这条回报。
        render_glue.start_preload(self)
        return summary

    # ---- 外壳替身 --------------------------------------------------------

    def _register(self, event) -> str:
        """保证用户已建档，返回要追加到回复里的新人礼提示。

        Args:
            event: AstrBot 消息事件，用来取身份。

        Returns:
            已建档时返回空串；新建档时返回带前导换行的提示——各指令都是「正文 + 提示」直接拼，
            正文末行（可能是 UP 名单）不能和提示黏成一行。

        放在运行时而不是外壳：它写的是方舟的 `ark.db`、拼的是方舟的新手文案。外壳不该为了
        别的游戏反向依赖这张表，星铁有自己的建档入口。
        """
        if self.store is None:
            return ""
        uid, platform = self.shell._identity(event)
        result = economy.ensure_user(
            self.store, uid, platform, bonus=self.newbie_bonus
        )
        if not result.created:
            return ""
        return "\n" + render_newbie_notice(result.bonus)

    def _not_ready_text(self) -> str:
        """数据没就绪时回给玩家什么。

        Returns:
            一段带处理指引的文案，区分「卡池没加载」与「干员表没加载」，便于对症处理。
        """
        if self.snapshot is None:
            reason = self._load_error or "未知原因"
            return (
                f"卡池数据未就绪：{reason}\n"
                "请管理员在 AstrBot 根目录执行：\n"
                ".venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_data.py"
            )
        reason = self._roster_error or "未知原因"
        return (
            f"干员数据未就绪：{reason}\n"
            "请管理员在 AstrBot 根目录执行：\n"
            ".venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_data.py"
        )

    def stop_preload(self) -> None:
        """插件卸载时停掉立绘预热。

        线程没法强杀，先置停止标志再取消任务：`ensure_many` 在每张图之间检查标志，最多再等
        一次请求（1 秒）就退出，不会拖着插件重载。
        """
        if self.portraits is not None:
            self.portraits.stop()
        task = self._preload_task
        if task is not None and not task.done():
            task.cancel()
