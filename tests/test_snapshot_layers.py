"""快照的两层：包内基线 + 运行时覆盖层。

包内 `resources/ark/snapshot/` 是随包的冷启动基线，由 `tools/build_data.py` 与 refresh 的
CLI 重建、发版时提交；运行时刷新写 `<data>/assets/ark/snapshot/`，不进库。这里钉五件事：

1. 没装载（无 `data_dir`）时退回基线；
2. 覆盖层三份齐全且不旧于基线，才整层用覆盖层；
3. 覆盖层缺一份就整层退回——新骨架配旧名单比读到旧数据更难查；
4. 覆盖层旧于基线（发版换了基线）时退回基线；
5. 刷新写的是覆盖层，不是包内。
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

NAMES = ("gacha_table.json", "characters.json", "banners.json")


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
    seen: dict[str, tuple[Path, ...]] = {}

    def fake_checkpoint(
        data_dir, snapshot_path, char_path, banner_path, limits_path=None, *, reload_data, reload_discounts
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
    # 降价表这一轮没搬，所以不传路径、走 refresh 模块默认的包内那份（见 ENGINEERING_NOTES）
    assert seen["limits_passed"] is None
