"""
rest_bar.py
Stylesheet helper for the slit rest-pause progress bar on disabled buttons.

WHY THIS EXISTS
---------------
During the 2.0 s post-move rest pause (ADR 0013 decision 1), Beamline refuses
operator Move and Jog commands on that axis. Showing the pause with a light
grey bar filling left-to-right across the disabled Move and Jog buttons lets
the operator see why the button is disabled and when it will come back, without
needing Qt subclassing or custom painting on each button.
"""


def rest_bar_style(fraction: float) -> str:
    """Return a disabled-button stylesheet showing rest progress in [0, 1)."""
    f = min(max(fraction, 0.0), 0.998)
    return (
        "QPushButton:disabled { background: qlineargradient("
        "x1:0, y1:0, x2:1, y2:0, "
        f"stop:0 #d9d9d9, stop:{f:.3f} #d9d9d9, "
        f"stop:{f + 0.001:.3f} transparent, stop:1 transparent); }}"
    )
