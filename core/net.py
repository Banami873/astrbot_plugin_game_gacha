"""发 HTTP 请求：镜像回退、重试、超时与 ETag 条件请求。

公开：见 `__all__`。
不做什么：不解析正文、不写文件、不认识任何素材或数据源的路径。
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request

__all__ = ["FetchError", "mirror_urls", "probe_etag", "request_bytes", "request_text"]


class FetchError(RuntimeError):
    """一次请求失败：所有镜像与重试都试完了。

    继承 `RuntimeError`，调用方原有的 `except RuntimeError` 不用改——降级路径（沿用旧快照、
    出图退回文字）都按这个类型判断。
    """


def mirror_urls(
    repo_path: str,
    raw_base: str,
    filename: str,
) -> tuple[str, list[str]]:
    """拼一个上游文件的多镜像地址。

    Args:
        repo_path: `owner/repo@branch/` 之后的目录路径，jsDelivr 用。
        raw_base: GitHub raw 的目录基址，raw 与 ghproxy 两条备源用。
        filename: 文件名。

    Returns:
        `(主源地址, 全部候选地址)`。主源固定为 jsDelivr——快照的 `source` 字段与 ETag
        快查都记它，换镜像、重跑都不改变记进快照的字符串。候选按 jsDelivr → ghproxy
        加速 → GitHub raw 排，下载时依次试。

    GitHub raw 对稍大的响应体会中途掐断连接，jsDelivr 与 ghproxy 是两条绕开它的路。
    """
    primary = f"https://cdn.jsdelivr.net/gh/{repo_path}{filename}"
    candidates = [
        primary,
        f"https://ghproxy.net/https://raw.githubusercontent.com/{raw_base}{filename}",
        f"{raw_base}{filename}",
    ]
    return primary, candidates


def request_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
    attempts: int = 1,
    retry_status: tuple[int, ...] = (),
) -> bytes:
    """取一个地址的原始字节。

    Args:
        url: 要抓的地址。
        headers: 请求头；调用方按上游要求给，这里不补默认值。
        timeout: 单次请求超时秒数。
        attempts: 同一个地址最多试几次。网络抖动按 0.5、1.0 秒退避；`retry_status`
            里的状态码按 2、4 秒退避。
        retry_status: 值得重试的 HTTP 状态码。默认空——404/403 这类错误重试没有意义，
            直接交给调用方换镜像。

    Returns:
        响应体。

    Raises:
        FetchError: 所有尝试都失败。

    `urlopen` 写成 `urllib.request.urlopen(...)` 而不是直接导入：用例靠替换模块里的
    这个属性伪造响应，写成直接导入就替换不掉。
    """
    last: Exception | None = None
    tries = max(1, attempts)
    for attempt in range(tries):
        request = urllib.request.Request(url, headers=dict(headers or {}))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in retry_status or attempt + 1 >= tries:
                raise FetchError(f"{url} 返回 HTTP {exc.code}：{exc}") from exc
            last = exc
            time.sleep(2 * (attempt + 1))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            if attempt + 1 < tries:
                time.sleep(0.5 * (attempt + 1))
    raise FetchError(f"{url} 请求失败：{last}") from last


def request_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
    attempts: int = 1,
    retry_status: tuple[int, ...] = (),
    encoding: str = "utf-8",
    errors: str = "replace",
) -> str:
    """取一个地址的文本。

    Args:
        url: 要抓的地址。
        headers: 请求头。
        timeout: 单次请求超时秒数。
        attempts: 同一个地址最多试几次。
        retry_status: 值得重试的 HTTP 状态码，见 `request_bytes`。
        encoding: 解码用的字符集。
        errors: 解码遇到非法字节时的处理方式；`strict` 表示让它在 `FetchError` 里失败。

    Returns:
        正文。

    Raises:
        FetchError: 请求失败，或按 `encoding` 解不出来。

    页面被拦截时上游常回一段别的字符集的错误页，`strict` 能让这种失败在读正文时就露出来，
    而不是等到解析阶段才报「条数不够」。
    """
    body = request_bytes(
        url,
        headers=headers,
        timeout=timeout,
        attempts=attempts,
        retry_status=retry_status,
    )
    try:
        return body.decode(encoding, errors=errors)
    except UnicodeDecodeError as exc:
        raise FetchError(f"{url} 不是合法的 {encoding}：{exc}") from exc


def probe_etag(
    url: str,
    etag: str | None,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
    candidates: list[str] | None = None,
) -> tuple[bool, str | None]:
    """带 `If-None-Match` 问一次上游有没有变。

    Args:
        url: 主源地址，也是 ETag 记账的那一个。
        etag: 上次拿到的 ETag；None 表示首次部署，不带条件头。
        headers: 请求头。
        timeout: 单次请求超时秒数。
        candidates: 依次回退的镜像地址；None 表示只用 `url` 一个源。

    Returns:
        `(上游没变, 新 ETag)`。上游回 304 时第一项为 True、第二项为 None——没有新 ETag
        可回，调用方据此知道 state 里的旧值继续有效。

    Raises:
        FetchError: 所有镜像都网络失败，或都回了 304 以外的 HTTP 错误。

    只读响应头，不读正文：条件请求的意义就是没变时省掉那十几 MB。
    镜像按顺序试：网络失败退下一个，回 404/403 这类 HTTP 错误也退下一个（不同镜像同步
    进度不一，主源缺文件时备源可能已有）。**304 不回退**——它说明这个镜像上有这份表
    且没变，直接算「没变」。
    """
    sources = candidates if candidates else [url]
    last: Exception | None = None
    for source in sources:
        request_headers = dict(headers or {})
        if etag:
            request_headers["If-None-Match"] = etag
        request = urllib.request.Request(source, headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return False, response.headers.get("ETag")
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                return True, None
            last = exc
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            continue
    raise FetchError(f"条件请求失败（试了 {len(sources)} 个镜像）：{last}") from last
