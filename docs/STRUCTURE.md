# 目录结构

这份文件说明「什么代码放在哪个目录、为什么放在那里、哪些目录不进版本库」。要找某个模块
干什么，看 `docs/MODULES.md`；要看分层规则与一次抽卡的调用链，看 `docs/ARCHITECTURE.md`。

## 一、目录树

```text
astrbot_plugin_game_gacha/
├── main.py                插件外壳：注册 13 条指令、装载两个游戏、每用户锁、生命周期
├── cli.py                 拆词与选游戏、会话分发 dispatch_session、两条正则的入口
├── help.py                合并两份帮助文案，给 /抽卡帮助
├── updater.py             插件自更新（/抽卡更新）
├── font_fill.py           出图字体的自动补齐
├── _conf_schema.json      配置面板的 schema，键名与 core/settings.py 的字段一一对应
├── metadata.yaml          插件元信息，version 与 main.py 的 PLUGIN_VERSION 同改
├── README.md              用户向说明：指令怎么用、配置项什么意思
├── AGENTS.md              给改代码的 agent 读的约束:不知道就会做错的那几条
├── CONTEXT.md             术语目录，指向 docs/CONTEXT/ 下的四份术语表
│
├── core/                  与游戏无关的件。不许 import games/，不许出现任何一款游戏的专有词
│   ├── engine.py          概率数学：权重、抽星级、星级内选人、水位推进
│   ├── pool.py            卡池骨架 PoolBase：id 与起止时刻
│   ├── pity.py            水位分组：池型 → 组键，历史池每期一组
│   ├── store.py           通用存档：用户、仓库、事务
│   ├── economy.py         抽数经济：建号、新人礼、签到、加减抽数
│   ├── defaults.py        每人一份的默认游戏
│   ├── session.py         全插件唯一的会话表（自选、仓库、反问共用）
│   ├── sandbox.py         沙盒：不落库的临时状态与临时档
│   ├── saves.py           一次抽卡写哪本账（主档 / 隔离历史档 / 沙盒）
│   ├── batch.py           一次多抽的拆词、分批与摘要
│   ├── history_view.py    历史卡池的目录页与版式
│   ├── assets.py          数据目录的两棵树：长期素材 assets/ 与可删的 cache/，加下载写入
│   ├── net.py             请求原语：镜像回退、超时、重试、ETag 快查，不碰文件
│   └── settings.py        配置快照，两处显示上限的共用出口
│
├── app/                   两款游戏各写了一遍、差异只在数据与文案的流程。不许 import games/
│   ├── pull.py            抽卡顺序：定池 → 门 → 抽与入账 → 文案与出图
│   └── warehouse.py       仓库菜单：参数、会话、翻页、退出
│
├── games/                 游戏注册表。扫子包，收它们自报的 GameSpec
│   ├── __init__.py        GameSpec、specs()、find_game()、build()
│   ├── ark/               明日方舟：规则、数据、文案、存档表、出图
│   │   ├── __init__.py    自报 GAME: GameSpec
│   │   ├── runtime.py     运行时：装载、协议实现、动作表
│   │   ├── commands.py    指令体：解析参数、读写存档、拼回复
│   │   ├── service.py     编排：组装规则、算一批、一个事务里入账
│   │   ├── engine.py      概率语义：基础概率、软保底、星级内选人、前 N 抽保底
│   │   ├── pools.py       卡池：规则表读取、快照解析、定池
│   │   ├── store.py       ark.db 的方舟表：水位之外的池内计数与契约
│   │   ├── roster.py      干员名册
│   │   ├── banners.py     PRTS 名单快照
│   │   ├── debut.py       干员入池时点，历史池按开池时刻裁候选
│   │   ├── limited.py     限定池：可出范围、往期 5 倍、降价表
│   │   ├── select.py      选调（累计口径与连续口径）
│   │   ├── linkage.py     联动保底
│   │   ├── choice.py      自选池
│   │   ├── exchange.py    寻访数据契约兑换
│   │   ├── history.py     历史卡池索引
│   │   ├── maintenance.py 惰性清理：过期水位组、已结束池的契约
│   │   ├── warehouse.py   潜能仓库的取数、排序与分档
│   │   ├── views.py       文案与版式
│   │   ├── help.py        帮助文案
│   │   ├── data.py        PRTS 卡池一览的抓取、解析、与官方骨架对齐
│   │   ├── refresh/       抓取包（tools 的实现在这里）
│   │   │   ├── sources.py    地址、镜像表、路径常量、保留字段表
│   │   │   ├── fetch.py      官方两表与 PRTS 接口的抓取、ETag 快查
│   │   │   ├── parse.py      官方表 → 快照、干员表 → 干员字典
│   │   │   ├── snapshot.py   快照的读写、原子写入、按池合并名单
│   │   │   ├── backfill.py   历史子页：年度翻页、回填、合并
│   │   │   ├── limits.py     往期限定降价表：公告解析与估算
│   │   │   ├── checkpoint.py 指纹、快查、重建编排、热重载
│   │   │   └── cli.py        argparse 薄壳：main / limits_main
│   │   └── render/        出图：素材、版式、绘制、特效、预热、入口
│   └── hsr/               崩坏星穹铁道：同上的分层
│       ├── __init__.py    自报 GAME: GameSpec
│       ├── runtime.py     运行时：装载、协议实现、动作表（与方舟的 runtime.py 同形）
│       ├── service.py     编排：定池、抽与入账、文案
│       ├── commands.py    指令体
│       ├── engine.py      5★ 与 4★ 两条独立保底曲线
│       ├── pools.py       四种池型与参数
│       ├── store.py       hsr.db 的星铁表
│       ├── roster.py      角色与光锥名册
│       ├── history.py     历史跃迁
│       ├── refresh/       抓取包：sources / fetch / parse / snapshot / site / checkpoint / cli
│       ├── views.py       文案与版式
│       ├── help.py        帮助文案
│       └── render/        出图
│
├── resources/             随包资源，进版本库。只读，插件运行时不再写
│   ├── ark/
│   │   ├── pool_rules.json    类别映射、基础池、UP 份额、选调、井与契约、自选名额
│   │   ├── pity_groups.json   池型 → 水位组
│   │   ├── limits.json        往期限定的降价日
│   │   ├── snapshot/          卡池、干员、PRTS 名单三份快照
│   │   ├── fonts/fonts.json   字体首选顺序（由用户手改）
│   │   └── ui/                出图素材
│   └── hsr/
│       ├── pool_rules.json    四种池型的概率参数
│       ├── pools.json         卡池快照
│       ├── roster.json        角色与光锥名册
│       └── ui/                出图素材（四份映射、背景、命途图标必进版本库）
│
├── tools/                 命令行入口，薄壳：argparse + 调用 + print，实现都在 games/*/refresh/
│   ├── build_data.py            方舟三份快照
│   ├── build_limits.py          方舟降价表
│   ├── build_hsr_data.py        星铁两份快照
│   ├── build_hsr_render_assets.py 星铁出图素材
│   ├── build_hsr_path_icons.py  星铁命途图标
│   ├── preview_hsr_render.py    星铁出图预览，不经过 QQ、不落库
│   └── selfcheck.py             自检
│
├── tests/                 61 个用例文件，1.7 万行
└── docs/                  见下一节
```

## 二、docs/ 里放什么

| 路径 | 给谁读 | 内容 |
|---|---|---|
| `docs/STRUCTURE.md` | 人 | 本文件：目录与归属 |
| `docs/ARCHITECTURE.md` | 人 | 分层、边界、一次抽卡的调用链、数据流、扩展点 |
| `docs/MODULES.md` | 人 | 逐个模块：做什么、公开什么、与谁相邻 |
| `docs/API.md` | 人 | 对外契约：`__all__` 里的名字与签名 |
| `docs/OPERATIONS.md` | 人 | 配置项、指令清单、数据目录、出问题怎么查 |
| `docs/ENGINEERING_NOTES.md` | 人 | 出过的问题与技术细节 |
| `docs/CONTEXT/*.md` | 人 + agent | 四份术语表，写中文时的用词依据 |
| `docs/adr/` | 人 + agent | 长期技术取舍 |
| `docs/RULES.md` | 人 | 规则口径：概率、水位、兑换、池型 |

`docs/walkthroughs/` 下的四篇走查按一次真实请求走一遍抽卡、历史沙盒、
仓库、兑换，读代码从那里最快。开发流程与按任务的步骤在 `skills/gacha-dev/`。

## 三、运行期数据放在哪

插件目录里**不写运行状态**。存档、素材、出图结果全在 AstrBot 的
`data/plugin_data/astrbot_plugin_game_gacha/` 下：

| 路径 | 内容 | 能不能删 |
|---|---|---|
| `ark.db` | 方舟存档（水位、仓库、契约、自选） | 不能 |
| `hsr.db` | 星铁存档 | 不能 |
| `default_game.json` | 每人一份的默认游戏 | 不能 |
| `refresh_state.json` / `hsr_refresh_state.json` | 上次成功拉取的指纹 | 能，下次刷新会重拉 |
| `assets/ark/`、`assets/hsr/` | 十连卡上要用的图：方舟半身像、星铁角色卡面与光锥小图 | 能，装载后会重新下齐 |
| `assets/ark/snapshot/`、`assets/hsr/snapshot/` | 刷新出来的卡池数据，压过包内基线 | 能，退回基线后下次检查重拉 |
| `assets/ark/limits.json` | 刷新重算的往期限定降价表，压过包内基线 | 能，退回基线后下次检查重算 |
| `assets/hsr/ui/` | 星铁四份出图映射的副本，站点刷新写这一份 | 能，退回随包那四份，下次体检重补 |
| `cache/ark/`、`cache/hsr/` | 单抽才用的大图、按需补下的小图标与出图结果 | 能，删了只影响下次出图的等待 |

两棵树的分界线是「十连用不用得上」：十连每张都要的图放 `assets/`，装载后自动下载；
只在单抽大图里用的立绘（方舟精一立绘、星铁光锥 450px）与属性图标放 `cache/`，用到才下。
目录名按 `game_id` 分，两个游戏互不覆盖；路径由
`core/assets.py` 拼，各游戏不自己写 `data_dir / "cache"`。

## 四、哪些目录不在 git 里

| 路径 | 原因 |
|---|---|
| `data/plugin_data/...` | 运行状态：存档、素材、出图结果 |
| `__pycache__/` | 字节码 |
| 字体文件本身 | 体积大，由 `font_fill.py` 按 `fonts.json` 的地址下到 `<data>/assets/fonts/`；`fonts.json` 本身进版本库 |

仓库里不再有 `data/` 与 `cache/` 两个目录。早先跑脚本时留下的 `data/cmd_config.json`
含 `jwt_secret`，已经清掉；要跑 python 就在 AstrBot 根目录跑，别在插件目录里跑。

星铁出图的四份映射、`warp-bg.webp` 与 `path_icons/*.png` **必须**进版本库：缺了不报错，
只会安静画错。

## 五、规模

| 层 | 规模 | 说明 |
|---|---|---|
| `core/` | 约 3.8 千行，15 个模块 | 每个模块都在 `__all__` 里声明对外名字 |
| `app/` | 约 0.5 千行，2 个模块 | 同上 |
| `games/ark/` | 约 1.2 万行，21 个模块 + `refresh/` 9 个 + `render/` 8 个 | 方舟的规则、数据、文案、出图 |
| `games/hsr/` | 约 0.6 万行，11 个模块 + `refresh/` 8 个 + `render/` 7 个 | 星铁的规则、数据、文案、出图 |
| 外壳 5 个文件 | 约 2 千行 | 指令注册、拆词、帮助、自更新、字体 |
| `tools/` | 约 1.4 千行 | 薄壳 CLI |
| `tests/` | 约 1.7 万行，61 个文件 | 边界、契约、回归 |

模块规模不是均匀的：`games/ark/refresh/`、`commands.py`、`pools.py` 三处占了方舟层
将近一半，因为它们各是一整件事（抓取、指令、卡池规则），分开会让「只有一份实现」这条
约定守不住。
