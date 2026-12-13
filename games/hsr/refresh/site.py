"""站点素材映射：抓 JS、解析三张映射、写盘与体检。

公开：见 `__all__`。
不做什么：不读图、不画图；写完文件后调 `render.portraits.reload_maps()` 让本进程用上新表。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.parse
from pathlib import Path

from ....core import net as net_module
from .snapshot import (
    _read_json,
    load_json,
    write_json,
)
from .sources import (
    LC_JSON,
    LC_KEY,
    MAP_NAMES,
    MAX_JS,
    PATH_ICONS,
    SITE,
    SITE_UA,
    SPLASH_KEY,
    SRC_BLOCK,
    SRC_ENTRY,
    SRC_VAR,
    STATE_NAME,
    UI_DIR,
)


def _site_open(url: str) -> bytes:
    """站点 CDN 偶发 SSL EOF；抓 JS 时重试比半途失败划算。

    Args:
        url: 站点上的地址。

    Returns:
        响应字节。

    Raises:
        FetchError: 三次都失败。
    """
    return net_module.request_bytes(url, headers=SITE_UA, timeout=60, attempts=3)




def site_fetch(url: str) -> str:
    """取一段站点文本，按 UTF-8 解码。

    Args:
        url: 要抓的地址。

    Returns:
        正文。

    Raises:
        ValueError: 响应超过 8MB，不像 JS 或 HTML。
    """
    raw = _site_open(url)
    if len(raw) > 8_000_000:
        raise ValueError(f"{url} 太大，不像 JS/HTML")
    return raw.decode("utf-8", errors="ignore")




def site_fetch_bytes(url: str) -> bytes:
    """取站点的原始字节，供图片与字体比对。

    Args:
        url: 要抓的地址。

    Returns:
        响应字节。
    """
    return _site_open(url)




def homepage_js_urls() -> list[str]:
    """首页引用的全部 JS 入口 URL，去重保序。

    URL 带 Vite 内容哈希，列表本身就是指纹。

    Returns:
        URL 列表。
    """
    html = site_fetch(SITE + "/")
    seen: list[str] = []
    marks: set[str] = set()
    for rel in re.findall(r'["\']([^"\']+\.js)["\']', html):
        url = urllib.parse.urljoin(SITE + "/", rel)
        if url.startswith(SITE) and url not in marks:
            seen.append(url)
            marks.add(url)
    return seen




def site_fingerprint() -> str:
    """首页 JS 入口列表的哈希，漂移检测的全部依据。

    Returns:
        十六进制摘要。
    """
    urls = homepage_js_urls()
    if not urls:
        raise RuntimeError("首页里没解析出任何 JS 入口，站点结构可能变了")
    return hashlib.sha256("\n".join(sorted(urls)).encode("utf-8")).hexdigest()




def collect_js() -> list[str]:
    """从首页出发，递归收集所有 JS chunk 的源码。

    Returns:
        JS 源码列表。
    """
    html = site_fetch(SITE + "/")
    queue: list[str] = []
    seen: set[str] = set()
    for rel in re.findall(r'["\']([^"\']+\.js)["\']', html):
        url = urllib.parse.urljoin(SITE + "/", rel)
        if url.startswith(SITE) and url not in seen:
            queue.append(url)
            seen.add(url)

    sources: list[str] = []
    while queue and len(sources) < MAX_JS:
        url = queue.pop(0)
        try:
            text = site_fetch(url)
        except Exception as exc:  # noqa: BLE001 —— 某个 chunk 取不到就跳过
            print(f"跳过 {url}: {exc}", file=sys.stderr)
            continue
        sources.append(text)
        for rel in re.findall(r'["\']([^"\']+\.js)["\']', text):
            nxt = urllib.parse.urljoin(url, rel)
            if nxt.startswith(SITE) and nxt not in seen:
                queue.append(nxt)
                seen.add(nxt)
    return sources




def slug_to_file(js_sources: list[str]) -> dict[str, str]:
    """还原 id → 光锥卡面文件名。

    Args:
        js_sources: 站点 JS 源码。

    Returns:
        `{id: 相对路径}`。
    """
    webp: dict[str, list[tuple[str, int]]] = {}
    srcvar: dict[str, str] = {}
    keys: dict[str, str] = {}

    for text in js_sources:
        for match in SRC_BLOCK.finditer(text):
            entries = [
                (name, int(width))
                for name, width in SRC_ENTRY.findall(match.group(2))
            ]
            if entries:
                webp[match.group(1)] = entries
        for name, source in SRC_VAR.findall(text):
            srcvar[name] = source
        for path, name in SPLASH_KEY.findall(text):
            keys[path.rsplit("/", 1)[1].removesuffix(".webp")] = name

    out: dict[str, str] = {}
    for slug, name in keys.items():
        entries = webp.get(srcvar.get(name, ""), [])
        exact = [n for n, w in entries if w == 1280]
        chosen = exact[0] if exact else (entries[-1][0] if entries else None)
        if chosen:
            out[slug] = chosen
    return out




def light_cone_map(js_sources: list[str]) -> dict[str, dict]:
    """还原 id → 光锥卡面。

    站点的 `$assets` 这样造键：`full-art/<star>/<slug>.webp` 对应 `webp[0]=lc/small`、`[1]=medium`、
    `[2]=large`。战果页组件传 `size:"small"`，所以取第一档（约 150×210，53:74）。光锥卡没有
    `gachaCardOffset`，版式全由 `.lc-left/.lc-right` 的 CSS 决定。

    Args:
        js_sources: 站点 JS 源码。

    Returns:
        `{id: {宽, 高, 路径}}` 之类的映射。
    """
    webp: dict[str, list[tuple[str, int]]] = {}
    srcvar: dict[str, str] = {}
    for text in js_sources:
        for match in SRC_BLOCK.finditer(text):
            entries = [
                (name, int(width))
                for name, width in SRC_ENTRY.findall(match.group(2))
            ]
            if entries:
                webp[match.group(1)] = entries
        for name, source in SRC_VAR.findall(text):
            srcvar[name] = source

    joined = "\n".join(js_sources)
    rows: dict[str, dict] = {}
    for text in js_sources:
        for match in LC_JSON.finditer(text):
            try:
                data = json.loads(match.group(1))
            except Exception:  # noqa: BLE001 —— 别的 JSON.parse 不是角色表
                continue
            if not data or "itemID" not in data[0] or "combat_type" in data[0]:
                continue  # 角色表在上面跳过，这里只收光锥
            for row in data:
                rows[str(row["itemID"])] = {
                    "slug": row["name"],
                    "star": int(row["rarity"]),
                    "path": row.get("path", ""),
                }
    files: dict[str, tuple[str, str]] = {}
    for key, name in LC_KEY.findall(joined):
        entries = webp.get(srcvar.get(name, ""), [])
        if entries:
            # webp[0]=lc/small（战果卡），[1]=lc/medium（单抽大图），[2]=large。
            small = entries[0][0]
            medium = entries[1][0] if len(entries) > 1 else small
            files[key.rsplit("/", 1)[1].removesuffix(".webp")] = (small, medium)

    out: dict[str, dict] = {}
    for item_id, info in rows.items():
        pair = files.get(info["slug"])
        if pair:
            out[item_id] = {**info, "file": pair[0], "medium": pair[1]}
    return out




def single_splash_offsets(js_sources: list[str]) -> dict[str, dict]:
    """角色单抽大图用的 `splashartOffset`。

    站点单抽分支把立绘放进 `.item-content`（高 60vw），再用 `positionToStyle(splashartOffset)`
    写成 img 的 width/top/left 百分比。它和十连卡的 `gachaCardOffset` 是两个字段，不能互相代替。

    Args:
        js_sources: 站点 JS 源码。

    Returns:
        `{id: 偏移参数}`。
    """
    out: dict[str, dict] = {}
    for text in js_sources:
        for match in LC_JSON.finditer(text):
            try:
                data = json.loads(match.group(1))
            except Exception:  # noqa: BLE001 —— 别的 JSON.parse 不是角色表
                continue
            if not data or "combat_type" not in data[0]:
                continue  # 只收角色表：光锥表没有 combat_type
            for row in data:
                offset = row.get("splashartOffset")
                if isinstance(offset, dict) and offset:
                    out[str(row["itemID"])] = offset
    return out




def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()




def rebuild_site_maps(ui_dir: Path = UI_DIR, sources: list[str] | None = None) -> str:
    """递归抓站点 JS，重建三份映射并同步刷新渲染层常量。

    `sources` 已抓好时直接复用（CLI 还要拿同一批 JS 做背景与字体体检），不给就自己抓。
    `splash-map.json` 的 id→slug 是站点 JS 里没有的信息，补不了：缺文件时跳过这一份并照常重建
    另两份，否则一次误删会让光锥卡面与单抽取景永远刷新不动。三份映射本来都随包，这里只是兜底。

    光锥卡面与单抽取景表都挂在同一个大 chunk 上，站点慢的时候那一个 chunk 超时，解析结果就是
    空表。空表不写盘：保留旧文件并在摘要里说明，否则一次超时会把光锥卡面全换成图标。

    Args:
        ui_dir: 出图素材目录。
        sources: 已抓好的 JS 源码，可为 None。

    Returns:
        一行摘要。
    """
    if sources is None:
        sources = collect_js()
    if not sources:
        raise RuntimeError("没有抓到站点 JS，无法刷新映射")
    joined = "\n".join(sources)
    mapping = slug_to_file([joined])

    splash_path = ui_dir / "splash-map.json"
    splash = _read_json(splash_path)
    hit = 0
    for info in splash.values():
        name = mapping.get(info.get("slug", ""))
        if name:
            info["file"] = name
            hit += 1
    if splash:
        write_json(splash_path, splash)

    cones = light_cone_map(sources)
    single = single_splash_offsets(sources)
    kept: list[str] = []
    if cones:
        write_json(ui_dir / "light-cone-map.json", cones)
    else:
        cones = _read_json(ui_dir / "light-cone-map.json")
        kept.append("光锥卡面")
    if single:
        write_json(ui_dir / "splash-single-offset.json", single)
    else:
        single = _read_json(ui_dir / "splash-single-offset.json")
        kept.append("单抽取景")

    # 模块级常量在 import 时读盘：只写文件不刷常量，本进程内的出图永远用旧映射。
    from ..render import portraits as portraits_module

    portraits_module.reload_maps(ui_dir)

    line = (
        f"站点卡面 {len(mapping)} 张（命中 {hit}/{len(splash)}）、"
        f"光锥卡面 {len(cones)} 张、单抽取景 {len(single)} 条"
    )
    if not splash:
        line += "；splash-map.json 缺失，立绘映射未重建（该文件需随包提供）"
    if kept:
        line += f"；{'、'.join(kept)}未取到，沿用旧表"
    return line




def check_site(
    state_dir: Path | None,
    ui_dir: Path = UI_DIR,
    *,
    icons_dir: Path | None = None,
) -> str:
    """站点映射体检：JS 入口哈希比对，漂了才重建。

    Args:
        state_dir: 存指纹的目录，None 表示不持久化。
        ui_dir: 出图素材目录（运行时是可写的映射层，命令行重建时是随包目录）。
        icons_dir: 命途徽章所在目录；None 表示与 `ui_dir` 同一个。徽章只随包，运行时
            映射层里没有它们，所以要单独指。

    Returns:
        一行摘要。
    """
    state: dict = {}
    if state_dir is not None:
        try:
            state = load_json(Path(state_dir) / STATE_NAME)
        except (OSError, ValueError):
            state = {}
        if not isinstance(state, dict):
            state = {}
    ui_dir = Path(ui_dir)
    icons_base = Path(icons_dir) if icons_dir is not None else ui_dir
    # 映射文件（含随包的命途徽章）缺失也按「漂移」处理：JS 哈希没变不代表素材还在，
    # 缺文件时不重建就永远缺着——这正是「装完出图没立绘/没命途」的现场。
    absent = [name for name in MAP_NAMES if not (ui_dir / name).exists()]
    icons = [
        name
        for name in PATH_ICONS
        if not (icons_base / "path_icons" / f"{name}.png").exists()
    ]
    try:
        fingerprint = site_fingerprint()
    except Exception as exc:  # noqa: BLE001 —— 站点抓不到只记摘要，不动映射
        note = _assets_note(absent, icons)
        return f"星铁站点体检失败（映射未动）：{exc}{note}"
    if fingerprint == state.get("site_js_hash") and not absent:
        return f"星铁站点映射无漂移{_assets_note(absent, icons)}"

    try:
        detail = rebuild_site_maps(ui_dir)
    except Exception as exc:  # noqa: BLE001
        return f"星铁站点映射漂移但重建失败（映射未动）：{exc}{_assets_note(absent, icons)}"

    if state_dir is not None:
        state["site_js_hash"] = fingerprint
        try:
            write_json(Path(state_dir) / STATE_NAME, state)
        except OSError:
            pass  # state 写不上只意味着下轮多重建一次，无害
    # 重建后重新点一遍：splash-map 缺失时重建也补不回来，摘要得说实话。
    absent = [name for name in MAP_NAMES if not (ui_dir / name).exists()]
    return f"星铁站点映射已重建：{detail}{_assets_note(absent, icons)}"




def _assets_note(absent: list[str], icons: list[str]) -> str:
    """缺随包素材时的提醒。点名文件，否则只看到「出图不对」却查不出为什么。"""
    parts: list[str] = []
    if absent:
        parts.append("缺映射 " + "、".join(absent))
    if icons:
        parts.append(f"缺命途徽章 {len(icons)} 个（path_icons/*.png 只能随包，需取回）")
    return "；".join(parts)
