# 明日方舟 / 星穹铁道抽卡模拟器

> 一个 AstrBot  **抽卡模拟器** 插件。目前支持 **《明日方舟》与《崩坏：星穹铁道》** ：抽卡概率、水位、保底按官方公告逐条实现，支持 **签到领抽、批量抽卡、抽卡记录存档、沙盒模式、历史卡池、绘制仿真结果图**

[![version](https://img.shields.io/badge/version-v1.1.1-blue)](https://github.com/Banami873/astrbot_plugin_game_gacha/releases)
[![license](https://img.shields.io/badge/license-AGPL--3.0-green)](LICENSE)
[![AstrBot](https://img.shields.io/badge/AstrBot-4.30.0%2B-purple)](https://github.com/AstrBotDevs/AstrBot)

> 插件仍然在持续开发，仍有许多功能等待完善。
> 插件主体代码由 AI 生成，可能存在不足或错误。

## ✨ 亮点

### 概率与规则按官方公告实现

各游戏的基础概率、保底、卡池构成、角色兑换等内容与游戏内完全一致，保证模拟器中的抽卡体验与游戏内吻合。

规则的细节与边界在 [docs/RULES.md](docs/RULES.md) 中详细介绍。

### 抽卡结果仿照游戏内版式出图

方舟、星铁的抽卡结果图排版与游戏内几乎完全一致：角色立绘、卡面元素、光效、背景都从素材站点下载后拼接绘制。素材不随包，装载后自动下载，之后读本地。

### 数据双源，管理员一键热更

官方表给概率与参数，PRTS Wiki 给真实池名与每池 UP 名单——两边缺一不可，单用任一边都会算错。快照随包分发，装好即可用。

开着的 AstrBot 每天会定时检查新卡池（检查时间可配置）；管理员也能用 `/抽卡更新` 命令立刻检查一次，跑完回一条结果。抓取失败时不会覆盖已有数据，残缺的内容也不会覆盖完整旧数据。数据的来源与更新流程见 [docs/OPERATIONS.md](docs/OPERATIONS.md)。

### 多款游戏，一套指令

插件使用通用命令，具体游戏名写在命令的第一个参数，如`/十连 **星铁** 火花`、`/仓库 **方舟**`。若想省略游戏名，可以使用 `/默认游戏 [游戏名]` 命令设置，之后不带游戏名参数的命令视为默认游戏。

两个游戏各一份存档（`ark.db` / `hsr.db`），抽数、水位、仓库互不相干，星铁的指令不会碰到方舟的数据。

### 沙盒试抽：想试就试，不动主档

`/沙盒` 之后抽的卡都不扣主档抽数，结果累加在一本临时空档里（不复制主档），退出即焚；多久没抽自动退出，时长可配。`/仓库` 的页眉会写明你现在看的是哪一本，不会把沙盒的战绩当成真的。

用 `/沙盒` 的权限可以配置：默认任何人都能用，也可以只给管理员用。

### 素材与存档分开，删了能重下

出图素材、字体与出图结果都放在数据目录里，删掉只是下次重新下载；`ark.db` / `hsr.db` 里的抽数、水位、仓库一件不少。字体缺一款时按顺序用下一款，缺的可自己放到数据目录的 `assets/fonts/`。数据目录每个子目录放什么见 [docs/STRUCTURE.md](docs/STRUCTURE.md)。

## 🖼️ 效果预览

方舟十连，含 6★、5★、4★、3★：

![方舟十连](docs/images/ark-ten.jpg)

星铁十连，含 5★ 角色、4★ 角色、3★ 光锥：

![星铁十连](docs/images/hsr-ten.jpg)

方舟单抽 6★：

![方舟单抽六星](docs/images/ark-single.jpg)

星铁单抽 5★ 角色：

![星铁单抽角色](docs/images/hsr-single.jpg)

星铁单抽 5★ 光锥：

![星铁单抽光锥](docs/images/hsr-lightcone.jpg)

## 📦 安装

需要 **AstrBot 4.30.0 及以上**。Python 侧依赖 Pillow 与 numpy，写在 `requirements.txt` 里。

**从插件市场安装（推荐）**：AstrBot 面板「插件」页 → 插件市场 → 搜「抽卡模拟器」，装上后启用。依赖由 AstrBot 自动装好。

**手动安装**：

1. 把插件放进 AstrBot 的插件目录：

   ```bash
   cd AstrBot/data/plugins
   git clone https://github.com/Banami873/astrbot_plugin_game_gacha.git
   ```

   Windows PowerShell 同样是这两条，`cd` 换成自己的 AstrBot 路径，路径含空格要加引号。

2. 回到 AstrBot 根目录，用它的解释器补依赖：

   ```bash
   # Windows
   .venv/Scripts/python.exe -m pip install -r data/plugins/astrbot_plugin_game_gacha/requirements.txt
   # Linux / macOS
   .venv/bin/python -m pip install -r data/plugins/astrbot_plugin_game_gacha/requirements.txt
   ```

3. 在 AstrBot 面板「插件」里找到它并启用（若未找到则重启 Astrbot 再次查看）。
4. 日志里出现「已装载 …」的几行，说明卡池与名册装载成功。
5. 在群里发 `/抽卡帮助`，照着用。

装完想自证一遍（换机器、换数据文件之后尤其该跑），在 AstrBot 根目录执行：

```bash
# Windows
.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/selfcheck.py
# Linux / macOS
.venv/bin/python data/plugins/astrbot_plugin_game_gacha/tools/selfcheck.py
```

它会核对指令、数据库表与随包快照，正常时退出码为 0，并列出核到的数量；非 0 时逐条说明缺什么。

## 🚀 快速开始

```
/抽卡帮助                  # 一屏说明：通用入口 + 各游戏的规则长文
/默认游戏 星铁             # 设一次，之后 /十连 不用再写游戏名
/十连                      # 抽 10 次
/十连 方舟 限定 庆典       # 精确到某个池：类别 + 池名前几个字
/仓库                      # 已获得的角色与兑换货币
/兑换 方舟 75              # 契约兑换：换当期 5★ UP
```

第一次抽卡会问你一句：既没写游戏、也没设过默认时，`/十连` 回「你要抽哪个？」。回一个游戏名就行，有效期可配（`session_ttl`），答完会把刚才那条指令补跑一遍。名字有歧义时列出候选让你重打，不替你挑。

## 指令一览

13 条通用命令，游戏写在第二个词（`/十连 星铁 光锥 火花`），省略就用你自己的默认游戏。

| 指令 | 说明 |
|---|---|
| `/抽卡帮助 [游戏]` | 一屏说明：通用入口 + 各游戏的规则长文 |
| `/抽卡签到` | 每天给每个游戏各领一次（一条消息两段） |
| `/抽卡更新 [游戏]` | 管理员：立刻检查新卡池，拉取数据与出图素材，跑完回一条结果 |
| `/默认游戏 [方舟\|星铁\|重置]` | 看不写游戏名时抽哪个、设一个、或清空 |
| `/单抽 [游戏] [类别] [池名] [次数]` | 抽 1 次；末尾数字可重复多次（需管理员开） |
| `/十连 [游戏] [类别] [池名] [次数]` | 抽 10 次；末尾 `3` 表示十连三次（30 抽） |
| `/卡池查询 [游戏] [类别\|全部]` | 正在开的池子、UP 名单与结束时间 |
| `/历史卡池 [游戏] [年份] [类别]` | 全部历史池，按年份翻；只给可抽的池打标 |
| `/沙盒 [开\|关\|状态]` | 试抽：不扣主档抽数，结果在临时空档累加，退出即焚；裸发切换 |
| `/仓库 [游戏]` | 已获得的角色与兑换货币；页眉写明看的是主档、沙盒档还是历史档 |
| `/兑换 [游戏] [参数…]` | 方舟契约兑换（75 / 200 / 300）与星铁兑换；方舟可写 `历史 <全称>` |
| `/抽数修改 [游戏] <整数> [@成员] [历史]` | 管理员增减抽数，可写负数；尾词「历史」改历史档 |
| `/抽卡 [游戏] <动作> [参数…]` | 其余动作的入口（方舟自选、星铁星缘相邀 / 常驻自选） |

以下游戏名可以被识别： `方舟` / `星铁` / `ark` / `hsr` / `arknights`。

方舟的卡池类别共有五种：**限定 / 常驻 / 限时 / 中坚 / 联动**。想精确到某个池，就在类别后面加上卡池名称（可以简写）

自选和兑换命令是交互式的。bot 会先列出候选角色和编号，用户向 bot 发送要选的人的序号/名字，确认后再写入。

## 配置项

面板里都能改。取值写的是英文，面板上显示中文标签。

<!-- BEGIN config:top -->
| 键 | 默认 | 说明 |
|---|---|---|
| `enable_image` | 开 | 是否生成抽卡结果图 |
| `image_quality` | `medium` | 单抽立绘的画质：`high` 高、`medium` 中、`low` 低 |
| `signin_reward` | 10 | 每日签到发放抽数 |
| `newbie_bonus` | 30 | 新人礼发放抽数 |
| `global_free` | 关 | 所有抽卡不消耗抽数 |
| `sandbox_access` | `everyone` | 沙盒命令的使用权限：`everyone` 所有人、`admin` 管理员 |
| `warehouse_page_size` | 12 | 仓库每页显示上限，两个游戏共用，1–100 之间 |
| `preview_limit` | 25 | `/历史卡池` 不带参数时的显示条数上限，1–100 之间 |
| `category_limit` | 50 | 按「年份+类别」看历史卡池时的显示条数上限，1–100 之间 |
| `max_adjust` | 100000 | `/抽数修改` 单次加减上限，1–999999999 之间 |
| `check_times` | `04:00,12:00` | 每日检查更新时刻 |
| `allow_network` | 开 | 允许联网 |
<!-- END config:top -->

**`timeouts`（时效与预算）**：

<!-- BEGIN config:timeouts -->
| 键 | 默认 | 说明 |
|---|---|---|
| `session_ttl` | 300 | 会话有效时长（秒），5–1800 之间 |
| `sandbox_ttl` | 600 | 沙盒有效时长（秒），15–86400 之间 |
| `render_budget` | 15 | 出图等待预算（秒），1–300 之间 |
| `contract_warn_hours` | 72 | 契约失效提醒提前量（小时），0–336 之间 |
<!-- END config:timeouts -->

**`multi_pull`（一次多抽）**：

<!-- BEGIN config:multi_pull -->
| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | 关 | 允许一次多抽 |
| `max` | 10 | 多抽次数上限，1–100 之间 |
| `text` | 开 | 多抽时只回复文字摘要 |
| `summary_limit` | 8 | 多抽摘要里次高星列出的条数上限，1–100 之间 |
<!-- END config:multi_pull -->

**`history`（历史卡池）**：

<!-- BEGIN config:history -->
| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | 关 | 开放历史卡池 |
| `free` | 关 | 历史池不耗抽 |
| `save` | `sandbox` | 历史池抽卡结果写入的数据库：`sandbox` 沙盒、`isolated` 隔离、`shared` 同一存档 |
| `tickets` | `separate` | 隔离档的抽数来源：`shared` 共用、`separate` 独立 |
| `scope_ark` | `list` | 方舟历史池开放范围：`list` 名单、`all` 全部 |
| `pools_ark` | 空 | 方舟历史池名单 |
| `scope_hsr` | `list` | 星铁历史池开放范围：`list` 名单、`all` 全部 |
| `pools_hsr` | 空 | 星铁历史池名单 |
<!-- END config:history -->

## 📁 项目结构

```
core/           与游戏无关的件：概率数学、池骨架、水位分组、通用表与事务、会话、素材目录
app/            两款游戏各写一遍、差异只在数据与文案的流程：仓库菜单、抽卡顺序
games/ark/      方舟：规则、数据、文案、存档表、出图
games/hsr/      星铁：与方舟一一对应（两个包互不 import，文件名对得上）
main.py         外壳：13 条指令的注册、装载、每用户锁
tools/          命令行入口：重建快照、自检、出图预览
docs/           架构、模块、API、运维、规则数字页与走查；`docs/images/` 是 README 里的效果图
tests/          边界、契约、回归用例
```

加一款游戏只需新增 `games/<游戏>/` 一个包，再在 `main.py` 里写指令装饰器，`core/` 与 `app/` 一行不动。具体规则与协议见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)、[docs/STRUCTURE.md](docs/STRUCTURE.md)、[docs/API.md](docs/API.md)。

## 🛠️ 开发与验证

以下命令都在 AstrBot 根目录执行。`python` 用 AstrBot 自己的 venv。

```bash
# 全量用例（几分钟）
.venv/Scripts/python.exe -m pytest data/plugins/astrbot_plugin_game_gacha/tests -q

# 重建方舟快照（联网抓官方表与 PRTS）
.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_data.py
.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/build_limits.py

# 看星铁出图长什么样
.venv/Scripts/python.exe data/plugins/astrbot_plugin_game_gacha/tools/preview_hsr_render.py --seed 7
```

改配置项只改 `_conf_schema.json`，再跑一次 `tools/build_conf_docs.py` 重新生成 README 与运维文档里的那几张表。出问题的核查清单见 [docs/OPERATIONS.md](docs/OPERATIONS.md)。

## 许可证与素材

代码以 **AGPL-3.0** 发布，见 [LICENSE](LICENSE)。

- 干员立绘、卡池数据与游戏内 UI 贴图的版权归**上海鹰角网络科技有限公司**所有。
- 角色、光锥、卡池与相关素材的版权归**上海米哈游网络科技股份有限公司**所有。
- 本项目为**同人非商业**用途，用于群内娱乐与抽卡概率演示，与官方无任何关联。
- UI 贴图（`resources/ark/ui/`、`resources/hsr/ui/`）随包分发；**立绘与卡面不随包**，运行时下载到数据目录的 `assets/`。
- 字体文件不随包，运行时下载到数据目录。思源宋体以 SIL OFL 1.1 发布；HarmonyOS Sans 版权归华为，许可见 `resources/ark/fonts/LICENSE_HarmonyOS_Sans.txt`；星铁的图标字体与 StarRail 系列版权归米哈游。
