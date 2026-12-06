"""星铁数据抓取包：wiki 卡池、名册、站点素材映射与两个检查点。

公开：`checkpoint`（运行时协议的第七样）、`refresh_pools`（全量抓取即检查）、
`hsr_data_main` 与 `render_assets_main`（两个命令行入口）。
不做什么：不注册指令、不碰存档、不渲染；抓取、解析、映射、编排按职责放在同级子模块。
"""

from __future__ import annotations

from .checkpoint import checkpoint, refresh_pools
from .cli import hsr_data_main, render_assets_main

__all__ = ["checkpoint", "hsr_data_main", "refresh_pools", "render_assets_main"]
