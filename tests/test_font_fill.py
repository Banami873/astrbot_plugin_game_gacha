"""字体自动补齐（font_fill.py）的测试。

钉六件事：链展开（字符串 / 有序列表都认）、「运行时与包内都没有 + 有 url」才下载、
落盘是运行时目录而不是插件目录、包内已有的字体拷一次、文件头不是字体就丢弃、
空 url（用户自备）永远不下载。
"""

from __future__ import annotations

import json

import pytest

from data.plugins.astrbot_plugin_game_gacha import font_fill

# ttf 的最小合法文件头；后面补零够 `_MIN_BYTES` 就行。
_FONT_BYTES = b"\x00\x01\x00\x00" + b"\x00" * 2048


def _write_fonts(tmp_path, payload: dict, sources: dict | None = None) -> dict:
    if sources is not None:
        payload = {**payload, "sources": sources}
    path = tmp_path / "fonts.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


class TestCollectMissing:
    def test_chain_values_expand(self, tmp_path):
        _write_fonts(
            tmp_path,
            {
                "default": "a.ttf",
                "slots": {"name": ["b.ttf", "c.ttf"], "star": "d.ttf"},
            },
            {"a.ttf": "https://x/a", "b.ttf": "https://x/b"},
        )
        found = font_fill.collect_missing(tmp_path / "fonts.json")
        # c/d 没填地址 → 跳过；a/b 缺盘 → 收集
        assert sorted(found) == [("a.ttf", "https://x/a"), ("b.ttf", "https://x/b")]

    def test_existing_files_not_collected(self, tmp_path):
        _write_fonts(
            tmp_path,
            {"default": "a.ttf", "slots": {}},
            {"a.ttf": "https://x/a"},
        )
        (tmp_path / "a.ttf").write_bytes(b"font")
        assert font_fill.collect_missing(tmp_path / "fonts.json") == []

    def test_runtime_layer_counts_as_present(self, tmp_path):
        """运行时目录里有了就不再下载。"""
        data = tmp_path / "data"
        target = font_fill.layer(data)
        target.mkdir(parents=True)
        (target / "a.ttf").write_bytes(b"font")
        _write_fonts(tmp_path, {"default": "a.ttf", "slots": {}}, {"a.ttf": "https://x/a"})
        assert font_fill.collect_missing(tmp_path / "fonts.json", data) == []

    def test_empty_url_never_downloads(self, tmp_path):
        """版权红线：sources 值为空串（用户自备的商业字体）一律跳过。"""
        _write_fonts(
            tmp_path,
            {"default": "HYQiHei-65S.ttf", "slots": {}},
            {"HYQiHei-65S.ttf": ""},
        )
        assert font_fill.collect_missing(tmp_path / "fonts.json") == []

    def test_self_supplied_reports_missing_entries_without_url(self, tmp_path):
        _write_fonts(
            tmp_path,
            {"default": ["HYQiHei-65S.ttf", "free.ttf"], "slots": {}},
            {"HYQiHei-65S.ttf": "", "free.ttf": "https://x/free"},
        )
        assert font_fill.self_supplied(tmp_path / "fonts.json") == ["HYQiHei-65S.ttf"]

    def test_self_supplied_quiet_when_file_present(self, tmp_path):
        _write_fonts(
            tmp_path, {"default": "HYQiHei-65S.ttf", "slots": {}}, {"HYQiHei-65S.ttf": ""}
        )
        (tmp_path / "HYQiHei-65S.ttf").write_bytes(b"font")
        assert font_fill.self_supplied(tmp_path / "fonts.json") == []

    def test_shared_fonts_dir_counts_as_present(self, tmp_path):
        # fonts.json 在 resources/<游戏>/ui/，共享目录是 resources/fonts/
        shared_root = tmp_path / "resources"
        ui = shared_root / "hsr" / "ui"
        ui.mkdir(parents=True)
        (shared_root / "fonts").mkdir()
        (shared_root / "fonts" / "a.ttf").write_bytes(b"font")
        _write_fonts(ui, {"default": "a.ttf", "slots": {}}, {"a.ttf": "https://x/a"})
        assert font_fill.collect_missing(ui / "fonts.json") == []

    def test_broken_json_returns_empty(self, tmp_path):
        (tmp_path / "fonts.json").write_text("不是 json", encoding="utf-8")
        assert font_fill.collect_missing(tmp_path / "fonts.json") == []


class TestSeed:
    def test_copies_package_fonts_into_runtime_layer(self, tmp_path):
        _write_fonts(
            tmp_path,
            {"default": ["a.ttf", "HYQiHei-65S.ttf"], "slots": {}},
            {"a.ttf": "https://x/a"},
        )
        (tmp_path / "a.ttf").write_bytes(b"old")
        (tmp_path / "HYQiHei-65S.ttf").write_bytes(b"self")
        data = tmp_path / "data"

        assert font_fill.seed(tmp_path / "fonts.json", data) == 2
        layer = font_fill.layer(data)
        assert (layer / "a.ttf").read_bytes() == b"old"
        assert (layer / "HYQiHei-65S.ttf").read_bytes() == b"self"
        # 拷而不是搬：包内那份仍要留着当兜底
        assert (tmp_path / "a.ttf").exists()

    def test_skips_names_not_referenced(self, tmp_path):
        _write_fonts(tmp_path, {"default": "a.ttf", "slots": {}}, {"a.ttf": "https://x/a"})
        (tmp_path / "a.ttf").write_bytes(b"a")
        (tmp_path / "unused.ttf").write_bytes(b"u")
        font_fill.seed(tmp_path / "fonts.json", tmp_path / "data")
        layer = font_fill.layer(tmp_path / "data")
        assert (layer / "a.ttf").exists()
        assert not (layer / "unused.ttf").exists()

    def test_does_not_overwrite_runtime_copy(self, tmp_path):
        _write_fonts(tmp_path, {"default": "a.ttf", "slots": {}}, {"a.ttf": "https://x/a"})
        (tmp_path / "a.ttf").write_bytes(b"package")
        layer = font_fill.layer(tmp_path / "data")
        layer.mkdir(parents=True)
        (layer / "a.ttf").write_bytes(b"runtime")

        assert font_fill.seed(tmp_path / "fonts.json", tmp_path / "data") == 0
        assert (layer / "a.ttf").read_bytes() == b"runtime"

    def test_without_data_dir_does_nothing(self, tmp_path):
        _write_fonts(tmp_path, {"default": "a.ttf", "slots": {}}, {"a.ttf": "https://x/a"})
        (tmp_path / "a.ttf").write_bytes(b"a")
        assert font_fill.seed(tmp_path / "fonts.json", None) == 0


class TestHeaderCheck:
    @pytest.mark.parametrize(
        "head",
        [b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf", b"wOF2"],
    )
    def test_font_headers_accepted(self, head):
        assert font_fill.looks_like_font(head) is True

    @pytest.mark.parametrize("head", [b"<!DO", b"{\"er", b"\x89PNG", b""])
    def test_non_font_headers_rejected(self, head):
        assert font_fill.looks_like_font(head) is False


class TestDownload:
    def test_download_one_writes_font(self, tmp_path, monkeypatch):
        seen = {}

        def fake_download(dest, url, **kwargs):
            seen["url"] = url
            seen["headers"] = kwargs.get("headers")
            dest.write_bytes(_FONT_BYTES)
            return True

        monkeypatch.setattr(font_fill.core_assets, "download", fake_download)
        dest = tmp_path / "a.ttf"
        assert font_fill.download_one("a.ttf", "https://x/a", dest) is True
        assert dest.read_bytes() == _FONT_BYTES
        assert seen["url"] == "https://x/a"
        assert "User-Agent" in seen["headers"]

    def test_html_error_page_is_discarded(self, tmp_path, monkeypatch):
        """源站回 404 页面时不能当成字体留下：留着名字下次就不会再试。"""

        def fake_download(dest, url, **kwargs):
            dest.write_bytes(b"<!DOCTYPE html>" + b" " * 2048)
            return True

        monkeypatch.setattr(font_fill.core_assets, "download", fake_download)
        dest = tmp_path / "a.ttf"
        assert font_fill.download_one("a.ttf", "https://x/a", dest) is False
        assert not dest.exists()

    def test_network_failure_is_silent(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            font_fill.core_assets, "download", lambda *a, **k: False
        )
        dest = tmp_path / "a.ttf"
        assert font_fill.download_one("a.ttf", "https://x/a", dest) is False
        assert not dest.exists()


class TestFill:
    def test_fill_writes_into_runtime_layer(self, tmp_path, monkeypatch):
        _write_fonts(
            tmp_path,
            {"default": "a.ttf", "slots": {"name": "b.ttf"}},
            {"a.ttf": "https://x/a", "b.ttf": "https://x/b"},
        )
        written = []

        def fake_download(name, url, dest):
            written.append(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(_FONT_BYTES)
            return True

        monkeypatch.setattr(font_fill, "download_one", fake_download)
        data = tmp_path / "data"
        summary = asyncio_run(font_fill.fill(tmp_path / "fonts.json", data))
        assert "已补齐" in summary
        assert {path.parent for path in written} == {font_fill.layer(data)}

    def test_fill_reports_failures(self, tmp_path, monkeypatch):
        _write_fonts(tmp_path, {"default": "a.ttf", "slots": {}}, {"a.ttf": "https://x/a"})
        monkeypatch.setattr(font_fill, "download_one", lambda *a: False)
        summary = asyncio_run(font_fill.fill(tmp_path / "fonts.json", tmp_path / "data"))
        assert "补齐失败 a.ttf" in summary

    def test_no_missing_returns_empty_summary(self, tmp_path):
        _write_fonts(tmp_path, {"default": "a.ttf", "slots": {}}, {"a.ttf": "https://x/a"})
        (tmp_path / "a.ttf").write_bytes(b"font")
        assert asyncio_run(font_fill.fill(tmp_path / "fonts.json")) == ""


class TestSchedule:
    def _fake_rt(self, *, image=True, network=True, with_shell=True, data_dir=None):
        class Shell:
            def __init__(self, network):
                self.config = {"allow_network": network}

        class RT:
            image_enabled = image
            FONTS_JSON = "fonts.json"
            shell = Shell(network) if with_shell else None
            _font_task = None

        rt = RT()
        rt.data_dir = data_dir
        return rt

    def test_skipped_when_image_disabled(self):
        rt = self._fake_rt(image=False, data_dir="x")
        font_fill.schedule(rt)
        assert rt._font_task is None

    def test_skipped_without_shell(self):
        rt = self._fake_rt(with_shell=False, data_dir="x")
        font_fill.schedule(rt)
        assert rt._font_task is None

    def test_skipped_when_offline(self):
        rt = self._fake_rt(network=False, data_dir="x")
        font_fill.schedule(rt)
        assert rt._font_task is None

    def test_skipped_without_data_dir(self):
        """没有数据目录就没有地方落字体，不白白发请求。"""
        rt = self._fake_rt(data_dir=None)
        font_fill.schedule(rt)
        assert rt._font_task is None

    def test_creates_background_task(self):
        rt = self._fake_rt(data_dir="x")

        async def scenario():
            font_fill.schedule(rt)
            assert rt._font_task is not None
            rt._font_task.cancel()
            try:
                await rt._font_task
            except asyncio.CancelledError:
                pass

        import asyncio

        asyncio.run(scenario())


def asyncio_run(coro):
    import asyncio

    return asyncio.run(coro)
