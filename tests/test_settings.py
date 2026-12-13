"""配置面：一次读成 Settings。

默认值与边界不在用例里抄一遍——它们来自 `_conf_schema.json`。这里只断言两件事：

1. **读出来的和 schema 说的一致**：缺省时等于 schema 的 `default`，可选的取值范围等于
   它的 `min` / `max`。改一个默认值只改 schema，这份文件不动。
2. **写坏的值怎么收**：0 / 负数 / 非整数 / 不在 options 里的取值，各自回落还是夹取。

另一半是元测试，守「schema 与代码没脱节」：每个叶子键都要有字段读它，每个枚举常量都要
在 schema 的 options 里，配置值不许从 `Settings` 之外的地方读。
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def settings_mod(pkg):
    return pkg("core.settings")


@pytest.fixture(scope="module")
def spec(pkg):
    return pkg("core.config_spec")


class _Shell:
    def __init__(self, **config):
        self.config = config


def _nested(path: str, value):
    """把点号路径铺成配置字典，再包成假外壳。"""
    parts = path.split(".")
    node = value
    for part in reversed(parts[1:]):
        node = {part: node}
    return _Shell(**{parts[0]: node})


def _fields(settings_mod):
    """schema 键 → Settings 字段名。"""
    return {path: name for name, path in settings_mod.Settings.FIELD_PATHS.items()}


def test_defaults_follow_schema(settings_mod, spec):
    """缺省时每一项都等于 schema 的默认值。"""
    snapshot = settings_mod.Settings.of(_Shell())
    for name, path in settings_mod.Settings.FIELD_PATHS.items():
        assert getattr(snapshot, name) == spec.default_of(path), path


def test_missing_sections_fall_back(settings_mod):
    """两块 object 缺了、或被写坏成别的类型：整块当没配，各字段回落默认。"""
    for broken in ({}, {"history": True, "multi_pull": "开"}):
        snapshot = settings_mod.Settings.of(_Shell(**broken))
        assert snapshot.history_enabled is False
        assert snapshot.save == settings_mod.SAVE_SANDBOX
        assert snapshot.multi_enabled is False
        assert snapshot.scope_for("ark") == settings_mod.SCOPE_LIST


def test_flat_legacy_keys_are_ignored(settings_mod):
    """改版前的扁平键（`history_save` 这类）不再生效，也不会读串到别的项。"""
    snapshot = settings_mod.Settings.of(
        _Shell(history_save="isolated", multi_pull_max=3, history_enabled=True)
    )
    assert snapshot.save == settings_mod.SAVE_SANDBOX
    assert snapshot.history_enabled is False


def test_bad_enums_fall_back(settings_mod, spec):
    """下拉项的取值不在 options 里时回落默认。"""
    snapshot = settings_mod.Settings.of(
        _Shell(
            history={"save": "随便", "tickets": "随便", "scope_ark": "随便"},
            image_quality="瞎写",
        )
    )
    assert snapshot.save == spec.default_of("history.save")
    assert snapshot.tickets == spec.default_of("history.tickets")
    assert snapshot.scope_for("ark") == settings_mod.SCOPE_LIST
    assert snapshot.image_quality == spec.default_of("image_quality")


def test_int_knobs_follow_schema_bounds(settings_mod, spec):
    """每个带范围的整数项：边界值原样收，越界夹到边界，0 / 负数 / 坏值回落默认。"""
    for path, name in _fields(settings_mod).items():
        if spec.kind_of(path) != "int":
            continue
        bounds = spec.bounds_of(path)
        if bounds is None:
            continue
        low, high = bounds
        default = spec.default_of(path)

        def read(value, path=path, name=name):
            return getattr(settings_mod.Settings.of(_nested(path, value)), name)

        assert read(low) == low, path
        assert read(high) == high, path
        assert read(high + 1) == high, path
        assert read("abc") == default, path
        assert read(-1) == default, path
        if low > 0:
            # 下界是 1 时，0 与负数一样当「没填」：夹到 1 会让人以为 0 真的生效了。
            assert read(0) == default, path
        else:
            # 下界是 0 时 0 是合法值（契约提醒用它表示关闭）。
            assert read(0) == 0, path


def test_unbounded_int_knobs_are_plain_ints(settings_mod, spec):
    """没有声明范围的整数项（签到、新人礼）只做整数转换，不做夹取。"""
    for path, name in _fields(settings_mod).items():
        if spec.kind_of(path) != "int" or spec.bounds_of(path) is not None:
            continue
        assert getattr(settings_mod.Settings.of(_nested(path, -5)), name) == -5, path
        broken = settings_mod.Settings.of(_nested(path, "abc"))
        assert getattr(broken, name) == spec.default_of(path), path


def test_bool_words(settings_mod):
    """面板可能把布尔写成字符串：认 `1` / `true` / `yes` / `on` / `是` / `开`。"""
    for word in ("1", "true", "yes", "on", "是", "开", " TRUE "):
        assert settings_mod.Settings.of(_Shell(allow_network=word)).allow_network is True, word
    for word in ("0", "false", "no", "off", "关", ""):
        assert settings_mod.Settings.of(_Shell(allow_network=word)).allow_network is False, word


def test_string_knob_keeps_empty(settings_mod):
    """`check_times` 的空串是合法值：表示不自动检查，不被当成「没填」。"""
    assert settings_mod.Settings.of(_Shell(check_times="")).check_times == ""


def test_pool_list_accepts_list_and_string(settings_mod):
    listed = settings_mod.Settings.of(
        _Shell(history={"pools_ark": ["劫尽古今", " 将雪投火 "]})
    )
    assert listed.pools_for("ark") == ("劫尽古今", "将雪投火")

    texted = settings_mod.Settings.of(
        _Shell(
            history={"pools_ark": "劫尽古今, 将雪投火\n\n石白深蓝之夜@2026-09-04"}
        )
    )
    assert texted.pools_for("ark") == ("劫尽古今", "将雪投火", "石白深蓝之夜@2026-09-04")


def test_scope_is_per_game(settings_mod):
    """两类名单各归各的游戏：一个放开不该把另一个也放开。"""
    snapshot = settings_mod.Settings.of(
        _Shell(history={"scope_ark": "all", "scope_hsr": "list"})
    )
    assert snapshot.allows_all("ark") is True
    assert snapshot.allows_all("hsr") is False


def test_pools_are_per_game(settings_mod):
    """键里的游戏 id 决定归属；不认识的 id 也存在，只是没人读它。"""
    snapshot = settings_mod.Settings.of(
        _Shell(history={"pools_hsr": ["火光@2026-02-10"]})
    )
    assert snapshot.pools_for("hsr") == ("火光@2026-02-10",)
    assert snapshot.pools_for("ark") == ()
    assert snapshot.pools_for("没这个游戏") == ()


def test_sandbox_access_defaults_to_everyone(settings_mod, spec):
    """沙盒权限缺省是「所有人」，与本项加进来之前的行为一致；写坏也回落它。"""
    default = settings_mod.Settings.of(_Shell())
    assert default.sandbox_access == spec.default_of("sandbox_access")
    assert default.sandbox_admin_only is False

    broken = settings_mod.Settings.of(_Shell(sandbox_access="随便"))
    assert broken.sandbox_access == spec.default_of("sandbox_access")
    assert broken.sandbox_admin_only is False

    limited = settings_mod.Settings.of(_Shell(sandbox_access="admin"))
    assert limited.sandbox_admin_only is True


def test_shadow_tickets_only_for_isolated(settings_mod):
    isolated = settings_mod.Settings.of(
        _Shell(history={"save": "isolated", "tickets": "separate"})
    )
    assert isolated.saves_to_shadow and isolated.shadow_tickets

    shared = settings_mod.Settings.of(
        _Shell(history={"save": "shared", "tickets": "separate"})
    )
    assert not shared.saves_to_shadow and not shared.shadow_tickets


def test_missing_schema_key_raises(settings_mod, monkeypatch):
    """字段指向 schema 里不存在的键时直接报错，不回落某个内置值。"""
    monkeypatch.setitem(
        settings_mod.Settings.FIELD_PATHS, "enable_image", "没这个键"
    )
    with pytest.raises(KeyError) as caught:
        settings_mod.Settings.of(_Shell())
    assert "没这个键" in str(caught.value)


# ---- 元测试：schema 与代码不许脱节 ---------------------------------------


def test_every_schema_leaf_has_a_reader(settings_mod, spec):
    """schema 的每个叶子键都要有字段读它；多出来的只能按游戏展开的那四个。"""
    read = set(settings_mod.Settings.FIELD_PATHS.values())
    per_game = {
        key
        for key in spec.leaves()
        if key.startswith(("history.scope_", "history.pools_"))
    }
    orphans = set(spec.leaves()) - read - per_game
    assert not orphans, "这些配置项没有读者：" + "、".join(sorted(orphans))
    assert not (read - set(spec.leaves())), "这些字段在 schema 里找不到"
    assert len(per_game) == 4, "按游戏展开的键是每款游戏两项，注册了两款游戏"


def test_every_field_is_declared(settings_mod):
    """`FIELD_PATHS` 的键与 dataclass 的字段一一对应。"""
    import dataclasses

    declared = {item.name for item in dataclasses.fields(settings_mod.Settings)}
    mapped = set(settings_mod.Settings.FIELD_PATHS)
    assert mapped <= declared
    assert declared - mapped == {"scopes", "pools"}


def test_enum_constants_are_schema_options(settings_mod, spec):
    """代码里认的落库档位、抽数来源、范围，都必须是 schema 给出的取值。"""
    for constant in (
        settings_mod.SAVE_SANDBOX,
        settings_mod.SAVE_ISOLATED,
        settings_mod.SAVE_SHARED,
    ):
        assert constant in spec.options_of("history.save")
    for constant in (settings_mod.TICKETS_SHARED, settings_mod.TICKETS_SEPARATE):
        assert constant in spec.options_of("history.tickets")
    for constant in (settings_mod.SCOPE_LIST, settings_mod.SCOPE_ALL):
        assert constant in spec.options_of("history.scope_ark")
        assert constant in spec.options_of("history.scope_hsr")
    for constant in (
        settings_mod.SANDBOX_ACCESS_EVERYONE,
        settings_mod.SANDBOX_ACCESS_ADMIN,
    ):
        assert constant in spec.options_of("sandbox_access")
    assert settings_mod.SANDBOX_ACCESS_MODES == spec.options_of("sandbox_access")
    assert settings_mod.SAVE_MODES == spec.options_of("history.save")
    assert settings_mod.TICKET_MODES == spec.options_of("history.tickets")


# 允许直接读 `shell.config` 的两个模块：元数据层本身，与快照的读取入口。
_READERS = {"core/config_spec.py", "core/settings.py"}
_SHELL_FILES = ("main.py", "cli.py", "updater.py", "font_fill.py")


def _sources(plugin_dir: Path):
    """要扫的源码：外壳几个文件，加三个包里所有模块。"""
    for name in _SHELL_FILES:
        yield plugin_dir / name
    for folder in ("core", "app", "games"):
        for path in sorted((plugin_dir / folder).rglob("*.py")):
            if "__pycache__" not in str(path):
                yield path


def test_config_is_read_only_through_settings(plugin_dir: Path):
    """除元数据层与 `Settings` 自己，代码里不许直读外壳配置，也不许用旧的三个读取方法。"""
    offenders = []
    for path in _sources(plugin_dir):
        rel = path.relative_to(plugin_dir).as_posix()
        if rel in _READERS:
            continue
        text = path.read_text(encoding="utf-8")
        for needle in (
            "_cfg_bool(",
            "_cfg_int(",
            "_cfg_str(",
            ".config.get(",
            ".config[",
        ):
            if needle in text:
                offenders.append(f"{rel} 写了 {needle}")
    assert not offenders, "\n".join(offenders)
