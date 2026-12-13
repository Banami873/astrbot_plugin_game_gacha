"""帮助文案、配置 schema、自检脚本。

这三件的共同要求是「不许与代码脱节」，所以断言都对着**代码本身**写：帮助对着外壳清单
与各游戏的动作表、schema 对着 `docs/OPERATIONS.md` 的默认值、自检对着前面两者。

v0.4 起帮助是**合并**的：外壳渲染通用入口，再按注册顺序贴每款游戏自己那一节。所以这里
校验的是合并结果，而不是某一份游戏帮助。
"""

from __future__ import annotations

import json
import re
import sqlite3

import pytest

# 配置项（`docs/OPERATIONS.md` 第二节）：键 → (类型, 默认值)。默认值变了要同时改那份，不许只改一边。
# 两块 object 型的配置（一次多抽 / 历史卡池）单列在 EXPECTED_ITEMS 里，层级与面板一致。
EXPECTED_CONFIG = {
    "enable_image": ("bool", True),
    "image_quality": ("string", "medium"),
    "signin_reward": ("int", 10),
    "newbie_bonus": ("int", 30),
    "global_free": ("bool", False),
    "multi_pull": ("object", None),
    "history": ("object", None),
    "timeouts": ("object", None),
    "warehouse_page_size": ("int", 12),
    "preview_limit": ("int", 25),
    "category_limit": ("int", 50),
    "max_adjust": ("int", 100000),
    "check_times": ("string", "04:00,12:00"),
    "allow_network": ("bool", True),
}

EXPECTED_ITEMS = {
    "multi_pull": {
        "enabled": ("bool", False),
        "max": ("int", 10),
        "text": ("bool", True),
        "summary_limit": ("int", 8),
    },
    "timeouts": {
        "session_ttl": ("int", 300),
        "sandbox_ttl": ("int", 600),
        "render_budget": ("int", 15),
        "contract_warn_hours": ("int", 72),
    },
    "history": {
        "enabled": ("bool", False),
        "free": ("bool", False),
        "save": ("string", "sandbox"),
        "tickets": ("string", "separate"),
        "scope_ark": ("string", "list"),
        "pools_ark": ("list", []),
        "scope_hsr": ("string", "list"),
        "pools_hsr": ("list", []),
    },
}


def _walk(schema, path=""):
    """按面板层级走一遍 schema：产出 (点号路径, 配置项)。"""
    for key, entry in schema.items():
        dotted = f"{path}{key}"
        yield dotted, entry
        if entry.get("type") == "object":
            yield from _walk(entry.get("items") or {}, dotted + ".")

# 测试要对齐「哪个游戏的清单在哪个模块」，与 selfcheck 的约定一致。
GAME_HELP = {
    "ark": "games.ark.help",
    "hsr": "games.hsr.help",
}


@pytest.fixture(scope="session")
def schema(plugin_dir):
    return json.loads((plugin_dir / "_conf_schema.json").read_text("utf-8"))


@pytest.fixture(scope="session")
def shell_help(pkg):
    """外壳清单：与游戏无关的通用入口，也是 `main.py` 注册的全部指令。"""
    return pkg("help")


@pytest.fixture()
def shell(pkg):
    """只装帮助所需零件的假外壳：运行时不必真的装载数据，帮助是纯文案。"""
    table = pkg("games").build(None)

    class Shell:
        games = table
        defaults = None

        @staticmethod
        def _identity(event) -> tuple[str, str]:
            return "10001", "qq"

        def _game_labels(self) -> dict[str, str]:
            return {gid: game.prefix for gid, game in self.games.items()}

    return Shell()


class TestHelp:
    def test_every_verb_appears_in_help(self, shell, shell_help, pkg):
        text = pkg("cli").render_help(shell)
        for doc in shell_help.COMMANDS:
            assert doc.usage in text, f"{doc.name} 没进帮助"

    def test_help_mentions_no_unknown_command(self, shell, shell_help, pkg):
        """帮助里每个斜杠词都得是外壳清单里的一条，不许出现「写了没做」的。"""
        text = pkg("cli").render_help(shell)
        # 只看「行首或空白后的 /词」：正文里的「限定/联动」这类斜杠不是指令。
        mentioned = set(re.findall(r"(?:^|\s)/([\u4e00-\u9fff]+)", text))
        assert mentioned, "帮助里一条指令都没提到"
        assert mentioned <= set(shell_help.command_names())

    def test_help_has_one_section_per_game(self, shell, pkg):
        text = pkg("cli").render_help(shell)
        assert "■ 通用入口" in text
        for game in shell.games.values():
            assert f"◆ {game.display_name}" in text
            assert game.help_text().strip() in text

    def test_single_game_help_only_shows_that_game(self, shell, pkg):
        cli = pkg("cli")

        class Event:
            message_str = "抽卡帮助 星铁"

            def plain_result(self, text):
                return text

        text = "\n".join(_drain(cli.help_command(shell, Event())))
        assert "星穹铁道" in text and "明日方舟" not in text

    def test_help_has_no_pool_id(self, shell, pkg):
        """帮助文案里不出现任何池编号说法（用户只认池名，见 `docs/RULES.md` 第四节）。"""
        text = pkg("cli").render_help(shell)
        assert not re.search(r"[A-Z]{3,}_\d+", text)
        assert "池编号" not in text

    def test_docs_are_well_formed(self, shell_help):
        names = shell_help.command_names()
        assert len(names) == len(set(names)), "指令名重复"
        for doc in shell_help.COMMANDS:
            assert doc.usage.startswith("/" + doc.name), doc.usage
            assert doc.summary.strip(), f"{doc.name} 没有说明"

    def test_admin_command_is_marked(self, shell_help):
        admin = [doc.name for doc in shell_help.COMMANDS if doc.admin_only]
        assert admin == ["抽卡更新", "抽数修改"]


def _drain(gen):
    import asyncio

    async def collect() -> list[str]:
        return [chunk async for chunk in gen]

    return asyncio.run(collect())


class TestConfigSchema:
    def test_every_key_declared(self, schema):
        assert set(schema) == set(EXPECTED_CONFIG)
        for section, items in EXPECTED_ITEMS.items():
            assert set(schema[section]["items"]) == set(items), section

    def test_types_and_defaults_match_spec(self, schema):
        for key, (kind, default) in EXPECTED_CONFIG.items():
            entry = schema[key]
            assert entry["type"] == kind, key
            if kind != "object":
                assert entry["default"] == default, key
        for section, items in EXPECTED_ITEMS.items():
            declared = schema[section]["items"]
            for key, (kind, default) in items.items():
                assert declared[key]["type"] == kind, f"{section}.{key}"
                assert declared[key]["default"] == default, f"{section}.{key}"

    def test_quality_options(self, schema):
        assert set(schema["image_quality"]["options"]) == {"high", "medium", "low"}

    def test_dropdowns_are_english_values_with_chinese_labels(self, schema):
        """下拉菜单存的是英文取值，中文只出现在 labels 里，两者一一对应。"""
        seen = 0
        for path, entry in _walk(schema):
            options = entry.get("options")
            if not options:
                continue
            seen += 1
            assert all(re.fullmatch(r"[a-z_]+", str(item)) for item in options), path
            labels = entry.get("labels") or []
            assert len(labels) == len(options), path
            assert all(re.search(r"[\u4e00-\u9fff]", str(label)) for label in labels), path
        assert seen >= 4, "四个下拉菜单（画质 / 落库 / 抽数 / 范围）都该被这条检查到"

    def test_every_entry_is_explained(self, schema):
        """面板上点不到说明的配置项等于没写；两块 object 的小标题也要有说明。"""
        for path, entry in _walk(schema):
            assert entry.get("description"), path
            assert entry.get("hint"), path

    def test_conditions_point_at_a_sibling_key(self, schema):
        """嵌套 object 里的条件按同一层的键判（面板就是这么解析的），写错就永远不显示。"""
        for path, entry in _walk(schema):
            for key, expected in (entry.get("condition") or {}).items():
                parent = path.rsplit(".", 1)[0] if "." in path else ""
                siblings = schema if not parent else schema[parent]["items"]
                assert key in siblings, f"{path} 的条件指向了不存在的 {key}"
                options = siblings[key].get("options")
                if options:
                    assert expected in options, f"{path} 的条件取值不在 {key} 的 options 里"


class TestSelfcheck:
    def test_registered_commands_match_shell_list(self, selfcheck_mod, shell_help):
        """v0.5 起 `main.py` 只注册外壳清单那 13 条通用命令。"""
        declared = sorted(shell_help.command_names())
        assert len(declared) == 13
        assert selfcheck_mod.registered_commands() == declared
        for name in ("抽卡", "十连", "默认游戏", "抽卡帮助"):
            assert name in declared

    def test_no_registered_command_carries_a_game_name(self, selfcheck_mod):
        """外壳里不许再出现「星铁十连」这类把游戏写进名字的指令。"""
        for name in selfcheck_mod.registered_commands():
            assert not name.startswith(("星铁", "方舟")), name

    def test_every_game_supports_the_shared_actions(self, pkg):
        """`check_actions` 守的东西：少一样，某条通用指令就会打到空气上。"""
        for game_id, game in pkg("games").build(None).items():
            have = set(game.action_table())
            assert {"帮助", "签到", "单抽", "十连", "卡池查询", "历史卡池"} <= have, game_id
            assert game.prefix, game_id

    def test_game_help_lists_only_its_own_actions(self, pkg):
        """游戏那一节不再重复通用命令，列出的动作必须真的在动作表里。"""
        table = pkg("games").build(None)
        for game_id, dotted in GAME_HELP.items():
            listed = set(pkg(dotted).action_names())
            assert listed <= set(table[game_id].action_table()), game_id
            assert not listed & {"十连", "单抽", "卡池查询", "抽卡帮助", "抽卡签到"}

    def test_table_names_match_database(self, store_mod, tmp_path):
        db = tmp_path / "tables.db"
        store_mod.Store(db).ensure_schema()
        conn = sqlite3.connect(db)
        try:
            actual = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
        finally:
            conn.close()
        assert set(store_mod.table_names()) == actual
        assert "users" in actual

    def test_selfcheck_passes(self, selfcheck_mod, capsys):
        assert selfcheck_mod.main() == 0
        first = capsys.readouterr().out.splitlines()[0]
        assert re.fullmatch(r"commands=\d+ tables=\d+ snapshot=ok", first), first

    def test_reports_missing_table(self, selfcheck_mod, pkg, monkeypatch, capsys):
        store_pkg = pkg("games.ark.store")
        original = store_pkg.table_names
        monkeypatch.setattr(
            store_pkg, "table_names", lambda: (*original(), "ghost_table")
        )
        assert selfcheck_mod.main() == 1
        out = capsys.readouterr().out
        assert "ghost_table" in out and "FAIL" in out

    def test_reports_missing_action(self, selfcheck_mod, pkg, monkeypatch, capsys):
        """动作表缺一样，自检要指名道姓——这是 `/仓库 方舟` 能不能跑的前提。"""
        runtime_mod = pkg("games.ark.runtime")
        original = runtime_mod.ArkRuntime.action_table
        monkeypatch.setattr(
            runtime_mod.ArkRuntime,
            "action_table",
            lambda self: {
                name: handle
                for name, handle in original(self).items()
                if name != "仓库"
            },
        )
        assert selfcheck_mod.main() == 1
        out = capsys.readouterr().out
        assert "仓库" in out and "FAIL" in out

    def test_reports_a_retired_name_still_registered(
        self, selfcheck_mod, pkg, monkeypatch, capsys
    ):
        """旧名不得回到注册表（v0.5 已删兼容层）。"""
        help_mod = pkg("help")
        original = help_mod.command_names
        monkeypatch.setattr(
            help_mod, "command_names", lambda: (*original(), "星铁十连")
        )
        assert selfcheck_mod.main() == 1
        out = capsys.readouterr().out
        assert "星铁十连" in out and "FAIL" in out

    def test_reports_a_duplicate_game_word(self, selfcheck_mod, pkg, monkeypatch, capsys):
        """两个游戏用同一个游戏词：`find_game` 会静默偏向先注册的那个。"""
        import dataclasses

        games_pkg = pkg("games")
        original = games_pkg.specs

        def clashing():
            specs = list(original())
            specs[-1] = dataclasses.replace(specs[-1], prefix=specs[0].prefix)
            return tuple(specs)

        monkeypatch.setattr(games_pkg, "specs", clashing)
        assert selfcheck_mod.main() == 1
        out = capsys.readouterr().out
        assert "游戏词" in out and "重复" in out

    def test_reports_missing_snapshot(self, selfcheck_mod, monkeypatch, tmp_path, capsys):
        monkeypatch.setattr(selfcheck_mod, "SNAPSHOT_DIR", tmp_path)
        assert selfcheck_mod.main() == 1
        out = capsys.readouterr().out
        assert "snapshot=FAIL" in out
        assert "卡池快照无法解析" in out
