"""Read-only diagnostics report for troubleshooting.

The report gathers environment, configuration, and runtime facts from
this machine: detected desktop, live monitors, installation files,
runtime state, profile summaries, tool availability, current condition
detector values, hotkey registration, autostart state, web source
cache statistics, and the startup log tail. Collection never mutates
anything, and every section is fail-open: a probe that cannot run
reports its problem instead of aborting the whole report.

The report is meant to be shared in support requests, so it is
deliberately privacy-bounded: web source URLs are masked to
``scheme://host`` (path, query, fragment, and any embedded
credentials are never included), and the post-switch command value is
never included — only whether one is set.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import APP_NAME, __version__
from .config import load_config
from .desktop import detect_desktop
from .hotkeys import HOTKEY_ACTIONS, hotkey_binding_for, registered_hotkey_actions
from .library_index import root_availability_state
from .monitor import detect_monitors
from .paths import (
    application_desktop_file,
    autostart_file,
    config_file,
    state_file,
    startup_guard_file,
    startup_log_file,
)
from .run_conditions import (
    power_state,
    process_running,
    remote_session_active,
    session_idle_seconds,
    session_locked,
)
from .state import load_state
from .sources import web_source_cache_dir, web_source_cache_stats
from .updater import read_autostart_preference
from .working_storage import configured_working_directory

#: How many startup log lines the report includes (newest last).
STARTUP_LOG_TAIL_LINES = 20


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def mask_web_url(url: object) -> str:
    """Mask a web source URL to ``scheme://host`` for safe sharing.

    The path, query, fragment, and any userinfo are stripped: feed and
    image URLs can embed credentials or private identifiers. Unusable
    values are reported without their content.
    """

    text = str(url or "").strip()
    if not text:
        return "<empty>"
    try:
        parsed = urlparse(text)
        if parsed.scheme in ("http", "https") and parsed.hostname:
            host = parsed.hostname
            if parsed.port:
                host = f"{host}:{parsed.port}"
            return f"{parsed.scheme}://{host}"
    except ValueError:
        pass
    return "<unparseable URL>"


def _path_entry(path: Path) -> dict:
    return {"path": str(path), "exists": path.exists()}


def _product_section() -> dict:
    return {
        "name": APP_NAME,
        "version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "executable": sys.executable,
    }


def _desktop_section() -> dict:
    xrandr_available = bool(shutil.which("xrandr"))
    section: dict = {
        "detected": detect_desktop(),
        "xrandr": "available" if xrandr_available else "not found",
        "monitors": [
            {
                "name": monitor.name,
                "width": monitor.width,
                "height": monitor.height,
                "x": monitor.x,
                "y": monitor.y,
                "primary": monitor.primary,
            }
            for monitor in detect_monitors()
        ],
    }
    if not xrandr_available:
        section["note"] = "xrandr not found; the monitor list is the built-in fallback, not the live layout"
    return section


def _installation_section() -> dict:
    return {
        "config_file": _path_entry(config_file()),
        "state_file": _path_entry(state_file()),
        "startup_log": _path_entry(startup_log_file()),
        "startup_guard": _path_entry(startup_guard_file()),
        "autostart_entry": _path_entry(autostart_file()),
        "application_menu_entry": _path_entry(application_desktop_file()),
    }


def _working_directory_section() -> dict:
    working = configured_working_directory(load_config())
    section: dict = {"path": str(working), "exists": working.exists()}
    try:
        usage = shutil.disk_usage(working if working.exists() else working.parent)
        section["total_bytes"] = usage.total
        section["free_bytes"] = usage.free
    except OSError:
        pass
    return section


def _runtime_section() -> dict:
    state = load_state()
    return {
        "active_profile": state.active_profile,
        "paused": state.paused,
        "black_screen": state.black_screen,
        "black_reason": state.black_reason,
        "last_wallpaper": state.last_wallpaper,
        "wallpaper_slot": state.wallpaper_slot,
        "first_run_seen": state.first_run_seen,
        "history_entries": {
            profile: len(entries) for profile, entries in sorted(state.wallpaper_history.items())
        },
    }


def _condition_flags(profile) -> list[str]:
    flags: list[tuple[str, bool]] = [
        ("a named process is running", bool(str(profile.suppress_process or "").strip())),
        ("on battery", bool(profile.suppress_on_battery)),
        ("remote/VNC session", bool(profile.suppress_remote_session)),
        ("idle-only", bool(profile.idle_only)),
        ("locked/screensaver", bool(profile.suppress_when_locked)),
    ]
    return [label for label, enabled in flags if enabled]


def _profiles_section() -> dict:
    cfg = load_config()
    profiles: list[dict] = []
    for name in sorted(cfg.profiles):
        profile = cfg.profiles[name]
        web_sources = [
            {
                "masked_url": mask_web_url(entry.get("url")),
                "type": entry.get("type", "url"),
            }
            for entry in profile.web_sources
        ]
        # Enabled local sources that are missing or unreadable right now
        # (temporary-unavailability handling): disabled sources are
        # intentionally offline and never reported here.
        enabled_sources = [
            *profile.enabled_shared_folders,
            *(
                folder
                for folders in profile.enabled_monitor_folders.values()
                for folder in folders
            ),
        ]
        unavailable_sources = [
            str(path) for path in enabled_sources if root_availability_state(str(path)) != "available"
        ]
        profiles.append(
            {
                "name": name,
                "active": name == cfg.active_profile,
                "mode": profile.mode,
                "interval_minutes": profile.interval_minutes,
                "fit_mode": profile.fit_mode,
                "shared_sources": [str(path) for path in profile.shared_folders],
                "unavailable_sources": unavailable_sources,
                "monitor_sources": {
                    monitor: [str(path) for path in folders]
                    for monitor, folders in sorted(profile.monitor_folders.items())
                },
                "web_sources": web_sources,
                "conditions": _condition_flags(profile),
                "post_switch_command": "set" if str(profile.post_switch_command or "").strip() else "not set",
                "pixabay_api_key": "set" if str(profile.pixabay_api_key or "").strip() else "not set",
                "unsplash_api_key": "set" if str(profile.unsplash_api_key or "").strip() else "not set",
                "flickr_api_key": "set" if str(profile.flickr_api_key or "").strip() else "not set",
                "immich_api_key": "set" if str(profile.immich_api_key or "").strip() else "not set",
            }
        )
    return {"active_profile": cfg.active_profile, "profiles": profiles}


def _tools_section() -> dict:
    return {
        tool: ("available" if shutil.which(tool) else "not found")
        for tool in ("xrandr", "gsettings", "xprintidle", "gdbus")
    }


def _conditions_now_section() -> dict:
    """Current values of the condition detectors, one fail-open probe each."""

    section: dict = {"power": None, "remote_session": None, "idle_seconds": None, "locked": None}
    try:
        section["power"] = power_state()
    except Exception:  # fail open
        pass
    try:
        section["remote_session"] = remote_session_active()
    except Exception:  # fail open
        pass
    try:
        idle = session_idle_seconds()
        section["idle_seconds"] = None if idle is None else int(round(idle))
    except Exception:  # fail open
        pass
    try:
        section["locked"] = session_locked(detect_desktop())
    except Exception:  # fail open
        pass
    try:
        profile = load_config().get_profile()
        name = str(profile.suppress_process or "").strip()
        if name:
            section["watched_process"] = {"name": name, "running": process_running(name)}
    except Exception:  # fail open
        pass
    return section


def _hotkeys_section() -> dict:
    section: dict = {"gsettings": "available" if shutil.which("gsettings") else "not found"}
    try:
        section["registered"] = registered_hotkey_actions()
    except Exception:  # fail open
        section["registered"] = []
    try:
        profile = load_config().get_profile()
        section["bindings"] = {key: hotkey_binding_for(profile, key) for key in HOTKEY_ACTIONS}
    except Exception:  # fail open
        section["bindings"] = {}
    return section


def _autostart_section() -> dict:
    try:
        preference = read_autostart_preference()
        return {"enabled": preference.enabled, "tray_mode": preference.tray}
    except Exception:  # fail open
        return {"enabled": False, "note": "the autostart entry could not be read"}


def _cache_section() -> dict:
    cfg = load_config()
    working = configured_working_directory(cfg)
    stats = web_source_cache_stats(web_source_cache_dir(working))
    return {
        "directory": stats.cache_dir,
        "picture_count": stats.picture_count,
        "picture_bytes": stats.picture_bytes,
        "sidecar_count": stats.sidecar_count,
        "sidecar_bytes": stats.sidecar_bytes,
        "temp_file_count": stats.temp_file_count,
        "temp_file_bytes": stats.temp_file_bytes,
        "web_proxy": cfg.web_proxy,
    }


def _startup_log_tail_section() -> dict:
    path = startup_log_file()
    if not path.exists():
        return {"lines": []}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"lines": [], "error": "unreadable"}
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    return {"lines": lines[-STARTUP_LOG_TAIL_LINES:]}


def collect_diagnostics() -> dict:
    """Collect the full diagnostics report (read-only, fail-open per section)."""

    report: dict = {
        "product": _product_section(),
        "generated_at": _now_iso(),
    }
    builders = (
        ("desktop", _desktop_section),
        ("installation", _installation_section),
        ("working_directory", _working_directory_section),
        ("runtime", _runtime_section),
        ("profiles", _profiles_section),
        ("tools", _tools_section),
        ("conditions_now", _conditions_now_section),
        ("hotkeys", _hotkeys_section),
        ("autostart", _autostart_section),
        ("cache", _cache_section),
        ("startup_log_tail", _startup_log_tail_section),
    )
    for key, builder in builders:
        try:
            report[key] = builder()
        except Exception as exc:  # fail open: one broken probe never kills the report
            report[key] = {"error": f"{type(exc).__name__}: {exc}"}
    return report


def _yes_no(value: object) -> str:
    return "yes" if value else "no"


def _bytes_label(size: object) -> str:
    try:
        value = float(size)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "unknown"
    if value < 0:
        return "unknown"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return "unknown"


def _header(lines: list[str], title: str) -> None:
    lines.append(title)
    lines.append("-" * len(title))


def render_report(report: dict) -> str:
    """Render the report as a plain-text document (safe to paste or share)."""

    lines: list[str] = []
    add = lines.append
    add(f"{APP_NAME} diagnostics")
    add(f"Generated: {report.get('generated_at') or 'unknown'}")
    add("")

    product = report.get("product") or {}
    _header(lines, "Product")
    add(f"- Version: {product.get('version', 'unknown')}")
    add(f"- Python: {product.get('python', 'unknown')}")
    add(f"- Platform: {product.get('platform', 'unknown')}")
    add("")

    desktop = report.get("desktop")
    if isinstance(desktop, dict) and "error" not in desktop:
        _header(lines, "Desktop")
        add(f"- Detected: {desktop.get('detected', 'unknown')}")
        add(f"- xrandr: {desktop.get('xrandr', 'unknown')}")
        for monitor in desktop.get("monitors", []):
            primary = " (primary)" if monitor.get("primary") else ""
            add(
                f"- Monitor {monitor.get('name', '?')}: "
                f"{monitor.get('width', '?')}x{monitor.get('height', '?')}+"
                f"{monitor.get('x', 0)}+{monitor.get('y', 0)}{primary}"
            )
        if desktop.get("note"):
            add(f"- Note: {desktop['note']}")
        add("")
    else:
        _header(lines, "Desktop")
        add(f"- unavailable: {desktop.get('error', 'unknown error') if isinstance(desktop, dict) else 'unknown'}")
        add("")

    installation = report.get("installation") or {}
    _header(lines, "Installation")
    for label in (
        "config_file",
        "state_file",
        "startup_log",
        "startup_guard",
        "autostart_entry",
        "application_menu_entry",
    ):
        entry = installation.get(label)
        if not isinstance(entry, dict):
            continue
        add(f"- {label}: {entry.get('path', '?')} ({'exists' if entry.get('exists') else 'missing'})")
    add("")

    working = report.get("working_directory")
    if isinstance(working, dict) and "error" not in working:
        _header(lines, "Working directory")
        add(f"- Path: {working.get('path', '?')} ({'exists' if working.get('exists') else 'missing'})")
        if "total_bytes" in working and "free_bytes" in working:
            add(f"- Disk: {_bytes_label(working['free_bytes'])} free of {_bytes_label(working['total_bytes'])}")
        add("")
    else:
        _header(lines, "Working directory")
        add(f"- unavailable: {working.get('error', 'unknown error') if isinstance(working, dict) else 'unknown'}")
        add("")

    runtime = report.get("runtime")
    if isinstance(runtime, dict) and "error" not in runtime:
        _header(lines, "Runtime state")
        add(f"- Active profile: {runtime.get('active_profile') or 'none'}")
        add(f"- Paused: {_yes_no(runtime.get('paused'))}")
        add(f"- Black screen: {_yes_no(runtime.get('black_screen'))}")
        if runtime.get("black_reason"):
            add(f"- Black screen reason: {runtime['black_reason']}")
        add(f"- Last wallpaper: {runtime.get('last_wallpaper') or 'none yet'}")
        history = runtime.get("history_entries") or {}
        add(f"- Previous-wallpaper history: {', '.join(f'{name} {count}' for name, count in history.items()) or 'empty'}")
        add("")
    else:
        _header(lines, "Runtime state")
        add(f"- unavailable: {runtime.get('error', 'unknown error') if isinstance(runtime, dict) else 'unknown'}")
        add("")

    profiles = report.get("profiles")
    if isinstance(profiles, dict) and "error" not in profiles:
        _header(lines, "Profiles")
        for entry in profiles.get("profiles", []):
            active = " (active)" if entry.get("active") else ""
            add(f"- {entry.get('name', '?')}{active}: {entry.get('mode', '?')}, every {entry.get('interval_minutes', '?')} min, fit: {entry.get('fit_mode', '?')}")
            shared = entry.get("shared_sources") or []
            add(f"  Shared sources: {len(shared)}")
            for path in shared:
                add(f"    - {path}")
            for monitor, folders in (entry.get("monitor_sources") or {}).items():
                add(f"  Monitor {monitor}: {len(folders)} folder(s)")
                for path in folders:
                    add(f"    - {path}")
            unavailable = entry.get("unavailable_sources") or []
            if unavailable:
                add(f"  Unavailable sources (missing or unreadable right now): {len(unavailable)}")
                for path in unavailable:
                    add(f"    - {path}")
            web = entry.get("web_sources") or []
            feeds = sum(1 for item in web if item.get("type") == "feed")
            wallhavens = sum(1 for item in web if item.get("type") == "wallhaven")
            pixabay_searches = sum(1 for item in web if item.get("type") == "pixabay")
            unsplash_searches = sum(1 for item in web if item.get("type") == "unsplash")
            flickr_searches = sum(1 for item in web if item.get("type") == "flickr")
            immich_searches = sum(1 for item in web if item.get("type") == "immich")
            add(
                f"  Web sources: {len(web)} ({feeds} feed(s), {wallhavens} Wallhaven search(es), "
                f"{pixabay_searches} Pixabay search(es), {unsplash_searches} Unsplash search(es), "
                f"{flickr_searches} Flickr search(es), {immich_searches} Immich search(es)), shown masked"
            )
            for item in web:
                if item.get("type") == "feed":
                    kind = "feed"
                elif item.get("type") == "wallhaven":
                    kind = "Wallhaven search"
                elif item.get("type") == "pixabay":
                    kind = "Pixabay search"
                elif item.get("type") == "unsplash":
                    kind = "Unsplash search"
                elif item.get("type") == "flickr":
                    kind = "Flickr search"
                elif item.get("type") == "immich":
                    kind = "Immich search"
                else:
                    kind = "image URL"
                add(f"    - {item.get('masked_url', '?')} ({kind})")
            add(
                f"  Pixabay API key: {entry.get('pixabay_api_key', 'not set')} (value never included)"
            )
            add(
                f"  Unsplash API key: {entry.get('unsplash_api_key', 'not set')} (value never included)"
            )
            add(
                f"  Flickr API key: {entry.get('flickr_api_key', 'not set')} (value never included)"
            )
            add(
                f"  Immich API key: {entry.get('immich_api_key', 'not set')} (value never included)"
            )
            conditions = entry.get("conditions") or []
            add(f"  Conditions: {', '.join(conditions) or 'none'}")
            add(f"  Post-switch command: {entry.get('post_switch_command', 'not set')} (value never included)")
        add("")
    else:
        _header(lines, "Profiles")
        add(f"- unavailable: {profiles.get('error', 'unknown error') if isinstance(profiles, dict) else 'unknown'}")
        add("")

    tools = report.get("tools") or {}
    _header(lines, "Tools")
    for tool in ("xrandr", "gsettings", "xprintidle", "gdbus"):
        if tool in tools:
            add(f"- {tool}: {tools[tool]}")
    add("")

    conditions = report.get("conditions_now")
    if isinstance(conditions, dict) and "error" not in conditions:
        _header(lines, "Condition detectors (current values)")
        power = conditions.get("power")
        add(f"- Power: {power if power is not None else 'unavailable'}")
        remote = conditions.get("remote_session")
        add(f"- Remote/VNC session: {('yes' if remote else 'no') if remote is not None else 'unavailable'}")
        idle = conditions.get("idle_seconds")
        if idle is None:
            add("- Session idle: unavailable")
        else:
            add(f"- Session idle: {idle} s")
        locked = conditions.get("locked")
        add(f"- Locked/screensaver: {('yes' if locked else 'no') if locked is not None else 'unavailable'}")
        watched = conditions.get("watched_process")
        if isinstance(watched, dict):
            add(f"- Watched process {watched.get('name', '?')}: {'running' if watched.get('running') else 'not running'}")
        add("")
    else:
        _header(lines, "Condition detectors (current values)")
        add(f"- unavailable: {conditions.get('error', 'unknown error') if isinstance(conditions, dict) else 'unknown'}")
        add("")

    hotkeys = report.get("hotkeys") or {}
    _header(lines, "Hotkeys")
    add(f"- gsettings: {hotkeys.get('gsettings', 'unknown')}")
    registered = hotkeys.get("registered") or []
    add(f"- Registered: {', '.join(registered) or 'none'}")
    for key, binding in (hotkeys.get("bindings") or {}).items():
        add(f"- {key}: {binding}")
    add("")

    autostart = report.get("autostart") or {}
    _header(lines, "Autostart")
    if "note" in autostart:
        add(f"- {autostart['note']}")
    else:
        add(f"- Start at login: {_yes_no(autostart.get('enabled'))}{' (tray)' if autostart.get('tray_mode') else ''}")
    add("")

    cache = report.get("cache")
    if isinstance(cache, dict) and "error" not in cache:
        _header(lines, "Web source cache")
        add(f"- Directory: {cache.get('directory', '?')}")
        add(f"- Pictures: {cache.get('picture_count', 0)} ({_bytes_label(cache.get('picture_bytes'))})")
        add(f"- Feed records: {cache.get('sidecar_count', 0)} ({_bytes_label(cache.get('sidecar_bytes'))})")
        add(f"- Interrupted downloads: {cache.get('temp_file_count', 0)} ({_bytes_label(cache.get('temp_file_bytes'))})")
        add(f"- Web proxy: {cache.get('web_proxy') or 'none (direct connection)'}")
        add("")
    else:
        _header(lines, "Web source cache")
        add(f"- unavailable: {cache.get('error', 'unknown error') if isinstance(cache, dict) else 'unknown'}")
        add("")

    tail = report.get("startup_log_tail") or {}
    _header(lines, f"Startup log (last {STARTUP_LOG_TAIL_LINES} lines)")
    log_lines = tail.get("lines") or [] if isinstance(tail, dict) else []
    if log_lines:
        lines.extend(log_lines)
    else:
        add("- no startup log entries yet")
    add("")
    add("End of report. Generating this report did not change any settings or state.")
    return "\n".join(lines) + "\n"


def report_json(report: dict) -> str:
    """Serialize the report as sorted, indented JSON."""

    return json.dumps(report, indent=2, sort_keys=True)


def write_report(path: str | Path, report: dict | None = None, *, as_json: bool = False) -> Path:
    """Write the report (text by default, JSON with ``as_json``) atomically.

    The write is a temp-file-plus-replace in the destination directory, so
    a crash mid-write can never leave a truncated report file behind.
    """

    if report is None:
        report = collect_diagnostics()
    text = report_json(report) if as_json else render_report(report)
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink()
        except (FileNotFoundError, OSError):
            pass
    return target
