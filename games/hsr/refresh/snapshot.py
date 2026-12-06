"""星铁快照的读写、结构检查与规则合并。

公开：见 `__all__`。
不做什么：不决定抓什么、不算卡池内容。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .sources import (
    KIND_CHARACTER,
    KIND_COLLAB_CHARACTER,
    KIND_COLLAB_LIGHT_CONE,
    KIND_LIGHT_CONE,
    KIND_STANDARD,
)


def load_json(path: Path) -> Any:
    """读一份 JSON。

    Args:
        path: 文件路径。

    Returns:
        解析后的对象。

    Raises:
        OSError: 文件读不到。
        ValueError: 不是合法 JSON。
    """
    return json.loads(path.read_text(encoding="utf-8"))




def _read_json(path: Path) -> dict:
    """读一份映射；缺文件或坏文件都当「没有」——补不回来时也不能整趟失败。"""
    try:
        data = load_json(path)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}




def write_json(path: Path, data: Any) -> None:
    """先写临时文件再替换，半截 JSON 比旧数据危险得多。

    Args:
        path: 目标路径，父目录不存在时创建。
        data: 要写的对象。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)




def without_timestamp(snapshot: dict[str, Any]) -> dict[str, Any]:
    """去掉 `fetched_at` 之后的快照，用于判断内容有没有变。

    Args:
        snapshot: 快照正文。

    Returns:
        不含时间戳的副本。
    """
    return {key: value for key, value in snapshot.items() if key != "fetched_at"}




def merge_rules(existing: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
    """补上新增的段落，保留手改过的值。

    `pool_rules.json` 的约定是「存在则不覆盖，手改优先」。加了新池型之后旧文件里没有那一段，
    直接跳过会让新池型套不到参数，所以只补缺的键，已写的一律不动。

    Args:
        existing: 盘上现有的规则。
        defaults: 默认规则。

    Returns:
        合并后的规则。
    """
    merged = dict(existing)
    for key, value in defaults.items():
        merged.setdefault(key, value)
    return merged




def check_structure(
    roster: dict[str, Any], pools_doc: dict[str, Any], rules: dict[str, Any]
) -> list[str]:
    """随包数据能不能被运行时直接吃下去的校验。

    `--offline` 与刷新共用这一份，避免两处判据分叉。

    Args:
        roster: 名册正文。
        pools_doc: 卡池快照。
        rules: 规则正文。

    Returns:
        问题列表；空列表表示通过。
    """
    problems: list[str] = []
    characters = roster.get("characters") or []
    cones = roster.get("light_cones") or []
    char_ids = {row["id"] for row in characters}
    cone_ids = {row["id"] for row in cones}
    if not characters:
        problems.append("roster.json 里没有角色")
    if not any(row["rarity"] == 5 for row in characters):
        problems.append("roster.json 里没有 5★ 角色")
    if not any(row["rarity"] == 3 for row in cones):
        problems.append("roster.json 里没有 3★ 光锥（3★ 位会抽空）")
    if any("{" in row["name"] for row in characters):
        problems.append("roster.json 里还有 {NICKNAME} 这类占位名")

    pools = pools_doc.get("pools") or []
    if not pools:
        problems.append("pools.json 里没有卡池")
    kinds: dict[str, int] = {}
    for pool in pools:
        kind = pool.get("kind")
        kinds[kind] = kinds.get(kind, 0) + 1
        five = pool.get("up5") or []
        four = pool.get("up4") or []
        if kind in (KIND_LIGHT_CONE, KIND_COLLAB_LIGHT_CONE):
            if len(five) != 1:
                problems.append(f"{pool.get('pool_id')}：光锥池 up5 不是恰好 1 张")
            # `owner` 可缺（旧快照、或命途校验没过），有就必须是名册里的角色。
            owner = pool.get("owner")
            if owner is not None:
                owner_id = owner.get("id") if isinstance(owner, dict) else None
                if owner_id not in char_ids:
                    problems.append(
                        f"{pool.get('pool_id')}：owner {owner_id} 不是名册里的角色"
                    )
            source = cone_ids
        elif kind in (KIND_CHARACTER, KIND_COLLAB_CHARACTER):
            if len(five) != 1:
                problems.append(f"{pool.get('pool_id')}：角色池 up5 不是恰好 1 个")
            source = char_ids
        elif kind == KIND_STANDARD:
            if five or four:
                problems.append(f"{pool.get('pool_id')}：常驻池不该有 UP 名单")
            source = char_ids
        else:
            problems.append(f"{pool.get('pool_id')}：kind「{kind}」不认识")
            continue
        if len(four) > 3:
            problems.append(f"{pool.get('pool_id')}：up4 超过 3 个")
        for item in (*five, *four):
            if item.get("id") not in source:
                problems.append(f"{pool.get('pool_id')}：{item.get('name')} 不在名册里")
        for key in ("start_time", "end_time"):
            if not isinstance(pool.get(key), int):
                problems.append(f"{pool.get('pool_id')}：{key} 不是整数")

    for kind in (KIND_CHARACTER, KIND_LIGHT_CONE, KIND_STANDARD):
        if not kinds.get(kind):
            problems.append(f"pools.json 里没有 {kind} 池")

    standard5 = rules.get("standard5") or []
    cone5 = rules.get("standard_cone5") or []
    if len(standard5) != 7:
        problems.append(f"pool_rules.json 的 standard5 不是 7 人（{len(standard5)}）")
    if len(cone5) != 7:
        problems.append(f"pool_rules.json 的 standard_cone5 不是 7 张（{len(cone5)}）")
    for item_id in standard5:
        if item_id not in char_ids:
            problems.append(f"standard5 里的 {item_id} 不在名册里")
    for item_id in cone5:
        if item_id not in cone_ids:
            problems.append(f"standard_cone5 里的 {item_id} 不在名册里")
    return problems
