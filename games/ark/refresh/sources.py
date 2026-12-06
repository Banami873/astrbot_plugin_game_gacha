"""方舟抓取的上游地址、镜像表、路径与保留字段。

公开：见 `__all__`。
不做什么：不发请求、不解析源码、不写文件。常量改名等于让快照里的 `source` 字段漂移。
"""
from __future__ import annotations

import re
from datetime import timedelta, timezone
from pathlib import Path

from ....core import net as net_module
from .. import data as banner_module

CST = timezone(timedelta(hours=8))



PLUGIN_DIR = Path(__file__).resolve().parents[3]


# 与 `games/ark/runtime.py` 的同名常量同值。不 import runtime——那会把出图层
# 一并拖起来，CLI 与测试不该为此付出代价。
RESOURCE_DIR = PLUGIN_DIR / "resources" / "ark"


SNAPSHOT_PATH = RESOURCE_DIR / "snapshot" / "gacha_table.json"


CHAR_SNAPSHOT_PATH = RESOURCE_DIR / "snapshot" / "characters.json"


BANNER_SNAPSHOT_PATH = RESOURCE_DIR / "snapshot" / "banners.json"


LIMITS_PATH = RESOURCE_DIR / "limits.json"


RULES_PATH = RESOURCE_DIR / "pool_rules.json"



# 上游 mirror：Kengxxiao/ArknightsGameData（GitHub 仓库）的 zh_CN gamedata。
# raw.githubusercontent.com 对稍大的响应体会中途掐断连接（gacha_table 463KB、
# character_table 15MB 在部分网络下稳定复现 RemoteDisconnected），所以主源走
# jsDelivr CDN，失败依次退到 ghproxy 加速代理、GitHub raw 原址。
# `_ARK_REPO_PATH` 是「owner/repo@branch/」之后的文件相对路径，三个镜像共用。
_ARK_REPO_PATH = "Kengxxiao/ArknightsGameData@master/zh_CN/gamedata/excel/"


_ARK_RAW_BASE = "https://raw.githubusercontent.com/Kengxxiao/ArknightsGameData/master/zh_CN/gamedata/excel/"




def _mirror_urls(repo_path: str, raw_base: str, filename: str) -> tuple[str, list[str]]:
    """拼一个上游文件的多镜像地址。

    Args:
        repo_path: `owner/repo@branch/` 之后的目录路径，jsDelivr 用。
        raw_base: GitHub raw 的目录基址，raw 与 ghproxy 用。
        filename: 文件名。

    Returns:
        `(主源地址, 全部候选地址)`。主源固定为 jsDelivr——快照的 `source` 字段与
        ETag 快查都记它，保证换镜像、重跑都不改变记进快照的字符串（幂等）。
        候选按 jsDelivr → ghproxy 加速 → GitHub raw 排，下载时依次试。

    拼法在 `core/net.py`，星铁那边同一份；这里留名字是因为本模块的常量在 import 时就要用它。
    """
    return net_module.mirror_urls(repo_path, raw_base, filename)




SOURCE_URL, _SOURCE_CANDIDATES = _mirror_urls(
    _ARK_REPO_PATH, _ARK_RAW_BASE, "gacha_table.json"
)


CHAR_SOURCE_URL, _CHAR_SOURCE_CANDIDATES = _mirror_urls(
    _ARK_REPO_PATH, _ARK_RAW_BASE, "character_table.json"
)



# 与另一个插件共用同一份来源；带上自己的 UA，方便对方在日志里认出是谁在拉。
USER_AGENT = "astrbot-plugin-game-gacha/0.1 (+https://github.com/Banami873/astrbot_plugin_game_gacha)"



# 单条池记录里值得留下的字段。
# - guarantee5* 是「新池前 N 抽必出 5★」的实现依据
# - limitParam / linkageParam 供 300 井与联动 120 井读取
# - dynMeta 原样保留：它有六种互不相同的结构（charIdList / main6RarityCharId /
#   attainRare6CharList / rarityPickCharDict …），分别是卫戍名单、中坚主副 6★、特选名单、
#   定向甄选的自选规则。裁掉它就得为这些池型再拉一次原始表。
KEEP_FIELDS: tuple[str, ...] = (
    "gachaPoolId",
    "gachaRuleType",
    "gachaPoolName",
    "gachaIndex",
    "openTime",
    "endTime",
    "guarantee5Avail",
    "guarantee5Count",
    "limitParam",
    "linkageParam",
    "dynMeta",
)




# ---- PRTS 基础池 -------------------------------------------------------

# 官方 `character_table.json` 里只有一个自由文本的 `itemObtainApproach`，它是「主要获
# 取途径」，不是「能不能抽」：
#   - 写着「凭证交易所(采购)」的 14 人（微风、伊桑…）确实不在任何寻访池里；
#   - 写着「活动获得」的 73 人也不会出现在寻访里；
#   - 但 `isNotObtainable` 只排除彻底拿不到的干员，把这 103 人全放过来了。
# 只看这个字段就会让阿米娅（主线剧情）、暴行（周年奖励）、清流（限时礼包）被抽出来。
#
# PRTS 的干员一览给每人标了全部获取方式（同一人可以既在标准池又在中坚池），与游戏内
# 按「寻访类型」筛选一一对应。页面是服务端渲染的，带上完整浏览器头直接 GET 就能拿到，
# 不必解析 JS。实测口径：标准 156 / 中坚 178 / 限定 27 / 联动 19，标准与中坚重叠 62 人，
# 可寻访合计 318 人。
PRTS_ROSTER_URL = "https://prts.wiki/w/%E5%B9%B2%E5%91%98%E4%B8%80%E8%A7%88"



# PRTS 挂着 WAF：只带 UA 会 403，得像个浏览器一样把语言与 Sec-Fetch-* 都带上。
# **不再另写一份**：直接用 `games/ark/data.py` 的那套（工具与插件共用）。
# 之前「工具一套、插件一套」的结果是插件那份的 `Sec-Fetch-Mode` 键名多了个冒号，
# `putheader` 直接抛 ValueError——有测试钉着这个坑。
PRTS_HEADERS = banner_module.BROWSER_HEADERS



# PRTS 的获取方式 → 本项目的基础池取值。只有这四种算「能通过寻访获得」，其余（公开招募、
# 活动获得、主线剧情、凭证交易所、信用交易所、集成战略…）都不进抽卡池。
CHANNEL_BY_METHOD: dict[str, str] = {
    "标准寻访": "standard",
    "限定寻访": "limited",
    "中坚寻访": "classic",
    "联动寻访": "linkage",
}



_DIV_TAG_RE = re.compile(r"<div ([^>]*?)>")


_DATA_ATTR_RE = re.compile(r'data-([a-z\-]+)="([^"]*)"')



# 解析出的干员数低于这个值时判定为「页面变了或被拦了」。正常是 300+。
PRTS_MIN_CHANNELS = 100



# ---- PRTS 干员详情（英文名 / 职业 / 阵营）---------------------------------
#
# `cargoquery` 是 MediaWiki 的表查询接口，一条请求就能按 charId 取回干员页信息栏的字段。
# 这三个字段只给渲染用：单抽要写中英文名、画阵营 logo 与带文字职业图标，十连要职业图标。
# 它们不参与抽卡判定，所以抓不到时可以让快照里的旧值原地保留（见 `main`）。
PRTS_API_URL = "https://prts.wiki/api.php"


PRTS_API_HEADERS = {
    **PRTS_HEADERS,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Referer": PRTS_ROSTER_URL,
    "X-Requested-With": "XMLHttpRequest",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}


PRTS_META_FIELDS = (
    "chara.charId=charId,chara.en=en,chara.profession=profession,chara.logo=logo"
)


# 接口单次最多 500 条，多页兜底防 offset 失效时死循环。
PRTS_META_PAGE = 500


PRTS_META_MAX_PAGES = 40


# 低于这个条数判定被拦。chara 表连不可获取的干员一起返回，正常 330+。
PRTS_MIN_META = 300



# 快查用的两个 PRTS 页面：MediaWiki 的修订时间戳一条请求就能拿全，比抓整页便宜得多。
PRTS_REVISION_PAGES = ("干员一览", "卡池一览")




# 年度子页：限时寻访是单页，标准/中坚按年翻。起始年取 PRTS 实际有数据的第一年。
# 中坚寻访是 2023 才开的池，2020–2022 的子页在 PRTS 上是 404——从 2020 抓起
# 只会让每次回填都多记三条「跳过」，看着像抓取失败。已实测 2019 标准页有数据。
HISTORY_FIRST_YEAR: dict[str, int] = {
    banner_module.SECTION_NORMAL: 2019,
    banner_module.SECTION_CLASSIC: 2023,
}




# ---- 干员快照 ------------------------------------------------------------

# 官方表把星级写成 TIER_N，且用 profession 区分干员与召唤物/装置。
_RARITY_BY_TIER: dict[str, int] = {
    "TIER_3": 3,
    "TIER_4": 4,
    "TIER_5": 5,
    "TIER_6": 6,
}



# TOKEN 是召唤物、TRAP 是地图装置：它们有自己的星级，但不在寻访池里。
_SKIP_PROFESSIONS: frozenset[str] = frozenset({"TOKEN", "TRAP"})




# ---- 往期限定降价表（原 tools/build_limits.py 的主体）--------------------


DAY = 86400



# 估算年限：庆典与夏季 +4 年，春节 +5 年。
ESTIMATE_YEARS = 4


ESTIMATE_YEARS_SPRING = 5




# ---- 运行时检查点（热重载编排）-------------------------------------------


STATE_NAME = "refresh_state.json"
