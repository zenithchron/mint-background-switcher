import json
import os
from pathlib import Path
from types import SimpleNamespace

from mint_background_switcher import startup
from mint_background_switcher.autostart import enable_autostart
from mint_background_switcher.monitor import Monitor
from mint_background_switcher.paths import startup_guard_file, startup_log_file
from mint_background_switcher.storage import locked_read_json


def _ready_environment(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(startup, "detect_desktop", lambda: "cinnamon")
    monkeypatch.setattr(startup, "_cinnamon_process_ready", lambda: (True, "cinnamon process running"))
    monkeypatch.setattr(startup.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(
        startup,
        "_run_quick_command",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="'spanned'\n", stderr=""),
    )
    monkeypatch.setattr(startup, "detect_monitors_strict", lambda: ([Monitor("DP-1", 3840, 2160, 0, 0)], None))


def test_safe_start_check_only_writes_ready_and_does_not_start_loop(monkeypatch, tmp_path: Path):
    _ready_environment(monkeypatch, tmp_path)
    loop_calls = []

    rc = startup.safe_start(
        check_only=True,
        delay_seconds=0,
        readiness_timeout_seconds=0,
        sleep=lambda _seconds: None,
        loop=lambda *args, **kwargs: loop_calls.append((args, kwargs)),
    )

    guard = locked_read_json(startup_guard_file())
    assert rc == 0
    assert guard["phase"] == "ready"
    assert "ready" in guard["detail"]
    assert loop_calls == []
    assert "safe-start starting" in startup_log_file().read_text(encoding="utf-8")


def test_safe_start_starts_deferred_loop_after_readiness(monkeypatch, tmp_path: Path):
    _ready_environment(monkeypatch, tmp_path)
    loop_calls = []

    rc = startup.safe_start(
        "P",
        dry_run=True,
        delay_seconds=0,
        readiness_timeout_seconds=0,
        sleep=lambda _seconds: None,
        loop=lambda *args, **kwargs: loop_calls.append((args, kwargs)),
    )

    assert rc == 0
    assert loop_calls == [
        (("P",), {"dry_run": True, "defer_first": True, "first_delay_min_seconds": 0.0, "skip_first": False})
    ]
    assert loop_calls[0][1]["defer_first"] is True
    assert loop_calls[0][1]["skip_first"] is False


def test_safe_start_defers_first_rotation_when_rotate_on_startup_is_off(monkeypatch, tmp_path: Path):
    _ready_environment(monkeypatch, tmp_path)
    from mint_background_switcher.config import Config, Profile, save_config

    save_config(
        Config(
            active_profile="P",
            profiles={"P": Profile(name="P", rotate_on_startup=False)},
        )
    )
    loop_calls = []

    rc = startup.safe_start(
        "P",
        delay_seconds=0,
        readiness_timeout_seconds=0,
        sleep=lambda _seconds: None,
        loop=lambda *args, **kwargs: loop_calls.append((args, kwargs)),
    )

    assert rc == 0
    assert loop_calls == [
        (("P",), {"dry_run": False, "defer_first": True, "first_delay_min_seconds": 0.0, "skip_first": True})
    ]
    assert "rotate at startup is off" in startup_log_file().read_text(encoding="utf-8")


def test_safe_start_previous_incomplete_disables_autostart(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setattr(startup, "_boot_id", lambda: "new-boot")
    path = enable_autostart(["/tmp/run", "safe-start"])
    guard_path = startup_guard_file()
    guard_path.parent.mkdir(parents=True, exist_ok=True)
    guard_path.write_text('{"phase":"starting","pid":999999,"boot_id":"old-boot"}\n', encoding="utf-8")

    rc = startup.safe_start(delay_seconds=0, readiness_timeout_seconds=0, sleep=lambda _seconds: None)

    assert rc == 1
    assert not path.exists()
    assert locked_read_json(guard_path)["phase"] == "disabled"


def test_safe_start_does_not_start_second_loop_when_one_is_already_running(monkeypatch, tmp_path: Path):
    """Re-running safe-start (e.g. clicking the menu entry) must never spawn a second rotation loop."""
    _ready_environment(monkeypatch, tmp_path)
    monkeypatch.setattr(startup, "_boot_id", lambda: "same-boot")
    guard_path = startup_guard_file()
    guard_path.parent.mkdir(parents=True, exist_ok=True)
    # A live loop from this boot: the test process's own pid is always alive.
    guard_path.write_text(
        json.dumps({"phase": "ready", "pid": os.getpid(), "boot_id": "same-boot"}),
        encoding="utf-8",
    )
    loop_calls = []

    rc = startup.safe_start(
        delay_seconds=0,
        readiness_timeout_seconds=0,
        sleep=lambda _seconds: None,
        loop=lambda *args, **kwargs: loop_calls.append((args, kwargs)),
    )

    assert rc == 0
    assert loop_calls == []
    assert "a background loop is already running" in startup_log_file().read_text(encoding="utf-8")


def test_loop_already_running_requires_same_boot_and_live_pid():
    live = {"phase": "ready", "boot_id": startup._boot_id(), "pid": os.getpid()}  # own pid is always alive
    assert startup._loop_already_running(live) is True
    assert startup._loop_already_running({**live, "boot_id": "other-boot"}) is False
    assert startup._loop_already_running({**live, "phase": "starting"}) is False
    assert startup._loop_already_running({**live, "pid": None}) is False


def test_safe_start_failed_readiness_exits_without_loop(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("DISPLAY", raising=False)
    loop_calls = []

    rc = startup.safe_start(
        delay_seconds=0,
        readiness_timeout_seconds=0,
        sleep=lambda _seconds: None,
        loop=lambda *args, **kwargs: loop_calls.append((args, kwargs)),
    )

    assert rc == 1
    assert loop_calls == []
    assert locked_read_json(startup_guard_file())["phase"] == "failed"


def test_startup_ready_rejects_unavailable_monitor_detection(monkeypatch, tmp_path: Path):
    _ready_environment(monkeypatch, tmp_path)
    monkeypatch.setattr(
        startup, "detect_monitors_strict", lambda: ([], "xrandr is not available: [Errno 2] No such file or directory: 'xrandr'")
    )

    ok, reason = startup.startup_ready()

    assert ok is False
    assert "monitor detection unavailable" in reason
    assert "xrandr is not available" in reason


def test_startup_ready_rejects_failed_xrandr(monkeypatch, tmp_path: Path):
    _ready_environment(monkeypatch, tmp_path)
    monkeypatch.setattr(
        startup, "detect_monitors_strict", lambda: ([], "xrandr failed with exit code 1: Cannot find any X server")
    )

    ok, reason = startup.startup_ready()

    assert ok is False
    assert "monitor detection unavailable" in reason
    assert "xrandr failed with exit code 1" in reason


def test_startup_ready_rejects_report_without_connected_monitors(monkeypatch, tmp_path: Path):
    _ready_environment(monkeypatch, tmp_path)
    monkeypatch.setattr(startup, "detect_monitors_strict", lambda: ([], "xrandr reported no connected monitors"))

    ok, reason = startup.startup_ready()

    assert ok is False
    assert "no connected monitors" in reason


def test_safe_start_check_only_fails_when_monitor_detection_unavailable(monkeypatch, tmp_path: Path):
    """Regression: a broken xrandr must not report ready via the virtual monitor fallback."""
    _ready_environment(monkeypatch, tmp_path)
    monkeypatch.setattr(startup, "detect_monitors_strict", lambda: ([], "xrandr is not available"))
    loop_calls = []

    rc = startup.safe_start(
        check_only=True,
        delay_seconds=0,
        readiness_timeout_seconds=0,
        sleep=lambda _seconds: None,
        loop=lambda *args, **kwargs: loop_calls.append((args, kwargs)),
    )

    guard = locked_read_json(startup_guard_file())
    assert rc == 1
    assert guard["phase"] == "failed"
    assert "monitor detection unavailable" in guard["detail"]
    assert loop_calls == []
    assert "ready: 1 monitor(s)" not in startup_log_file().read_text(encoding="utf-8")


def test_startup_ready_drives_real_strict_detection_with_broken_xrandr(monkeypatch, tmp_path: Path):
    """Seam test: the real strict detection (subprocess patched) flows through startup_ready."""
    _ready_environment(monkeypatch, tmp_path)
    from mint_background_switcher import monitor

    def raise_missing(*args, **kwargs):
        raise FileNotFoundError("xrandr")

    monkeypatch.setattr(startup, "detect_monitors_strict", monitor.detect_monitors_strict)
    monkeypatch.setattr(monitor.subprocess, "run", raise_missing)

    ok, reason = startup.startup_ready()

    assert ok is False
    assert "monitor detection unavailable" in reason
    assert "xrandr is not available" in reason


def test_safe_start_refuses_when_a_tray_is_already_running(monkeypatch, tmp_path):
    """A running tray (which writes no guard) must stop a second rotator from starting."""
    _ready_environment(monkeypatch, tmp_path)
    monkeypatch.setattr(startup, "find_background_pids", lambda *a, **k: [987654])
    loop_calls = []

    rc = startup.safe_start(
        delay_seconds=0,
        readiness_timeout_seconds=0,
        sleep=lambda _seconds: None,
        loop=lambda *args, **kwargs: loop_calls.append((args, kwargs)),
    )

    assert rc == 0
    assert loop_calls == []
    assert (
        "an MBS background process (tray or safe-start) is already running"
        in startup_log_file().read_text(encoding="utf-8")
    )


def test_clear_guard_removes_guard_file_and_tolerates_missing(monkeypatch, tmp_path):
    _ready_environment(monkeypatch, tmp_path)
    guard = startup_guard_file()
    assert not guard.exists()
    startup.clear_guard()  # must not raise when the file is absent
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text("{}", encoding="utf-8")
    startup.clear_guard()
    assert not guard.exists()
