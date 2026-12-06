"""星铁抓取的上游地址、wiki 模板族、站点与随包路径。

公开：见 `__all__`。
不做什么：不发请求、不解析模板、不写文件。`FAMILIES` 改了等于把 wiki 的两个模板当两套数据。
"""
from __future__ import annotations

import re
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

CST = timezone(timedelta(hours=8))



PLUGIN_DIR = Path(__file__).resolve().parents[3]


# 与 `games/hsr/service.py` 的 RESOURCE_DIR 同值；不 import service 以免互相拖包。
HSR_DIR = PLUGIN_DIR / "resources" / "hsr"


POOLS_PATH = HSR_DIR / "pools.json"


ROSTER_PATH = HSR_DIR / "roster.json"


RULES_PATH = HSR_DIR / "pool_rules.json"


UI_DIR = HSR_DIR / "ui"



WIKI_API = "https://wiki.biligame.com/sr/api.php"


# wiki 的 api.php 在 2026-12 之后对没有 Referer 的请求一律回 567，换 UA 也没用；
# 带上站点地址才正常返回。详见 `fetch_text()`。
WIKI_SITE = "https://wiki.biligame.com/sr/"


WIKI_INDEX_PAGE = "历史跃迁"



# 名册上游：Mar-7th/StarRailRes（GitHub 仓库）的压缩索引。raw.githubusercontent.com
# 对稍大响应体会中途掐断连接，所以主源走 jsDelivr CDN，失败依次退到 ghproxy 加速代理、
# GitHub raw 原址。`_HSR_ROSTER_DIR` 是 `owner/repo@branch/` 之后的相对目录，三个镜像共用。
_HSR_ROSTER_DIR = "Mar-7th/StarRailRes@master/index_min/cn/"


_HSR_ROSTER_RAW = "https://raw.githubusercontent.com/Mar-7th/StarRailRes/master/index_min/cn/"




def _roster_urls(filename: str) -> tuple[str, list[str]]:
    """拼一个名册文件的多镜像地址。

    Args:
        filename: 文件名，如 `characters.json`。

    Returns:
        `(主源地址, 全部候选地址)`。主源固定为 jsDelivr，快照与日志都记它；候选按
        jsDelivr → ghproxy → GitHub raw 排，下载时依次试。
    """
    primary = f"https://cdn.jsdelivr.net/gh/{_HSR_ROSTER_DIR}{filename}"
    candidates = [
        primary,
        f"https://ghproxy.net/https://raw.githubusercontent.com/{_HSR_ROSTER_RAW}{filename}",
        f"{_HSR_ROSTER_RAW}{filename}",
    ]
    return primary, candidates




CHARS_URL, _CHARS_CANDIDATES = _roster_urls("characters.json")


CONES_URL, _CONES_CANDIDATES = _roster_urls("light_cones.json")



USER_AGENT = "astrbot-plugin-game-gacha/0.2 (+https://github.com/Banami873/astrbot_plugin_game_gacha)"



# 模板参数里夹着 `<!--1up，2复刻，3铭心之萃-->` 这类编辑注释，先剥掉再按行切字段。
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


# 入口页里的段页引用：`{{:跃迁/4.0}}`
SUBPAGE_RE = re.compile(r"\{\{:([^}\n]+)\}\}")


# 池 id 的三段结构：`cone-068-2-3` / `char-collab-040-1` / `char-067-1`。
# 「光锥池的持有角色」就是靠这套编号跟同期同号的角色池对上，见 `attach_cone_owners`。
POOL_ID_RE = re.compile(r"^(char|cone)-(collab-)?(\d+)-(\d+)(?:-(\d+))?$")



# 常开池（群星、长期开放的联动）的结束时刻。用一个远到不会撞上的时间，而不是 None：
# 骨架 `PoolBase` 的判定就是 `open <= now < end`，给个 2100 年比到处判空简单。
PERMANENT_END = 4_102_444_800  # 2100-01-01 00:00 UTC



KIND_CHARACTER = "character"


KIND_LIGHT_CONE = "light_cone"


KIND_STANDARD = "standard"


KIND_COLLAB_CHARACTER = "collab_character"


KIND_COLLAB_LIGHT_CONE = "collab_light_cone"



# wiki 的两个模板：字段名不同（5星角色 / 5星光锥），池名的键也不同（名称 / 卡池名称）。
# `five_counts` 是允许的 5★ UP 个数：3 个的是复刻合集（铭心之萃 / 真意之汇），
# 解析时会拆成三张单 UP 池——游戏里它们本来就是并排的三张。
FAMILIES = (
    {
        "label": "角色",
        "prefix": "char",
        "template": "跃迁/角色活动跃迁",
        "kind": KIND_CHARACTER,
        "collab_kind": KIND_COLLAB_CHARACTER,
        "five_key": "5星角色",
        "four_key": "4星角色",
        "source": "characters",
        "five_counts": (1, 3),
        "four_max": 3,
    },
    {
        "label": "光锥",
        "prefix": "cone",
        "template": "跃迁/光锥活动跃迁",
        "kind": KIND_LIGHT_CONE,
        "collab_kind": KIND_COLLAB_LIGHT_CONE,
        "five_key": "5星光锥",
        "four_key": "4星光锥",
        "source": "light_cones",
        "five_counts": (1, 3),
        "four_max": 3,
    },
)



# 两个官方合集名。三个 5★ UP 的复刻池拆开之后用「合集名•UP 名」当池名。
BUNDLE_SERIES = ("铭心之萃", "真意之汇")



# 群星跃迁。wiki 的「历史跃迁」只记活动池，常驻池是永久的，没有历史条目，本地补一条。
# `start_time = 0` 让它排在所有活动池后面（快照按开池时间倒序）。
STANDARD_POOL: dict[str, Any] = {
    "pool_id": "standard",
    "kind": KIND_STANDARD,
    "name": "群星跃迁",
    "series": "",
    "featured": False,
    "permanent": True,
    "start_time": 0,
    "end_time": PERMANENT_END,
    "up5": [],
    "up4": [],
}



# 常驻保底池的七人（角色池歪了从这里出）与常驻 5★ 光锥七张（群星跃迁与光锥池歪了从这里出）。
# 名字来自 `跃迁` 页的「跃迁机制」一节；id 在生成时按名册反查，不手写。
STANDARD_CHARACTERS = ("姬子", "瓦尔特", "布洛妮娅", "杰帕德", "克拉拉", "彦卿", "白露")


STANDARD_CONES = (
    "银河铁道之夜",
    "以世界之名",
    "但战斗还未结束",
    "无可取代的东西",
    "制胜的瞬间",
    "如泥酣眠",
    "时节不居",
)



# 概率参数。出处：`跃迁` 页「跃迁机制」与官方概率公示（sr.mihoyo.com/news/public）。
# 角色/联动角色：0.6% / 90 抽、50%；光锥/联动光锥：0.8% / 80 抽、75%；
# 群星：0.6% / 90 抽，无 UP（win 为 0），4★ 5.1%。
# 软保底起点 74（角色）/ 66（光锥）是社区统计值，官方未公示，改这个数不用改代码。
# `standard5` / `standard_cone5` 在生成时填，见 `default_rules()`。
DEFAULT_RULES: dict[str, Any] = {
    "character_event": {
        "base5": 0.6,
        "soft5": 74,
        "hard5": 90,
        "win5": 50,
        "base4": 5.1,
        "soft4": 9,
        "hard4": 10,
        "win4": 50,
    },
    "light_cone_event": {
        "base5": 0.8,
        "soft5": 66,
        "hard5": 80,
        "win5": 75,
        "base4": 6.6,
        "soft4": 9,
        "hard4": 10,
        "win4": 75,
    },
    "standard": {
        "base5": 0.6,
        "soft5": 74,
        "hard5": 90,
        "win5": 0,
        "base4": 5.1,
        "soft4": 9,
        "hard4": 10,
        "win4": 0,
    },
}




# 命途的英文名与中文名。只在角色重名时用来加后缀——三月七有存护、巡猎两张卡，
# 名册里都叫「三月七」，wiki 上却写「三月七•存护」，不加后缀就对不上号。
PATH_CN = {
    "Knight": "存护",
    "Rogue": "巡猎",
    "Warrior": "毁灭",
    "Mage": "智识",
    "Shaman": "同谐",
    "Warlock": "虚无",
    "Priest": "丰饶",
    "Memory": "记忆",
    "Elation": "欢愉",
}




# ---- 站点素材映射（原 tools/build_hsr_render_assets.py 的主体）-------------


# 站点是 SvelteKit 静态站：卡面立绘不在 JSON 里，而是被 Vite 编译成
# `internal/immutable/assets/<slug>.<hash>.webp`，再由某个 JS chunk 里的变量表引用。
SITE = "https://hsr.wishsimulator.app"


SITE_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


MAX_JS = 200



# 卡面在战果页用的是 w:1280 那档；640 是背包缩略图，2000 是详情大图。
SRC_BLOCK = re.compile(r"([\w$]+)=\{webp:\[(.*?)\]\}", re.S)


SRC_ENTRY = re.compile(r'assets/([^"]+?\.webp)",import\.meta\.url\)\.href,w:(\d+)')


SRC_VAR = re.compile(r"([\w$]+)=[{]sources:([\w$]+),img:")


SPLASH_KEY = re.compile(
    r'"(/src/images/characters/splash-art/[45]star/[^"]+?\.webp)":([\w$]+)'
)


# 站点把光锥数据整段 JSON.parse('[...]') 内联在 JS 里，直接解析比逐字段正则稳。
LC_JSON = re.compile(r"JSON\.parse\('(\[.*?\])'\)", re.S)


LC_KEY = re.compile(
    r'"(/src/images/light-cones/full-art/[345]star/[^"]+?\.webp)":([\w$]+)'
)



# 站点 JS 入口哈希记在独立 state 里（方舟与星铁共用一个 data_dir，文件名不能撞）。
STATE_NAME = "hsr_refresh_state.json"



# 随包的三份映射（缺一份都算出图素材不全）与九张命途徽章。
MAP_NAMES = ("splash-map.json", "light-cone-map.json", "splash-single-offset.json")


PATH_ICONS = (
    "destruction", "abundance", "erudition", "harmony", "hunt",
    "nihility", "preservation", "remembrance", "elation",
)




# CLI 专用的映射文件路径（`render_assets_main` 用；运行时体检走参数化的 `rebuild_site_maps`）
MAP_FILE = UI_DIR / "splash-map.json"


LC_MAP_FILE = UI_DIR / "light-cone-map.json"


SINGLE_OFFSET_FILE = UI_DIR / "splash-single-offset.json"


# 单抽大图用的是另一套取景表 splashartOffset，跟十连卡的 gachaCardOffset 不同。
BG_FILE = UI_DIR / "warp-bg.webp"


FONT_FILE = UI_DIR / "hsr-icon.ttf"


LC_FONT_FILE = UI_DIR / "StarRailNeue-Regular.woff2"
