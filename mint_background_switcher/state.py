"""Persistent runtime state and no-repeat image pools."""

from __future__ import annotations

import json
import random
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from .paths import config_file, state_file, xdg_config_dir
from .storage import atomic_write_json_unlocked, locked_file, locked_read_json, locked_write_json, lock_path_for, read_json_unlocked

#: How many previously applied wallpapers are kept per profile so the
#: "previous" action can walk backward. Older snapshots are dropped (and
#: their files removed) once the limit is exceeded.
WALLPAPER_HISTORY_LIMIT = 10


@dataclass(slots=True)
class RuntimeState:
    paused: bool = False
    black_screen: bool = False
    black_reason: str = ""
    active_profile: str | None = None
    remaining: dict[str, list[str]] = field(default_factory=dict)
    last_wallpaper: str | None = None
    last_images: list[str] = field(default_factory=list)
    wallpaper_slot: int = 0
    wallpaper_history: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # Monitor topology (topology_fingerprint) the current wallpaper was last
    # applied for; None until the first apply. Read by the topology-change
    # refresh to decide whether a redraw is due.
    last_topology: str | None = None
    # First-run guidance flag: once the user has opened Settings (or saved
    # anything) the welcome hint and tray "first run" item stay hidden even
    # if the config file is later deleted.
    first_run_seen: bool = False
    # Snapshot of the desktop background that was set on this machine before
    # MBS applied its first wallpaper (JBS "clear the background" parity).
    # Recorded once, machine-wide, and restored by the restore-background
    # action; None until the first switch records it (or on machines where
    # the backend keeps no restorable state).
    pre_mbs_background: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RuntimeState":
        remaining_raw = data.get("remaining", {})
        remaining = (
            {
                str(k): [str(v) for v in vals]
                for k, vals in remaining_raw.items()
                if isinstance(vals, list)
            }
            if isinstance(remaining_raw, dict)
            else {}
        )
        last_images_raw = data.get("last_images", [])
        last_topology_raw = data.get("last_topology")
        try:
            wallpaper_slot = int(data.get("wallpaper_slot", 0) or 0) % 2
        except (TypeError, ValueError):
            wallpaper_slot = 0
        return cls(
            paused=bool(data.get("paused", False)),
            black_screen=bool(data.get("black_screen", False)),
            black_reason=str(data.get("black_reason", "") or ""),
            active_profile=data.get("active_profile"),
            remaining=remaining,
            last_wallpaper=data.get("last_wallpaper"),
            last_images=[str(v) for v in last_images_raw] if isinstance(last_images_raw, list) else [],
            wallpaper_slot=wallpaper_slot,
            wallpaper_history=_parse_wallpaper_history(data.get("wallpaper_history")),
            last_topology=last_topology_raw if isinstance(last_topology_raw, str) and last_topology_raw else None,
            first_run_seen=bool(data.get("first_run_seen", False)),
            pre_mbs_background=_parse_pre_mbs_background(data.get("pre_mbs_background")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "paused": self.paused,
            "black_screen": self.black_screen,
            "black_reason": self.black_reason,
            "active_profile": self.active_profile,
            "remaining": self.remaining,
            "last_wallpaper": self.last_wallpaper,
            "last_images": self.last_images,
            "wallpaper_slot": self.wallpaper_slot,
            "wallpaper_history": self.wallpaper_history,
            "last_topology": self.last_topology,
            "first_run_seen": self.first_run_seen,
            "pre_mbs_background": self.pre_mbs_background,
        }


def _parse_pre_mbs_background(raw: Any) -> dict[str, Any] | None:
    """Validate the pre-MBS background snapshot from a state dict.

    Returns the snapshot only when it is a dict with a known ``desktop`` and
    ``kind``; anything else (corrupt state, a future schema, or a hand-edited
    file) is dropped to ``None`` so a bad value can never break the
    restore-background action — it simply reports "nothing recorded".
    """

    if not isinstance(raw, dict):
        return None
    desktop = raw.get("desktop")
    kind = raw.get("kind")
    if not isinstance(desktop, str) or not desktop:
        return None
    if desktop not in {"cinnamon", "gnome", "mate"}:
        return None
    if kind not in {"image", "color"}:
        return None
    return raw


def _parse_wallpaper_history(raw: Any) -> dict[str, list[dict[str, Any]]]:
    """Parse the per-profile previous-wallpaper history from a state dict.

    Malformed entries (missing wallpaper path, non-string images) are
    dropped so a corrupt state file can never break the "previous"
    action; lists are capped at :data:`WALLPAPER_HISTORY_LIMIT`.
    """

    if not isinstance(raw, dict):
        return {}
    history: dict[str, list[dict[str, Any]]] = {}
    for profile_name, entries in raw.items():
        if not isinstance(profile_name, str) or not profile_name or not isinstance(entries, list):
            continue
        kept: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            wallpaper = entry.get("wallpaper")
            images = entry.get("images")
            if not isinstance(wallpaper, str) or not wallpaper.strip():
                continue
            if not isinstance(images, list) or not images or not all(isinstance(item, str) and item for item in images):
                continue
            kept.append({"wallpaper": wallpaper, "images": [str(item) for item in images]})
        if kept:
            history[profile_name] = kept[:WALLPAPER_HISTORY_LIMIT]
    return history


def load_state(path: Path | None = None) -> RuntimeState:
    path = path or state_file()
    if not path.exists():
        return RuntimeState()
    try:
        return RuntimeState.from_dict(locked_read_json(path))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return RuntimeState()


def load_state_unlocked(path: Path | None = None) -> RuntimeState:
    """Lock-free variant of :func:`load_state` for best-effort pre-checks.

    The state file is replaced atomically, so an unlocked read always sees a
    complete snapshot — either the previous or the next one. Use only for
    reads that must never block behind a slow :func:`state_transaction`
    (e.g. privacy actions that run before the state lock is taken); the
    mutation still needs the transaction lock to stay correct.
    """
    path = path or state_file()
    if not path.exists():
        return RuntimeState()
    try:
        return RuntimeState.from_dict(read_json_unlocked(path))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return RuntimeState()


def save_state(state: RuntimeState, path: Path | None = None) -> Path:
    path = path or state_file()
    xdg_config_dir().mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    locked_write_json(path, state.to_dict())
    return path


@contextmanager
def state_transaction(
    path: Path | None = None,
    *,
    on_error: Callable[[BaseException], None] | None = None,
) -> Iterator[RuntimeState]:
    """Lock state for a read-modify-write operation and save atomically on success."""
    path = path or state_file()
    xdg_config_dir().mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked_file(lock_path_for(path)):
        try:
            state = RuntimeState.from_dict(read_json_unlocked(path)) if path.exists() else RuntimeState()
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            state = RuntimeState()
        try:
            yield state
            atomic_write_json_unlocked(path, state.to_dict())
        except BaseException as exc:
            if on_error is not None:
                on_error(exc)
            raise


def is_first_run(state_path: Path | None = None) -> bool:
    """Whether MBS has not been set up on this machine yet.

    True only while neither a saved configuration file exists nor the
    first-run flag has been recorded (see :func:`mark_first_run_seen`).
    Machines with an existing config are never first-run, so upgrades
    never show the welcome hint; brand-new installs see it until the
    user opens Settings once.
    """

    if load_state(state_path).first_run_seen:
        return False
    try:
        return not config_file().exists()
    except OSError:
        return False


def mark_first_run_seen(state_path: Path | None = None) -> None:
    """Record that the user has used MBS, hiding first-run guidance.

    No-op-safe: works on a missing or corrupt state file and never
    raises, because first-run bookkeeping must not break the caller.
    Skips the write when the flag is already recorded (it is only ever
    set, never cleared), so closing Settings repeatedly costs nothing.
    """

    try:
        if load_state(state_path).first_run_seen:
            return
        with state_transaction(state_path) as state:
            state.first_run_seen = True
    except Exception:
        pass


def _normalized_pool(pool: list[str]) -> list[str]:
    return sorted({str(Path(p).expanduser().resolve()) for p in pool})


def draw_one(
    state: RuntimeState,
    bucket: str,
    pool: list[str],
    rng: random.Random | None = None,
    sequential: bool = False,
) -> str:
    chosen = draw_many(state, bucket, pool, 1, rng=rng, sequential=sequential)
    if not chosen:
        raise ValueError(f"No images available for bucket {bucket}")
    return chosen[0]


def draw_many(
    state: RuntimeState,
    bucket: str,
    pool: list[str],
    count: int,
    rng: random.Random | None = None,
    sequential: bool = False,
) -> list[str]:
    rng = rng or random.SystemRandom()
    pool_norm = _normalized_pool(pool)
    if not pool_norm or count <= 0:
        return []
    pool_set = set(pool_norm)

    selected: list[str] = []
    selected_set: set[str] = set()
    while len(selected) < count:
        remaining = [p for p in state.remaining.get(bucket, []) if p in pool_set and p not in selected_set]
        if not remaining:
            remaining = [p for p in pool_norm if p not in selected_set]
            if not remaining:
                remaining = list(pool_norm)
            if sequential:
                remaining.sort()
            else:
                rng.shuffle(remaining)
        elif sequential:
            # A pool left over from a previous (random) cycle resumes in folder order.
            remaining.sort()
        choice = remaining.pop(0) if sequential else remaining.pop()
        selected.append(choice)
        selected_set.add(choice)
        state.remaining[bucket] = remaining
    return selected
