# 第三条走读：仓库与菜单会话

## 1. 玩家发什么

- `/仓库`：开菜单，停在第 1 页。之后可以只回一个数字或一个翻页词。
- `/仓库 5星`：一次性查看 5★，不开菜单。
- `/仓库 5星 2`：看 5★ 的第 2 页，一次性。
- 菜单里回 `6` / `5` / `0`：切档位。方舟的 `0` 是「全部」，星铁另有 `角色` / `光锥`。
- 菜单里回 `下一页` / `上一页` / `返回`：翻页。
- 菜单里回 `退出` / `取消` / `放弃`：关掉菜单。

## 2. 调用顺序

1. `main.py::cmd_warehouse` 收事件，交给 `cli.dispatch("仓库")`；方舟最终进
   `games/ark/commands.py::cmd_inventory`，星铁进 `games/hsr/commands.py::cmd_warehouse`。
2. `app/warehouse.py::parse_args` 解析档位与页码，返回 `Args`。档位表由各游戏的
   `Spec` 提供：方舟是 `games/ark/warehouse.py::tab_of_word`，星铁是
   `games/hsr/views.py::warehouse_tab_of`。
3. `_warehouse_text` 取一页：
   - `app/warehouse.py::select_view` 决定读哪本账（临时档 / 历史档 / 主档）；
   - 方舟用 `warehouse.build` + `star_counts` + `filter_entries`，星铁用
     `commands._warehouse_rows` + `_filter_rows`；
   - `app/warehouse.py::slice_page` 切页并给出 `adjusted`；
   - 版式由 `views.render_warehouse` 拼。
4. 需要菜单时 `app/warehouse.py::open_session` 在 `core/session.py` 的会话表里记一条。
5. 之后玩家发的裸消息由 `cli.dispatch_session` 读会话里的 `owner`，直接交给
   `games/<游戏>/commands.py::on_warehouse_free_text`，再进
   `app/warehouse.py::handle_free_text`。

## 3. 必须讲清的六件事

**档位编号就是星级。** 回 `6` 看 6★、回 `5` 看 5★，不做顺序号换算。星铁没有 6★，
所以 `6` 不在它的 `tab_keys` 里，那条消息会放行给 LLM，不会把聊天吃掉。

**为什么裸数字只能有一个含义。** 同一个指令里的数字如果既能当星级又能当页码，玩家
没法判断「回 5」是看 5★ 还是翻到第 5 页。所以页码只在带档位词时写：`/仓库 5星 2`。

**页码越界为什么回第 1 页。** 翻过头的人想看的其实是「从头再来一遍」，按到最后一页
只会再翻一次。`slice_page` 把页码改成 1，并把 `adjusted` 置真，调用方据此加一句
「没有第 N 页，已回到第 1 页」。

**为什么全插件只有一张会话表。** 会话表挂在壳上（`core/session.py::table`），键是
`(uid, platform)`，一个人最多一条。游戏各自持有字典会让同一条裸消息被三个模块抢，
这正是 v0.4 的病根。

**为什么按 `owner` 直接投递。** `cli.dispatch_session` 读会话里的 `owner`（就是
`game_id`），直接交给那个游戏，不按注册顺序挨个问「这条是不是你的」。挨个问的写法
在加第三个游戏时会变成「谁先声明谁吃掉」。

**会话超时以后为什么是提示重开。** 会话只在内存里，进程重启就没了。超时后继续接，
玩家会以为还在上一条菜单里。外壳用会话里存的 `label` 与 `reopen` 拼一句「已超时，
请重新发 /仓库」，这两个字段由创建方写好，外壳不认识任何游戏名。

## 4. 读完应能回答

1. 玩家在群里只发了一个「3」，为什么它给了这个游戏的仓库菜单，而不是另一个游戏的？
2. 回「6」和发 `/仓库 6星 2`，为什么一个开菜单、一个不开？
3. 会话表里为什么不能同时有两条属于同一个人的记录？
