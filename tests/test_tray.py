import threading

from mint_background_switcher import tray as tray_module
from mint_background_switcher.service import SwitchCancelled
from mint_background_switcher.tray import RotationRunner, TRAY_ICON_CANDIDATES, TrayApp, choose_tray_icon


class _Theme:
    def __init__(self, available):
        self.available = set(available)

    def has_icon(self, icon_name):
        return icon_name in self.available


class _Gtk:
    class IconTheme:
        @staticmethod
        def get_default():
            return _Theme({"image-x-generic-symbolic"})


class _NoThemeGtk:
    class IconTheme:
        @staticmethod
        def get_default():
            return None


def test_choose_tray_icon_prefers_symbolic_monochrome_icon():
    assert choose_tray_icon(_Gtk) == "image-x-generic-symbolic"


def test_choose_tray_icon_falls_back_to_eye_symbolic():
    assert choose_tray_icon(_NoThemeGtk) == TRAY_ICON_CANDIDATES[0]
    assert TRAY_ICON_CANDIDATES[0] == "view-preview-symbolic"


def test_rotation_runner_returns_immediately_and_coalesces_next_requests():
    first_started = threading.Event()
    release_first = threading.Event()
    second_finished = threading.Event()
    calls = []

    def operation(profile_name, *, clear_black, cancelled):
        calls.append((profile_name, clear_black, cancelled))
        if len(calls) == 1:
            first_started.set()
            assert release_first.wait(2)
        else:
            second_finished.set()

    runner = RotationRunner(lambda callback, *args: callback(*args), operation=operation)

    assert runner.request("P") is True
    assert first_started.wait(2)
    assert runner.request("P") is False
    assert len(calls) == 1
    release_first.set()
    assert second_finished.wait(2)
    runner.wait(timeout=2)

    assert len(calls) == 2
    assert runner.busy is False


def test_rotation_runner_cancels_without_reporting_expected_error():
    started = threading.Event()
    noticed_cancel = threading.Event()
    errors = []

    def operation(_profile_name, *, clear_black, cancelled):
        assert clear_black is True
        started.set()
        assert noticed_cancel.wait(2)
        if cancelled():
            raise SwitchCancelled("cancelled")

    runner = RotationRunner(
        lambda callback, *args: callback(*args),
        operation=operation,
        error_handler=errors.append,
    )
    runner.request()
    assert started.wait(2)
    runner.cancel()
    noticed_cancel.set()
    runner.wait(timeout=2)

    assert errors == []
    assert runner.busy is False


def test_rotation_runner_serializes_actions_before_later_rotation_requests():
    first_started = threading.Event()
    release_first = threading.Event()
    completed = threading.Event()
    calls = []

    def operation(profile_name, *, clear_black, cancelled):
        calls.append(("rotation", profile_name, clear_black))
        if len(calls) == 1:
            first_started.set()
            assert release_first.wait(2)
            assert cancelled()
        else:
            completed.set()

    runner = RotationRunner(lambda callback, *args: callback(*args), operation=operation)
    runner.request("first")
    assert first_started.wait(2)
    runner.cancel()
    runner.submit(lambda: calls.append(("pause",)))
    runner.request("after-pause")
    release_first.set()
    assert completed.wait(2)
    runner.wait(timeout=2)

    assert calls == [
        ("rotation", "first", True),
        ("pause",),
        ("rotation", "after-pause", True),
    ]


def test_open_settings_launches_independent_process(monkeypatch):
    calls = []

    class FakeProcess:
        def poll(self):
            return None

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return FakeProcess()

    class FakeGLib:
        @staticmethod
        def timeout_add_seconds(_seconds, _callback):
            return 1

    app = TrayApp.__new__(TrayApp)
    app.GLib = FakeGLib()
    app._settings_process = None
    monkeypatch.setattr(tray_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(tray_module, "source_wrapper_argv", lambda: ["/managed/mbs"])

    app._settings()

    assert calls == [
        (
            ["/managed/mbs", "settings"],
            {"close_fds": True, "start_new_session": True},
        )
    ]


def test_tray_clear_background_cancels_rotation_and_submits_action(monkeypatch):
    submitted = []
    cancelled = []
    clear_calls = []

    class FakeRunner:
        def cancel(self):
            cancelled.append(True)

        def submit(self, action):
            submitted.append(action)

    monkeypatch.setattr(tray_module, "clear_background", lambda: clear_calls.append("cleared"))
    app = TrayApp.__new__(TrayApp)
    app.rotation_runner = FakeRunner()  # type: ignore[assignment]

    app._clear_background()

    # Cancels any in-flight rotation, then queues the clear as a single action.
    assert cancelled == [True]
    assert len(submitted) == 1
    submitted[0]()
    assert clear_calls == ["cleared"]


def test_open_cached_pictures_launches_independent_process(monkeypatch):
    calls = []

    class FakeProcess:
        def poll(self):
            return None

    def fake_popen(argv, **kwargs):
        calls.append((argv, kwargs))
        return FakeProcess()

    class FakeGLib:
        @staticmethod
        def timeout_add_seconds(_seconds, _callback):
            return 1

    app = TrayApp.__new__(TrayApp)
    app.GLib = FakeGLib()
    app._cached_pictures_process = None
    monkeypatch.setattr(tray_module.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(tray_module, "source_wrapper_argv", lambda: ["/managed/mbs"])

    app._cached_pictures()

    assert calls == [
        (
            ["/managed/mbs", "cached-pictures"],
            {"close_fds": True, "start_new_session": True},
        )
    ]


def _spawn_mbs_background(tmp_path, command):
    import subprocess
    import sys
    from pathlib import Path

    root = Path(tmp_path) / "fakebin"
    root.mkdir(exist_ok=True)
    script = root / "mint-background-switcher"
    script.write_text("import time\ntime.sleep(300)\n", encoding="utf-8")
    return subprocess.Popen([sys.executable, str(script), command])


def test_restart_background_stops_running_background_and_clears_guard(monkeypatch, tmp_path):
    import json
    import os
    import time

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    from mint_background_switcher.paths import startup_guard_file
    from mint_background_switcher.tray import restart_background

    guard = startup_guard_file()
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text(
        json.dumps({"phase": "starting", "pid": os.getpid(), "boot_id": "x"}),
        encoding="utf-8",
    )
    proc = _spawn_mbs_background(tmp_path, "safe-start")
    try:
        signaled, hard = restart_background()
        assert proc.pid in signaled
        assert hard == []
        assert not guard.exists()
        deadline = time.monotonic() + 5
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert proc.poll() is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_restart_background_with_nothing_running_only_clears_guard(monkeypatch, tmp_path):
    import json
    import os

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    from mint_background_switcher.paths import startup_guard_file
    from mint_background_switcher.tray import restart_background

    guard = startup_guard_file()
    guard.parent.mkdir(parents=True, exist_ok=True)
    guard.write_text(json.dumps({"phase": "starting", "pid": os.getpid()}), encoding="utf-8")
    signaled, hard = restart_background()
    assert signaled == []
    assert hard == []
    assert not guard.exists()


def test_tray_main_restart_stops_processes_before_running(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    from mint_background_switcher import tray as tray_module
    from mint_background_switcher.tray import main

    seen = {}

    class _FakeTrayApp:
        def run(self):
            seen["ran"] = True

    monkeypatch.setattr(tray_module, "TrayApp", _FakeTrayApp)
    proc = _spawn_mbs_background(tmp_path, "tray")
    try:
        main(restart=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert seen.get("ran") is True
    assert f"Stopped MBS process(es) {proc.pid}" in capsys.readouterr().out


def test_tray_main_without_restart_does_not_scan_processes(monkeypatch, tmp_path, capsys):
    from mint_background_switcher import tray as tray_module
    from mint_background_switcher.tray import main

    seen = {}
    restart_calls = []

    class _FakeTrayApp:
        def run(self):
            seen["ran"] = True

    monkeypatch.setattr(tray_module, "TrayApp", _FakeTrayApp)
    monkeypatch.setattr(tray_module, "restart_background", lambda *a, **k: restart_calls.append(a))
    main(restart=False)
    assert seen.get("ran") is True
    assert restart_calls == []
    assert capsys.readouterr().out == ""


def test_cli_tray_subcommand_accepts_restart_flag():
    from mint_background_switcher import cli

    args = cli.build_parser().parse_args(["tray", "--restart"])
    assert args.command == "tray"
    assert args.restart is True
    args = cli.build_parser().parse_args(["tray"])
    assert args.restart is False
