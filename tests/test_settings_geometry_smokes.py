"""Representative-resolution and multi-monitor seam smokes for the Settings window.

Roadmap increment 6, step 4 (docs/plans/settings-ui-redesign.md): the
Settings window must stay usable on representative desktops — 2560×1440,
1366×768, 1280×720, 1024×768 — and on a multi-monitor desktop it must open
entirely on the monitor the pointer is on, never across the seam between
monitors.

Each smoke opens the real ``SettingsApp`` on a dedicated single-screen
Xvfb server with exactly that screen size (or exactly that virtual
desktop), so the window placement, widget mapping, and minsize values are
live Tk/X values rather than mocked geometry.

The spawned Xvfb servers are intentionally killed only at session end: a
freed Tcl interpreter keeps its X connection long enough that killing the
server mid-suite severs a connection that later Tk activity still notices
("X connection ... broken"), which aborts the pytest process. After the
last test no more Tk calls follow, so session end is the only safe moment
to tear the servers down.
"""

import atexit
import gc
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from mint_background_switcher import settings_ui

_XVFB_SOCKET_DIR = Path("/tmp/.X11-unix")
_DISPLAY_CANDIDATES = range(150, 180)
# Dedicated Xvfb servers spawned by these tests. Killed at session end only
# (see _kill_spawned_xvfb_servers and the module docstring).
_XVFB_PROCS: list[subprocess.Popen] = []


def _kill_all_spawned_xvfb() -> None:
    for proc in _XVFB_PROCS:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass


atexit.register(_kill_all_spawned_xvfb)


@pytest.fixture(scope="session", autouse=True)
def _kill_spawned_xvfb_servers():
    yield
    _kill_all_spawned_xvfb()
    _XVFB_PROCS.clear()


def _spawn_xvfb(width: int, height: int) -> str:
    """Start a dedicated single-screen Xvfb and return its display string.

    The server is registered for session-end cleanup and is NOT stopped here:
    killing it while a freed Tcl interpreter still holds the X connection
    would poison later Tk activity in the suite.
    """

    for display in _DISPLAY_CANDIDATES:
        if (_XVFB_SOCKET_DIR / f"X{display}").exists():
            continue
        proc = subprocess.Popen(
            ["Xvfb", f":{display}", "-screen", "0", f"{width}x{height}x24", "-ac"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _XVFB_PROCS.append(proc)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if (_XVFB_SOCKET_DIR / f"X{display}").exists():
                # Let the server finish accepting connections.
                time.sleep(0.2)
                return f":{display}"
            if proc.poll() is not None:
                break
            time.sleep(0.05)
    pytest.fail("could not start a dedicated Xvfb server (tried displays 150-179)")


def _open_settings_app(
    monkeypatch,
    tmp_path,
    *,
    single_screen: bool,
    pointer: tuple[int, int] | None = None,
):
    """Open a live SettingsApp on the current DISPLAY with test isolation."""

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    if single_screen:
        monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    if pointer is not None:
        monkeypatch.setattr(
            settings_ui.SettingsApp,
            "winfo_pointerx",
            lambda self, px=pointer[0]: px,
        )
        monkeypatch.setattr(
            settings_ui.SettingsApp,
            "winfo_pointery",
            lambda self, py=pointer[1]: py,
        )
    app = settings_ui.SettingsApp()
    app.update()
    app.update()
    return app


def _usable_area(area_width: int, area_height: int) -> tuple[int, int]:
    """Mirror of the usable-area math in _settings_window_geometry."""

    usable_width = max(
        320,
        area_width - min(settings_ui.SETTINGS_WINDOW_SCREEN_MARGIN_X, max(0, area_width - 320)),
    )
    usable_height = max(
        320,
        area_height - min(settings_ui.SETTINGS_WINDOW_SCREEN_MARGIN_Y, max(0, area_height - 320)),
    )
    return usable_width, usable_height


def _assert_window_fits_and_is_centered(app, origin_x: int, origin_y: int, area_width: int, area_height: int) -> None:
    """Placement contract: on-screen, within the usable area, centered."""

    width = app.winfo_width()
    height = app.winfo_height()
    x = app.winfo_rootx()
    y = app.winfo_rooty()
    usable_width, usable_height = _usable_area(area_width, area_height)

    # The window never leaves the screen (or monitor) it opens on.
    assert x >= origin_x
    assert y >= origin_y
    assert x + width <= origin_x + area_width
    assert y + height <= origin_y + area_height
    # ...and never exceeds the screen's usable area.
    assert width <= usable_width
    assert height <= usable_height
    # The initial window is at least the target size, clamped to the usable
    # area (a larger content request may grow it, never shrink it).
    assert width >= min(settings_ui.SETTINGS_WINDOW_TARGET_WIDTH, usable_width)
    assert height >= min(settings_ui.SETTINGS_WINDOW_TARGET_HEIGHT, usable_height)
    # Placement: centered horizontally, one third down from the top.
    assert x == origin_x + (area_width - width) // 2
    assert y == origin_y + (area_height - height) // 3
    # Floor: the pinned minimum, or the usable area on smaller screens.
    assert app.minsize() == (
        min(settings_ui.SETTINGS_WINDOW_MIN_WIDTH, usable_width),
        min(settings_ui.SETTINGS_WINDOW_MIN_HEIGHT, usable_height),
    )


def _assert_chrome_visible_inside(app) -> None:
    """Persistent chrome stays mapped and fully inside the window.

    The page content (the weighted page area) is the part that clips when
    the screen is smaller than the content wants — the profile strip, both
    tab rows, the status line, and the footer must never be the casualties.
    """

    left = app.winfo_rootx()
    top = app.winfo_rooty()
    right = left + app.winfo_width()
    bottom = top + app.winfo_height()
    top_row, bottom_row = app.notebook.rows
    for widget in (
        app.profile_combo,
        app.profile_new_button,
        top_row,
        bottom_row,
        app.status_label,
        app.apply_button,
    ):
        widget_left = widget.winfo_rootx()
        widget_top = widget.winfo_rooty()
        assert widget.winfo_ismapped(), widget
        assert widget_left >= left, widget
        assert widget_top >= top, widget
        assert widget_left + widget.winfo_width() <= right, widget
        assert widget_top + widget.winfo_height() <= bottom, widget


def test_settings_window_geometry_representative_resolutions():
    """Unit contract: the initial window at each representative resolution."""

    cases = (
        (2560, 1440, (1120, 760), (720, 226), (980, 680)),
        (1366, 768, (1120, 668), (123, 33), (980, 668)),
        (1280, 720, (1120, 620), (80, 33), (980, 620)),
        (1024, 768, (944, 668), (40, 33), (944, 668)),
    )
    for screen_w, screen_h, (w, h), (x, y), (min_w, min_h) in cases:
        width, height, rx, ry, min_width, min_height = settings_ui._settings_window_geometry(screen_w, screen_h)
        assert (width, height, rx, ry, min_width, min_height) == (w, h, x, y, min_w, min_h), (screen_w, screen_h)


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="requires the Xvfb binary")
@pytest.mark.parametrize(
    ("screen_width", "screen_height"),
    ((2560, 1440), (1366, 768), (1280, 720), (1024, 768)),
)
def test_settings_window_opens_usably_on_representative_resolutions(
    monkeypatch, tmp_path, screen_width, screen_height
):
    display = _spawn_xvfb(screen_width, screen_height)
    monkeypatch.setenv("DISPLAY", display)
    app = _open_settings_app(monkeypatch, tmp_path, single_screen=True)
    try:
        _assert_window_fits_and_is_centered(app, 0, 0, screen_width, screen_height)
        _assert_chrome_visible_inside(app)
    finally:
        app.destroy()
        del app
        gc.collect()


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="requires the Xvfb binary")
def test_settings_window_opens_wholly_on_pointer_monitor_across_seam(monkeypatch, tmp_path):
    """The window never opens across the seam between two side-by-side monitors.

    Two 1920×1080 monitors tile a 3840×1080 virtual desktop (primary at the
    left, secondary at the right). The pointer is simulated on the primary,
    exactly on the seam boundary, and inside the secondary; in every case the
    window must open entirely within the pointer's monitor.
    """

    primary = (0, 0, 1920, 1080)
    secondary = (1920, 0, 1920, 1080)
    monitors = "HDMI-1:1920x1080+0+0,DP-1:1920x1080+1920+0"
    display = _spawn_xvfb(3840, 1080)
    monkeypatch.setenv("DISPLAY", display)
    monkeypatch.setenv("MBS_TEST_MONITORS", monitors)
    for pointer, expected in (
        ((960, 540), primary),
        ((1920, 540), secondary),
        ((2880, 540), secondary),
    ):
        app = _open_settings_app(monkeypatch, tmp_path, single_screen=False, pointer=pointer)
        try:
            origin_x, origin_y, area_width, area_height = expected
            _assert_window_fits_and_is_centered(app, origin_x, origin_y, area_width, area_height)
            _assert_chrome_visible_inside(app)
        finally:
            app.destroy()
            del app
            gc.collect()
