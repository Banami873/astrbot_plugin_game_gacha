# CONTEXT · core

这份文件放内核与工程侧的术语：分层、引擎、快照、文档结构。
两款游戏共用的玩法词在 `docs/CONTEXT/general.md`，方舟词在 `docs/CONTEXT/ark.md`，星铁词在 `docs/CONTEXT/hsr.md`。

## 工程侧

| 术语 | 英文 | 含义 |
|---|---|---|
| 引擎 | engine | 纯逻辑的抽卡概率计算，不碰数据库、不碰渲染 |
| 渲染 | render | 把抽卡结果画成图片 |
| 内核 | core | 与游戏无关的件：概率数学、池骨架、通用表与事务、抽数经济、落库方案、沙盒。不许 import `games/`，也不许出现某个游戏的语义 |
| 用例层 | app | 两款游戏各写了一遍、差异只在数据与文案的流程：仓库菜单、抽卡顺序。不许 import 具体游戏，也不许出现某一款游戏的语义。判据与首批内容见 `docs/adr/0001-four-layer-modules.md` |
| 游戏模块 | games/<game> | 一个游戏的规则、数据、文案与存档表。加游戏只新增目录（自己的 store 表与 runtime），内核与用例层不动。现有 `ark/`（`ark.db`）与 `hsr/`（`hsr.db`），两个库互不相干；包名用缩写，全名只出现在玩家看到的文案里 |
| 运行时 | runtime | 一个游戏的入口对象，放在 `GameGachaPlugin.games[<game_id>]`，持数据、规则表、存档与 `shell`。协议分三组（身份三、必选四、可选三），清单见 `docs/adr/0002-runtime-protocol.md`。方舟是 `games/ark/runtime.py` 的 `ArkRuntime`，星铁是 `games/hsr/runtime.py` 的 `HsrRuntime`（两边同名文件做同一件事）；外壳只认这本注册表 |
| 抓取包 | refresh | 一个游戏的抓取与热重载，放在 `games/<game>/refresh/`：地址与常量、抓取、解析、快照读写、检查点、命令行薄壳。两个游戏共用的是请求原语，不是抓取流程 |
| 请求层 | net | `core/net.py`：多镜像回退、超时、重试、ETag 条件请求。只发请求，不写文件；失败抛 `FetchError`（`RuntimeError` 的子类） |
| 素材映射 | site map | 站点把角色卡面与光锥卡面的编译产物放在哈希文件名下，映射表把这些哈希翻成 id。星铁的 `splash-map.json` / `light-cone-map.json` / 两份取景表由 `games/hsr/refresh/site.py` 从站点 JS 重建，写完后调 `render/portraits.py::reload_maps()` 让本进程用上新表 |
| 快照 | snapshot | 随插件发布的内置数据副本。单独说「快照」时指卡池骨架 `gacha_table.json`；另外两份是干员字典与名单快照 |
| 垂直切片 | vertical slice | 一条窄但端到端打通的改动路径，不是一个图层 |
