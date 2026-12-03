"""Discovery and termination of MBS background processes.

The application-menu entry is a self-healing "start or restart": it stops any
running background process (the safe-start rotation loop or an existing tray,
including hung processes that no longer respond) before launching a fresh
tray.  These helpers implement the process scan and the TERM-then-KILL
termination.  The safe-start guard also uses the scan so a manual
``safe-start`` cannot start a second rotator while the tray (or another
loop) already owns rotation.

Matching is deliberately the same strict rule the updater uses: the command
line must name the MBS launcher (or ``python -m mint_background_switcher``)
and the subcommand must be one of ``BACKGROUND_COMMANDS``.  Arbitrary
substrings in other processes' command lines never match.
"""

from __future__ import annotations

import os
import signal
import time
from collections.abc import Callable

#: Subcommands that own MBS rotation in the background.
BACKGROUND_COMMANDS = ("safe-start", "tray")

_LAUNCHER_NAMES = (
    "mint-background-switcher",
    "mint_background_switcher",
)


def background_command_from_cmdline(argv: list[str]) -> str | None:
    """Return the MBS background subcommand in ``argv``, or ``None``.

    Recognizes ``mint-background-switcher <command>``,
    ``python <...>/mint-background-switcher <command>`` and
    ``python -m mint_background_switcher[.cli] <command>``.  Only the
    rotation-owning subcommands (safe-start, tray) qualify; ``settings`` and
    friends never match, so this scan cannot ever target the settings window.
    """
    if not argv:
        return None
    executable = os.path.basename(argv[0])
    mode_index: int | None = None
    if executable in _LAUNCHER_NAMES:
        mode_index = 1
    elif executable.startswith("python"):
        if len(argv) >= 2 and os.path.basename(argv[1]) in _LAUNCHER_NAMES:
            mode_index = 2
        elif len(argv) >= 3 and argv[1] == "-m" and argv[2] in {
            "mint_background_switcher",
            "mint_background_switcher.cli",
        }:
            mode_index = 3
    if mode_index is None or len(argv) <= mode_index:
        return None
    command = argv[mode_index]
    return command if command in BACKGROUND_COMMANDS else None


def find_background_pids(
    *,
    proc_root: str = "/proc",
    exclude_pids: tuple[int, ...] = (),
) -> list[int]:
    """Pids of this user's live MBS background processes (safe-start or tray).

    The caller's own process and its parent are always excluded, so a new
    invocation can scan for the processes it should stop without matching
    itself.  Processes owned by other users are never listed, even when the
    caller runs as root.
    """
    uid = os.getuid()
    excluded = {os.getpid(), os.getppid(), *exclude_pids}
    found: list[int] = []
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid in excluded:
            continue
        try:
            if os.stat(os.path.join(proc_root, entry)).st_uid != uid:
                continue
            with open(os.path.join(proc_root, entry, "cmdline"), "rb") as handle:
                raw = handle.read()
        except OSError:
            continue
        argv = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        if background_command_from_cmdline(argv) is not None:
            found.append(pid)
    return sorted(found)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie (exited but not yet reaped) cannot act or respond: treat it
    # as dead. /proc/<pid>/stat's comm field may contain spaces or
    # parentheses, so parse after the last closing parenthesis.
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
            stat = handle.read()
    except OSError:
        return False
    closing = stat.rfind(")")
    if closing >= 0:
        fields = stat[closing + 1 :].split()
        if fields and fields[0] == "Z":
            return False
    return True


def terminate_background_pids(
    pids: list[int],
    *,
    timeout_seconds: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[int], list[int]]:
    """Stop background pids: SIGTERM first, SIGKILL for survivors.

    Returns ``(signaled, killed_hard)``: the pids that were alive when the
    signal went out, and the subset that survived the timeout and was killed.
    A process stuck in an uninterruptible kernel wait (for example a dead
    mount) may outlive even SIGKILL; callers proceed regardless, because a
    stuck process cannot block a fresh launch.
    """
    alive = [pid for pid in pids if _pid_alive(pid)]
    for pid in alive:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    still = [pid for pid in alive if _pid_alive(pid)]
    while still and time.monotonic() < deadline:
        still = [pid for pid in still if _pid_alive(pid)]
        if still:
            sleep(0.2)
    hard: list[int] = []
    for pid in still:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            continue
        hard.append(pid)
    return alive, hard
