"""方舟的动作清单与规则说明（`/抽卡帮助` 的方舟一节）。

v0.4 起，同一份清单不再列通用命令：`/单抽` `/十连` `/卡池查询` `/仓库` `/兑换` 都是
外壳的通用入口，游戏写在第二个词（`/十连 方舟 …`）。这里只留**方舟独有**的动作 `自选`，
其余篇幅讲规则——规则不会因为换个入口就变。

清单仍是 `action_names()` 的来源：自检用它核对「声称支持的动作」都真的在
`ArkRuntime.action_table()` 里。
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
        "自选",
        "/抽卡 方舟 自选 [类别] [池名] [序号或名字]",
        "自选本期出率提升的干员",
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
    """方舟这一节帮助：动作、怎么指定池、自选池、兑换与仓库。

    `signin_reward` / `newbie_bonus` 仍接收，因为运行时按协议原样传进来；奖励数值现在出现在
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
        "· 抽卡走通用入口：/十连 方舟 [类别] [池名]，/单抽 方舟 同理",
        "  （不写「方舟」就用你的默认游戏；/默认游戏 方舟 可设）",
        "· 不带词：若限定/联动池开放，抽最新的限定/联动池",
        "· 写类别 [限定|常驻|限时|中坚|联动]：该类型当前只开一个池就抽它",
        "· 写池名：匹配相同或包含该词的池子，如 /十连 方舟 卫戍、/十连 方舟 联合",
        "· 末尾数字＝重复几次（需管理员开多抽）：/十连 方舟 3 抽 30 次",
        "",
        "■ 自选池（中坚甄选 / 定向甄选）",
        "· UP 角色由你自己选：/抽卡 方舟 自选 看候选与编号，再发序号或名字，回「确认」锁定",
        "· 没选过不能抽；选定后本期不可变更",
        "",
        "■ 历史卡池（/历史卡池 方舟）",
        "· 查看不受开关限制：按年份翻页，如 /历史卡池 方舟 2024 限定；",
        "  只给可抽的池标「可抽」，管理员开放后才能抽",
        "· 只收限定 / 联动 / 初次单UP，复刻与常驻不开；池名写全称",
        "· 抽法：/十连 方舟 历史 <池名>；同名多期加档期，如 归溟幽灵鲨@2022-11-01",
        f"· 发 /沙盒 开 进试抽模式：历史池与当期池都不扣主档抽数，{_duration(sandbox_ttl)}没抽自动退出",
        "· 结果落哪本账由管理员定：沙盒不入库 / 隔离档单开 / 与现行池同档",
        "",
        "■ 契约兑换（/兑换 方舟 …）",
        "· 75 换当期 5★ UP，不用写名字",
        "· 200 <干员名> 换已降井的往期限定 6★",
        "· 300 <干员名> 换未降井的限定 6★",
        "· 历史池：/兑换 方舟 历史 <全称> <档位> <干员名>，契约单独记",
        "",
        "■ 潜能仓库（/仓库 方舟）",
        "· 默认只看 6★；回 6 / 5 / 4 / 3 看对应星级，回 0 看全部",
        "· 翻页发「下一页」「上一页」；「返回」回本档第一页，「退出」关掉",
        "· 也可一次性查：/仓库 方舟 5星 2（档位 + 页码）",
        "· 沙盒里看临时档（空档起步，只列本局所得）、隔离档抽历史池才看历史档，页眉标来源；抽当期池或退出沙盒即回主档",
        "· 再抽到同一个人就是潜能 +1，上限 5（满潜）；满潜后仍会记录获得次数",
    ]
    return "\n".join(lines)
