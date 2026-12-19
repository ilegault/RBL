"""Regression guards for slit tools retired by ADR 0013 (decision 6)."""
import importlib.util
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication, QGroupBox, QPushButton

from rbl.config import hardware_config
from rbl.gui.motor_tab import MotorTab
from rbl.hardware import galil_workers
from rbl.state.beamline import Beamline


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_the_switch_map_modules_are_gone():
    assert importlib.util.find_spec("rbl.hardware.switch_map") is None
    assert importlib.util.find_spec("rbl.services.switch_map_writer") is None
    assert not hasattr(galil_workers, "SwitchMapRoutine")
    assert not hasattr(galil_workers, "SwitchMapWorker")
    assert not hasattr(galil_workers.AxisHomeRoutine, "back_out_of_home")
    assert [n for n in dir(hardware_config) if n.startswith("SWITCH_MAP_")] == []
    assert not hasattr(hardware_config, "HOME_START_BACKOFF_TRIES")
    assert not hasattr(hardware_config, "HOME_START_BACKOFF_COUNTS")


def test_stepper_motors_tab_has_no_switch_map(qapp):
    beamline = Beamline()
    beamline.galil = MagicMock(connected=True)
    tab = MotorTab(beamline)

    group_titles = [box.title() for box in tab.findChildren(QGroupBox)]
    assert all("switch map" not in title.lower() for title in group_titles)

    button_texts = [btn.text() for btn in tab.findChildren(QPushButton)]
    assert all("switch map" not in text.lower() for text in button_texts)

    assert not hasattr(tab, "_switch_worker")
    assert tab._any_homing_active() is False
