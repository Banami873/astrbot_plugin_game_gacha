# ADR 0002：运行时协议的正式清单

- 状态：已接受
- 日期：2026-12-04
- 相关：`games/__init__.py`、`cli.py`、`main.py`

## 背景

「一个游戏要提供哪些东西，外壳才能跑起来」这件事，仓库里有**三套说法**，而且三套都不完整：

| 出处 | 写了什么 | 漏了什么 |
|---|---|---|
| 早期 hsr 文档第六节（已删） | 协议六样：`game_id` / `display_name` / `load` / `active_pools` / `pull` / `help_text` | 漏 `prefix`、`run`、`action_table`；把 `active_pools` / `pull` 当成协议 |
| `docs/ENGINEERING_NOTES.md`「游戏装载与协议」 | 协议七样：`game_id` / `prefix` / `display_name` / `load` / `help_text` / `run` / 可选 `refresh` | 漏 `action_table`、`on_free_text`、`stop_preload` |
| `AGENTS.md`「协议」段 | 同七样 | 同上 |
| 两个运行时类自己的模块文档字符串 | 同七样 | 同上 |

代码的实际情况比三套说法都多一项。这件事的代价不是文档不好看，而是**加第三款游戏的人
会漏写 `action_table`**，而漏写的后果不是启动报错，是玩家发 `/抽卡 帮助` 那一刻才
`AttributeError`。

## 事实核查（2026-12-04，`master@ef57939`）

外壳对运行时的调用点只有这几处：

| 调用点 | 写法 | 缺失时 |
|---|---|---|
| `games/__init__.py` | 读 `GAME: GameSpec(game_id, prefix, display_name, create)` | 该包被跳过，记日志 |
| `main.py` `initialize()` | `await game.load(data_dir)` | 启动即失败 |
| `cli.py:557`、`cli.py:565` | `game.action_table()`，**无 `getattr` 兜底** | `/抽卡 帮助` 与未知动作 `AttributeError` |
| `cli.py` `run()` | `game.run(action, event, args)` | 所有动作不可用 |
| `cli.py:327` | `getattr(game, "on_free_text", None)` | 有兜底：会话消息被丢弃，不崩 |
| `main.py:313` | `getattr(game, "stop_preload", None)` | 有兜底：卸载时跳过 |
| `updater.py` | `getattr(game, "refresh", None)` | 有兜底：该游戏不参与定时检查 |

`active_pools` 与 `pull` **没有任何外壳调用点**，只有测试与 `refresh` 内部在用。

## 决策

### 协议清单（以此为准）

**身份三项**（类属性，`GameSpec` 里也各有一份，装载时读的是 `GameSpec`）：

```python
game_id: str        # "ark" / "hsr"，注册表键与存档里记的值
prefix: str         # "方舟" / "星铁"，玩家在参数里写的游戏词
display_name: str   # "明日方舟" / "星穹铁道"，给人看的名字
```

**必选四项**：

```python
async def load(self, data_dir: Path | str) -> None
def help_text(self) -> str
def action_table(self) -> Mapping[str, Callable]      # 动作名 → 出生成器函数
async def run(self, action: str, event, args) -> AsyncIterator
```

**可选三项**（外壳用 `getattr` 取，没有就跳过）：

```python
async def on_free_text(self, event, current) -> AsyncIterator   # 会话裸消息入口
async def refresh(self) -> str                                  # 每日检查点，返回一行摘要
def stop_preload(self) -> None                                  # 卸载时取消预热任务
```

**不算协议、但保留为内部方法两项**：

```python
def active_pools(self, now: int) -> Sequence[Pool]   # 测试与 refresh 用
async def pull(self, game, event, times, args=None)  # 兼容别名，run("十连") 才是正路
```

`action_table()` 是 `run()` 的唯一真相源：`run` 只负责查表并把未命中转成
「没有这个动作」的回复。加动作只改表，不改 `run`。

### 为什么 `action_table` 进必选、`on_free_text` 不进

判据是**外壳有没有兜底**，不是「重不重要」。`action_table` 被 `usage_text()` 直接调用、
无兜底，缺了就是运行期崩；`on_free_text` 有 `getattr` 兜底，缺了只是该游戏不支持
交互式会话。协议清单描述的是「外壳对游戏的最低要求」，所以按兜底与否划。

若将来希望 `on_free_text` 也成为必选（比如三款游戏都要自选会话），改法是先去掉
`cli.py:327` 的 `getattr`，再加一条装载时的协议完整性检查——不要只改文档。

### 协议完整性由一条用例守

新增（或改造现有 `tests/test_smoke_init.py` 的假游戏）一条用例：一个只实现
**身份三项 + 必选四项**的假游戏，装载后必须能：

1. `help_text()` 拼进合并帮助；
2. `usage_text()` 列出动作（这一步会调 `action_table()`）；
3. `run("帮助")` 与 `run("不存在的动作")` 都不抛异常。

这条用例的作用是把「漏写 `action_table`」从运行期错误提前到测试期。

### 文档同步

ADR 生效后，下列三处必须改成指向本清单，不再各写一套：

- 早期 hsr 文档第六节（协议六样 → 指向 ADR 0002，并删掉
  「`active_pools` / `pull` 属于协议」的说法）；
- `docs/ENGINEERING_NOTES.md`「游戏装载与协议」；
- `AGENTS.md`「协议」段。

## 后果

- **加游戏要写七项**（身份三 + 必选四），比原来以为的多一项 `action_table`。
- **`pull` / `active_pools` 的地位明确为内部**，但测试与刷新仍可直接调用；这不算违约，
  因为它们是包内协作，跨包调用要按 ADR 0001 的规则走 `__all__`。
- **协议清单只描述外壳的最低要求**，不描述游戏内部怎么组织。不要把「游戏应该有
  service / engine / store」写进协议——那是 ADR 0001 的分层约定，不是外壳的需求。
