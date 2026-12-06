"""指令面只剩一套：19 条旧名不在注册表里。

v0.4 的旧名会「执行完附一句请改用新写法」——玩家按提示操作反而被教育。v0.5 整表移除，
所以这里守的是反向断言：旧名一个都不许回来。
"""

from __future__ import annotations

import pytest

RETIRED: tuple[str, ...] = (
    "方舟抽卡帮助", "星铁帮助", "方舟单抽", "星铁单抽", "方舟十连", "星铁十连",
    "方舟卡池查询", "星铁卡池", "方舟潜能仓库", "星铁仓库", "方舟契约兑换", "星铁兑换",
    "方舟抽数修改", "星铁抽数修改", "方舟自选", "星铁星缘相邀", "星铁常驻自选",
    "方舟抽卡签到", "星铁签到",
)

CURRENT: tuple[str, ...] = (
    "抽卡帮助", "抽卡签到", "抽卡更新", "默认游戏", "单抽", "十连",
    "卡池查询", "历史卡池", "沙盒", "仓库", "兑换", "抽数修改", "抽卡",
)


@pytest.fixture(scope="module")
def registered(pkg):
    return tuple(pkg("help").command_names())


def test_registry_is_exactly_the_eleven_verbs(registered):
    assert set(registered) == set(CURRENT)
    assert len(registered) == len(CURRENT)


def test_no_retired_name_is_registered(registered):
    assert not (set(RETIRED) & set(registered))


def test_compat_module_is_gone(pkg):
    """兼容层整表删除：留着它迟早会有人再接回去。"""
    with pytest.raises(ModuleNotFoundError):
        pkg("compat")
