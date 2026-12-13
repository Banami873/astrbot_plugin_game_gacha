# 参考：约束与口径

`SKILL.md` 按任务给步骤，本文放约束清单——动代码之前该知道的边界、命名、平台约定与纪律。
红线四条在 `AGENTS.md`（那里只留最硬的）。

## 分层与边界

`tests/test_architecture.py` 检查这几条，违反就红。它只看代码，**注释与文档字符串不查**
（`core/` 的注释常要解释方舟的东西，`test_guard_catches_wording_but_ignores_comments` 守着这条）：

| 层 | 放什么 | 不许 |
|---|---|---|
| `core/` | 与游戏无关的件：概率数学 `engine.py`、池骨架 `pool.py`、水位分组 `pity.py`、通用表 `store.py`、抽数经济 `economy.py`、默认游戏 `defaults.py`、会话表 `session.py`、落库方案 `saves.py`、沙盒 `sandbox.py`、素材目录 `assets.py`、请求原语 `net.py`、显示上限 `settings.py` | import `games/`；出现干员 / 寻访 / 契约 / 跃迁 / 光锥这类词 |
| `app/` | 两款游戏各写一遍、差异只在数据与文案的流程：仓库菜单 `warehouse.py`、抽卡顺序 `pull.py` | import 具体游戏；出现任何一款游戏的专有词 |
| `games/<游戏>/` | 规则、数据、文案、存档表、出图 | 重写 `core/` 的通用数学；两个 `games/` 子包互 import；把仓库或抽卡顺序再写一遍（用 `app/`） |
| `main.py` | 只做外壳：注册指令、装载、每用户锁、生命周期 | 业务逻辑；游戏字段（`store` / `snapshot` / `roster`…） |
| 顶层 `cli.py` / `help.py` / `updater.py` / `font_fill.py` | 拆词与选游戏、会话分发、刷新调度、字体补齐 | import 具体 `games/<游戏>/`（只经 `games/` 注册表） |

跨包使用的名字必须出现在对方模块的 `__all__` 里，其余一律 `_` 开头。
加游戏只新增 `games/<游戏>/`（自报 `GAME: GameSpec`）加 `main.py` 的指令装饰器，`core/` 与 `app/` 一行不动。

## 模块写法

- 模块顶部三段说明：做什么 / `公开：` / `不做什么：`，各一段，不写历史。
- `__all__` 列出包外能用的名字，其余一律 `_` 开头。
- 两个游戏的文件名一一对齐：`runtime.py`（装载、协议、动作表）、`service.py`（定池、抽与入账、
  文案编排）、`commands.py`（指令体）、`views.py`（结果与列表文案）、`help.py`（`/抽卡帮助`
  那一节）、`store.py`（自己的库与表）、`refresh/`（抓取包）。新增文件先问「方舟那边叫什么」。

## 命名

- 包名、`game_id`、配置键用缩写：`ark` / `hsr`。`arknights` 只出现在 `GameSpec.legacy_ids` 的旧 id 映射里。
- 存档是 `<game_id>.db`。`gacha.db` 只作为 `games/ark/runtime.py` 的 `LEGACY_DB_NAME` 存在，
  装载时由 `core.store.adopt_legacy_db` 认领一次；别在别处再写这个名字。
- 玩家看到的名字用全名（`方舟` / `星铁`），代码与路径用缩写。两者都在 `GameSpec`：`prefix` 是玩家写的词，
  `game_id` 是路径与配置用的。
- 文档、注释、脚本里不写盘符。需要 Chrome 之类外部程序时用环境变量或探测常见安装位置。

## 扩展点

协议分三组，清单以 `docs/adr/0002-runtime-protocol.md` 为准：

- 身份三：`game_id` / `prefix` / `display_name`
- 必选四：`load` / `help_text` / `action_table` / `run`
- 可选三：`on_free_text` / `refresh` / `stop_preload`

`action_table()` 是必选，`cli.py` 没有兜底：缺了它，玩家发 `/抽卡帮助` 时才会 `AttributeError`。

## 平台约定（AstrBot 过滤器）

- `@filter.command` 只写在 `main.py`。
- `@filter.llm_tool` 的 docstring 保留 `Args:` 段名：`docstring_parser` 只认这个，写成「参数:」会让参数说明悄悄丢失。
- `@filter.on_llm_request` 的每个分支裸 `return`：返回真值会中止整个 LLM 请求。
- 两条 `@filter.regex(r".+")` 按类体定义顺序生效：`on_default_answer`（接反问的回答）必须在
  `on_choice_free_text`（会话裸消息）之前，且消费时 `event.stop_event()`。
- 裸消息只有一个主人：会话表在 `core/session.py`，键 `(uid, platform)`，一人最多一条；
  `dispatch_session` 按 `owner` 直投，不按注册顺序问一遍。开会话顺手清反问，反问触发时也清会话。

## 文案与配置

- 文案里只写现在能用的指令，不许出现已删的旧指令名（`tests/test_copy_consistency.py` 守着）。
- 改选池或概率语义时同步三处：代码 docstring、帮助文案、`docs/RULES.md` 对应那一行。
- 历史卡池「查看」与「抽卡」分家：`/历史卡池` 关了总开关也照列全部候选池并标注可否抽，
  `history.enabled` 只拦抽卡，关闭时不显示名单校验行。
- **配置项的真相源是 `_conf_schema.json`**：默认值、`min` / `max`、`options` / `labels`、面板说明
  都只写在那里。要默认值时用 `core/config_spec.py` 的 `default_of(键)`，不许在调用点写字面量；
  配置值一律经 `Settings.of(shell)` 取，不许直读 `shell.config`（`tests/test_settings.py` 的
  元测试扫源码）。改一项配置 = 改 schema + 跑 `tools/build_conf_docs.py`。
- 两处显示上限共用同一份快照（`warehouse_page_size`、`multi_pull.summary_limit`），越界夹取与
  坏值回落由 schema 的 `min` / `max` 加 `core/settings.py` 的 `_as_bounded` 决定，别在游戏里另写常量。
- 面板取值写英文，中文只写在 `labels` 里：`options` 就是存进配置文件的值。

## 运行期两棵树

- `<plugin_data>/assets/<game_id>/`：十连卡上要用的图（方舟半身像、星铁角色卡面与光锥小图），装载后预热下载
- `<plugin_data>/cache/<game_id>/`：单抽才用的大图（方舟精一立绘、星铁光锥 450px）、按需补下的图标、出图结果

路径一律经 `core/assets.py` 的 `assets_dir()` / `cache_dir()` 拼，别在游戏里写 `data_dir / "cache"`。
老布局搬迁走 `migrate_tree()`，只搬、不覆盖。

入库边界：字体文件不进库，`fonts.json` 进库；星铁出图的四份映射、`warp-bg.webp`、`path_icons/*.png`
**必须进库**——缺了不报错，只会安静画错。方舟快照三份（`resources/ark/snapshot/*.json`）与星铁
三份数据（`resources/hsr/` 的 `pools.json` / `roster.json` / `pool_rules.json`）也**进库**，作冷启动
基线；运行时刷新写 `<plugin_data>/assets/ark/snapshot/` 与 `<plugin_data>/assets/hsr/snapshot/`，
星铁的站点映射写 `<plugin_data>/assets/hsr/ui/`——都不进库，基线只在发版时更新。字体落
`<plugin_data>/assets/fonts/`（两款游戏共用，路径只经 `core/assets.py::font_dir()` 拼）：
下载的、用户自备的都在这里，`font_fill.seed()` 把包内旧字体拷过去一次。仓库里也不许出现
`data/` 与 `cache/` 两个目录：那是插件目录，不是 AstrBot 根目录，在里面跑 python 会生成含
`jwt_secret` 的 `data/cmd_config.json`。

`fonts.json` 由用户本人手改：只在链尾补兜底，不动他的首选顺序。

## 发请求与下载

- 只经 `core/net.py`（三镜像回退、超时、重试、ETag 都在这一份里）。新代码不许自己 `urlopen`、自己写重试。
- 下载文件用 `core/assets.py::download`：先写 `.part` 再替换，拿不到返回 `False`。
- PRTS 有 WAF，统一用 `games/ark/data.py` 的 `BROWSER_HEADERS`，别另写头。
- 仓库里剩两处直接 `urlopen`：`games/ark/data.py`（PRTS 的 WAF 知识）与 `font_fill.py`，别照抄。

## 测试纪律

### 三层标记

仓库没有 `pytest.ini`，而 `pytest` 要从 AstrBot 根目录（有 `pyproject.toml` 的那一层）执行，
rootdir 会落到那份 `pyproject.toml`——所以**不要新建 `pytest.ini`**（它不会被读到）。
标记在 `tests/conftest.py` 里注册，并用一个收集钩子强制：

```python
def pytest_configure(config):
    for name, desc in (("contract", "…"), ("rules", "…"), ("heavy", "…")):
        config.addinivalue_line("markers", f"{name}: {desc}")

def pytest_collection_modifyitems(config, items):
    # 没有这三类标记之一的用例，直接报错，不静默放行
```

按「跑它需要什么」分三层，不按目录分：

| 标记 | 内容 | 要求 |
|---|---|---|
| `contract` | 冻结清单的守门用例：指令面、存档不变量、配置项、出图尺寸与图层、落库顺序 | 必跑，无网络，单条 < 0.5 秒 |
| `rules` | 纯函数：概率、池名匹配、水位分桶、拆词、分页计算 | 无 IO，无 `__new__` 造假对象 |
| `heavy` | 出图、`initialize()` 冒烟、抓取解析 | 按需跑，不阻塞日常 |

默认不带 `-m` 时，收集钩子把 `heavy` 丢掉；`-m "contract or rules or heavy"` 跑全量；
`-m contract` 只跑网关。**不许出现没有标记的新用例**——钩子遇到没有这三类标记的用例
直接报错，不用 `--strict-markers`（它只查「标记没注册」，查不出「用例没打标记」）。

### 删减规则

满足任一条即可删（删之前先在提交信息里列清单）：

1. 只断言私有函数的调用次数或调用顺序（`mock.assert_called_once_with` 到内部函数）；
2. 同一断言换五组数据参数化，而其中三组走的是同一条分支；
3. 断言的是实现细节而非行为：函数名、模块路径、内部属性名、SQL 字符串原文；
4. 已被 `contract` 层的端到端用例覆盖，且自身不覆盖额外分支；
5. 只为「覆盖率数字」存在，删掉后没有任何行为失去保护。

**不许删**：任何一条 `contract` 层用例；`test_architecture.py` 的六条守卫；
`test_render_fallback.py` 的降级链。

### 迁移期怎么跑

每迁完一个流程，对应旧用例要么改成走新入口，要么按上面的删减规则删。不允许「旧用例
留着不管」，否则收尾时无法判断哪些还在保护行为。

### 日常纪律

- 造插件时同时写 `"allow_network": False`：`initialize()` 起完装载就立刻跑一轮刷新检查，只关 `enable_image` 不管用。
- 不裸 `import core` / `import games.ark`（会撞车），新用例走 `pkg` fixture。
- 路径加载与整包加载**不能在同一用例里混用**：同一个类会变成两个，`isinstance` 静默失效。
- 共用测试池的类别硬编码「常驻」，指令串写 `十连 常驻`，别按 `rule_type` 反推。
- `cancel()` 之后要 `sleep(0)`，否则任务还没退干净。
- 改了 `main.py` 的导入，必须跑 `test_architecture.py::test_runtime_uses_the_game_store`。
- 不对真实随机断言精确水位（`six_counter` / `five_counter` 是随机游走）；验分桶查 `SELECT DISTINCT group_key`。
- 全量 `pytest tests` 要几分钟，只在用户批准时跑；改动用相关用例即可。

## docstring

摘要一行 → 空行 → `Args:` → `Returns:` → `Raises:` → 补充说明，顺序固定。参数写含义与约束，不写类型。
公开函数一律写；`_` 开头的只在行为不直观时留一行摘要。人读的版本在 `docs/MODULES.md` 开头一节。

## 写文档

一个功能只写两样：

1. `docs/RULES.md`：概率、水位、兑换、池型的数字与算法，一张表一行。
2. 踩过的坑进 `docs/ENGINEERING_NOTES.md`，一条一段，写「现象 → 根因 → 现在怎么防」。

不写 PRD、PLAN、issue 单，也不新建 SPEC：单人开发没有排期要协调，功能范围在
`README.md` 与规则的表格里就够。1.0 之前的那批过程文档已从树里删掉（git 历史里查得到），
别再建回来。

规则改了先改 `RULES.md` 那一行，再改代码；只改代码不改规则，下一轮就有人照旧数字用错。
配置项反过来：先改 `_conf_schema.json`，再跑 `tools/build_conf_docs.py` 更新 README 与
`docs/OPERATIONS.md` 里的表；表内是生成物，别手改。
`docs/CONTEXT/` 的四份术语表是写中文的依据（水位、保底、历史、落库这些词的口径）。

### 面向用户的文字

`README.md`、`CHANGELOG.md` 与 `/抽卡帮助` 的文案给玩家看。注释解释为什么，文案只说是什么、变成了什么。

- 一条只写「什么被改成了什么」。好处、防住的问题、和旧行为的对比都不写，能从前一条推出来的也不写。
- 术语只用 README 里解释过的：快照、数据目录、干员、UP 名单、水位、保底、降级。代码里的分层叫法
  （覆盖层、基线、整层、骨架、冷启动）不出现。
- 书面动词、名词宾语：写「缺少干员或 UP 名单时退回插件自带版本」，不写「缺了…时整份退回那份」。
- 每条一句。

改前改后：

```markdown
改前：自动检查拉下来的卡池快照改存到数据目录，不再写进插件目录，装在只读位置也能更新。
改后：自动刷新的卡池快照改存到数据目录。

改前：下载的快照缺了干员或 UP 名单时整份退回插件自带的那份，不会出现池名与干员对不上。
改后：下载的快照缺少干员或 UP 名单时退回插件自带版本。
```

## 运行与预览

`get_astrbot_root()` 取 `os.getcwd()`：在插件目录里跑 python 会生成 `data/cmd_config.json`（含
`jwt_secret`，不得入库）。跑任何脚本前先到 AstrBot 根目录。

`tools/preview_hsr_render.py` 的参数：`--seed` / `--ids` / `--card` / `--single` / `--out`，
默认落 `<plugin_data>/cache/hsr/preview/`，不经过 QQ、不落库。
