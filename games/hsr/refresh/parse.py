"""星铁快照的解析与组装：wiki 模板变成卡池，名册变成角色与光锥。

公开：见 `__all__`。
不做什么：不发请求、不写盘；`collect` 只负责把抓取与解析串起来。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .fetch import (
    fetch_text,
    wiki_wikitext,
)
from .sources import (
    _CHARS_CANDIDATES,
    _CONES_CANDIDATES,
    BUNDLE_SERIES,
    CHARS_URL,
    COMMENT_RE,
    CONES_URL,
    CST,
    DEFAULT_RULES,
    FAMILIES,
    KIND_CHARACTER,
    KIND_COLLAB_CHARACTER,
    KIND_COLLAB_LIGHT_CONE,
    KIND_LIGHT_CONE,
    PATH_CN,
    PERMANENT_END,
    POOL_ID_RE,
    STANDARD_CHARACTERS,
    STANDARD_CONES,
    STANDARD_POOL,
    SUBPAGE_RE,
    WIKI_INDEX_PAGE,
)


def parse_templates(text: str, template: str) -> list[dict[str, str]]:
    """把 `{{template|k=v|k=v}}` 逐个拆成字段字典。

    模板体内没有嵌套的 `{{}}`，所以切到第一个 `}}` 就是结尾。先剥注释再切，注释里出现 `}}`
    才不会把模板截断。重复的键以后出现的为准——wiki 上出现过编辑者补写同名参数。

    Args:
        text: 页面源码。
        template: 模板名，如 `跃迁`。

    Returns:
        字段字典列表，按出现顺序。
    """
    marker = "{{" + template
    blocks: list[dict[str, str]] = []
    for chunk in text.split(marker)[1:]:
        body = COMMENT_RE.sub("", chunk).partition("}}")[0]
        fields: dict[str, str] = {}
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("|"):
                continue
            key, sep, value = line[1:].partition("=")
            if sep and key.strip():
                fields[key.strip()] = value.strip()
        blocks.append(fields)
    return blocks




def split_names(value: str) -> list[str]:
    """把 wiki 的顿号分隔名单切开。

    Args:
        value: 形如 `艾丝妲、玲可、驭空`。

    Returns:
        名字列表，已去空白与空项。
    """
    return [name.strip() for name in value.split("、") if name.strip()]




def cst_to_unix(text: str) -> int:
    """把 wiki 上的北京时间转成 unix 秒。

    只认 `2026/11/11 10:00` 这种形式。

    Args:
        text: 时间原文。

    Returns:
        unix 秒。

    Raises:
        ValueError: 形式对不上。
    """
    raw = text.strip()
    for pattern in ("%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            moment = datetime.strptime(raw, pattern)
        except ValueError:
            continue
        return int(moment.replace(tzinfo=CST).timestamp())
    raise ValueError(f"看不懂的时间：{text!r}")




def build_roster(characters: dict[str, Any], cones: dict[str, Any]) -> dict[str, Any]:
    """裁出名册需要的字段。

    `{NICKNAME}` 是开拓者的占位名（八条命途各一个 id），抽出来会变成「{NICKNAME}」，直接排除。
    其余字段保留源站大小写（`path: Knight`）。

    Args:
        characters: StarRailRes 的角色表。
        cones: StarRailRes 的光锥表。

    Returns:
        名册正文，含 `characters` 与 `light_cones` 两段。
    """
    char_rows = []
    for row in characters.values():
        name = (row.get("name") or "").strip()
        if not name or "{" in name:
            continue
        char_rows.append(
            {
                "id": str(row["id"]),
                "name": name,
                "rarity": int(row["rarity"]),
                "path": row.get("path", ""),
                "element": row.get("element", ""),
            }
        )

    # 重名的角色补命途后缀，跟 wiki 的叫法对齐（三月七 -> 三月七•存护 / 三月七•巡猎）。
    same_name: dict[str, int] = {}
    for row in char_rows:
        same_name[row["name"]] = same_name.get(row["name"], 0) + 1
    for row in char_rows:
        if same_name[row["name"]] > 1:
            row["name"] = f"{row['name']}•{PATH_CN.get(row['path'], row['path'])}"

    cone_rows = []
    for row in cones.values():
        name = (row.get("name") or "").strip()
        if not name:
            continue
        cone_rows.append(
            {
                "id": str(row["id"]),
                "name": name,
                "rarity": int(row["rarity"]),
                # 命途只给「光锥池配对持有角色」做自校验用，运行时读名册时不用它。
                "path": row.get("path", ""),
            }
        )
    return {
        "characters": sorted(char_rows, key=lambda row: int(row["id"])),
        "light_cones": sorted(cone_rows, key=lambda row: int(row["id"])),
    }




def _family_pools(
    texts: list[str],
    roster: dict[str, Any],
    family: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """把一个模板族（角色 / 光锥）的期次全解析出来。

    返回 `(卡池, 跳过原因)`。跳过不是失败：UP 人数不对、名册里查不到、时间写着看不懂，
    都只丢这一条并打印原因，免得「少了一个池」看不出是漏抓还是有意跳过。
    """
    lookup = {
        row["name"]: row["id"] for row in roster[family["source"]]
    }
    pools: list[dict[str, Any]] = []
    skipped: list[str] = []
    label = family["label"]

    for text in texts:
        for fields in parse_templates(text, family["template"]):
            five_names = split_names(fields.get(family["five_key"], ""))
            four_names = split_names(fields.get(family["four_key"], ""))
            name = (fields.get("名称") or fields.get("卡池名称") or "").strip()
            number = f"{fields.get('期数', '?')}-{fields.get('卡池编号', '?')}"
            display = name or (five_names[0] if five_names else "未命名")

            if len(five_names) not in family["five_counts"]:
                skipped.append(
                    f"{label} {number} {display}：5★ UP {len(five_names)} 个，"
                    "只认 1 个（普通池）或 3 个（复刻合集）"
                )
                continue
            if len(four_names) > family["four_max"]:
                skipped.append(
                    f"{label} {number} {display}：4★ UP {len(four_names)} 个，超过 "
                    f"{family['four_max']} 个"
                )
                continue
            try:
                start_time = cst_to_unix(fields["开始时间"])
            except (KeyError, ValueError):
                skipped.append(f"{label} {number} {display}：缺开始时间或看不懂")
                continue

            raw_end = fields.get("结束时间", "").strip()
            permanent = False
            try:
                end_time = cst_to_unix(raw_end)
            except ValueError:
                # 联动池的结束时间写「长期」——官方就是这么写的，把它当常开池处理。
                if "长期" not in raw_end:
                    skipped.append(
                        f"{label} {number} {display}：结束时间「{raw_end}」既不是时刻也不是长期"
                    )
                    continue
                permanent = True
                end_time = PERMANENT_END

            kind = family["collab_kind"] if permanent else family["kind"]
            stem = f"{family['prefix']}-{'collab-' if permanent else ''}{number}"

            missing = [n for n in five_names + four_names if n not in lookup]
            if missing:
                skipped.append(f"{label} {number} {display}：名册里查不到 {'、'.join(missing)}")
                continue

            # 多 UP 的复刻合集（角色「铭心之萃」、光锥「真意之汇」）在游戏里其实是并排的
            # 三张单 UP 池，玩家选一张作为指定，wiki 却把三张写成一条。按官方拆开：
            # 池名取「合集名•UP 名」，`series` 留住合集名，方便用「真意之汇」这种泛称来选。
            # 只有这两个合集名是官方叫法；wiki 上偶尔把别的池名抄过来，那就不当合集名用。
            series = name if len(five_names) > 1 and name in BUNDLE_SERIES else ""
            # 卡池类型 1 = 新角色/新光锥，2/3 = 复刻与合集。`featured` 用来定「不带池名
            # 时抽哪张」：同一期往往并排开着新池 + 三张复刻，默认取新池才符合直觉。
            featured = fields.get("卡池类型", "").strip() == "1" and len(five_names) == 1
            targets = (
                [(one, f"{series}•{one}" if series else one) for one in five_names]
                if len(five_names) > 1
                else [(five_names[0], display)]
            )
            for index, (five, pool_name) in enumerate(targets, start=1):
                suffix = "" if len(targets) == 1 else f"-{index}"
                pools.append(
                    {
                        "pool_id": f"{stem}{suffix}",
                        "kind": kind,
                        "name": pool_name,
                        "series": series,
                        "featured": featured,
                        "permanent": permanent,
                        "start_time": start_time,
                        "end_time": end_time,
                        "up5": [{"id": lookup[five], "name": five}],
                        "up4": [{"id": lookup[n], "name": n} for n in four_names],
                    }
                )
    return pools, skipped




def _pair_key(pool_id: str) -> tuple[str, str, str, str] | None:
    """池 id → 配对键 `(联动, 期数, 卡池编号, 序号)`；`standard` 这类没有编号的返回 None。

    期数与编号是 wiki 模板的 `期数` / `卡池编号`，序号是复刻合集拆号时补的 `-1/-2/-3`。
    角色池与光锥池在这四段上同号，就是同一期同一张（合集里则同一位）。
    """
    match = POOL_ID_RE.match(pool_id)
    if not match:
        return None
    _, collab, period, number, suffix = match.groups()
    return (collab or "", period, number, suffix or "")




def attach_cone_owners(
    pools: list[dict[str, Any]], roster: dict[str, Any]
) -> list[str]:
    """给光锥池补 `owner`：同期同号的角色池 5★ 就是它的持有角色。

    只能这么配的原因：wiki 的光锥模板只有 `5星光锥` 一个 UP 字段，没有角色字段，快照里本来
    就没有这层关系；而池 id 的期数与编号在两种模板之间对齐，游戏里角色与专属光锥也同期上线。
    命途是唯一能自动校验的地方：5★ 角色的命途与自己的专属光锥一致，对不上说明 wiki 改了排列
    顺序，这时宁可不标，好过给玩家错人的光锥。

    Args:
        pools: 卡池列表，原地修改。
        roster: 名册正文，用来查命途。

    Returns:
        跳过原因列表；命途不一致才记，没有对应角色池是常态，不记。
    """
    owner_of: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for pool in pools:
        if pool["kind"] not in (KIND_CHARACTER, KIND_COLLAB_CHARACTER):
            continue
        key = _pair_key(pool["pool_id"])
        if key is not None:
            owner_of[key] = pool["up5"][0]

    char_path = {row["id"]: row.get("path", "") for row in roster["characters"]}
    cone_path = {row["id"]: row.get("path", "") for row in roster["light_cones"]}
    problems: list[str] = []
    for pool in pools:
        pool.pop("owner", None)  # 重跑时先清掉上一次的结论，免得留下过期的人
        if pool["kind"] not in (KIND_LIGHT_CONE, KIND_COLLAB_LIGHT_CONE):
            continue
        key = _pair_key(pool["pool_id"])
        if key is None or key not in owner_of:
            continue
        owner = owner_of[key]
        cone = pool["up5"][0]
        want = char_path.get(owner["id"], "")
        got = cone_path.get(cone["id"], "")
        if want and got and want != got:
            problems.append(
                f"{pool['pool_id']} {pool['name']}：配到的 {owner['name']} 命途是 "
                f"{want}，光锥「{cone['name']}」是 {got}，不标持有角色"
            )
            continue
        pool["owner"] = {"id": owner["id"], "name": owner["name"]}
    return problems




def build_pools(
    texts: list[str], roster: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """把各段页里的两种模板变成卡池列表，并补上群星跃迁那条常驻池。

    Args:
        texts: 各段页的源码。
        roster: 名册正文。

    Returns:
        `(卡池列表, 跳过原因列表)`。跳过不是失败：UP 人数不对、名册里查不到、时间看不懂，
        都只丢这一条并记下原因。
    """
    pools: list[dict[str, Any]] = []
    skipped: list[str] = []
    for family in FAMILIES:
        found, reasons = _family_pools(texts, roster, family)
        pools += found
        skipped += reasons

    # 两族都解析完才配对：光锥池的持有角色在角色族那批池里。
    skipped += attach_cone_owners(pools, roster)

    seen: dict[str, str] = {}
    for pool in pools:
        if pool["pool_id"] in seen:
            raise ValueError(
                f"池 id 撞了：{pool['pool_id']}（{seen[pool['pool_id']]} / {pool['name']}）"
            )
        seen[pool["pool_id"]] = pool["name"]

    pools.append(dict(STANDARD_POOL))
    pools.sort(key=lambda pool: (pool["start_time"], pool["pool_id"]), reverse=True)
    return pools, skipped




def default_rules(roster: dict[str, Any]) -> dict[str, Any]:
    """在 `DEFAULT_RULES` 上补两张常驻名录的 id。

    id 按名字从名册反查，不手写：名册更新时漏改一个 id，表现是「群星池永远抽不到某人」，很难
    从现象反推。

    Args:
        roster: 名册正文。

    Returns:
        规则正文。

    Raises:
        KeyError: 名字在名册里查不到。宁可脚本失败，也不要写一份悄悄少人的数据。
    """
    char_id = {row["name"]: row["id"] for row in roster["characters"]}
    cone_id = {row["name"]: row["id"] for row in roster["light_cones"]}
    missing = [n for n in STANDARD_CHARACTERS if n not in char_id]
    missing += [n for n in STANDARD_CONES if n not in cone_id]
    if missing:
        raise ValueError(f"名册里查不到常驻名录里的 {'、'.join(missing)}")
    rules = json.loads(json.dumps(DEFAULT_RULES))  # 深拷贝，别让调用方改到常量
    rules["standard5"] = [char_id[n] for n in STANDARD_CHARACTERS]
    rules["standard_cone5"] = [cone_id[n] for n in STANDARD_CONES]
    return rules




def collect() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[str]]:
    """联网把四样东西准备好：名册、卡池、规则、跳过原因。

    Args:
        无。

    Returns:
        `(名册, 卡池快照, 规则, 跳过原因)`。

    Raises:
        任何一步失败都往外抛，调用方据此决定不写文件。
    """
    index_text = wiki_wikitext(WIKI_INDEX_PAGE)
    segments = SUBPAGE_RE.findall(index_text)
    if not segments:
        raise ValueError(f"「{WIKI_INDEX_PAGE}」页里没找到段页引用，wiki 结构可能变了")

    texts = [wiki_wikitext(page) for page in segments]
    roster = build_roster(
        json.loads(fetch_text(CHARS_URL, candidates=_CHARS_CANDIDATES)),
        json.loads(fetch_text(CONES_URL, candidates=_CONES_CANDIDATES)),
    )
    pools, skipped = build_pools(texts, roster)
    if not any(pool["kind"] == KIND_CHARACTER for pool in pools):
        raise ValueError("一个角色活动跃迁都没解析出来，不敢写文件")

    snapshot = {
        "fetched_at": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
        "source": "biligame-wiki",
        "pools": pools,
    }
    return snapshot, roster, default_rules(roster), skipped
