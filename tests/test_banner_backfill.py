"""PRTS 年度子页回填与合并覆盖。

子页与主页最大的差别是**没有分节标题**：不把节名传给解析器，整页行都会被丢掉。
另一件必须写明的是「每日刷新只抓主页」时不能把回填的历史条目洗掉——这正是「合并而不是覆盖」。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

CST = timezone(timedelta(hours=8))
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=CST)

_PAGE = """
<table><tbody>
<tr><th>寻访页面</th><th>开启时间</th><th>6星</th><th>5星</th></tr>
<tr>
  <td><a title="测试池">测试池</a></td>
  <td>2024-01-01 12:00~<br />2024-01-15 03:59</td>
  <td><a title="干员甲"></a></td>
  <td><a title="干员乙"></a></td>
</tr>
</tbody></table>
"""


def _official_pools():
    return {
        "gachaPoolClient": [{
            "gachaPoolId": "P1",
            "gachaRuleType": "LIMITED",
            "gachaPoolName": "测试池",
            "openTime": int(datetime(2024, 1, 1, 12, 0, tzinfo=CST).timestamp()),
            "endTime": int(datetime(2024, 1, 15, 3, 59, tzinfo=CST).timestamp()),
        }]
    }


def _characters():
    return {"characters": [
        {"id": "char_a", "name": "干员甲", "rarity": 6},
        {"id": "char_b", "name": "干员乙", "rarity": 5},
    ]}


class TestSubPageParsing:
    def test_section_argument_supplies_missing_heading(self, banner_data_mod):
        rows = banner_data_mod.parse_banners(_PAGE, banner_data_mod.SECTION_NORMAL)
        assert len(rows) == 1
        assert rows[0].section == banner_data_mod.SECTION_NORMAL
        assert rows[0].clean_name == "测试池"
        assert rows[0].names6 == ("干员甲",)

    def test_without_section_the_row_is_dropped(self, banner_data_mod):
        assert banner_data_mod.parse_banners(_PAGE) == []

    def test_year_pages_cover_first_year_to_now(self, banner_data_mod):
        urls = banner_data_mod.year_pages(banner_data_mod.SECTION_NORMAL, 2019, NOW)
        assert urls[0].endswith("/2019")
        assert urls[-1].endswith("/2026")
        assert len(urls) == 8

    def test_classic_pages_start_2023_not_2020(self, build_data_mod):
        """中坚池 2023 才开：2020–2022 的年度页在 PRTS 上是 404，不该去抓。"""
        classic = [
            url for url, section, _ in build_data_mod.backfill.history_pages(NOW)
            if section == build_data_mod.sources.banner_module.SECTION_CLASSIC
        ]
        assert len(classic) == 4
        assert classic[0].endswith("/2023")
        assert classic[-1].endswith("/2026")
        assert all(f"/{year}" not in url for url in classic for year in (2020, 2021, 2022))

    def test_section_with_ampersand_is_quoted(self, banner_data_mod):
        url = banner_data_mod.section_url(banner_data_mod.SECTION_CLASSIC)
        assert "%26" in url and "&" not in url


class TestMerge:
    def test_new_overrides_same_id_and_keeps_old_rows(self, build_data_mod):
        old = {"banners": [
            {"pool_id": "OLD", "name": "老池", "open_time": 1},
            {"pool_id": "P1", "name": "旧名", "open_time": 2},
        ], "history_backfilled_at": "2026-11-01T00:00:00+08:00"}
        new = {"banners": [
            {"pool_id": "P1", "name": "新名", "open_time": 2},
        ]}
        merged = build_data_mod.snapshot.merge_banners(old, new)
        assert [b["pool_id"] for b in merged["banners"]] == ["OLD", "P1"]
        assert merged["banners"][1]["name"] == "新名"
        assert merged["history_backfilled_at"] == "2026-11-01T00:00:00+08:00"

    def test_needs_backfill_uses_snapshot_date(self, build_data_mod):
        pool = {"fetched_at": "2026-11-22T10:00:00+08:00"}
        assert build_data_mod.backfill.needs_backfill({}, pool)
        assert not build_data_mod.backfill.needs_backfill(
            {"history_backfilled_at": "2026-11-22T00:00:00+08:00"}, pool
        )
        assert build_data_mod.backfill.needs_backfill(
            {"history_backfilled_at": "2026-11-01T00:00:00+08:00"}, pool
        )


class TestBackfill:
    def test_skips_failed_year_and_keeps_existing_history(
        self, build_data_mod, tmp_path, monkeypatch
    ):
        build_data_mod.snapshot.write_snapshot(build_data_mod.parse.trim(_official_pools()), tmp_path / "gacha_table.json")
        build_data_mod.snapshot.write_snapshot(_characters(), tmp_path / "characters.json")
        banner_path = tmp_path / "banners.json"
        build_data_mod.snapshot.write_snapshot({"banners": [
            {"pool_id": "OLD", "name": "老池", "open_time": 1}
        ]}, banner_path)

        calls = []

        def fake_fetch(url=None, timeout=60, *, section="", min_banners=0):
            calls.append((url, section, min_banners))
            assert url, "年度子页必须带上自己的 URL，否则 16 次全抓主页"
            if section == "常驻标准寻访" and len(calls) == 3:
                raise RuntimeError("模拟 2021 年子页抓取失败")
            return _PAGE

        monkeypatch.setattr(build_data_mod.backfill, "fetch_prts_banners", fake_fetch)
        ok, report = build_data_mod.backfill.backfill_history(
            tmp_path / "gacha_table.json", tmp_path / "characters.json",
            banner_path, now=NOW,
        )
        assert ok
        assert any("跳过" in line for line in report), report
        payload = json.loads(banner_path.read_text(encoding="utf-8"))
        ids = [b["pool_id"] for b in payload["banners"]]
        assert set(ids) == {"OLD", "P1"}
        assert payload["history_backfilled_at"].startswith("2026-11-22")
        assert next(b for b in payload["banners"] if b["pool_id"] == "P1")["up6"] == ["char_a"]

    def test_all_pages_fail_writes_nothing(
        self, build_data_mod, tmp_path, monkeypatch
    ):
        build_data_mod.snapshot.write_snapshot(build_data_mod.parse.trim(_official_pools()), tmp_path / "gacha_table.json")
        build_data_mod.snapshot.write_snapshot(_characters(), tmp_path / "characters.json")
        banner_path = tmp_path / "banners.json"
        build_data_mod.snapshot.write_snapshot({"banners": []}, banner_path)
        monkeypatch.setattr(
            build_data_mod.backfill, "fetch_prts_banners",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("整站挂了")),
        )
        ok, report = build_data_mod.backfill.backfill_history(
            tmp_path / "gacha_table.json", tmp_path / "characters.json",
            banner_path, now=NOW,
        )
        assert not ok and "未改动" in "".join(report)
        assert json.loads(banner_path.read_text(encoding="utf-8"))["banners"] == []

    def test_cli_flag_calls_backfill(self, build_data_mod, tmp_path, monkeypatch, capsys):
        seen = []

        def fake(snapshot_path=None, char_path=None, banner_path=None, **kwargs):
            seen.append(snapshot_path)
            return True, ["回填完成：模拟"]

        monkeypatch.setattr(build_data_mod.cli, "backfill_history", fake)
        code = build_data_mod.main(
            ["--backfill-history"], snapshot_path=tmp_path / "gacha_table.json"
        )
        assert code == 0 and seen
        assert "回填完成：模拟" in capsys.readouterr().out
