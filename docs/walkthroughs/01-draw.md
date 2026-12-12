# 第一条走读：当期抽卡（单抽 / 十连 / 多抽 / 出图）

## 1. 玩家发什么

- `/十连`：用这个人的默认游戏。没设过默认游戏时先收到「你要抽哪个？」，在 `session_ttl` 的有效期内答一句
  「方舟」或「星铁」，原指令自动补跑；到点没答，再提醒一次。有效期可在配置面板改。
- `/十连 方舟`：游戏词固定是第二个词，省略就读默认游戏。
- `/十连 方舟 中坚`：用类别定池。
- `/十连 方舟 中坚甄选15`：用池名定池。
- `/十连 方舟 3`：多抽，一次跑 3 组十连。
- `/单抽 星铁 光锥 火花`：星铁的光锥池带一个角色名，表示「给这个角色抽光锥」。
- 池名写错：回一句说明并列出候选，不扣抽数，也不消耗随机数。

## 2. 调用顺序

方舟：

1. `main.py::cmd_pull_ten` 收事件，交给 `cli.dispatch("十连")`。
2. `cli.resolve` 去掉游戏词：写了就用写的，没写就读 `core/defaults.py` 里这个人的默认值；
   没有默认值时由 `cli.prompt` 开一条反问，并把原指令存在 `cli.begin_prompt` 里。
3. `cli.run` 调 `games/ark/runtime.py::ArkRuntime.run`，按 `action_table()`
   找到 `commands.pull`。
4. `games/ark/commands.py::_ArkPull.prepare` 定池：
   `batch.split_count` 去掉末尾的次数 →
   `pools.choose_pool` 认类别与池名，或用 `history.build` + `_history_target` 认历史池。
5. `app/pull.py::run` 接手顺序。第一步 `_saves_for` 调 `core/saves.py::plan_for`，
   给出扣哪本账、写哪本账。
6. `_ArkPull.before_draw` 检查这个池是否要先自选（`service.choice_pool`）。
7. `_ArkPull.draw` 在用户锁里调 `service.draw_and_commit`：
   `engine.draw_batch` 算一批 → `store.commit_pulls` 在同一个事务里扣抽、记水位、入仓库。
8. `_ArkPull.reply` 拼文案，调 `render/glue.py::render_result_image` 出图。

星铁走同一条顺序，第 4、7、8 步换成 `games/hsr/service.py::_HsrPull` 的
`prepare` / `draw` / `reply`。

## 3. 必须讲清的六件事

**池怎么定下来。** `pools.choose_pool` 收去掉次数之后的词。第一个词如果是类别名，先把
范围缩到这一类，剩下的词拼成池名前缀，在这个范围里找；第一个词不是类别名时，整串都当
池名前缀。匹配不唯一、类别不存在、池名对不上，都回一句说明并列出候选，不替玩家猜。
一个词都不写时抽当前开着的限定池；限定池没开就直说，不退化成「最新的池」。

**水位存在哪一组。** 方舟现行池按池型分组，组键由 `resources/ark/pity_groups.json`
决定（`pity_groups.group_key_of`）；历史池每期各算一组，组键是
`pity.history_group_key(pool_id)`。所以换一个不同池型的池，水位从零开始；换同一池型的
另一个池，水位接着算。星铁直接用池型当组键（`character` / `light_cone` /
`collab_character` / `collab_light_cone` / `standard`）。

**UP 份额怎么分配。** 先由 `core/engine.py::member_weights` 在名单内按份额分，剩下的
份额给同星级非 UP。方舟的「往期限定 5 倍权重」是另一层，由 `pools.UpShare` 提供倍数，
在 `member_weights` 里相乘，不改变名单内份额之和。

**每池前 10 抽保底何时失效。** 由 `engine.guarantee_count_of` 读池的开池时间与玩家
在这个池里的已抽次数，判断前 10 抽的保底还在不在。水位一旦跨池，这个判断只看当前池，
不看水位计数器。

**为什么先提交事务再画图。** `app/pull.py::run` 的第 3 步在锁里提交事务，第 4 步才调
`reply` 出图。渲染抛异常只让这次少一张图，抽数与水位已经入账，不回滚。反过来，余额
不足时在 `_saves_for` 或 `draw` 里就返回，连随机数都不消耗。

**多抽的摘要为什么只列次高星。** `core/batch.py::render_summary` 按星级分档，最高星
全列，次高星按 `settings.multi_summary_limit` 截断。一次 30 抽逐条列会刷屏，而玩家真正
要看的是「出了谁、还剩多少抽、水位到哪」。

## 4. 读完应能回答

1. 一次十连里，哪一步决定出谁？哪一步决定扣几次抽数？
2. 图没画出来的时候，抽数为什么已经少了？这个顺序如果反过来会出什么问题？
3. 同一个玩家先抽常驻、再抽中坚，水位为什么从零开始？
