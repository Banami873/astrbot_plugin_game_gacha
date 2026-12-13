# API 参考

这份文件列的是**对外契约**：`core/`、`app/`、`games/`（注册表）与两个 `render/` 包在
`__all__` 里声明的名字，加上游戏运行时的协议面与外壳的指令入口。包外只该用这些名字，
其余一律以 `_` 开头、视为内部实现。

`games/ark/` 与 `games/hsr/` 两个子包内部没有 `__all__`：它们的模块包外不该直接
import，调用方只认运行时（`ArkRuntime` 与 `HsrRuntime`）。这是有意的——注册表只认
协议，不认模块名。

签名只写参数名，省略类型与默认值；方法不写 `self`；写作 `(...)` 表示参数不重要。精确的
类型与默认值看代码，每个名字的完整说明在它自己的 docstring 里。

## 一、core/engine.py — 概率数学

```python
weights(counter, *, rates, step, soft_start, top_star) -> dict[int, float]
pick_star(weights_, rng) -> int
pick_member(members, rng)
pick_member_weighted(members, weights_, rng)
member_weights(item_ids, up_ids, share, *, boost_ids, boost_factor) -> list[float]
advance(star, counter, *, top_star) -> int
raise_floor(star, *, floor, top_star, weights_, rng) -> int
six_rate(counter, *, base, step, soft_start) -> float
distance_to_hard_pity(counter, *, hard_pity) -> int
DEFAULT_TOP_STAR: int
RandomLike  # 协议：只需要 rng.randrange / random 这类最小接口
```

`weights` 只让最高星级带软保底，其余星级按给定比例分剩余概率——星铁那种「5★ 与 4★ 各走
一条曲线」的规则套不进来，要在游戏层自己算。

## 二、core/pool.py

```python
PoolBase  # 字段：pool_id / open_time / end_time；方法 is_active(now)
```

## 三、core/pity.py — 水位分组

```python
PityGroups          # 池型 → 组键；group_key_of(pool) / default_key / unmapped_rule_types(...)
SnapshotLike        # 协议：by_id(pool_id)
StoreLike           # 协议：pity_groups_of(...) / delete_pity_groups(...)
load_pity_groups(path) -> PityGroups
purge_expired(store, *, uid, platform, groups, snapshot, now) -> int
history_group_key(pool_id) -> str
is_history_group(group_key) -> bool
DEFAULT_GROUP: str
GROUP_SEPARATOR: str
HISTORY_PREFIX: str
```

## 四、core/store.py — 通用存档

```python
Store              # ensure_schema() / get_user() / change_tickets() / inventory_of() / transaction()
Transaction        # 一次抽卡事务：扣抽数、入仓库、退出时核对条数
table_names(schema) -> tuple[str, ...]
adopt_legacy_db(path, legacy) -> bool
```

`adopt_legacy_db` 是存档改名时的一次性认领：新文件不在、旧文件在就改名过去，两个都在
就不动。

## 五、core/economy.py — 抽数经济

```python
ensure_user(store, uid, platform, *, bonus, moment) -> RegisterResult
sign_in(store, uid, platform, *, today, reward) -> SigninResult
adjust(store, uid, platform, delta, *, bonus) -> AdjustResult
format_delta(applied) -> str
local_day(moment) -> str
now_iso(moment) -> str
User / RegisterResult / SigninResult / AdjustResult
CST / DEFAULT_NEWBIE_BONUS / DEFAULT_SIGNIN_REWARD / MAX_ADJUST
```

三个 `DEFAULT_*` / `MAX_ADJUST` 是纯函数的缺省参数，取值来自 `_conf_schema.json` 的
`signin_reward` / `newbie_bonus` / `max_adjust`：带外壳的调用点从 `Settings` 取值显式传入，
这几个常量只服务「没接外壳」的调用与单测。

## 六、core/defaults.py

```python
Defaults           # 每人一份的默认游戏，落在数据目录的 default_game.json
FILE_NAME: str
VERSION: int
```

## 七、core/session.py — 唯一的会话表

```python
Session            # owner / kind / label / reopen / expires / stage / pool_id / payload
open(shell, key, new) -> Session | None      # 返回被顶掉的旧会话
get(shell, key) -> Session | None
drop(shell, key) -> None
cancel_all(shell) -> None
table(shell) -> dict
new_expiry(now, ttl) -> float
takeover_note(old) -> str
tokens_of(text) -> tuple[str, ...]
is_confirm(text) -> bool
is_cancel(text) -> bool
CANCEL_WORDS / CONFIRM_WORDS / PAGE_WORDS / TTL_SECONDS
```

键是 `(uid, platform)`，同一人最多一条。开会话时同时清反问，反问触发时也清会话——两者都靠
裸消息回复，同时存在必然抢消息。

## 八、core/sandbox.py

```python
enter(shell, key, *, explicit) -> bool
drop(shell, key) -> None
toggle(shell, key) -> bool
touch(shell, key) -> None
active(shell, key, now) -> bool
is_explicit(shell, key) -> bool
remaining(shell, key, now) -> float
reap(shell, now) -> None
clear_all(shell) -> None
store_for(shell, key, game_id, factory)
rt_for(rt, key, *, factory, game_id)
fresh_factory(store_type)
set_root(shell, root) -> None
table(shell) -> dict
TTL_SECONDS: int
```

## 九、core/saves.py — 落哪本账

```python
plan_for(settings, uid, *, history, sandbox) -> Plan
warehouse_scope(settings, *, sandbox_active, history_pull_active) -> str
warehouse_head(scope) -> str
history_view_active(shell, key, game_id) -> bool
mark_history_view(shell, key, game_id, *, history) -> None
shadow_uid(uid) -> str
is_shadow(uid) -> bool
ensure_shadow(store, uid, platform, *, bonus)
shadow_signin(settings, store, uid, platform, *, today, reward)
shadow_signin_note(result) -> str
sandbox_auto_exit_note(exited) -> str
Plan  # store_uid / ticket_uid / free / shadow / reason / no_write
SCOPE_MAIN / SCOPE_SANDBOX / SCOPE_SHADOW
REASON_GLOBAL / REASON_HISTORY / REASON_SANDBOX
SANDBOX_HEAD / SANDBOX_AUTO_EXIT_NOTE / SHADOW_HEAD / SHADOW_SUFFIX
```

## 十、core/batch.py — 一次多抽

```python
split_count(words, *, enabled, max_count, base, verb, game_word) -> Split
total_tickets(base, count) -> int
run_batches(count, draw) -> Run
render_summary(*, head, total, tickets, items, top_star, water_line, extra, secondary_limit) -> str
render_partial(index) -> str
render_range(max_count, *, verb, game_word) -> str
title(verb, count, *, history, sandbox) -> str
Split / Run
SECONDARY_LIMIT: int
```

## 十一、core/history_view.py — 历史卡池版式

```python
parse_args(words, index, *, aliases, usage, empty_hint, browse) -> tuple
render_page(index, year, *, game_word, order, sandbox, browse, enabled) -> str
render_category(index, year, category, *, game_word, sandbox, browse, enabled) -> str
render_empty_year(index, year, game_word, category, *, browse, enabled) -> str
render_match_problem(match, name, *, game_word, scope_words, verb, year) -> str
render_disabled() -> str
render_sandbox(entered) -> str
render_sandbox_head() -> str
render_sandbox_state(active, game_word) -> str
warnings_line(warnings) -> str
HISTORY_WORD / DIVIDER / CATEGORY_LIMIT / PREVIEW_LIMIT
```

## 十二、core/config_spec.py — 配置元数据

```python
load() -> Mapping                 # schema 原文，只读
entry_of(key) -> Mapping          # 某一项的原文
default_of(key) -> Any            # 默认值；object 型的节没有
bounds_of(key) -> tuple[int, int] | None
options_of(key) -> tuple[str, ...]
kind_of(key) -> str
leaves() -> tuple[str, ...]
SCHEMA_PATH: Path
```

`_conf_schema.json` 是配置项的真相源：默认值、`min` / `max`、`options`、面板说明都只写在
那儿，这里读成有类型的值，给 `core/settings.py` 与文档生成器用。键是点号路径，如
`timeouts.sandbox_ttl`；`multi_pull` 这类 object 是节，不是键。

读不存在的键抛 `KeyError`，消息里带路径——拼错的键若静默返回 None，配置会安静地不生效。
schema 缺失或坏掉抛 `RuntimeError`：插件本来就依赖这份文件，早失败比晚失败好说清楚。
`default_of` 给 list 时返回副本，调用方改它不影响缓存。

## 十三、core/settings.py

```python
Settings   # of(shell) 取得快照；字段与 _conf_schema.json 的项一一对应
```

**配置值只从这里读**：指令、装配、定时任务都写 `Settings.of(shell)`，别处不直读
`shell.config`，也不自带默认值。字段名与点号键的对应关系在 `Settings.FIELD_PATHS`，
取值、范围与全部默认值来自 `_conf_schema.json`（见上一节）。

两条口径：配置值写坏（0、负数、非整数、不在 options 里的取值）回落 schema 的默认值，
不让指令不可用；`FIELD_PATHS` 里的键在 schema 里不存在时抛 `KeyError`——那是提交时的
错误，不兜成内置值。整数项的范围由 schema 的 `min` / `max` 给出，`settings.py` 里不再
出现数字常量。

`SAVE_MODES` / `TICKET_MODES` 取自 schema 的 `options`；`SAVE_*` / `TICKETS_*` /
`SCOPE_*` 是代码里认的取值，`DEFAULT_*` 是 schema 的默认值；三类都由
`tests/test_settings.py` 的元测试对着 schema 核对。

## 十四、core/assets.py — 素材目录与下载

```python
assets_dir(data_dir, game_id) -> Path
cache_dir(data_dir, game_id) -> Path
font_dir(data_dir) -> Path
download(dest, url, *, minimum, headers, timeout, attempts, allow_network) -> bool
expired() -> bool
migrate_tree(src, dst) -> int
render_scope(seconds)  # 上下文：一次出图的下载时间预算，期间预热让路
rendering() -> bool
wait_until_idle(stop, timeout) -> bool
ASSETS_DIR: str
CACHE_DIR: str
FONT_DIR: str
RENDER_BUDGET: float
```

两棵树：`<data_dir>/assets/<game_id>/` 放十连卡上要用的图（方舟半身像、星铁角色卡面与
光锥小图），`<data_dir>/cache/<game_id>/` 放随时能删的（单抽才用的大图、按需补下的图标、
出图结果）。字体是第三棵树：`font_dir()` 给 `<data_dir>/assets/fonts/`，两款游戏共用一份。
`migrate_tree` 只在升级时用一次，把老版本放错树的那几类图搬过来。

`render_scope` 里 `expired()` 按当前线程的截止时刻判；`wait_until_idle` 给后台预热用，
有人出图时先歇着。

`download` 把一个地址的字节写进 `dest`：已有文件且大于 `minimum` 就直接返回 `True`；先写
`<文件名>.part` 再替换，避免半截文件被下一次当成素材；请求本身交给 `core.net`。
`allow_network=False` 时不发请求，只认已有文件。拿不到、内容过短、写不进去都返回 `False`，
不抛异常——出图是锦上添花，调用方拿到 `False` 就降级。

## 十五、core/net.py — HTTP 请求

```python
FetchError                        # RuntimeError 的子类
mirror_urls(repo_path, raw_base, filename) -> (主源, [候选…])
request_bytes(url, *, headers, timeout, attempts, retry_status) -> bytes
request_text(url, *, headers, timeout, attempts, retry_status, encoding, errors) -> str
probe_etag(url, etag, *, headers, timeout, candidates) -> (没变, 新 ETag)
```

两个游戏共用的请求件：镜像回退、超时、重试、ETag 条件请求。`mirror_urls` 拼的是
jsDelivr → ghproxy → GitHub raw 三级地址，主源固定 jsDelivr，因为快照的 `source` 字段
与 ETag 记账都以它为准。`probe_etag` 只读响应头不读正文，304 时第二项是 `None`。
`FetchError` 继承 `RuntimeError`，调用方原有的降级路径不用改。

`retry_status` 是值得重试的 HTTP 状态码（星铁用它对付 wiki 的 429/567），默认空表示
HTTP 错误直接交给调用方换镜像。

## 十六、app/pull.py — 抽卡顺序

```python
async run(flow, event)          # 按固定顺序跑完一次抽卡，边跑边 yield
Prepared   # 定池结果：problem 非空表示这次抽不了
Reply      # 这次要发出去的东西：图在前、文字在后
```

`flow` 是游戏侧的实现，只需提供四个方法：`prepare(event)`、`before_draw(prepared, plan)`、
`draw(prepared, plan)`、`async reply(prepared, plan, result, auto_exited)`。

## 十七、app/warehouse.py — 仓库菜单

```python
parse_args(words, spec) -> Args
select_view(*, store, shell, key, game_id, settings) -> View
slice_page(rows, page, per_page) -> Page
open_session(shell, key, spec, tab, page) -> str
async handle_free_text(event, current, *, shell, key, spec, render)
consume(event) -> None
close_text() -> str
Args / Page / Spec / View
```

`Spec` 是游戏侧要填的那几样：`owner`、`label`、`reopen`、`default_tab`、`tab_of_word`、
`tab_keys`、`hint`、`example`。

## 十八、games/__init__.py — 注册表

```python
specs() -> tuple[GameSpec, ...]
find_game(word) -> GameSpec | None
build(shell) -> dict[str, object]
aliases() -> dict[str, str]
GameSpec   # game_id / prefix / display_name / create / legacy_ids
```

`find_game` 先比 `prefix`（玩家写的游戏词），再比 `game_id`，全等才算。`build` 按注册顺序
造运行时，某一款构造失败只记日志，不拖垮另一款。`aliases` 把各游戏自报的 `legacy_ids`
摊平成「旧 id → 新 id」，存档与配置里存过的旧 id 靠它读得回来。

## 十九、游戏运行时协议

两款游戏的运行时对同一个协议，分三组：

| 组 | 成员 | 约定 |
|---|---|---|
| 身份三 | `game_id` / `prefix` / `display_name` | `prefix` 是玩家在参数里写的词（`/十连 方舟 …`） |
| 必选四 | `load(data_dir)` / `help_text()` / `action_table()` / `run(action, event, args)` | `action_table()` 没有兜底：缺了它，玩家发 `/抽卡帮助` 才会 `AttributeError` |
| 可选三 | `on_free_text(event, current)` / `refresh()` / `stop_preload()` | 不做就不实现 |

```python
class ArkRuntime:
    game_id = "ark"; prefix = "方舟"; display_name = "明日方舟"
    ready() -> bool                     # 属性
    load(data_dir) -> None
    help_text() -> str
    action_table() -> dict[str, Callable]
    run(action, event, args) -> AsyncIterator
    on_free_text(event, current) -> AsyncIterator
    refresh() -> str
    stop_preload() -> None
    # 非协议成员，测试与定时刷新还在用：
    active_pools(now) -> Sequence
    pull(game, event, times, args) -> AsyncIterator

class HsrRuntime:
    game_id = "hsr"; prefix = "星铁"; display_name = "星穹铁道"
    ready() -> bool                     # 属性
    load(data_dir) -> None
    help_text() -> str
    action_table() -> dict[str, Callable]
    run(action, event, args) -> AsyncIterator
    on_free_text(event, current) -> AsyncIterator
    refresh() -> str
    register(event) -> str              # 建档 + 新人礼提示
    active_pools(now)
    pull(event, times, args) -> AsyncIterator
```

动作名是通用命令，两款游戏共用一套：`帮助`、`签到`、`单抽`、`十连`、`卡池查询`、
`历史卡池`、`仓库`、`兑换`、`抽数修改`、`自选`（方舟另有 `抽卡`）。加动作只改
`action_table()`。

## 二十、出图包

```python
# games/ark/render/__init__.py（9 个）
Renderer / Assets / PortraitStore / CardItem / KIND_ART / KIND_HALF / effects / layout / text

# games/hsr/render/__init__.py（11 个）
Renderer / CardItem / assets / compose / draw / layout / portraits / text
setup_renderer(rt, data_dir) -> None
render_result_image(...) -> Path | None
prune_images(folder, keep) -> None
```

两个包都只有 `glue` 的 `setup_renderer` 与 `render_result_image` 被运行时调用；其余名字是
出图包内部的分工，导出是为了测试与预览脚本能单独用。

出图失败一律返回 None，或由 `glue` 处理异常，由调用方退成文字——**图是附加物，不能影响已经
入账的结果**。

`setup_renderer(rt, data_dir)` 顺手把素材目录指到 `<data_dir>/assets/<game_id>/`、结果图
指到 `<data_dir>/cache/<game_id>/render/`，并把老版本混在 `cache/` 下的图搬一次。

## 二十一、外壳的指令入口

13 条 `@filter.command`，全部定义在 `main.py`：

```text
/抽卡帮助      查看指令与规则
/抽卡签到      每日签到领抽数
/抽卡更新      检查插件与数据更新
/默认游戏      查看或设置这个人自己的默认游戏
/单抽          抽 1 次
/十连          抽 10 次
/卡池查询      列当前在开的池
/历史卡池      列开放的历史池
/沙盒          进入或退出沙盒
/仓库          看已获得的干员与潜能
/兑换          用契约换干员
/抽数修改      管理员加减抽数
/抽卡          其余动作（各游戏的动作表里登记的那些）
```

外加两条 `@filter.regex(r".+")`：`on_default_answer` 接反问的回答，`on_choice_free_text` 接
会话里的裸消息。**顺序是类体里的定义顺序**，前者必须在后者之前。
