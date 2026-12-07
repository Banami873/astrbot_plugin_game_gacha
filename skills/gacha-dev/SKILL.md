---
name: gacha-dev
description: 本仓库（astrbot_plugin_game_gacha，两款游戏的 QQ 群抽卡插件）的开发流程：改概率与水位、加卡池与命令、加一款游戏、换数据源、改出图、发版。Use when 改动本插件的规则 / 卡池 / 指令 / 抓取 / 出图代码，或准备发版、决定该跑哪几条用例。
---

# 抽卡插件开发

这个仓库的难点不在写代码，在**改一处要同步哪几处**：一条规则有三处文案、一份卡池有两张表、
一条指令有注册与文案两头。「不许做什么」在 `AGENTS.md`，本文只按任务给步骤。

## Quick start

所有命令在 **AstrBot 根目录** 执行，用 `.venv/Scripts/python.exe`（PATH 上的 python 没有 PIL）：

```bash
P=data/plugins/astrbot_plugin_game_gacha
.venv/Scripts/python.exe $P/tools/selfcheck.py                    # 命令 / 表 / 快照齐不齐
.venv/Scripts/python.exe -m pytest $P/tests/test_engine.py -q     # 只跑相关用例
.venv/Scripts/python.exe $P/tools/preview_hsr_render.py --seed 7  # 出图预览，不落库
```

全量 `pytest tests` 要几分钟，只在用户明确同意时跑。

## 任务

### 改概率、水位、保底
1. 数学改 `core/engine.py`（概率）或 `core/pity.py`（分组与计数）；游戏侧只传参数，不在 `games/` 里另写一份。
2. 同步三处：函数 docstring、`/抽卡帮助` 那一节、`docs/RULES.md`。
3. 跑 `test_engine` / `test_pity` / `test_hsr_engine`。验分布用大样本加固定种子，不对随机结果断言精确水位。

### 加一条命令
1. 只有 `main.py` 能写 `@filter.command`；游戏词由 `cli.py` 拆，别在游戏包里注册指令。
2. 游戏侧补 `runtime.py` 的 `action_table()` 与 `help.py` 的文案。缺 `action_table()` 时 `cli.py` 没有兜底，
   玩家发 `/抽卡帮助` 才会 `AttributeError`。
3. 跑 `test_commands_registry` / `test_copy_consistency`（文案里不许出现已删的旧指令名）/ `test_help_config`。

### 加一款游戏
新增 `games/<id>/`（自报 `GAME: GameSpec`）加 `main.py` 里的指令装饰器，`core/` 与 `app/` 一行不动。
必选四：`load` / `help_text` / `action_table` / `run`；可选三：`on_free_text` / `refresh` / `stop_preload`。
**别复用写方舟库的 `_register()`**，那是串账的入口。跑 `test_game_protocol` / `test_game_registry` /
`test_architecture`。

### 加卡池、换数据源
1. `tools/build_data.py` 之后**必须**跟 `tools/build_limits.py`，否则新限定池进不了契约 200 档。
2. 池记录少于 `MIN_BANNERS` 时整趟失败，不拿残缺名单覆盖快照；抓到空表不写盘。
3. 跑 `test_build_data` / `test_banners` / `test_exchange`；动了 `refresh/` 再加 `-m heavy`。

### 改出图
降级链是契约：出图失败只让图消失，抽数与水位已经入账、不许回滚（`test_render_fallback` 钉着）。
先跑 `tools/preview_hsr_render.py --single` / `--card` / `--ids`，三种图都正常再动别的。

### 发版
`master` 是常驻可跑线，发版就是「改版本号 + 打 tag」：没有发布分支，也不需要覆盖或强推。
1. 确认 `git status` 干净、人在 `master` 上、`dev/x.y` 都合回来了。
2. 三处版本号一起改：`metadata.yaml`、`main.PLUGIN_VERSION`、README 徽章；CHANGELOG 顶部那一节同名（`## [X.Y.Z] - 日期`）。
3. 跑 `tests/test_release.py`（专查这几处脱节）、`tools/selfcheck.py`，以及全量 `pytest -m "contract or rules or heavy"`。
4. 提交 `chore(release): vX.Y.Z`，再 `git tag -a vX.Y.Z -m "vX.Y.Z"`。tag 打在这个提交上，它同时是最新发布点。
5. 推：先 `git push origin master`，再 `git push origin vX.Y.Z`。顺序反了会推出指向不存在提交的 tag。
6. 动历史之前先 `git bundle create <路径> --all` 留一份。

## 改了哪里，跑哪几条

| 改的 | 用例 |
|---|---|
| `core/engine.py` `core/pity.py` | test_engine、test_pity、test_hsr_engine |
| `games/*/pools.py` | test_pools、test_banners、test_choice |
| `main.py` 的指令装饰器 | test_commands_registry、test_architecture（`initialize()` 接线） |
| `core/session.py` 或 `dispatch_session` | test_session、test_default_prompt、test_cli |
| `games/*/render/` | test_render_fallback、test_render_geometry、test_hsr_render |
| `core/assets.py` 或素材预热 | test_asset_preload、test_render_fallback |
| `games/*/refresh/` | test_refresh_ark / test_refresh_hsr（`-m heavy`） |
| `__all__` 或 `docs/API.md` | test_api_doc |
| 任何面向玩家的文案 | test_copy_consistency、test_release |

分层边界、命名、扩展点协议、测试纪律、素材契约、写文档的口径见 [REFERENCE.md](REFERENCE.md)。
