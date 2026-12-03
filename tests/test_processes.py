import os
import subprocess
import sys
import time
from pathlib import Path


def _spawn_background(tmp_path: Path, command: str, *, ignore_term: bool = False) -> subprocess.Popen:
    """Spawn a process whose command line matches an MBS background invocation."""
    root = tmp_path / "fakebin"
    root.mkdir(exist_ok=True)
    script = root / "mint-background-switcher"
    if ignore_term:
        # Write a readiness file only after the SIG_IGN handler is installed,
        # so tests never send TERM before it takes effect (startup race).
        script.write_text(
            "import signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "open(sys.argv[2] + '/hung.ready', 'w').close()\n"
            "while True:\n"
            "    time.sleep(0.1)\n",
            encoding="utf-8",
        )
        return subprocess.Popen([sys.executable, str(script), command, str(tmp_path)])
    script.write_text("import time\ntime.sleep(300)\n", encoding="utf-8")
    return subprocess.Popen([sys.executable, str(script), command])


def _wait_for(path: Path, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    return path.exists()


def _wait_gone(proc: subprocess.Popen, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    return proc.poll() is not None


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait()


def test_background_command_matching_is_strict():
    from mint_background_switcher import processes

    launcher = "/home/u/.local/bin/mint-background-switcher"
    assert processes.background_command_from_cmdline([launcher, "safe-start"]) == "safe-start"
    assert processes.background_command_from_cmdline([launcher, "tray"]) == "tray"
    assert processes.background_command_from_cmdline([launcher, "tray", "--restart"]) == "tray"
    assert processes.background_command_from_cmdline(["/venv/bin/python", launcher, "safe-start"]) == "safe-start"
    assert processes.background_command_from_cmdline(["python3", "-m", "mint_background_switcher", "tray"]) == "tray"
    # Non-rotation subcommands never match: settings must never be targeted.
    assert processes.background_command_from_cmdline([launcher, "settings"]) is None
    assert processes.background_command_from_cmdline([launcher, "next"]) is None
    assert processes.background_command_from_cmdline([launcher]) is None
    # Substrings in unrelated processes' command lines never match.
    assert processes.background_command_from_cmdline(["/bin/bash", "-c", "mint-background-switcher safe-start"]) is None
    assert processes.background_command_from_cmdline(["sleep", "60"]) is None
    assert processes.background_command_from_cmdline([]) is None


def test_find_background_pids_finds_live_background_processes(tmp_path: Path):
    from mint_background_switcher import processes

    tray_proc = _spawn_background(tmp_path, "tray")
    safe_proc = _spawn_background(tmp_path, "safe-start")
    settings_proc = _spawn_background(tmp_path, "settings")
    try:
        found = processes.find_background_pids()
        assert tray_proc.pid in found
        assert safe_proc.pid in found
        assert settings_proc.pid not in found
        assert os.getpid() not in found
    finally:
        for proc in (tray_proc, safe_proc, settings_proc):
            _stop(proc)


def test_find_background_pids_respects_exclude_pids(tmp_path: Path):
    from mint_background_switcher import processes

    proc = _spawn_background(tmp_path, "tray")
    try:
        assert proc.pid in processes.find_background_pids()
        assert processes.find_background_pids(exclude_pids=(proc.pid,)) == []
    finally:
        _stop(proc)


def test_find_background_pids_never_sees_other_users_processes(tmp_path: Path):
    pytest = __import__("pytest")
    if os.getuid() != 0:
        pytest.skip("needs root to chown a fake /proc entry")
    import shutil

    from mint_background_switcher import processes

    fake_root = tmp_path / "proc"
    pid = 424242
    entry = fake_root / str(pid)
    entry.mkdir(parents=True)
    (entry / "cmdline").write_bytes(b"mint-background-switcher\0safe-start\0")
    shutil.chown(entry, 12345, 12345)
    (entry / "cmdline").write_bytes(b"mint-background-switcher\0safe-start\0")
    assert processes.find_background_pids(proc_root=str(fake_root)) == []
    # Same fixture, owned by us: found.
    shutil.chown(entry, os.getuid(), os.getgid())
    assert processes.find_background_pids(proc_root=str(fake_root)) == [pid]


def test_terminate_background_pids_plain_term_suffices(tmp_path: Path):
    from mint_background_switcher import processes

    proc = _spawn_background(tmp_path, "safe-start")
    try:
        signaled, hard = processes.terminate_background_pids([proc.pid], timeout_seconds=5.0)
        assert signaled == [proc.pid]
        assert hard == []
        assert _wait_gone(proc)
    finally:
        _stop(proc)


def test_terminate_background_pids_escalates_to_sigkill_for_hung_process(tmp_path: Path):
    from mint_background_switcher import processes

    proc = _spawn_background(tmp_path, "tray", ignore_term=True)
    assert _wait_for(tmp_path / "hung.ready")
    try:
        signaled, hard = processes.terminate_background_pids([proc.pid], timeout_seconds=2.0)
        assert signaled == [proc.pid]
        assert hard == [proc.pid]
        assert _wait_gone(proc)
    finally:
        _stop(proc)


def test_terminate_background_pids_ignores_dead_pids(tmp_path: Path):
    from mint_background_switcher import processes

    proc = _spawn_background(tmp_path, "tray")
    _stop(proc)
    signaled, hard = processes.terminate_background_pids([proc.pid], timeout_seconds=0.1)
    assert signaled == []
    assert hard == []
