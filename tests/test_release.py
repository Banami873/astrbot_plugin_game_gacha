"""发版前的三处对齐：版本号、README 的指令表、CHANGELOG 的节标题。

这三样都不影响运行，但**脱节之后没人会再对一遍**：版本号停在旧值、README 里少了已经
注册的指令、CHANGELOG 停在上一版——读者按它敲指令撞墙，而测试全部通过。

所以在这里把它们钉成可执行断言。另有一条守着「删掉的旧名不许再注册回来」。

旧版从未对外发布，README 里的旧名对照表已删；`RETIRED` 留在测试里当回归清单。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml


@pytest.fixture(scope="module")
def readme(plugin_dir: Path) -> str:
    return (plugin_dir / "README.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """取 markdown 里某个二级标题到下一个二级标题之间的正文。"""
    start = text.index(heading)
    rest = text[start + len(heading) :]
    end = rest.find("\n## ")
    return rest if end < 0 else rest[:end]


def test_version_matches_everywhere(pkg, plugin_dir: Path, readme: str):
    """`main.PLUGIN_VERSION` / `metadata.yaml` / README 三处同值。"""
    version = pkg("main").PLUGIN_VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version

    meta = (plugin_dir / "metadata.yaml").read_text(encoding="utf-8")
    found = re.search(r'^version:\s*"?v?([\d.]+)', meta, re.MULTILINE)
    assert found and found.group(1) == version

    assert f"version-v{version}" in readme, "README 首屏 version 徽章的版本号不一致"


def test_changelog_top_section_is_current_version(pkg, plugin_dir: Path):
    """CHANGELOG 首个版本节要与当前版本号同名，格式 `## [x.y.z] - YYYY-MM-DD`。"""
    text = (plugin_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    found = re.search(r"^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})$", text, re.MULTILINE)
    assert found, "CHANGELOG 里没有 `## [x.y.z] - YYYY-MM-DD` 形式的节标题"
    assert found.group(1) == pkg("main").PLUGIN_VERSION, "CHANGELOG 节标题的版本号与 PLUGIN_VERSION 不一致"


def test_readme_documents_every_command(readme: str, pkg):
    """13 条通用命令都要在 README 的指令表里。"""
    section = _section(readme, "## 指令")
    shown = set(re.findall(r"`/([\u4e00-\u9fff]+)", section))
    for name in pkg("help").command_names():
        assert name in shown, f"README 指令表里没有 /{name}"


# v0.5 删掉的 19 条旧指令名。注册表里一条都不许有。
RETIRED: tuple[str, ...] = (
    "方舟抽卡帮助", "星铁帮助", "方舟单抽", "星铁单抽", "方舟十连", "星铁十连",
    "方舟卡池查询", "星铁卡池", "方舟潜能仓库", "星铁仓库", "方舟契约兑换", "星铁兑换",
    "方舟抽数修改", "星铁抽数修改", "方舟自选", "星铁星缘相邀", "星铁常驻自选",
    "方舟抽卡签到", "星铁签到",
)


def test_retired_names_stay_retired(pkg):
    """19 条旧名都不许再注册回来。"""
    assert not (set(RETIRED) & set(pkg("help").command_names()))


# 插件市场认的分类 ID，见市场 JSON 规范第 4.1 节。
MARKET_CATEGORIES = {
    "utility", "ai_context", "entertainment", "game", "media",
    "productivity", "integration", "platform_adapter", "provider_adapter", "other",
}

# 出图要靠的第三方库。缺 Pillow 出不了图，缺 numpy 只是光效走慢路径。
RENDER_DEPENDENCIES = ("pillow", "numpy")


def test_metadata_is_market_ready(plugin_dir: Path):
    """`metadata.yaml` 要满足市场登记：必填四项在、版本是字符串、分类与版本范围合法。

    市场按 `author/name` 认插件身份、按 `version` 判更新，两者上架后都不能再改。
    版本号要写成字符串：这个文件里还有 `>=4.5` 这类值，统一加引号，省得以后再出一遍。
    """
    raw = (plugin_dir / "metadata.yaml").read_text(encoding="utf-8")
    meta = yaml.safe_load(raw)

    for key in ("name", "author", "version", "desc"):
        assert isinstance(meta.get(key), str) and meta[key].strip(), f"metadata 缺 {key}"
    assert meta["name"].startswith("astrbot_plugin_"), meta["name"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", meta["version"]), "版本号写语义化版本，不带 v 前缀"
    assert meta["repo"].startswith("https://github.com/"), "市场只认 GitHub 仓库地址"
    assert meta.get("category") in MARKET_CATEGORIES, meta.get("category")
    assert meta.get("astrbot_version"), "要声明 astrbot_version，低于它的版本装不上"
    assert isinstance(meta.get("tags"), list) and meta["tags"], "tags 用市场搜索，别留空"


def test_requirements_cover_the_render_dependencies(plugin_dir: Path):
    """出图依赖写进 `requirements.txt`，市场安装时 AstrBot 才会用 pip 装。"""
    path = plugin_dir / "requirements.txt"
    assert path.is_file(), "市场安装靠 requirements.txt 装依赖，缺了用户得自己装"
    names = {
        re.split(r"[<>=!~\[ ]", line, maxsplit=1)[0].strip().lower()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    missing = [name for name in RENDER_DEPENDENCIES if name not in names]
    assert not missing, f"requirements.txt 缺 {missing}"
