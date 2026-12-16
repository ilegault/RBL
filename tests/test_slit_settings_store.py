"""slit_settings_store: defaults, validation, round trip, and test isolation."""
import ast
import dataclasses
import json
from pathlib import Path

import pytest

import rbl.config.slit_settings_store as store
from rbl.config import hardware_config as hc
from rbl.config import paths
from rbl.config.slit_settings_store import (
    SettingsLoadWarning,
    SlitSettings,
    load_settings,
    save_settings,
    validate_settings,
)


def test_slit_settings_default_to_paired_and_a_tenth_of_a_mm(tmp_path):
    settings, warnings = load_settings(tmp_path / "s.json")
    assert settings == SlitSettings(auto_home_paired=True, rehome_threshold_mm=0.1)
    assert warnings == []
    assert settings == SlitSettings.defaults()
    assert hc.AUTO_HOME_PAIRED_DEFAULT is True
    assert hc.REHOME_THRESHOLD_MM_DEFAULT == 0.1
    assert paths.SLIT_SETTINGS_STORE == paths.CONFIG_DIR / "slit_settings.json"
    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.auto_home_paired = False  # type: ignore[misc]


def test_slit_settings_round_trip(tmp_path):
    path = tmp_path / "slit_settings.json"
    custom = SlitSettings(False, 0.25)
    assert save_settings(custom, path) is True
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["auto_home_paired"] is False
    assert on_disk["rehome_threshold_mm"] == 0.25
    assert "_README" in on_disk
    loaded, warnings = load_settings(path)
    assert loaded == custom
    assert warnings == []
    assert [p.name for p in tmp_path.iterdir()] == ["slit_settings.json"]


def test_a_bad_slit_setting_falls_back_with_one_warning(tmp_path):
    path = tmp_path / "slit_settings.json"
    path.write_text(
        json.dumps({"auto_home_paired": "yes", "rehome_threshold_mm": -1}),
        encoding="utf-8",
    )
    settings, warnings = load_settings(path)
    assert settings == SlitSettings.defaults()
    assert [w.key for w in warnings] == ["auto_home_paired", "rehome_threshold_mm"]

    path.write_text("[1, 2]", encoding="utf-8")
    settings, warnings = load_settings(path)
    assert settings == SlitSettings.defaults()
    assert [w.key for w in warnings] == ["_file"]

    path.write_text("{not valid json", encoding="utf-8")
    settings, warnings = load_settings(path)
    assert settings == SlitSettings.defaults()
    assert [w.key for w in warnings] == ["_file"]
    assert str(path) in warnings[0].reason


def test_slit_settings_store_never_touches_the_real_file(tmp_path):
    assert store.STORE_PATH.parent == tmp_path
    assert store.STORE_PATH != paths.SLIT_SETTINGS_STORE
    assert (Path.home() / ".config") not in store.STORE_PATH.parents
    assert save_settings(SlitSettings(False, 0.5)) is True
    loaded, warnings = load_settings()
    assert loaded == SlitSettings(False, 0.5)
    assert warnings == []


_BAD_VALUES = [
    ("auto_home_paired", "yes"),
    ("auto_home_paired", 1),
    ("auto_home_paired", 0),
    ("auto_home_paired", None),
    ("rehome_threshold_mm", 0),
    ("rehome_threshold_mm", 0.0),
    ("rehome_threshold_mm", -0.1),
    ("rehome_threshold_mm", 5.01),
    ("rehome_threshold_mm", float("nan")),
    ("rehome_threshold_mm", float("inf")),
    ("rehome_threshold_mm", float("-inf")),
    ("rehome_threshold_mm", True),
    ("rehome_threshold_mm", "0.1"),
    ("rehome_threshold_mm", None),
]


@pytest.mark.parametrize("key,value", _BAD_VALUES)
def test_invalid_key_falls_back_with_warning(key, value):
    settings, warnings = validate_settings({key: value})
    assert [w.key for w in warnings] == [key]
    assert warnings[0].reason and isinstance(warnings[0].found, str)
    assert getattr(settings, key) == getattr(SlitSettings.defaults(), key)
    assert warnings[0].fallback == getattr(SlitSettings.defaults(), key)


def test_validation_accepts_boundaries_ignores_unknowns_and_keeps_good_keys():
    settings, warnings = validate_settings(
        {"rehome_threshold_mm": 5, "unknown_future_key": 42}
    )
    assert warnings == []
    assert settings == SlitSettings(auto_home_paired=True, rehome_threshold_mm=5.0)
    assert isinstance(settings.rehome_threshold_mm, float)

    settings, warnings = validate_settings(
        {"auto_home_paired": False, "rehome_threshold_mm": 0.0}
    )
    assert [w.key for w in warnings] == ["rehome_threshold_mm"]
    assert settings.auto_home_paired is False
    assert settings.rehome_threshold_mm == hc.REHOME_THRESHOLD_MM_DEFAULT

    for empty_or_bad in ({}, None, [], "x"):
        s, w = validate_settings(empty_or_bad)  # type: ignore[arg-type]
        assert s == SlitSettings.defaults() and w == []


def test_save_to_unwritable_location_returns_false(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    assert save_settings(SlitSettings(), blocker / "sub" / "slit_settings.json") is False


def test_module_purity_and_defaults_from_hardware_config():
    text = Path(store.__file__).read_text(encoding="utf-8")
    assert "PySide6" not in text
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "SlitSettings":
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                    assert not isinstance(stmt.value, ast.Constant)
    assert [f.name for f in dataclasses.fields(SettingsLoadWarning)] == [
        "key", "found", "reason", "fallback"
    ]
