"""Configuration and profile loading."""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .paths import config_file, xdg_config_dir
from .sources import MAX_WEB_SOURCES, coerce_web_sources, normalize_web_proxy
from .overlays import (
    DEFAULT_OVERLAY_CALENDAR_POSITION,
    DEFAULT_OVERLAY_CALENDAR_VIEW,
    OVERLAY_CALENDAR_POSITIONS,
    OVERLAY_CALENDAR_VIEWS,
    NoDrawZone,
    coerce_no_draw_zones,
)
from .storage import (
    atomic_write_json_unlocked,
    locked_file,
    locked_read_json,
    lock_path_for,
    read_json_unlocked,
)

CONFIG_VERSION = 2
VALID_MODES = {
    "shared",
    "same",
    "montage",
    "collage",
    "postcard",
    "polaroid",
    "per-monitor",
    "span",
}
RANDOM_EFFECT_CHOICES = (
    "grayscale",
    "desaturate",
    "saturate",
    "contrast",
    "brighten",
    "darken",
    "sepia",
    "invert",
    "blur",
    "vignette",
    "calendar",
)
EFFECT_CHOICES = ("none", "random", *RANDOM_EFFECT_CHOICES)
VALID_EFFECTS = set(EFFECT_CHOICES)
BAR_COLOR_CHOICES = ("black", "auto", "blurred")
VALID_BAR_COLORS = set(BAR_COLOR_CHOICES)
# Display fit modes for single-image layouts (shared, same, per-monitor,
# span) and for each cell of montage/collage layouts. The default keeps the
# historical fit-with-bars behavior.
FIT_MODE_CHOICES = (
    "fit_bars",
    "center",
    "scale_to_fit",
    "stretch",
    "scale_and_crop",
    "scale_and_blur",
)
FIT_MODE_LABELS = {
    "fit_bars": "Fit with bars",
    "center": "Center (border color)",
    "scale_to_fit": "Scale to fit",
    "stretch": "Stretch",
    "scale_and_crop": "Scale and crop (overscale)",
    "scale_and_blur": "Scale and blur edges",
}
FIT_MODE_LABEL_TO_VALUE = {label: value for value, label in FIT_MODE_LABELS.items()}
VALID_FIT_MODES = set(FIT_MODE_CHOICES)
POSTCARD_BACKGROUND_CHOICES = (
    "dark",
    "corkboard",
    "felt",
    "linen",
    "kraft paper",
    "watercolor paper",
    "slate",
    "plaster",
    "concrete",
    "brushed metal",
    "sandstone",
    "terrazzo",
)
VALID_POSTCARD_BACKGROUNDS = set(POSTCARD_BACKGROUND_CHOICES)
MAX_IGNORE_PATTERNS = 20
MAX_IGNORE_PATTERN_LENGTH = 120
MAX_IMAGE_TYPES = 16
DEFAULT_NIGHT_START = "22:00"
DEFAULT_NIGHT_END = "06:00"
# /proc/*/comm is limited to 15 characters, so a longer saved name could never
# match a process and would only mislead the user.
MAX_SUPPRESS_PROCESS_LENGTH = 15
DEFAULT_IDLE_SECONDS = 300
MAX_IDLE_SECONDS = 86_400
# Cap the optional post-switch command so a malformed saved value can never
# balloon the config; commands longer than this are dropped on load.
MAX_POST_SWITCH_COMMAND_LENGTH = 300
# Cap the stored Pixabay API key; keys longer than this are dropped on load.
MAX_PIXABAY_API_KEY_LENGTH = 128
# Cap the stored Unsplash API key; keys longer than this are dropped on load.
MAX_UNSPLASH_API_KEY_LENGTH = 128
# Cap the stored Flickr API key; keys longer than this are dropped on load.
MAX_FLICKR_API_KEY_LENGTH = 128
# Cap the stored Immich API key; keys longer than this are dropped on load.
MAX_IMMICH_API_KEY_LENGTH = 128
# Cinnamon keybinding strings are short ("<Primary><Alt>n"). Cap the length so
# a malformed saved value can never balloon the config, and drop control
# characters that would make the gsettings command ambiguous.
MAX_HOTKEY_LENGTH = 64
DEFAULT_BLACK_HOTKEY = "<Primary><Alt>b"
DEFAULT_NEXT_HOTKEY = "<Primary><Alt>n"
DEFAULT_PAUSE_HOTKEY = "<Primary><Alt>p"
DEFAULT_PREVIOUS_HOTKEY = "<Primary><Alt>Left"
DEFAULT_REDRAW_HOTKEY = "<Primary><Alt>r"
# "Never show again" exclusion list bounds: keep saved configs small and
# selection filtering cheap; over-long paths are dropped rather than
# truncated so a config can never hold a silently altered entry.
MAX_EXCLUDED_IMAGES = 1000
MAX_EXCLUDED_PATH_LENGTH = 4096
# Excluded source paths (JBS ignore-folder / path exclusions): bound the list
# so a malformed saved value can never balloon the config or the scan-time
# matching work; relative entries are dropped rather than altered.
MAX_EXCLUDED_SOURCE_PATHS = 20
MAX_EXCLUDED_SOURCE_PATH_LENGTH = 4096
# Disabled sources (JBS source enable/disable parity): a disabled folder or
# picture stays in the profile's source list but is skipped by rotation until
# re-enabled. Bound the list so a malformed saved value can never balloon the
# config or the per-rotation matching work.
MAX_DISABLED_SOURCES = 200
# Collage image count bounds: 5 is the classic asymmetric mosaic; fewer or
# more pictures use a deterministic grid layout. Out-of-range saved values
# are clamped so a malformed config can never request an unsupported mosaic.
DEFAULT_COLLAGE_COUNT = 5
COLLAGE_COUNT_MIN = 2
COLLAGE_COUNT_MAX = 40
# Rotation interval bounds (minutes): the floor keeps sub-six-second intervals
# out (the historic 0.1 lower bound), and the cap of one year keeps a
# malformed saved value from looking like an effectively-frozen rotation.
MIN_INTERVAL_MINUTES = 0.1
MAX_INTERVAL_MINUTES = 525600.0
# Startup delay bounds (minutes): 0 keeps the historic immediate-first-switch
# behavior. The cap keeps a malformed saved value from postponing rotation by
# more than half a day.
DEFAULT_STARTUP_DELAY_MINUTES = 0.0
MAX_STARTUP_DELAY_MINUTES = 720.0
DEFAULT_FADE_TRANSITION_SECONDS = 0.0
MAX_FADE_TRANSITION_SECONDS = 10.0
# Polaroid print layout (JBS print fine-tuning parity). Spacing is the minimum
# edge gap between prints as a fraction of the smaller placement-region
# dimension (0 = prints may touch, the historic behavior). Overlap is the
# maximum fraction of one print's area that another print may cover
# (1.0 = no limit, the historic behavior).
DEFAULT_POLAROID_SPACING = 0.0
DEFAULT_POLAROID_OVERLAP = 1.0
# Topology-change refresh (JBS monitor-change parity): when the connected
# monitor layout changes, re-apply the current wallpaper for the new layout.
# On by default so a plugged-in or unplugged monitor gets the wallpaper
# re-drawn instead of a stretched leftover.
DEFAULT_REDRAW_ON_TOPOLOGY_CHANGE = True


def parse_night_time(value: Any) -> tuple[int, int] | None:
    """Parse an ``HH:MM`` local time of day, or return ``None`` when invalid.

    Hours are 00-23 and minutes 00-59. Only the canonical zero-padded
    ``HH:MM`` form is accepted so saved configs never hold look-alikes.
    """
    if isinstance(value, str):
        text = value.strip()
    else:
        return None
    parts = text.split(":")
    if len(parts) != 2:
        return None
    hour_raw, minute_raw = parts
    if len(hour_raw) != 2 or len(minute_raw) != 2:
        return None
    # ASCII digits only: str.isdigit() would also accept look-alike Unicode
    # digits such as "٢٢:٠٠".
    if not all(char in "0123456789" for char in hour_raw + minute_raw):
        return None
    hour, minute = int(hour_raw), int(minute_raw)
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def in_night_window(start: Any, end: Any, now: datetime) -> bool:
    """Return whether local time ``now`` falls inside the night window.

    The window begins inclusively at ``start`` and ends exclusively at
    ``end``. A window whose end time is earlier than its start time wraps
    across midnight (for example 22:00 to 06:00). Invalid or equal times
    disable the window, so a bad saved value can never force a black screen.
    """
    start_parsed = parse_night_time(start)
    end_parsed = parse_night_time(end)
    if start_parsed is None or end_parsed is None or start_parsed == end_parsed:
        return False
    now_minutes = now.hour * 60 + now.minute
    start_minutes = start_parsed[0] * 60 + start_parsed[1]
    end_minutes = end_parsed[0] * 60 + end_parsed[1]
    if start_minutes < end_minutes:
        return start_minutes <= now_minutes < end_minutes
    return now_minutes >= start_minutes or now_minutes < end_minutes


def _coerce_interval(value: Any, default: float = 10.0) -> float:
    try:
        candidate = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(candidate):
        return default
    return max(MIN_INTERVAL_MINUTES, min(MAX_INTERVAL_MINUTES, candidate))


def _coerce_photo_count(value: Any, default: int = 4) -> int:
    try:
        return max(1, min(100, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


def _coerce_collage_count(value: Any, default: int = DEFAULT_COLLAGE_COUNT) -> int:
    """Clamp a saved collage image count into the supported 2-40 range."""
    try:
        count = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(COLLAGE_COUNT_MIN, min(count, COLLAGE_COUNT_MAX))


def _coerce_startup_delay(value: Any, default: float = DEFAULT_STARTUP_DELAY_MINUTES) -> float:
    """Clamp a saved startup delay (minutes) into the supported 0-720 range.

    Non-numeric or non-finite values fall back to the default so a malformed
    saved value can never wedge the background loop at a bogus delay.
    """
    try:
        delay = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(delay):
        return default
    return max(0.0, min(delay, MAX_STARTUP_DELAY_MINUTES))


def _coerce_photo_size(value: Any, default: float = 0.5) -> float:
    try:
        size = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(size):
        return default
    return max(0.0, min(1.0, size))


def _coerce_percent_fraction(value: Any, default: float) -> float:
    """Clamp a saved 0-1 fraction (Polaroid spacing/overlap) into range.

    Non-numeric or non-finite values fall back to the default so a malformed
    saved value can never wedge the Polaroid layout at a bogus limit.
    """
    try:
        fraction = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(fraction):
        return default
    return max(0.0, min(1.0, fraction))


def _coerce_fade_transition(value: Any, default: float = DEFAULT_FADE_TRANSITION_SECONDS) -> float:
    """Clamp a saved fade transition (seconds) into the supported 0-10 range.

    Non-numeric or non-finite values fall back to the default so a malformed
    saved value can never wedge a switch in a bogus fade.
    """
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(seconds):
        return default
    return max(0.0, min(seconds, MAX_FADE_TRANSITION_SECONDS))


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _coerce_overlay_calendar_position(value: Any) -> str:
    if isinstance(value, str) and value in OVERLAY_CALENDAR_POSITIONS:
        return value
    return DEFAULT_OVERLAY_CALENDAR_POSITION


def _coerce_overlay_calendar_view(value: Any) -> str:
    if isinstance(value, str) and value in OVERLAY_CALENDAR_VIEWS:
        return value
    return DEFAULT_OVERLAY_CALENDAR_VIEW


def _coerce_web_proxy(value: Any) -> str:
    """Normalize a saved web proxy, falling back to a direct connection."""
    if value is None:
        return ""
    if isinstance(value, str) and not value.strip():
        return ""
    normalized = normalize_web_proxy(value)
    return normalized if normalized is not None else ""


def _coerce_night_time(value: Any, default: str) -> str:
    """Normalize a saved night-window time, falling back to the default."""
    if parse_night_time(value) is None:
        return default
    return str(value).strip()


def _coerce_min_image_size(value: Any, default: int = 0) -> int:
    try:
        size = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(0, min(size, 100_000))


def _source_match_key(path: str) -> str:
    """Canonical string form for comparing listed and disabled source paths.

    ``shared_folders`` keeps the user's raw entries, while ``disabled_sources``
    stores normalized absolute paths; compare both sides canonically so a
    trailing slash or ``~`` spelling difference cannot defeat the match.
    """

    text = str(path).strip()
    try:
        expanded = os.path.expanduser(text)
    except (RuntimeError, ValueError):
        return text
    return os.path.normpath(expanded)


def _coerce_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(p) for p in value if str(p).strip()]


def _coerce_ignore_patterns(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    patterns: list[str] = []
    for item in value:
        text = str(item).strip()
        if not text or text in patterns:
            continue
        # Over-long patterns are dropped rather than truncated so a saved
        # config can never hold a silently altered user pattern.
        if len(text) > MAX_IGNORE_PATTERN_LENGTH:
            continue
        patterns.append(text)
        if len(patterns) >= MAX_IGNORE_PATTERNS:
            break
    return patterns


def _coerce_monitor_folders(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, list[str]] = {}
    for monitor, folders in value.items():
        folder_list = _coerce_str_list(folders)
        if folder_list:
            result[str(monitor)] = folder_list
    return result


def _coerce_image_types(value: Any) -> list[str]:
    """Normalize saved image-type tokens (lowercase, dot-free, de-duplicated).

    Tokens are stored without a leading dot so config files hold one
    canonical form per type; scan-time normalization maps them back to
    extensions and drops anything the image stack does not support.
    """
    if not isinstance(value, list):
        return []
    types: list[str] = []
    for item in value:
        text = str(item).strip().lower().lstrip(".")
        if not text or len(text) > 32 or text in types:
            continue
        types.append(text)
        if len(types) >= MAX_IMAGE_TYPES:
            break
    return types


def _coerce_suppress_process(value: Any) -> str:
    """Normalize the saved suppress-process name, or drop it when unusable.

    Over-long names are dropped rather than truncated (a name longer than
    ``comm`` can never match) so a saved config never holds a silently
    altered user value.
    """
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > MAX_SUPPRESS_PROCESS_LENGTH:
        return ""
    return text


def _coerce_post_switch_command(value: Any) -> str:
    """Normalize the saved post-switch command, or drop it when unusable.

    The command is a single line executed with ``shlex.split`` (no shell), so
    line breaks make it unrunnable and over-long values are dropped rather
    than truncated: a saved config never holds a silently altered user value.
    Tabs stay allowed — ``shlex.split`` treats them as ordinary separators.
    """
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > MAX_POST_SWITCH_COMMAND_LENGTH:
        return ""
    if "\r" in text or "\n" in text:
        return ""
    return text


def _coerce_web_api_key(value: Any, max_length: int) -> str:
    """Normalize a stored web-source API key, or drop it when unusable.

    A key is a single token without whitespace, at most ``max_length``
    characters. Anything else is dropped rather than truncated: a saved
    config never holds a silently altered user value (an over-long key
    would fail at fetch time anyway).
    """
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > max_length:
        return ""
    if any(ch.isspace() for ch in text):
        return ""
    return text


def _coerce_pixabay_api_key(value: Any) -> str:
    """Normalize the stored Pixabay API key, or drop it when unusable."""
    return _coerce_web_api_key(value, MAX_PIXABAY_API_KEY_LENGTH)


def _coerce_unsplash_api_key(value: Any) -> str:
    """Normalize the stored Unsplash API key, or drop it when unusable."""
    return _coerce_web_api_key(value, MAX_UNSPLASH_API_KEY_LENGTH)


def _coerce_flickr_api_key(value: Any) -> str:
    """Normalize the stored Flickr API key, or drop it when unusable."""
    return _coerce_web_api_key(value, MAX_FLICKR_API_KEY_LENGTH)


def _coerce_immich_api_key(value: Any) -> str:
    """Normalize the stored Immich API key, or drop it when unusable."""
    return _coerce_web_api_key(value, MAX_IMMICH_API_KEY_LENGTH)


def _coerce_hotkey(value: Any, default: str) -> str:
    """Normalize a saved Cinnamon keybinding, falling back when unusable.

    Empty, over-long, or control-bearing values are replaced by the default
    so a malformed config can never produce an unbindable or ambiguous
    gsettings command.
    """
    if not isinstance(value, str):
        return default
    text = value.strip()
    if not text or len(text) > MAX_HOTKEY_LENGTH or any(ord(ch) < 32 for ch in text):
        return default
    return text


def _coerce_idle_seconds(value: Any, default: int = DEFAULT_IDLE_SECONDS) -> int:
    if isinstance(value, bool):
        return default
    try:
        seconds = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(0, min(seconds, MAX_IDLE_SECONDS))


def _coerce_excluded_images(value: Any) -> list[str]:
    """Normalize the never-show-again list (strip, de-dupe, bound length/count)."""
    if not isinstance(value, list):
        return []
    images: list[str] = []
    seen: set[str] = set()
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if not text or text in seen or len(text) > MAX_EXCLUDED_PATH_LENGTH:
            continue
        seen.add(text)
        images.append(text)
        if len(images) >= MAX_EXCLUDED_IMAGES:
            break
    return images


def _coerce_excluded_source_paths(value: Any) -> list[str]:
    """Normalize the excluded source paths (absolute, expanded, de-duplicated).

    Entries are kept only when they are absolute after ``~`` expansion and fit
    the length bound; everything else is dropped rather than truncated so a
    malformed saved config can never hold a silently altered path.
    """
    if not isinstance(value, list):
        return []
    paths: list[str] = []
    seen: set[str] = set()
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if not text or len(text) > MAX_EXCLUDED_SOURCE_PATH_LENGTH:
            continue
        try:
            expanded = os.path.expanduser(text)
        except (RuntimeError, ValueError):
            continue
        if not os.path.isabs(expanded):
            continue
        normalized = os.path.normpath(expanded)
        if normalized in seen:
            continue
        seen.add(normalized)
        paths.append(normalized)
        if len(paths) >= MAX_EXCLUDED_SOURCE_PATHS:
            break
    return paths


def _coerce_disabled_sources(value: Any) -> list[str]:
    """Normalize a saved disabled-source list.

    Entries are absolute normalized paths; relative, over-long, and duplicate
    entries are dropped so a malformed config can never disable the wrong
    source or balloon the config.
    """

    if not isinstance(value, (list, tuple)):
        return []
    paths: list[str] = []
    seen: set[str] = set()
    for item in value:
        if item is None:
            continue
        text = str(item).strip()
        if not text or len(text) > MAX_EXCLUDED_SOURCE_PATH_LENGTH:
            continue
        try:
            expanded = os.path.expanduser(text)
        except (RuntimeError, ValueError):
            continue
        if not os.path.isabs(expanded):
            continue
        normalized = os.path.normpath(expanded)
        if normalized in seen:
            continue
        seen.add(normalized)
        paths.append(normalized)
        if len(paths) >= MAX_DISABLED_SOURCES:
            break
    return paths


@dataclass(slots=True)
class Profile:
    name: str
    interval_minutes: float = 10.0
    mode: str = "shared"
    recursive: bool = True
    shared_folders: list[str] = field(default_factory=list)
    monitor_folders: dict[str, list[str]] = field(default_factory=dict)
    black_hotkey: str = DEFAULT_BLACK_HOTKEY
    desktop: str = "auto"
    effect: str = "none"
    bar_color: str = "black"
    postcard_count: int = 4
    postcard_size: float = 0.5
    postcard_span: bool = False
    polaroid_count: int = 4
    polaroid_size: float = 0.5
    polaroid_span: bool = False
    polaroid_tilt: bool = True
    postcard_tilt: bool = True
    postcard_background: str = "dark"
    min_image_size: int = 0
    ignore_hidden: bool = False
    ignore_patterns: list[str] = field(default_factory=list)
    image_types: list[str] = field(default_factory=list)
    sequential: bool = False
    match_orientation: bool = False
    postcard_captions: bool = False
    polaroid_captions: bool = False
    rotate_on_startup: bool = True
    night_black_screen: bool = False
    night_start: str = DEFAULT_NIGHT_START
    night_end: str = DEFAULT_NIGHT_END
    fit_mode: str = "fit_bars"
    mirror_lockscreen: bool = False
    suppress_process: str = ""
    suppress_on_battery: bool = False
    suppress_remote_session: bool = False
    idle_only: bool = False
    idle_seconds: int = DEFAULT_IDLE_SECONDS
    suppress_when_locked: bool = False
    excluded_images: list[str] = field(default_factory=list)
    # Appended last so the legacy positional-argument order stays stable
    # (see tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    next_hotkey: str = DEFAULT_NEXT_HOTKEY
    pause_hotkey: str = DEFAULT_PAUSE_HOTKEY
    web_sources: list[dict[str, str]] = field(default_factory=list)
    # Picture overlay (JBS OVR-01..OVR-06)
    overlay_title: bool = False
    overlay_artist: bool = False
    overlay_date: bool = False
    overlay_calendar: bool = False
    overlay_calendar_position: str = DEFAULT_OVERLAY_CALENDAR_POSITION
    no_draw_zones: list[NoDrawZone] = field(default_factory=list)
    previous_hotkey: str = DEFAULT_PREVIOUS_HOTKEY
    redraw_hotkey: str = DEFAULT_REDRAW_HOTKEY
    post_switch_command: str = ""
    # Collage pictures per screen (2-40; 5 keeps the classic asymmetric
    # mosaic). Appended last so the legacy positional-argument order stays
    # stable (see tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    collage_count: int = DEFAULT_COLLAGE_COUNT
    # Minutes to wait after the background loop starts before the first
    # scheduled wallpaper change (JBS-style startup delay). 0 = switch on the
    # normal schedule immediately. Appended last so the legacy
    # positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    startup_delay_minutes: float = DEFAULT_STARTUP_DELAY_MINUTES
    # Re-apply the current wallpaper when the connected monitor layout changes
    # (topology-change refresh, JBS monitor-change parity). Appended last so the
    # legacy positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    redraw_on_topology_change: bool = DEFAULT_REDRAW_ON_TOPOLOGY_CHANGE
    # Seconds to crossfade when applying a new wallpaper (JBS fade-transition
    # parity). 0 = apply instantly (historic behavior). Appended last so the
    # legacy positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    fade_transition_seconds: float = DEFAULT_FADE_TRANSITION_SECONDS
    # Source folders/files excluded from rotation entirely (JBS ignore-folder /
    # path exclusions). Each entry is an absolute path: a folder entry excludes
    # the folder and everything under it, a file entry excludes that file.
    # Appended last so the legacy positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    excluded_paths: list[str] = field(default_factory=list)
    # Sources the user has temporarily disabled (JBS source enable/disable
    # parity). Entries stay in shared_folders/monitor_folders but are skipped
    # by rotation until re-enabled; a monitor whose explicit assignment is
    # entirely disabled falls back to the enabled shared sources. Appended
    # last so the legacy positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    disabled_sources: list[str] = field(default_factory=list)
    # Polaroid print backdrop — the same twelve choices as the Postcard
    # background (JBS backdrop-controls parity). Appended last so the legacy
    # positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    polaroid_background: str = "dark"
    # Minimum edge gap between Polaroid prints, as a fraction of the smaller
    # placement-region dimension (JBS print fine-tuning parity). 0 = prints may
    # touch (historic behavior). Appended last so the legacy positional-argument
    # order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    polaroid_spacing: float = DEFAULT_POLAROID_SPACING
    # Maximum fraction of one Polaroid print's area that another print may
    # cover (JBS print fine-tuning parity). 1.0 = no limit (historic behavior).
    # Appended last so the legacy positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    polaroid_overlap: float = DEFAULT_POLAROID_OVERLAP
    # Calendar overlay view: "one-month" (current month, the default) or
    # "three-month" (previous, current, and next months, JBS
    # one-/three-month calendar parity). Appended last so the legacy
    # positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    overlay_calendar_view: str = DEFAULT_OVERLAY_CALENDAR_VIEW
    # Free Pixabay API key used to refresh Pixabay web sources. It is
    # appended to the listing request at refresh time and never stored in
    # the source URL. "" = no key set (Pixabay searches then report a
    # missing-key status and never fetch). Appended last so the legacy
    # positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    pixabay_api_key: str = ""
    # Free Unsplash API key used to refresh Unsplash web sources. It is
    # sent as an ``Authorization: Client-ID *** header on the listing
    # request at refresh time and never stored in the source URL.
    # "" = no key set (Unsplash searches then report a missing-key status
    # and never fetch). Appended last so the legacy positional-argument
    # order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    unsplash_api_key: str = ""
    # Free Flickr API key used to refresh Flickr web sources. It is
    # appended to the listing request at refresh time and never stored in
    # the source URL. "" = no key set (Flickr searches then report a
    # missing-key status and never fetch). Appended last so the legacy
    # positional-argument order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    flickr_api_key: str = ""
    # Immich API key used to refresh Immich web sources. It is sent as an
    # ``x-api-key`` request header on the listing POST and every preview
    # download at refresh time and never stored in the source URL.
    # "" = no key set (Immich searches then report a missing-key status
    # and never fetch). Appended last so the legacy positional-argument
    # order stays stable (see
    # tests/test_config.py::test_postcard_background_preserves_legacy_profile_positional_arguments).
    immich_api_key: str = ""

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> "Profile":
        mode = str(data.get("mode", "shared")).strip().lower()
        if mode not in VALID_MODES:
            mode = "shared"
        effect = str(data.get("effect", "none")).strip().lower()
        if effect not in VALID_EFFECTS:
            effect = "none"
        bar_color = str(data.get("bar_color", "black")).strip().lower()
        if bar_color not in VALID_BAR_COLORS:
            bar_color = "black"
        fit_mode = str(data.get("fit_mode", "fit_bars")).strip().lower()
        if fit_mode not in VALID_FIT_MODES:
            fit_mode = "fit_bars"
        postcard_background = str(data.get("postcard_background", "dark")).strip().lower()
        if postcard_background not in VALID_POSTCARD_BACKGROUNDS:
            postcard_background = "dark"
        polaroid_background = str(data.get("polaroid_background", "dark")).strip().lower()
        if polaroid_background not in VALID_POSTCARD_BACKGROUNDS:
            polaroid_background = "dark"
        return cls(
            name=name,
            interval_minutes=_coerce_interval(data.get("interval_minutes", 10.0)),
            mode=mode,
            recursive=bool(data.get("recursive", True)),
            min_image_size=_coerce_min_image_size(data.get("min_image_size", 0)),
            ignore_hidden=_coerce_bool(data.get("ignore_hidden", False)),
            ignore_patterns=_coerce_ignore_patterns(data.get("ignore_patterns", [])),
            image_types=_coerce_image_types(data.get("image_types", [])),
            sequential=_coerce_bool(data.get("sequential", False)),
            match_orientation=_coerce_bool(data.get("match_orientation", False)),
            postcard_captions=_coerce_bool(data.get("postcard_captions", False)),
            polaroid_captions=_coerce_bool(data.get("polaroid_captions", False)),
            rotate_on_startup=_coerce_bool(data.get("rotate_on_startup"), default=True),
            night_black_screen=_coerce_bool(data.get("night_black_screen", False)),
            night_start=_coerce_night_time(data.get("night_start", DEFAULT_NIGHT_START), DEFAULT_NIGHT_START),
            night_end=_coerce_night_time(data.get("night_end", DEFAULT_NIGHT_END), DEFAULT_NIGHT_END),
            mirror_lockscreen=_coerce_bool(data.get("mirror_lockscreen", False)),
            suppress_process=_coerce_suppress_process(data.get("suppress_process", "")),
            suppress_on_battery=_coerce_bool(data.get("suppress_on_battery", False)),
            suppress_remote_session=_coerce_bool(data.get("suppress_remote_session", False)),
            idle_only=_coerce_bool(data.get("idle_only", False)),
            idle_seconds=_coerce_idle_seconds(data.get("idle_seconds", DEFAULT_IDLE_SECONDS)),
            suppress_when_locked=_coerce_bool(data.get("suppress_when_locked", False)),
            excluded_images=_coerce_excluded_images(data.get("excluded_images", [])),
            shared_folders=_coerce_str_list(data.get("shared_folders", [])),
            monitor_folders=_coerce_monitor_folders(data.get("monitor_folders", {})),
            black_hotkey=_coerce_hotkey(data.get("black_hotkey"), DEFAULT_BLACK_HOTKEY),
            next_hotkey=_coerce_hotkey(data.get("next_hotkey"), DEFAULT_NEXT_HOTKEY),
            pause_hotkey=_coerce_hotkey(data.get("pause_hotkey"), DEFAULT_PAUSE_HOTKEY),
            web_sources=coerce_web_sources(data.get("web_sources", [])),
            overlay_title=_coerce_bool(data.get("overlay_title", False)),
            overlay_artist=_coerce_bool(data.get("overlay_artist", False)),
            overlay_date=_coerce_bool(data.get("overlay_date", False)),
            overlay_calendar=_coerce_bool(data.get("overlay_calendar", False)),
            overlay_calendar_position=_coerce_overlay_calendar_position(
                data.get("overlay_calendar_position")
            ),
            no_draw_zones=coerce_no_draw_zones(data.get("no_draw_zones", [])),
            previous_hotkey=_coerce_hotkey(data.get("previous_hotkey"), DEFAULT_PREVIOUS_HOTKEY),
            redraw_hotkey=_coerce_hotkey(data.get("redraw_hotkey"), DEFAULT_REDRAW_HOTKEY),
            post_switch_command=_coerce_post_switch_command(data.get("post_switch_command", "")),
            collage_count=_coerce_collage_count(data.get("collage_count", DEFAULT_COLLAGE_COUNT)),
            startup_delay_minutes=_coerce_startup_delay(
                data.get("startup_delay_minutes", DEFAULT_STARTUP_DELAY_MINUTES)
            ),
            redraw_on_topology_change=_coerce_bool(
                data.get("redraw_on_topology_change"), default=DEFAULT_REDRAW_ON_TOPOLOGY_CHANGE
            ),
            fade_transition_seconds=_coerce_fade_transition(
                data.get("fade_transition_seconds", DEFAULT_FADE_TRANSITION_SECONDS)
            ),
            excluded_paths=_coerce_excluded_source_paths(data.get("excluded_paths", [])),
            disabled_sources=_coerce_disabled_sources(data.get("disabled_sources", [])),
            desktop=str(data.get("desktop", "auto")),
            effect=effect,
            bar_color=bar_color,
            fit_mode=fit_mode,
            postcard_background=postcard_background,
            postcard_count=_coerce_photo_count(data.get("postcard_count", 4)),
            postcard_size=_coerce_photo_size(data.get("postcard_size", 0.5)),
            postcard_span=_coerce_bool(data.get("postcard_span", False)),
            postcard_tilt=_coerce_bool(data.get("postcard_tilt", True), default=True),
            polaroid_count=_coerce_photo_count(data.get("polaroid_count", 4)),
            polaroid_size=_coerce_photo_size(data.get("polaroid_size", 0.5)),
            polaroid_span=_coerce_bool(data.get("polaroid_span", False)),
            polaroid_tilt=_coerce_bool(data.get("polaroid_tilt", True), default=True),
            polaroid_background=polaroid_background,
            polaroid_spacing=_coerce_percent_fraction(
                data.get("polaroid_spacing", DEFAULT_POLAROID_SPACING),
                DEFAULT_POLAROID_SPACING,
            ),
            polaroid_overlap=_coerce_percent_fraction(
                data.get("polaroid_overlap", DEFAULT_POLAROID_OVERLAP),
                DEFAULT_POLAROID_OVERLAP,
            ),
            overlay_calendar_view=_coerce_overlay_calendar_view(
                data.get("overlay_calendar_view")
            ),
            pixabay_api_key=_coerce_pixabay_api_key(data.get("pixabay_api_key", "")),
            unsplash_api_key=_coerce_unsplash_api_key(data.get("unsplash_api_key", "")),
            flickr_api_key=_coerce_flickr_api_key(data.get("flickr_api_key", "")),
            immich_api_key=_coerce_immich_api_key(data.get("immich_api_key", "")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "interval_minutes": self.interval_minutes,
            "mode": self.mode,
            "recursive": self.recursive,
            "min_image_size": self.min_image_size,
            "ignore_hidden": self.ignore_hidden,
            "ignore_patterns": list(self.ignore_patterns),
            "image_types": list(self.image_types),
            "sequential": self.sequential,
            "match_orientation": self.match_orientation,
            "postcard_captions": self.postcard_captions,
            "polaroid_captions": self.polaroid_captions,
            "rotate_on_startup": self.rotate_on_startup,
            "night_black_screen": self.night_black_screen,
            "night_start": self.night_start,
            "night_end": self.night_end,
            "mirror_lockscreen": self.mirror_lockscreen,
            "suppress_process": self.suppress_process,
            "suppress_on_battery": self.suppress_on_battery,
            "suppress_remote_session": self.suppress_remote_session,
            "idle_only": self.idle_only,
            "idle_seconds": self.idle_seconds,
            "suppress_when_locked": self.suppress_when_locked,
            "excluded_images": list(self.excluded_images),
            "shared_folders": self.shared_folders,
            "monitor_folders": self.monitor_folders,
            "black_hotkey": self.black_hotkey,
            "next_hotkey": self.next_hotkey,
            "pause_hotkey": self.pause_hotkey,
            "previous_hotkey": self.previous_hotkey,
            "redraw_hotkey": self.redraw_hotkey,
            "post_switch_command": self.post_switch_command,
            "collage_count": self.collage_count,
            "startup_delay_minutes": self.startup_delay_minutes,
            "redraw_on_topology_change": self.redraw_on_topology_change,
            "fade_transition_seconds": self.fade_transition_seconds,
            "excluded_paths": list(self.excluded_paths),
            "disabled_sources": list(self.disabled_sources),
            "web_sources": [dict(entry) for entry in self.web_sources],
            "overlay_title": self.overlay_title,
            "overlay_artist": self.overlay_artist,
            "overlay_date": self.overlay_date,
            "overlay_calendar": self.overlay_calendar,
            "overlay_calendar_position": self.overlay_calendar_position,
            "no_draw_zones": [zone.to_dict() for zone in self.no_draw_zones],
            "desktop": self.desktop,
            "effect": self.effect,
            "bar_color": self.bar_color,
            "fit_mode": self.fit_mode,
            "postcard_background": self.postcard_background,
            "postcard_count": self.postcard_count,
            "postcard_size": self.postcard_size,
            "postcard_span": self.postcard_span,
            "postcard_tilt": self.postcard_tilt,
            "polaroid_count": self.polaroid_count,
            "polaroid_size": self.polaroid_size,
            "polaroid_span": self.polaroid_span,
            "polaroid_tilt": self.polaroid_tilt,
            "polaroid_background": self.polaroid_background,
            "polaroid_spacing": self.polaroid_spacing,
            "polaroid_overlap": self.polaroid_overlap,
            "overlay_calendar_view": self.overlay_calendar_view,
            "pixabay_api_key": self.pixabay_api_key,
            "unsplash_api_key": self.unsplash_api_key,
            "flickr_api_key": self.flickr_api_key,
            "immich_api_key": self.immich_api_key,
        }

    def folders_for_monitor(self, monitor_name: str) -> list[str]:
        folders = self.monitor_folders.get(monitor_name) or self.monitor_folders.get(str(monitor_name)) or []
        return folders or self.shared_folders

    @property
    def _disabled_source_keys(self) -> set[str]:
        return {_source_match_key(path) for path in self.disabled_sources}

    @property
    def enabled_shared_folders(self) -> list[str]:
        """Shared sources that are not disabled (disabled ones stay listed)."""
        disabled = self._disabled_source_keys
        return [folder for folder in self.shared_folders if _source_match_key(folder) not in disabled]

    @property
    def enabled_monitor_folders(self) -> dict[str, list[str]]:
        """Per-monitor explicit assignments with disabled sources removed."""
        disabled = self._disabled_source_keys
        return {
            monitor: [folder for folder in folders if _source_match_key(folder) not in disabled]
            for monitor, folders in self.monitor_folders.items()
        }

    def enabled_folders_for_monitor(self, monitor_name: str) -> list[str]:
        """Like ``folders_for_monitor``, skipping disabled sources.

        A monitor whose explicit assignment is entirely disabled falls back
        to the enabled shared sources, exactly like an unassigned monitor.
        """

        enabled = (
            self.enabled_monitor_folders.get(monitor_name)
            or self.enabled_monitor_folders.get(str(monitor_name))
            or []
        )
        return enabled or self.enabled_shared_folders


@dataclass(slots=True)
class Config:
    active_profile: str = "Default"
    profiles: dict[str, Profile] = field(default_factory=dict)
    working_directory: str | None = None
    # Optional proxy for web picture sources and Public Collections
    # downloads, in canonical ``http(s)://host:port`` form; empty = direct
    # connection. Application scope: shared by every profile.
    web_proxy: str = ""
    _loaded_working_directory: str | None = field(default=None, init=False, repr=False, compare=False)

    @classmethod
    def default(cls, folder: str | None = None) -> "Config":
        default_folder = folder
        if default_folder is None:
            pictures = Path.home() / "Pictures"
            default_folder = str(pictures) if pictures.exists() else ""
        profile = Profile(name="Default", shared_folders=[default_folder] if default_folder else [])
        return cls(active_profile="Default", profiles={"Default": profile})

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        # Accept a wrapped export document written over the config file by
        # mistake (e.g. `export config.json`); recover the inner config instead
        # of silently resetting to the defaults.
        if (
            isinstance(data, dict)
            and "format" in data
            and isinstance(data.get("config"), dict)
        ):
            data = data["config"]
        profiles_data = data.get("profiles") or {}
        if not isinstance(profiles_data, dict):
            return cls.default()
        profiles = {
            str(name): Profile.from_dict(str(name), pdata if isinstance(pdata, dict) else {})
            for name, pdata in profiles_data.items()
        }
        if not profiles:
            return cls.default()
        active = str(data.get("active_profile") or next(iter(profiles)))
        if active not in profiles:
            active = next(iter(profiles))
        working_directory_raw = data.get("working_directory")
        working_directory = (
            working_directory_raw.strip()
            if isinstance(working_directory_raw, str) and working_directory_raw.strip()
            else None
        )
        config = cls(
            active_profile=active,
            profiles=profiles,
            working_directory=working_directory,
            web_proxy=_coerce_web_proxy(data.get("web_proxy")),
        )
        config._loaded_working_directory = working_directory
        return config

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": CONFIG_VERSION,
            "active_profile": self.active_profile,
            "working_directory": self.working_directory,
            "web_proxy": self.web_proxy,
            "profiles": {name: profile.to_dict() for name, profile in self.profiles.items()},
        }

    def get_profile(self, name: str | None = None) -> Profile:
        profile_name = name or self.active_profile
        try:
            return self.profiles[profile_name]
        except KeyError as exc:
            raise KeyError(f"No profile named {profile_name!r}. Available: {', '.join(sorted(self.profiles))}") from exc


def load_config(path: Path | None = None, create: bool = True) -> Config:
    path = path or config_file()
    if not path.exists():
        cfg = Config.default()
        if create:
            save_config(cfg, path)
        return cfg
    data = locked_read_json(path)
    return Config.from_dict(data)


def save_config(config: Config, path: Path | None = None) -> Path:
    path = path or config_file()
    xdg_config_dir().mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked_file(lock_path_for(path)):
        current: Config | None = None
        if path.exists():
            try:
                current = Config.from_dict(read_json_unlocked(path))
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                current = None
        if current is not None and config.working_directory == config._loaded_working_directory:
            # Profile editors can remain open while a working-folder migration runs.
            # Preserve a newer committed folder unless this caller deliberately changed it.
            config.working_directory = current.working_directory
        atomic_write_json_unlocked(path, config.to_dict())
        config._loaded_working_directory = config.working_directory
    return path


_UNSET = object()


def replace_working_directory(
    working_directory: str | None,
    *,
    expected: str | None | object = _UNSET,
    path: Path | None = None,
    validate: Callable[[Config], None] | None = None,
) -> tuple[Config, str | None]:
    """Atomically replace only the working-folder setting on the freshest config."""

    path = path or config_file()
    xdg_config_dir().mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked_file(lock_path_for(path)):
        current = Config.from_dict(read_json_unlocked(path)) if path.exists() else Config.default()
        previous = current.working_directory
        if expected is not _UNSET and previous != expected:
            raise RuntimeError("working directory changed concurrently; migration was not activated")
        if validate is not None:
            validate(current)
        current.working_directory = working_directory
        atomic_write_json_unlocked(path, current.to_dict())
        current._loaded_working_directory = working_directory
    return current, previous


def ensure_config(folder: str | None = None) -> Path:
    path = config_file()
    if not path.exists():
        save_config(Config.default(folder=folder), path)
    elif folder:
        cfg = load_config(path)
        prof = cfg.get_profile()
        if folder not in prof.shared_folders:
            prof.shared_folders.append(folder)
            save_config(cfg, path)
    return path
