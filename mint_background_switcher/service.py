"""Core wallpaper switching service functions."""

from __future__ import annotations

import os
import random
import secrets
import shlex
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .availability import (
    RECURSIVE_PROBE_TIMEOUT_SECONDS,
    CollectionUnavailableError,
    probe_folders,
)
from .config import (
    MAX_DISABLED_SOURCES,
    MAX_EXCLUDED_IMAGES,
    MAX_EXCLUDED_SOURCE_PATHS,
    MAX_EXCLUDED_SOURCE_PATH_LENGTH,
    Config,
    Profile,
    _coerce_pixabay_api_key,
    _coerce_unsplash_api_key,
    _coerce_flickr_api_key,
    _coerce_immich_api_key,
    config_file,
    in_night_window,
    load_config,
)
from .desktop import DesktopSetter, background_snapshot_path, read_background
from .images import (
    ImageDecodeError,
    apply_effect,
    compose_black,
    compose_collage,
    compose_montage,
    compose_per_monitor,
    compose_polaroid,
    compose_postcard,
    compose_solid_color,
    compose_span,
    image_orientation,
    is_usable_image,
    parse_solid_color,
    scan_images,
)
from .library_index import IndexSnapshot, LibraryIndex, LibrarySelection, orientation_matches, root_availability_state
from .monitor import Monitor, detect_monitors, monitor_orientation, topology_fingerprint
from .overlays import (
    OverlayPanel,
    apply_overlays,
    overlays_enabled,
    panel_for_span,
    panels_for_monitors,
)
from .paths import generated_wallpaper_path
from .run_conditions import active_run_conditions
from .sources import (
    MAX_WEB_SOURCES,
    WEB_FEED_TYPE,
    WEB_FLICKR_TYPE,
    WEB_IMMICH_TYPE,
    WEB_PIXABAY_TYPE,
    WEB_SOURCE_TYPE,
    WEB_UNSPLASH_TYPE,
    WEB_WALLHAVEN_TYPE,
    WebSourceCancelled,
    WebSourceStatus,
    build_flickr_search_url,
    build_immich_search_url,
    build_pixabay_search_url,
    build_unsplash_search_url,
    build_wallhaven_search_url,
    flickr_search_field_errors,
    immich_search_field_errors,
    normalize_web_proxy,
    pixabay_search_field_errors,
    refresh_web_sources,
    unsplash_search_field_errors,
    validate_web_url,
    wallhaven_search_field_errors,
    web_source_cache_dir,
)
from .state import (
    WALLPAPER_HISTORY_LIMIT,
    RuntimeState,
    draw_many,
    load_state,
    load_state_unlocked,
    state_transaction,
)
from .storage import atomic_write_json_unlocked, locked_file, lock_path_for, read_json_unlocked
from .working_storage import ensure_configured_working_directory


@dataclass(slots=True)
class SwitchResult:
    profile: str
    wallpaper: Path | None
    images: list[str]
    monitors: list[Monitor]
    applied: bool
    action: str
    lockscreen_note: str = ""
    web_sources: list[dict[str, str]] = field(default_factory=list)
    overlay_note: str = ""
    post_switch_note: str = ""
    shuffle_note: str = ""
    # One-line report of enabled local sources that are currently missing or
    # unreadable (temporary-unavailability handling); empty when everything
    # the profile uses is reachable.
    source_note: str = ""
    # Human-readable summary of what restore-background put back (the
    # recorded file or solid color); wallpaper is None for color restores.
    restore_note: str = ""


# The post-switch command runs synchronously after a new wallpaper is applied;
# a bounded timeout keeps a wedged command from stalling the background loop.
POST_SWITCH_TIMEOUT_SECONDS = 30

# How often the background loop wakes from its long sleep to check whether the
# connected monitor layout changed (topology-change refresh). A plugged or
# unplugged monitor is therefore re-drawn within at most this many seconds.
TOPOLOGY_POLL_SECONDS = 30.0


class SwitchCancelled(RuntimeError):
    """Raised when a background rotation is cancelled before desktop activation."""


class ShuffleNotApplicableError(RuntimeError):
    """Raised when shuffling is requested for a profile that is not in Per-monitor layout."""


class NoShufflableMonitorsError(RuntimeError):
    """Raised when a profile's per-monitor assignments are too small to shuffle."""


class NoPreviousWallpaperError(RuntimeError):
    """Raised when "previous" is requested but no earlier wallpaper is recorded."""


class NoCurrentWallpaperError(RuntimeError):
    """Raised when "redraw-current" is requested but nothing applicable is recorded."""


class NoRestorableBackgroundError(RuntimeError):
    """Raised when restore-background is requested but no pre-MBS background was recorded."""


class RestorableBackgroundMissingError(RuntimeError):
    """Raised when the recorded background file no longer exists."""


class RestorableBackgroundMismatchError(RuntimeError):
    """Raised when the recorded background was set on a different desktop backend."""


def current_source_images() -> list[Path]:
    """Return the unique local source paths used by the current wallpaper.

    This is a read-only snapshot of runtime state. Paths are made absolute without
    requiring the source files to still be mounted or present.
    """

    images: list[Path] = []
    seen: set[str] = set()
    for raw_path in load_state().last_images:
        if not raw_path.strip():
            continue
        try:
            image = Path(os.path.abspath(Path(raw_path).expanduser()))
        except (OSError, RuntimeError):
            continue
        key = os.fspath(image)
        if key not in seen:
            seen.add(key)
            images.append(image)
    return images


def _normalized_exclusion_path(raw: object) -> str:
    """Absolute form of a never-show-again entry, or raise when unusable."""
    candidate = str(raw or "").strip()
    if not candidate or any(ch in candidate for ch in "\r\n\t"):
        raise ValueError("picture path is empty or contains a line break")
    return os.path.abspath(os.path.expanduser(candidate))


def _exclusion_match_set(profile: Profile) -> frozenset[str]:
    """Every path form that satisfies a saved never-show-again entry.

    Entries are stored as the absolute path captured at exclusion time, but
    pool paths may be the resolved realpath (dry-run scan) or a plain abspath
    (library index), so matching accepts the stored, abspath, and resolved
    forms of each entry.
    """
    if not profile.excluded_images:
        return frozenset()
    matches: set[str] = set()
    for raw in profile.excluded_images:
        matches.add(raw)
        try:
            expanded = os.path.expanduser(raw)
            matches.add(os.path.abspath(expanded))
            matches.add(str(Path(expanded).resolve(strict=False)))
        except (OSError, RuntimeError, ValueError):
            continue
    return frozenset(matches)


def _mutate_profile(profile_name: str | None, mutate: Callable[[Profile], Any]) -> Any:
    """Apply one change to the profile in the freshest saved config."""
    path = config_file()
    with locked_file(lock_path_for(path)):
        config = Config.from_dict(read_json_unlocked(path)) if path.exists() else Config.default()
        profile = config.get_profile(profile_name)
        result = mutate(profile)
        atomic_write_json_unlocked(path, config.to_dict())
    return result


def _mutate_excluded_images(profile_name: str | None, mutate: Callable[[Profile], list[str]]) -> list[str]:
    """Apply one never-show-again change to the freshest saved config."""
    return _mutate_profile(profile_name, mutate)


def get_excluded_images(profile_name: str | None = None) -> list[str]:
    """Return the profile's never-show-again list (read-only)."""
    return list(load_config(create=False).get_profile(profile_name).excluded_images)


def excluded_path_set(profile_name: str | None = None) -> frozenset[str]:
    """All path forms matched by the profile's never-show-again entries."""
    return _exclusion_match_set(load_config(create=False).get_profile(profile_name))


def add_excluded_images(profile_name: str | None, raw_paths: Iterable[str]) -> list[str]:
    """Add pictures to the profile's never-show-again list.

    Returns the entries actually added. Paths are normalized to absolute
    form; duplicates are dropped and the list is capped at the config limit.
    """

    def _add(profile: Profile) -> list[str]:
        added: list[str] = []
        for raw in raw_paths:
            if len(profile.excluded_images) >= MAX_EXCLUDED_IMAGES:
                break
            normalized = _normalized_exclusion_path(raw)
            if normalized in profile.excluded_images:
                continue
            profile.excluded_images.append(normalized)
            added.append(normalized)
        return added

    return _mutate_excluded_images(profile_name, _add)


def remove_excluded_images(profile_name: str | None, raw_paths: Iterable[str]) -> list[str]:
    """Remove pictures from the profile's never-show-again list.

    Returns the entries actually removed.
    """

    def _remove(profile: Profile) -> list[str]:
        targets = {_normalized_exclusion_path(raw) for raw in raw_paths}
        removed = [path for path in profile.excluded_images if path in targets]
        profile.excluded_images = [path for path in profile.excluded_images if path not in targets]
        return removed

    return _mutate_excluded_images(profile_name, _remove)


def clear_excluded_images(profile_name: str | None) -> int:
    """Empty the profile's never-show-again list; return how many entries left."""

    def _clear(profile: Profile) -> list[str]:
        removed = list(profile.excluded_images)
        profile.excluded_images = []
        return removed

    return len(_mutate_excluded_images(profile_name, _clear))


def _normalized_source_path(raw: object, *, label: str = "excluded path") -> str:
    """Absolute normalized form of a source path, or raise when unusable.

    Relative entries are rejected rather than reinterpreted against the caller's
    working directory: a source path must mean the same thing in the CLI, the
    Settings window, and the saved config.
    """
    candidate = str(raw or "").strip()
    if not candidate or any(ch in candidate for ch in "\r\n\t"):
        raise ValueError(f"{label} is empty or contains a line break")
    expanded = os.path.expanduser(candidate)
    if not os.path.isabs(expanded):
        raise ValueError(f"{label} must be absolute (start with / or ~): {candidate}")
    return os.path.normpath(expanded)


def list_excluded_source_paths(profile_name: str | None = None) -> list[str]:
    """Return the profile's excluded source paths (read-only)."""
    return list(load_config(create=False).get_profile(profile_name).excluded_paths)


def add_excluded_source_paths(profile_name: str | None, raw_paths: Iterable[str]) -> list[str]:
    """Add folders/files to the profile's excluded source paths.

    Returns the entries actually added. Paths are normalized to absolute form;
    duplicates are dropped and the list is capped at the config limit.
    """

    def _add(profile: Profile) -> list[str]:
        added: list[str] = []
        for raw in raw_paths:
            if len(profile.excluded_paths) >= MAX_EXCLUDED_SOURCE_PATHS:
                break
            normalized = _normalized_source_path(raw)
            if len(normalized) > MAX_EXCLUDED_SOURCE_PATH_LENGTH:
                raise ValueError(
                    f"Each excluded path can be at most {MAX_EXCLUDED_SOURCE_PATH_LENGTH} characters: {normalized}"
                )
            if normalized in profile.excluded_paths:
                continue
            profile.excluded_paths.append(normalized)
            added.append(normalized)
        return added

    return _mutate_profile(profile_name, _add)


def remove_excluded_source_paths(profile_name: str | None, raw_paths: Iterable[str]) -> list[str]:
    """Remove folders/files from the profile's excluded source paths.

    Returns the entries actually removed; names that are not excluded are
    ignored (an idempotent remove is not an error).
    """

    def _remove(profile: Profile) -> list[str]:
        targets = {_normalized_source_path(raw) for raw in raw_paths}
        removed = [path for path in profile.excluded_paths if path in targets]
        profile.excluded_paths = [path for path in profile.excluded_paths if path not in targets]
        return removed

    return _mutate_profile(profile_name, _remove)


def list_shared_sources(profile_name: str | None = None) -> list[dict[str, object]]:
    """The profile's shared sources (folders and single pictures), their
    enabled state, and whether each one is currently reachable. Read-only: a
    disabled source is still listed, with ``enabled: false``; an unavailable
    source (missing or unreadable) is listed with ``available: false``."""
    profile = load_config(create=False).get_profile(profile_name)
    enabled = set(profile.enabled_shared_folders)
    return [
        {
            "source": source,
            "enabled": source in enabled,
            "available": root_availability_state(source) == "available",
        }
        for source in profile.shared_folders
    ]


def set_source_disabled(profile_name: str | None, raw_path: str, *, disabled: bool) -> str:
    """Temporarily disable (or re-enable) one of the profile's sources.

    The source must already be in the profile: a shared source or a
    monitor-specific assignment. The folder/picture stays listed in the
    profile; only its participation in rotation changes. Returns the
    normalized path that was set.
    """

    def _set(profile: Profile) -> str:
        normalized = _normalized_source_path(raw_path, label="source")
        listed = set()
        for source in [
            *profile.shared_folders,
            *[folder for folders in profile.monitor_folders.values() for folder in folders],
        ]:
            try:
                listed.add(_normalized_source_path(source, label="source"))
            except ValueError:
                # A malformed (e.g. relative) entry stays unmatched instead of
                # failing every disable/enable call in the profile.
                continue
        if normalized not in listed:
            raise ValueError(
                f"not a source in the profile: {normalized} "
                "(add it to the shared sources or a monitor assignment first)"
            )
        current = {_normalized_source_path(p, label="source") for p in profile.disabled_sources}
        if disabled:
            if normalized in current:
                return normalized
            if len(profile.disabled_sources) >= MAX_DISABLED_SOURCES:
                raise ValueError(f"at most {MAX_DISABLED_SOURCES} sources can be disabled")
            profile.disabled_sources.append(normalized)
        else:
            profile.disabled_sources = [
                path
                for path in profile.disabled_sources
                if _normalized_source_path(path, label="source") != normalized
            ]
        return normalized

    return _mutate_profile(profile_name, _set)


def _web_sources_pool_folders(
    profile: Profile,
    working_directory: Path,
    *,
    dry_run: bool,
    cancelled: Callable[[], bool] | None,
    proxy: str = "",
) -> tuple[list[str], list[WebSourceStatus]]:
    """Resolve the profile's web sources to a cache folder for the rotation pool.

    Web sources are fail-open: refresh failures are recorded per source and
    simply produce no images from that source this switch. A dry run reports
    cache state without any network access.
    """
    if not profile.web_sources:
        return [], []
    try:
        statuses = refresh_web_sources(
            profile,
            working_directory,
            dry_run=dry_run,
            cancelled=cancelled,
            proxy=proxy,
        )
    except WebSourceCancelled as exc:
        raise SwitchCancelled(str(exc)) from exc
    cache_dir = web_source_cache_dir(working_directory)
    try:
        has_files = any(entry.is_file() for entry in cache_dir.iterdir())
    except OSError:
        has_files = False
    return ([str(cache_dir)] if has_files else []), statuses


def list_web_sources(profile_name: str | None = None) -> list[dict[str, str]]:
    """Return the profile's web source entries (read-only)."""
    return [dict(entry) for entry in load_config(create=False).get_profile(profile_name).web_sources]


def add_web_source(profile_name: str | None, raw_url: str, *, feed: bool = False) -> list[dict[str, str]]:
    """Add one web source (direct image URL or RSS/Atom feed URL) to a profile."""
    url = validate_web_url(raw_url)
    if url is None:
        kind = "RSS/Atom feed" if feed else "direct image"
        raise ValueError(f"not a valid {kind} URL (use http:// or https://): {raw_url!r}")
    kind = WEB_FEED_TYPE if feed else WEB_SOURCE_TYPE

    def _add(profile: Profile) -> list[dict[str, str]]:
        for entry in profile.web_sources:
            if entry["url"] == url:
                raise ValueError(f"already listed: {url}")
        if len(profile.web_sources) >= MAX_WEB_SOURCES:
            raise ValueError(f"a profile can list at most {MAX_WEB_SOURCES} web sources")
        profile.web_sources = [*profile.web_sources, {"type": kind, "url": url}]
        return [dict(entry) for entry in profile.web_sources]

    return _mutate_profile(profile_name, _add)


def add_wallhaven_search(
    profile_name: str | None,
    q: str = "",
    atleast: str = "",
    colors: str = "",
    sorting: str = "",
) -> list[dict[str, str]]:
    """Add one Wallhaven search (keyless public image search) to a profile."""
    url = build_wallhaven_search_url(q=q, atleast=atleast, colors=colors, sorting=sorting)
    if url is None:
        raise ValueError(
            "; ".join(wallhaven_search_field_errors(q, atleast, colors, sorting))
            or "not a valid Wallhaven search"
        )

    def _add(profile: Profile) -> list[dict[str, str]]:
        for entry in profile.web_sources:
            if entry["url"] == url:
                raise ValueError(f"already listed: {url}")
        if len(profile.web_sources) >= MAX_WEB_SOURCES:
            raise ValueError(f"a profile can list at most {MAX_WEB_SOURCES} web sources")
        profile.web_sources = [*profile.web_sources, {"type": WEB_WALLHAVEN_TYPE, "url": url}]
        return [dict(entry) for entry in profile.web_sources]

    return _mutate_profile(profile_name, _add)


def add_pixabay_search(
    profile_name: str | None,
    q: str = "",
    orientation: str = "",
    category: str = "",
    min_width: str = "",
    order: str = "",
) -> list[dict[str, str]]:
    """Add one Pixabay search (free API key on the profile) to a profile.

    The stored URL never carries the API key: it is appended to the listing
    request from the profile's ``pixabay_api_key`` at refresh time.
    """
    url = build_pixabay_search_url(
        q=q, orientation=orientation, category=category, min_width=min_width, order=order
    )
    if url is None:
        raise ValueError(
            "; ".join(
                pixabay_search_field_errors(q, orientation, category, min_width, order)
            )
            or "not a valid Pixabay search"
        )

    def _add(profile: Profile) -> list[dict[str, str]]:
        for entry in profile.web_sources:
            if entry["url"] == url:
                raise ValueError(f"already listed: {url}")
        if len(profile.web_sources) >= MAX_WEB_SOURCES:
            raise ValueError(f"a profile can list at most {MAX_WEB_SOURCES} web sources")
        profile.web_sources = [*profile.web_sources, {"type": WEB_PIXABAY_TYPE, "url": url}]
        return [dict(entry) for entry in profile.web_sources]

    return _mutate_profile(profile_name, _add)


def set_pixabay_api_key(profile_name: str | None, raw_key: str) -> str:
    """Store the profile's Pixabay API key ("" clears it).

    Returns the coerced key that was saved ("" when cleared or unusable).
    The key is never echoed by CLI output.
    """
    saved = _coerce_pixabay_api_key(raw_key)

    def _set(profile: Profile) -> str:
        profile.pixabay_api_key = saved
        return saved

    return _mutate_profile(profile_name, _set)


def add_unsplash_search(
    profile_name: str | None,
    q: str = "",
    orientation: str = "",
    min_width: str = "",
    order: str = "",
) -> list[dict[str, str]]:
    """Add one Unsplash search (free API key on the profile) to a profile.

    The stored URL never carries the API key: it is sent as an
    ``Authorization: Client-ID <key>`` header on the listing request from
    the profile's ``unsplash_api_key`` at refresh time.
    """
    url = build_unsplash_search_url(q=q, orientation=orientation, min_width=min_width, order=order)
    if url is None:
        raise ValueError(
            "; ".join(unsplash_search_field_errors(q, orientation, min_width, order))
            or "not a valid Unsplash search"
        )

    def _add(profile: Profile) -> list[dict[str, str]]:
        for entry in profile.web_sources:
            if entry["url"] == url:
                raise ValueError(f"already listed: {url}")
        if len(profile.web_sources) >= MAX_WEB_SOURCES:
            raise ValueError(f"a profile can list at most {MAX_WEB_SOURCES} web sources")
        profile.web_sources = [*profile.web_sources, {"type": WEB_UNSPLASH_TYPE, "url": url}]
        return [dict(entry) for entry in profile.web_sources]

    return _mutate_profile(profile_name, _add)


def set_unsplash_api_key(profile_name: str | None, raw_key: str) -> str:
    """Store the profile's Unsplash API key ("" clears it).

    Returns the coerced key that was saved ("" when cleared or unusable).
    The key is never echoed by CLI output.
    """
    saved = _coerce_unsplash_api_key(raw_key)

    def _set(profile: Profile) -> str:
        profile.unsplash_api_key = saved
        return saved

    return _mutate_profile(profile_name, _set)


def add_flickr_search(profile_name: str | None, q: str = "", sort: str = "") -> list[dict[str, str]]:
    """Add one Flickr search (free API key on the profile) to a profile.

    The stored URL never carries the API key: it is appended to the listing
    request from the profile's ``flickr_api_key`` at refresh time.
    """
    url = build_flickr_search_url(q=q, sort=sort)
    if url is None:
        raise ValueError(
            "; ".join(flickr_search_field_errors(q, sort)) or "not a valid Flickr search"
        )

    def _add(profile: Profile) -> list[dict[str, str]]:
        for entry in profile.web_sources:
            if entry["url"] == url:
                raise ValueError(f"already listed: {url}")
        if len(profile.web_sources) >= MAX_WEB_SOURCES:
            raise ValueError(f"a profile can list at most {MAX_WEB_SOURCES} web sources")
        profile.web_sources = [*profile.web_sources, {"type": WEB_FLICKR_TYPE, "url": url}]
        return [dict(entry) for entry in profile.web_sources]

    return _mutate_profile(profile_name, _add)


def set_flickr_api_key(profile_name: str | None, raw_key: str) -> str:
    """Store the profile's Flickr API key ("" clears it).

    Returns the coerced key that was saved ("" when cleared or unusable).
    The key is never echoed by CLI output.
    """
    saved = _coerce_flickr_api_key(raw_key)

    def _set(profile: Profile) -> str:
        profile.flickr_api_key = saved
        return saved

    return _mutate_profile(profile_name, _set)


def add_immich_search(
    profile_name: str | None,
    server: str = "",
    order: str = "desc",
    favorites: bool = False,
) -> list[dict[str, str]]:
    """Add one Immich search (per-profile API key) to a profile.

    ``server`` is the Immich server address (for example
    ``http://localhost:2283``); the fixed ``/api/search/metadata`` endpoint
    is appended. The stored URL never carries the API key: it is sent as an
    ``x-api-key`` header from the profile's ``immich_api_key`` at refresh
    time.
    """
    url = build_immich_search_url(server, order=order, favorites=favorites)
    if url is None:
        raise ValueError(
            "; ".join(immich_search_field_errors(server, order, favorites))
            or "not a valid Immich search"
        )

    def _add(profile: Profile) -> list[dict[str, str]]:
        for entry in profile.web_sources:
            if entry["url"] == url:
                raise ValueError(f"already listed: {url}")
        if len(profile.web_sources) >= MAX_WEB_SOURCES:
            raise ValueError(f"a profile can list at most {MAX_WEB_SOURCES} web sources")
        profile.web_sources = [*profile.web_sources, {"type": WEB_IMMICH_TYPE, "url": url}]
        return [dict(entry) for entry in profile.web_sources]

    return _mutate_profile(profile_name, _add)


def set_immich_api_key(profile_name: str | None, raw_key: str) -> str:
    """Store the profile's Immich API key ("" clears it).

    Returns the coerced key that was saved ("" when cleared or unusable).
    The key is never echoed by CLI output.
    """
    saved = _coerce_immich_api_key(raw_key)

    def _set(profile: Profile) -> str:
        profile.immich_api_key = saved
        return saved

    return _mutate_profile(profile_name, _set)


def remove_web_source(profile_name: str | None, raw_url: str) -> list[dict[str, str]]:
    """Remove one web source (direct image URL or RSS/Atom feed) from a profile."""
    url = validate_web_url(raw_url)
    if url is None:
        raise ValueError(f"not a valid web source URL (use http:// or https://): {raw_url!r}")

    def _remove(profile: Profile) -> list[dict[str, str]]:
        if not any(entry["url"] == url for entry in profile.web_sources):
            raise ValueError(f"not listed in this profile: {url}")
        profile.web_sources = [entry for entry in profile.web_sources if entry["url"] != url]
        return [dict(entry) for entry in profile.web_sources]

    return _mutate_profile(profile_name, _remove)


def get_web_proxy() -> str:
    """The normalized web proxy setting (empty = direct connection)."""
    return load_config(create=False).web_proxy


def set_web_proxy(raw: str) -> str:
    """Set the web proxy for every profile's web downloads.

    ``raw`` is ``host:port`` or ``http(s)://host:port``; the empty string
    (or whitespace) clears the proxy and restores a direct connection.
    Returns the normalized value that was saved.
    """
    normalized = normalize_web_proxy(raw)
    if normalized is None:
        raise ValueError(
            "not a valid proxy (use host:port or http://host:port, port 1-65535): "
            f"{raw!r}"
        )

    def _set(config: Config) -> str:
        config.web_proxy = normalized
        return normalized

    path = config_file()
    with locked_file(lock_path_for(path)):
        config = Config.from_dict(read_json_unlocked(path)) if path.exists() else Config.default()
        result = _set(config)
        atomic_write_json_unlocked(path, config.to_dict())
    return result


def refresh_web_sources_now(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> list[WebSourceStatus]:
    """Resolve the profile's web sources to cached files now.

    A non-dry run forces a re-download (ignoring the 24-hour window) so the
    command works as "get the latest pictures now". A dry run reports which
    sources have a cached copy without touching the network.
    """
    config = load_config(create=False)
    profile = config.get_profile(profile_name)
    if not profile.web_sources:
        return []
    working_directory = ensure_configured_working_directory(config)
    return refresh_web_sources(
        profile,
        working_directory,
        dry_run=dry_run,
        force_refresh=not dry_run,
        cancelled=cancelled,
        proxy=config.web_proxy,
    )


def exclude_current_images(
    profile_name: str | None = None,
    paths: Sequence[str | Path] | None = None,
) -> list[str]:
    """Exclude the current wallpaper's source pictures from future rotation.

    With no explicit paths, the sources recorded for the currently applied
    wallpaper are used, so multi-picture layouts exclude every picture that
    is currently on screen.
    """
    if paths is None:
        paths = [str(image) for image in current_source_images()]
    sources = [str(path) for path in paths]
    if not sources:
        return []
    return add_excluded_images(profile_name, sources)


def _cancel_if_requested(cancelled: Callable[[], bool] | None) -> None:
    if cancelled is not None and cancelled():
        raise SwitchCancelled("wallpaper rotation was cancelled")


def _profile_bucket(profile: Profile, suffix: str) -> str:
    return f"profile:{profile.name}:{suffix}"


def _orientation_requirements(
    profile: Profile,
    monitors: list[Monitor],
    mode: str,
) -> tuple[str | None, ...] | None:
    """Per-slot monitor orientations for one rotation, or None when matching does not apply.

    Orientation matching only shapes layouts where one picture fills each
    wallpaper slot (shared, same, span, per-monitor); multi-picture layouts
    (montage, collage, postcard, polaroid) stay unfiltered. For a single shared
    picture it applies only when every monitor shares one non-square
    orientation.
    """
    if not profile.match_orientation:
        return None
    if mode in ("montage", "collage", "postcard", "polaroid"):
        return None
    if mode in ("shared", "per-monitor"):
        return tuple(monitor_orientation(monitor) for monitor in monitors)
    if mode in ("same", "span"):
        orientations = {monitor_orientation(monitor) for monitor in monitors}
        if orientations in ({"landscape"}, {"portrait"}):
            return (orientations.pop(),)
    return None


def _draw_usable_many(
    state: RuntimeState,
    bucket: str,
    pool: list[str],
    count: int,
    *,
    rng: random.Random | None,
    sequential: bool = False,
) -> list[str]:
    """Draw images while discarding selected files that Pillow cannot decode."""

    candidates = list(pool)
    selected: list[str] = []
    while candidates and len(selected) < count:
        batch = draw_many(state, bucket, candidates, count - len(selected), rng=rng, sequential=sequential)
        if not batch:
            break
        for image in batch:
            if is_usable_image(image):
                selected.append(image)
            else:
                candidates = [candidate for candidate in candidates if candidate != image]
            if len(selected) >= count:
                break
    return selected


@dataclass(slots=True)
class _ImagePool:
    paths: list[str] | None = None
    index: LibraryIndex | None = None
    snapshot: IndexSnapshot | None = None
    selection: LibrarySelection | None = None
    excluded: frozenset[str] = frozenset()

    @property
    def empty(self) -> bool:
        if self.paths is not None:
            return not self.paths
        if self.snapshot is None:
            return True
        if self.index is None or not self.excluded:
            return self.snapshot.image_count <= 0
        return self.index.available_count(self.snapshot.signature, self.excluded) == 0


def _load_image_pool(
    folders: list[str],
    recursive: bool,
    *,
    dry_run: bool,
    index: LibraryIndex | None,
    selection: LibrarySelection | None,
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int, str], None] | None,
    min_image_size: int = 0,
    ignore_hidden: bool = False,
    ignore_patterns: Iterable[str] = (),
    image_types: Iterable[str] = (),
    excluded: frozenset[str] = frozenset(),
    excluded_source_paths: Iterable[str] = (),
) -> _ImagePool:
    if dry_run:
        paths = scan_images(
            folders,
            recursive,
            min_image_size,
            ignore_hidden,
            ignore_patterns,
            image_types,
            excluded_source_paths,
        )
        if excluded:
            paths = [path for path in paths if path not in excluded]
        return _ImagePool(paths=paths, excluded=excluded)
    if index is None:  # pragma: no cover - guarded by switch setup
        raise RuntimeError("live wallpaper rotation requires an image index")
    snapshot = index.ensure(
        folders,
        recursive=recursive,
        min_image_size=min_image_size,
        ignore_hidden=ignore_hidden,
        ignore_patterns=ignore_patterns,
        image_types=image_types,
        excluded_paths=excluded_source_paths,
        cancelled=cancelled,
        progress=progress,
    )
    return _ImagePool(index=index, snapshot=snapshot, selection=selection, excluded=excluded)


def _draw_oriented_from_list(
    state: RuntimeState,
    bucket: str,
    paths: list[str],
    orientations: Sequence[str | None],
    *,
    rng: random.Random | None,
    sequential: bool = False,
) -> list[str]:
    """Dry-run selection that prefers each slot's monitor orientation.

    Mirrors the no-repeat pool order of ``draw_many`` (sequential folder order or a
    random shuffle) so the preview matches the live rotation, but within that order
    it prefers a picture whose orientation matches the slot's monitor orientation.
    A monitor with no matching picture available falls back to whatever remains, so
    rotation never blocks on shape alone.
    """
    random_source = rng or random.SystemRandom()
    pool_set = {str(Path(p).expanduser().resolve()) for p in paths}
    available = [p for p in state.remaining.get(bucket, []) if p in pool_set]
    fresh = not available
    if fresh:
        available = sorted(pool_set)
    if sequential:
        available.sort()
    elif fresh:
        random_source.shuffle(available)

    orientation_by_path: dict[str, str] = {}

    def orientation_of(path: str) -> str:
        orientation = orientation_by_path.get(path)
        if orientation is None:
            orientation = image_orientation(path)
            orientation_by_path[path] = orientation
        return orientation

    if not pool_set or not orientations:
        return []
    selected: list[str] = []
    selected_set: set[str] = set()
    for required in orientations:
        if not available:
            # Cycle wrap: when fewer pictures than slots remain, reuse pictures
            # exactly like draw_many, so rotation never stops on pool size.
            pool_full = [p for p in pool_set if p not in selected_set] or list(pool_set)
            if sequential:
                pool_full.sort()
            else:
                random_source.shuffle(pool_full)
            available = pool_full
        chosen = None
        for path in available:
            if orientation_matches(required, orientation_of(path)):
                chosen = path
                break
        if chosen is None:
            # No matching picture: consume the same position draw_many would so
            # leftovers stay interchangeable with ordinary draws.
            chosen = available[0] if sequential else available[-1]
        available.remove(chosen)
        selected.append(chosen)
        selected_set.add(chosen)
    state.remaining[bucket] = available
    return selected


def _draw_from_pool(
    state: RuntimeState,
    pool: _ImagePool,
    bucket: str,
    count: int,
    *,
    rng: random.Random | None,
    require_usable: bool = False,
    sequential: bool = False,
    orientations: Sequence[str | None] | None = None,
) -> list[str]:
    oriented: tuple[str | None, ...] | None
    if orientations is not None and len(orientations) == count:
        oriented = tuple(orientations)
    else:
        oriented = None
    if pool.paths is not None:
        if oriented is not None:
            return _draw_oriented_from_list(
                state,
                bucket,
                pool.paths,
                orientations,
                rng=rng,
                sequential=sequential,
            )
        if require_usable:
            return _draw_usable_many(state, bucket, pool.paths, count, rng=rng, sequential=sequential)
        return draw_many(state, bucket, pool.paths, count, rng=rng, sequential=sequential)
    if pool.index is None or pool.snapshot is None:
        return []

    selected: list[str] = []
    while len(selected) < count:
        selector = pool.selection or pool.index
        batch = selector.draw(
            pool.snapshot.signature,
            bucket,
            count - len(selected),
            rng=rng,
            sequential=sequential,
            orientations=oriented[len(selected) :] if oriented is not None else None,
        )
        if not batch:
            break
        if not require_usable:
            selected.extend(batch)
            break
        valid_in_batch = 0
        for image in batch:
            if is_usable_image(image):
                selected.append(image)
                valid_in_batch += 1
            else:
                selector.discard(pool.snapshot.signature, image)
            if len(selected) >= count:
                break
        if valid_in_batch == 0:
            continue

    # Every entry in RuntimeState.remaining belongs to the pre-SQLite path-pool
    # implementation. The first indexed live draw completes that migration globally.
    state.remaining.clear()
    return selected


def _discard_from_pool(pool: _ImagePool, path: str) -> None:
    """Discard one source that failed during actual pixel decoding."""

    if pool.paths is not None:
        pool.paths = [candidate for candidate in pool.paths if candidate != path]
        return
    if pool.snapshot is None:
        return
    selector = pool.selection or pool.index
    if selector is not None:
        selector.discard(pool.snapshot.signature, path)


def _draw_one_from_pool(
    state: RuntimeState,
    pool: _ImagePool,
    bucket: str,
    *,
    rng: random.Random | None,
    sequential: bool = False,
    orientation: str | None = None,
) -> str:
    selected = _draw_from_pool(
        state,
        pool,
        bucket,
        1,
        rng=rng,
        sequential=sequential,
        orientations=(orientation,) if orientation is not None else None,
    )
    if not selected:
        raise ValueError(f"No images available for bucket {bucket}")
    return selected[0]


def _next_wallpaper_path(
    profile: Profile,
    state: RuntimeState,
    *,
    dry_run: bool,
    working_directory: Path,
) -> tuple[Path, int | None]:
    """Return an off-screen output path and the live slot to save after a successful apply.

    Live rotations alternate between two active files so the desktop never watches the
    currently displayed image being overwritten. Dry-runs write to their own preview
    file instead of touching either live file.
    """
    if dry_run:
        return generated_wallpaper_path(profile.name, suffix="dry-run", base_dir=working_directory), None
    slot = (state.wallpaper_slot + 1) % 2
    return generated_wallpaper_path(profile.name, suffix=f"active-{slot}", base_dir=working_directory), slot


def _previous_wallpaper_path(
    profile_name: str,
    index: int,
    working_directory: Path,
) -> Path:
    """The stable snapshot file holding the profile's index-th previous wallpaper (0 = most recent)."""

    return generated_wallpaper_path(profile_name, suffix=f"prev-{index}", base_dir=working_directory)


def _push_previous_history(
    state: RuntimeState,
    working_directory: Path,
    profile_name: str,
    old_wallpaper: str | None,
    old_images: Sequence[str],
) -> None:
    """Record the wallpaper being replaced so "previous" can restore it.

    The composed file being displaced is copied to the profile's ``prev-0``
    snapshot and existing snapshots are shifted to ``prev-1`` and onward
    (in-place renames) so the newest entry is always at index 0. Entries
    without restorable source images (black screens, fallbacks) are skipped,
    and the stack is capped at :data:`WALLPAPER_HISTORY_LIMIT`.
    """

    if not old_images or not old_wallpaper:
        return
    old_path = Path(old_wallpaper).expanduser()
    if not old_path.is_file():
        return
    # Compact first so entries are contiguous at prev-0..prev-n; otherwise a
    # gap could make two entries target the same slot during the shift.
    history = _compact_previous_history(state, working_directory, profile_name)
    if len(history) >= WALLPAPER_HISTORY_LIMIT:
        oldest = history.pop()
        try:
            Path(oldest["wallpaper"]).expanduser().unlink(missing_ok=True)
        except OSError:
            pass
    for index in range(len(history) - 1, -1, -1):
        current = Path(history[index]["wallpaper"]).expanduser()
        target = _previous_wallpaper_path(profile_name, index + 1, working_directory)
        if current.exists() and current.resolve(strict=False) != target.resolve(strict=False):
            current.replace(target)
        history[index]["wallpaper"] = str(target)
    target_zero = _previous_wallpaper_path(profile_name, 0, working_directory)
    shutil.copyfile(old_path, target_zero)
    history.insert(
        0,
        {"wallpaper": str(target_zero), "images": [str(image) for image in old_images]},
    )
    state.wallpaper_history[profile_name] = history


def _mbs_never_applied(state: RuntimeState) -> bool:
    """True while MBS has not yet applied a wallpaper on this machine.

    The pre-MBS background is whatever the desktop shows *before* the first
    apply, so once a wallpaper or history entry exists the desktop value no
    longer qualifies and recording must stop (restoring would put back an
    MBS-generated file instead of the user's original background).
    """

    return state.last_wallpaper is None and not any(state.wallpaper_history.values())


def _maybe_read_pre_mbs_background() -> dict[str, Any] | None:
    """Best-effort desktop background read for first-apply recording.

    Runs before the caller touches the desktop (and outside the state
    lock), so the value read is the genuine pre-MBS one. Never raises: a
    headless machine, a missing gsettings, or an unsupported backend simply
    yields ``None`` and the recording is skipped.

    The pre-check reads the state file *without* the lock: the file is
    replaced atomically, so an unlocked read is always consistent, and this
    must never block a privacy action behind a slow ``state_transaction``
    (e.g. an in-flight save-current copy). The double check inside
    :func:`_record_pre_mbs_background` runs under the lock and is what
    actually prevents recording a stale value.
    """

    try:
        state = load_state_unlocked()
    except Exception:
        return None
    if state.pre_mbs_background is not None or not _mbs_never_applied(state):
        return None
    try:
        return read_background()
    except Exception:
        return None


def _record_pre_mbs_background(state: RuntimeState, snapshot: dict[str, Any] | None) -> None:
    """Store the pre-MBS snapshot, re-checked under the state lock.

    Called inside the caller's :func:`state_transaction` so the double-check
    (already recorded / MBS already applied) holds against a concurrent
    first apply in another process.
    """

    if snapshot is None or state.pre_mbs_background is not None:
        return
    if not _mbs_never_applied(state):
        return
    state.pre_mbs_background = snapshot


def _compact_previous_history(
    state: RuntimeState,
    working_directory: Path,
    profile_name: str,
) -> list[dict[str, Any]]:
    """Drop entries whose snapshot file vanished and renumber the rest.

    Surviving entries are renamed down so index 0 always lives at
    ``prev-0``. Mutates ``state.wallpaper_history`` and returns the compacted
    list.
    """

    history = state.wallpaper_history.get(profile_name, [])
    if not history:
        return []
    valid = [entry for entry in history if Path(entry["wallpaper"]).expanduser().is_file()]
    for index, remaining in enumerate(valid):
        current = Path(remaining["wallpaper"]).expanduser()
        target = _previous_wallpaper_path(profile_name, index, working_directory)
        if current.resolve(strict=False) != target.resolve(strict=False):
            if current.exists():
                current.replace(target)
            remaining["wallpaper"] = str(target)
    state.wallpaper_history[profile_name] = valid
    return valid


def _mirror_lockscreen(profile: Profile, wallpaper: Path, *, dry_run: bool) -> str:
    """Mirror an applied wallpaper to the lock screen when the profile asks for it.

    Returns a short user-facing note describing the mirror outcome (or an empty
    string when the profile does not enable mirroring). Failures are reported
    through the note so the desktop wallpaper path is never broken.
    """
    if not profile.mirror_lockscreen:
        return ""
    result = DesktopSetter(dry_run=dry_run).mirror_lockscreen(wallpaper, profile.desktop)
    return result.detail


def run_post_switch_command(command: str) -> str:
    """Run the profile's optional post-switch command after a new wallpaper.

    The command line is split with ``shlex.split`` and executed without a
    shell. Fail-safe by contract: any problem with the command (invalid
    command line, missing executable, non-zero exit, timeout) is reported
    through the returned note and never breaks the wallpaper switch; an
    empty command or a successful run returns an empty string. Output is
    captured in memory, so keep the command's output modest.
    """
    text = command.strip()
    if not text:
        return ""
    try:
        argv = shlex.split(text)
    except ValueError:
        return "Post-switch command was not run: the command line is not valid (unbalanced quote?)."
    if not argv:
        return ""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=POST_SWITCH_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return f"Post-switch command failed (timed out after {POST_SWITCH_TIMEOUT_SECONDS} s); it was terminated."
    except FileNotFoundError:
        return f"Post-switch command was not run: {argv[0]!r} was not found on this system."
    except OSError:
        return f"Post-switch command was not run: it could not be started."
    except Exception:
        return "Post-switch command failed: unexpected error while running it."
    if proc.returncode == 0:
        return ""
    detail = " ".join((proc.stderr or proc.stdout or "").split())[-160:]
    suffix = f": {detail}" if detail else ""
    return f"Post-switch command failed (exit {proc.returncode}){suffix}"


def _post_switch_note_for(profile_name: str | None) -> str:
    """Run the post-switch hook; any settings problem is reported, never raised.

    The wallpaper is already applied when this runs, so a concurrent profile
    deletion or a corrupted config must surface as a note instead of an
    exception out of ``switch_once``.
    """
    try:
        profile = load_config().get_profile(profile_name)
        return run_post_switch_command(profile.post_switch_command)
    except Exception:
        return "Post-switch command was not run: the settings could not be read."


def _apply_black_fallback(
    profile: Profile,
    monitors: list[Monitor],
    wallpaper_path: Path,
    *,
    dry_run: bool,
    cancelled: Callable[[], bool] | None,
) -> tuple[Path, str]:
    """Apply an all-black non-sticky fallback when configured image folders are empty.

    This is intentionally different from the user-invoked black-screen action: it
    does not pause rotation or set black_screen state, so removable drives coming
    back online on a later tick can resume normal wallpapers automatically.
    """
    wallpaper = compose_black(monitors, wallpaper_path)
    _cancel_if_requested(cancelled)
    DesktopSetter(dry_run=dry_run).apply_black(wallpaper, profile.desktop)
    return wallpaper, _mirror_lockscreen(profile, wallpaper, dry_run=dry_run)


def _apply_composed_wallpaper(
    profile: Profile,
    wallpaper: Path,
    *,
    dry_run: bool,
    rng: random.Random | None,
    cancelled: Callable[[], bool] | None,
    monitors: Sequence[Monitor],
    overlay_panels: list[OverlayPanel] | None = None,
    fade_source: str | None = None,
) -> tuple[str, str]:
    """Finalize a composed wallpaper: effect, overlays, then activate it.

    Returns the (lockscreen_note, overlay_note) pair for the result.
    Overlay failures are fail-open: rotation continues without the
    picture-info panel instead of failing the switch.

    When ``fade_source`` names the picture currently on screen and the
    profile has a fade transition configured, the activation is a
    crossfade from that picture (see ``DesktopSetter.apply_with_fade``);
    otherwise the wallpaper is applied immediately as before.
    """
    _cancel_if_requested(cancelled)
    apply_effect(wallpaper, profile.effect, rng=rng)
    _cancel_if_requested(cancelled)
    overlay_note = ""
    if overlay_panels and overlays_enabled(profile):
        try:
            overlay_note = apply_overlays(wallpaper, overlay_panels, profile, monitors).note
        except Exception:
            overlay_note = "Overlay skipped: the wallpaper could not be re-read for overlay rendering."
    setter = DesktopSetter(dry_run=dry_run)
    if not dry_run and profile.fade_transition_seconds > 0 and fade_source:
        setter.apply_with_fade(
            wallpaper,
            fade_source,
            profile.fade_transition_seconds,
            profile.desktop,
        )
    else:
        setter.apply(wallpaper, profile.desktop)
    return _mirror_lockscreen(profile, wallpaper, dry_run=dry_run), overlay_note


@dataclass(slots=True)
class _SelectionScope:
    selection: LibrarySelection | None = None

    def begin(self, index: LibraryIndex | None) -> LibrarySelection | None:
        if index is not None:
            self.selection = index.selection()
            self.selection.__enter__()
        return self.selection

    def finish(self, error: BaseException | None) -> None:
        if self.selection is not None:
            selection = self.selection
            self.selection = None
            selection.__exit__(type(error) if error is not None else None, error, error.__traceback__ if error else None)


def night_schedule_action(profile: Profile, state: RuntimeState, now: datetime) -> str:
    """Decide the per-tick night-schedule step for the background loop.

    Returns one of:

    - ``"enter"``: the night window is active and the desktop is not black yet,
      so the loop should apply the black-screen action.
    - ``"exit"``: the night window has ended and the current black screen was
      caused by the schedule, so the loop should resume rotation automatically.
    - ``"black"``: keep the current black screen (night still active, or a
      manual black screen the schedule must not touch) and skip rotation.
    - ``"off"``: no night-schedule action; the loop runs its ordinary tick.
    """
    if not profile.night_black_screen:
        return "off"
    night_active = in_night_window(profile.night_start, profile.night_end, now)
    if night_active:
        return "enter" if not state.black_screen else "black"
    if state.black_screen and state.black_reason == "night":
        return "exit"
    if state.black_screen:
        return "black"
    return "off"


def _profile_collection_folders(profile: Profile) -> list[str]:
    """Every enabled folder (or single image file) the profile's sources can reference.

    Disabled sources are intentionally offline, so an unresponsive disabled
    drive must not reject the switch.
    """

    folders: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        key = str(raw).strip()
        if key and key not in seen:
            seen.add(key)
            folders.append(key)

    for raw in profile.enabled_shared_folders:
        add(raw)
    for monitor_folders in profile.enabled_monitor_folders.values():
        for raw in monitor_folders:
            add(raw)
    return folders


def _reject_unresponsive_collection(profile_name: str | None = None) -> None:
    """Reject a switch whose picture collection is on an unresponsive drive.

    A collection root that blocks in the kernel (a dead network mount) makes
    any in-process scan hang forever with no exception, freezing the caller.
    The probe walks the collection's full directory tree (the same
    ``os.walk`` the rotation scan uses) inside a child process bounded by a
    wall-clock deadline, so both a root that never answers and a mount that
    dies mid-scan surface as a quick typed failure; the switch is rejected
    while the previous profile keeps operating. A *missing* local folder is
    not rejected here — it keeps the established black-fallback / per-monitor
    fallback behavior.
    """
    cfg = load_config()
    profile = cfg.get_profile(profile_name)
    folders = _profile_collection_folders(profile)
    if not folders:
        return
    probe = probe_folders(
        folders,
        timeout=RECURSIVE_PROBE_TIMEOUT_SECONDS,
        recursive=True,
    )
    if probe.status in ("unresponsive", "error"):
        raise CollectionUnavailableError(
            f"the picture collection for profile {profile.name!r} is unavailable "
            f"({probe.reason}); the switch was rejected"
        )


def _source_availability_note(profile: Profile) -> str:
    """One-line report of the profile's enabled local sources that are down.

    Temporary-unavailability handling: a source folder that is missing or
    unreadable at switch time (pulled drive, unmounted share) is reported
    here instead of failing silently — the switch itself still runs on the
    remaining sources, or on the safe black fallback when none remain.
    Disabled sources are intentionally offline and never reported. Returns
    an empty string when every enabled source is available (or the profile
    has no local sources at all). Never raises.
    """
    try:
        sources = _profile_collection_folders(profile)
        if not sources:
            return ""
        unavailable = [
            source for source in sources if root_availability_state(source) != "available"
        ]
        if not unavailable:
            return ""
        listing = ", ".join(unavailable)
        if len(unavailable) == len(sources):
            return (
                f"All {len(sources)} source{'s' if len(sources) != 1 else ''} unavailable: "
                f"{listing}; no usable sources remain"
            )
        return (
            f"{len(unavailable)} of {len(sources)} sources unavailable: {listing}; "
            "rotation continued with the remaining sources"
        )
    except Exception:
        return ""


def _profile_source_note(profile_name: str | None) -> str:
    """The source-availability note for a switch, loaded leniently.

    The note is a report, not a gate: a problem reading the profile after
    the switch already ran must never fail the switch, so every error path
    yields the empty note instead.
    """
    try:
        profile = load_config().get_profile(profile_name)
    except Exception:
        return ""
    return _source_availability_note(profile)


def switch_once(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    clear_black: bool = True,
    rng: random.Random | None = None,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, str], None] | None = None,
) -> SwitchResult:
    _reject_unresponsive_collection(profile_name)
    selection_scope = _SelectionScope()
    if dry_run:
        transient_state = RuntimeState.from_dict(load_state().to_dict())
        try:
            result = _switch_once_with_state(
                profile_name,
                transient_state,
                selection_scope=selection_scope,
                dry_run=True,
                clear_black=clear_black,
                rng=rng,
                cancelled=cancelled,
                progress=progress,
            )
        except BaseException as error:
            selection_scope.finish(error)
            raise
        selection_scope.finish(None)
        result.source_note = _profile_source_note(profile_name)
        return result
    # Record the machine's pre-MBS background before the desktop is first
    # touched: the read must happen outside the state lock and before any
    # apply, and only while MBS has never applied a wallpaper here.
    pre_mbs_snapshot = _maybe_read_pre_mbs_background()
    try:
        with state_transaction() as state:
            _record_pre_mbs_background(state, pre_mbs_snapshot)
            result = _switch_once_with_state(
                profile_name,
                state,
                selection_scope=selection_scope,
                dry_run=False,
                clear_black=clear_black,
                rng=rng,
                cancelled=cancelled,
                progress=progress,
            )
    except BaseException as error:
        selection_scope.finish(error)
        raise
    selection_scope.finish(None)
    # The optional post-switch command runs only after a new wallpaper has
    # actually been applied: dry runs return earlier, the black-screen fallback
    # applies no picture, and a command problem can never fail the switch.
    if result.action != "black-fallback":
        result.post_switch_note = _post_switch_note_for(profile_name)
    result.source_note = _profile_source_note(profile_name)
    return result


def _switch_once_with_state(
    profile_name: str | None,
    state: RuntimeState,
    *,
    selection_scope: _SelectionScope,
    dry_run: bool,
    clear_black: bool,
    rng: random.Random | None,
    cancelled: Callable[[], bool] | None,
    progress: Callable[[int, str], None] | None,
) -> SwitchResult:
    cfg = load_config()
    profile = cfg.get_profile(profile_name)
    excluded_paths = _exclusion_match_set(profile)
    # Disabled sources stay in the profile but never join the rotation pool
    # (JBS source enable/disable parity); computing them once keeps every
    # layout branch below consistent.
    shared_folders = profile.enabled_shared_folders
    working_directory = ensure_configured_working_directory(cfg)
    web_folders, web_source_statuses = _web_sources_pool_folders(
        profile,
        working_directory,
        dry_run=dry_run,
        cancelled=cancelled,
        proxy=cfg.web_proxy,
    )
    index = None if dry_run else LibraryIndex(working_directory)
    selection = selection_scope.begin(index)
    if selection is not None and excluded_paths:
        selection.exclude(excluded_paths)
    monitors = detect_monitors()
    state.active_profile = profile.name
    # A fade transition blends from the picture currently on screen. A black
    # screen is a solid color, not a picture, so it never acts as a fade
    # source; the first switch has no previous picture at all.
    fade_source = None if state.black_screen else state.last_wallpaper
    orientation_requirements = _orientation_requirements(profile, monitors, profile.mode)
    single_orientation = orientation_requirements[0] if orientation_requirements else None
    wallpaper_path, next_slot = _next_wallpaper_path(
        profile,
        state,
        dry_run=dry_run,
        working_directory=working_directory,
    )

    selections: dict[str, str] = {}
    images_used: list[str] = []
    action: str = "next"
    lockscreen_note: str = ""
    overlay_note: str = ""
    if profile.mode == "span":
        pool = _load_image_pool(
            [*shared_folders, *web_folders],
            profile.recursive,
            dry_run=dry_run,
            index=index,
            selection=selection,
            cancelled=cancelled,
            progress=progress,
            min_image_size=profile.min_image_size,
            ignore_hidden=profile.ignore_hidden,
            ignore_patterns=profile.ignore_patterns,
            image_types=profile.image_types,
            excluded=excluded_paths,
            excluded_source_paths=profile.excluded_paths,
        )
        if pool.empty:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            while True:
                _cancel_if_requested(cancelled)
                try:
                    image = _draw_one_from_pool(
                        state,
                        pool,
                        _profile_bucket(profile, "span"),
                        rng=rng,
                        sequential=profile.sequential,
                        orientation=single_orientation,
                    )
                except ValueError:
                    image = None
                if image is None:
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                try:
                    wallpaper = compose_span(monitors, image, wallpaper_path, bar_color=profile.bar_color, fit_mode=profile.fit_mode)
                except ImageDecodeError as exc:
                    _discard_from_pool(pool, exc.image_path)
                    continue
                images_used = [image]
                overlay_panels = [panel_for_span(monitors, image)]
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    overlay_panels=overlay_panels,
                    fade_source=fade_source,
                )
                break
    elif profile.mode == "montage":
        pool = _load_image_pool(
            [*shared_folders, *web_folders],
            profile.recursive,
            dry_run=dry_run,
            index=index,
            selection=selection,
            cancelled=cancelled,
            progress=progress,
            min_image_size=profile.min_image_size,
            ignore_hidden=profile.ignore_hidden,
            ignore_patterns=profile.ignore_patterns,
            image_types=profile.image_types,
            excluded=excluded_paths,
            excluded_source_paths=profile.excluded_paths,
        )
        if pool.empty:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            while True:
                _cancel_if_requested(cancelled)
                chosen = _draw_from_pool(
                    state,
                    pool,
                    _profile_bucket(profile, "montage"),
                    len(monitors) * 4,
                    rng=rng,
                    sequential=profile.sequential,
                )
                if not chosen:
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                montage_by_monitor = {
                    monitor.name: chosen[index * 4 : (index + 1) * 4]
                    for index, monitor in enumerate(monitors)
                }
                try:
                    wallpaper = compose_montage(
                        monitors,
                        montage_by_monitor,
                        wallpaper_path,
                        bar_color=profile.bar_color,
                        fit_mode=profile.fit_mode,
                    )
                except ImageDecodeError as exc:
                    _discard_from_pool(pool, exc.image_path)
                    continue
                images_used = chosen
                # Multi-picture layouts have no single picture to describe;
                # overlays apply to per-picture panels only (Overlays tab).
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    fade_source=fade_source,
                )
                break
    elif profile.mode == "collage":
        pool = _load_image_pool(
            [*shared_folders, *web_folders],
            profile.recursive,
            dry_run=dry_run,
            index=index,
            selection=selection,
            cancelled=cancelled,
            progress=progress,
            min_image_size=profile.min_image_size,
            ignore_hidden=profile.ignore_hidden,
            ignore_patterns=profile.ignore_patterns,
            image_types=profile.image_types,
            excluded=excluded_paths,
            excluded_source_paths=profile.excluded_paths,
        )
        if pool.empty:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            bucket = _profile_bucket(profile, "collage")
            collage_count = profile.collage_count
            decode_retries_remaining = max(1, len(monitors) * collage_count)
            while True:
                _cancel_if_requested(cancelled)
                chosen = _draw_from_pool(
                    state,
                    pool,
                    bucket,
                    len(monitors) * collage_count,
                    rng=rng,
                    sequential=profile.sequential,
                )
                if not chosen:
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                collage_by_monitor = {
                    monitor.name: chosen[index * collage_count : (index + 1) * collage_count]
                    for index, monitor in enumerate(monitors)
                }
                try:
                    wallpaper = compose_collage(
                        monitors,
                        collage_by_monitor,
                        wallpaper_path,
                        bar_color=profile.bar_color,
                        fit_mode=profile.fit_mode,
                        count=collage_count,
                    )
                except ImageDecodeError as exc:
                    _discard_from_pool(pool, exc.image_path)
                    decode_retries_remaining -= 1
                    if decode_retries_remaining <= 0:
                        wallpaper, lockscreen_note = _apply_black_fallback(
                            profile,
                            monitors,
                            wallpaper_path,
                            dry_run=dry_run,
                            cancelled=cancelled,
                        )
                        action = "black-fallback"
                        break
                    continue
                images_used = chosen
                # Multi-picture layouts have no single picture to describe;
                # overlays apply to per-picture panels only (Overlays tab).
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    fade_source=fade_source,
                )
                break
    elif profile.mode == "postcard":
        pool = _load_image_pool(
            [*shared_folders, *web_folders],
            profile.recursive,
            dry_run=dry_run,
            index=index,
            selection=selection,
            cancelled=cancelled,
            progress=progress,
            min_image_size=profile.min_image_size,
            ignore_hidden=profile.ignore_hidden,
            ignore_patterns=profile.ignore_patterns,
            image_types=profile.image_types,
            excluded=excluded_paths,
            excluded_source_paths=profile.excluded_paths,
        )
        if pool.empty:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            bucket = _profile_bucket(profile, "postcard")
            count_per_monitor = profile.postcard_count
            requested_count = count_per_monitor if profile.postcard_span else len(monitors) * count_per_monitor
            while True:
                _cancel_if_requested(cancelled)
                chosen = _draw_from_pool(
                    state,
                    pool,
                    bucket,
                    requested_count,
                    rng=rng,
                    sequential=profile.sequential,
                )
                if not chosen:
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                if profile.postcard_span:
                    postcard_by_monitor = {monitors[0].name: chosen}
                else:
                    postcard_by_monitor = {
                        monitor.name: chosen[index * count_per_monitor : (index + 1) * count_per_monitor]
                        for index, monitor in enumerate(monitors)
                    }
                try:
                    wallpaper = compose_postcard(
                        monitors,
                        postcard_by_monitor,
                        wallpaper_path,
                        bar_color=profile.bar_color,
                        size=profile.postcard_size,
                        span=profile.postcard_span,
                        tilt=profile.postcard_tilt,
                        background=profile.postcard_background,
                        captions=profile.postcard_captions,
                        rng=rng,
                    )
                except ImageDecodeError as exc:
                    _discard_from_pool(pool, exc.image_path)
                    continue
                images_used = chosen
                # Multi-picture layouts have no single picture to describe;
                # overlays apply to per-picture panels only (Overlays tab).
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    fade_source=fade_source,
                )
                break
    elif profile.mode == "polaroid":
        pool = _load_image_pool(
            [*shared_folders, *web_folders],
            profile.recursive,
            dry_run=dry_run,
            index=index,
            selection=selection,
            cancelled=cancelled,
            progress=progress,
            min_image_size=profile.min_image_size,
            ignore_hidden=profile.ignore_hidden,
            ignore_patterns=profile.ignore_patterns,
            image_types=profile.image_types,
            excluded=excluded_paths,
            excluded_source_paths=profile.excluded_paths,
        )
        if pool.empty:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            bucket = _profile_bucket(profile, "polaroid")
            count_per_monitor = profile.polaroid_count
            requested_count = count_per_monitor if profile.polaroid_span else len(monitors) * count_per_monitor
            while True:
                _cancel_if_requested(cancelled)
                chosen = _draw_from_pool(
                    state,
                    pool,
                    bucket,
                    requested_count,
                    rng=rng,
                    sequential=profile.sequential,
                )
                if not chosen:
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                if profile.polaroid_span:
                    polaroid_by_monitor = {monitors[0].name: chosen}
                else:
                    polaroid_by_monitor = {
                        monitor.name: chosen[index * count_per_monitor : (index + 1) * count_per_monitor]
                        for index, monitor in enumerate(monitors)
                    }
                try:
                    wallpaper = compose_polaroid(
                        monitors,
                        polaroid_by_monitor,
                        wallpaper_path,
                        bar_color=profile.bar_color,
                        size=profile.polaroid_size,
                        span=profile.polaroid_span,
                        tilt=profile.polaroid_tilt,
                        background=profile.polaroid_background,
                        captions=profile.polaroid_captions,
                        spacing=profile.polaroid_spacing,
                        overlap=profile.polaroid_overlap,
                        rng=rng,
                    )
                except ImageDecodeError as exc:
                    _discard_from_pool(pool, exc.image_path)
                    continue
                images_used = chosen
                # Multi-picture layouts have no single picture to describe;
                # overlays apply to per-picture panels only (Overlays tab).
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    fade_source=fade_source,
                )
                break
    elif profile.mode == "same":
        pool = _load_image_pool(
            [*shared_folders, *web_folders],
            profile.recursive,
            dry_run=dry_run,
            index=index,
            selection=selection,
            cancelled=cancelled,
            progress=progress,
            min_image_size=profile.min_image_size,
            ignore_hidden=profile.ignore_hidden,
            ignore_patterns=profile.ignore_patterns,
            image_types=profile.image_types,
            excluded=excluded_paths,
            excluded_source_paths=profile.excluded_paths,
        )
        if pool.empty:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            while True:
                _cancel_if_requested(cancelled)
                try:
                    image = _draw_one_from_pool(
                        state,
                        pool,
                        _profile_bucket(profile, "same"),
                        rng=rng,
                        sequential=profile.sequential,
                        orientation=single_orientation,
                    )
                except ValueError:
                    image = None
                if image is None:
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                monitor_selections = {monitor.name: image for monitor in monitors}
                try:
                    wallpaper = compose_per_monitor(
                        monitors,
                        monitor_selections,
                        wallpaper_path,
                        bar_color=profile.bar_color,
                        fit_mode=profile.fit_mode,
                    )
                except ImageDecodeError as exc:
                    _discard_from_pool(pool, exc.image_path)
                    continue
                selections = monitor_selections
                images_used = [image]
                overlay_panels = panels_for_monitors(monitors, selections)
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    overlay_panels=overlay_panels,
                    fade_source=fade_source,
                )
                break
    elif profile.mode == "shared":
        pool = _load_image_pool(
            [*shared_folders, *web_folders],
            profile.recursive,
            dry_run=dry_run,
            index=index,
            selection=selection,
            cancelled=cancelled,
            progress=progress,
            min_image_size=profile.min_image_size,
            ignore_hidden=profile.ignore_hidden,
            ignore_patterns=profile.ignore_patterns,
            image_types=profile.image_types,
            excluded=excluded_paths,
            excluded_source_paths=profile.excluded_paths,
        )
        if pool.empty:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            while True:
                _cancel_if_requested(cancelled)
                chosen = _draw_from_pool(
                    state,
                    pool,
                    _profile_bucket(profile, "shared"),
                    len(monitors),
                    rng=rng,
                    sequential=profile.sequential,
                    orientations=orientation_requirements,
                )
                if not chosen:
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                monitor_selections = {monitor.name: image for monitor, image in zip(monitors, chosen)}
                try:
                    wallpaper = compose_per_monitor(
                        monitors,
                        monitor_selections,
                        wallpaper_path,
                        bar_color=profile.bar_color,
                        fit_mode=profile.fit_mode,
                    )
                except ImageDecodeError as exc:
                    _discard_from_pool(pool, exc.image_path)
                    continue
                selections = monitor_selections
                images_used = chosen
                overlay_panels = panels_for_monitors(monitors, selections)
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    overlay_panels=overlay_panels,
                    fade_source=fade_source,
                )
                break
    else:
        pools_by_monitor: dict[str, _ImagePool] = {}
        missing_monitors: list[str] = []
        for monitor in monitors:
            folders = [*profile.enabled_folders_for_monitor(monitor.name), *web_folders]
            pool = _load_image_pool(
                folders,
                profile.recursive,
                dry_run=dry_run,
                index=index,
                selection=selection,
                cancelled=cancelled,
                progress=progress,
                min_image_size=profile.min_image_size,
                ignore_hidden=profile.ignore_hidden,
                ignore_patterns=profile.ignore_patterns,
                image_types=profile.image_types,
                excluded=excluded_paths,
                excluded_source_paths=profile.excluded_paths,
            )
            if not pool.empty:
                pools_by_monitor[monitor.name] = pool
            else:
                missing_monitors.append(monitor.name)
        if missing_monitors:
            wallpaper, lockscreen_note = _apply_black_fallback(
                profile,
                monitors,
                wallpaper_path,
                dry_run=dry_run,
                cancelled=cancelled,
            )
            action = "black-fallback"
        else:
            while True:
                _cancel_if_requested(cancelled)
                try:
                    for position, monitor in enumerate(monitors):
                        if monitor.name in selections:
                            continue
                        image = _draw_one_from_pool(
                            state,
                            pools_by_monitor[monitor.name],
                            _profile_bucket(profile, f"monitor:{monitor.name}"),
                            rng=rng,
                            sequential=profile.sequential,
                            orientation=orientation_requirements[position] if orientation_requirements else None,
                        )
                        selections[monitor.name] = image
                        images_used.append(image)
                except ValueError:
                    pass
                if len(selections) != len(monitors):
                    # A monitor pool drained mid-retry (its last sources were
                    # undecodable): fall back to black and report no sources,
                    # mirroring the missing-monitors fallback above.
                    selections.clear()
                    images_used = []
                    wallpaper, lockscreen_note = _apply_black_fallback(
                        profile,
                        monitors,
                        wallpaper_path,
                        dry_run=dry_run,
                        cancelled=cancelled,
                    )
                    action = "black-fallback"
                    break
                try:
                    wallpaper = compose_per_monitor(
                        monitors,
                        selections,
                        wallpaper_path,
                        bar_color=profile.bar_color,
                        fit_mode=profile.fit_mode,
                    )
                except ImageDecodeError as exc:
                    failed = exc.image_path
                    for monitor in monitors:
                        if selections.get(monitor.name) == failed:
                            _discard_from_pool(pools_by_monitor[monitor.name], failed)
                            del selections[monitor.name]
                            images_used = [image for image in images_used if image != failed]
                    continue
                overlay_panels = panels_for_monitors(monitors, selections)
                lockscreen_note, overlay_note = _apply_composed_wallpaper(
                    profile,
                    wallpaper,
                    dry_run=dry_run,
                    rng=rng,
                    cancelled=cancelled,
                    monitors=monitors,
                    overlay_panels=overlay_panels,
                    fade_source=fade_source,
                )
                break

    if next_slot is not None:
        state.wallpaper_slot = next_slot
    if clear_black:
        state.black_screen = False
        state.black_reason = ""
        state.paused = False
    if not dry_run:
        _push_previous_history(
            state,
            working_directory,
            profile.name,
            state.last_wallpaper,
            state.last_images,
        )
    state.last_wallpaper = str(wallpaper)
    state.last_images = images_used
    # The applied wallpaper now corresponds to this exact monitor layout; the
    # topology-change refresh compares against this fingerprint.
    state.last_topology = topology_fingerprint(monitors)
    return SwitchResult(
        profile.name,
        wallpaper,
        images_used,
        monitors,
        applied=not dry_run,
        action=action,
        lockscreen_note=lockscreen_note,
        web_sources=[status.to_dict() for status in web_source_statuses],
        overlay_note=overlay_note,
    )


def black_screen(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    cancelled: Callable[[], bool] | None = None,
    reason: str = "manual",
) -> SwitchResult:
    """Turn every monitor black and stay black until resumed.

    ``reason`` records why the black screen is active: ``"night"`` marks
    schedule-driven black screens so the loop can resume automatically when
    the night window ends, while any other value (including ``"manual"``)
    keeps the classic sticky behavior where only an explicit resume or
    rotation clears it.
    """
    _cancel_if_requested(cancelled)
    cfg = load_config()
    profile = cfg.get_profile(profile_name)
    working_directory = ensure_configured_working_directory(cfg)
    setter = DesktopSetter(dry_run=dry_run)
    wallpaper_path = generated_wallpaper_path(
        profile.name,
        suffix="dry-run-black" if dry_run else "black",
        base_dir=working_directory,
    )

    if dry_run:
        _cancel_if_requested(cancelled)
        monitors = detect_monitors()
        _cancel_if_requested(cancelled)
        wallpaper = compose_black(monitors, wallpaper_path)
        _cancel_if_requested(cancelled)
        setter.apply_black(wallpaper, profile.desktop)
        return SwitchResult(
            profile.name,
            wallpaper,
            [],
            monitors,
            applied=False,
            action="black-screen",
            lockscreen_note=_mirror_lockscreen(profile, wallpaper, dry_run=True),
        )

    _cancel_if_requested(cancelled)
    supports_solid_black = setter.supports_solid_black(profile.desktop)
    # First apply on this machine may be a black screen: read the real
    # desktop background before the first apply_black below overwrites it.
    pre_mbs_snapshot = _maybe_read_pre_mbs_background()
    _cancel_if_requested(cancelled)
    if supports_solid_black:
        # Privacy action first: do not wait behind a slow save-current copy. Reapply
        # after taking the lock so this also wins against an in-flight rotation.
        setter.apply_black(None, profile.desktop)

    # Hold the state lock before touching the live black cache file. This keeps
    # save-current snapshots stable and serializes black-screen with rotations.
    with state_transaction() as state:
        _record_pre_mbs_background(state, pre_mbs_snapshot)
        if supports_solid_black:
            setter.apply_black(None, profile.desktop)
            monitors = detect_monitors()
            wallpaper = compose_black(monitors, wallpaper_path)
        else:
            _cancel_if_requested(cancelled)
            monitors = detect_monitors()
            _cancel_if_requested(cancelled)
            wallpaper = compose_black(monitors, wallpaper_path)
            _cancel_if_requested(cancelled)
            setter.apply_black(wallpaper, profile.desktop)

        # The wallpaper going black is restorable via "previous"; record it
        # before it is displaced by the black composite.
        _push_previous_history(
            state,
            working_directory,
            profile.name,
            state.last_wallpaper,
            state.last_images,
        )
        state.active_profile = profile.name
        state.black_screen = True
        state.black_reason = "night" if reason == "night" else "manual"
        state.paused = True
        state.last_wallpaper = str(wallpaper)
        state.last_images = []
        # The black screen was composed for this exact layout; if the layout
        # changes while black, the topology watcher only needs to record it.
        state.last_topology = topology_fingerprint(monitors)

    return SwitchResult(
        profile.name,
        wallpaper,
        [],
        monitors,
        applied=True,
        action="black-screen",
        lockscreen_note=_mirror_lockscreen(profile, wallpaper, dry_run=False),
    )


def clear_background(
    profile_name: str | None = None,
    *,
    color: str = "black",
    dry_run: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> SwitchResult:
    """Paint a solid color on the desktop and resume normal rotation.

    This is the non-sticky "clear background" (JBS Clear Background parity):
    unlike the black-screen action it does not pause rotation or set a sticky
    black-screen state. The desktop is painted with ``color`` right now, the
    wallpaper being replaced is recorded in previous-history so "previous"
    restores it, and the next scheduled or manual switch applies a new
    wallpaper as usual.
    """
    rgb = parse_solid_color(color)
    _cancel_if_requested(cancelled)
    cfg = load_config()
    profile = cfg.get_profile(profile_name)
    working_directory = ensure_configured_working_directory(cfg)
    setter = DesktopSetter(dry_run=dry_run)
    wallpaper_path = generated_wallpaper_path(
        profile.name,
        suffix="dry-run-clear" if dry_run else "clear",
        base_dir=working_directory,
    )

    if dry_run:
        _cancel_if_requested(cancelled)
        monitors = detect_monitors()
        _cancel_if_requested(cancelled)
        wallpaper = compose_solid_color(monitors, wallpaper_path, rgb)
        _cancel_if_requested(cancelled)
        setter.apply(wallpaper, profile.desktop)
        return SwitchResult(
            profile.name,
            wallpaper,
            [],
            monitors,
            applied=False,
            action="clear-background",
        )

    pre_mbs_snapshot = _maybe_read_pre_mbs_background()
    _cancel_if_requested(cancelled)
    with state_transaction() as state:
        _record_pre_mbs_background(state, pre_mbs_snapshot)
        _cancel_if_requested(cancelled)
        monitors = detect_monitors()
        _cancel_if_requested(cancelled)
        wallpaper = compose_solid_color(monitors, wallpaper_path, rgb)
        _cancel_if_requested(cancelled)
        setter.apply(wallpaper, profile.desktop)
        # The wallpaper being cleared is restorable via "previous"; record it
        # before the solid composite replaces it in the runtime state.
        _push_previous_history(
            state,
            working_directory,
            profile.name,
            state.last_wallpaper,
            state.last_images,
        )
        state.active_profile = profile.name
        # Non-sticky on purpose: rotation is not paused and no sticky
        # black-screen state is set, so the next scheduled switch resumes
        # normally without a manual "restore".
        state.black_screen = False
        state.black_reason = ""
        state.paused = False
        state.last_wallpaper = str(wallpaper)
        state.last_images = []
        state.last_topology = topology_fingerprint(monitors)

    return SwitchResult(
        profile.name,
        wallpaper,
        [],
        monitors,
        applied=True,
        action="clear-background",
        lockscreen_note=_mirror_lockscreen(profile, wallpaper, dry_run=False),
    )


def previous_wallpaper(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> SwitchResult:
    """Restore the previously applied wallpaper of a profile.

    Walks back one step in the per-profile history of applied wallpapers:
    the composed snapshot from the previous switch (or the wallpaper in
    force before a black screen) is re-activated on the desktop. The
    restored snapshot is exactly the file that was applied, including any
    effects and overlays it carried. Restoring clears a black screen or
    pause, like a manual switch.
    """

    _cancel_if_requested(cancelled)
    cfg = load_config()
    if dry_run:
        # Read-only: report what would be restored without touching state or
        # snapshot files.
        state = load_state()
        profile = cfg.get_profile(profile_name or state.active_profile)
        entries = state.wallpaper_history.get(profile.name) or []
        entry = next(
            (candidate for candidate in entries if Path(candidate["wallpaper"]).expanduser().is_file()),
            None,
        )
        if entry is None:
            raise NoPreviousWallpaperError(
                f"no previous wallpaper is recorded for profile {profile.name!r} yet; "
                "apply a new wallpaper first, then 'previous' restores this one"
            )
        return SwitchResult(
            profile.name,
            Path(entry["wallpaper"]),
            list(entry["images"]),
            detect_monitors(),
            applied=False,
            action="previous",
        )

    with state_transaction() as state:
        profile = cfg.get_profile(profile_name or state.active_profile)
        working_directory = ensure_configured_working_directory(cfg)
        history = _compact_previous_history(state, working_directory, profile.name)
        if not history:
            raise NoPreviousWallpaperError(
                f"no previous wallpaper is recorded for profile {profile.name!r} yet; "
                "apply a new wallpaper first, then 'previous' restores this one"
            )
        entry = history[0]
        source = Path(entry["wallpaper"]).expanduser()
        # Materialize the snapshot into the alternating active slot (like a
        # rotation does) and apply that file. Copying first keeps the
        # renumbering below from racing the desktop's read of the image.
        next_slot = (state.wallpaper_slot + 1) % 2
        wallpaper = generated_wallpaper_path(
            profile.name,
            suffix=f"active-{next_slot}",
            base_dir=working_directory,
        )
        shutil.copyfile(source, wallpaper)
        # The consumed entry leaves the stack; the remaining snapshots shift
        # down one slot to stay contiguous.
        remaining = history[1:]
        for index, candidate in enumerate(remaining):
            current = Path(candidate["wallpaper"]).expanduser()
            target = _previous_wallpaper_path(profile.name, index, working_directory)
            if current.exists() and current.resolve(strict=False) != target.resolve(strict=False):
                current.replace(target)
            candidate["wallpaper"] = str(target)
        state.wallpaper_history[profile.name] = remaining
        state.active_profile = profile.name
        state.black_screen = False
        state.black_reason = ""
        state.paused = False
        state.wallpaper_slot = next_slot
        state.last_wallpaper = str(wallpaper)
        state.last_images = list(entry["images"])
        _cancel_if_requested(cancelled)
        DesktopSetter(dry_run=False).apply(wallpaper, profile.desktop)
        lockscreen_note = _mirror_lockscreen(profile, wallpaper, dry_run=False)
        monitors = detect_monitors()
        # The restored snapshot is now the active wallpaper for this layout.
        state.last_topology = topology_fingerprint(monitors)
    return SwitchResult(
        profile.name,
        wallpaper,
        list(entry["images"]),
        monitors,
        applied=True,
        action="previous",
        lockscreen_note=lockscreen_note,
    )


def restore_background(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> SwitchResult:
    """Put back the background this machine had before MBS applied anything.

    JBS "clear the background" parity, in reverse: the desktop background
    that was set on this machine before the first MBS apply (image or solid
    color) is recorded on that first apply, and this action re-applies it.
    MBS keeps working afterwards — the restore only touches the desktop
    backend, the rotation state and profile are left as they were.
    """

    _cancel_if_requested(cancelled)
    # Read-only by design: a plain load keeps --dry-run from rewriting the
    # state file, and no state lock is held across the gsettings writes.
    state = load_state()
    cfg = load_config()
    profile = cfg.get_profile(profile_name or state.active_profile)
    snapshot = state.pre_mbs_background
    setter = DesktopSetter(dry_run=dry_run)
    if snapshot is None:
        raise NoRestorableBackgroundError(
            "no pre-MBS background was recorded on this machine; MBS "
            "records the desktop background that was set before its "
            "first apply, but that record is empty (unsupported desktop, "
            "or the record was cleared)"
        )
    recorded = str(snapshot.get("desktop") or "")
    if recorded and recorded != setter.resolve_desktop("auto"):
        raise RestorableBackgroundMismatchError(
            f"the recorded background was set on desktop {recorded!r}, "
            f"but this session is running {setter.resolve_desktop('auto')!r}; "
            "restore it from the desktop where MBS first ran"
        )
    kind = str(snapshot.get("kind"))
    if kind == "image":
        record_path = background_snapshot_path(snapshot)
        if record_path is None or not record_path.is_file():
            raise RestorableBackgroundMissingError(
                f"the recorded background file is no longer on this machine: "
                f"{record_path}"
            )
        restore_note = f"image {record_path}"
    else:
        restore_note = f"solid color {snapshot.get('primary_color') or '#00000000'}"
    _cancel_if_requested(cancelled)
    targets = setter.apply_background(snapshot)
    monitors = detect_monitors()
    # The restore is a one-shot desktop write: no rotation state, no
    # history, no black flag changes. last_wallpaper keeps describing the
    # MBS wallpaper (if any) so "redraw-current" still works afterwards.
    return SwitchResult(
        profile.name,
        None,
        [],
        monitors,
        applied=not dry_run,
        action="restore-background",
        restore_note=f"restored {restore_note} on {' + '.join(targets)}",
    )


def redraw_current(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> SwitchResult:
    """Re-apply the current wallpaper without changing anything.

    The composed file that is currently active (the last one applied by a
    switch, or the black-screen composite while a black screen is active) is
    activated on the desktop again. This restores a wallpaper that the
    desktop lost or reset without advancing the rotation: no new picture is
    picked, the history stack is untouched, and no pause or black screen is
    cleared. The lock-screen mirror is re-applied when enabled.
    """

    _cancel_if_requested(cancelled)
    cfg = load_config()
    # Dry runs only read state (no rewrite of the state file); live runs hold
    # the same state lock as rotations so the file cannot change mid-apply.
    state_ctx = state_transaction() if not dry_run else nullcontext(load_state())
    with state_ctx as state:
        profile = cfg.get_profile(profile_name or state.active_profile)
        raw = (state.last_wallpaper or "").strip()
        if not raw:
            raise NoCurrentWallpaperError(
                f"no wallpaper has been applied to profile {profile.name!r} yet; "
                "apply one first (Save & Apply Now or 'next'), then 'redraw-current' re-applies it"
            )
        wallpaper = Path(raw).expanduser()
        is_black = state.black_screen
        if not is_black and not wallpaper.is_file():
            raise NoCurrentWallpaperError(
                f"the current wallpaper file is missing: {wallpaper}; "
                "use 'previous' to restore an earlier wallpaper, or run 'next' to apply a new one"
            )
        _cancel_if_requested(cancelled)
        setter = DesktopSetter(dry_run=dry_run)
        if is_black:
            # Re-apply the black screen the same way 'black-screen' applied it.
            if setter.supports_solid_black(profile.desktop):
                setter.apply_black(None, profile.desktop)
            else:
                if not wallpaper.is_file():
                    raise NoCurrentWallpaperError(
                        f"the current black-screen file is missing: {wallpaper}; "
                        "run 'black-screen' to compose it again"
                    )
                setter.apply_black(wallpaper, profile.desktop)
        else:
            setter.apply(wallpaper, profile.desktop)
        lockscreen_note = ""
        if wallpaper.is_file():
            lockscreen_note = _mirror_lockscreen(profile, wallpaper, dry_run=dry_run)
        monitors = detect_monitors()
        if not dry_run:
            # The current wallpaper is active again for this exact layout.
            state.last_topology = topology_fingerprint(monitors)
    return SwitchResult(
        profile.name,
        wallpaper,
        list(state.last_images),
        monitors,
        applied=not dry_run,
        action="redraw-current",
        lockscreen_note=lockscreen_note,
    )


def _compose_recorded_images(
    profile: Profile,
    monitors: list[Monitor],
    images: list[str],
    output: Path,
) -> tuple[Path, list[OverlayPanel] | None]:
    """Recompose the recorded source images for the current monitor layout.

    ``images`` is the list of source pictures of the wallpaper that is (or was
    last) active, in the order they were applied for the previous layout. The
    composition follows the same per-mode rules a normal switch uses; monitors
    beyond the end of the recorded list reuse the last recorded picture (or
    picture chunk) so no monitor is left without a wallpaper.
    """
    mode = profile.mode
    if mode == "span":
        wallpaper = compose_span(
            monitors,
            images[0],
            output,
            bar_color=profile.bar_color,
            fit_mode=profile.fit_mode,
        )
        return wallpaper, [panel_for_span(monitors, images[0])]
    if mode == "same":
        selections = {monitor.name: images[0] for monitor in monitors}
        wallpaper = compose_per_monitor(
            monitors,
            selections,
            output,
            bar_color=profile.bar_color,
            fit_mode=profile.fit_mode,
        )
        return wallpaper, panels_for_monitors(monitors, selections)
    if mode in ("shared", "per-monitor"):
        selections = {
            monitor.name: images[index] if index < len(images) else images[-1]
            for index, monitor in enumerate(monitors)
        }
        wallpaper = compose_per_monitor(
            monitors,
            selections,
            output,
            bar_color=profile.bar_color,
            fit_mode=profile.fit_mode,
        )
        return wallpaper, panels_for_monitors(monitors, selections)
    if mode in ("montage", "collage", "postcard", "polaroid"):
        if mode == "montage":
            count = 4
        elif mode == "collage":
            count = profile.collage_count
        elif mode == "postcard":
            count = profile.postcard_count
        else:
            count = profile.polaroid_count
        if mode == "postcard" and profile.postcard_span or mode == "polaroid" and profile.polaroid_span:
            per_monitor = {monitors[0].name: images}
        else:
            per_monitor = {}
            for index, monitor in enumerate(monitors):
                chunk = images[index * count : (index + 1) * count]
                if len(chunk) != count:
                    # Fewer pictures recorded than this monitor needs (the
                    # layout gained monitors): reuse the last recorded chunk.
                    chunk = images[-count:] if len(images) >= count else images
                per_monitor[monitor.name] = list(chunk)
        if mode == "montage":
            wallpaper = compose_montage(
                monitors,
                per_monitor,
                output,
                bar_color=profile.bar_color,
                fit_mode=profile.fit_mode,
            )
        elif mode == "collage":
            wallpaper = compose_collage(
                monitors,
                per_monitor,
                output,
                bar_color=profile.bar_color,
                fit_mode=profile.fit_mode,
                count=count,
            )
        elif mode == "postcard":
            wallpaper = compose_postcard(
                monitors,
                per_monitor,
                output,
                bar_color=profile.bar_color,
                size=profile.postcard_size,
                span=profile.postcard_span,
                tilt=profile.postcard_tilt,
                background=profile.postcard_background,
                captions=profile.postcard_captions,
                rng=None,
            )
        else:
            wallpaper = compose_polaroid(
                monitors,
                per_monitor,
                output,
                bar_color=profile.bar_color,
                size=profile.polaroid_size,
                span=profile.polaroid_span,
                tilt=profile.polaroid_tilt,
                background=profile.polaroid_background,
                captions=profile.polaroid_captions,
                rng=None,
            )
        # Multi-picture layouts have no single picture to describe, like the
        # normal switch path.
        return wallpaper, None
    raise ValueError(f"unsupported profile mode for topology redraw: {mode!r}")


def _topology_redraw(
    profile_name: str,
    monitors: list[Monitor],
    fingerprint: str,
) -> SwitchResult | None:
    """Re-apply the recorded current wallpaper for a new monitor layout.

    Recomposes the wallpaper's own source pictures for the new layout (the
    same pipeline a normal switch finishes with: compose, effect, overlays,
    activate, lock-screen mirror). If a recorded source picture is no longer
    on disk (for example a pruned web-source cache file), the already-composed
    wallpaper file is re-applied instead. Returns None when there is nothing
    left to apply; the new layout is recorded in every path so the loop does
    not retry on the next tick.
    """
    cfg = load_config()
    profile = cfg.get_profile(profile_name)
    working_directory = ensure_configured_working_directory(cfg)
    with state_transaction() as state:
        images = [str(path) for path in state.last_images if str(path).strip()]
        if not images:
            state.last_topology = fingerprint
            return None
        sources_present = [path for path in images if is_usable_image(Path(path).expanduser())]
        lockscreen_note = ""
        overlay_note = ""
        if len(sources_present) == len(images):
            wallpaper_path, next_slot = _next_wallpaper_path(
                profile,
                state,
                dry_run=False,
                working_directory=working_directory,
            )
            wallpaper, overlay_panels = _compose_recorded_images(
                profile,
                monitors,
                images,
                wallpaper_path,
            )
            lockscreen_note, overlay_note = _apply_composed_wallpaper(
                profile,
                wallpaper,
                dry_run=False,
                rng=None,
                cancelled=None,
                monitors=monitors,
                overlay_panels=overlay_panels,
            )
            if next_slot is not None:
                state.wallpaper_slot = next_slot
            state.last_wallpaper = str(wallpaper)
        else:
            fallback = (
                Path(state.last_wallpaper).expanduser() if state.last_wallpaper else None
            )
            if fallback is None or not fallback.is_file():
                state.last_topology = fingerprint
                return None
            wallpaper = fallback
            DesktopSetter(dry_run=False).apply(wallpaper, profile.desktop)
            lockscreen_note = _mirror_lockscreen(profile, wallpaper, dry_run=False)
        state.last_topology = fingerprint
        return SwitchResult(
            profile.name,
            wallpaper,
            images,
            monitors,
            applied=True,
            action="topology-redraw",
            lockscreen_note=lockscreen_note,
            overlay_note=overlay_note,
        )


def refresh_on_topology_change(profile_name: str | None = None) -> SwitchResult | None:
    """Re-apply the current wallpaper if the monitor layout changed.

    Returns a redraw result when the connected monitor set or geometry
    differs from the layout the current wallpaper was applied for and the
    profile has the topology-change refresh enabled; None when nothing
    changed or nothing is applicable. Detection failure fails open (returns
    None) so a broken xrandr cannot stall the background loop. While the
    desktop is black, or no wallpaper is recorded yet, the new layout is
    only recorded.
    """
    cfg = load_config()
    profile = cfg.get_profile(profile_name)
    if not profile.redraw_on_topology_change:
        return None
    try:
        monitors = detect_monitors()
    except Exception:
        return None
    if not monitors:
        return None
    fingerprint = topology_fingerprint(monitors)
    state = load_state()
    if fingerprint == state.last_topology:
        return None
    if not state.last_images or state.black_screen:
        # Nothing to re-apply (no recorded wallpaper, or the desktop is
        # intentionally black): record the layout and wait for a real switch.
        with state_transaction() as transaction:
            transaction.last_topology = fingerprint
        return None
    return _topology_redraw(profile.name, monitors, fingerprint)


def compute_shuffled_assignments(
    assigned: dict[str, list[str]],
    rng: random.Random | random.SystemRandom | None = None,
) -> tuple[dict[str, list[str]], bool]:
    """Redistribute per-monitor folders across the assigned monitors.

    Every folder that is explicitly assigned to a monitor moves into one shared
    pool, which is shuffled and dealt back out so that each monitor keeps the
    number of folders it already had (monitors are dealt in sorted name order).
    Monitors with no explicit assignment are not part of the mapping and keep
    falling back to the profile's shared folders. Returns the new mapping and
    whether anything changed.
    """

    random_source = rng or random.SystemRandom()
    ordered = sorted(assigned)
    counts = [len(assigned[monitor]) for monitor in ordered]
    pool = [folder for monitor in ordered for folder in assigned[monitor]]
    random_source.shuffle(pool)
    shuffled: dict[str, list[str]] = {}
    cursor = 0
    for monitor, count in zip(ordered, counts):
        shuffled[monitor] = list(pool[cursor : cursor + count])
        cursor += count
    changed = any(shuffled[monitor] != list(assigned[monitor]) for monitor in ordered)
    return shuffled, changed


def _shuffle_note(old_map: dict[str, list[str]], new_map: dict[str, list[str]]) -> str:
    parts = []
    for monitor in sorted(set(old_map) | set(new_map)):
        parts.append(f"{monitor}: {', '.join(old_map.get(monitor, [])) or '(none)'} -> {', '.join(new_map.get(monitor, [])) or '(none)'}")
    return "shuffled per-monitor folders (" + "; ".join(parts) + ")"


def shuffle_monitor_assignments(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    rng: random.Random | random.SystemRandom | None = None,
) -> SwitchResult:
    """Shuffle the profile's per-monitor folder assignments.

    The folders explicitly assigned to each monitor are redistributed across
    the assigned monitors, keeping each monitor's folder count. When the
    shuffled mapping differs from the saved one, a live call persists it and
    immediately applies a new wallpaper (like a manual switch) so the shuffled
    assignment is visible on the desktop; a mapping that shuffles to itself is
    reported as unchanged and applies nothing. Dry runs preview a randomly
    computed mapping without saving or applying. Only the Per-monitor layout
    uses per-monitor assignments, so other layouts are rejected.
    """

    cfg = load_config()
    profile = cfg.get_profile(profile_name)
    if profile.mode != "per-monitor":
        raise ShuffleNotApplicableError(
            f"shuffling monitor assignments only applies to the Per-monitor layout; "
            f"profile {profile.name!r} is currently set to {profile.mode!r}"
        )
    assigned = {monitor: list(folders) for monitor, folders in profile.monitor_folders.items() if folders}
    if len(assigned) < 2:
        raise NoShufflableMonitorsError(
            f"profile {profile.name!r} has per-monitor folders for {len(assigned)} monitor; "
            "assign folders to at least two monitors to shuffle"
        )
    state = load_state()
    monitors = detect_monitors()
    if dry_run:
        shuffled, changed = compute_shuffled_assignments(assigned, rng)
        if not changed:
            return SwitchResult(
                profile.name,
                Path(state.last_wallpaper or ""),
                list(state.last_images),
                monitors,
                applied=False,
                action="shuffle-monitor",
                shuffle_note="per-monitor folders unchanged after shuffle; no new wallpaper would be applied",
            )
        return SwitchResult(
            profile.name,
            Path(state.last_wallpaper or ""),
            list(state.last_images),
            monitors,
            applied=False,
            action="shuffle-monitor",
            shuffle_note=f"planned: {_shuffle_note(assigned, shuffled)}",
        )
    path = config_file()
    fresh_assigned: dict[str, list[str]] = {}
    new_map: dict[str, list[str]] = {}
    changed = False
    with locked_file(lock_path_for(path)):
        config = Config.from_dict(read_json_unlocked(path)) if path.exists() else Config.default()
        fresh_profile = config.get_profile(profile_name)
        if fresh_profile.mode != "per-monitor":
            raise ShuffleNotApplicableError(
                f"shuffling monitor assignments only applies to the Per-monitor layout; "
                f"profile {fresh_profile.name!r} is currently set to {fresh_profile.mode!r}"
            )
        fresh_assigned = {monitor: list(folders) for monitor, folders in fresh_profile.monitor_folders.items() if folders}
        if len(fresh_assigned) < 2:
            raise NoShufflableMonitorsError(
                f"profile {fresh_profile.name!r} has per-monitor folders for {len(fresh_assigned)} monitor; "
                "assign folders to at least two monitors to shuffle"
            )
        new_map, changed = compute_shuffled_assignments(fresh_assigned, rng)
        if changed:
            fresh_profile.monitor_folders = {monitor: list(folders) for monitor, folders in new_map.items()}
            atomic_write_json_unlocked(path, config.to_dict())
    if not changed:
        return SwitchResult(
            profile.name,
            Path(state.last_wallpaper or ""),
            list(state.last_images),
            monitors,
            applied=False,
            action="shuffle-monitor",
            shuffle_note="per-monitor folders unchanged after shuffle; no new wallpaper was applied",
        )
    result = switch_once(profile.name)
    result.action = "shuffle-monitor"
    result.shuffle_note = _shuffle_note(fresh_assigned, new_map)
    return result


def pause() -> RuntimeState:
    with state_transaction() as state:
        state.paused = True
        return RuntimeState.from_dict(state.to_dict())


def toggle_pause() -> RuntimeState:
    """Flip the paused flag without applying a wallpaper.

    Unlike :func:`resume`, toggling back to running does not immediately
    switch pictures: the background loop applies the next rotation on its
    normal cadence. This keeps the Pause/Resume hotkey predictable.
    """
    with state_transaction() as state:
        state.paused = not state.paused
        return RuntimeState.from_dict(state.to_dict())


def _create_staged_output(output: Path) -> tuple[int, Path]:
    """Create a same-directory staging file while honoring the caller's umask."""
    for _ in range(100):
        staged = output.with_name(f".{output.name}.{secrets.token_hex(8)}.tmp")
        try:
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        except FileExistsError:
            continue
        return fd, staged
    raise FileExistsError(f"Could not create a staging file beside: {output}")


def save_current_wallpaper(destination: str | Path, *, overwrite: bool = False) -> Path:
    """Atomically copy a stable snapshot of the current wallpaper to a PNG file."""
    output = Path(destination).expanduser()
    if output.suffix.lower() != ".png":
        raise ValueError("Saved wallpaper destination must use a .png extension")
    output.parent.mkdir(parents=True, exist_ok=True)
    destination_mode: int | None = None
    try:
        destination_info = output.lstat()
    except FileNotFoundError:
        pass
    else:
        if stat.S_ISDIR(destination_info.st_mode):
            raise ValueError("Saved wallpaper destination must be a PNG file path, not a directory")
        if stat.S_ISLNK(destination_info.st_mode):
            raise ValueError("Saved wallpaper destination must not be a symbolic link")
        if not stat.S_ISREG(destination_info.st_mode):
            raise ValueError("Saved wallpaper destination must be a regular file")
        if not overwrite:
            raise FileExistsError(f"Destination already exists: {output}")
        destination_mode = stat.S_IMODE(destination_info.st_mode) & 0o777

    staged: Path | None = None
    try:
        # Live rotations hold this same lock while composing the alternating cache
        # slots. Keep it until the snapshot is fully staged so neither slot can be
        # overwritten midway through this copy.
        with state_transaction() as state:
            if not state.last_wallpaper:
                raise RuntimeError("No current wallpaper is available; run 'next' first")

            source = Path(state.last_wallpaper).expanduser()
            if not source.is_file():
                raise FileNotFoundError(f"Current wallpaper file is missing: {source}")
            if source.resolve() == output.resolve():
                raise ValueError("Saved wallpaper destination must differ from the current cache file")

            with source.open("rb") as source_file:
                fd, staged = _create_staged_output(output)
                with os.fdopen(fd, "wb") as staged_file:
                    if destination_mode is not None:
                        os.fchmod(staged_file.fileno(), destination_mode)
                    shutil.copyfileobj(source_file, staged_file)
                    staged_file.flush()
                    os.fsync(staged_file.fileno())

        if overwrite:
            # Replace the completed snapshot atomically. If a symlink is created in
            # the narrow race after validation, os.replace replaces the link itself
            # rather than following its target.
            os.replace(staged, output)
        else:
            # The staging file lives beside the output, so this hard link is an
            # atomic no-clobber install on the same filesystem.
            try:
                os.link(staged, output)
            except FileExistsError as exc:
                raise FileExistsError(f"Destination already exists: {output}") from exc
        return output.resolve()
    finally:
        try:
            if staged is not None:
                staged.unlink()
        except FileNotFoundError:
            pass


def resume(profile_name: str | None = None, *, dry_run: bool = False) -> SwitchResult:
    return switch_once(profile_name, dry_run=dry_run, clear_black=True)


def _handle_topology_change_once(profile_name: str | None, dry_run: bool) -> None:
    """One topology-change check from the background loop; never raises.

    A redraw result only re-applies the *current* wallpaper for the new
    monitor layout — it never picks a new picture and never clears a black
    screen. Dry runs never touch the desktop, so the check is skipped there.
    """
    if dry_run:
        return
    try:
        result = refresh_on_topology_change(profile_name)
    except Exception as exc:
        print(f"Mint Background Switcher error: {exc}", flush=True)
        return
    if result is None:
        return
    print(
        f"Monitor layout changed; re-applied the current wallpaper for "
        f"{len(result.monitors)} monitor(s)",
        flush=True,
    )
    if result.lockscreen_note:
        print(result.lockscreen_note, flush=True)
    if result.overlay_note:
        print(result.overlay_note, flush=True)


def _watched_sleep(
    seconds: float,
    profile: Profile,
    dry_run: bool,
    has_wallpaper: bool,
) -> None:
    """Sleep for the loop interval, waking periodically for the topology check.

    The interval is sliced into TOPOLOGY_POLL_SECONDS chunks only when a
    redraw is actually possible — the profile enables the topology-change
    refresh, a wallpaper is recorded to re-apply, and this is not a dry run.
    Every other path is a plain sleep, so unchanged layouts cost nothing and
    dry runs behave exactly like before.
    """
    if dry_run or not profile.redraw_on_topology_change or not has_wallpaper:
        time.sleep(seconds)
        return
    remaining = seconds
    while remaining > 0:
        chunk = min(remaining, TOPOLOGY_POLL_SECONDS)
        time.sleep(chunk)
        remaining -= chunk
        _handle_topology_change_once(profile.name, dry_run)


def run_loop(
    profile_name: str | None = None,
    *,
    dry_run: bool = False,
    defer_first: bool = False,
    first_delay_min_seconds: float = 0.0,
    skip_first: bool = False,
) -> None:
    cfg: Config = load_config()
    profile = cfg.get_profile(profile_name)
    print(f"Running Mint Background Switcher profile {profile.name!r}; interval={profile.interval_minutes} minute(s)")
    # The per-profile startup delay (JBS-style) postpones the first scheduled
    # change by a user-set number of minutes; 0 keeps the historic behavior of
    # rotating on the normal schedule. A safe-start (defer_first) additionally
    # floors the first change at one full rotation interval.
    startup_floor_seconds = profile.startup_delay_minutes * 60.0
    if defer_first or startup_floor_seconds > 0:
        delay = max(startup_floor_seconds, first_delay_min_seconds, 5.0)
        if defer_first:
            delay = max(delay, profile.interval_minutes * 60.0)
        if startup_floor_seconds > 0:
            print(
                f"Startup delay is {profile.startup_delay_minutes:g} minute(s); "
                f"first scheduled change in {delay:.0f} second(s)",
                flush=True,
            )
        else:
            print(f"Deferring first wallpaper change for {delay:.0f} second(s)", flush=True)
        # The topology check still applies during the startup delay: a monitor
        # plugged in before the first scheduled change gets the recorded
        # wallpaper re-drawn for the new layout while we wait.
        try:
            startup_state = load_state()
            has_wallpaper = bool(startup_state.last_images) and not startup_state.black_screen
        except Exception:
            has_wallpaper = False
        _watched_sleep(delay, profile, dry_run, has_wallpaper)
    while True:
        state = load_state()
        cfg = load_config()
        profile = cfg.get_profile(profile_name)
        # Dry-run previews keep their historic behavior and never trigger the
        # scheduled black screen or its automatic resume.
        night_action = "off" if dry_run else night_schedule_action(profile, state, datetime.now())
        # Run conditions only pause *scheduled* switching in this loop; manual
        # switches (Save & Apply Now, `next`, resume) always apply. Probes are
        # fail-open by design, and detection failure here must not stop the
        # background loop either: an exception means "no condition holds".
        if dry_run:
            suppressed_reasons: list[str] = []
        else:
            try:
                suppressed_reasons = active_run_conditions(profile)
            except Exception:
                suppressed_reasons = []
        retry_delay = min(max(profile.interval_minutes * 60.0, 5.0), 60.0)
        rotated_this_tick = False
        if night_action == "enter":
            try:
                result = black_screen(profile.name, reason="night")
                state = load_state()
                print(
                    f"Night schedule active; keeping the desktop black until {profile.night_end} local time",
                    flush=True,
                )
                if result.lockscreen_note:
                    print(result.lockscreen_note, flush=True)
                if result.overlay_note:
                    print(result.overlay_note, flush=True)
            except Exception as exc:
                print(f"Mint Background Switcher error: {exc}", flush=True)
        elif night_action == "exit":
            if suppressed_reasons:
                # The window ended, but run conditions still hold; the next
                # tick retries the resume once they clear.
                print(
                    f"Night schedule ended, but scheduled switching is paused ({'; '.join(suppressed_reasons)}); "
                    "will resume as soon as the conditions clear",
                    flush=True,
                )
            else:
                try:
                    result = switch_once(profile.name)
                    state = load_state()
                    rotated_this_tick = True
                    print("Night schedule ended; resuming rotation", flush=True)
                    if result.lockscreen_note:
                        print(result.lockscreen_note, flush=True)
                    if result.overlay_note:
                        print(result.overlay_note, flush=True)
                    if result.post_switch_note:
                        print(result.post_switch_note, flush=True)
                    if result.source_note:
                        print(result.source_note, flush=True)
                except CollectionUnavailableError as exc:
                    print(
                        f"{exc}; keeping the current wallpaper and retrying on the next tick",
                        flush=True,
                    )
                except Exception as exc:
                    print(f"Mint Background Switcher error: {exc}", flush=True)
        if state.black_screen:
            # While black there is nothing to re-apply, so the topology check
            # is disabled for this sleep (it would only record the layout).
            _watched_sleep(retry_delay, profile, dry_run, False)
            continue
        if rotated_this_tick:
            _watched_sleep(
                max(profile.interval_minutes * 60.0, 5.0),
                profile,
                dry_run,
                bool(state.last_images) and not state.black_screen,
            )
            continue
        if not state.paused:
            if suppressed_reasons:
                # Do not consume the rotate-at-startup skip while suppressed,
                # mirroring the pause/black-screen handling.
                print(
                    f"Wallpaper switch paused ({'; '.join(suppressed_reasons)}); will retry sooner",
                    flush=True,
                )
            elif skip_first:
                # Rotate-at-startup is off: keep the current background and let
                # the normal interval take over. Black-screen/pause cycles do not
                # consume the skip, so resuming from either still switches on time.
                skip_first = False
                print("Rotate at startup is off; keeping the current background until the next interval", flush=True)
            else:
                try:
                    result = switch_once(profile.name, dry_run=dry_run)
                    print(f"Generated {result.wallpaper} for {len(result.monitors)} monitor(s)", flush=True)
                    if result.lockscreen_note:
                        print(result.lockscreen_note, flush=True)
                    if result.overlay_note:
                        print(result.overlay_note, flush=True)
                    if result.post_switch_note:
                        print(result.post_switch_note, flush=True)
                    if result.source_note:
                        print(result.source_note, flush=True)
                except CollectionUnavailableError as exc:
                    print(
                        f"{exc}; keeping the current wallpaper and retrying on the next tick",
                        flush=True,
                    )
                except Exception as exc:
                    print(f"Mint Background Switcher error: {exc}", flush=True)
        has_wallpaper = bool(state.last_images) and not state.black_screen
        if suppressed_reasons:
            # Retry on a short cadence so a clearing condition resumes the
            # schedule without waiting a full interval. The topology check
            # still applies: pausing scheduled switching does not mean the
            # desktop should keep a stretched wallpaper after a monitor change.
            _watched_sleep(retry_delay, profile, dry_run, has_wallpaper)
        else:
            _watched_sleep(max(profile.interval_minutes * 60.0, 5.0), profile, dry_run, has_wallpaper)
