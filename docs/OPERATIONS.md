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

### 顶层

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enable_image` | 布尔 | 开 | 是否生成抽卡结果图。关掉之后只回文字，也不加载素材与字体 |
| `image_quality` | 下拉 | `medium` | 单抽立绘的画质 |
| `signin_reward` | 整数 | 10 | 每日签到发几抽 |
| `newbie_bonus` | 整数 | 30 | 新人礼发几抽 |
| `global_free` | 布尔 | 关 | 所有抽卡不消耗抽数 |
| `warehouse_page_size` | 整数 | 12 | `/仓库` 每页显示上限，夹到 1–100 |
| `preview_limit` | 整数 | 25 | `/历史卡池` 不带参数时最多列几条，夹到 1–100；建议 5–30 |
| `category_limit` | 整数 | 50 | 按「年份+类别」看历史卡池时最多列几条，夹到 1–100 |
| `max_adjust` | 整数 | 100000 | `/抽数修改` 单次加减的上限，夹到 1–999999999 |
| `check_times` | 文本 | `04:00,12:00` | 每天检查数据更新的时刻，逗号分隔 |
| `allow_network` | 布尔 | 开 | 允许联网。关掉之后定时刷新不做任何事 |

### `timeouts`（时效与预算）

单位是秒，契约提醒按小时填。非法值回退默认，超界夹到边界。

| 键 | 类型 | 默认 | 区间 | 说明 |
|---|---|---|---|---|
| `session_ttl` | 整数 | 300 | 5–1800 | 反问与菜单会话共用的有效期，每次操作续期。例：300 显示「300 秒内有效」 |
| `sandbox_ttl` | 整数 | 600 | 15–86400 | 沙盒临时档存活时长，每次抽卡续期 |
| `render_budget` | 整数 | 15 | 1–300 | 一次出图最多为下载等多少秒；若超时，缺的图用占位图替代，不阻塞回复 |
| `contract_warn_hours` | 整数 | 72 | 0–336 | 方舟契约剩余不到这个小时数时附上失效时刻；0 表示不提醒 |

### `multi_pull`（一次多抽）

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enabled` | 布尔 | 关 | 允许 `/十连 方舟 3` 这种一次抽多批 |
| `max` | 整数 | 10 | 一次最多几批 |
| `text` | 布尔 | 开 | 多抽只回一条文字摘要，不出图 |
| `summary_limit` | 整数 | 8 | 摘要里次高星最多列几条，夹到 1–100 |

### `history`（历史卡池）

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enabled` | 布尔 | 关 | 开放历史卡池。只拦抽卡，不拦查看 |
| `free` | 布尔 | 关 | 抽历史池不耗抽数 |
| `save` | 下拉 | `sandbox` | 历史池结果写哪：`sandbox` 写临时档、`isolated` 写隔离档、`shared` 写主档 |
| `tickets` | 下拉 | `separate` | 隔离档的抽数从哪来：`separate` 自己一本账、`shared` 用主档的抽数 |
| `scope_ark` | 下拉 | `list` | 方舟开放范围：`list` 按名单、`all` 全部 |
| `pools_ark` | 列表 | 空 | 方舟开放哪些池（`scope_ark = list` 时生效） |
| `scope_hsr` | 下拉 | `list` | 星铁开放范围 |
| `pools_hsr` | 列表 | 空 | 星铁开放哪些池 |

**改键名或取值等于让老配置不报错地回默认**：AstrBot 加载时会忽略 schema 里没有的键。升级
版本如果动了这几张表，要同时改 `data/config/astrbot_plugin_game_gacha_config.json`；
`core/settings.py`、`README.md` 与本文件三处也要同步改。

## 三、数据放在哪

`data/plugin_data/astrbot_plugin_game_gacha/`（下称数据目录）：

| 文件 | 内容 | 删掉之后 |
|---|---|---|
| `ark.db` | 方舟存档：用户抽数、仓库、各池水位、池内抽数、选调、契约、自选名单 | 方舟玩家全部从头开始 |
| `hsr.db` | 星铁存档：用户抽数、仓库、水位 | 星铁玩家全部从头开始 |
| `default_game.json` | 每人一份的默认游戏 | 下次发指令会被反问「你要抽哪个」 |
| `refresh_state.json` | 上次成功拉取的 ETag 与 PRTS 修订时间戳 | 下一次检查会保守地做一次全量 |
| `assets/ark/` | 方舟半身像（十连卡用），预热一轮约五分钟 | 下次出图当场重下，慢但不丢抽数 |
| `assets/hsr/` | 星铁角色卡面与光锥小图（十连卡用） | 同上 |
| `cache/ark/`、`cache/hsr/` | 单抽大图、按需补下的小图标与出图结果 | 下次出图重新下载 |

随包资源在 `resources/` 下，**不要手改**（除 `fonts.json`）：下次抓取会覆盖，而且改错之后
不会报错，只会安静画错。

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
3. 写盘、热重载、最后才更新 `refresh_state.json` 的指纹。

**指纹在快照成功写盘之后才更新**：顺序反过来，中间崩了会让下次检查认为上游没有变化。

`allow_network` 关着时刷新什么都不做。网络失败按「本轮跳过」处理，不会把指纹弄脏。

## 六、每日运维

- **备份**：`ark.db`、`hsr.db`、`default_game.json` 三个文件。SQLite 可以在线复制，停机
  复制更省事。
- **`fonts.json` 由你手改**：出图字体缺字形时在链尾补一个兜底字体，插件不会动你的首选
  顺序。字体文件本身不进版本库，由 `font_fill.py` 按 `fonts.json` 里的地址补齐。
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
