# AGENTS.md

AstrBot 插件：明日方舟 + 星穹铁道抽卡模拟器。两个游戏各一个存档（`ark.db` / `hsr.db`），
抽数、仓库、水位各记各的；**星铁的指令不能借用外壳的 `_register()`**（那个写方舟的库），
这是串账的入口。

本文只留入口与红线，其余都在下面四份里：

1. `skills/gacha-dev/SKILL.md` —— 按任务的操作步骤，和「改了哪里该跑哪几条用例」
2. `skills/gacha-dev/REFERENCE.md` —— 分层边界、命名、扩展点、平台约定、素材契约、测试纪律、写文档
3. `docs/ENGINEERING_NOTES.md` —— 踩过的坑，以及「为什么这么写」
4. `docs/ARCHITECTURE.md` —— 四层结构与调用链

功能与用户向说明看 `README.md`；术语口径在 `docs/CONTEXT/` 的四份表。

## 红线

1. **先入账再出图**：抽卡事务提交完成后才渲染；渲染抛异常只让图消失，抽数与水位不许回滚。
2. **自选池的可出范围是 `six_range` / `five_range` 一等字段**（`games/ark/choice.py`），不能塞进
   UP 名单充当「份额 0」——那会变成名单内均分，把选中者的份额稀释掉。
3. **内部池 id 绝不示人**（`DOUBLE_79_0_5` 这种）。显示名只走 `games/ark/pools.py::Pool.display_name`
   的三级回落，别在别处另写一套。
4. **历史池候选按开池时点裁**（`games/ark/debut.py`），当期池一律 `as_of=0`，不裁。

## 运行

在 AstrBot 根目录用 `.venv/Scripts/python.exe` 跑任何 python（`get_astrbot_root()` 取 `os.getcwd()`；
在插件目录里跑会生成含 `jwt_secret` 的 `data/cmd_config.json`，不得入库）。PATH 上的 python 可能是
别的版本且没有 PIL。

全量 `pytest tests` 要几分钟，只在用户批准时跑；改动用相关用例即可。

## 约定

全程中文：注释、文档字符串、日志、提交信息。中文不用比喻和四字口令代替直说，有直白的说法就用直白的说法；
规则与词表在 `skills/no-wenyan/`，写完可跑 `python skills/no-wenyan/scripts/check.py <文件>` 查命中的词
（在插件目录下跑，纯标准库，PATH 上的 python 也行）。
玩家能感知的改动随手写进 `CHANGELOG.md` 的 `[Unreleased]` 一节；纯内部改动（规范、脚本、注释）不写。
面向用户的文字（README、CHANGELOG、帮助文案、回复）只写「什么变成了什么」：好处、防住了什么问题、
和旧行为的对比都不写；术语只用 README 里解释过的，宾语给名词，不写「那份」这类指代。

## Git

- `master` 是常驻可跑线：随时可提交，前提是相关用例是绿的（该跑哪几条看 `SKILL.md` 的对照表）。
  发版只是打 tag，没有单独的发布分支。
- 一次提交改得完、中间态不红 → 直接提 `master`。要多次提交且中间态跑不起来（新功能、重构、
  换数据源、改出图）→ 从 `master` 开 `dev/<主题>`（如 `dev/snapshot-layers`），合回后即删。
- 合回 `master`：先逐个检查 dev 的中间提交能不能单独跑起来的两层意思——测试要绿，说出去的
  话也要做到：schema 列出的键、帮助或 README 写的行为，对应的业务代码和测试得在同一个提交里。
  只说出没做到（例如配置的基本结构提交里面板能改、业务还不读）算不可跑。
  每个中间提交都能跑 → `git rebase master` 后 `git merge --ff-only`，保留细历史。
  有中间提交不可跑 → 只把最后的结果合进 `master`：在 dev 上 `git reset --soft <base>` 重提
  一个提交（消息写最后做成了什么），再走 ff-only；或 `git merge --squash` 后提交。别把半成品
  提交留在 `master` 上——那是常驻可跑线，历史里每个提交都得能单独跑起来。
  没推送过的分支才 rebase 或 soft reset，推过就 `--no-ff` 合并完整历史。
- 版本号到发版才定，按语义化版本看改动性质（对外契约变 → minor，只动内部 → patch）；分支名不带版本号。
- 提交信息 `type(scope): 中文主题`。type 只取 feat / fix / docs / refactor / test / chore；scope 可省，
  写了就填模块名（`hsr` / `core` / `render` 这种）；主题一句话讲清改了什么。
- 一个改动一个提交：同一件事的代码、用例、文案放一起（拆开中间态跑不过 `test_copy_consistency`）；
  快照与素材的**有意重建**（写包内）单独一提交，运行时刷新写进 `<data>/` 的不进库。
- 不改写已推送的历史；真要改先 `git bundle create <路径> --all` 留一份；force 只用 `--force-with-lease`。
- 不许 `git add -A`：先 `git status`，再按路径 add。`.gitattributes` 规定库内与工作区都用 LF，
  别改回 CRLF；`status` 冒出一大片 `M` 而 `git diff` 为空，是索引里的尺寸过期（不是内容变了），
  跑 `git add --renormalize .` 重算，别把那批 `M` 提交。
- `dev/` 只给手上的分支；旧线归 `archive/`（`archive/pre-1.0` 是 1.0 前的发育史，只查不用）。
