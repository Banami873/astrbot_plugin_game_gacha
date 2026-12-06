"""方舟的上游抓取：官方两张表、PRTS 三个接口，以及响应里能直接读出的部分。

公开：见 `__all__`。
不做什么：不裁剪快照、不写盘、不认识运行时的状态；失败一律抛 `RuntimeError`。
"""
from __future__ import annotations

import html
import json
import urllib.parse

from ....core import net as net_module
from .. import data as banner_module
from .sources import (
    _DATA_ATTR_RE,
    _DIV_TAG_RE,
    CHANNEL_BY_METHOD,
    PRTS_API_HEADERS,
    PRTS_API_URL,
    PRTS_HEADERS,
    PRTS_META_FIELDS,
    PRTS_META_MAX_PAGES,
    PRTS_META_PAGE,
    PRTS_MIN_CHANNELS,
    PRTS_MIN_META,
    PRTS_REVISION_PAGES,
    PRTS_ROSTER_URL,
    SOURCE_URL,
    USER_AGENT,
)


def fetch(url: str = SOURCE_URL, timeout: int = 90, candidates: list[str] | None = None) -> dict:
    """下载原始卡池表。

    Args:
        url: 表地址，默认官方的 `gacha_table.json`；也是快照 `source` 字段记的主源。
        timeout: 请求超时秒数。
        candidates: 依次回退的镜像地址列表；None 表示只用 `url` 一个源。

    Returns:
        解析后的正文，顶层是对象。

    Raises:
        RuntimeError: 所有源都网络异常、响应不是合法 JSON、或顶层不是对象（可能被重定向到了别的页面）。

    调用方据此决定是否保留旧快照——绝不能因为一次网络抖动就把已有数据清空。
    镜像按顺序试，某个源网络失败（连接被掐、超时）就退到下一个；某个源回了 HTTP
    错误（404/403）也退到下一个——不同镜像同步进度不一，主源缺文件时备源可能已有。
    全部候选都失败才抛，绝不在半途用残缺数据覆盖快照。
    """
    sources = candidates if candidates else [url]
    last_error: Exception | None = None
    for source in sources:
        try:
            body = net_module.request_bytes(
                source, headers={"User-Agent": USER_AGENT}, timeout=timeout
            )
        except net_module.FetchError as exc:
            last_error = exc
            continue
        try:
            payload = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            last_error = exc
            continue
        if not isinstance(payload, dict):
            last_error = RuntimeError("响应顶层不是对象，可能被重定向到了别的页面")
            continue
        return payload
    raise RuntimeError(f"下载失败（试了 {len(sources)} 个镜像）：{last_error}")




def fetch_with_etag(
    url: str,
    etag: str | None,
    timeout: int = 60,
    candidates: list[str] | None = None,
) -> tuple[bool, str | None]:
    """条件请求一张官方表。

    Args:
        url: 表地址（主源），也是快查 ETag 记账的主源。
        etag: 上次拿到的 ETag；None 表示首次部署，不带条件头。
        timeout: 请求超时秒数。
        candidates: 依次回退的镜像地址列表；None 表示只用 `url` 一个源。

    Returns:
        `(上游没变, 新 ETag)`。上游回 304 时第一项为 True，第二项为 None——没有「新 ETag」
        可回，调用方据此知道 state 里的旧值继续有效。

    Raises:
        RuntimeError: 所有镜像都网络失败。

    带 `If-None-Match` 去问的意义就在 304 上：上游回 304 就不必下载十几 MB 的正文。
    304 以 `HTTPError(code=304)` 的形态出现，必须显式接住。
    镜像按顺序试：网络失败（连接被掐、超时）退到下一个；某个镜像回 404/403 也退到
    下一个。**304 不回退**——它说明这个镜像上有这份表且没变，直接算「没变」。
    全部候选都失败才抛。

    条件请求本身在 `core/net.py` 的 `probe_etag`，这里只按本模块的二元组返回。
    """
    return net_module.probe_etag(
        url,
        etag,
        headers={"User-Agent": USER_AGENT},
        timeout=timeout,
        candidates=candidates,
    )




def parse_prts_channels(page: str) -> dict[str, list[str]]:
    """从 PRTS 干员一览的 HTML 里取出基础池数据。

    Args:
        page: 页面正文。

    Returns:
        `{char_id: [基础池…]}`，基础池取值见 `CHANNEL_BY_METHOD`。

    每个干员渲染成一个带 `data-*` 属性的 div，获取方式在 `data-obtain-method` 里、多个之间用
    逗号分隔；id 里的下划线被写成 `&#95;`，要反转义。没有基础池的干员不出现在结果里——它们
    本来就不该被抽到。
    """
    found: dict[str, list[str]] = {}
    for attrs in _DIV_TAG_RE.findall(page):
        fields = dict(_DATA_ATTR_RE.findall(attrs))
        char_id = html.unescape(fields.get("char-id", ""))
        if not char_id.startswith("char_"):
            continue
        methods = {part.strip() for part in fields.get("obtain-method", "").split(",")}
        channels = sorted(
            {CHANNEL_BY_METHOD[m] for m in methods if m in CHANNEL_BY_METHOD}
        )
        if channels:
            found[char_id] = channels
    return found




def fetch_prts_channels(timeout: int = 60) -> dict[str, list[str]]:
    """下载 PRTS 干员一览并解析出基础池数据。

    Args:
        timeout: 请求超时秒数。

    Returns:
        `{char_id: [基础池…]}`。

    Raises:
        RuntimeError: 网络异常、页面不是 UTF-8、或解析出的干员数低于 `PRTS_MIN_CHANNELS`。

    最后一种最要紧：一份残缺的基础池数据会让大半干员被当成「不可寻访」删掉，宁可整趟失败。
    """
    try:
        page = net_module.request_text(
            PRTS_ROSTER_URL,
            headers=PRTS_HEADERS,
            timeout=timeout,
            encoding="utf-8",
            errors="strict",
        )
    except net_module.FetchError as exc:
        raise RuntimeError(f"PRTS 干员一览下载失败：{exc}") from exc
    channels = parse_prts_channels(page)
    if len(channels) < PRTS_MIN_CHANNELS:
        raise RuntimeError(
            f"PRTS 只解析出 {len(channels)} 名干员，疑似被拦截或页面结构变化"
        )
    return channels




def parse_prts_meta_rows(payload: dict) -> dict[str, dict[str, str]]:
    """把 `cargoquery` 的响应读成干员展示字段。

    Args:
        payload: 接口返回的正文。

    Returns:
        `{char_id: {name_en, profession, camp}}`。空值不写进结果——空串当成「有值」会让出图时
        画一个不存在的图标。

    Raises:
        RuntimeError: 响应带 `error` 字段，由调用方走「沿用旧字段」那条路。

    字段名由查询时的别名决定，形如 `{"cargoquery": [{"title": {…}}, …]}`。
    """
    if "error" in payload:
        raise RuntimeError(f"PRTS 干员详情返回错误：{payload['error']}")
    found: dict[str, dict[str, str]] = {}
    for row in payload.get("cargoquery") or ():
        fields = row.get("title") if isinstance(row, dict) else None
        if not isinstance(fields, dict):
            continue
        char_id = str(fields.get("charId") or "").strip()
        if not char_id:
            continue
        item: dict[str, str] = {}
        for key, source in (
            ("name_en", "en"),
            ("profession", "profession"),
            ("camp", "logo"),
        ):
            value = str(fields.get(source) or "").strip()
            if value:
                item[key] = value
        if item:
            found[char_id] = item
    return found




def fetch_prts_meta(timeout: int = 60) -> dict[str, dict[str, str]]:
    """取干员的英文名、职业与阵营（渲染用）。

    Args:
        timeout: 单次请求超时秒数。

    Returns:
        `{char_id: {name_en, profession, camp}}`。

    Raises:
        RuntimeError: 网络异常、响应不是 JSON、或条数低于 `PRTS_MIN_META`。

    来源是 PRTS 的 `cargoquery` 接口，一次请求就能拿全，不必逐个解析干员页。这三个字段只影响
    出图的文字与图标、不参与抽卡，所以调用方抓不到时可以沿用旧字段，不像基础池那样必须整趟
    失败。接口单次最多 500 条，分页上限 `PRTS_META_MAX_PAGES` 是防 offset 失效时死循环的。
    """
    found: dict[str, dict[str, str]] = {}
    offset = 0
    for page in range(PRTS_META_MAX_PAGES):
        query = urllib.parse.urlencode(
            {
                "action": "cargoquery",
                "tables": "chara",
                "fields": PRTS_META_FIELDS,
                "order_by": "chara.charId ASC",
                "limit": str(PRTS_META_PAGE),
                "offset": str(offset),
                "format": "json",
            }
        )
        try:
            raw = net_module.request_bytes(
                f"{PRTS_API_URL}?{query}", headers=PRTS_API_HEADERS, timeout=timeout
            )
        except net_module.FetchError as exc:
            raise RuntimeError(f"PRTS 干员详情下载失败：{exc}") from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"PRTS 干员详情不是合法 JSON：{exc}") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("PRTS 干员详情响应顶层不是对象，可能被重定向了")
        rows = payload.get("cargoquery") or []
        found.update(parse_prts_meta_rows(payload))
        if len(rows) < PRTS_META_PAGE:
            break
        offset += PRTS_META_PAGE
    if len(found) < PRTS_MIN_META:
        raise RuntimeError(
            f"PRTS 只返回 {len(found)} 名干员的详情，疑似被拦截或接口变了"
        )
    return found




def fetch_prts_revisions(timeout: int = 60) -> dict[str, str]:
    """取两个 PRTS 页面的最后修订时间戳（快查用）。

    Args:
        timeout: 请求超时秒数。

    Returns:
        页面名 → 修订时间戳。

    Raises:
        RuntimeError: 网络异常、缺页面、或返回结构不认识。

    MediaWiki 的 `prop=revisions` 一条请求就能拿回全部页面的时间戳，比抓整页便宜几个量级。
    调用方按「本轮跳过」处理失败，绝不因此触发全量重建。
    """
    query = urllib.parse.urlencode(
        {
            "action": "query",
            "prop": "revisions",
            "titles": "|".join(PRTS_REVISION_PAGES),
            "rvprop": "timestamp",
            # 不带 rvlimit：MediaWiki 禁止「多页面 + rvlimit」混用（invalidparammix），
            # 而 rvprop=timestamp 本身就只回每个页面的最新一次修订，rvlimit=1 是多余的。
            "format": "json",
            "formatversion": "2",
        }
    )
    try:
        body = net_module.request_bytes(
            f"{PRTS_API_URL}?{query}", headers=PRTS_HEADERS, timeout=timeout
        )
    except net_module.FetchError as exc:
        raise RuntimeError(f"PRTS 修订时间戳下载失败：{exc}") from exc
    try:
        payload = json.loads(body.decode("utf-8"))
        pages = payload["query"]["pages"]
        rows = {
            str(page["title"]): str(page["revisions"][0]["timestamp"])
            for page in pages
        }
    except (KeyError, TypeError, IndexError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"PRTS 修订时间戳结构不认识：{exc}") from exc
    missing = [title for title in PRTS_REVISION_PAGES if title not in rows]
    if missing:
        raise RuntimeError(f"PRTS 没有返回页面的修订时间：{'、'.join(missing)}")
    return rows




def fetch_prts_banners(
    url: str | None = None,
    timeout: int = 60,
    *,
    section: str = "",
    min_banners: int = banner_module.MIN_BANNERS,
) -> str:
    """下载 PRTS「卡池一览」原始 HTML（主页或年度子页）。

    Args:
        url: 页面地址；None 表示主页。
        timeout: 请求超时秒数。
        section: 年度子页的节名，主页传空串。
        min_banners: 要求解析出的池记录下限，子页用 1。

    Returns:
        页面正文。

    Raises:
        RuntimeError: 网络异常、非 200、或页面里解析不出足够的池记录。

    抓取与校验都在 `games/ark/data.py` 的 `fetch_banners_html` 里，这里只转一手——请求头
    两份实现的老坑有测试钉着。失败由调用方决定是否退回旧名单：拿半张表覆盖快照比沿用旧数据
    危险得多。
    """
    options = {"timeout": timeout, "section": section, "min_banners": min_banners}
    if url:
        options["url"] = url
    return banner_module.fetch_banners_html(**options)
