"""Bounded reachability probing for picture-collection folders.

A picture collection that lives on an unresponsive mount (a dead SMB/CIFS or
NFS share, a disconnected network drive) makes ordinary Python filesystem
calls block in the kernel indefinitely: ``os.path.isdir``, ``os.walk``,
``Path.iterdir`` and friends never return, and no ``OSError`` is raised, so
the usual try/except handling cannot help. A thread that enters one of those
calls is stuck for the life of the process (Linux has no way to interrupt a
thread blocked in a D-state syscall), which makes the application appear
frozen.

The probe therefore performs every filesystem touch inside a short-lived
child process, and the parent bounds the wait with a wall-clock deadline.
Two things make the bound honest:

- the child writes its verdict to a temp file instead of a pipe, so the
  parent never reads a pipe that a stuck child might never close; and
- when the deadline passes the parent sends ``SIGKILL`` and *does not wait*
  for the child to be reaped. A child wedged in a D-state kernel syscall
  cannot be killed until the kernel releases the I/O, and waiting for that
  would reproduce the exact hang this module exists to prevent. Abandoned
  children are reaped by init once the kernel gives up on the I/O.

Probe statuses:

- ``ok``           every folder exists and its root listing succeeded. In
                   recursive mode, every subdirectory was listed as well.
- ``missing``      at least one folder (or single-image file) does not exist.
                   The filesystem answered promptly; callers keep their
                   established missing-folder fallback behavior. The affected
                   paths are named in :attr:`ProbeResult.missing_paths` (and
                   ``reason``).
- ``unresponsive`` a filesystem touch blocked past the deadline; the drive or
                   network share is dead. Callers must reject the operation.
- ``error``        the probe itself could not run (child spawn failed).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Iterable

#: How long a collection root may take to answer before it is declared dead.
#: Healthy local or network roots answer in milliseconds; five seconds leaves
#: ample margin for a slow-but-alive mount while bounding the worst-case UI
#: delay for a rejected switch.
PROBE_TIMEOUT_SECONDS = 5.0

#: Deadline for the recursive probe, which walks every directory the rotation
#: scan will touch. A full walk of a large collection over a network share
#: can take several seconds even when healthy, so this is more generous than
#: the root-only deadline; it still bounds the worst-case rejection delay.
RECURSIVE_PROBE_TIMEOUT_SECONDS = 10.0

#: Poll cadence while waiting for the probe child to finish.
_POLL_INTERVAL_SECONDS = 0.05

# Runs with ``python -I`` (isolated mode: fast startup, no site-packages).
# argv[1] is the status file to write; argv[2] is the mode, either
# "--root" or "--recursive"; argv[3:] are the collection folders
# (directories or single image files).
#
# Every input path is touched exactly as a scanner would touch it
# (symlinks are followed, matching ``scan_images``): existence plus a root
# listing for directories, and the verdict line for each path records the
# outcome and kind ("dir <path>", "file <path>", or "missing <path>").
# In "--recursive" mode the child additionally walks every directory under
# each existing directory root (the same ``os.walk`` the rotation scan
# uses), so a mount whose root answers but whose subdirectories block is
# caught instead of hanging the in-process scan that would follow.
#
# Any kernel-level block happens in THIS process, which the parent abandons
# (never waits for) past the deadline. The verdict file holds one line per
# input path, written only after every touch completed.
_PROBE_SNIPPET = (
    "import os, sys\n"
    "out = sys.argv[1]\n"
    "recursive = sys.argv[2] == '--recursive'\n"
    "lines = []\n"
    "for raw in sys.argv[3:]:\n"
    "    d = os.path.abspath(os.path.expanduser(raw))\n"
    "    if os.path.isdir(d):\n"
    "        with os.scandir(d):\n"
    "            pass\n"
    "        lines.append('dir ' + d)\n"
    "    elif os.path.isfile(d):\n"
    "        lines.append('file ' + d)\n"
    "    else:\n"
    "        lines.append('missing ' + d)\n"
    "if recursive:\n"
    "    for raw in sys.argv[3:]:\n"
    "        d = os.path.abspath(os.path.expanduser(raw))\n"
    "        if os.path.isdir(d):\n"
    "            for _dirpath, _dirs, _files in os.walk(d):\n"
    "                pass\n"
    "with open(out, 'w') as f:\n"
    "    f.write('\\n'.join(lines))\n"
    "sys.exit(1 if any(l.startswith('missing ') for l in lines) else 0)\n"
)


class CollectionUnavailableError(RuntimeError):
    """A profile's picture collection is unreachable and the switch is rejected.

    Raised by callers of :func:`probe_folders` when a profile switch would
    block forever on an unresponsive mount. The message is user-facing.
    """


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of a bounded collection probe. See module docstring for statuses."""

    status: str  # "ok" | "missing" | "unresponsive" | "error"
    reason: str = ""  # human-readable detail; empty for "ok"
    #: Every input path that does not exist (canonicalized), in input order.
    missing_paths: tuple[str, ...] = ()
    #: Kind of each input path that exists: absolute path -> "dir" | "file".
    kinds: dict[str, str] = field(default_factory=dict)


def probe_folders(
    folders: Iterable[str],
    timeout: float = PROBE_TIMEOUT_SECONDS,
    *,
    recursive: bool = False,
) -> ProbeResult:
    """Check that every collection folder is reachable and listable.

    ``folders`` may contain directories or single image files (both forms a
    profile supports). An empty list is trivially available; callers decide
    what an empty collection means. The check is bounded: it returns within
    ``timeout`` seconds (plus poll granularity) no matter how badly a mount
    is stuck, and it never waits on a child process that a dead mount wedged.

    With ``recursive=True`` the probe also walks every subdirectory under
    each existing directory root — the full touch set of the rotation scan
    — so a mount whose root answers but whose subdirectories block is
    reported ``unresponsive`` instead of hanging the scan that would follow.
    Use :data:`RECURSIVE_PROBE_TIMEOUT_SECONDS` for that mode.

    Per-path outcomes are reported in the result: :attr:`ProbeResult.missing_paths`
    names every path that does not exist, and :attr:`ProbeResult.kinds`
    maps each existing path to ``"dir"`` or ``"file"``.
    """
    folder_list = [str(f).strip() for f in folders if str(f).strip()]
    if not folder_list:
        return ProbeResult(status="ok", reason="")

    fd, status_path = tempfile.mkstemp(prefix="mbs-probe-", suffix=".txt")
    os.close(fd)
    try:
        try:
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    _PROBE_SNIPPET,
                    status_path,
                    "--recursive" if recursive else "--root",
                    *folder_list,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, ValueError) as exc:
            return ProbeResult(status="error", reason=f"the availability check itself failed: {exc}")

        deadline = time.monotonic() + max(float(timeout), 0.01)
        while proc.poll() is None:
            if time.monotonic() >= deadline:
                # Kill best-effort and move on; do NOT wait() — a child stuck
                # in a D-state kernel syscall cannot die until the kernel
                # releases the I/O, and init will reap it.
                try:
                    proc.kill()
                except OSError:
                    pass
                return ProbeResult(
                    status="unresponsive",
                    reason=(
                        f"no response within {timeout:g} second(s); "
                        "the drive or network share is unresponsive"
                    ),
                )
            time.sleep(_POLL_INTERVAL_SECONDS)

        try:
            with open(status_path, "r") as f:
                verdict = f.read().strip()
        except OSError:
            verdict = ""
        lines = [line.strip() for line in verdict.splitlines() if line.strip()]
        missing_paths = tuple(line[len("missing "):] for line in lines if line.startswith("missing "))
        kinds = {
            line[4:]: "dir"
            for line in lines
            if line.startswith("dir ")
        }
        kinds.update({line[5:]: "file" for line in lines if line.startswith("file ")})
        if missing_paths:
            return ProbeResult(
                status="missing",
                reason="missing " + "; ".join(missing_paths),
                missing_paths=missing_paths,
                kinds=kinds,
            )
        if proc.returncode == 0:
            return ProbeResult(status="ok", reason="", kinds=kinds)
        detail = verdict or f"check exited with code {proc.returncode}"
        return ProbeResult(status="error", reason=detail, kinds=kinds)
    finally:
        try:
            os.unlink(status_path)
        except OSError:
            pass
