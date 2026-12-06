# AGENTS.md

AstrBot 插件：明日方舟 + 星穹铁道抽卡模拟器。两个游戏各一个存档（`ark.db` / `hsr.db`），
抽数、仓库、水位各记各的；**星铁的指令不能借用外壳的 `_register()`**（那个写方舟的库），
这是串账的入口。

本文只留入口与红线，其余都在下面四份里：

1. `skills/gacha-dev/SKILL.md` —— 按任务的操作步骤，和「改了哪里该跑哪几条用例」
2. `skills/gacha-dev/REFERENCE.md` —— 分层边界、命名、扩展点、平台约定、素材契约、测试纪律、写文档
3. `docs/ENGINEERING_NOTES.md` —— 踩过的坑，以及「为什么这么写」
4. `docs/ARCHITECTURE.md` —— 四层结构与调用链

功能与用户向说明看 `README.md`；术语口径在 `docs/CONTEXT/` 的四份表。

## 红线

1. **先入账再出图**：抽卡事务提交完成后才渲染；渲染抛异常只让图消失，抽数与水位不许回滚。
2. **自选池的可出范围是 `six_range` / `five_range` 一等字段**（`games/ark/choice.py`），不能塞进
   UP 名单充当「份额 0」——那会变成名单内均分，把选中者的份额稀释掉。
3. **内部池 id 绝不示人**（`DOUBLE_79_0_5` 这种）。显示名只走 `games/ark/pools.py::Pool.display_name`
   的三级回落，别在别处另写一套。
4. **历史池候选按开池时点裁**（`games/ark/debut.py`），当期池一律 `as_of=0`，不裁。

## 运行

在 AstrBot 根目录用 `.venv/Scripts/python.exe` 跑任何 python（`get_astrbot_root()` 取 `os.getcwd()`；
在插件目录里跑会生成含 `jwt_secret` 的 `data/cmd_config.json`，不得入库）。PATH 上的 python 可能是
别的版本且没有 PIL。

全量 `pytest tests` 要几分钟，只在用户批准时跑；改动用相关用例即可。

## 约定

全程中文：注释、文档字符串、日志、提交信息。写中文文档或长回复之前先过 `/no-wenyan`。
