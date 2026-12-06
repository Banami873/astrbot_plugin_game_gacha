"""星铁的上游抓取：wiki 文本与名册文件。

公开：见 `__all__`。
不做什么：不解析模板、不写盘；失败抛 `RuntimeError`，由调用方决定是否沿用旧数据。
"""
from __future__ import annotations

import json
import urllib.parse

from ....core import net as net_module
from .sources import (
    USER_AGENT,
    WIKI_API,
    WIKI_SITE,
)


def fetch_text(url: str, timeout: int = 60, attempts: int = 3, candidates: list[str] | None = None) -> str:
    """取一段文本。

    B站 wiki 在请求太密时会回 429/567（「稍后再来」），隔几秒重试即可。wiki 的 api.php 还要求
    请求带 Referer：不带就一直回 567，换 UA 也一样，所以抓 biligame.com 的地址时补上 `WIKI_SITE`。
    名册源（jsDelivr / ghproxy / GitHub raw）不需要这个头，照旧只带 UA。

    Args:
        url: 要抓的地址（主源）。
        timeout: 单次请求超时秒数。
        attempts: 单个地址最多试几次。
        candidates: 依次回退的镜像地址列表；None 表示只用 `url` 一个源。

    Returns:
        响应正文。

    Raises:
        RuntimeError: 所有镜像都试满次数仍失败。

    每个镜像内部先按 `attempts` 重试（对付 429/567 这类临时限流），这个镜像彻底不行
    （连接被掐、超时、其它 HTTP 错误）才退到下一个镜像。名册走 jsDelivr 主源 + 加速
    代理 + GitHub raw 三级，任一可用即可。
    """
    sources = candidates if candidates else [url]
    last: Exception | None = None
    for source in sources:
        headers = {"User-Agent": USER_AGENT}
        if "biligame.com" in source:
            headers["Referer"] = WIKI_SITE
        try:
            return net_module.request_text(
                source,
                headers=headers,
                timeout=timeout,
                attempts=attempts,
                retry_status=(429, 567),
            )
        except net_module.FetchError as exc:
            last = exc
            continue
    raise RuntimeError(f"取不到 {url}：{last}")




def wiki_wikitext(page: str, timeout: int = 60) -> str:
    """取一个 wiki 页面的源码。

    走 MediaWiki 的 parse 接口，比抓 HTML 干净得多。

    Args:
        page: 页面名，如 `跃迁/角色活动跃迁`。
        timeout: 请求超时秒数。

    Returns:
        页面 wikitext。
    """
    query = urllib.parse.urlencode(
        {
            "action": "parse",
            "page": page,
            "prop": "wikitext",
            "format": "json",
            "formatversion": "2",
        }
    )
    raw = fetch_text(f"{WIKI_API}?{query}", timeout=timeout)
    try:
        return json.loads(raw)["parse"]["wikitext"]
    except (KeyError, TypeError, json.JSONDecodeError):
        raise ValueError(f"wiki 页面「{page}」返回的结构不认识：{raw[:200]}")
