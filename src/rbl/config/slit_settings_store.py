"""
slit_settings_store.py
Operator-editable Slits tab settings (Auto-Home pairing and re-home threshold), persisted.

WHY THIS EXISTS
---------------
The Stepper Motors (Slits) tab has two operator preferences that must survive an
application restart (ADR 0012 decisions 6 and 9): whether Auto-Home All runs in
non-opposing pairs (A+C, then B+D) or one axis at a time, and the estimated-drift
threshold in mm above which the readout turns amber. Keeping them here lets the
tab persist both without storing anything about limit or home switch direction or
polarity (which stay exclusively in rbl.config.hardware_config).

Same shape and warning behaviour as zwo_settings_store.py: a rejected key falls
back to that field's default with one SettingsLoadWarning, an absent key takes
its default silently, unknown keys are ignored, load and save never raise, and a
save is atomic (temporary file plus os.replace) so a crash never leaves half a
JSON file. Defaults come exclusively from rbl.config.hardware_config.

validate_settings is the only place the rules live, so the file and the tab
cannot disagree about what is allowed.
"""
import dataclasses
import json
import logging
import math
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rbl.config.hardware_config import (
    AUTO_HOME_PAIRED_DEFAULT,
    REHOME_THRESHOLD_MM_DEFAULT,
)
from rbl.config.paths import SLIT_SETTINGS_STORE

logger = logging.getLogger(__name__)

STORE_PATH = SLIT_SETTINGS_STORE
README_TEXT = (
    "RBL rewrites this file whenever a Slits tab setting changes. "
    "Edit it only while RBL is closed."
)

_REHOME_THRESHOLD_MM_MAX = 5.0


@dataclass(frozen=True)
class SlitSettings:
    """Frozen Slits tab settings: Auto-Home pairing and re-home drift threshold."""

    auto_home_paired: bool = AUTO_HOME_PAIRED_DEFAULT
    rehome_threshold_mm: float = REHOME_THRESHOLD_MM_DEFAULT

    @classmethod
    def defaults(cls) -> "SlitSettings":
        return cls()


@dataclass(frozen=True)
class SettingsLoadWarning:
    """One rejected setting: which key, what was found, why, and what replaced it."""

    key: str
    found: str
    reason: str
    fallback: object


def _check_paired(v: Any) -> str | None:
    return None if isinstance(v, bool) else "must be a boolean (true or false)"


def _check_threshold(v: Any) -> str | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return "not a finite number"
    if not 0 < v <= _REHOME_THRESHOLD_MM_MAX:
        return f"must be greater than 0 and at most {_REHOME_THRESHOLD_MM_MAX}"
    return None


_RULES: tuple[tuple[str, Callable[[Any], str | None]], ...] = (
    ("auto_home_paired", _check_paired),
    ("rehome_threshold_mm", _check_threshold),
)


def validate_settings(raw: dict) -> tuple[SlitSettings, list[SettingsLoadWarning]]:
    """Turn raw values into SlitSettings plus one warning per rejected key. Never raises."""
    if not isinstance(raw, dict):
        raw = {}
    defaults = SlitSettings.defaults()
    accepted: dict[str, Any] = {}
    warnings: list[SettingsLoadWarning] = []
    for key, rule in _RULES:
        fallback = getattr(defaults, key)
        if key not in raw:
            accepted[key] = fallback
            continue
        value = raw[key]
        reason = rule(value)
        if reason is None:
            if key == "rehome_threshold_mm":
                value = float(value)
            accepted[key] = value
            continue
        accepted[key] = fallback
        try:
            found = repr(value)
        except Exception:  # a hostile __repr__ must not break loading
            found = "<unprintable>"
        warnings.append(SettingsLoadWarning(key, found, reason, fallback))
    return SlitSettings(**accepted), warnings


def load_settings(path: Path | None = None) -> tuple[SlitSettings, list[SettingsLoadWarning]]:
    """Load and validate the store. Never raises.

    A missing file gives the defaults and no warning; an unreadable, non-JSON or
    non-object file gives the defaults and one warning with key "_file".
    """
    target = Path(path if path is not None else STORE_PATH)
    if not target.exists():
        return SlitSettings.defaults(), []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except Exception as err:
        return SlitSettings.defaults(), [SettingsLoadWarning(
            "_file", "<invalid>", f"Failed to read or parse JSON from {target}: {err}",
            "defaults")]
    if not isinstance(data, dict):
        return SlitSettings.defaults(), [SettingsLoadWarning(
            "_file", repr(data), f"Root of {target} is not a JSON object", "defaults")]
    return validate_settings(data)


def save_settings(settings: SlitSettings, path: Path | None = None) -> bool:
    """Atomically save ``settings``. Never raises; True on success."""
    target = Path(path if path is not None else STORE_PATH)
    data = dataclasses.asdict(settings)
    data["_README"] = README_TEXT
    tmp_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix="slit_settings_", suffix=".tmp")
        os.close(fd)
        tmp_path = Path(tmp_name)
        tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp_path, target)
        return True
    except Exception:
        logger.exception("Failed to save Slits tab settings to %s", target)
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception:
                pass
        return False
