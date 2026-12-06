# CONTEXT · hsr

这份文件放星铁专用的术语：跃迁池型、持有角色与站点映射里的星铁说法。
两款游戏共用的词在 `docs/CONTEXT/general.md`，内核与工程侧的词在 `docs/CONTEXT/core.md`，方舟词在 `docs/CONTEXT/ark.md`。

## 星铁专属

| 术语 | 英文 | 含义 | 别写成 |
|---|---|---|---|
| 池型 | pool kind | 星铁那边跃迁的分类，**同时是水位分桶的键**：`character` / `light_cone` / `collab_character` / `collab_light_cone` / `standard`。方舟的池型经 `pity_groups.json` 映射成 `group_key`，星铁直接用池型本身当 `group_key` | 卡池类型、池子种类 |
| 常开池 | permanent pool | 没有结束时点的池（星铁群星跃迁，以及 wiki 上结束时间写「长期」的联动池）。数据里 `permanent=true`、`end_time` 写 2100-01-01 而不判空，因为池骨架的判定就是 `open <= now < end` | 永久池、无期限池 |
| 新 UP 池 | featured pool | 同一期里「新角色 / 新光锥」的那一张（wiki 模板 `卡池类型 == 1`）。`限定` 作用域就是它，`光锥` 作用域里有多张时也优先它——这是本插件唯一「替玩家选」的地方 | 新池、首发池 |
| 持有角色 | owner | 光锥池 5★ 光锥属于哪个角色（专属光锥的主人），快照里写作 `owner: {id, name}`。抓取时按池 id 的「同期同号」配对、命途作自校验；只有 `光锥` / `联动光锥` 作用域把它当名字匹配，让玩家能写角色名选光锥池 | 主人、所属角色、作者 |
