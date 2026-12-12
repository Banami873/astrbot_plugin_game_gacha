"""测试用的模块加载器。

插件的 `core/` 与 `games/` 是相对导入的包（`from .games.ark import pools`），直接
`import core` 会与 AstrBot 进程里其它同名模块撞车。测试改成按文件路径独立加载，
每个模块在进程里只有一份，且不受 `sys.path` 顺序影响。

例外是 `games/ark/engine.py`：它要 `from ...core import engine`，路径加载没有包
上下文，相对导入会失败，只能按 `data.plugins.<插件名>` 整包导入。两种方式不能在同一个
用例里混用同一份类——包导入拿到的 `Character` 和路径加载的不是同一个类，
`isinstance` 与 `==` 会失效，所以新写的用例一律走包导入。
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

PLUGIN_DIR = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parents[4]


def load_module(module_name: str, path: Path) -> ModuleType:
    """按路径加载并缓存一个模块，模块名带前缀避免与真实包冲突。"""
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载 {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def package_module(dotted: str) -> ModuleType:
    """按包导入插件内的模块，`dotted` 是相对插件目录的点分路径。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(f"data.plugins.astrbot_plugin_game_gacha.{dotted}")


@pytest.fixture(scope="session")
def pools_mod(pools_pkg) -> ModuleType:
    """旧夹具名，等价于 `pools_pkg`。

    `pools.py` 要 `from ...core.pool import PoolBase`，路径加载没有包上下文，只能整包导入，
    于是两者拿到的是同一份模块。保留这个名字是因为 test_pools / test_views 用了它。
    """
    return pools_pkg


@pytest.fixture(scope="session")
def store_mod() -> ModuleType:
    return package_module("games.ark.store")


@pytest.fixture(scope="session")
def economy_mod() -> ModuleType:
    """抽数经济。它在模块层读 `config_spec`，只能整包导入——路径加载没有包上下文。"""
    return package_module("core.economy")


@pytest.fixture()
def store(store_mod, tmp_path):
    """一个建好表、指向临时文件的 Store。每个用例一份干净的库。"""
    instance = store_mod.Store(tmp_path / "ark.db")
    instance.ensure_schema()
    return instance


@pytest.fixture()
def pool(pools_pkg):
    """一个永不过期的常驻测试池。抽卡、出图的用例共用同一份。"""
    return pools_pkg.Pool(
        pool_id="NORM_TEST",
        rule_type="NORMAL",
        open_time=0,
        end_time=4102444800,  # 2100-01-01
        category="常驻",
        name="测试池",
    )


@pytest.fixture(scope="session")
def views_mod() -> ModuleType:
    return load_module(
        "gacha_under_test_views", PLUGIN_DIR / "games" / "ark" / "views.py"
    )


@pytest.fixture(scope="session")
def build_data_mod() -> ModuleType:
    """方舟抓取库。原 `tools/build_data.py` 的主体自 v0.3.1 起移到这里（工具只剩
    命令行薄壳），测试跟着指向唯一实现。"""
    return package_module("games.ark.refresh")


@pytest.fixture(scope="session")
def build_limits_mod() -> ModuleType:
    """200 档降价表的生成逻辑。原 `tools/build_limits.py` 的主体并入抓取库的
    `refresh/limits.py`（包里没再往 `__init__` 转发），测试拿它核对仓库里的
    `limits.json` 是否过期。"""
    return package_module("games.ark.refresh.limits")


@pytest.fixture(scope="session")
def net_mod() -> ModuleType:
    """两游戏共用的网络层。

    用例替换 `net_mod.urllib.request.urlopen` 来伪造响应；抓取模块自己不再持有
    `urllib.request`，替换这里才拦得住请求。
    """
    return package_module("core.net")


@pytest.fixture(scope="session")
def plugin_dir() -> Path:
    return PLUGIN_DIR


# ---- 03 起的用例统一走包导入 ----------------------------------------------


@pytest.fixture(scope="session")
def pkg():
    """把 `package_module` 交给用例，方便按名字取模块。"""
    return package_module


@pytest.fixture()
def make_ark_plugin(pkg):
    """造「外壳 + 方舟 runtime」的最小组合，字段往 runtime 上塞。

    方舟的字段整体搬进了 `games/ark/runtime.py`。用例若还往插件实例上塞
    `store` / `snapshot`，模拟的就是一个不再存在的形状——接错线也不会红，所以这里
    统一往运行时的注册表项上塞。

    外壳只给四样：`config`（配置项）、`_locks`（每用户锁）、`games`（注册表），以及
    注册表里那一项方舟。真插件由 `games.build()` 填这张表，这里只放方舟——用例驱动
    的都是方舟指令，多放一个星铁只会让「打到哪个游戏」变模糊。
    """

    def build(**fields):
        main_mod = pkg("main")
        plugin = main_mod.GameGachaPlugin.__new__(main_mod.GameGachaPlugin)
        plugin.config = {}
        plugin._locks = {}
        runtime = pkg("games.ark.runtime").ArkRuntime(plugin)
        plugin.games = {"ark": runtime}
        for name, value in fields.items():
            setattr(runtime, name, value)
        return plugin

    return build


@pytest.fixture(scope="session")
def core_engine_mod() -> ModuleType:
    return package_module("core.engine")


@pytest.fixture(scope="session")
def session_mod() -> ModuleType:
    """会话表：单会话、超时、按 owner 投递。"""
    return package_module("core.session")


@pytest.fixture(scope="session")
def cli() -> ModuleType:
    """外壳的转调层：`dispatch_session` 与反问。"""
    return package_module("cli")


@pytest.fixture(scope="session")
def pools_pkg() -> ModuleType:
    return package_module("games.ark.pools")


@pytest.fixture(scope="session")
def characters_mod() -> ModuleType:
    return package_module("games.ark.roster")


@pytest.fixture(scope="session")
def pity_mod() -> ModuleType:
    return package_module("core.pity")


@pytest.fixture(scope="session")
def ark_engine_mod() -> ModuleType:
    return package_module("games.ark.engine")


@pytest.fixture(scope="session")
def banners_mod() -> ModuleType:
    return package_module("games.ark.banners")


@pytest.fixture(scope="session")
def limited_mod() -> ModuleType:
    """限定寻访的系列、解限期与 5 倍名单。"""
    return package_module("games.ark.limited")


@pytest.fixture(scope="session")
def select_mod() -> ModuleType:
    """常驻/中坚选调：阈值 + UP 名单 → 这一抽的 6★ 该不该锁定。"""
    return package_module("games.ark.select")


@pytest.fixture(scope="session")
def linkage_mod() -> ModuleType:
    """联动保底：`linkageParam` → 两代规则、阈值与锁定目标。"""
    return package_module("games.ark.linkage")


@pytest.fixture(scope="session")
def exchange_mod() -> ModuleType:
    """契约兑换三档：档位解析、候选组装与名字解析。"""
    return package_module("games.ark.exchange")


@pytest.fixture(scope="session")
def warehouse_mod() -> ModuleType:
    """潜能仓库的排序与分页。"""
    return package_module("games.ark.warehouse")


@pytest.fixture(scope="session")
def choice_mod() -> ModuleType:
    """自选池：范围、名额、份额与「名字或序号」的解析。"""
    return package_module("games.ark.choice")


@pytest.fixture(scope="session")
def render_mod() -> ModuleType:
    """出图包：Assets / PortraitStore / Renderer / CardItem。"""
    return package_module("games.ark.render")


@pytest.fixture(scope="session")
def layout_mod() -> ModuleType:
    """出图的元素表：几何断言的唯一来源。"""
    return package_module("games.ark.render.layout")


@pytest.fixture(scope="session")
def assets_mod() -> ModuleType:
    return package_module("games.ark.render.assets")


@pytest.fixture(scope="session")
def portraits_mod() -> ModuleType:
    return package_module("games.ark.render.portraits")


@pytest.fixture(scope="session")
def banner_data_mod() -> ModuleType:
    """PRTS 页面的解析与对齐。05 起这份逻辑在 `games/ark/data.py`。"""
    return package_module("games.ark.data")


@pytest.fixture(scope="session")
def help_mod() -> ModuleType:
    """指令清单与 `/抽卡帮助` 文案。清单是帮助与自检的共同真相源。"""
    return package_module("games.ark.help")


@pytest.fixture(scope="session")
def conf_docs_mod() -> ModuleType:
    """`tools/build_conf_docs.py`：文档里配置表的生成器。"""
    return load_module(
        "gacha_under_test_conf_docs", PLUGIN_DIR / "tools" / "build_conf_docs.py"
    )


@pytest.fixture(scope="session")
def selfcheck_mod() -> ModuleType:
    """`tools/selfcheck.py`。它按 `data.plugins.<插件>` 导入，与 `package_module` 同一份。"""
    return load_module("gacha_under_test_selfcheck", PLUGIN_DIR / "tools" / "selfcheck.py")


@pytest.fixture(scope="session")
def real_banners(banners_mod):
    """仓库里那份名单快照（池名与 UP 干员）。"""
    return banners_mod.load_banners(
        PLUGIN_DIR / "resources" / "ark" / "snapshot" / "banners.json"
    )


@pytest.fixture(scope="session")
def real_discounts(limited_mod):
    """仓库里那份往期限定降价表（200 档用）。"""
    return limited_mod.load_discounts(PLUGIN_DIR / "resources" / "ark" / "limits.json")


@pytest.fixture(scope="session")
def real_roster(characters_mod):
    """仓库里那份干员快照。抽卡用例需要一个真实规模的字典，再造一份假的没意义。"""
    return characters_mod.load_roster(PLUGIN_DIR / "resources" / "ark" / "snapshot" / "characters.json")


@pytest.fixture(scope="session")
def real_snapshot(pools_pkg):
    """仓库里那份卡池快照，按默认分类映射解析。"""
    return pools_pkg.load_snapshot(
        PLUGIN_DIR / "resources" / "ark" / "snapshot" / "gacha_table.json",
        pools_pkg.FALLBACK_CATEGORY_MAP,
    )


# ---- 测试分层 ------------------------------------------------------------
#
# 按「跑它需要什么」分三层，不按目录分：
#
#   contract  冻结清单的守门用例（指令面、存档不变量、落库顺序、出图规格），必跑、要快
#   rules     纯函数（概率、池名匹配、水位分桶、拆词、分页），无 IO
#   heavy     出图、initialize() 冒烟、抓取解析，按需跑
#
# 分类按文件给，写死在这两张表里。新加测试文件默认落在 rules——漏标不会让用例消失，
# 只会让它进默认的那个档位。默认运行时跳过 heavy；要跑全量用
# `-m "contract or rules or heavy"`。

HEAVY_FILES = frozenset(
    {
        "test_asset_preload.py",
        "test_smoke_init.py",
        "test_hsr_smoke.py",
        "test_render_geometry.py",
        "test_hsr_render.py",
        "test_refresh_ark.py",
        "test_refresh_hsr.py",
        "test_build_data.py",
        "test_banner_backfill.py",
        "test_font_fill.py",
        "test_updater.py",
        "test_update_command.py",
    }
)

CONTRACT_FILES = frozenset(
    {
        "test_architecture.py",
        "test_commands_registry.py",
        "test_config_spec.py",
        "test_conf_docs.py",
        "test_game_registry.py",
        "test_help_config.py",
        "test_release.py",
        "test_copy_consistency.py",
        "test_settings.py",
        "test_store.py",
        "test_hsr_store.py",
        "test_pull.py",
        "test_multi_pull.py",
        "test_inventory.py",
        "test_exchange.py",
        "test_hsr_exchange.py",
        "test_history_pull.py",
        "test_history_currency.py",
        "test_isolation.py",
        "test_session.py",
        "test_warehouse_menu.py",
        "test_warehouse_hsr.py",
        "test_render_fallback.py",
        "test_choice.py",
        "test_star_invite.py",
        "test_standard_claim.py",
        "test_limited.py",
        "test_select.py",
        "test_linkage.py",
        "test_first10.py",
    }
)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "contract: 冻结清单的守门用例，必跑、无网络"
    )
    config.addinivalue_line("markers", "rules: 纯函数用例，无 IO")
    config.addinivalue_line(
        "markers", "heavy: 出图、初始化冒烟、抓取解析，按需跑"
    )


def pytest_collection_modifyitems(config, items):
    """给每条用例标一层，默认把 heavy 去掉。

    不要求作者手写装饰器：分类按文件名决定，写错表只影响快慢，不会让用例漏跑
    （除非它被归进 heavy 而没加 `-m`）。
    """
    for item in items:
        name = Path(str(item.fspath)).name
        if name in HEAVY_FILES:
            item.add_marker(pytest.mark.heavy)
        elif name in CONTRACT_FILES:
            item.add_marker(pytest.mark.contract)
        else:
            item.add_marker(pytest.mark.rules)

    expression = getattr(config.option, "markexpr", "") or ""
    if expression:
        return
    kept, dropped = [], []
    for item in items:
        (dropped if "heavy" in item.keywords else kept).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept
