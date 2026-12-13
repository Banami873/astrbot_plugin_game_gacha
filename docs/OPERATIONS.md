# 配置与运维

给部署这个插件的人读：配置项是什么意思、数据放在哪、出了问题怎么查、什么时候需要重建。

## 一、部署

插件放在 AstrBot 的 `data/plugins/astrbot_plugin_game_gacha/` 下，重载插件即生效。

- **Python**：跟 AstrBot 用同一个解释器，也就是 AstrBot 根目录下的
  `.venv/Scripts/python.exe`；系统 PATH 上的另一个 Python 没有装 PIL，出图会 ImportError。
- **出图依赖**：`Pillow`。不装也能跑，把配置里的「是否生成抽卡结果图」关掉即可，抽卡结果
  退成文字。
- **资源**：`resources/` 随包，只读。运行状态（存档、素材、出图结果）写在 AstrBot 的
  `data/plugin_data/astrbot_plugin_game_gacha/`，插件自己写；插件目录里不再生成 `data/`。

首次启动时如果 `data/` 下还没有存档，会用新人礼给每个新玩家建号；如果 `resources/` 下的
快照缺失，指令会回一句「数据未就绪」并给出该执行哪个脚本，不会让插件注册失败。

## 二、配置项

配置面板的键与 `core/settings.py` 的字段一一对应，面板取值写英文，中文只写在标签里。
下面几张表由 `tools/build_conf_docs.py` 从 `_conf_schema.json` 生成：改默认值、区间或
下拉取值只改 schema，再跑一次脚本；`tests/test_conf_docs.py` 会在文档落后时报错。

### 顶层

<!-- BEGIN config:top -->
| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enable_image` | 布尔 | 开 | 开启时抽卡结果会模仿游戏内的抽卡界面渲染图片，关掉后一律返回文字。 |
| `image_quality` | 下拉 | `medium` | 只影响单抽立绘的缓存尺寸（高 1024px / 中 800px / 低 640px），十连半身像画质固定 180×360。改档位后已缓存的图不会自动重下，删掉缓存目录即可。 |
| `signin_reward` | 整数 | 10 | 用户每天首次发 /抽卡签到 时发放的抽数。 |
| `newbie_bonus` | 整数 | 30 | 用户第一次和插件交互时发放的抽数。 |
| `global_free` | 布尔 | 关 | 优先级最高：开了之后当前池与历史池都不需要花费抽数。 |
| `sandbox_access` | 下拉 | `everyone` | 「所有人」：任何成员都能发 /沙盒 进出试抽。<br>「管理员」：只有管理员能进沙盒，普通成员会被拒绝；已经开着的沙盒仍可退出，不会一直占着临时档。 |
| `warehouse_page_size` | 整数 | 12 | /仓库 指令每页显示的内容条数。超出范围或写坏的取值回退默认。 |
| `preview_limit` | 整数 | 25 | /历史卡池 在不带参数时最多列几条。建议 5–30。超出范围或写坏的取值回退默认。 |
| `category_limit` | 整数 | 50 | 按「年份+类别」看历史卡池时最多列几条。超出范围或写坏的取值回退默认。 |
| `max_adjust` | 整数 | 100000 | /抽数修改 单次能加减的抽数上限。建议不超过 10000000。超出范围或写坏的取值回退默认。 |
| `check_times` | 文本 | `04:00,12:00` | 每天在这些时刻检查方舟官方表、PRTS 名单、星铁卡池与站点素材映射有没有更新，有更新时自动拉取最新资源。留空则不自动检查（管理员可随时发 /抽卡更新 手动检查）。 |
| `allow_network` | 布尔 | 开 | 关掉后只用随包快照，不下载立绘，也不做定时检查。离线环境下应当关掉，否则抽卡会卡在等网络。 |
<!-- END config:top -->

### `timeouts`（时效与预算）

单位是秒，契约提醒按小时填。非法值回退默认，超界夹到边界。

<!-- BEGIN config:timeouts -->
| 键 | 类型 | 默认 | 区间 | 说明 |
|---|---|---|---|---|
| `session_ttl` | 整数 | 300 | 5–1800 | 未填写默认游戏时的反问、仓库翻页、自选、领取这些会话的存活时长，每次操作续期。建议 60–600。超出范围或写坏的取值回退默认。 |
| `sandbox_ttl` | 整数 | 600 | 15–86400 | 沙盒临时档的存活时长，每次抽卡续期。建议 120–3600。超出范围或写坏的取值回退默认。 |
| `render_budget` | 整数 | 15 | 1–300 | 一次出图最多为下载等多少秒，若超时，缺的图用占位图替代，防止阻塞回复。建议 5–30。超出范围或写坏的取值回退默认。 |
| `contract_warn_hours` | 整数 | 72 | 0–336 | 方舟契约池剩余不到这个时长时，结果页附上失效时刻。填 0 表示不提醒。建议 24–168。超出范围或写坏的取值回退默认。 |
<!-- END config:timeouts -->

### `multi_pull`（一次多抽）

<!-- BEGIN config:multi_pull -->
| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enabled` | 布尔 | 关 | 总开关。开启后 /十连 3 表示连续十连 3 次、/单抽 5 表示连续单抽 5 次。 |
| `max` | 整数 | 10 | 一次多抽的次数上限：十连的批数乘以 10 就是总抽数。超出范围或写坏的取值回退默认。 |
| `text` | 布尔 | 开 | 开启：多抽时仅回复一条抽卡摘要报告抽到的高星角色，防止刷屏。关闭：与一次次发抽卡命令行为一致。 |
| `summary_limit` | 整数 | 8 | 多抽文字摘要的次高星（方舟 5★ / 星铁 4★）超过这个数就只列前 N 条，防止刷屏。超出范围或写坏的取值回退默认。 |
<!-- END config:multi_pull -->

### `history`（历史卡池）

<!-- BEGIN config:history -->
| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enabled` | 布尔 | 关 | 允许用「历史」字段抽已结束的非常驻/复刻卡池。关闭时 /历史卡池 仍可查询历史卡池，但是不能抽卡。 |
| `free` | 布尔 | 关 | 仅抽历史池时不需要花费抽数。 |
| `save` | 下拉 | `sandbox` | 沙盒：抽历史池时自动进入沙盒模式，所有数据保存在临时存档，不与主存档互通，退出历史池抽卡时删除临时存档；自动进入沙盒模式时，抽当期池会自动退出沙盒并照常计费。<br>隔离：历史池数据写入与主存档隔离的持久历史存档，不污染主存档。<br>同一存档：当前卡池历史卡池的仓库与契约均写入主档，但水位仍按池 id 隔离，不影响双方保底计数。 |
| `tickets` | 下拉 | `separate` | 只在「历史池抽卡结果写入的数据库」选择「隔离」时生效。<br>共用：扣主档抽数、结果写历史档。<br>独立：历史池采用单独的抽数（抽数同样可通过 新人礼、/抽卡签到，/抽数修改 获取）。 |
| `scope_ark` | 下拉 | `list` | 全部：所有符合范围的历史池都可抽。名单：只开「方舟历史池名单」里的池。 |
| `pools_ark` | 列表 | 空 | 每项写卡池全称，或「全称@YYYY-MM-DD」精确到日期。卡池全称可从 /历史卡池 方舟 的输出里复制。写错的名字会在启动日志中提示。 |
| `scope_hsr` | 下拉 | `list` | 全部：所有首次角色 / 首次光锥跃迁都可抽。名单：只开「星铁历史池名单」里的池。 |
| `pools_hsr` | 列表 | 空 | 每项写卡池全称，或「全称@YYYY-MM-DD」精确到日期。卡池全称可从 /历史卡池 星铁 的输出里复制。写错的名字会在启动日志中提示 |
<!-- END config:history -->

**改键名或取值等于让老配置不报错地回默认**：AstrBot 加载时会忽略 schema 里没有的键。
升级版本如果动了这几张表，要同时改 `data/config/astrbot_plugin_game_gacha_config.json`。

## 三、数据放在哪

`data/plugin_data/astrbot_plugin_game_gacha/`（下称数据目录）：

| 文件 | 内容 | 删掉之后 |
|---|---|---|
| `ark.db` | 方舟存档：用户抽数、仓库、各池水位、池内抽数、选调、契约、自选名单 | 方舟玩家全部从头开始 |
| `hsr.db` | 星铁存档：用户抽数、仓库、水位 | 星铁玩家全部从头开始 |
| `default_game.json` | 每人一份的默认游戏 | 下次发指令会被反问「你要抽哪个」 |
| `refresh_state.json` | 上次成功拉取的 ETag 与 PRTS 修订时间戳 | 下一次检查会保守地做一次全量 |
| `assets/ark/` | 方舟半身像（十连卡用），预热一轮约五分钟 | 下次出图当场重下，慢但不丢抽数 |
| `assets/ark/snapshot/` | 方舟定时刷新出来的三份快照，压过包内基线 | 退回随包基线，下次检查重新拉 |
| `assets/hsr/` | 星铁角色卡面与光锥小图（十连卡用） | 同上 |
| `assets/hsr/snapshot/` | 星铁定时刷新出来的卡池、名册与概率参数 | 退回随包基线，下次检查重新拉 |
| `assets/hsr/ui/` | 星铁四份出图映射的副本，站点刷新写这一份 | 退回随包的那四份映射，下次体检重新补 |
| `assets/fonts/` | 出图字体，两款游戏共用：下载的与用户自备的都在这里 | 下次装载按 `fonts.json` 的地址重下；自备的需重放 |
| `cache/ark/`、`cache/hsr/` | 单抽大图、按需补下的小图标与出图结果 | 下次出图重新下载 |

随包资源在 `resources/` 下，**不要手改**（除 `fonts.json`）：下次抓取会覆盖，而且改错之后
不会报错，只会安静画错。插件目录只读：刷新写的是上面两棵 `assets/` 树。

## 四、重建数据

抓取都在 `games/*/refresh/` 里（每个游戏一个包，子文件名两边一一对齐），`tools/` 下的
脚本是薄壳。**任何 python 都在 AstrBot 根
目录下用 `.venv/Scripts/python.exe` 跑**，在插件目录里跑会生成带 `jwt_secret` 的
`data/cmd_config.json`。

```bash
cd <AstrBot 根目录>

# 方舟：卡池、干员、PRTS 名单三份快照
./.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_data.py

# 方舟：往期限定降价表（必须紧跟在上一条之后）
./.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_limits.py

# 星铁：卡池与名册
./.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_hsr_data.py

# 星铁：出图四份映射（站点 JS 还原，很慢：约 12 分钟）
./.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_hsr_render_assets.py
```

**`build_data.py` 之后必须跟 `build_limits.py`**：不到 200 档的限定池进不了降价表，那条
不同步会有测试报错（`tests/test_exchange.py::TestLimitsTableIsInSync`）。

`build_hsr_data.py` 只动 `pools.json` / `roster.json` / `pool_rules.json`。仓里数据与线上一致时
它会打印「与线上一致」并无事可做——**跑一次不会有新池冒出来**，wiki 会提前排档期，12 月能看到
下个月才开的池。`build_hsr_render_assets.py` 才动 `resources/hsr/ui/` 下的四份映射；站点慢的时候
大部分 chunk 要等一分多钟，抓不到卡面资源表时它**保留旧的 `light-cone-map.json` /
`splash-single-offset.json`**，摘要里写「沿用旧表」。

方舟的 `build_data.py` 有三个开关：

| 开关 | 作用 |
|---|---|
| `--offline` | 不触网，只回读现有快照并重新规范化。验证幂等用 |
| `--no-banners` | 跳过 PRTS 卡池名单，只更新官方骨架与干员字典 |
| `--backfill-history` | 只抓 PRTS 三节的年度子页，按 `pool_id` 合并进名单快照 |

抓取失败时的处理：裁剪后为空、PRTS 条数低于下限、公告名字对不上干员表，一律拒绝写盘并保留
旧文件。快照先写临时文件再原子替换。

**PRTS 有 WAF**：统一用 `games/ark/data.py` 的 `BROWSER_HEADERS`，别另写一份请求头。

## 五、定时刷新

`updater.py` 到 `check_times` 指定的时刻调用各游戏的 `refresh()`：

1. 快查：官方两张表带 `If-None-Match` 问 ETag，PRTS 两个页面查最后修订时间戳。都没变就
   到此为止，不下载正文。
2. 有变化才重建：官方表变了走全量；只有 PRTS 变了就只重抓 PRTS 三样，骨架不动。
3. 写盘、热重载、最后才更新 `refresh_state.json` 的指纹。写盘一律落在数据目录的
   `assets/<游戏>/` 下，插件目录只读——市场装的目录未必可写。

**指纹在快照成功写盘之后才更新**：顺序反过来，中间崩了会让下次检查认为上游没有变化。

`allow_network` 关着时刷新什么都不做。网络失败按「本轮跳过」处理，不会把指纹弄脏。

## 六、每日运维

- **备份**：`ark.db`、`hsr.db`、`default_game.json` 三个文件。SQLite 可以在线复制，停机
  复制更省事。
- **`fonts.json` 由你手改**：出图字体缺字形时在链尾补一个兜底字体，插件不会动你的首选
  顺序。字体文件本身不进版本库，装载时由 `font_fill.py` 按 `sources` 里填的地址下到
  `assets/fonts/`；要自备字体（比如商业授权的中文字体）也放这个目录，再把文件名写进链首。
  补齐只对下次装载生效，补完重载一次插件才会用上。
- **出图不想要**：关 `enable_image` 就行，不必删素材。关掉之后连 PIL 都不 import。

## 七、出问题怎么查

日志前缀是 `[astrbot_plugin_game_gacha]`，`logger.error` 的那几行通常已经写明了缺哪个文件。

| 症状 | 多半是 | 怎么办 |
|---|---|---|
| 指令回「卡池数据未就绪」 | 快照文件缺失或解析失败 | 跑一次 `build_data.py`，看它打印的 `skipped` 与池总数 |
| 指令回「干员数据未就绪」 | 干员快照缺失 | 同上；注意 `build_data.py` 之后要跑 `build_limits.py` |
| `/卡池查询` 里大半池写着「UP 名单未获取」 | PRTS 名单没抓到或没对齐 | 跑 `build_data.py --backfill-history`，看报告的「未对齐的行」 |
| 池名是「适合多种场合的强力干员」 | 官方占位串没有被 PRTS 的名字覆盖 | 同上 |
| 出图成功但图里没有立绘 | 立绘没下载下来 | 看数据目录 `assets/` 下的立绘缓存；网络受限时先关 `enable_image` |
| 出图里的中文是方块或空白 | `assets/fonts/` 里没有中文字体，下载没成功 | 看启动日志的「字体补齐」一行；把字体文件直接放进该目录，重载插件后生效 |
| 立绘是方图不是横版 | 站点没收录这个角色 | 站点只收 82 人（`ENGINEERING_NOTES.md`「站点只收录 82 个角色」），名册多出来的几个只能用方图，补不进映射 |
| 历史卡池只到某个版本的上半 | 下半是复刻，不算历史池 | 这是设计：星铁历史池只收首发（`featured`），复刻与常驻不开放。不是快照过期，重跑 `build_hsr_data.py` 也一样 |
| 光锥卡面全成了图标 | 重建时没抓到站点卡面资源表 | 重跑 `build_hsr_render_assets.py`，看摘要是不是写着「沿用旧表」；旧表被清空才要手动补回 |
| 抽卡数字对不上 | 有人手改过数据库，或两本账串了 | 先确认玩家抽的是哪个游戏：方舟写 `ark.db`，星铁写 `hsr.db`，两边不共用 |
| 契约凭空消失 | 池结束了，契约按规则作废 | 这是设计：契约随池结束作废，下一期重新累积 |
| 历史池抽不了 | `history.enabled` 关着，或该池不在名单里 | `/历史卡池` 照列全部候选并标注可否抽；要开就把池名写进 `history.pools_*` |
| 多抽只回一条摘要 | `multi_pull.text` 开着 | 想每批都出图就关掉它 |
| 沙盒抽完主档没变 | 这是沙盒的定义 | 抽卡结果写临时档，退出沙盒即清空 |

## 八、自检与测试

```bash
cd <AstrBot 根目录>

# 自检：库表、快照、资源是否齐
./.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/selfcheck.py

# 边界与契约
./.venv/Scripts/python.exe -m pytest data/plugins/astrbot_plugin_game_gacha/tests/test_architecture.py -q

# 全量：只在更新版本号前跑一次，平时按改动范围跑对应用例
./.venv/Scripts/python.exe -m pytest data/plugins/astrbot_plugin_game_gacha/tests -q
```

星铁的图不经过 QQ 也能看：`tools/preview_hsr_render.py`，支持 `--seed`、`--ids`、`--card`、
`--single`、`--out`，默认落在数据目录的 `cache/hsr/preview/`，不落库。
