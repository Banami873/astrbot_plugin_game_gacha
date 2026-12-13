"""快照的两层：包内基线 + 运行时覆盖层。

包内 `resources/ark/snapshot/` 与 `resources/hsr/` 是随包的冷启动基线，由
`tools/build_data.py` / `tools/build_hsr_data.py` 与 refresh 的 CLI 重建、发版时提交；
运行时刷新写 `<data>/assets/<游戏>/snapshot/`，不进库。这里钉五件事：

1. 没装载（无 `data_dir`）时退回基线；
2. 覆盖层三份齐全且不旧于基线，才整层用覆盖层；
3. 覆盖层缺一份就整层退回——新骨架配旧名单比读到旧数据更难查；
4. 覆盖层旧于基线（发版换了基线）时退回基线；
5. 刷新写的是覆盖层，不是包内。

降价表 `limits.json` 单独一份，规则同上但不必整层判断：数据目录那份不旧于基线就用它，
装载与刷新都指这一层。

星铁另加一处：出图映射也分两层，`<data>/assets/hsr/ui/` 是运行时可写的那份，
随包 `resources/hsr/ui/` 只作基线，由 `seed_map_layer` 补过去。
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

NAMES = ("gacha_table.json", "characters.json", "banners.json")
HSR_NAMES = ("pools.json", "roster.json", "pool_rules.json")


@pytest.fixture()
def ark(pkg):
    """`(runtime 模块, 空运行时)`。构造不碰磁盘，塞个 `data_dir` 就能用。"""
    module = pkg("games.ark.runtime")
    return module, module.ArkRuntime()


def _fill(layer: tuple[Path, Path, Path], mtime: float) -> None:
    """往一层里写齐三份快照，并把落盘时间固定住。"""
    for path in layer:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"fetched_at": "2026-12-06T20:00:00+08:00"}))
        os.utime(path, (mtime, mtime))


def test_no_data_dir_reads_package_baseline(ark):
    module, runtime = ark
    layer = runtime._snapshot_layer()
    assert layer == (
        module.SNAPSHOT_PATH,
        module.CHAR_SNAPSHOT_PATH,
        module.BANNER_SNAPSHOT_PATH,
    )


def test_runtime_layer_wins_when_complete_and_newer(ark, tmp_path):
    _module, runtime = ark
    runtime.data_dir = tmp_path
    baseline_mtime = runtime._snapshot_layer()[0].stat().st_mtime
    _fill(runtime._runtime_layer(), baseline_mtime + 60)

    assert runtime._snapshot_layer() == runtime._runtime_layer()


def test_missing_one_file_falls_back_to_baseline(ark, tmp_path):
    module, runtime = ark
    runtime.data_dir = tmp_path
    baseline_mtime = module.SNAPSHOT_PATH.stat().st_mtime
    layer = runtime._runtime_layer()
    _fill(layer[:2], baseline_mtime + 60)  # 只写了骨架与干员，名单没写

    assert runtime._snapshot_layer()[0] == module.SNAPSHOT_PATH


def test_older_runtime_layer_falls_back_to_baseline(ark, tmp_path):
    module, runtime = ark
    runtime.data_dir = tmp_path
    baseline_mtime = module.SNAPSHOT_PATH.stat().st_mtime
    _fill(runtime._runtime_layer(), baseline_mtime - 600)

    assert runtime._snapshot_layer()[0] == module.SNAPSHOT_PATH


def test_refresh_writes_runtime_layer(ark, tmp_path, monkeypatch, pkg):
    module, runtime = ark
    runtime.data_dir = tmp_path
    seen: dict[str, object] = {}

    def fake_checkpoint(
        data_dir, snapshot_path, char_path, banner_path, *, limits_path, reload_data, reload_discounts
    ):
        seen["snapshots"] = (snapshot_path, char_path, banner_path)
        seen["limits_passed"] = limits_path
        return "ok"

    monkeypatch.setattr(
        pkg("games.ark.refresh"), "refresh_checkpoint", fake_checkpoint
    )
    assert asyncio.run(runtime.refresh()) == "ok"

    snapshots = seen["snapshots"]
    assert [path.name for path in snapshots] == list(NAMES)
    # `<data>/assets/ark/snapshot/`：assets 下才是长期素材层
    assert snapshots[0].parent.parent.parent.name == "assets"
    # 降价表与快照同层：写数据目录，包内那份只作基线
    assert seen["limits_passed"] == tmp_path / "assets" / "ark" / "limits.json"


# ---- 降价表：同样两层 --------------------------------------------------------


def _write_limits(path: Path, mtime: float, char_id: str = "char_113_cqbw") -> None:
    """写一份只有一条的降价表，并把文件时间固定住。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "generated_at": "2026-12-13",
                "entries": [
                    {
                        "char_id": char_id,
                        "name": "W",
                        "series": "庆典",
                        "debut": "2020-05-01",
                        "unlock": "2021-04-15",
                        "discount_from": "2024-05-01",
                        "estimated": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    os.utime(path, (mtime, mtime))


def test_limits_layer_prefers_runtime_when_not_older(ark, tmp_path):
    module, runtime = ark
    runtime.data_dir = tmp_path
    assert runtime._limits_layer() == module.LIMITS_PATH

    layer = runtime._runtime_limits_path()
    _write_limits(layer, module.LIMITS_PATH.stat().st_mtime + 60)
    assert runtime._limits_layer() == layer


def test_limits_layer_falls_back_when_older_or_missing(ark, tmp_path):
    module, runtime = ark
    runtime.data_dir = tmp_path
    layer = runtime._runtime_limits_path()
    _write_limits(layer, module.LIMITS_PATH.stat().st_mtime - 600)

    assert runtime._limits_layer() == module.LIMITS_PATH
    layer.unlink()
    assert runtime._limits_layer() == module.LIMITS_PATH


def test_load_discounts_reads_runtime_layer(ark, tmp_path):
    """装载读的是数据目录那份，不是包内基线。"""
    module, runtime = ark
    runtime.data_dir = tmp_path
    _write_limits(runtime._runtime_limits_path(), module.LIMITS_PATH.stat().st_mtime + 60)

    runtime._load_discounts()

    assert len(runtime.discounts) == 1
    assert runtime.discounts.entries[0].char_id == "char_113_cqbw"


# ---- 星铁：同样的两层 --------------------------------------------------------


@pytest.fixture()
def hsr(pkg):
    """`(runtime 模块, 空运行时)`。`resolved` 的基线是包内 `resources/hsr/`。"""
    module = pkg("games.hsr.runtime")
    return module, module.HsrRuntime()


def test_hsr_no_data_dir_reads_package_baseline(hsr):
    module, runtime = hsr
    assert runtime._snapshot_layer() == tuple(
        module.RESOURCE_DIR / name for name in HSR_NAMES
    )


def test_hsr_runtime_layer_wins_when_complete_and_newer(hsr, tmp_path):
    _module, runtime = hsr
    runtime.data_dir = tmp_path
    baseline_mtime = runtime._snapshot_layer()[0].stat().st_mtime
    _fill(runtime._runtime_layer(), baseline_mtime + 60)

    assert runtime._snapshot_layer() == runtime._runtime_layer()


def test_hsr_missing_one_file_falls_back_to_baseline(hsr, tmp_path):
    module, runtime = hsr
    runtime.data_dir = tmp_path
    baseline_mtime = module.RESOURCE_DIR.joinpath("pools.json").stat().st_mtime
    layer = runtime._runtime_layer()
    _fill(layer[:2], baseline_mtime + 60)  # 名册没写

    assert runtime._snapshot_layer()[0] == module.RESOURCE_DIR / "pools.json"


def test_hsr_older_runtime_layer_falls_back_to_baseline(hsr, tmp_path):
    module, runtime = hsr
    runtime.data_dir = tmp_path
    baseline_mtime = module.RESOURCE_DIR.joinpath("pools.json").stat().st_mtime
    _fill(runtime._runtime_layer(), baseline_mtime - 600)

    assert runtime._snapshot_layer()[0] == module.RESOURCE_DIR / "pools.json"


def test_hsr_checkpoint_reads_baseline_writes_runtime_layer(hsr, tmp_path, monkeypatch, pkg):
    """检查点的读是当前在用的那一层，写永远落在数据目录；映射与徽章各指对目录。"""
    _module, runtime = hsr
    runtime.data_dir = tmp_path
    checkpoint = pkg("games.hsr.refresh.checkpoint")
    seen: dict[str, object] = {}

    def fake_refresh(read_dir, *, reload_data, write_dir=None):
        seen["read"], seen["write"] = read_dir, write_dir
        return "卡池照旧"

    def fake_site(state_dir, ui_dir=None, *, icons_dir=None):
        seen["state"], seen["ui"], seen["icons"] = state_dir, ui_dir, icons_dir
        return "映射照旧"

    monkeypatch.setattr(checkpoint, "refresh_pools", fake_refresh)
    monkeypatch.setattr(checkpoint, "check_site", fake_site)

    summary = asyncio.run(checkpoint.checkpoint(runtime))
    assert "卡池照旧" in summary and "映射照旧" in summary

    # 还没覆盖层：读的是包内基线，写的是数据目录
    assert seen["read"] == runtime.resource_dir
    assert seen["write"] == tmp_path / "assets" / "hsr" / "snapshot"
    # 映射层与随包命途徽章不是同一个目录
    assert seen["ui"] == tmp_path / "assets" / "hsr" / "ui"
    assert seen["icons"] == runtime.resource_dir / "ui"
    # 体检前把随包映射补进了覆盖层，之后的读写都以覆盖层为准
    assert (seen["ui"] / "splash-map.json").is_file()


def test_seed_map_layer_copies_baseline_only_when_missing_or_newer(pkg, tmp_path):
    """随包映射补进覆盖层：缺了就拷，运行层那份更新就不动。"""
    assets = pkg("games.hsr.render.assets")
    baseline = tmp_path / "base"
    baseline.mkdir()
    for name in assets.MAP_FILES:
        (baseline / name).write_text(json.dumps({"v": name}), encoding="utf-8")
    layer = assets.map_layer(tmp_path / "data")

    assets.seed_map_layer(layer, baseline)
    assert sorted(p.name for p in layer.iterdir()) == sorted(assets.MAP_FILES)

    # 运行层那份比基线新：不覆盖
    newer = layer / "splash-map.json"
    newer.write_text(json.dumps({"v": "运行时"}), encoding="utf-8")
    os.utime(newer, (newer.stat().st_atime, baseline.joinpath("splash-map.json").stat().st_mtime + 60))
    assets.seed_map_layer(layer, baseline)
    assert json.loads(newer.read_text(encoding="utf-8")) == {"v": "运行时"}
