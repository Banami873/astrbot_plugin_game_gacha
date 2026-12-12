"""星铁的动作清单与规则说明（`/抽卡帮助` 的星铁一节）。

同一份清单不再列通用命令：`/单抽` `/十连` `/卡池查询` `/仓库` `/兑换` 都是外壳的通用
入口，游戏写在第二个词（`/十连 星铁 …`）。这里只留**星铁独有**的动作 `星缘相邀` 与
`常驻自选`，其余篇幅讲规则——规则不会因为换个入口就变。

清单仍是 `action_names()` 的来源：`tools/selfcheck.py` 与
`tests/test_help_config.py` 用它核对「声称支持的动作」都真的在
`HsrRuntime.action_table()` 里。

与 `games/ark/help.py` 同形（两份刻意各留一份：两个游戏互不 import，共用的只有
`core/`）。

公开：CommandDoc、COMMANDS、action_names、render_help
不做什么：不拼抽卡结果与卡池列表（那是 `views.py`），不读配置、不碰存档。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from ...core.settings import DEFAULT_NEWBIE_BONUS, DEFAULT_SANDBOX_TTL, DEFAULT_SIGNIN_REWARD

# 帮助里动作名的对齐宽度（按终端显示列数算，一个汉字两列）。
_NAME_WIDTH = 30


@dataclass(frozen=True)
class CommandDoc:
    """一个动作的说明。

    Args:
        name: 动作名，不带斜杠。
        usage: 带完整路径的用法。
        summary: 一句话说明。
        admin_only: 是否限管理员。
    """

    name: str
    usage: str
    summary: str
    admin_only: bool = False


COMMANDS: tuple[CommandDoc, ...] = (
    CommandDoc(
        "星缘相邀",
        "/抽卡 星铁 星缘相邀 [7 个序号或名字 | 重置]",
        "设置星缘相邀的 7 位歪池角色（13 位候选里选）",
    ),
    CommandDoc(
        "常驻自选",
        "/抽卡 星铁 常驻自选 [序号或名字]",
        "查看 300 抽进度，满 300 领 1 位常驻 5★",
    ),
)


def action_names() -> tuple[str, ...]:
    """清单里的动作名。

    Returns:
        元组，供自检与测试核对运行时动作表里有没有对应项。
    """
    return tuple(doc.name for doc in COMMANDS)


def _width(text: str) -> int:
    """字符串在等宽终端里占几列：全角字符算两列。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _usage_width() -> int:
    """按最长的一条用法对齐，加行时不用手调常数。"""
    return max(_NAME_WIDTH, max(_width(doc.usage) for doc in COMMANDS) + 2)


def _pad(text: str, width: int | None = None) -> str:
    """按显示列数右补空格，让说明文字对齐。"""
    return text + " " * max(1, (width or _usage_width()) - _width(text))


def _duration(seconds: int) -> str:
    """把秒数说成人话：整分钟说分钟，其余说秒。

    Args:
        seconds: 秒数。

    Returns:
        形如「10 分钟」或「90 秒」。
    """
    return f"{seconds // 60} 分钟" if seconds % 60 == 0 else f"{seconds} 秒"


def render_help(
    *,
    signin_reward: int = DEFAULT_SIGNIN_REWARD,
    newbie_bonus: int = DEFAULT_NEWBIE_BONUS,
    sandbox_ttl: int = DEFAULT_SANDBOX_TTL,
) -> str:
    """星铁这一节帮助：动作、怎么指定池、兑换与仓库。

    `signin_reward` / `newbie_bonus` 仍接收，因为运行时按协议原样传进来；奖励数值出现在
    签到回复与新人礼提示里，帮助正文不复述——两处写死同一个数迟早对不上。

    Args:
        signin_reward: 每日签到抽数。
        newbie_bonus: 新人礼抽数。
        sandbox_ttl: 沙盒多久没抽自动退出（秒），随配置项 `sandbox_ttl` 变。

    Returns:
        帮助正文。
    """
    lines = ["■ 动作"]
    for doc in COMMANDS:
        lines.append(_pad(doc.usage) + doc.summary)
    lines += [
        "",
        "■ 怎么指定池子",
        "· 抽卡走通用入口：/十连 星铁 [池名]，/单抽 星铁 同理",
        "· 末尾数字＝重复几次（需管理员开多抽）：/十连 星铁 3 抽 30 次",
        "  （不写「星铁」就用你的默认游戏）",
        "· 不带词：默认抽当期限定（本期新角色）",
        "· 写「常驻」：抽群星跃迁",
        "· 写 [up角色]：抽复刻角色池/联动池，如 /十连 星铁 爻光、/十连 星铁 Saber",
        "· 写「光锥」[up光锥 / 角色名]：抽光锥池，光锥名或它的持有角色都行，"
        "如 /十连 星铁 光锥 火花",
        "",
        "■ 历史卡池（/历史卡池 星铁）",
        "· 查看不受开关限制：按年份翻页，如 /历史卡池 星铁 2024 角色；",
        "  只给可抽的池标「可抽」，管理员开放后才能抽",
        "· 只收首次角色 / 首次光锥，复刻与常驻不开；跃迁名写全称",
        "· 抽法：/十连 星铁 历史 <跃迁名>；同名多期加档期，如 流光定影@2023-07-19",
        f"· 发 /沙盒 开 进试抽模式：历史池与当期池都不扣主档抽数，{_duration(sandbox_ttl)}没抽自动退出",
        "· 结果落哪本账由管理员定：沙盒不入库 / 隔离档单开 / 与现行池同档",
        "",
        "■ 兑换与仓库",
        "· /兑换 星铁 [星芒|余烬|光锥 名字] 用星芒/余烬换抽数或常驻光锥",
        "· /仓库 星铁 看星魂、叠影与货币余额；回 5 / 4 / 3 看星级，",
        "  回「角色」「光锥」看类别，回 0 看全部",
        "· 沙盒里看临时档（空档起步，只列本局所得）、隔离档抽历史池才看历史档，"
        "页眉标来源；抽当期池或退出沙盒即回主档",
    ]
    return "\n".join(lines)
