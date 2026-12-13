# 模块说明

逐个模块说清三件事：**做什么、对外给什么、与谁相邻**。分层规则与调用链在
`docs/ARCHITECTURE.md`，对外契约的签名在 `docs/API.md`。

读法：

- 「对外」一列，`__all__` 里有几个名字就写几个，那是包外唯一能 import 的东西；写「协议」
  表示它只通过运行时被外壳调用，包外不该直接用它。
- 「依赖」一列只写跨包方向。同包内互相 import 不列，看代码更快。
- 标了「不做什么」的模块，那条约束有测试检查。

## core/ — 与游戏无关

| 模块 | 做什么 | 对外 | 依赖 |
|---|---|---|---|
| `engine.py` | 概率数学：按水位算各星级权重、按权重落一个星级、星级内按权重选人、出最高星级后水位重新计数。它不知道一套概率最多几星，`top_star` 由调用方传 | 11 个：`weights` / `pick_star` / `pick_member` / `pick_member_weighted` / `member_weights` / `advance` / `raise_floor` / `six_rate` / `distance_to_hard_pity` / `RandomLike` / `DEFAULT_TOP_STAR` | 不 import 任何别的包 |
| `pool.py` | 卡池骨架 `PoolBase`：id、开池与结束时刻、`is_active` | 1 个：`PoolBase` | 无 |
| `pity.py` | 水位分组：池型 → 组键。限定池结束后重新开始计数、常驻池跨池继承都靠这张表；历史池每期单独一组 | 10 个：`PityGroups` / `SnapshotLike` / `StoreLike` / `load_pity_groups` / `purge_expired` / `history_group_key` / `is_history_group` / `DEFAULT_GROUP` / `GROUP_SEPARATOR` / `HISTORY_PREFIX` | 无 |
| `store.py` | 通用存档：连接、用户与仓库两张表、事务边界 `Transaction`；存档改名时的一次性认领 | 4 个：`Store` / `Transaction` / `table_names` / `adopt_legacy_db` | 无 |
| `economy.py` | 抽数经济：建号与新人礼、签到、管理员加减、时间格式 | 14 个：`ensure_user` / `sign_in` / `adjust` / 三个结果类 / 时间函数与常量 | `store` |
| `defaults.py` | 每人一份的默认游戏，跨群通用 | 3 个：`Defaults` / `FILE_NAME` / `VERSION` | 无 |
| `session.py` | 全插件唯一的会话表，键 `(uid, platform)`，同一人最多一条 | 15 个：`Session` / `open` / `get` / `drop` / `takeover_note` / 确认与取消词表等 | 无 |
| `sandbox.py` | 沙盒：临时状态、临时档、到期回收，不让结果落主档 | 15 个：`enter` / `drop` / `toggle` / `active` / `reap` / `rt_for` / `store_for` / `remaining` 等 | `store`（只经协议） |
| `saves.py` | 一次抽卡写哪本账（主档 / 隔离历史档 / 沙盒），以及仓库该读哪本 | 22 个：`plan_for` / `Plan` / `warehouse_scope` / `shadow_uid` / `is_shadow` / 各视图常量 | 无 |
| `batch.py` | 一次多抽：从词尾读次数、按批跑、汇总成一条摘要 | 10 个：`split_count` / `Split` / `run_batches` / `Run` / `render_summary` / `title` 等 | 无 |
| `history_view.py` | 历史卡池的目录页：年份页、类别页、定位失败的说辞、沙盒标识 | 14 个：`parse_args` / `render_page` / `render_category` / `render_match_problem` / 版面常量 | 无 |
| `assets.py` | 运行期两棵树：`assets/<game_id>/` 放长期素材、`cache/<game_id>/` 放可删的中间产物；字体单独一棵共享树 `assets/fonts/`；升级时把老目录搬一次；下载一张图落到指定路径 | 7 个：`assets_dir` / `cache_dir` / `font_dir` / `download` / `migrate_tree` / `ASSETS_DIR` / `CACHE_DIR` | `net` |
| `net.py` | 请求原语：三镜像回退、超时、重试、ETag 条件请求。只发请求不写文件，失败只抛 `FetchError`（`RuntimeError` 的子类） | 5 个：`FetchError` / `mirror_urls` / `request_bytes` / `request_text` / `probe_etag` | 无 |
| `settings.py` | 一次指令内的配置快照；显示上限与运行旋钮（时效、条数、抽数修改上限）的唯一出口 | 37 个：`Settings` / 各默认值与取值范围常量 | 无 |

**不做什么**：`core/` 里不出现任何一款游戏的专有词，也不 import `games/`。这条由
`tests/test_architecture.py` 查。

## app/ — 两款游戏抄了一遍的流程

| 模块 | 做什么 | 对外 | 依赖 |
|---|---|---|---|
| `pull.py` | 抽卡顺序：定池 → 门（自选未选定就拦）→ 抽与入账 → 文案与出图。游戏侧只填这四个方法 | 3 个：`run` / `Prepared` / `Reply` | `core` |
| `warehouse.py` | 仓库菜单：参数解析、读哪本账、切页、会话接管与裸消息 | 11 个：`parse_args` / `Args` / `Spec` / `Page` / `View` / `open_session` / `handle_free_text` / `slice_page` / `select_view` / `consume` / `close_text` | `core` |

**不做什么**：`app/` 不许 import 具体游戏，也不许出现游戏专有词；不碰数据库连接、不写
文案。

## games/ — 注册表

| 模块 | 做什么 | 对外 | 依赖 |
|---|---|---|---|
| `__init__.py` | 扫 `games/` 下的子包，收它们自报的 `GameSpec`；按 `prefix` 或 `game_id` 把参数里的词翻成游戏；按注册顺序造出运行时；把各游戏自报的旧 id 摊平成别名表 | 5 个：`GameSpec` / `specs` / `find_game` / `build` / `aliases` | 各游戏包（只在 `build` 时） |

加游戏的完整步骤见 `docs/ENGINEERING_NOTES.md`；协议清单见
`docs/adr/0002-runtime-protocol.md`。

## games/ark/ — 明日方舟

| 模块 | 做什么 | 关键入口 |
|---|---|---|
| `runtime.py` | 运行时：读数据、建表、动作表、协议实现、刷新转发 | `ArkRuntime` |
| `commands.py` | 指令体：解析参数、读写存档、拼回复；`_ArkPull` 是抽卡四步的方舟实现 | `cmd_*` / `pull` / `on_choice_free_text` / `on_warehouse_free_text` |
| `service.py` | 编排：把规则组装出来、算一批、在一个事务里入账 | `draw_and_commit` / `up_targets` / `exchange_offer` |
| `engine.py` | 概率语义：2/8/50/40 的基础概率、51 抽起加 2%、星级内选人、前 N 抽必出 5★ | `draw_batch` / `UpTargets` / `candidates` |
| `pools.py` | 卡池：规则表读取、快照解析、分类、定池 | `choose_pool` / `Snapshot` / `Pool` / `load_*` |
| `store.py` | `ark.db` 里方舟的五张表：池内抽数、选调、契约、自选名单 | `Store` / `PullState` / `commit_pulls` / `exchange_contracts` |
| `roster.py` | 干员字典：id、名字、星级、基础池 | `Roster` / `load_roster` |
| `banners.py` | PRTS 名单：池名与 UP 干员，按 `pool_id` 套到卡池上 | `BannerBook` / `load_banners` |
| `debut.py` | 干员的入池时点：历史池按开池时刻裁候选，中坚池开前的老干员还原进标准池 | `build` / `DebutIndex` |
| `limited.py` | 限定池：同系列可出范围、往期 5 倍权重、降价表 | `build_index` / `scope_for` / `load_discounts` |
| `select.py` | 选调：累计口径与连续口径，到档后下一次 6★ 必为 UP | `SelectBook` / `SelectState` |
| `linkage.py` | 联动保底：旧代「前 120 抽必得」与新代「每 120 抽必得」 | `LinkageBook` / `rule_of` |
| `choice.py` | 自选池：名额、每人份额、候选名单的解析与校验 | `build` / `ChoicePool` / `parse` |
| `exchange.py` | 寻访数据契约的三档兑换（75 / 200 / 300） | `offer_for` / `resolve` / `parse_tier` |
| `history.py` | 历史池索引：哪些算、叫什么、怎么按名字与档期找 | `build` / `resolve` / `Index` |
| `maintenance.py` | 惰性结算：清掉已过期的水位组、已结束池的契约与自选记录 | `purge_expired_pity` / `purge_finished_limited` |
| `warehouse.py` | 潜能仓库的取数、排序、分档、页码 | `build` / `filter_entries` / `star_counts` |
| `views.py` | 文案与版式：卡池列表、抽卡结果、兑换、仓库、自选 | `render_*` 系列 |
| `help.py` | `/抽卡帮助` 的方舟一节 | `render_help` |
| `data.py` | PRTS 卡池一览的抓取、HTML 解析、与官方骨架四级对齐 | `parse_banners` / `align_banners` / `fetch_banners_html` |
| `refresh/` | 抓取包：地址、抓取、解析、快照读写、历史回填、降价表、检查点、CLI 薄壳；`tools/build_data.py` 与 `tools/build_limits.py` 的实现都在这里 | `refresh_checkpoint` / `main` / `limits_main` |

**不做什么**：不 import `games/hsr/`；不重写 `core/` 的通用数学；不把仓库与抽卡的顺序再写
一遍（用 `app/`）。

### games/ark/render/

| 模块 | 做什么 | 关键入口 |
|---|---|---|
| `__init__.py` | 出图包的门面：元素表、素材、立绘缓存、光效、文字、合成 | `Renderer` / `Assets` / `PortraitStore` / `CardItem` |
| `assets.py` | 按需读 `resources/ark/ui/` 的贴图；字体先找 `<data>/assets/fonts/`，再退回包内 | `Assets` |
| `layout.py` | 参数表：画布、卡片、立绘、星级条、光效、单抽元素表 | 版面常量与 `Layout` |
| `draw.py` | 十连画一排压叠竖卡；单抽按元素表画一张大图 | `Renderer` 的绘制方法 |
| `effects.py` | 程序生成的光效与图层：混合模式、着色、渐变、暗角、碎光 | 光效函数 |
| `text.py` | 文字：白字 + 半透明黑描边，按字体分段累加 | `draw_text` |
| `portraits.py` | 立绘的下载、验图与缓存，装一张就在下一次绘制前可用 | `PortraitStore` |
| `glue.py` | 胶水：把抽取结果变成一张 PNG；出图关着或失败时安静退成文字 | `setup_renderer` / `render_result_image` |

## games/hsr/ — 崩坏：星穹铁道

| 模块 | 做什么 | 关键入口 |
|---|---|---|
| `runtime.py` | 运行时：读数据、建表、动作表、协议实现、刷新转发（与方舟的 `runtime.py` 同形） | `HsrRuntime` |
| `service.py` | 编排：定池、抽与入账、拼文案 | `_HsrPull` |
| `commands.py` | 指令体：解析参数、拼回复 | `cmd_*` / `pull` |
| `engine.py` | 5★ 与 4★ 两条各走各的曲线；四种池型只在参数与候选来源上不同 | `draw` / `Params` / `Rules` |
| `pools.py` | 四种池型：角色活动、光锥活动、联动、常驻 | `Pool` / `load_pools` |
| `store.py` | `hsr.db` 里星铁的表：水位一张 | `Store` |
| `roster.py` | 角色与光锥名册 | `Roster` |
| `history.py` | 历史跃迁：首次角色、首次光锥 | `build` / `Index` |
| `refresh/` | 抓取包：B站 wiki 卡池、StarRailRes 名册、站点素材映射，热重载 | `checkpoint` / `refresh_pools` / `hsr_data_main` / `render_assets_main` |
| `views.py` | 文案：抽卡结果、卡池、签到 | `render_*` 系列 |
| `help.py` | `/抽卡帮助` 的星铁一节与动作清单 | `render_help` / `COMMANDS` |

### games/hsr/render/

| 模块 | 做什么 | 关键入口 |
|---|---|---|
| `__init__.py` | 十连结果图的门面，照抄 hsr.wishsimulator.app 的结果页 | `Renderer` / `CardItem` |
| `assets.py` | 随包资源与下载下来的图：只读 `resources/hsr/`；卡面写 `assets/hsr/`，小图标写 `cache/hsr/`；字体读 `<data>/assets/fonts/` 再退回包内，链首缺字时整槽换链 | `Assets`（共用实例 `STORE`）／`verify_text_coverage` |
| `layout.py` | 版面常量，逐条抄自参考站点的样式表 | 版面常量 |
| `draw.py` | 渐变、光效、单卡、拼版 | 绘制函数 |
| `text.py` | 字体加载与两处对齐细节 | `draw_text` |
| `portraits.py` | 卡面立绘：下载、存放与取景；站点映射改版后由 `reload_maps()` 重新读盘 | 取图函数 / `reload_maps` |
| `glue.py` | 按配置决定要不要画，画完落盘，失败退成文字 | `setup_renderer` / `render_result_image` |

## 外壳

| 文件 | 做什么 | 约束 |
|---|---|---|
| `main.py` | 注册 13 条指令、装载两个游戏、每用户锁、生命周期、两条正则 | `@filter.command` **必须**写在这里：AstrBot 用 `handler.__module__` 找插件，写在子模块会被不报错地跳过 |
| `cli.py` | 拆一条指令为「游戏 + 动作 + 参数」，分发会话，合并帮助 | 只经 `games/` 注册表认识游戏，不 import 具体游戏包 |
| `help.py` | 与游戏无关的通用入口清单 | 不写某一款游戏的规则 |
| `updater.py` | 定时刷新调度：到点调用各游戏的 `refresh()` | 不读任何游戏数据 |
| `font_fill.py` | 按 `fonts.json` 把缺的字体补到 `<data>/assets/fonts/`，包内已有的拷一次，文件头不是字体就丢弃 | 只补链尾，不动用户的首选顺序 |
