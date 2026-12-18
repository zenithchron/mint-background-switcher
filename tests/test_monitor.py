import subprocess
from types import SimpleNamespace

import pytest

from mint_background_switcher import monitor
from mint_background_switcher.monitor import (
    Monitor,
    detect_monitors,
    detect_monitors_strict,
    normalized_position,
    parse_test_monitors,
    parse_xrandr,
    topology_fingerprint,
    virtual_canvas,
)

XRANDR_OK_OUTPUT = """
Screen 0: minimum 320 x 200, current 2560 x 1440, maximum 16384 x 16384
DP-1 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis)
   2560x1440     60.00*+
"""


def _run_ok(output: str = ""):
    return lambda *args, **kwargs: SimpleNamespace(stdout=output, stderr="")


def test_detect_monitors_strict_returns_monitors_on_success(monkeypatch):
    monkeypatch.delenv("MBS_TEST_MONITORS", raising=False)
    monkeypatch.setattr(monitor.subprocess, "run", _run_ok(XRANDR_OK_OUTPUT))

    monitors, reason = detect_monitors_strict()

    assert reason is None
    assert [(m.name, m.width, m.height) for m in monitors] == [("DP-1", 2560, 1440)]


def test_detect_monitors_strict_reports_missing_xrandr(monkeypatch):
    monkeypatch.delenv("MBS_TEST_MONITORS", raising=False)

    def raise_missing(*args, **kwargs):
        raise FileNotFoundError("xrandr")

    monkeypatch.setattr(monitor.subprocess, "run", raise_missing)

    monitors, reason = detect_monitors_strict()

    assert monitors == []
    assert reason is not None
    assert "xrandr is not available" in reason


def test_detect_monitors_strict_reports_failed_xrandr(monkeypatch):
    monkeypatch.delenv("MBS_TEST_MONITORS", raising=False)

    def raise_failed(*args, **kwargs):
        raise subprocess.CalledProcessError(1, ["xrandr", "--query"], stderr="Cannot find any X server\n")

    monkeypatch.setattr(monitor.subprocess, "run", raise_failed)

    monitors, reason = detect_monitors_strict()

    assert monitors == []
    assert reason is not None
    assert "xrandr failed with exit code 1" in reason
    assert "Cannot find any X server" in reason


def test_detect_monitors_strict_reports_no_connected_monitors(monkeypatch):
    monkeypatch.delenv("MBS_TEST_MONITORS", raising=False)
    monkeypatch.setattr(
        monitor.subprocess,
        "run",
        _run_ok(
            "Screen 0: minimum 320 x 200, current 0 x 0, maximum 16384 x 16384\n"
            "HDMI-1 disconnected (normal left inverted right x axis y axis)\n"
        ),
    )

    monitors, reason = detect_monitors_strict()

    assert monitors == []
    assert reason == "xrandr reported no connected monitors"


def test_detect_monitors_strict_uses_test_monitors_env(monkeypatch):
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")

    monitors, reason = detect_monitors_strict()

    assert reason is None
    assert [(m.name, m.width, m.height) for m in monitors] == [("A", 100, 80)]


def test_detect_monitors_still_falls_back_to_virtual_panel(monkeypatch):
    """Headless use (dry runs, CLI, Settings) keeps the virtual-panel fallback."""
    monkeypatch.delenv("MBS_TEST_MONITORS", raising=False)

    def raise_missing(*args, **kwargs):
        raise FileNotFoundError("xrandr")

    monkeypatch.setattr(monitor.subprocess, "run", raise_missing)

    assert [(m.name, m.width, m.height) for m in detect_monitors()] == [("Virtual-0", 1920, 1080)]


def test_invalid_test_monitors_spec_still_raises_in_both_functions(monkeypatch):
    monkeypatch.setenv("MBS_TEST_MONITORS", "garbage")

    with pytest.raises(ValueError):
        detect_monitors_strict()
    with pytest.raises(ValueError):
        detect_monitors()


def test_parse_xrandr_three_monitors():
    out = """
DP-1 connected primary 2560x1440+1920+0 (normal left inverted right x axis y axis) 600mm x 340mm
HDMI-1 connected 1920x1080+0+180 (normal left inverted right x axis y axis) 530mm x 300mm
DP-2 connected 1920x1080+4480+180 (normal left inverted right x axis y axis) 530mm x 300mm
HDMI-2 disconnected (normal left inverted right x axis y axis)
"""
    monitors = parse_xrandr(out)
    assert [m.name for m in monitors] == ["HDMI-1", "DP-1", "DP-2"]
    assert monitors[1].primary is True
    assert virtual_canvas(monitors) == (6400, 1440, 0, 0)


def test_parse_xrandr_cinnamon_150_percent_scale_uses_physical_pixels():
    out = """
Screen 0: minimum 320 x 200, current 7680 x 1440, maximum 16384 x 16384
DP-1 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis) 600mm x 340mm
   3840x2160     60.00*+
DP-2 connected 2560x1440+2560+0 (normal left inverted right x axis y axis) 600mm x 340mm
   3840x2160     60.00*+
DP-3 connected 2560x1440+5120+0 (normal left inverted right x axis y axis) 600mm x 340mm
   3840x2160     60.00*+
"""
    monitors = parse_xrandr(out)
    assert [(m.name, m.width, m.height, m.x, m.y, m.scale) for m in monitors] == [
        ("DP-1", 3840, 2160, 0, 0, 1.5),
        ("DP-2", 3840, 2160, 3840, 0, 1.5),
        ("DP-3", 3840, 2160, 7680, 0, 1.5),
    ]
    assert monitors[0].logical_geometry == (0, 0, 2560, 1440)
    assert virtual_canvas(monitors) == (11520, 2160, 0, 0)


def test_parse_xrandr_75_percent_scale_uses_physical_pixels():
    out = """
DP-1 connected 5120x2880+0+0 (normal left inverted right x axis y axis) 600mm x 340mm
   3840x2160     60.00*+
"""
    monitors = parse_xrandr(out)
    assert [(m.width, m.height, m.x, m.y, m.scale) for m in monitors] == [(3840, 2160, 0, 0, 0.75)]
    assert monitors[0].logical_geometry == (0, 0, 5120, 2880)


def test_parse_xrandr_mixed_scale_layout_keeps_panels_adjacent():
    out = """
DP-1 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis) 600mm x 340mm
   3840x2160     60.00*+
HDMI-1 connected 1920x1080+2560+360 (normal left inverted right x axis y axis) 530mm x 300mm
   1920x1080     60.00*+
"""
    monitors = parse_xrandr(out)
    assert [(m.name, m.width, m.height, m.x, m.y, m.scale) for m in monitors] == [
        ("DP-1", 3840, 2160, 0, 0, 1.5),
        ("HDMI-1", 1920, 1080, 3840, 360, 1.0),
    ]
    assert virtual_canvas(monitors) == (5760, 2160, 0, 0)


def test_parse_xrandr_grid_mixed_scale_uses_row_local_x_mapping():
    monitors = parse_test_monitors(
        "TopHi:100x100+0+0@200%,Bottom:100x100+0+100@100%,BottomRight:100x100+100+100@100%"
    )
    assert [(m.name, m.width, m.height, m.x, m.y, m.scale) for m in monitors] == [
        ("TopHi", 200, 200, 0, 0, 2.0),
        ("Bottom", 100, 100, 0, 200, 1.0),
        ("BottomRight", 100, 100, 100, 200, 1.0),
    ]
    assert virtual_canvas(monitors) == (200, 300, 0, 0)


def test_parse_xrandr_scaled_suffixed_mode_name():
    out = """
DP-1 connected primary 2560x1440+0+0 (normal left inverted right x axis y axis) 600mm x 340mm
   3840x2160_60.00     60.00*+
"""
    monitor = parse_xrandr(out)[0]
    assert (monitor.width, monitor.height, monitor.scale) == (3840, 2160, 1.5)


def test_test_monitor_scale_syntax():
    monitors = parse_test_monitors("A:2560x1440+0+0@150%,B:2560x1440+2560+0@1.5")
    assert [(m.name, m.width, m.height, m.x, m.scale) for m in monitors] == [
        ("A", 3840, 2160, 0, 1.5),
        ("B", 3840, 2160, 3840, 1.5),
    ]


def test_test_monitor_supports_mint_scale_options():
    for raw_scale, scale in [
        ("75%", 0.75),
        ("100%", 1.0),
        ("125%", 1.25),
        ("150%", 1.5),
        ("175%", 1.75),
        ("200%", 2.0),
    ]:
        monitor = parse_test_monitors(f"A:100x80+40+20@{raw_scale}")[0]
        assert (monitor.width, monitor.height, monitor.x, monitor.y, monitor.scale) == (
            round(100 * scale),
            round(80 * scale),
            round(40 * scale),
            round(20 * scale),
            scale,
        )


def test_negative_offsets_normalize():
    monitors = parse_test_monitors("Left:100x100+-100+0,Right:200x100+0+0")
    width, height, min_x, min_y = virtual_canvas(monitors)
    assert (width, height, min_x, min_y) == (300, 100, -100, 0)
    assert normalized_position(monitors[0], min_x, min_y) == (0, 0)
    assert normalized_position(monitors[1], min_x, min_y) == (100, 0)


def test_topology_fingerprint_is_order_invariant_and_layout_sensitive():
    a = Monitor(name="A", width=100, height=80, x=0, y=0)
    b = Monitor(name="B", width=120, height=80, x=100, y=0)
    base = topology_fingerprint([a, b])
    # xrandr enumeration order must not matter.
    assert base == topology_fingerprint([b, a])
    # Moving, removing, or adding a monitor all change the layout.
    moved_b = Monitor(name="B", width=120, height=80, x=400, y=0)
    assert topology_fingerprint([a, moved_b]) != base
    assert topology_fingerprint([a]) != base
    added_c = Monitor(name="C", width=90, height=70, x=220, y=0)
    assert topology_fingerprint([a, b, added_c]) != base
    # A scale (DPI) change at the same physical layout needs no redraw.
    assert topology_fingerprint(
        [
            Monitor(name="A", width=100, height=80, x=0, y=0, scale=1.5),
            Monitor(name="B", width=120, height=80, x=100, y=0, scale=1.5),
        ]
    ) == base
