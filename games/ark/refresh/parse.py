"""方舟快照的裁剪：把上游原文变成随包发布的那几份 JSON。

公开：见 `__all__`。
不做什么：不发请求、不写盘、不判断要不要更新。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .. import data as banner_module
from .. import pools as pool_module
from .sources import (
    _RARITY_BY_TIER,
    _SKIP_PROFESSIONS,
    CHAR_SOURCE_URL,
    CST,
    KEEP_FIELDS,
    PRTS_ROSTER_URL,
    RULES_PATH,
    SOURCE_URL,
)


def meta_from_snapshot(payload: dict | None) -> dict[str, dict[str, str]]:
    """从已产出的干员快照里读回展示字段。

    Args:
        payload: 干员快照正文，可为 None。

    Returns:
        `{char_id: {name_en, profession, camp}}`。供离线重建与联网失败兜底。
    """
    found: dict[str, dict[str, str]] = {}
    for raw in _raw_characters(payload or {}):
        char_id = str(raw.get("id") or "")
        if not char_id:
            continue
        item = {
            key: str(raw.get(key) or "").strip()
            for key in ("name_en", "profession", "camp")
        }
        item = {key: value for key, value in item.items() if value}
        if item:
            found[char_id] = item
    return found




def channels_from_snapshot(payload: dict) -> dict[str, list[str]]:
    """从已产出的干员快照里读回基础池标记。

    Args:
        payload: 干员快照正文。

    Returns:
        `{char_id: [基础池…]}`，供离线重建用。
    """
    found: dict[str, list[str]] = {}
    for raw in _raw_characters(payload):
        char_id = str(raw.get("id") or "")
        marked = raw.get("channels")
        if char_id and isinstance(marked, list) and marked:
            found[char_id] = [str(channel) for channel in marked]
    return found




def _raw_pools(payload: dict) -> list[dict]:
    """取出池记录列表。

    Args:
        payload: 原始表或本脚本产出的快照。

    Returns:
        池记录列表。两种输入都认：原始表的 `gachaPoolClient`，或已产出的 `pools`。

    Raises:
        RuntimeError: 两种都找不到，说明输入不是卡池表。
    """
    if isinstance(payload.get("pools"), list):
        return payload["pools"]
    client = payload.get("gachaPoolClient")
    if isinstance(client, list):
        return client
    raise RuntimeError("找不到 gachaPoolClient 或 pools，输入不是卡池表")




def trim(payload: dict) -> dict:
    """把官方卡池表裁剪成快照结构。

    Args:
        payload: 官方原始表或已产出的快照。

    Returns:
        快照字典，含 `source` / `fetched_at` / `skipped` / `pools`。每个池都带 `gachaPoolId`、
        `gachaRuleType`、`openTime`、`endTime`；缺 id 或时间的记录计入 `skipped` 并跳过——它们
        在后续每次查询里都会解析失败，留着只是噪声。

    列表池的名单从 `dynMeta.charIdList` 提上来，下游就不必再关心 dynMeta 的嵌套。两种形态都
    认：原始表的嵌套位置，或已产出的扁平 `charIdList`，否则离线回读快照时会把名单洗掉。
    """
    pools: list[dict] = []
    skipped = 0
    for raw in _raw_pools(payload):
        try:
            pool_id = str(raw["gachaPoolId"])
            open_time = int(raw["openTime"])
            end_time = int(raw["endTime"])
        except (KeyError, TypeError, ValueError):
            skipped += 1
            continue
        item: dict = {
            "gachaPoolId": pool_id,
            "gachaRuleType": str(raw.get("gachaRuleType") or ""),
            "gachaPoolName": str(raw.get("gachaPoolName") or ""),
            "gachaIndex": int(raw.get("gachaIndex") or 0),
            "openTime": open_time,
            "endTime": end_time,
        }
        for field in KEEP_FIELDS:
            if field in item:
                continue
            if raw.get(field) is not None:
                item[field] = raw[field]
        # 名单既可能在原始表的 dynMeta.charIdList 里，也可能已经是本脚本产出的
        # 扁平 charIdList——两种都要认，否则 --offline 回读快照时会把名单洗掉。
        char_ids = raw.get("charIdList")
        if not char_ids and isinstance(raw.get("dynMeta"), dict):
            char_ids = raw["dynMeta"].get("charIdList")
        if char_ids:
            item["charIdList"] = [str(c) for c in char_ids]
        pools.append(item)
    pools.sort(key=lambda p: (p["openTime"], p["gachaPoolId"]))
    return {
        "source": SOURCE_URL,
        "fetched_at": datetime.now(CST).isoformat(timespec="seconds"),
        "skipped": skipped,
        "pools": pools,
    }




def limited_char_ids(pools: list[dict]) -> list[str]:
    """从卡池表反推限定干员 id 名单。

    Args:
        pools: 快照里的池记录。

    Returns:
        去重排序后的 id 列表。

    官方在限定池的 `limitParam.limitedCharId` 里写明了当期限定干员，全部池累计能覆盖完整的
    限定 6★ 名单——比按名字猜「谁算限定」可靠得多。
    """
    found: set[str] = set()
    for pool in pools:
        param = pool.get("limitParam")
        if isinstance(param, dict) and param.get("limitedCharId"):
            found.add(str(param["limitedCharId"]))
    return sorted(found)




def _raw_characters(payload: dict) -> list[dict]:
    """取出干员记录列表。

    Args:
        payload: 原始 `character_table` 或本脚本产出的快照。

    Returns:
        干员记录列表，每条带 `id`。两种输入都认：原始表的 `{id: {…}}`，或已产出的 `characters`。
    """
    if isinstance(payload.get("characters"), list):
        return payload["characters"]
    rows: list[dict] = []
    for char_id, value in payload.items():
        if isinstance(value, dict) and "name" in value:
            rows.append({**value, "id": char_id})
    return rows




def trim_characters(
    payload: dict,
    limited_ids: list[str] | tuple[str, ...] = (),
    channels: dict[str, list[str]] | None = None,
    meta: dict[str, dict[str, str]] | None = None,
) -> dict:
    """把官方干员表裁剪成快照结构。

    Args:
        payload: 官方原始表或已产出的快照。
        limited_ids: 从卡池表推出的限定干员 id。
        channels: 权威基础池数据（来自 PRTS）；None 表示不做基础池过滤，只用于诊断。
        meta: 渲染用的展示字段；缺了不影响抽卡。

    Returns:
        快照字典，含 `source` / `channel_source` / `fetched_at` / `skipped` /
        `excluded_no_channel` / `characters`。只留寻访能出的干员：3–6 星、非召唤物、可获取、且
        至少有一种基础池；每条带 id、name、rarity、channels；限定干员额外带 `limited`；
        `meta` 里有的再带 `name_en` / `profession` / `camp`。列表按星级降序、id 升序，同一份输入
        永远得到同一份输出。

    正式产出一律要求 `channels` 非空：缺了它就会把活动赠送和商店干员一起放回池子里。

    补齐规则：`limited` 取「卡池表推出的名单」与「输入里已标的」的并集，于是离线回读不会把
    限定标记洗掉；展示字段空值不写入，已写入的在离线重建时从旧快照继承。
    """
    limited = set(limited_ids)
    details = meta or {}
    characters: list[dict] = []
    skipped = 0
    excluded = 0
    for raw in _raw_characters(payload):
        try:
            char_id = str(raw["id"])
            name = str(raw["name"]).strip()
            rarity_raw = raw["rarity"]
            rarity = (
                rarity_raw
                if isinstance(rarity_raw, int)
                else _RARITY_BY_TIER[str(rarity_raw)]
            )
        except (KeyError, TypeError, ValueError):
            skipped += 1
            continue
        if not name or rarity not in _RARITY_BY_TIER.values():
            skipped += 1
            continue
        if str(raw.get("profession") or "") in _SKIP_PROFESSIONS:
            continue
        if raw.get("isNotObtainable"):
            continue
        item: dict = {"id": char_id, "name": name, "rarity": rarity}
        extra = details.get(char_id) or {}
        for key in ("name_en", "profession", "camp"):
            value = str(extra.get(key) or "").strip()
            if value:
                item[key] = value
        if channels is not None:
            marked = channels.get(char_id)
            if not marked:
                # 活动赠送、主线剧情、凭证/信用交易所、肉鸽奖励之类：任何一个寻访池
                # 都出不了他们，进字典就等于让玩家抽到抽不到的人。
                excluded += 1
                continue
            item["channels"] = sorted(marked)
        if char_id in limited or raw.get("limited"):
            item["limited"] = True
        characters.append(item)
    characters.sort(key=lambda c: (-c["rarity"], c["id"]))
    return {
        "source": CHAR_SOURCE_URL,
        "channel_source": PRTS_ROSTER_URL if channels is not None else "",
        "fetched_at": datetime.now(CST).isoformat(timespec="seconds"),
        "skipped": skipped,
        "excluded_no_channel": excluded,
        "characters": characters,
    }




def summarize_characters(snapshot: dict) -> str:
    """统计各星级人数与基础池分布，方便肉眼核对本次拉取是否合理。

    Args:
        snapshot: 干员快照。

    Returns:
        多行摘要。一个人可以同时在标准池与中坚池，故基础池分项之和大于总数；缺职业只影响出图，
        所以只提示不拦。
    """
    rows = snapshot.get("characters") or ()
    counts: dict[int, int] = {}
    channel_counts: dict[str, int] = {}
    for character in rows:
        counts[character["rarity"]] = counts.get(character["rarity"], 0) + 1
        for channel in character.get("channels") or ():
            channel_counts[channel] = channel_counts.get(channel, 0) + 1
    limited = sum(1 for c in rows if c.get("limited"))
    lines = [f"干员总数 {len(rows)}（限定 {limited}）"]
    for rarity in sorted(counts, reverse=True):
        lines.append(f"  {rarity} 星 {counts[rarity]:>4}")
    if channel_counts:
        # 一个人可以同时在标准池与中坚池，故分项之和大于总数。
        parts = " / ".join(
            f"{name} {channel_counts.get(name, 0)}"
            for name in ("standard", "classic", "limited", "linkage")
        )
        lines.append(f"  基础池：{parts}")
    if snapshot.get("excluded_no_channel"):
        lines.append(f"排除无基础池的干员 {snapshot['excluded_no_channel']} 名")
    if snapshot.get("skipped"):
        lines.append(f"跳过无法解析的记录 {snapshot['skipped']} 条")
    professions = sorted({c["profession"] for c in rows if c.get("profession")})
    if professions:
        lines.append("  职业：" + " / ".join(professions))
    missing = sum(1 for c in rows if not c.get("profession"))
    if missing:
        # 缺职业只影响出图（不画职业图标），不影响抽卡，所以只提示不拦。
        lines.append(f"  缺职业字段 {missing} 名（出图时不画职业图标）")
    return "\n".join(lines)




# ---- PRTS 卡池名单 -----------------------------------------------------

# 解析与对齐都在 `games/ark/data.py`（运行时按文件路径加载它读快照）。
# 顶部已按包相对导入同一份实现（`from . import data as banner_module`）。


def build_banners(
    pools_payload: dict,
    chars_snapshot: dict,
    html: str,
    rules_path: Path = RULES_PATH,
) -> dict:
    """把 PRTS 页面与官方骨架对齐，产出名单快照。

    Args:
        pools_payload: 骨架快照或官方原始表。
        chars_snapshot: 干员快照，用来把中文名反查成 id 与星级。
        html: PRTS「卡池一览」页面正文。
        rules_path: 规则表路径（取类别映射）。

    Returns:
        名单快照。每条都带 `pool_id`、`name`、`up6`；对不上的行进 `skipped` 而不是硬塞给某个池；
        名字查不到 id 的干员记进 `unknown_names`，方便发现字典漏人。
    """
    category_map = pool_module.load_category_map(rules_path)
    pools = pool_module.parse_pools(pools_payload, category_map)
    rows = banner_module.parse_banners(html)
    alignment = banner_module.align_banners(rows, pools)

    name_to_id = {
        str(c["name"]): str(c["id"]) for c in chars_snapshot.get("characters") or ()
    }
    rarity_of = {str(c["name"]): int(c["rarity"]) for c in chars_snapshot.get("characters") or ()}
    snapshot = banner_module.build_banner_snapshot(
        alignment, name_to_id, rarity_of, source=banner_module.PRTS_URL
    )
    snapshot["parsed_rows"] = len(rows)
    return snapshot




def summarize_banners(snapshot: dict) -> str:
    """打印名单覆盖率，方便判断这次抓取值不值得落盘。

    Args:
        snapshot: 名单快照。

    Returns:
        多行摘要：条数、有 6★ 名单的条数、有池名的条数、查不到的干员、未对齐的行数。
    """
    banners = snapshot.get("banners") or ()
    named = sum(1 for b in banners if len(b.get("name") or "") > 1)
    with_up6 = sum(1 for b in banners if b.get("up6"))
    lines = [
        f"名单条数 {len(banners)}（解析 {snapshot.get('parsed_rows', '?')} 行）",
        f"  有 6★ 名单 {with_up6} 条 · 有池名 {named} 条",
    ]
    unknown = snapshot.get("unknown_names") or ()
    if unknown:
        lines.append(f"  字典里查不到的干员 {len(unknown)} 名：{'、'.join(unknown[:8])}")
    if snapshot.get("skipped"):
        lines.append(f"  未对齐的行 {snapshot['skipped']} 条（保留「UP 名单未获取」）")
    return "\n".join(lines)




def summarize(snapshot: dict) -> str:
    """统计各池型数量，方便肉眼核对本次拉取是否合理。

    Args:
        snapshot: 骨架快照。

    Returns:
        多行摘要，按池型数量降序。
    """
    counts: dict[str, int] = {}
    for pool in snapshot["pools"]:
        key = pool["gachaRuleType"] or "(空)"
        counts[key] = counts.get(key, 0) + 1
    lines = [f"池总数 {len(snapshot['pools'])}"]
    for key, value in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"  {key:<24} {value:>4}")
    if snapshot.get("skipped"):
        lines.append(f"跳过无法解析的记录 {snapshot['skipped']} 条")
    return "\n".join(lines)
