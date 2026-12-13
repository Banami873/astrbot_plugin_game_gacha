# 工程细节与踩坑记录

`AGENTS.md` 只留「不知道就会做错」的判据，这里放它们的来龙去脉、实现位置和验证方法。
改到相关模块时读对应小节；平时不用通读。

---

## 自动刷新（v0.3.1）

外壳每天在 `check_times` 指定的时刻逐游戏调 `refresh()`。抓取与热重载的实现：
`games/ark/refresh/`（ETag 快查 + PRTS 修订时间戳 + limits 重算）、
`games/hsr/refresh/`（全量即检查 + 站点 JS 哈希体检）。

- `tools/build_data.py`、`build_limits.py`、`build_hsr_data.py`、`build_hsr_render_assets.py`
  已全部变成薄壳 CLI，实现只有一份，改逻辑去 `games/*/refresh/`。
- `refresh_checkpoint` 的 state 只在快照成功落盘后更新；重载失败保留旧数据。
- **PRTS 快查的 `rvlimit` 老坑（2026-12 修）**：`fetch_prts_revisions` 一条请求同时查
  「干员一览」「卡池一览」两页，MediaWiki 禁止「多页面 + `rvlimit`」混用。带 `rvlimit=1`
  时 PRTS 返回 HTTP 200，但 body 是 `{"error":{"code":"invalidparammix",...}}`——没有
  `query` 键，解析便抛 `KeyError: 'query'`，日志写成「PRTS 修订时间戳结构不认识」。PRTS
  升级 MediaWiki 后开始严格校验这个组合，以前能过。`rvprop=timestamp` 本身只回每页最新
  一次修订，`rvlimit` 是冗余的，去掉即可（自动检查用的 URL 本来就没写它）。
  修复只让快查恢复运转，**不触发全量重建**；快照停在旧版本时，仍需跑一次
  `tools/build_data.py` 才会更新到当期。
- limits 公告解析流水线未立项（抓什么还没调研）。
- 手动入口 `/抽卡更新 [游戏]`（管理员）：共用 `updater.run_checks` 与一把 `_refresh_lock`，
  先回执、后台跑、跑完把每游戏一行摘要推回原会话。

## 游戏装载与协议

协议清单以 `docs/adr/0002-runtime-protocol.md` 为准，三组：

- **身份三**：`game_id` / `prefix` / `display_name`；
- **必选四**：`load(data_dir)` / `help_text()` / `action_table()` / `run(action, event, args)`；
- **可选三**：`on_free_text(event, current)` / `refresh()` / `stop_preload()`。

`action_table()` 是必选，因为 `cli.py` 直接调用它、没有 `getattr` 兜底；缺了它，玩家发
`/抽卡帮助` 时才会 `AttributeError`。另两个可选方法在调用点都有兜底。
`pull` / `active_pools` 已从协议降为内部方法（测试与刷新还在用）。

**发现靠读属性，不靠 import 副作用**：`games/__init__.py` 用 `pkgutil` 扫子包、读各包的
`GAME: GameSpec(game_id, prefix, display_name, create)`；单个包导入失败只记日志并跳过。
`build(shell)` 出 `{game_id: 运行时}`，`initialize()` 遍历它逐个 `await game.load(data_dir)`，
装载前把 `shell`、`signin_reward`、`newbie_bonus` 塞进去——所以指令体的第一个参数是运行时，
跨游戏的身份与锁走 `rt.shell._identity()` / `rt.shell._lock_for()`。
`main.py` 里只剩 `cli.dispatch(verb)` / `cli.dispatch_action()` 这一种转调。

## 用例层 `app/`

放「两款游戏各写了一遍、差异只在数据与文案」的流程。目前两个模块：

- `app/warehouse.py`：仓库的参数解析、读哪本账、分页、会话接管；
- `app/pull.py`：抽卡的顺序编排（定池之后 → 落库方案 → 抽与入账 → 出图 → 文字）。

游戏侧提供数据与文案，`app/` 提供顺序。`app/` 里不许出现任何一款游戏的名字，也不许
import 具体游戏包，两条都由 `tests/test_architecture.py` 守着。

**为什么兑换没有抽进 `app/`**：星铁的星芒 / 余烬没有目标参数也没有候选，方舟三档全部
需要目标与候选；失败判断的顺序与写入目标也不同。差异在流程本身，不符合「只差数据与
文案」的判据。

**为什么三种自选只抽了会话开关**：三条路的阶段数不同（方舟两段带预览确认、星缘无预览、
常驻自选靠 `payload["item"]` 判阶段），抽成一条状态机要带 7 个回调与若干例外分支。
只把逐字相同的部分（开会话、顶掉旧会话的附注、把消息从 LLM 截下来）放进共用层。


## 加一个游戏

1. `games/` 下新建一个自报 `GAME: GameSpec(...)` 的包：自己的 store 表、自己的 engine、
   自己的 runtime 与 commands，`core/` 一行不动；
2. `main.py` 只为它的指令名加 `@filter.command` 装饰器。

星铁已按这条路走通。FGO、蔚蓝档案能否套进 core 的四件
（权重+软保底、星级内分配、抬下限、候选过滤）已做过纸上推演，结论写进
`docs/RULES.md` 相应表格旁。

## 测试细节

- **为什么不能裸 `import core`**：会与 AstrBot 进程里的同名模块撞车。新用例一律走 `pkg`
  fixture（`package_module("…")`，即 `data.plugins.<插件名>` 整包导入）。
  `load_module` / `pools_mod` 是路径加载，**两种加载方式不能在同一用例里混用**——同一个类
  会变成两个，`isinstance` 与 `==` 会静默失效（原因写在 `tests/conftest.py` 顶部）。
- **共用测试池的类别硬编码「常驻」**（`tests/conftest.py` 的 `pool` 夹具），所以用例里的
  指令串写 `十连 常驻`，别按 `rule_type` 反推类别。
- **星铁选池的 `featured` 池永远能被唯一定下来**（`Scope("限定")` 带 `featured=True`，
  `Scope("复刻")` 带 `False`）：拿真实池测「歧义」永远测不出来，要么合成池，
  要么显式 `featured=False`。
- **`task.cancel()` 之后 `cancelled()` 可能仍是 False**：同一事件循环里要
  `await asyncio.sleep(0)` 才落地（v0.4 反问的提醒任务踩过）。
- **`initialize()` 里的接线没有普通用例守着**：测试都用 `__new__` 造插件实例绕开
  `__init__`，「`main.py` 建库用错了 `Store`」这种错会让全量用例全部通过、线上第一条指令就崩。
  改动 `main.py` 的导入后，跑 `tests/test_architecture.py::test_runtime_uses_the_game_store`。

## 数据抓取与快照

- **PRTS 有 WAF**：抓取统一用 `games/ark/data.py` 的 `BROWSER_HEADERS`（按
  `Sec-Fetch-*` 判浏览器，只带 UA 会 403）。别另写一套头；header 名多一个冒号会让
  `putheader` 抛 `ValueError`——那不是 `OSError`，抓取函数的 `except` 捕不到，整趟直接崩。
- **宁缺毋滥**：页面里的池记录少于 `MIN_BANNERS` 时整趟失败，不拿残缺名单覆盖快照——
  否则大半池的 UP 会被洗成「未获取」。
- **B 站 wiki 会回 429/567**（「稍后再来」）：`fetch_text` 已按 2/4 秒自动重试三次，耗尽后
  抛错退出。**别把网络失败当成「数据有差异」去改数据**——`--check` 只抓取比对、不写文件，
  有差异才退出码 1，两者要看输出区分。
- **B 站 wiki 从 2026-12 起要求 `Referer`**：`api.php` 对不带 Referer 的请求一律回 567，
  换浏览器 UA 也一样（`index.php?action=raw`、`rest.php` 同样 567）。带
  `Referer: https://wiki.biligame.com/sr/` 就正常返回。`fetch_text()` 只对 `biligame.com`
  的地址补这个头（常量 `WIKI_SITE`），名册的 jsDelivr / ghproxy / GitHub raw 三个源照旧只带 UA。
  星铁每日自动刷新原本会一直卡在这里。
- **刷新是幂等的，别把「玩家觉得缺」当快照过期**：星铁 `collect()` 重跑出来的池与名册与仓库
  逐条一致，就说明上游没变。`pools.json` 在 2026-11-22 就已经抓到 12-02 才开的 068 期——wiki
  会提前排档期。历史卡池「只到版本上半」属于收录范围问题，跑刷新补不出来。
- **快照分两层，运行时别写包内**：包内 `resources/ark/snapshot/` 与 `resources/hsr/` 是随包的
  冷启动基线，由 `tools/build_data.py`、`tools/build_hsr_data.py` 与 refresh 的 CLI 重建、发版时
  提交；运行时刷新改写 `<plugin_data>/assets/ark/snapshot/`、`<plugin_data>/assets/hsr/snapshot/`。
  以前两者是同一个路径，于是每自动刷新一次 git 工作区就脏一批——`fetched_at` 每轮都变（玩家还会
  看到「数据更新于」），内容一个字没改也照脏；市场安装的插件目录也未必可写。读的时候按落盘时间
  **整层**选：覆盖层三份齐全、且不旧于基线才用它，缺一份就退回基线。做成整层是因为骨架与名单
  必须同代——新池配旧名单会让池名与干员对不上，比读到旧数据难查得多。星铁那三份（卡池、名册、
  概率参数）是 2026-12 补上的同一套规则，此前它的每日刷新一直往包内写。`limits.json` 单占一份，
  同一条规则但不必整层判断：刷新写 `<plugin_data>/assets/ark/limits.json`，装载时那份不旧于
  基线就用它，否则退回 `resources/ark/limits.json`。`refresh_checkpoint` 的 `limits_path`
  因此没有默认值——默认值只会落回包内，把持久化数据写进插件目录。
- **星铁的四份出图映射也分两层**：站点刷新改写 `<plugin_data>/assets/hsr/ui/`，包内
  `resources/hsr/ui/` 只作基线。装载与每次体检前先 `seed_map_layer()` 把缺的、比基线旧的补过去，
  之后读、写、体检都看覆盖层；命途徽章 `path_icons/*.png` 只随包（Pillow 不能光栅化 SVG），
  体检时要单独指过去，否则会一直报「缺 9 个」。覆盖层里缺哪份映射时 `reload_maps()` 逐份退回
  包内同名文件，不把整张表清空。
- **`tools/build_data.py` 之后必须跟一次 `tools/build_limits.py`**，否则新限定池进不了
  契约 200 档名单，红在 `tests/test_exchange.py::TestLimitsTableIsInSync`（故意的）。
  `build_limits.py` 没有 `--offline`，自检开关是 `--check`。

## 抓取与素材：代码放在哪

三件事都是「为什么这样分」，改结构之前先看这里。

**网络与写文件分两层。** `core/net.py` 只发请求：拿到字节，或者抛 `FetchError`。字节写到
哪个文件由调用方决定——抓取包用自己的 `snapshot.py`，出图素材用
`core/assets.py::download`。两个游戏的上游、超时、镜像都不一样，但「怎么发一个不会被拦掉的
请求」是同一件事，这部分只写一份。

**抓取没进 `app/`。** `app/` 的门槛是「同一段流程写了两遍，只有数据与文案不同」
（`docs/ARCHITECTURE.md` 第一节）。方舟抓的是结构化 JSON 加规则表，星铁抓的是 wiki 模板文本加
同名子页，两边的解析代码没有一句能共用。抽出来只会得到一个带十几个回调的空壳，所以
`app/` 到现在只有仓库菜单与抽卡顺序两个流程。

**站点映射留在星铁的抓取包里**（`games/hsr/refresh/site.py`）。它写的是
`resources/hsr/ui/` 下的出图文件，但触发条件是「站点 JS 入口哈希变了」，与卡池抓取共用
同一个检查点和同一趟网络请求。搬到 `render/` 会让渲染层开始关心站点版本，而出图只需要一份
映射表。

与它配套的一条规矩：写文件的人负责通知读文件的人。`site.py` 写完映射表后调
`render.portraits.reload_maps()` 重新读盘，不直接改对方的模块级常量；`portraits` 仍然只读
盘、不联网。

## 素材预热与出图让路（2026-12）

**两棵树按「十连用不用得上」分，不再按「重下要多久」分。** 方舟精一立绘 318 张共 168 MB，
重下要五分钟，按旧口径该留在 `assets/`；可它只在单抽大图里出现，装完就全量下等于替从不单抽
的人付五分钟和 168 MB。现在十连每张都要的图进 `assets/` 并预热，单抽才用的进 `cache/` 用到
才下。删缓存只让下一次单抽多等几秒，十连不缺图。

**预热只下「当期能出的」。** 名册全集里有一批人当期哪个池都抽不到（联动的 19 人、往期限定），
先下他们只会让真正会用到的人排在后面。`runtime.preload_targets()` 按当期在开池的候选排，
每个池从 6★/5★ 往下数；历史池在配置里开着时才把能抽的那几张加进来，关着就只下当期——否则
一次安装要多花几分钟下用不到的图。

**抽卡要下新图时，预热让路。** PRTS 限 1 请求/秒，预热与抽卡共用同一个节流，预热不停，抽卡
每张图都得排在它后面。`core/assets.render_scope()` 记「有人出图」，预热在两张图之间查一次，
有人出图就等。反过来不成立：预热的下载不受出图总时限约束——一个是进程级计数，一个是线程级
截止时刻，时限记在出图那个线程上。

**出图有下载预算，默认 15 秒，可在配置面板改。** 星铁单张图失败要重试 3 次 × 40 秒，渲染又是串行的；一次十连缺
五张就是十分钟不回消息，而抽数早就入账了。`render_scope()` 给这一次出图一个截止时刻，到点
缺的图按占位画，下次抽到再试。

**预热在两个地方起。** 装载时起一次，每次 `refresh()` 跑完再起一次（已下过的跳过，实际只下
新来的）。两条都留在游戏内部，不进运行时协议：`refresh` 本来就在协议里，外壳不需要知道
预热这回事。

## 出图素材契约（星铁）

四份映射、`warp-bg.webp` 与 `path_icons/*.png` 必须进库（用例
`tests/test_hsr_render.py::test_shipped_render_assets` 钉着）。缺了不会
报错，只会安静画错：

- 立绘退回 StarRailRes 方图却仍按站点取景表量 → 人物放大裁切；
- 光锥图被塞进 53:74 → 拉变形；
- 命途徽章整块消失（PNG 只能靠本机 Chrome 光栅化，运行时补不出来）。

反之字体文件（`*.ttf` / `*.otf` / `*.woff2`）不进库——字体由 `font_fill` 按各
`fonts.json` 的 `sources` 在运行时补到 `<data>/assets/fonts/`，`fonts.json` 本身是手工配置要进库。

**下载下来的图也不进库**，它们落在数据目录的两棵树里（`docs/STRUCTURE.md` 第三节）：
`assets/<game_id>/` 是十连卡上要用的卡面与半身像，`cache/<game_id>/` 是单抽才用的大图、
按需补下的小图标与出图结果。两棵树都在 AstrBot 的 `data/plugin_data/` 下，插件目录里不再有
`data/` 与 `cache/`——早先版本把立绘放在插件目录的 `cache/` 里，1.0 升级时由
`core/assets.py::migrate_tree` 搬一次。

### 站点只收录 82 个角色（2026-12 实测）

名册 89 人，站点的角色数据表只有 82 人，`splash-art/` 也是 82 个文件，两边 id 集合与
`splash-map.json` 的 82 条完全相同。缺的 7 个没有横版卡面：

| id | 角色 | id | 角色 |
|---|---|---|---|
| 1224 | 三月七•巡猎 | 1510 | 姬子•启行 |
| 1503 | 真珠 | 1512 | 知更鸟•晴歌 |
| 1508 | 远坂凛 | 1513 | 砂金•戏浪 |
| 1509 | 吉尔伽美什 | | |

- 站点更新到 4.7（表里有 1511 星神★阿哈，11-11 上线），所以不是整体滞后，是这 7 个它没收。
- 站点源码仓库 `github.com/AguzzTN54/HSR-Warp-Simulator`（站点 JS 里留的地址）：`splash-art/`
  同样 82 张，没有这 7 个；最后推送 2026-06-01，比站点还旧。
- StarRailRes 只有 `image/character_portrait/<id>.png`（2048² 方图），没有 `character_splash`。
- 结论：**这两处都补不进 `splash-map.json`**，这 7 个继续走 `portrait()` 的方图。换别的图源要
  同时换 `card-offset.json` / `splash-single-offset.json` 的取景条目，否则人物整张错位（见
  `portraits.py` 顶部）。

**抓站点很慢，且依赖单个大 chunk**：`collect_js()` 从首页递归到 55 个 chunk、约 750 KB，当前
网络下 12.5 分钟，其中十几个 chunk 会超时。卡面资源表（`/src/images/characters/splash-art/`）
挂在 `nodes/0.<hash>.js`（约 170 KB）里；这一个 chunk 抓不到，`slug_to_file()` 与
`light_cone_map()` 都返回空表。`rebuild_site_maps()` 现在空表不写盘、沿用旧文件，摘要里写
「沿用旧表」——否则一次超时会把光锥卡面全换成图标。

## 字体

两处配置：`resources/ark/fonts/fonts.json`、`resources/hsr/ui/fonts.json`。方舟首选思源宋体
`SourceHanSerifCN-Heavy`；星铁首选站点自己用的中文 web 字体 `StarRail_ZH_Web`（对应
`optimized_zh_web.woff2`，155 KB 子集），链尾落 HarmonyOS Sans。

**字体文件落 `<data>/assets/fonts/`，两款游戏共用一份**。插件目录随包只读，字体是运行产物，
所以和立绘、快照一样写在数据目录；`font_fill.seed()` 在装载时把包内已有的字体拷进去一次，
之后只写运行时目录。读取顺序：运行时目录 → 包内本游戏目录 → 包内共享 `resources/fonts/`。

- **汉仪旗黑 / 润圆不再配置**：商业字体没有可直链的合法源，插件不分发也不引导去别处拿。
  站点中文早就换成米哈游自己的 web 字体（`hsr.wishsimulator.app` 的 CSS 里只有
  `StarRail_ZH_Web` / `StarRail_Global_Web` / `StarRail Neue` / `Novecento`），旗黑是早期照
  客户端配的。用户若自备，放进 `<data>/assets/fonts/` 并在链首加名字即可。
- **站点中文是子集**，冷门角色名可能缺字。装载时 `verify_text_coverage()` 拿名册全部名字 +
  「跃迁结果」+ 命途中文名逐字比对 `.notdef`，缺一个就把**整个槽位**换成链上第二套
  （HarmonyOS Sans）——同一个名字里不做两种字重混排。判缺字的做法是拿未分配码位当参照，
  不引入 fontTools（woff2 光解压就得多一个依赖）。
- **由用户本人手改**：改之前先读现状，只在链尾补兜底，不动他的首选顺序。
- 槽位值可写字符串或有序回退链；方舟按字符选字体，星铁是整槽换一套，两边语义不同。
- 缺字形可能画**空白**而非方块，判「有这个字」要同时满足「有墨迹」且「不是 tofu」
  （`games/ark/render/assets.py::has_glyph`）。
