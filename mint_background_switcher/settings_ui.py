"""Simple Tk settings editor."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import copy
import dataclasses
import math
import os
import queue
import random
import shlex
import shutil
import subprocess
import threading
import tkinter as tk
import tkinter.font
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable

from . import APP_NAME, __version__, config_io, public_collections, updater
from .autostart import disable_autostart, enable_autostart, tray_command
from .config import (
    BAR_COLOR_CHOICES,
    COLLAGE_COUNT_MAX,
    COLLAGE_COUNT_MIN,
    DEFAULT_BLACK_HOTKEY,
    DEFAULT_COLLAGE_COUNT,
    DEFAULT_FADE_TRANSITION_SECONDS,
    DEFAULT_IDLE_SECONDS,
    DEFAULT_NIGHT_END,
    DEFAULT_NIGHT_START,
    DEFAULT_NEXT_HOTKEY,
    DEFAULT_PAUSE_HOTKEY,
    DEFAULT_POLAROID_OVERLAP,
    DEFAULT_POLAROID_SPACING,
    DEFAULT_PREVIOUS_HOTKEY,
    DEFAULT_REDRAW_HOTKEY,
    DEFAULT_STARTUP_DELAY_MINUTES,
    EFFECT_CHOICES,
    FIT_MODE_CHOICES,
    FIT_MODE_LABELS,
    FIT_MODE_LABEL_TO_VALUE,
    MAX_IGNORE_PATTERN_LENGTH,
    MAX_IGNORE_PATTERNS,
    MAX_DISABLED_SOURCES,
    MAX_IDLE_SECONDS,
    MAX_FADE_TRANSITION_SECONDS,
    MAX_INTERVAL_MINUTES,
    MIN_INTERVAL_MINUTES,
    MAX_POST_SWITCH_COMMAND_LENGTH,
    MAX_STARTUP_DELAY_MINUTES,
    MAX_SUPPRESS_PROCESS_LENGTH,
    MAX_EXCLUDED_SOURCE_PATHS,
    MAX_EXCLUDED_SOURCE_PATH_LENGTH,
    POSTCARD_BACKGROUND_CHOICES,
    Config,
    Profile,
    _coerce_pixabay_api_key,
    _coerce_unsplash_api_key,
    _coerce_flickr_api_key,
    _coerce_immich_api_key,
    _source_match_key,
    load_config,
    parse_night_time,
    save_config,
)
from .diagnostics import collect_diagnostics, render_report, write_report
from .help_topics import DEFAULT_TOPIC_KEY, list_topics, topic_for_tab
from .hotkeys import register_all_cinnamon_hotkeys
from .images import SUPPORTED_EXTENSIONS, SUPPORTED_TYPE_NAMES, is_usable_image
from .monitor import Monitor, detect_monitors
from .paths import config_file
from .service import (
    NoRestorableBackgroundError,
    RestorableBackgroundMissingError,
    RestorableBackgroundMismatchError,
    SwitchCancelled,
    black_screen,
    clear_background,
    clear_excluded_images,
    current_source_images,
    exclude_current_images,
    excluded_path_set,
    get_excluded_images,
    refresh_web_sources_now,
    remove_excluded_images,
    restore_background,
    save_current_wallpaper,
    set_web_proxy,
    switch_once,
    compute_shuffled_assignments,
)
from .sources import (
    FLICKR_SORTS,
    IMMICH_ORDER_LABELS,
    MAX_WEB_SOURCES,
    PIXABAY_CATEGORIES,
    PIXABAY_ORDERS,
    PIXABAY_ORIENTATIONS,
    UNSPLASH_ORDERS,
    UNSPLASH_ORIENTATIONS,
    WEB_FEED_TYPE,
    WEB_FLICKR_TYPE,
    WEB_IMMICH_TYPE,
    WEB_PIXABAY_TYPE,
    WEB_SOURCE_TYPE,
    WEB_UNSPLASH_TYPE,
    WEB_WALLHAVEN_TYPE,
    CachedPicture,
    all_web_source_entries,
    build_flickr_search_url,
    build_immich_search_url,
    build_pixabay_search_url,
    build_unsplash_search_url,
    build_wallhaven_search_url,
    flickr_search_field_errors,
    immich_search_field_errors,
    list_cached_pictures,
    normalize_web_proxy,
    pixabay_search_field_errors,
    unsplash_search_field_errors,
    validate_flickr_url,
    validate_immich_url,
    validate_pixabay_url,
    validate_unsplash_url,
    validate_wallhaven_url,
    validate_web_url,
    wallhaven_search_field_errors,
    web_source_cached_count,
    web_source_cache_dir,
)
from .state import is_first_run, load_state_unlocked, mark_first_run_seen
from .overlays import (
    DEFAULT_OVERLAY_CALENDAR_POSITION,
    DEFAULT_OVERLAY_CALENDAR_VIEW,
    MAX_NO_DRAW_ZONES,
    MAX_ZONE_COORD,
    NoDrawZone,
)
from .availability import CollectionUnavailableError, probe_folders
from .working_storage import (
    MARKER_FILENAME,
    WorkingDirectoryMigrationCancelled,
    configured_working_directory,
    create_working_directory,
    migrate_working_directory,
)

__all__ = ["MARKER_FILENAME", "SettingsApp"]


SETTINGS_WINDOW_TARGET_WIDTH = 1120
SETTINGS_WINDOW_TARGET_HEIGHT = 760
SETTINGS_WINDOW_MIN_WIDTH = 980
SETTINGS_WINDOW_MIN_HEIGHT = 680
SETTINGS_WINDOW_SCREEN_MARGIN_X = 80
SETTINGS_WINDOW_SCREEN_MARGIN_Y = 100
# Maximum characters shown in the settings status line; longer results are
# flattened to one line and truncated with an ellipsis.
STATUS_TEXT_LIMIT = 120
# Maximum characters for page-level status labels (collection download
# progress, no-draw-zone and exclusion messages, update status). Longer
# values — e.g. a long downloaded file name — are elided with a trailing
# ellipsis so the window's requested size never grows with user data.
PAGE_STATUS_TEXT_LIMIT = 120
# The Updates & About status label shares its row with the update buttons,
# so it gets the tightest cap to keep that row inside the pinned width.
UPDATE_STATUS_TEXT_LIMIT = 80
# Path-bearing status lines (export/import results) may keep more
# characters; their labels wrap inside a fixed-width box, so only the line
# count — and with it the requested height — is bounded.
PATH_STATUS_TEXT_LIMIT = 200
# Profile names are user-entered and unbounded. The scope labels that repeat
# the name on every page elide it so a long name cannot resize the window.
PROFILE_NAME_DISPLAY_LIMIT = 60
PROJECT_URL = "https://github.com/zenithchron/mint-background-switcher"
WORKING_DIRECTORY_STATUS_PATH_LIMIT = 64
# Read-only source row columns (structured source management, roadmap increment 4).
SOURCE_TREE_COLUMNS = ("type", "location", "scope", "availability")
# Used to label a missing shared source by its last-known kind.
_SOURCE_PICTURE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"})


def _web_source_display_type(kind: str) -> str:
    """Human label for one web source row."""
    if kind == WEB_FEED_TYPE:
        return "Feed"
    if kind == WEB_WALLHAVEN_TYPE:
        return "Wallhaven"
    if kind == WEB_PIXABAY_TYPE:
        return "Pixabay"
    if kind == WEB_UNSPLASH_TYPE:
        return "Unsplash"
    if kind == WEB_FLICKR_TYPE:
        return "Flickr"
    if kind == WEB_IMMICH_TYPE:
        return "Immich"
    return "Image URL"


# (display label, stored value) for the calendar overlay corner choice.
OVERLAY_CALENDAR_POSITION_CHOICES = (
    ("Bottom right", "bottom-right"),
    ("Bottom left", "bottom-left"),
    ("Top right", "top-right"),
    ("Top left", "top-left"),
)
# (display label, stored value) for the calendar overlay view choice:
# one month (current) or three months (previous, current, next), JBS
# one-/three-month calendar parity.
OVERLAY_CALENDAR_VIEW_CHOICES = (
    ("One month", "one-month"),
    ("Three months", "three-month"),
)
# (display label, API value) for the Wallhaven search dialog sort choice.
WALLHAVEN_SORT_CHOICES = (
    ("Date added", "date_added"),
    ("Relevance", "relevance"),
    ("Views", "views"),
    ("Favorites", "favorites"),
    ("Toplist", "toplist"),
    ("Random", "random"),
)
# Dialog label -> Flickr API ``sort`` value for the Add Flickr search
# dialog. The mapping is module-level so tests can pin it: "Relevance"
# must send the API's explicit ``relevance`` sort, not omit the parameter
# (an omitted sort falls back to the API default, date-posted-desc).
FLICKR_SORT_LABELS = {
    "Relevance": "relevance",
    "Recently posted": "date-posted-desc",
    "Most interesting": "interestingness-desc",
}

LAYOUT_CHOICES = (
    "shared",
    "same",
    "montage",
    "collage",
    "postcard",
    "polaroid",
    "per-monitor",
    "span",
)
LAYOUT_DESCRIPTIONS = {
    "shared": "Show a different image from the shared picture sources on each screen.",
    "same": "Show the same image from the shared picture sources on every screen.",
    "montage": "Arrange four images from the shared picture sources in a grid on each screen.",
    "collage": "Arrange pictures from the shared picture sources in a collage on each screen (choose how many per collage below).",
    "postcard": "Randomly place bare photos from the shared picture sources without frames or pins.",
    "polaroid": "Randomly place overlapping Polaroid-style prints from the shared picture sources.",
    "per-monitor": "Choose separate picture folders for individual screens.",
    "span": "Span one image from the shared picture sources across the complete virtual desktop.",
}
SUPPORTED_PICTURE_PATTERNS = " ".join(
    pattern
    for extension in SUPPORTED_EXTENSIONS
    for pattern in (f"*{extension}", f"*{extension.upper()}")
)


def _excluded_count_status(count: int, action: str | None = None) -> str:
    """Short user-facing sentence for the never-show-again list and its edits."""
    label = "picture" if count == 1 else "pictures"
    if action == "excluded":
        return f"Excluded {count} {label} from the current wallpaper."
    if action == "removed":
        return f"Removed {count} {label} from the never-show-again list."
    if action == "cleared":
        return f"Cleared {count} {label} from the never-show-again list."
    return f"{count} {label} will never show again for this profile."


def _elide(text: str, limit: int) -> str:
    """Bound a status string for display, truncating with an ellipsis.

    Values at or under the limit pass through unchanged. Longer values keep
    their beginning (status messages start with the action) and end with a
    single ellipsis character, so the result never exceeds the limit and the
    truncation is visible.
    """
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _active_working_directory_status(path: str | Path) -> str:
    """Describe the active folder without allowing a long path to resize Settings."""

    display = str(path)
    if len(display) > WORKING_DIRECTORY_STATUS_PATH_LIMIT:
        left = (WORKING_DIRECTORY_STATUS_PATH_LIMIT - 3) // 2
        right = WORKING_DIRECTORY_STATUS_PATH_LIMIT - left - 3
        display = f"{display[:left]}...{display[-right:]}"
    return f"Active: {display} - source images remain in their original folders."


def _web_proxy_status_text(proxy: str) -> str:
    """Describe the web proxy state without letting long input resize Settings."""

    value = (proxy or "").strip()
    if not value:
        return "No proxy set - web downloads use a direct connection."
    normalized = normalize_web_proxy(value)
    if normalized is None:
        return "Invalid proxy address. Use host:port or http://host:port (port 1-65535)."
    return f"Active: {normalized} - web picture sources and collection downloads route through it."


def _current_picture_path(path: str | Path) -> Path:
    """Resolve and revalidate one source recorded for the current wallpaper."""

    picture = Path(path).expanduser().resolve(strict=False)
    if not picture.is_file():
        raise FileNotFoundError(f"Current source picture is missing: {picture}")
    return picture


def _selected_source_picture(path: str | Path) -> Path:
    """Resolve and validate one picture selected for a shared source pool."""

    try:
        picture = Path(path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Could not access the selected picture: {path}") from exc
    if not picture.is_file():
        raise ValueError(f"The selected picture is not a regular file: {picture}")
    if picture.suffix.lower() not in SUPPORTED_EXTENSIONS:
        extensions = ", ".join(SUPPORTED_EXTENSIONS)
        raise ValueError(f"Choose a supported picture file ({extensions}).")
    if "\n" in str(picture) or "\r" in str(picture):
        raise ValueError("Picture paths containing line breaks are not supported.")
    if not is_usable_image(picture):
        raise ValueError("The selected file could not be read as a supported picture.")
    return picture


def _open_desktop_target(target: Path, *, failure_subject: str, recovery: str) -> Path:
    """Launch one validated path through xdg-open without invoking a shell."""

    opener = shutil.which("xdg-open")
    if opener is None:
        raise RuntimeError("xdg-open is unavailable; install xdg-utils to open source pictures or folders")
    process = subprocess.Popen(
        [opener, str(target)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
        shell=False,
    )
    try:
        return_code = process.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        # Some desktop openers remain attached to the launched application. Once
        # the validated opener has stayed alive this long, let the detached handoff
        # continue instead of blocking Settings or terminating the application.
        return target
    if return_code != 0:
        raise RuntimeError(
            f"xdg-open could not open {failure_subject} (exit status {return_code}). "
            f"{recovery}"
        )
    return target


def _open_picture(path: str | Path) -> Path:
    """Launch one existing picture through the desktop's default application."""

    picture = _current_picture_path(path)
    return _open_desktop_target(
        picture,
        failure_subject="the selected picture",
        recovery="Check the default image application.",
    )


def _open_containing_folder(path: str | Path) -> Path:
    """Launch the resolved parent folder for one existing current picture."""

    picture = _current_picture_path(path)
    return _open_desktop_target(
        picture.parent,
        failure_subject="the selected picture's containing folder",
        recovery="Check the desktop file manager.",
    )


def _monitor_window_rect(
    screen_width: int,
    screen_height: int,
    monitors: list[Monitor] | None = None,
    pointer_x: int | None = None,
    pointer_y: int | None = None,
) -> tuple[int, int, int, int] | None:
    """Return the monitor rectangle to use for opening the settings window."""

    if not monitors:
        return None

    choices: list[tuple[int, int, int, int, bool]] = []
    for monitor in monitors:
        x, y, width, height = monitor.logical_geometry
        if width > 0 and height > 0:
            choices.append((x, y, width, height, monitor.primary))
    if not choices:
        return None

    if pointer_x is not None and pointer_y is not None:
        for x, y, width, height, _primary in choices:
            if x <= pointer_x < x + width and y <= pointer_y < y + height:
                return (x, y, width, height)

    for x, y, width, height, primary in choices:
        if primary:
            return (x, y, width, height)

    x, y, width, height, _primary = sorted(choices, key=lambda rect: (rect[0], rect[1]))[0]
    return (x, y, width, height)


def _settings_window_geometry(
    screen_width: int,
    screen_height: int,
    requested_width: int = 0,
    requested_height: int = 0,
    monitor_rect: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int, int, int]:
    """Return initial width/height/x/y and safe minimum size for the settings window."""

    origin_x = 0
    origin_y = 0
    area_width = screen_width
    area_height = screen_height
    if monitor_rect is not None:
        origin_x, origin_y, monitor_width, monitor_height = monitor_rect
        if monitor_width > 0 and monitor_height > 0:
            area_width = monitor_width
            area_height = monitor_height

    usable_width = max(320, area_width - min(SETTINGS_WINDOW_SCREEN_MARGIN_X, max(0, area_width - 320)))
    usable_height = max(320, area_height - min(SETTINGS_WINDOW_SCREEN_MARGIN_Y, max(0, area_height - 320)))
    target_width = max(SETTINGS_WINDOW_TARGET_WIDTH, requested_width)
    target_height = max(SETTINGS_WINDOW_TARGET_HEIGHT, requested_height)
    min_width = min(SETTINGS_WINDOW_MIN_WIDTH, usable_width)
    min_height = min(SETTINGS_WINDOW_MIN_HEIGHT, usable_height)
    width = max(min(target_width, usable_width), min_width)
    height = max(min(target_height, usable_height), min_height)
    x = origin_x + max(0, (area_width - width) // 2)
    y = origin_y + max(0, (area_height - height) // 3)
    return width, height, x, y, min_width, min_height


class TwoRowNotebook(ttk.Frame):
    """Two-row tab bar for the settings pages.

    ``ttk.Notebook`` lays out its tabs in a single row, so this frame
    stacks two Notebook widgets as two tab rows. Each row's tab owns a
    one-pixel placeholder page; the real pages are managed in a single
    shared content area (:attr:`page_area`) and the page of the
    selected tab is raised to the front. Selecting a tab in either row
    highlights that row and dims the other one, so the active page is
    always obvious.

    The small Notebook-style API used by callers and tests is kept:
    ``select()``, ``select(page)``, ``tabs()``, ``tab(page, option)``
    and ``enable_traversal()``. Keyboard traversal (Ctrl+Tab /
    Ctrl+Shift+Tab) cycles through all pages in the canonical tab
    order, exactly like a single notebook did, no matter which control
    currently has the keyboard focus.
    """

    DIM_STYLE = "MbsDimmedTabRow.TNotebook"
    DIM_FOREGROUND = "#8f8f8f"

    def __init__(self, parent) -> None:
        super().__init__(parent)
        style = ttk.Style(self)
        style.configure(self.DIM_STYLE)
        style.configure(self.DIM_STYLE + ".Tab", foreground=self.DIM_FOREGROUND)
        style.map(
            self.DIM_STYLE + ".Tab",
            foreground=[
                ("disabled", self.DIM_FOREGROUND),
                ("active", self.DIM_FOREGROUND),
                ("pressed", self.DIM_FOREGROUND),
                ("selected", self.DIM_FOREGROUND),
            ],
        )
        self._top = ttk.Notebook(self)
        self._bottom = ttk.Notebook(self)
        self._top.grid(row=0, column=0, sticky="ew")
        self._bottom.grid(row=1, column=0, sticky="ew")
        self.page_area = ttk.Frame(self)
        self.page_area.grid(row=2, column=0, sticky="nsew")
        # Weighted row/column so pages clip to the window like the old
        # ttk.Notebook did: grid cells then shrink to the content area instead
        # of keeping a page's full requested width and overflowing the window
        # when font metrics (e.g. CI DejaVu) make a page wider than 944 px.
        self.page_area.rowconfigure(0, weight=1)
        self.page_area.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.columnconfigure(0, weight=1)
        self._page_row: dict[str, ttk.Notebook] = {}
        self._page_tab: dict[str, str] = {}
        self._labels: dict[str, tuple[str, int]] = {}
        self._by_path: dict[str, Any] = {}
        self._order: list[str] = []
        self._row_sel: dict[int, str] = {}
        self.current: Any = None
        self._traversal_ready = False
        self.bind("<Control-Tab>", self._cycle_forward)
        self.bind("<Control-Shift-Tab>", self._cycle_backward)
        # X11 reports Shift+Tab as the ISO_Left_Tab keysym; bind both so the
        # reverse traversal works on X11, Wayland, and macOS alike.
        self.bind("<Control-Shift-ISO_Left_Tab>", self._cycle_backward)

    def _cycle_forward(self, _event: "tk.Event") -> str:
        """Advance to the next page and stop the event chain.

        Returning "break" prevents a toplevel-level traversal binding from
        cycling a second time when the focused widget already handles the
        key (the two-row frame or one of the inner row notebooks).
        """

        self._cycle(1)
        return "break"

    def _cycle_backward(self, _event: "tk.Event") -> str:
        """Return to the previous page and stop the event chain."""

        self._cycle(-1)
        return "break"

    @property
    def rows(self) -> tuple[ttk.Notebook, ttk.Notebook]:
        """The two tab-row notebooks, top row first."""

        return self._top, self._bottom

    def add_tab(self, page, text: str, underline: int = 0, row: str = "top") -> str:
        """Register an already-created page frame as a tab of the given row.

        The page must be a child of :attr:`page_area`; it is gridded into
        the shared content area here. Returns the row's tab id.
        """

        if row not in ("top", "bottom"):
            raise ValueError(f"unknown tab row: {row}")
        notebook = self._top if row == "top" else self._bottom
        placeholder = tk.Frame(notebook, height=1)
        notebook.add(placeholder, text=text, underline=underline)
        tab_id = str(notebook.tabs()[-1])
        self._row_sel[id(notebook)] = str(notebook.select())
        page_path = str(page)
        self._page_row[page_path] = notebook
        self._page_tab[page_path] = tab_id
        self._labels[page_path] = (text, underline)
        self._by_path[page_path] = page
        self._order.append(page_path)
        page.grid(row=0, column=0, sticky="nsew")
        if self.current is None:
            self._set_current(page_path)
        else:
            page.grid_forget()
        return tab_id

    def select(self, page=None) -> str:
        """Select a page (widget or path); without an argument report it.

        Mirrors ``ttk.Notebook.select``: returns the selected page's path.
        """

        if page is None:
            return str(self.current) if self.current is not None else ""
        page_path = str(page)
        if page_path not in self._page_row:
            raise tk.TclError(f"invalid tab page: {page_path}")
        self._set_current(page_path)
        return page_path

    def tabs(self) -> list[str]:
        """All page paths in the canonical (top row, then bottom row) order."""

        return list(self._order)

    def tab(self, page, option: str):
        """Return a tab option (``text`` or ``underline``) for a page."""

        page_path = str(page)
        try:
            text, underline = self._labels[page_path]
        except KeyError:
            raise tk.TclError(f"invalid tab page: {page_path}") from None
        if option == "text":
            return text
        if option == "underline":
            return underline
        raise tk.TclError(f"unknown option {option}")

    def enable_traversal(self) -> None:
        """Wire tab-change sync and keyboard traversal.

        Call once, after all :meth:`add_tab` calls.
        """

        if self._traversal_ready:
            return
        self._traversal_ready = True
        for notebook in (self._top, self._bottom):
            notebook.bind(
                "<<NotebookTabChanged>>",
                lambda _event, row_notebook=notebook: self._on_tab_change(row_notebook),
                add=True,
            )
            notebook.bind(
                "<ButtonRelease-1>",
                lambda _event, row_notebook=notebook: self._on_row_click(row_notebook),
            )
            # Traversal is bound here as well as on the frame: after a tab
            # click, keyboard focus is on the inner notebook, and real key
            # events are delivered to the focused window, whose bindtags do
            # not include intermediate frames.
            notebook.bind("<Control-Tab>", self._cycle_forward)
            notebook.bind("<Control-Shift-Tab>", self._cycle_backward)
            notebook.bind("<Control-Shift-ISO_Left_Tab>", self._cycle_backward)
        # A toplevel-level binding is the only place every focused control
        # (page entries, buttons, and the window itself) shares: a binding
        # on the two-row frame or the row notebooks never fires while focus
        # sits inside a page, which is where keyboard users actually are.
        # The handlers return "break", so pages, rows, and the frame keep
        # exactly one advance per keypress instead of double-cycling.
        toplevel = self.winfo_toplevel()
        toplevel.bind("<Control-Tab>", self._cycle_forward)
        toplevel.bind("<Control-Shift-Tab>", self._cycle_backward)
        toplevel.bind("<Control-Shift-ISO_Left_Tab>", self._cycle_backward)
        if self.current is None and self._order:
            self._set_current(self._order[0])

    def _on_row_click(self, notebook: ttk.Notebook) -> None:
        """Activate the row the user clicked, even if its tab is already its native selection.

        A click on the tab a row already shows selected generates no
        ``<<NotebookTabChanged>>`` event, so the row must be activated
        explicitly when the current page lives in the other row.
        """

        selected = str(notebook.select())
        for page_path, tab_id in self._page_tab.items():
            if self._page_row[page_path] is notebook and tab_id == selected:
                self._row_sel[id(notebook)] = selected
                if str(self.current) != page_path:
                    self._set_current(page_path)
                return

    def _set_current(self, page_path: str) -> None:
        new_page = self._by_path[page_path]
        old_page = self.current
        self.current = new_page
        notebook = self._page_row[page_path]
        self._top.configure(style=self.DIM_STYLE if notebook is self._bottom else "TNotebook")
        self._bottom.configure(style=self.DIM_STYLE if notebook is self._top else "TNotebook")
        self._row_sel[id(notebook)] = self._page_tab[page_path]
        if str(notebook.select()) != self._page_tab[page_path]:
            notebook.select(self._page_tab[page_path])
        if old_page is new_page:
            new_page.tkraise()
            return
        if old_page is not None and old_page.winfo_manager() == "grid":
            old_page.grid_forget()
        if new_page.winfo_manager() != "grid":
            new_page.grid(row=0, column=0, sticky="nsew")
        new_page.tkraise()

    def _on_tab_change(self, notebook: ttk.Notebook) -> None:
        selected = str(notebook.select())
        if self._row_sel.get(id(notebook)) == selected:
            # Re-assertion of a selection this frame already knows about
            # (initial tab, or our own programmatic select) — not user input.
            return
        self._row_sel[id(notebook)] = selected
        for page_path, tab_id in self._page_tab.items():
            if self._page_row[page_path] is notebook and tab_id == selected:
                if str(self.current) != page_path:
                    self._set_current(page_path)
                return

    def _cycle(self, direction: int) -> str:
        if not self._order:
            return "break"
        if self.current is None:
            next_index = 0
        else:
            next_index = (self._order.index(str(self.current)) + direction) % len(self._order)
        self._set_current(self._order[next_index])
        return "break"



# How much shorter the fitted Location column keeps itself than the tree's
# full width. A stretch=True column instead re-requests the tree's whole
# allocation, and the theme border then lands the requested width *past* the
# allocation (912 requested in a 910 px allocation under the default theme;
# the clam theme's wider border is worse), which clips the tree under the
# fixed 944x668 test geometry. Fitting Location to allocation-minus-reserve
# keeps the requested width below the allocation under any theme while still
# handing Location every practical spare pixel.
_LOCATION_COLUMN_RESERVE = 16


def _bind_location_column_fit(tree: "ttk.Treeview", fixed_total: int) -> None:
    """Fit the Location column to the tree's live width as it is resized.

    The other columns keep their fixed widths (``fixed_total`` px together);
    Location absorbs the rest so long paths can use the full width of wide
    windows instead of clipping mid-path while the leftover sits empty in
    the final column.
    """

    def _fit(_event=None) -> None:
        width = tree.winfo_width()
        if width <= 1:  # not allocated yet
            return
        new_width = max(200, width - fixed_total - _LOCATION_COLUMN_RESERVE)
        if new_width != int(tree.column("location", "width")):
            tree.column("location", width=new_width)
            # A column-width change does not re-issue the tree's geometry
            # request: on a grow the request tracks the new columns, but on a
            # shrink it stays stale-high and the fixed-geometry assertion
            # (winfo_width() >= winfo_reqwidth()) fails by the delta. Re-
            # applying the tree's own height (always a value no-op here) makes
            # the treewidget re-issue its geometry request from the columns
            # just set, so the requested width can move downward too.
            tree.configure(height=tree.cget("height"))

    tree.bind("<Configure>", _fit)


def _apply_tree_row_height() -> None:
    """Give tree rows enough height for the default font to sit off the borders.

    The ttk treeview row height is a style option (``rowheight``) with a
    fixed 20 px default (Tk source: generic/ttk/ttkTreeview.c) that ignores
    font metrics and DPI scaling. On scaled sessions (for example a 150%
    Cinnamon display) the default font's linespace exceeds 20 px, so row
    text nearly touches the row borders and the table reads as a cramped
    block. Fit the rows to the live default font's linespace plus a little
    padding; at standard DPI this stays at or barely above the 20 px
    default.
    """
    font = tkinter.font.nametofont("TkDefaultFont")
    row_height = max(20, int(font.metrics()["linespace"]) + 6)
    ttk.Style().configure("Treeview", rowheight=row_height)


class SettingsApp(tk.Tk):
    # Fields that feed _profile_from_fields; changes to any of them make the
    # loaded profile dirty (safe edit lifecycle, roadmap increment 5).
    _PROFILE_FIELD_VARS = (
        "interval_var",
        "mode_var",
        "recursive_var",
        "min_image_size_var",
        "ignore_hidden_var",
        "ignore_patterns_var",
        "image_types_var",
        "sequential_var",
        "match_orientation_var",
        "rotate_on_startup_var",
        "startup_delay_var",
        "fade_transition_var",
        "night_black_screen_var",
        "night_start_var",
        "night_end_var",
        "mirror_lockscreen_var",
        "suppress_process_var",
        "suppress_process_name_var",
        "suppress_battery_var",
        "suppress_remote_var",
        "idle_only_var",
        "idle_seconds_var",
        "suppress_locked_var",
        "redraw_topology_var",
        "hotkey_var",
        "next_hotkey_var",
        "pause_hotkey_var",
        "previous_hotkey_var",
        "redraw_hotkey_var",
        "post_switch_command_var",
        "pixabay_api_key_var",
        "unsplash_api_key_var",
        "flickr_api_key_var",
        "immich_api_key_var",
        "desktop_var",
        "effect_var",
        "bar_color_var",
        "fit_mode_var",
        "postcard_background_var",
        "postcard_count_var",
        "postcard_size_var",
        "postcard_span_var",
        "postcard_tilt_var",
        "postcard_captions_var",
        "polaroid_count_var",
        "polaroid_size_var",
        "polaroid_span_var",
        "polaroid_tilt_var",
        "polaroid_captions_var",
        "polaroid_background_var",
        "polaroid_spacing_var",
        "polaroid_overlap_var",
        "collage_count_var",
        "overlay_title_var",
        "overlay_artist_var",
        "overlay_date_var",
        "overlay_calendar_var",
    )

    def __init__(self) -> None:
        super().__init__()
        _apply_tree_row_height()
        # Per-tree sequence numbers for in-flight availability probes, keyed
        # by id(tree); a newer refresh supersedes any probe it re-issues.
        self._availability_probe_seq: dict[int, int] = {}
        # The single open Help window, or None while help is closed.
        self._help_window: tk.Toplevel | None = None
        # The single open diagnostics report window, or None while closed.
        self._diagnostics_window: tk.Toplevel | None = None
        # The report's read-only text view, set when the window is created.
        self._diagnostics_text_view: tk.Text | None = None
        # Set while a background thread is gathering the diagnostics report.
        self._diagnostics_busy = False
        # The in-flight diagnostics collection thread, joined on completion.
        self._diagnostics_worker: threading.Thread | None = None
        # Set while the restore-background worker thread re-applies the
        # recorded pre-MBS desktop background.
        self._restore_background_busy = False
        self._restore_background_worker: threading.Thread | None = None
        # The most recent report shown in the diagnostics window.
        self._diagnostics_report: dict | None = None
        # First-run state must be captured before load_config() below, which
        # creates the config file on a fresh install (and thus ends the
        # first run). See is_first_run() in state.py.
        try:
            self._first_run: bool = is_first_run()
        except Exception:
            self._first_run = False  # first-run bookkeeping must never block the window
        self.title(f"{APP_NAME} Settings — {__version__}")
        self.config_data: Config = load_config()
        self.profile_var = tk.StringVar(value=self.config_data.active_profile)
        self.profile_scope_var = tk.StringVar()
        self.collections_profile_scope_var = tk.StringVar()
        self.interval_var = tk.StringVar()
        self.mode_var = tk.StringVar()
        self.recursive_var = tk.BooleanVar()
        self.min_image_size_var = tk.StringVar()
        self.ignore_hidden_var = tk.BooleanVar()
        self.ignore_patterns_var = tk.StringVar()
        self.excluded_source_paths_var = tk.StringVar()
        self.image_types_var = tk.StringVar()
        self.sequential_var = tk.BooleanVar()
        self.match_orientation_var = tk.BooleanVar()
        self.rotate_on_startup_var = tk.BooleanVar(value=True)
        self.startup_delay_var = tk.StringVar(value="0")
        self.fade_transition_var = tk.StringVar(value=str(DEFAULT_FADE_TRANSITION_SECONDS))
        self.night_black_screen_var = tk.BooleanVar(value=False)
        self.night_start_var = tk.StringVar(value=DEFAULT_NIGHT_START)
        self.night_end_var = tk.StringVar(value=DEFAULT_NIGHT_END)
        self.mirror_lockscreen_var = tk.BooleanVar(value=False)
        self.suppress_process_var = tk.BooleanVar(value=False)
        self.suppress_process_name_var = tk.StringVar()
        self.suppress_battery_var = tk.BooleanVar(value=False)
        self.suppress_remote_var = tk.BooleanVar(value=False)
        self.idle_only_var = tk.BooleanVar(value=False)
        self.idle_seconds_var = tk.StringVar(value=str(DEFAULT_IDLE_SECONDS))
        self.suppress_locked_var = tk.BooleanVar(value=False)
        self.redraw_topology_var = tk.BooleanVar(value=True)
        self.overlay_title_var = tk.BooleanVar(value=False)
        self.overlay_artist_var = tk.BooleanVar(value=False)
        self.overlay_date_var = tk.BooleanVar(value=False)
        self.overlay_calendar_var = tk.BooleanVar(value=False)
        self.overlay_calendar_position_var = tk.StringVar(
            value=OVERLAY_CALENDAR_POSITION_CHOICES[0][0]
        )
        self.overlay_calendar_view_var = tk.StringVar(
            value=OVERLAY_CALENDAR_VIEW_CHOICES[0][0]
        )
        self.no_draw_zones_status_var = tk.StringVar(value="")
        self._no_draw_zones_display: list[tuple[str, int, int, int, int]] = []
        self.hotkey_var = tk.StringVar()
        self.next_hotkey_var = tk.StringVar()
        self.pause_hotkey_var = tk.StringVar()
        self.previous_hotkey_var = tk.StringVar()
        self.redraw_hotkey_var = tk.StringVar()
        self.post_switch_command_var = tk.StringVar()
        self.pixabay_api_key_var = tk.StringVar()
        self.unsplash_api_key_var = tk.StringVar()
        self.flickr_api_key_var = tk.StringVar()
        self.immich_api_key_var = tk.StringVar()
        self.desktop_var = tk.StringVar()
        self.effect_var = tk.StringVar()
        self.bar_color_var = tk.StringVar()
        self.fit_mode_var = tk.StringVar(value=FIT_MODE_LABELS[FIT_MODE_CHOICES[0]])
        self.postcard_background_var = tk.StringVar(value=POSTCARD_BACKGROUND_CHOICES[0])
        self.postcard_count_var = tk.IntVar(value=4)
        self.postcard_size_var = tk.DoubleVar(value=0.5)
        self.postcard_span_var = tk.BooleanVar(value=False)
        self.postcard_tilt_var = tk.BooleanVar(value=True)
        self.postcard_captions_var = tk.BooleanVar(value=False)
        self.polaroid_count_var = tk.IntVar(value=4)
        self.polaroid_size_var = tk.DoubleVar(value=0.5)
        self.polaroid_span_var = tk.BooleanVar(value=False)
        self.collage_count_var = tk.IntVar(value=DEFAULT_COLLAGE_COUNT)
        self.polaroid_tilt_var = tk.BooleanVar(value=True)
        self.polaroid_captions_var = tk.BooleanVar(value=False)
        self.polaroid_background_var = tk.StringVar(value=POSTCARD_BACKGROUND_CHOICES[0])
        self.polaroid_spacing_var = tk.IntVar(value=round(DEFAULT_POLAROID_SPACING * 100))
        self.polaroid_overlap_var = tk.IntVar(value=round(DEFAULT_POLAROID_OVERLAP * 100))
        self.monitor_folder_var = tk.StringVar()
        self.update_status_var = tk.StringVar()
        first_collection = public_collections.PUBLIC_COLLECTIONS[0]
        self.collections_name_var = tk.StringVar(value=first_collection.name)
        self.collections_count_var = tk.IntVar(value=25)
        self.collections_root_var = tk.StringVar(
            value=str(Path.home() / "Pictures" / "Mint Background Switcher Collections")
        )
        self.collections_add_source_var = tk.BooleanVar(value=True)
        self.collections_description_var = tk.StringVar(value=first_collection.description)
        self.collections_status_var = tk.StringVar(value="Choose a collection and download folder.")
        working_directory = configured_working_directory(self.config_data)
        self.working_directory_var = tk.StringVar(value=str(working_directory))
        self.working_status_var = tk.StringVar(value=_active_working_directory_status(working_directory))
        self.web_proxy_var = tk.StringVar(value=str(getattr(self.config_data, "web_proxy", "") or ""))
        self.web_proxy_status_var = tk.StringVar(value=_web_proxy_status_text(self.web_proxy_var.get()))
        self.backup_status_var = tk.StringVar(value="No export, import, or reset done yet in this session.")
        self.unsaved_var = tk.StringVar(value="")
        self._loaded_profile: Profile | None = None
        self.monitor_folders_data: dict[str, list[str]] = {}
        self._update_busy = False
        self._update_worker: threading.Thread | None = None
        self._update_results: queue.Queue[
            tuple[Callable[[Any], None] | None, Any, str, Exception | None]
        ] = queue.Queue()
        self._apply_busy = False
        self._apply_worker: threading.Thread | None = None
        self._apply_cancel = threading.Event()
        self._migration_busy = False
        self._migration_worker: threading.Thread | None = None
        self._migration_cancel = threading.Event()
        self._collection_busy = False
        self._collection_worker: threading.Thread | None = None
        self._collection_cancel = threading.Event()
        self._web_refresh_busy = False
        self._web_refresh_worker: threading.Thread | None = None
        self._web_refresh_cancel = threading.Event()
        self._current_pictures_window: tk.Toplevel | None = None
        self._refresh_current_pictures: Callable[[], bool] | None = None
        self._excluded_display: list[str] = []
        self._operation_results: queue.Queue[tuple[str, Any, Exception | None]] = queue.Queue()
        self.detected_monitors = detect_monitors()
        self._build()
        # Bounded status text (roadmap increment 6, step 3): a long path,
        # downloaded file name, or profile name must never resize the window.
        # Capping before the initial geometry pass keeps the requested size
        # bounded from the first frame.
        self._cap_status_variable(self.update_status_var, UPDATE_STATUS_TEXT_LIMIT)
        self._cap_status_variable(self.collections_status_var, PAGE_STATUS_TEXT_LIMIT)
        self._cap_status_variable(self.status_var, STATUS_TEXT_LIMIT)
        self._cap_status_variable(self.no_draw_zones_status_var, PAGE_STATUS_TEXT_LIMIT)
        self._cap_status_variable(self.excluded_status_var, PAGE_STATUS_TEXT_LIMIT)
        self._cap_status_variable(self.web_proxy_status_var, PAGE_STATUS_TEXT_LIMIT)
        self._cap_status_variable(self.working_status_var, PATH_STATUS_TEXT_LIMIT)
        self._cap_status_variable(self.backup_status_var, PATH_STATUS_TEXT_LIMIT)
        self.profile_var.trace_add("write", self._refresh_profile_scope_labels)
        self.mode_var.trace_add("write", self._refresh_layout_workspace)
        self.postcard_span_var.trace_add("write", self._refresh_postcard_count_label)
        self.polaroid_span_var.trace_add("write", self._refresh_polaroid_count_label)
        # Safe edit lifecycle (roadmap increment 5): every field that feeds
        # _profile_from_fields reports changes so the unsaved-changes
        # indicator stays in step with the pending profile edit.
        for var_name in self._PROFILE_FIELD_VARS:
            getattr(self, var_name).trace_add("write", self._on_profile_field_change)
        self._refresh_profile_scope_labels()
        self.protocol("WM_DELETE_WINDOW", self._request_close)
        self._load_profile(self.profile_var.get())
        self._set_initial_window_geometry()
        self.after(100, self._poll_update_results)
        self.after(100, self._poll_operation_results)

    def _set_initial_window_geometry(self) -> None:
        self.update_idletasks()
        monitor_rect = _monitor_window_rect(
            self.winfo_screenwidth(),
            self.winfo_screenheight(),
            self._optional_attr("detected_monitors", []),
            self.winfo_pointerx(),
            self.winfo_pointery(),
        )
        width, height, x, y, min_width, min_height = _settings_window_geometry(
            self.winfo_screenwidth(),
            self.winfo_screenheight(),
            self.winfo_reqwidth(),
            self.winfo_reqheight(),
            monitor_rect,
        )
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(min_width, min_height)

    def _build(self) -> None:
        root = ttk.Frame(self, padding=6)
        root.pack(fill=tk.BOTH, expand=True)

        self.profile_context_frame = ttk.LabelFrame(
            root,
            text="Profile and layout",
            padding=(1, 2),
        )
        self.profile_context_frame.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(self.profile_context_frame, text="Profile").grid(row=0, column=0, sticky="w")
        self.profile_combo = ttk.Combobox(
            self.profile_context_frame,
            textvariable=self.profile_var,
            values=sorted(self.config_data.profiles),
            state="readonly",
            width=4,
        )
        self.profile_combo.grid(row=0, column=1, sticky="w", padx=(2, 4))
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)
        self.profile_new_button = ttk.Button(
            self.profile_context_frame,
            text="New",
            command=self._new_profile,
        )
        self.profile_new_button.grid(row=0, column=2, padx=0)
        self.profile_rename_button = ttk.Button(
            self.profile_context_frame,
            text="Edit",
            command=self._rename_profile,
        )
        self.profile_rename_button.grid(row=0, column=3, padx=0)
        self.profile_delete_button = ttk.Button(
            self.profile_context_frame,
            text="Del",
            command=self._delete_profile,
        )
        self.profile_delete_button.grid(row=0, column=4, padx=0)
        # Unsaved-changes indicator (empty while the loaded profile matches the fields).
        ttk.Label(self.profile_context_frame, textvariable=self.unsaved_var).grid(
            row=0, column=5, sticky="w"
        )
        ttk.Label(self.profile_context_frame, text="Layout:").grid(
            row=0,
            column=7,
            sticky="e",
            padx=(4, 0),
        )
        self.mode_menu = ttk.OptionMenu(
            self.profile_context_frame,
            self.mode_var,
            LAYOUT_CHOICES[0],
            *LAYOUT_CHOICES,
            command=lambda selected: self._select_layout(str(selected)),
        )
        self.mode_menu.grid(row=0, column=8, sticky="w", padx=2)
        self.profile_save_button = ttk.Button(
            self.profile_context_frame,
            text="Save Profile",
            command=self._save_current,
        )
        self.profile_save_button.grid(row=0, column=9, sticky="e", padx=(4, 0))
        self.profile_context_frame.columnconfigure(6, weight=1)

        self.notebook = TwoRowNotebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        # The nine pages live in the shared content area below the two tab rows.
        page_area = self.notebook.page_area
        self.sources_tab = ttk.Frame(page_area, padding=9)
        self.layout_tab = ttk.Frame(page_area, padding=12)
        self.overlays_tab = ttk.Frame(page_area, padding=12)
        self.rotation_tab = ttk.Frame(page_area, padding=2)
        self.conditions_tab = ttk.Frame(page_area, padding=12)
        self.excluded_tab = ttk.Frame(page_area, padding=12)
        self.collections_tab = ttk.Frame(page_area, padding=12)
        self.storage_tab = ttk.Frame(page_area, padding=12)
        self.about_tab = ttk.Frame(page_area, padding=12)
        # Retain the old attribute for third-party automation while the visible page is task-named.
        self.general_tab = self.sources_tab
        # Two rows: task-grouped top row, then the remaining pages, so no tab wraps or crowds.
        self.notebook.add_tab(self.sources_tab, text="Sources", underline=0, row="top")
        self.notebook.add_tab(self.layout_tab, text="Layout & Appearance", underline=0, row="top")
        self.notebook.add_tab(self.overlays_tab, text="Overlays", underline=0, row="top")
        self.notebook.add_tab(self.rotation_tab, text="Rotation & Shortcuts", underline=0, row="top")
        self.notebook.add_tab(self.conditions_tab, text="Conditions", underline=0, row="bottom")
        self.notebook.add_tab(self.excluded_tab, text="Never Show Again", underline=0, row="bottom")
        self.notebook.add_tab(self.collections_tab, text="Public Collections", underline=0, row="bottom")
        self.notebook.add_tab(self.storage_tab, text="Storage", underline=1, row="bottom")
        self.notebook.add_tab(self.about_tab, text="Updates & About", underline=0, row="bottom")
        self.notebook.enable_traversal()

        self.sources_scope_label = ttk.Label(
            self.sources_tab,
            textvariable=self.profile_scope_var,
            style="Heading.TLabel",
        )
        self.sources_scope_label.pack(anchor="w", pady=(0, 2))
        ttk.Label(
            self.sources_tab,
            text="Choose local folders and pictures for this profile. Source files remain read-only.",
            justify=tk.LEFT,
            wraplength=840,
        ).pack(anchor="w", pady=(0, 2))

        source_options = ttk.LabelFrame(self.sources_tab, text="Folder scanning", padding=(8, 2))
        source_options.pack(fill=tk.X, pady=(0, 1))
        self.recursive_checkbutton = ttk.Checkbutton(
            source_options,
            text="Scan folders recursively",
            variable=self.recursive_var,
        )
        self.recursive_checkbutton.grid(row=0, column=0, sticky="w")
        self.ignore_hidden_checkbutton = ttk.Checkbutton(
            source_options,
            text="Ignore hidden files and folders",
            variable=self.ignore_hidden_var,
        )
        self.ignore_hidden_checkbutton.grid(row=0, column=2, sticky="w")
        ttk.Label(source_options, text="Minimum image size:").grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.min_image_size_entry = ttk.Entry(source_options, textvariable=self.min_image_size_var, width=6)
        self.min_image_size_entry.grid(row=1, column=1, sticky="w", padx=5, pady=(2, 0))
        ttk.Label(
            source_options,
            text="px on the smallest side; 0 means no limit. Smaller pictures are skipped when the library is scanned.",
        ).grid(row=1, column=2, sticky="w", pady=(2, 0))
        ttk.Label(source_options, text="Ignore name patterns:").grid(row=2, column=0, sticky="w", pady=(2, 0))
        self.ignore_patterns_entry = ttk.Entry(
            source_options,
            textvariable=self.ignore_patterns_var,
            width=11,
        )
        self.ignore_patterns_entry.grid(row=2, column=1, sticky="w", padx=5, pady=(2, 0))
        ttk.Label(
            source_options,
            text="wildcards, comma-separated; for example thumb*.jpg",
        ).grid(row=2, column=2, sticky="w", pady=(2, 0))
        self.match_orientation_checkbutton = ttk.Checkbutton(
            source_options,
            text="Match monitor orientation",
            variable=self.match_orientation_var,
        )
        self.match_orientation_checkbutton.grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        ttk.Label(
            source_options,
            text="prefer landscape pictures on landscape monitors and portrait pictures on portrait monitors",
        ).grid(row=3, column=2, sticky="w", pady=(2, 0))
        ttk.Label(source_options, text="Image types:").grid(row=4, column=0, sticky="w", pady=(2, 0))
        self.image_types_entry = ttk.Entry(
            source_options,
            textvariable=self.image_types_var,
            width=12,
        )
        self.image_types_entry.grid(row=4, column=1, sticky="w", padx=5, pady=(2, 0))
        ttk.Label(
            source_options,
            text="comma-separated; for example jpg, png; empty means all supported types",
        ).grid(row=4, column=2, sticky="w", pady=(2, 0))
        ttk.Label(source_options, text="Excluded paths:").grid(row=5, column=0, sticky="w", pady=(2, 0))
        self.excluded_source_paths_entry = ttk.Entry(
            source_options,
            textvariable=self.excluded_source_paths_var,
            width=12,
        )
        self.excluded_source_paths_entry.grid(row=5, column=1, sticky="w", padx=5, pady=(2, 0))
        ttk.Label(
            source_options,
            text="comma-separated absolute folder or file paths; never chosen in rotation",
        ).grid(row=5, column=2, sticky="w", pady=(2, 0))
        source_options.columnconfigure(2, weight=1)

        shared_frame = ttk.LabelFrame(self.sources_tab, text="Shared picture sources", padding=2)
        shared_frame.pack(fill=tk.BOTH, expand=True, pady=1)
        ttk.Label(
            shared_frame,
            text=(
                "Folders and individual pictures used by Shared, Same, Montage, Collage, "
                "Postcard, Polaroid, and Span modes."
            ),
            justify=tk.LEFT,
            wraplength=860,
        ).pack(anchor="w")
        self._shared_sources_display: list[str] = []
        # Sources the user has temporarily disabled (JBS enable/disable parity).
        # Keyed by canonical path so a trailing-slash spelling difference in the
        # list cannot hide the state; the rows themselves stay in the display.
        self._disabled_sources_display: set[str] = set()
        # height=1 keeps the Sources page inside the fixed 944x668 window in
        # both ttk themes; the frame's expand=True grows the tree (and its
        # scrollbar stays live) with any spare page height.
        self.shared_sources_tree = ttk.Treeview(
            shared_frame,
            columns=SOURCE_TREE_COLUMNS,
            show="headings",
            selectmode="browse",
            height=1,
        )
        self._configure_source_tree(self.shared_sources_tree)
        shared_scroll = ttk.Scrollbar(shared_frame, orient=tk.VERTICAL, command=self.shared_sources_tree.yview)
        self.shared_sources_tree.configure(yscrollcommand=shared_scroll.set)
        shared_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.shared_sources_tree.pack(fill=tk.BOTH, expand=True)
        shared_buttons = ttk.Frame(shared_frame)
        shared_buttons.pack(fill=tk.X, pady=2)
        self.shared_add_folder_button = ttk.Button(
            shared_buttons,
            text="Add folder...",
            command=self._add_shared_folder,
        )
        self.shared_add_folder_button.pack(side=tk.LEFT)
        self.shared_add_picture_button = ttk.Button(
            shared_buttons,
            text="Add picture...",
            command=self._add_shared_picture,
        )
        self.shared_add_picture_button.pack(side=tk.LEFT, padx=4)
        self.shared_browse_drives_button = ttk.Button(
            shared_buttons,
            text="Browse hard drives...",
            command=self._add_shared_folder_from_root,
        )
        self.shared_browse_drives_button.pack(side=tk.LEFT)
        self.shared_remove_button = ttk.Button(
            shared_buttons,
            text="Remove",
            command=self._remove_selected_shared_source,
        )
        self.shared_remove_button.pack(side=tk.LEFT, padx=(8, 0))
        self.shared_reveal_button = ttk.Button(
            shared_buttons,
            text="Reveal",
            command=self._reveal_selected_shared_source,
        )
        self.shared_reveal_button.pack(side=tk.LEFT, padx=(8, 0))
        self.shared_disable_button = ttk.Button(
            shared_buttons,
            text="Disable",
            command=self._disable_selected_shared_source,
        )
        self.shared_disable_button.pack(side=tk.LEFT, padx=(8, 0))
        self.shared_enable_button = ttk.Button(
            shared_buttons,
            text="Enable",
            command=self._enable_selected_shared_source,
        )
        self.shared_enable_button.pack(side=tk.LEFT, padx=(8, 0))

        web_frame = ttk.LabelFrame(
            self.sources_tab,
            text="Web picture sources — URLs, feeds, and Wallhaven, Pixabay, Unsplash, Flickr, or Immich searches (http/https), cached in the working folder",
        )
        web_frame.pack(fill=tk.X)
        self._web_sources_display: list[tuple[str, str]] = []
        # height=1 keeps the fixed-geometry page unclipped in both themes;
        # the 20-entry cap limits the list length the rows must represent.
        # No column headers here: the shared list above carries the same
        # headings, and each row's Type value (Image URL / Feed) is
        # self-describing, so the header row would only cost vertical space.
        self.web_sources_tree = ttk.Treeview(
            web_frame,
            columns=SOURCE_TREE_COLUMNS,
            show="",
            selectmode="browse",
            height=1,
        )
        self._configure_source_tree(self.web_sources_tree)
        self.web_sources_tree.pack(fill=tk.X)
        web_entry_row = ttk.Frame(web_frame)
        web_entry_row.pack(fill=tk.X)
        # width=1 keeps the row's minimum demand low enough for the pinned
        # 944x668 geometry under CI font metrics (clam theme) with seven
        # buttons on the row; the entry is fill=X expand=True so it still
        # expands to fill the row on every real display. The "URL:" label
        # gives screen readers a name for the field (before 0.2.66 the
        # entry had no label at all and was announced as a bare entry);
        # its cost is covered by the shorter "Remove" button text (the
        # per-monitor row already used "Remove").
        ttk.Label(web_entry_row, text="URL:").pack(side=tk.LEFT)
        self.web_url_entry = ttk.Entry(web_entry_row, width=1)
        self.web_url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.web_add_url_button = ttk.Button(
            web_entry_row, text="Add URL", command=lambda: self._add_web_source_from_entry(WEB_SOURCE_TYPE)
        )
        self.web_add_url_button.pack(side=tk.LEFT)
        self.web_add_feed_button = ttk.Button(
            web_entry_row, text="Add feed", command=lambda: self._add_web_source_from_entry(WEB_FEED_TYPE)
        )
        self.web_add_feed_button.pack(side=tk.LEFT)
        self.web_add_wallhaven_button = ttk.Button(
            web_entry_row, text="Wallhaven", command=self._add_wallhaven_search
        )
        self.web_add_wallhaven_button.pack(side=tk.LEFT)
        self.web_remove_button = ttk.Button(
            web_entry_row,
            text="Remove",
            command=self._remove_selected_web_source,
        )
        self.web_remove_button.pack(side=tk.LEFT)
        self.web_refresh_button = ttk.Button(web_entry_row, text="Refresh Now", command=self._refresh_web_sources)
        self.web_refresh_button.pack(side=tk.LEFT)
        self.web_reveal_button = ttk.Button(
            web_entry_row,
            text="Reveal",
            command=self._reveal_selected_web_source,
        )
        self.web_reveal_button.pack(side=tk.LEFT)
        self.web_cached_pictures_button = ttk.Button(
            web_entry_row,
            text="Cached Pictures...",
            command=self._open_cached_pictures,
        )
        self.web_cached_pictures_button.pack(side=tk.LEFT)
        web_key_row = ttk.Frame(web_frame)
        web_key_row.pack(fill=tk.X)
        # One row carries all four keyed providers' groups (label + key
        # entry + add button each): a second key row would push the pinned
        # 944x668 geometry over the Sources page's vertical budget, and all
        # keys live and clear on the same page anyway. The labels are the
        # bare provider names (each entry sits between its label and the
        # same-named add button, so the field's meaning is unambiguous; the
        # dialogs and help topic explain that each field holds the
        # provider's free API key) and the entries are width=1 with
        # fill=X expand, keeping the four groups inside the pinned 944 px
        # width under CI's wider font metrics (the entries absorb the
        # slack). The labelframe title is kept at or under the v0.2.62
        # length so it does not push the window's requested width over the
        # pinned 1120 px target under CI metrics.
        ttk.Label(web_key_row, text="Pixabay").pack(side=tk.LEFT)
        self.pixabay_api_key_entry = ttk.Entry(web_key_row, textvariable=self.pixabay_api_key_var, width=1)
        self.pixabay_api_key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0))
        self.web_add_pixabay_button = ttk.Button(
            web_key_row, text="Pixabay", command=self._add_pixabay_search
        )
        self.web_add_pixabay_button.pack(side=tk.LEFT, padx=(2, 0))
        ttk.Label(web_key_row, text="Unsplash").pack(side=tk.LEFT, padx=(8, 0))
        self.unsplash_api_key_entry = ttk.Entry(web_key_row, textvariable=self.unsplash_api_key_var, width=1)
        self.unsplash_api_key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0))
        self.web_add_unsplash_button = ttk.Button(
            web_key_row, text="Unsplash", command=self._add_unsplash_search
        )
        self.web_add_unsplash_button.pack(side=tk.LEFT, padx=(2, 0))
        ttk.Label(web_key_row, text="Flickr").pack(side=tk.LEFT, padx=(8, 0))
        self.flickr_api_key_entry = ttk.Entry(web_key_row, textvariable=self.flickr_api_key_var, width=1)
        self.flickr_api_key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0))
        self.web_add_flickr_button = ttk.Button(
            web_key_row, text="Flickr", command=self._add_flickr_search
        )
        self.web_add_flickr_button.pack(side=tk.LEFT, padx=(2, 0))
        ttk.Label(web_key_row, text="Immich").pack(side=tk.LEFT, padx=(8, 0))
        self.immich_api_key_entry = ttk.Entry(web_key_row, textvariable=self.immich_api_key_var, width=1)
        self.immich_api_key_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 0))
        self.web_add_immich_button = ttk.Button(
            web_key_row, text="Immich", command=self._add_immich_search
        )
        self.web_add_immich_button.pack(side=tk.LEFT, padx=(2, 0))

        self.layout_scope_label = ttk.Label(
            self.layout_tab,
            textvariable=self.profile_scope_var,
            style="Heading.TLabel",
        )
        self.layout_scope_label.pack(anchor="w", pady=(0, 4))
        appearance = ttk.LabelFrame(self.layout_tab, text="Appearance", padding=(8, 4))
        appearance.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(appearance, text="Effect:").grid(row=0, column=0, sticky="w")
        self.effect_menu = ttk.OptionMenu(
            appearance,
            self.effect_var,
            EFFECT_CHOICES[0],
            *EFFECT_CHOICES,
        )
        self.effect_menu.grid(row=0, column=1, sticky="w", padx=(5, 20))
        ttk.Label(appearance, text="Letterbox bars:").grid(row=0, column=2, sticky="w")
        self.bar_color_menu = ttk.OptionMenu(
            appearance,
            self.bar_color_var,
            BAR_COLOR_CHOICES[0],
            *BAR_COLOR_CHOICES,
        )
        self.bar_color_menu.grid(row=0, column=3, sticky="w", padx=5)
        self.bar_color_help = ttk.Label(
            appearance,
            text="Blurred fills unused space with a softened copy while keeping the whole picture visible.",
            wraplength=500,
            justify=tk.LEFT,
        )
        self.bar_color_help.grid(row=1, column=2, columnspan=2, sticky="w", pady=(3, 0))
        ttk.Label(appearance, text="Display fit mode:").grid(row=1, column=0, sticky="w", pady=(3, 0))
        self.fit_mode_menu = ttk.OptionMenu(
            appearance,
            self.fit_mode_var,
            FIT_MODE_LABELS[FIT_MODE_CHOICES[0]],
            *(FIT_MODE_LABELS[value] for value in FIT_MODE_CHOICES),
        )
        self.fit_mode_menu.grid(row=1, column=1, sticky="w", padx=(5, 20), pady=(3, 0))
        appearance.columnconfigure(3, weight=1)

        self.layout_description_var = tk.StringVar(value=LAYOUT_DESCRIPTIONS[LAYOUT_CHOICES[0]])
        ttk.Label(
            self.layout_tab,
            text="Choose a layout above. This page always shows the options for the pending layout.",
            justify=tk.LEFT,
            wraplength=820,
        ).pack(anchor="w")
        self.layout_description_label = ttk.Label(
            self.layout_tab,
            textvariable=self.layout_description_var,
            justify=tk.LEFT,
            wraplength=820,
        )
        self.layout_description_label.pack(anchor="w", pady=(4, 6))
        self.layout_options_container = ttk.Frame(self.layout_tab)
        self.layout_options_container.pack(fill=tk.BOTH, expand=True)
        self.layout_panels: dict[str, ttk.Frame] = {
            mode: ttk.Frame(self.layout_options_container) for mode in LAYOUT_CHOICES
        }
        for mode in LAYOUT_CHOICES:
            if mode not in {"postcard", "polaroid", "per-monitor", "collage"}:
                ttk.Label(
                    self.layout_panels[mode],
                    text="This layout has no additional layout-specific options.",
                    justify=tk.LEFT,
                ).pack(anchor="w")

        photo_scale_style = ttk.Style(self)
        photo_scale_style.configure("ScatteredPhoto.Horizontal.TScale", sliderlength=36)

        postcard_panel = self.layout_panels["postcard"]
        self.postcard_options = ttk.LabelFrame(postcard_panel, text="Postcard options", padding=10)
        self.postcard_options.pack(fill=tk.X)
        postcard_layout_options = ttk.Frame(self.postcard_options)
        postcard_layout_options.pack(fill=tk.X)
        self.postcard_count_label = ttk.Label(postcard_layout_options, text="Postcard photos per screen:")
        self.postcard_count_label.pack(side=tk.LEFT)
        self.postcard_count_spinbox = ttk.Spinbox(
            postcard_layout_options,
            from_=1,
            to=100,
            textvariable=self.postcard_count_var,
            width=4,
        )
        self.postcard_count_spinbox.pack(side=tk.LEFT, padx=(5, 18))
        ttk.Label(postcard_layout_options, text="Photo size:").pack(side=tk.LEFT)
        ttk.Label(postcard_layout_options, text="Small").pack(side=tk.LEFT, padx=(5, 2))
        self.postcard_size_scale = ttk.Scale(
            postcard_layout_options,
            from_=0.0,
            to=1.0,
            variable=self.postcard_size_var,
            orient=tk.HORIZONTAL,
            length=180,
            style="ScatteredPhoto.Horizontal.TScale",
        )
        self.postcard_size_scale.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(postcard_layout_options, text="Large").pack(side=tk.LEFT, padx=(2, 0))
        self.postcard_span_checkbutton = ttk.Checkbutton(
            postcard_layout_options,
            text="Span across all screens",
            variable=self.postcard_span_var,
        )
        self.postcard_span_checkbutton.pack(side=tk.LEFT, padx=(18, 0))
        postcard_style_options = ttk.Frame(self.postcard_options)
        postcard_style_options.pack(fill=tk.X, pady=(8, 0))
        self.postcard_tilt_checkbutton = ttk.Checkbutton(
            postcard_style_options,
            text="Randomly tilt photos",
            variable=self.postcard_tilt_var,
        )
        self.postcard_tilt_checkbutton.pack(side=tk.LEFT)
        self.postcard_captions_checkbutton = ttk.Checkbutton(
            postcard_style_options,
            text="Show photo captions",
            variable=self.postcard_captions_var,
        )
        self.postcard_captions_checkbutton.pack(side=tk.LEFT, padx=(24, 0))
        ttk.Label(postcard_style_options, text="Background:").pack(side=tk.LEFT, padx=(24, 5))
        self.postcard_background_menu = ttk.OptionMenu(
            postcard_style_options,
            self.postcard_background_var,
            POSTCARD_BACKGROUND_CHOICES[0],
            *POSTCARD_BACKGROUND_CHOICES,
        )
        self.postcard_background_menu.pack(side=tk.LEFT)
        self.postcard_background_help = ttk.Label(
            self.postcard_options,
            text="Textured backgrounds are generated locally—no photographic texture or download.",
            justify=tk.LEFT,
            wraplength=820,
        )
        self.postcard_background_help.pack(anchor="w", pady=(6, 0))

        polaroid_panel = self.layout_panels["polaroid"]
        self.polaroid_options = ttk.LabelFrame(polaroid_panel, text="Polaroid options", padding=10)
        self.polaroid_options.pack(fill=tk.X)
        polaroid_layout_options = ttk.Frame(self.polaroid_options)
        polaroid_layout_options.pack(fill=tk.X)
        self.polaroid_count_label = ttk.Label(polaroid_layout_options, text="Polaroid photos per screen:")
        self.polaroid_count_label.pack(side=tk.LEFT)
        self.polaroid_count_spinbox = ttk.Spinbox(
            polaroid_layout_options,
            from_=1,
            to=100,
            textvariable=self.polaroid_count_var,
            width=4,
        )
        self.polaroid_count_spinbox.pack(side=tk.LEFT, padx=(5, 18))
        ttk.Label(polaroid_layout_options, text="Photo size:").pack(side=tk.LEFT)
        ttk.Label(polaroid_layout_options, text="Small").pack(side=tk.LEFT, padx=(5, 2))
        self.polaroid_size_scale = ttk.Scale(
            polaroid_layout_options,
            from_=0.0,
            to=1.0,
            variable=self.polaroid_size_var,
            orient=tk.HORIZONTAL,
            length=180,
            style="ScatteredPhoto.Horizontal.TScale",
        )
        self.polaroid_size_scale.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(polaroid_layout_options, text="Large").pack(side=tk.LEFT, padx=(2, 0))
        self.polaroid_span_checkbutton = ttk.Checkbutton(
            polaroid_layout_options,
            text="Span across all screens",
            variable=self.polaroid_span_var,
        )
        self.polaroid_span_checkbutton.pack(side=tk.LEFT, padx=(18, 0))
        polaroid_style_options = ttk.Frame(self.polaroid_options)
        polaroid_style_options.pack(fill=tk.X, pady=(8, 0))
        self.polaroid_tilt_checkbutton = ttk.Checkbutton(
            polaroid_style_options,
            text="Randomly tilt prints",
            variable=self.polaroid_tilt_var,
        )
        self.polaroid_tilt_checkbutton.pack(side=tk.LEFT)
        self.polaroid_captions_checkbutton = ttk.Checkbutton(
            polaroid_style_options,
            text="Show photo captions",
            variable=self.polaroid_captions_var,
        )
        self.polaroid_captions_checkbutton.pack(side=tk.LEFT, padx=(24, 0))
        ttk.Label(polaroid_style_options, text="Background:").pack(side=tk.LEFT, padx=(24, 5))
        self.polaroid_background_menu = ttk.OptionMenu(
            polaroid_style_options,
            self.polaroid_background_var,
            POSTCARD_BACKGROUND_CHOICES[0],
            *POSTCARD_BACKGROUND_CHOICES,
        )
        self.polaroid_background_menu.pack(side=tk.LEFT)
        polaroid_fit_options = ttk.Frame(self.polaroid_options)
        polaroid_fit_options.pack(fill=tk.X, pady=(8, 0))
        self.polaroid_spacing_label = ttk.Label(polaroid_fit_options, text="Minimum spacing:")
        self.polaroid_spacing_label.pack(side=tk.LEFT)
        self.polaroid_spacing_spinbox = ttk.Spinbox(
            polaroid_fit_options,
            from_=0,
            to=100,
            textvariable=self.polaroid_spacing_var,
            width=4,
        )
        self.polaroid_spacing_spinbox.pack(side=tk.LEFT, padx=(5, 2))
        ttk.Label(polaroid_fit_options, text="% of the smaller screen side").pack(
            side=tk.LEFT, padx=(0, 24)
        )
        self.polaroid_overlap_label = ttk.Label(polaroid_fit_options, text="Maximum overlap:")
        self.polaroid_overlap_label.pack(side=tk.LEFT)
        self.polaroid_overlap_spinbox = ttk.Spinbox(
            polaroid_fit_options,
            from_=0,
            to=100,
            textvariable=self.polaroid_overlap_var,
            width=4,
        )
        self.polaroid_overlap_spinbox.pack(side=tk.LEFT, padx=(5, 2))
        ttk.Label(polaroid_fit_options, text="% of a print").pack(side=tk.LEFT)
        self.polaroid_fit_help = ttk.Label(
            self.polaroid_options,
            text="Spacing keeps prints apart and the overlap limit caps how much one print may cover another (100% = no limit, the historic behavior). If no spot fits both limits, a print is placed anyway.",
            justify=tk.LEFT,
            wraplength=820,
        )
        self.polaroid_fit_help.pack(anchor="w", pady=(6, 0))
        self.polaroid_background_help = ttk.Label(
            self.polaroid_options,
            text="Textured backgrounds are generated locally—no photographic texture or download.",
            justify=tk.LEFT,
            wraplength=820,
        )
        self.polaroid_background_help.pack(anchor="w", pady=(6, 0))

        collage_panel = self.layout_panels["collage"]
        self.collage_options = ttk.LabelFrame(collage_panel, text="Collage options", padding=10)
        self.collage_options.pack(fill=tk.X)
        collage_layout_options = ttk.Frame(self.collage_options)
        collage_layout_options.pack(fill=tk.X)
        self.collage_count_label = ttk.Label(collage_layout_options, text="Pictures per collage:")
        self.collage_count_label.pack(side=tk.LEFT)
        self.collage_count_spinbox = ttk.Spinbox(
            collage_layout_options,
            from_=COLLAGE_COUNT_MIN,
            to=COLLAGE_COUNT_MAX,
            textvariable=self.collage_count_var,
            width=4,
        )
        self.collage_count_spinbox.pack(side=tk.LEFT, padx=(5, 0))
        self.collage_count_help = ttk.Label(
            self.collage_options,
            text="Each screen gets its own collage of that many pictures "
            f"({COLLAGE_COUNT_MIN}-{COLLAGE_COUNT_MAX}; {DEFAULT_COLLAGE_COUNT} keeps the classic asymmetric mosaic).",
            justify=tk.LEFT,
            wraplength=820,
        )
        self.collage_count_help.pack(anchor="w", pady=(6, 0))

        monitor_frame = ttk.LabelFrame(self.layout_panels["per-monitor"], text="Per-monitor folders", padding=6)
        monitor_frame.pack(fill=tk.BOTH, expand=True)
        monitors = self.detected_monitors
        self.monitor_names = [m.name for m in monitors]
        if self.monitor_names:
            self.monitor_folder_var.set(self.monitor_names[0])
        current_monitors = ", ".join(
            f"{m.name} ({m.width}×{m.height}, {int(m.scale * 100)}% scale)" for m in monitors
        )
        ttk.Label(
            monitor_frame,
            text=(
                "Add a per-monitor folder, then choose the screen it should use.\n"
                "Current screens: " + (current_monitors or "none detected")
            ),
            justify=tk.LEFT,
            wraplength=520,
        ).pack(anchor="w")
        self.monitor_folders_data: dict[str, list[str]] = {}
        self.monitor_assignments_tree = ttk.Treeview(
            monitor_frame,
            columns=("monitor", "location", "availability"),
            show="headings",
            selectmode="browse",
            height=3,
        )
        self._configure_assignments_tree(self.monitor_assignments_tree)
        self.monitor_assignments_tree.pack(fill=tk.BOTH, expand=True)
        monitor_buttons = ttk.Frame(monitor_frame)
        monitor_buttons.pack(fill=tk.X, pady=(4, 0))
        self.monitor_add_button = ttk.Button(
            monitor_buttons, text="Add per-monitor folder...", command=self._add_monitor_folder_from_root
        )
        self.monitor_add_button.pack(side=tk.LEFT)
        self.monitor_remove_button = ttk.Button(
            monitor_buttons, text="Remove per-monitor folder...", command=self._remove_monitor_folder_from_dialog
        )
        self.monitor_remove_button.pack(side=tk.LEFT, padx=4)
        self.monitor_reveal_button = ttk.Button(
            monitor_buttons, text="Reveal", command=self._reveal_selected_monitor_folder
        )
        self.monitor_reveal_button.pack(side=tk.LEFT, padx=4)
        self.monitor_shuffle_button = ttk.Button(
            monitor_buttons, text="Shuffle Assignments", command=self._shuffle_monitor_assignments_pending
        )
        self.monitor_shuffle_button.pack(side=tk.LEFT, padx=4)
        self._refresh_layout_workspace()
        self._refresh_monitor_assignments_view()

        self.overlays_scope_label = ttk.Label(
            self.overlays_tab,
            textvariable=self.profile_scope_var,
            style="Heading.TLabel",
        )
        self.overlays_scope_label.pack(anchor="w", pady=(0, 4))
        ttk.Label(
            self.overlays_tab,
            text=(
                "Draw the picture's title, photographer, and date — and an optional "
                "calendar with today highlighted — on top of the wallpaper. Works with "
                "the Shared, Same, Per-monitor, and Span layouts; multi-picture layouts "
                "(Montage, Collage, Postcard, Polaroid) never draw overlays. Text is rendered at "
                "panel resolution, so it stays sharp on scaled displays."
            ),
            justify=tk.LEFT,
            wraplength=720,
        ).pack(anchor="w", pady=(0, 6))
        overlay_info_frame = ttk.LabelFrame(self.overlays_tab, text="Picture information", padding=(10, 6))
        overlay_info_frame.pack(fill=tk.X, pady=(0, 8))
        self.overlay_title_checkbutton = ttk.Checkbutton(
            overlay_info_frame,
            text="Show picture title (file name when the picture stores no title)",
            variable=self.overlay_title_var,
        )
        self.overlay_title_checkbutton.pack(anchor="w")
        self.overlay_artist_checkbutton = ttk.Checkbutton(
            overlay_info_frame,
            text="Show photographer",
            variable=self.overlay_artist_var,
        )
        self.overlay_artist_checkbutton.pack(anchor="w")
        self.overlay_date_checkbutton = ttk.Checkbutton(
            overlay_info_frame,
            text="Show picture date (file date when the picture stores no date)",
            variable=self.overlay_date_var,
        )
        self.overlay_date_checkbutton.pack(anchor="w")
        overlay_calendar_row = ttk.Frame(overlay_info_frame)
        overlay_calendar_row.pack(fill=tk.X, pady=(2, 0))
        self.overlay_calendar_checkbutton = ttk.Checkbutton(
            overlay_calendar_row,
            text="Show calendar (today highlighted)",
            variable=self.overlay_calendar_var,
        )
        self.overlay_calendar_checkbutton.pack(side=tk.LEFT)
        ttk.Label(overlay_calendar_row, text="Position:").pack(side=tk.LEFT, padx=(16, 4))
        self.overlay_calendar_position_combo = ttk.Combobox(
            overlay_calendar_row,
            state="readonly",
            width=14,
            values=[label for label, _ in OVERLAY_CALENDAR_POSITION_CHOICES],
        )
        self.overlay_calendar_position_combo.set(OVERLAY_CALENDAR_POSITION_CHOICES[0][0])
        self.overlay_calendar_position_combo.pack(side=tk.LEFT)
        # The dirty-state snapshot reads this combo directly (its StringVar is
        # not written on selection), so refresh the indicator explicitly.
        self.overlay_calendar_position_combo.bind(
            "<<ComboboxSelected>>", self._on_profile_field_change
        )
        ttk.Label(overlay_calendar_row, text="View:").pack(side=tk.LEFT, padx=(16, 4))
        self.overlay_calendar_view_combo = ttk.Combobox(
            overlay_calendar_row,
            state="readonly",
            width=13,
            values=[label for label, _ in OVERLAY_CALENDAR_VIEW_CHOICES],
        )
        self.overlay_calendar_view_combo.set(OVERLAY_CALENDAR_VIEW_CHOICES[0][0])
        self.overlay_calendar_view_combo.pack(side=tk.LEFT)
        self.overlay_calendar_view_combo.bind(
            "<<ComboboxSelected>>", self._on_profile_field_change
        )
        overlay_zones_frame = ttk.LabelFrame(self.overlays_tab, text="No-draw zones", padding=(10, 6))
        overlay_zones_frame.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(
            overlay_zones_frame,
            text=(
                "The overlay panel is never drawn inside these regions. Coordinates are pixels, "
                "monitor-local for a chosen screen, or whole-desktop for All screens."
            ),
            justify=tk.LEFT,
            wraplength=720,
        ).pack(anchor="w", pady=(0, 4))
        self.no_draw_zones_list = tk.Listbox(overlay_zones_frame, height=4, width=66)
        self.no_draw_zones_list.pack(fill=tk.X, pady=(0, 4))
        zone_entry_row = ttk.Frame(overlay_zones_frame)
        zone_entry_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(zone_entry_row, text="Screen:").pack(side=tk.LEFT)
        self.no_draw_monitor_combo = ttk.Combobox(
            zone_entry_row,
            state="readonly",
            width=16,
            values=["All screens", *self.monitor_names],
        )
        self.no_draw_monitor_combo.set("All screens")
        self.no_draw_monitor_combo.pack(side=tk.LEFT, padx=(4, 10))
        self.no_draw_x_entry = ttk.Entry(zone_entry_row, width=6)
        self.no_draw_y_entry = ttk.Entry(zone_entry_row, width=6)
        self.no_draw_w_entry = ttk.Entry(zone_entry_row, width=6)
        self.no_draw_h_entry = ttk.Entry(zone_entry_row, width=6)
        for label_text, entry in (("X:", self.no_draw_x_entry), ("Y:", self.no_draw_y_entry), ("W:", self.no_draw_w_entry), ("H:", self.no_draw_h_entry)):
            ttk.Label(zone_entry_row, text=label_text).pack(side=tk.LEFT)
            entry.pack(side=tk.LEFT, padx=(2, 8))
        self.add_no_draw_zone_button = ttk.Button(zone_entry_row, text="Add zone", command=self._add_no_draw_zone)
        self.add_no_draw_zone_button.pack(side=tk.LEFT, padx=(4, 4))
        self.remove_no_draw_zone_button = ttk.Button(
            zone_entry_row, text="Remove selected", command=self._remove_selected_no_draw_zone
        )
        self.remove_no_draw_zone_button.pack(side=tk.LEFT)
        ttk.Label(self.overlays_tab, textvariable=self.no_draw_zones_status_var, justify=tk.LEFT).pack(anchor="w")

        self.rotation_scope_label = ttk.Label(
            self.rotation_tab,
            textvariable=self.profile_scope_var,
            style="Heading.TLabel",
        )
        self.rotation_scope_label.pack(anchor="w")
        rotation_schedule = ttk.LabelFrame(self.rotation_tab, text="Rotation", padding=2)
        rotation_schedule.pack(fill=tk.X, pady=(0, 1))
        ttk.Label(rotation_schedule, text="Interval minutes:").grid(row=0, column=0, sticky="w")
        self.interval_entry = ttk.Entry(rotation_schedule, textvariable=self.interval_var, width=10)
        self.interval_entry.grid(row=0, column=1, sticky="w", padx=5)
        ttk.Label(
            rotation_schedule,
            text="The background loop reloads this saved value before each rotation.",
            justify=tk.LEFT,
            wraplength=570,
        ).grid(row=0, column=2, sticky="w", padx=(16, 0))
        rotation_schedule.columnconfigure(2, weight=1)
        rotation_toggles = ttk.Frame(rotation_schedule)
        rotation_toggles.grid(row=1, column=0, columnspan=3, sticky="w")
        self.sequential_checkbutton = ttk.Checkbutton(
            rotation_toggles,
            text="Rotate pictures in folder order instead of random",
            variable=self.sequential_var,
        )
        self.sequential_checkbutton.pack(side=tk.LEFT)
        self.rotate_on_startup_checkbutton = ttk.Checkbutton(
            rotation_toggles,
            text="Rotate at startup (off keeps the current background after login)",
            variable=self.rotate_on_startup_var,
        )
        self.rotate_on_startup_checkbutton.pack(side=tk.LEFT, padx=(20, 0))
        ttk.Label(rotation_schedule, text="Startup delay (minutes):").grid(row=2, column=0, sticky="w", pady=(1, 0))
        self.startup_delay_entry = ttk.Entry(
            rotation_schedule, textvariable=self.startup_delay_var, width=10
        )
        self.startup_delay_entry.grid(row=2, column=1, sticky="w", padx=5, pady=(1, 0))
        ttk.Label(
            rotation_schedule,
            text="Wait this many minutes before the first scheduled change (0 = none).",
            justify=tk.LEFT,
            wraplength=570,
        ).grid(row=2, column=2, sticky="w", padx=(16, 0), pady=(1, 0))
        self.night_black_screen_checkbutton = ttk.Checkbutton(
            rotation_schedule,
            text="Keep the desktop black during a nightly window",
            variable=self.night_black_screen_var,
        )
        self.night_black_screen_checkbutton.grid(row=3, column=0, columnspan=3, sticky="w", pady=(1, 0))
        ttk.Label(rotation_schedule, text="Night window:").grid(row=4, column=0, sticky="w", padx=(20, 0))
        night_window_frame = ttk.Frame(rotation_schedule)
        night_window_frame.grid(row=4, column=1, sticky="w", padx=5)
        # "from"/"to" label each time entry: before 0.2.66 only the "to"
        # between the two fields existed, so screen readers announced the
        # start field as a bare entry.
        ttk.Label(night_window_frame, text="from").pack(side=tk.LEFT, padx=(0, 6))
        self.night_start_entry = ttk.Entry(night_window_frame, textvariable=self.night_start_var, width=6)
        self.night_start_entry.pack(side=tk.LEFT)
        ttk.Label(night_window_frame, text="to").pack(side=tk.LEFT, padx=(6, 6))
        self.night_end_entry = ttk.Entry(night_window_frame, textvariable=self.night_end_var, width=6)
        self.night_end_entry.pack(side=tk.LEFT)
        ttk.Label(
            rotation_schedule,
            text="Local HH:MM; may cross midnight; auto-resumes.",
            justify=tk.LEFT,
            wraplength=430,
        ).grid(row=4, column=2, sticky="w", padx=(16, 0))
        self.night_black_screen_var.trace_add("write", self._refresh_night_time_state)
        self._refresh_night_time_state()
        ttk.Label(rotation_schedule, text="Post-switch command:").grid(row=5, column=0, sticky="w", pady=(1, 0))
        self.post_switch_command_entry = ttk.Entry(
            rotation_schedule, textvariable=self.post_switch_command_var, width=30
        )
        self.post_switch_command_entry.grid(row=5, column=1, sticky="w", padx=5, pady=(1, 0))
        ttk.Label(
            rotation_schedule,
            text="Runs once after each new wallpaper is applied; leave empty to disable.",
            justify=tk.LEFT,
            wraplength=520,
        ).grid(row=5, column=2, sticky="w", padx=(16, 0), pady=(1, 0))
        ttk.Label(rotation_schedule, text="Fade transition (seconds):").grid(row=6, column=0, sticky="w", pady=(1, 0))
        self.fade_transition_entry = ttk.Entry(
            rotation_schedule, textvariable=self.fade_transition_var, width=10
        )
        self.fade_transition_entry.grid(row=6, column=1, sticky="w", padx=5, pady=(1, 0))
        ttk.Label(
            rotation_schedule,
            text="Crossfade the new wallpaper over the old one (0 = switch instantly).",
            justify=tk.LEFT,
            wraplength=520,
        ).grid(row=6, column=2, sticky="w", padx=(16, 0), pady=(1, 0))

        shortcuts = ttk.LabelFrame(self.rotation_tab, text="Shortcuts", padding=2)
        shortcuts.pack(fill=tk.X, pady=(0, 1))
        ttk.Label(shortcuts, text="Next hotkey:").grid(row=0, column=0, sticky="w")
        self.next_hotkey_entry = ttk.Entry(shortcuts, textvariable=self.next_hotkey_var, width=22)
        self.next_hotkey_entry.grid(row=0, column=1, sticky="w", padx=5)
        ttk.Label(
            shortcuts,
            text="Cinnamon keybindings, e.g. <Primary><Alt>n.",
            justify=tk.LEFT,
            wraplength=430,
        ).grid(row=0, column=2, sticky="w", padx=(16, 0))
        ttk.Label(shortcuts, text="Pause/Resume hotkey:").grid(row=1, column=0, sticky="w")
        self.pause_hotkey_entry = ttk.Entry(shortcuts, textvariable=self.pause_hotkey_var, width=22)
        self.pause_hotkey_entry.grid(row=1, column=1, sticky="w", padx=5)
        ttk.Label(shortcuts, text="Black screen hotkey:").grid(row=2, column=0, sticky="w")
        self.hotkey_entry = ttk.Entry(shortcuts, textvariable=self.hotkey_var, width=22)
        self.hotkey_entry.grid(row=2, column=1, sticky="w", padx=5)
        self.register_hotkeys_button = ttk.Button(shortcuts, text="Register hotkeys", command=self._register_hotkeys)
        self.register_hotkeys_button.grid(row=2, column=2, sticky="w", padx=(16, 0))
        ttk.Label(shortcuts, text="Previous hotkey:").grid(row=3, column=0, sticky="w")
        self.previous_hotkey_entry = ttk.Entry(shortcuts, textvariable=self.previous_hotkey_var, width=22)
        self.previous_hotkey_entry.grid(row=3, column=1, sticky="w", padx=5)
        ttk.Label(
            shortcuts,
            text="Restores the previously applied wallpaper.",
            justify=tk.LEFT,
            wraplength=430,
        ).grid(row=3, column=2, sticky="w", padx=(16, 0))
        ttk.Label(shortcuts, text="Redraw Current hotkey:").grid(row=4, column=0, sticky="w")
        self.redraw_hotkey_entry = ttk.Entry(shortcuts, textvariable=self.redraw_hotkey_var, width=22)
        self.redraw_hotkey_entry.grid(row=4, column=1, sticky="w", padx=5)
        ttk.Label(
            shortcuts,
            text="Re-applies the current wallpaper without changing it.",
            justify=tk.LEFT,
            wraplength=430,
        ).grid(row=4, column=2, sticky="w", padx=(16, 0))
        shortcuts.columnconfigure(2, weight=1)

        desktop_integration = ttk.Frame(self.rotation_tab, padding=2)
        desktop_integration.pack(fill=tk.X)
        ttk.Label(desktop_integration, text="Desktop:").grid(row=0, column=0, sticky="w")
        self.desktop_menu = ttk.OptionMenu(
            desktop_integration,
            self.desktop_var,
            "auto",
            "auto",
            "cinnamon",
            "gnome",
            "mate",
            "xfce",
        )
        self.desktop_menu.grid(row=0, column=1, sticky="w", padx=5)
        ttk.Label(
            desktop_integration,
            text="Auto is recommended for Linux Mint and detects the active desktop at apply time.",
            justify=tk.LEFT,
            wraplength=570,
        ).grid(row=0, column=2, sticky="w", padx=(16, 0))
        self.mirror_lockscreen_checkbutton = ttk.Checkbutton(
            desktop_integration,
            text="Mirror wallpaper to the lock screen",
            variable=self.mirror_lockscreen_var,
        )
        self.mirror_lockscreen_checkbutton.grid(row=1, column=0, sticky="w", pady=(1, 0))
        ttk.Label(
            desktop_integration,
            text="GNOME writes the lock-screen image on each rotation; Cinnamon already mirrors it.",
            justify=tk.LEFT,
            wraplength=800,
        ).grid(row=1, column=1, columnspan=2, sticky="w", padx=(16, 0))
        desktop_integration.columnconfigure(2, weight=1)

        self.conditions_scope_label = ttk.Label(
            self.conditions_tab,
            textvariable=self.profile_scope_var,
            style="Heading.TLabel",
        )
        self.conditions_scope_label.pack(anchor="w", pady=(0, 6))
        ttk.Label(
            self.conditions_tab,
            text=(
                "Choose the local conditions that pause scheduled switching for this profile. "
                "Manual switches and Save & Apply Now always apply."
            ),
            justify=tk.LEFT,
            wraplength=860,
        ).pack(anchor="w", pady=(0, 8))
        run_conditions = ttk.LabelFrame(self.conditions_tab, text="Run conditions", padding=(10, 6))
        run_conditions.pack(fill=tk.X, pady=(0, 8))
        self.suppress_process_checkbutton = ttk.Checkbutton(
            run_conditions,
            text="Pause scheduled switching while a named process is running:",
            variable=self.suppress_process_var,
        )
        self.suppress_process_checkbutton.grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.suppress_process_name_entry = ttk.Entry(
            run_conditions, textvariable=self.suppress_process_name_var, width=18
        )
        self.suppress_process_name_entry.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=(0, 4))
        self.suppress_battery_checkbutton = ttk.Checkbutton(
            run_conditions,
            text="Pause scheduled switching while running on battery (laptops)",
            variable=self.suppress_battery_var,
        )
        self.suppress_battery_checkbutton.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.suppress_remote_checkbutton = ttk.Checkbutton(
            run_conditions,
            text="Pause scheduled switching while a remote (VNC) session is active",
            variable=self.suppress_remote_var,
        )
        self.suppress_remote_checkbutton.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.idle_only_checkbutton = ttk.Checkbutton(
            run_conditions,
            text="Only switch when the session has been idle (seconds):",
            variable=self.idle_only_var,
        )
        self.idle_only_checkbutton.grid(row=3, column=0, sticky="w", pady=(0, 4))
        self.idle_seconds_entry = ttk.Entry(run_conditions, textvariable=self.idle_seconds_var, width=6)
        self.idle_seconds_entry.grid(row=3, column=1, sticky="w", padx=(8, 0), pady=(0, 4))
        self.suppress_locked_checkbutton = ttk.Checkbutton(
            run_conditions,
            text="Pause scheduled switching while the session is locked or the screensaver is active",
            variable=self.suppress_locked_var,
        )
        self.suppress_locked_checkbutton.grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 2))
        ttk.Label(
            run_conditions,
            text=(
                "Conditions pause the background loop only — Save & Apply Now and manual next switches always apply. "
                "Battery, idle time (xprintidle), and lock state are probed locally; a condition that cannot be "
                "detected never blocks."
            ),
            justify=tk.LEFT,
            wraplength=860,
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.suppress_process_var.trace_add("write", self._refresh_run_condition_states)
        self.idle_only_var.trace_add("write", self._refresh_run_condition_states)
        self._refresh_run_condition_states()
        reactions = ttk.LabelFrame(self.conditions_tab, text="Reactions", padding=(10, 6))
        reactions.pack(fill=tk.X, pady=(0, 8))
        self.redraw_topology_checkbutton = ttk.Checkbutton(
            reactions,
            text="Re-apply the current wallpaper when the monitor configuration changes",
            variable=self.redraw_topology_var,
        )
        self.redraw_topology_checkbutton.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 2))
        ttk.Label(
            reactions,
            text=(
                "When a monitor is plugged in, unplugged, or moved, the current wallpaper is re-drawn "
                "for the new layout within about half a minute. It never picks a new picture and never "
                "wakes a black screen; the next scheduled switch behaves as usual."
            ),
            justify=tk.LEFT,
            wraplength=860,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

        self.excluded_scope_label = ttk.Label(
            self.excluded_tab,
            textvariable=self.profile_scope_var,
            style="Heading.TLabel",
        )
        self.excluded_scope_label.pack(anchor="w", pady=(0, 4))
        ttk.Label(
            self.excluded_tab,
            text=(
                "Pictures on this list are never chosen for this profile. "
                "Excluding the current wallpaper removes every picture it is using from future rotation."
            ),
            justify=tk.LEFT,
            wraplength=860,
        ).pack(anchor="w", pady=(0, 6))
        excluded_current_frame = ttk.LabelFrame(self.excluded_tab, text="Current wallpaper", padding=(10, 5))
        excluded_current_frame.pack(fill=tk.X, pady=(0, 6))
        self.excluded_current_text = tk.Text(
            excluded_current_frame,
            height=2,
            width=80,
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.excluded_current_text.pack(fill=tk.X)
        self.excluded_current_button = ttk.Button(
            excluded_current_frame,
            text="Never Show Again (current wallpaper)",
            command=self._exclude_current_wallpaper,
        )
        self.excluded_current_button.pack(anchor="w", pady=(4, 0))
        excluded_frame = ttk.LabelFrame(self.excluded_tab, text="Excluded pictures", padding=(10, 5))
        excluded_frame.pack(fill=tk.BOTH, expand=True)
        self.excluded_status_var = tk.StringVar()
        ttk.Label(excluded_frame, textvariable=self.excluded_status_var).pack(anchor="w")
        excluded_list_row = ttk.Frame(excluded_frame)
        excluded_list_row.pack(fill=tk.BOTH, expand=True, pady=(3, 4))
        self.excluded_list = tk.Listbox(excluded_list_row, height=5, selectmode=tk.EXTENDED, exportselection=False)
        excluded_scrollbar = ttk.Scrollbar(excluded_list_row, orient=tk.VERTICAL, command=self.excluded_list.yview)
        self.excluded_list.configure(yscrollcommand=excluded_scrollbar.set)
        self.excluded_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        excluded_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.excluded_remove_button = ttk.Button(
            excluded_frame,
            text="Remove Selected",
            command=self._remove_selected_excluded,
        )
        self.excluded_remove_button.pack(anchor="w", pady=(0, 2))
        self.excluded_clear_button = ttk.Button(
            excluded_frame,
            text="Clear All...",
            command=self._clear_excluded_confirmed,
        )
        self.excluded_clear_button.pack(anchor="w")

        self.storage_scope_label = ttk.Label(
            self.storage_tab,
            text="Application setting — shared by every profile",
            style="Heading.TLabel",
        )
        self.storage_scope_label.pack(anchor="w", pady=(0, 6))
        ttk.Label(
            self.storage_tab,
            text=(
                "Choose where generated wallpapers and the image-library index live. "
                "Changing this does not move or modify source pictures."
            ),
            justify=tk.LEFT,
            wraplength=840,
        ).pack(anchor="w", pady=(0, 8))
        self.working_frame = ttk.LabelFrame(self.storage_tab, text="Working files", padding=(8, 8))
        self.working_frame.pack(fill=tk.X)
        ttk.Label(self.working_frame, text="Working directory:").grid(
            row=0,
            column=0,
            sticky="w",
        )
        self.working_directory_entry = ttk.Entry(
            self.working_frame,
            textvariable=self.working_directory_var,
            width=16,
        )
        self.working_directory_entry.grid(row=0, column=1, sticky="ew", padx=6)
        self.working_browse_button = ttk.Button(
            self.working_frame,
            text="Browse...",
            command=self._browse_working_directory,
        )
        self.working_browse_button.grid(row=0, column=2, padx=2)
        self.working_create_button = ttk.Button(
            self.working_frame,
            text="Create Folder...",
            command=self._create_working_directory,
        )
        self.working_create_button.grid(row=0, column=3, padx=2)
        self.working_use_button = ttk.Button(
            self.working_frame,
            text="Use Folder...",
            command=self._use_working_directory,
        )
        self.working_use_button.grid(row=0, column=4, padx=2)
        self.working_cancel_button = ttk.Button(
            self.working_frame,
            text="Cancel Move",
            command=self._cancel_working_migration,
        )
        self.working_cancel_button.grid(row=0, column=5, padx=(2, 0))
        self.working_cancel_button.state(["disabled"])
        self.working_status_label = ttk.Label(
            self.working_frame,
            textvariable=self.working_status_var,
            anchor="w",
            justify=tk.LEFT,
            wraplength=760,
        )
        self.working_status_label.grid(
            row=1,
            column=0,
            columnspan=6,
            sticky="ew",
            pady=(6, 0),
        )
        self.working_frame.columnconfigure(1, weight=1)

        # Two compact rows: the Storage page is one of the tallest Settings
        # pages and must fit the pinned 944x668 minimum window (CI font metrics
        # run a few pixels taller than local ones). The format hint lives in the
        # field label and the status line explains the effect.
        self.proxy_frame = ttk.LabelFrame(self.storage_tab, text="Web proxy (optional)", padding=(8, 6))
        self.proxy_frame.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(self.proxy_frame, text="Proxy address (host:port):").grid(row=0, column=0, sticky="w")
        self.web_proxy_entry = ttk.Entry(
            self.proxy_frame,
            textvariable=self.web_proxy_var,
            width=32,
        )
        self.web_proxy_entry.grid(row=0, column=1, sticky="ew", padx=6)
        self.web_proxy_apply_button = ttk.Button(
            self.proxy_frame,
            text="Apply Proxy",
            command=self._apply_web_proxy,
        )
        self.web_proxy_apply_button.grid(row=0, column=2, padx=(2, 0))
        self.web_proxy_status_label = ttk.Label(
            self.proxy_frame,
            textvariable=self.web_proxy_status_var,
            anchor="w",
            justify=tk.LEFT,
            wraplength=760,
        )
        self.web_proxy_status_label.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        self.proxy_frame.columnconfigure(1, weight=1)

        self.backup_frame = ttk.LabelFrame(self.storage_tab, text="Import / Export / Reset", padding=(8, 8))
        self.backup_frame.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(
            self.backup_frame,
            text=(
                "Export the full settings — every profile, folder, and per-profile option — to a JSON "
                "file, restore them from a previous export, or reset everything to the factory default "
                "profile. Importing and resetting replace every profile and setting in this "
                "installation; the background loop picks up the changed settings on its next rotation."
            ),
            justify=tk.LEFT,
            wraplength=760,
        ).grid(row=0, column=0, columnspan=3, sticky="ew")
        self.export_settings_button = ttk.Button(
            self.backup_frame,
            text="Export Settings...",
            command=self._export_settings,
        )
        self.export_settings_button.grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.import_settings_button = ttk.Button(
            self.backup_frame,
            text="Import Settings...",
            command=self._import_settings,
        )
        self.import_settings_button.grid(row=1, column=1, sticky="w", padx=(6, 0), pady=(6, 0))
        self.reset_defaults_button = ttk.Button(
            self.backup_frame,
            text="Reset to Defaults...",
            command=self._reset_to_defaults,
        )
        self.reset_defaults_button.grid(row=1, column=2, sticky="w", padx=(6, 0), pady=(6, 0))
        self.backup_status_label = ttk.Label(
            self.backup_frame,
            textvariable=self.backup_status_var,
            anchor="w",
            justify=tk.LEFT,
            wraplength=760,
        )
        self.backup_status_label.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.backup_frame.columnconfigure(2, weight=1)

        self.collections_scope_label = ttk.Label(
            self.collections_tab,
            text="Application feature — downloads run only when requested",
            style="Heading.TLabel",
        )
        self.collections_scope_label.pack(anchor="w")
        self.collections_profile_label = ttk.Label(
            self.collections_tab,
            textvariable=self.collections_profile_scope_var,
            justify=tk.LEFT,
            wraplength=840,
        )
        self.collections_profile_label.pack(anchor="w", pady=(0, 2))

        ttk.Label(
            self.collections_tab,
            text=(
                "Download optional wallpaper collections directly into a local folder. MBS accepts only "
                "NASA records without third-party copyright metadata and Wikimedia files explicitly marked "
                "CC0 or public domain. Downloaded originals are not modified."
            ),
            justify=tk.LEFT,
            wraplength=860,
        ).pack(anchor="w", pady=(0, 4))
        automatic = ttk.LabelFrame(
            self.collections_tab,
            text="Automatic collections — no account required",
            padding=(10, 5),
        )
        automatic.pack(fill=tk.X)
        ttk.Label(automatic, text="Collection:").grid(row=0, column=0, sticky="w")
        self.collections_combo = ttk.Combobox(
            automatic,
            textvariable=self.collections_name_var,
            values=[collection.name for collection in public_collections.PUBLIC_COLLECTIONS],
            state="readonly",
            width=38,
        )
        self.collections_combo.grid(row=0, column=1, sticky="ew", padx=6)
        self.collections_combo.bind("<<ComboboxSelected>>", lambda _event: self._refresh_collection_description())
        ttk.Label(automatic, text="Images:").grid(row=0, column=2, sticky="e", padx=(12, 0))
        self.collections_count_spinbox = ttk.Spinbox(
            automatic,
            from_=10,
            to=100,
            increment=5,
            textvariable=self.collections_count_var,
            width=5,
        )
        self.collections_count_spinbox.grid(row=0, column=3, sticky="w", padx=(6, 0))
        ttk.Label(
            automatic,
            textvariable=self.collections_description_var,
            justify=tk.LEFT,
            wraplength=800,
        ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(3, 4))
        ttk.Label(automatic, text="Collection library folder:").grid(row=2, column=0, sticky="w")
        self.collections_root_entry = ttk.Entry(automatic, textvariable=self.collections_root_var)
        self.collections_root_entry.grid(row=2, column=1, columnspan=2, sticky="ew", padx=6)
        self.collections_browse_button = ttk.Button(
            automatic,
            text="Browse...",
            command=self._browse_collections_root,
        )
        self.collections_browse_button.grid(row=2, column=3, sticky="w")
        collection_actions = ttk.Frame(automatic)
        collection_actions.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(3, 0))
        self.collections_add_source_checkbutton = ttk.Checkbutton(
            collection_actions,
            text="Add the downloaded collection folder to the selected profile and save it",
            variable=self.collections_add_source_var,
        )
        self.collections_add_source_checkbutton.pack(side=tk.LEFT)
        self.collections_download_button = ttk.Button(
            collection_actions,
            text="Download Collection",
            command=self._download_public_collection,
        )
        self.collections_download_button.pack(side=tk.LEFT, padx=(8, 0))
        self.collections_cancel_button = ttk.Button(
            collection_actions,
            text="Cancel Download",
            command=self._cancel_public_collection_download,
        )
        self.collections_cancel_button.pack(side=tk.LEFT, padx=6)
        self.collections_cancel_button.state(["disabled"])
        # wraplength=160 keeps the action row's requested width inside the
        # pinned 1120 px target even when the status fills its box (a long
        # downloaded file name): the row already carries the 470 px
        # add-to-profile checkbutton plus both download buttons, and CI font
        # metrics inflate the row ~80 px beyond local, so the box leaves a
        # comfortable margin (roadmap increment 6, step 3). The label still
        # gets every spare pixel the row has left (it is packed last), and
        # the text is elided by PAGE_STATUS_TEXT_LIMIT, so the row only
        # grows a line or two in height instead of resizing the window.
        ttk.Label(
            collection_actions,
            textvariable=self.collections_status_var,
            justify=tk.LEFT,
            wraplength=160,
        ).pack(side=tk.LEFT, padx=(8, 0))
        automatic.columnconfigure(1, weight=1)

        recommended = ttk.LabelFrame(
            self.collections_tab,
            text="Additional recommended sources — manual access or personal API key required",
            padding=(10, 5),
        )
        recommended.pack(fill=tk.X, pady=(6, 0))
        self.collection_source_buttons = []
        for row, source in enumerate(public_collections.RECOMMENDED_SOURCES):
            ttk.Label(recommended, text=source.name, width=24).grid(row=row, column=0, sticky="nw", pady=2)
            ttk.Label(recommended, text=source.description, wraplength=640, justify=tk.LEFT).grid(
                row=row,
                column=1,
                sticky="w",
                padx=6,
                pady=2,
            )
            button = ttk.Button(
                recommended,
                text="Open Source",
                command=lambda selected=source: self._open_collection_source(selected),
            )
            button.grid(row=row, column=2, sticky="e", pady=2)
            self.collection_source_buttons.append(button)
        recommended.columnconfigure(1, weight=1)
        self.collections_safety_label = ttk.Label(
            self.collections_tab,
            text=(
                "Provenance is saved. CC0/public-domain status covers copyright only; "
                "review other rights and suitability before sharing."
            ),
            justify=tk.LEFT,
            wraplength=860,
        )
        self.collections_safety_label.pack(anchor="w", pady=(4, 0))

        self.about_scope_label = ttk.Label(
            self.about_tab,
            text="Application settings and information — shared by every profile",
            style="Heading.TLabel",
        )
        self.about_scope_label.pack(anchor="w", pady=(0, 6))
        ttk.Label(
            self.about_tab,
            text=f"{APP_NAME}\nVersion {__version__}",
            justify=tk.LEFT,
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(
            self.about_tab,
            text=(
                "A local Linux Mint/Cinnamon wallpaper switcher with per-profile layouts, effects, "
                "multi-monitor composition, and source-preserving generated wallpapers."
            ),
            justify=tk.LEFT,
            wraplength=760,
        ).pack(anchor="w", pady=(0, 10))
        maintenance = ttk.LabelFrame(self.about_tab, text="Application updates", padding=6)
        maintenance.pack(fill=tk.X)
        ttk.Label(maintenance, text="Application updates:").pack(side=tk.LEFT, padx=(3, 6))
        self.update_button = ttk.Button(maintenance, text="Check for Updates...", command=self._check_for_updates)
        self.update_button.pack(side=tk.LEFT, padx=3)
        self.rollback_button = ttk.Button(maintenance, text="Roll Back...", command=self._rollback_update)
        self.rollback_button.pack(side=tk.LEFT, padx=3)
        ttk.Label(maintenance, textvariable=self.update_status_var).pack(side=tk.LEFT, padx=(8, 3))
        startup_frame = ttk.LabelFrame(self.about_tab, text="Startup", padding=(8, 4))
        startup_frame.pack(fill=tk.X, pady=(8, 0))
        self.autostart_var = tk.BooleanVar()
        try:
            self.autostart_var.set(updater.read_autostart_preference().enabled)
        except Exception:
            self.autostart_var.set(False)
        self.autostart_checkbutton = ttk.Checkbutton(
            startup_frame,
            text="Start at login (tray icon + rotation)",
            variable=self.autostart_var,
            command=self._toggle_autostart,
        )
        self.autostart_checkbutton.pack(side=tk.LEFT, padx=(3, 6))
        help_frame = ttk.LabelFrame(self.about_tab, text="Help", padding=6)
        help_frame.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(help_frame, text="Built-in help for every Settings page. Opens on the page you are viewing.").pack(
            side=tk.LEFT, padx=(3, 6)
        )
        # Context help: the topic matches the currently selected tab.
        self.help_button = ttk.Button(
            help_frame,
            text="Show Help...",
            command=lambda: self._show_help(),
        )
        self.help_button.pack(side=tk.RIGHT, padx=(6, 3))
        self._help_frame = help_frame
        diagnostics_frame = ttk.LabelFrame(self.about_tab, text="Diagnostics", padding=6)
        diagnostics_frame.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(
            diagnostics_frame,
            text="Read-only report about this installation, for troubleshooting and support requests.",
        ).pack(side=tk.LEFT, padx=(3, 6))
        self.diagnostics_button = ttk.Button(
            diagnostics_frame,
            text="Generate Diagnostics...",
            padding=(10, 2),
            command=self._show_diagnostics,
        )
        self.diagnostics_button.pack(side=tk.RIGHT, padx=(6, 3))
        self._diagnostics_frame = diagnostics_frame

        # Non-modal status line (roadmap increment 6): routine results and
        # guidance prompts report here instead of modal popups, so everyday
        # editing never interrupts the workflow. Detail-heavy operation
        # reports and blocking warnings still use dialogs.
        self.status_var = tk.StringVar(value="Ready.")
        # First-run guidance (roadmap section 7): a one-time welcome hint in
        # the status line until the user opens Settings once (recorded in
        # the runtime state). Machines with an existing config never see it.
        if self._first_run:
            self.status_var.set(
                "First time? Add a picture folder on the Sources page, pick a layout, "
                "then press Save & Apply Now."
            )
        status_bar = ttk.Frame(root)
        status_bar.pack(fill=tk.X, pady=(0, 2))
        self.status_label = ttk.Label(status_bar, textvariable=self.status_var)
        self.status_label.pack(side=tk.LEFT, padx=(2, 0))
        bottom = ttk.Frame(root)
        bottom.pack(fill=tk.X)
        self.apply_button = ttk.Button(bottom, text="Save & Apply Now", command=self._apply_next)
        self.apply_button.pack(side=tk.LEFT, padx=0)
        # Reverts pending profile edits to the last saved values (safe edit
        # lifecycle); enabled only while the loaded profile differs from the fields.
        self.profile_revert_button = ttk.Button(
            bottom,
            text="Revert",
            command=self._revert_current,
            state=tk.DISABLED,
        )
        self.profile_revert_button.pack(side=tk.LEFT, padx=0)
        self.black_button = ttk.Button(bottom, text="Black", command=self._black_screen)
        self.black_button.pack(side=tk.LEFT, padx=0)
        self.restore_background_button = ttk.Button(bottom, text="Restore", command=self._restore_background)
        self.restore_background_button.pack(side=tk.LEFT, padx=0)
        self.export_button = ttk.Button(bottom, text="Save Wallpaper", command=self._export_current_wallpaper)
        self.export_button.pack(side=tk.LEFT, padx=0)
        self.current_pictures_button = ttk.Button(
            bottom,
            text="Pictures",
            command=self._view_current_pictures,
        )
        self.current_pictures_button.pack(side=tk.LEFT, padx=0)
        self.close_button = ttk.Button(bottom, text="Close", command=self._request_close)
        self.close_button.pack(side=tk.RIGHT, padx=0)
        self.footer_version_label = ttk.Label(self.profile_context_frame, text=f"v{__version__}")
        self.footer_version_label.grid(row=0, column=6, sticky="e", padx=1)
        self._refresh_rollback_button()
        self._refresh_update_status()

    def _refresh_profile_scope_labels(self, *_args: object) -> None:
        """Keep profile-scoped pages and collection targeting explicit.

        The profile name is user-entered and unbounded, so the display
        elides it (roadmap increment 6, step 3): a long name must not
        resize the window. The selector and the saved config keep the
        full name.
        """
        profile_name = self.profile_var.get().strip() or "selected profile"
        display_name = _elide(profile_name, PROFILE_NAME_DISPLAY_LIMIT)
        self.profile_scope_var.set(f"Profile settings for “{display_name}”")
        self.collections_profile_scope_var.set(
            f"Optional source setup targets the selected profile: “{display_name}”."
        )

    def _set_status(self, text: str) -> None:
        """Report a routine, non-blocking result in the settings status line.

        Multi-line messages are flattened to one line and bounded by
        ``STATUS_TEXT_LIMIT`` so the line always fits the pinned window
        geometry under CI font metrics.
        """

        flat = " ".join(
            part for part in (line.strip() for line in str(text).splitlines()) if part
        )
        self.status_var.set(_elide(flat, STATUS_TEXT_LIMIT) or "Done.")

    def _cap_status_variable(self, var: tk.StringVar, limit: int) -> None:
        """Keep one status variable's text bounded no matter who sets it.

        A write trace elides over-long values in place, so every current and
        future call site shares the same bound without wrapping each set.
        The elided value never exceeds the limit, so the trace's own write
        is a no-op and cannot recurse. The current value is enforced once
        up front because it may have been set before the trace existed.
        """
        var.trace_add("write", lambda *_args: self._enforce_status_cap(var, limit))
        self._enforce_status_cap(var, limit)

    def _enforce_status_cap(self, var: tk.StringVar, limit: int) -> None:
        text = var.get()
        if len(text) > limit:
            var.set(_elide(text, limit))

    def _select_layout(self, layout: str) -> None:
        """Show the workspace for a user-selected pending layout without saving it."""

        if layout not in self.layout_panels:
            return
        if self.mode_var.get() != layout:
            self.mode_var.set(layout)
        else:
            self._refresh_layout_workspace()
        self.notebook.select(self.layout_tab)

    def _refresh_layout_workspace(self, *_args: object) -> None:
        """Keep the unified Layout page synchronized with the pending layout value."""

        layout = self.mode_var.get()
        if layout not in self.layout_panels:
            layout = LAYOUT_CHOICES[0]
            self.mode_var.set(layout)
        self.layout_description_var.set(LAYOUT_DESCRIPTIONS[layout])
        for panel in self.layout_panels.values():
            panel.pack_forget()
        self.layout_panels[layout].pack(fill=tk.BOTH, expand=True)

    def _load_profile(self, name: str) -> None:
        profile = self.config_data.get_profile(name)
        self.interval_var.set(str(profile.interval_minutes))
        self.mode_var.set(profile.mode)
        self.recursive_var.set(profile.recursive)
        self.min_image_size_var.set(str(profile.min_image_size))
        self.ignore_hidden_var.set(profile.ignore_hidden)
        self.ignore_patterns_var.set(", ".join(profile.ignore_patterns))
        self.excluded_source_paths_var.set(", ".join(profile.excluded_paths))
        self.image_types_var.set(", ".join(profile.image_types))
        self.sequential_var.set(profile.sequential)
        self.match_orientation_var.set(profile.match_orientation)
        self.rotate_on_startup_var.set(profile.rotate_on_startup)
        self.startup_delay_var.set(f"{profile.startup_delay_minutes:g}")
        self.fade_transition_var.set(f"{profile.fade_transition_seconds:g}")
        self.night_black_screen_var.set(profile.night_black_screen)
        self.night_start_var.set(profile.night_start)
        self.night_end_var.set(profile.night_end)
        self.mirror_lockscreen_var.set(profile.mirror_lockscreen)
        self.suppress_process_var.set(bool(profile.suppress_process))
        self.suppress_process_name_var.set(profile.suppress_process)
        self.suppress_battery_var.set(profile.suppress_on_battery)
        self.suppress_remote_var.set(profile.suppress_remote_session)
        self.idle_only_var.set(profile.idle_only)
        self.idle_seconds_var.set(str(profile.idle_seconds))
        self.suppress_locked_var.set(profile.suppress_when_locked)
        self.redraw_topology_var.set(profile.redraw_on_topology_change)
        self.hotkey_var.set(profile.black_hotkey)
        self.next_hotkey_var.set(profile.next_hotkey)
        self.pause_hotkey_var.set(profile.pause_hotkey)
        self.previous_hotkey_var.set(profile.previous_hotkey)
        self.redraw_hotkey_var.set(profile.redraw_hotkey)
        self.post_switch_command_var.set(profile.post_switch_command)
        self.desktop_var.set(profile.desktop)
        self.effect_var.set(profile.effect)
        self.bar_color_var.set(profile.bar_color)
        self.fit_mode_var.set(FIT_MODE_LABELS.get(profile.fit_mode, FIT_MODE_LABELS["fit_bars"]))
        self.postcard_background_var.set(profile.postcard_background)
        self.postcard_count_var.set(profile.postcard_count)
        self.postcard_size_var.set(profile.postcard_size)
        self.postcard_span_var.set(profile.postcard_span)
        self.postcard_tilt_var.set(profile.postcard_tilt)
        self.postcard_captions_var.set(profile.postcard_captions)
        self.polaroid_count_var.set(profile.polaroid_count)
        self.polaroid_size_var.set(profile.polaroid_size)
        self.polaroid_span_var.set(profile.polaroid_span)
        self.polaroid_tilt_var.set(profile.polaroid_tilt)
        self.polaroid_captions_var.set(profile.polaroid_captions)
        self.polaroid_background_var.set(profile.polaroid_background)
        self.polaroid_spacing_var.set(round(profile.polaroid_spacing * 100))
        self.polaroid_overlap_var.set(round(profile.polaroid_overlap * 100))
        self.collage_count_var.set(profile.collage_count)
        self._shared_sources_display = [str(p) for p in profile.shared_folders]
        self._disabled_sources_display = self._disabled_source_keys(profile)
        self._refresh_shared_sources_view()
        if vars(self).get("web_sources_tree") is not None:
            self._web_sources_display = [
                (entry["type"], entry["url"]) for entry in profile.web_sources
            ]
            self._refresh_web_sources_view()
            self.web_url_entry.delete(0, tk.END)
            self.pixabay_api_key_var.set(profile.pixabay_api_key)
            self.unsplash_api_key_var.set(profile.unsplash_api_key)
            self.flickr_api_key_var.set(profile.flickr_api_key)
            self.immich_api_key_var.set(profile.immich_api_key)
        self._write_monitor_folders({monitor: list(paths) for monitor, paths in profile.monitor_folders.items()})
        self.overlay_title_var.set(profile.overlay_title)
        self.overlay_artist_var.set(profile.overlay_artist)
        self.overlay_date_var.set(profile.overlay_date)
        self.overlay_calendar_var.set(profile.overlay_calendar)
        position_labels = {value: label for label, value in OVERLAY_CALENDAR_POSITION_CHOICES}
        position_label = position_labels.get(profile.overlay_calendar_position, OVERLAY_CALENDAR_POSITION_CHOICES[0][0])
        self.overlay_calendar_position_var.set(position_label)
        # The save path reads the combo's display, so keep it in sync here.
        self.overlay_calendar_position_combo.set(position_label)
        view_labels = {value: label for label, value in OVERLAY_CALENDAR_VIEW_CHOICES}
        view_label = view_labels.get(profile.overlay_calendar_view, OVERLAY_CALENDAR_VIEW_CHOICES[0][0])
        self.overlay_calendar_view_var.set(view_label)
        self.overlay_calendar_view_combo.set(view_label)
        self._no_draw_zones_display = [
            (zone.monitor, zone.left, zone.top, zone.width, zone.height)
            for zone in profile.no_draw_zones
        ]
        self._refresh_no_draw_zones_list()
        self.no_draw_zones_status_var.set("")
        self._refresh_excluded_tab()
        # Safe edit lifecycle: the loaded profile is the baseline for the
        # dirty-state comparison; copy it so later config replacements or
        # in-memory updates (for example exclusion syncs) cannot move it.
        self._loaded_profile = copy.deepcopy(profile)
        self._refresh_unsaved_indicator()

    def _refresh_excluded_tab(self) -> None:
        """Reload the Never Show Again page from the saved config and state."""
        name = self.profile_var.get()
        try:
            excluded = get_excluded_images(name)
        except Exception:
            excluded = []
        self._excluded_display = list(excluded)
        self.excluded_list.delete(0, tk.END)
        for path in excluded:
            self.excluded_list.insert(tk.END, path)
        try:
            sources = [str(image) for image in current_source_images()]
        except Exception:
            sources = []
        self.excluded_current_text.configure(state=tk.NORMAL)
        self.excluded_current_text.delete("1.0", tk.END)
        self.excluded_current_text.insert(
            tk.END,
            "\n".join(sources) if sources else "No source pictures are recorded for the current wallpaper yet.",
        )
        self.excluded_current_text.configure(state=tk.DISABLED)
        self.excluded_status_var.set(_excluded_count_status(len(excluded)))

    def _sync_profile_exclusions(self, name: str) -> None:
        """Keep the in-memory profile's exclusion list in step with the saved config."""
        profile = self.config_data.profiles.get(name)
        if profile is None:
            return
        try:
            profile.excluded_images = list(get_excluded_images(name))
        except Exception:
            pass

    def _exclude_current_wallpaper(self) -> None:
        name = self.profile_var.get()
        try:
            sources = [str(image) for image in current_source_images()]
        except Exception as exc:
            messagebox.showerror("Could not read the current wallpaper", str(exc), parent=self)
            return
        if not sources:
            self.excluded_status_var.set("No source pictures are recorded for the current wallpaper yet.")
            return
        try:
            added = exclude_current_images(name, sources)
        except Exception as exc:
            messagebox.showerror("Could not exclude pictures", str(exc), parent=self)
            return
        self._sync_profile_exclusions(name)
        self._refresh_excluded_tab()
        if added:
            self.excluded_status_var.set(_excluded_count_status(len(added), action="excluded"))
        else:
            self.excluded_status_var.set("The current wallpaper's pictures are already excluded.")

    def _remove_selected_excluded(self) -> None:
        selection = self.excluded_list.curselection()
        if not selection:
            self.excluded_status_var.set("Select one or more pictures to remove first.")
            return
        name = self.profile_var.get()
        paths = [self._excluded_display[index] for index in selection]
        try:
            removed = remove_excluded_images(name, paths)
        except Exception as exc:
            messagebox.showerror("Could not remove exclusions", str(exc), parent=self)
            return
        self._sync_profile_exclusions(name)
        self._refresh_excluded_tab()
        self.excluded_status_var.set(_excluded_count_status(len(removed), action="removed"))

    def _clear_excluded_confirmed(self) -> None:
        name = self.profile_var.get()
        count = len(self._excluded_display)
        if not count:
            self.excluded_status_var.set("The never-show-again list is already empty.")
            return
        if not messagebox.askyesno(
            "Clear never-show-again list",
            f"Remove all {count} excluded picture{'s' if count != 1 else ''} for “{name}”?",
            parent=self,
        ):
            return
        try:
            removed = clear_excluded_images(name)
        except Exception as exc:
            messagebox.showerror("Could not clear exclusions", str(exc), parent=self)
            return
        self._sync_profile_exclusions(name)
        self._refresh_excluded_tab()
        self.excluded_status_var.set(_excluded_count_status(removed, action="cleared"))

    def _refresh_night_time_state(self, *_args: object) -> None:
        """Enable the night-window time fields only while the schedule is on."""
        state = "normal" if self.night_black_screen_var.get() else "disabled"
        self.night_start_entry.configure(state=state)
        self.night_end_entry.configure(state=state)

    def _refresh_run_condition_states(self, *_args: object) -> None:
        """Enable the run-condition value fields only while their toggle is on."""
        process_state = "normal" if self.suppress_process_var.get() else "disabled"
        self.suppress_process_name_entry.configure(state=process_state)
        idle_state = "normal" if self.idle_only_var.get() else "disabled"
        self.idle_seconds_entry.configure(state=idle_state)

    def _refresh_postcard_count_label(self, *_args: object) -> None:
        text = "Postcard photos across all screens:" if self.postcard_span_var.get() else "Postcard photos per screen:"
        self.postcard_count_label.configure(text=text)

    def _refresh_polaroid_count_label(self, *_args: object) -> None:
        text = "Polaroid photos across all screens:" if self.polaroid_span_var.get() else "Polaroid photos per screen:"
        self.polaroid_count_label.configure(text=text)

    # ------------------------------------------------------------------
    # Structured source rows (roadmap increment 4). The tree views are
    # read-only renderings of the display lists; edits go through the
    # add/remove/reveal handlers so the config schema stays unchanged.
    # ------------------------------------------------------------------
    def _disabled_or_availability(self, location: str) -> str:
        """Initial row state label for a local source row.

        A disabled source reads "Disabled" even if it exists; an enabled row
        starts as "Checking…" and the bounded availability probe (see
        :meth:`_start_availability_probe`) fills in Available / Missing /
        Unresponsive. ``Path.exists()`` is deliberately never called on the
        UI thread here: a source on an unresponsive mount would block the
        kernel forever and freeze this window.
        """
        display = self._optional_attr("_disabled_sources_display")
        if display and _source_match_key(location) in display:
            return "Disabled"
        return "Checking…"

    def _shared_source_type(self, location: str) -> str:
        """Initial kind label for a source row, without touching the
        filesystem.

        Asking the filesystem here would block the UI thread when the row's
        mount is dead, so the label starts from the extension heuristic and
        the availability probe corrects it (Folder / Picture) when it
        answers.
        """
        return "Picture" if Path(location).suffix.lower() in _SOURCE_PICTURE_EXTENSIONS else "Folder"

    def _start_availability_probe(
        self,
        tree: "ttk.Treeview",
        locations: list[str],
        *,
        type_column: str | None = None,
    ) -> None:
        """Probe row reachability off the UI thread.

        Each location is checked with the bounded child-process probe
        (:func:`~mint_background_switcher.availability.probe_folders`) on its
        own worker thread, so a dead mount can only delay that row's label —
        never freeze the window. Results are applied back on the Tk thread;
        a per-tree sequence number drops results from superseded refreshes.
        """
        if not locations:
            return
        results = self.__dict__.get("_operation_results")
        if results is None:
            return  # no event loop to deliver to (unit-test stand-ins)
        seq_map = self.__dict__.setdefault("_availability_probe_seq", {})
        seq = int(seq_map.get(id(tree), 0)) + 1
        seq_map[id(tree)] = seq

        def _worker(location: str) -> None:
            try:
                result = probe_folders([location])
            except Exception:
                result = None
            # Queue handoff: scheduling Tk work from a worker thread is not
            # allowed (Python 3.14+ raises), so the repeating poller applies
            # the result on the Tk thread, like every other background op.
            results.put(
                ("availability-row", (tree, seq, location, result, type_column), None)
            )

        for location in locations:
            threading.Thread(
                target=_worker,
                args=(location,),
                name="mbs-source-availability",
                daemon=True,
            ).start()

    def _apply_row_availability(
        self,
        seq: int,
        tree: "ttk.Treeview",
        location: str,
        result,
        type_column: str | None,
    ) -> None:
        """Apply one finished row probe to its row (Tk thread only).

        The row is found by location, not by row index: disabled rows
        remain in the tree, so the probed (enabled) locations do not
        occupy the same indexes as the rendered rows after an edit.
        """
        try:
            if not tree.winfo_exists():
                return
            if int(self.__dict__.get("_availability_probe_seq", {}).get(id(tree), 0)) != seq:
                return  # a newer refresh superseded this probe
            if result is None or result.status == "error":
                return  # the probe itself failed; keep "Checking…"
            if result.status == "unresponsive":
                availability = "Unresponsive"
            elif result.status == "missing":
                availability = "Missing"
            else:
                availability = "Available"
            for iid in tree.get_children():
                values = list(tree.item(iid, "values"))
                if not values or str(values[1]) != location:
                    continue
                tree.set(iid, "availability", availability)
                if type_column:
                    kind = (result.kinds or {}).get(location)
                    if kind:
                        tree.set(iid, type_column, "Folder" if kind == "dir" else "Picture")
                return
        except tk.TclError:
            pass

    def _disabled_source_keys(self, profile: "Profile") -> set[str]:
        """Canonical keys of the profile's disabled sources."""
        return {_source_match_key(path) for path in profile.disabled_sources}

    @staticmethod
    def _configure_source_tree(tree: "ttk.Treeview") -> None:
        tree.heading("type", text="Type")
        tree.heading("location", text="Location")
        tree.heading("scope", text="Scope")
        tree.heading("availability", text="Availability")
        # Metadata columns stay fixed; the Location column is fitted to the
        # tree's live width (see _bind_location_column_fit) so long paths use
        # the full width of wide windows instead of clipping mid-path while
        # the spare width sits empty in the last column. The initial 560 is
        # only the pre-layout default.
        tree.column("type", width=88, stretch=False)
        tree.column("location", width=560, stretch=False)
        tree.column("scope", width=110, stretch=False)
        tree.column("availability", width=120, stretch=False)
        _bind_location_column_fit(tree, 88 + 110 + 120)

    @staticmethod
    def _configure_assignments_tree(tree: "ttk.Treeview") -> None:
        tree.heading("monitor", text="Screen")
        tree.heading("location", text="Folder")
        tree.heading("availability", text="Availability")
        # Same live-width split as the source rows.
        tree.column("monitor", width=160, stretch=False)
        tree.column("location", width=480, stretch=False)
        tree.column("availability", width=120, stretch=False)
        _bind_location_column_fit(tree, 160 + 120)

    def _refresh_shared_sources_view(self) -> None:
        tree = vars(self).get("shared_sources_tree")
        if tree is None:
            return
        scope = str(self.profile_var.get())
        tree.delete(*tree.get_children())
        probed: list[str] = []
        for location in self._shared_sources_display:
            availability = self._disabled_or_availability(location)
            tree.insert(
                "",
                tk.END,
                values=(
                    self._shared_source_type(location),
                    location,
                    scope,
                    availability,
                ),
            )
            if availability == "Checking…":
                probed.append(location)
        self._start_availability_probe(tree, probed, type_column="type")

    def _refresh_web_sources_view(self) -> None:
        tree = vars(self).get("web_sources_tree")
        if tree is None:
            return
        scope = str(self.profile_var.get())
        try:
            cache_dir = web_source_cache_dir(Path(self.working_directory_var.get().strip() or "."))
        except Exception:
            cache_dir = None
        tree.delete(*tree.get_children())
        for kind, url in self._web_sources_display:
            if cache_dir is None:
                availability = "Not cached yet"
            else:
                count = web_source_cached_count(cache_dir, {"type": kind, "url": url})
                availability = f"{count} cached" if count > 0 else "Not cached yet"
            tree.insert(
                "",
                tk.END,
                values=(_web_source_display_type(kind), url, scope, availability),
            )

    def _refresh_monitor_assignments_view(self) -> None:
        tree = vars(self).get("monitor_assignments_tree")
        if tree is None:
            return
        tree.delete(*tree.get_children())
        probed: list[str] = []
        for monitor, paths in sorted(self._current_monitor_folders().items()):
            for path in paths:
                availability = self._disabled_or_availability(path)
                tree.insert(
                    "",
                    tk.END,
                    values=(monitor, path, availability),
                )
                if availability == "Checking…":
                    probed.append(path)
        self._start_availability_probe(tree, probed)

    def _selected_tree_location(self, tree: "ttk.Treeview") -> str | None:
        """Location value of the single selected row, or None."""
        selection = tree.selection()
        if not selection:
            return None
        values = tree.item(selection[0], "values")
        return str(values[1]) if len(values) > 1 else None

    def _shared_sources_from_display(self, existing: "Profile | None") -> list[str]:
        """Shared source paths for save; the saved list carries over when the
        display list is absent (partial construction) so saving never wipes it."""
        display = vars(self).get("_shared_sources_display")
        if display is None:
            return list(existing.shared_folders) if existing is not None else []
        return [str(location).strip() for location in display if str(location).strip()]

    def _disabled_sources_from_display(self, existing: "Profile | None") -> list[str]:
        """Disabled sources for save: the toggled rows, kept only while their
        source is still listed (shared or monitor), in canonical form."""
        display = vars(self).get("_disabled_sources_display")
        if display is None:
            return list(existing.disabled_sources) if existing is not None else []
        listed = {_source_match_key(path) for path in self._shared_sources_from_display(existing)}
        for paths in self._current_monitor_folders().values():
            listed.update(_source_match_key(path) for path in paths)
        # Cap like load_config does, so a save never persists entries the next
        # load would silently drop (which would re-enable them).
        return sorted(key for key in display if key in listed)[:MAX_DISABLED_SOURCES]

    def _profile_from_fields(self, name: str) -> Profile:
        interval_var = vars(self).get("interval_var")
        try:
            candidate = float(interval_var.get() if interval_var is not None else "10")
            # Non-finite values ("nan", "inf") are malformed for this field
            # and must not save as a frozen rotation, matching the config
            # loader's treatment of non-finite saved values. Out-of-range
            # values clamp to the nearest bound instead of failing the save.
            if not math.isfinite(candidate):
                raise ValueError
            interval_minutes = max(MIN_INTERVAL_MINUTES, min(MAX_INTERVAL_MINUTES, candidate))
        except (ValueError, tk.TclError):
            raise ValueError(
                "Interval must be a number of minutes between "
                f"{MIN_INTERVAL_MINUTES:g} and {MAX_INTERVAL_MINUTES:g}."
            ) from None
        postcard_count_var = vars(self).get("postcard_count_var")
        postcard_size_var = vars(self).get("postcard_size_var")
        postcard_span_var = vars(self).get("postcard_span_var")
        postcard_tilt_var = vars(self).get("postcard_tilt_var")
        postcard_background_var = vars(self).get("postcard_background_var")
        count_var = vars(self).get("polaroid_count_var")
        size_var = vars(self).get("polaroid_size_var")
        span_var = vars(self).get("polaroid_span_var")
        tilt_var = vars(self).get("polaroid_tilt_var")
        min_image_size_var = vars(self).get("min_image_size_var")
        if min_image_size_var is None:
            min_image_size = 0
        else:
            raw_min_image_size = str(min_image_size_var.get()).strip()
            try:
                min_image_size = max(0, min(int(raw_min_image_size), 100_000))
            except ValueError:
                raise ValueError(
                    "Minimum image size must be a whole number of pixels (0 means no limit)."
                ) from None
        ignore_hidden_var = vars(self).get("ignore_hidden_var")
        ignore_hidden = bool(ignore_hidden_var.get()) if ignore_hidden_var is not None else False
        ignore_patterns_var = vars(self).get("ignore_patterns_var")
        raw_patterns = str(ignore_patterns_var.get()).strip() if ignore_patterns_var is not None else ""
        ignore_patterns: list[str] = []
        seen_patterns: set[str] = set()
        for raw in raw_patterns.split(","):
            pattern = raw.strip()
            if not pattern:
                continue
            if len(pattern) > MAX_IGNORE_PATTERN_LENGTH:
                raise ValueError(
                    f"Each ignore pattern can be at most {MAX_IGNORE_PATTERN_LENGTH} characters: {pattern!r}"
                )
            lowered = pattern.lower()
            if lowered in seen_patterns:
                continue
            seen_patterns.add(lowered)
            ignore_patterns.append(pattern)
        if len(ignore_patterns) > MAX_IGNORE_PATTERNS:
            raise ValueError(f"At most {MAX_IGNORE_PATTERNS} ignore patterns can be saved.")
        excluded_paths_var = vars(self).get("excluded_source_paths_var")
        raw_excluded = (
            str(excluded_paths_var.get()).strip() if excluded_paths_var is not None else ""
        )
        excluded_paths: list[str] = []
        seen_excluded: set[str] = set()
        for raw in raw_excluded.split(","):
            candidate = raw.strip()
            if not candidate:
                continue
            expanded = os.path.expanduser(candidate)
            if not os.path.isabs(expanded):
                raise ValueError(
                    f"Excluded paths must be absolute (start with / or ~): {candidate}"
                )
            normalized = os.path.normpath(expanded)
            if len(normalized) > MAX_EXCLUDED_SOURCE_PATH_LENGTH:
                raise ValueError(
                    f"Each excluded path can be at most {MAX_EXCLUDED_SOURCE_PATH_LENGTH} characters: {normalized}"
                )
            if normalized in seen_excluded:
                continue
            seen_excluded.add(normalized)
            excluded_paths.append(normalized)
        if len(excluded_paths) > MAX_EXCLUDED_SOURCE_PATHS:
            raise ValueError(f"At most {MAX_EXCLUDED_SOURCE_PATHS} excluded paths can be saved.")
        image_types_var = vars(self).get("image_types_var")
        raw_types = str(image_types_var.get()).strip() if image_types_var is not None else ""
        image_types: list[str] = []
        seen_types: set[str] = set()
        for raw in raw_types.split(","):
            token = raw.strip().lower().lstrip(".")
            if not token or token in seen_types:
                continue
            if token not in SUPPORTED_TYPE_NAMES:
                raise ValueError(
                    f"Unknown image type {token!r}; supported types are {', '.join(SUPPORTED_TYPE_NAMES)}."
                )
            seen_types.add(token)
            image_types.append(token)
        sequential_var = vars(self).get("sequential_var")
        sequential = bool(sequential_var.get()) if sequential_var is not None else False
        match_orientation_var = vars(self).get("match_orientation_var")
        match_orientation = bool(match_orientation_var.get()) if match_orientation_var is not None else False
        rotate_on_startup_var = vars(self).get("rotate_on_startup_var")
        rotate_on_startup = bool(rotate_on_startup_var.get()) if rotate_on_startup_var is not None else True
        mirror_lockscreen_var = vars(self).get("mirror_lockscreen_var")
        mirror_lockscreen = bool(mirror_lockscreen_var.get()) if mirror_lockscreen_var is not None else False
        night_black_screen_var = vars(self).get("night_black_screen_var")
        night_black_screen = bool(night_black_screen_var.get()) if night_black_screen_var is not None else False
        night_start_var = vars(self).get("night_start_var")
        night_end_var = vars(self).get("night_end_var")
        raw_night_start = str(night_start_var.get()).strip() if night_start_var is not None else DEFAULT_NIGHT_START
        raw_night_end = str(night_end_var.get()).strip() if night_end_var is not None else DEFAULT_NIGHT_END
        parsed_night_start = parse_night_time(raw_night_start)
        parsed_night_end = parse_night_time(raw_night_end)
        if night_black_screen:
            if parsed_night_start is None:
                raise ValueError("Night window start time must use HH:MM (for example 22:00).")
            if parsed_night_end is None:
                raise ValueError("Night window end time must use HH:MM (for example 06:00).")
            if parsed_night_start == parsed_night_end:
                raise ValueError("The night window start and end times must differ.")
        night_start = raw_night_start if parsed_night_start is not None else DEFAULT_NIGHT_START
        night_end = raw_night_end if parsed_night_end is not None else DEFAULT_NIGHT_END
        suppress_process_var = vars(self).get("suppress_process_var")
        suppress_process_enabled = bool(suppress_process_var.get()) if suppress_process_var is not None else False
        suppress_process_name_var = vars(self).get("suppress_process_name_var")
        raw_suppress_process = (
            str(suppress_process_name_var.get()).strip() if suppress_process_name_var is not None else ""
        )
        if suppress_process_enabled:
            if not raw_suppress_process:
                raise ValueError("Enter the process name to watch, or turn the run condition off.")
            if len(raw_suppress_process) > MAX_SUPPRESS_PROCESS_LENGTH:
                raise ValueError(
                    f"The process name can be at most {MAX_SUPPRESS_PROCESS_LENGTH} characters "
                    "(Linux process names are limited to that length)."
                )
        else:
            raw_suppress_process = ""
        suppress_battery_var = vars(self).get("suppress_battery_var")
        suppress_on_battery = bool(suppress_battery_var.get()) if suppress_battery_var is not None else False
        suppress_remote_var = vars(self).get("suppress_remote_var")
        suppress_remote_session = bool(suppress_remote_var.get()) if suppress_remote_var is not None else False
        idle_only_var = vars(self).get("idle_only_var")
        idle_only = bool(idle_only_var.get()) if idle_only_var is not None else False
        idle_seconds_var = vars(self).get("idle_seconds_var")
        raw_idle_seconds = str(idle_seconds_var.get()).strip() if idle_seconds_var is not None else str(DEFAULT_IDLE_SECONDS)
        try:
            idle_seconds = int(raw_idle_seconds)
        except ValueError:
            raise ValueError("The idle time must be a whole number of seconds.") from None
        if not 0 <= idle_seconds <= MAX_IDLE_SECONDS:
            raise ValueError(f"The idle time must be between 0 and {MAX_IDLE_SECONDS} seconds.")
        suppress_locked_var = vars(self).get("suppress_locked_var")
        suppress_when_locked = bool(suppress_locked_var.get()) if suppress_locked_var is not None else False
        redraw_topology_var = vars(self).get("redraw_topology_var")
        redraw_on_topology_change = bool(redraw_topology_var.get()) if redraw_topology_var is not None else True
        next_hotkey_var = vars(self).get("next_hotkey_var")
        next_hotkey = (
            str(next_hotkey_var.get()).strip() if next_hotkey_var is not None else ""
        ) or DEFAULT_NEXT_HOTKEY
        pause_hotkey_var = vars(self).get("pause_hotkey_var")
        pause_hotkey = (
            str(pause_hotkey_var.get()).strip() if pause_hotkey_var is not None else ""
        ) or DEFAULT_PAUSE_HOTKEY
        previous_hotkey_var = vars(self).get("previous_hotkey_var")
        previous_hotkey = (
            str(previous_hotkey_var.get()).strip() if previous_hotkey_var is not None else ""
        ) or DEFAULT_PREVIOUS_HOTKEY
        redraw_hotkey_var = vars(self).get("redraw_hotkey_var")
        redraw_hotkey = (
            str(redraw_hotkey_var.get()).strip() if redraw_hotkey_var is not None else ""
        ) or DEFAULT_REDRAW_HOTKEY
        post_switch_command_var = vars(self).get("post_switch_command_var")
        raw_post_switch_command = (
            str(post_switch_command_var.get()).strip() if post_switch_command_var is not None else ""
        )
        if raw_post_switch_command:
            if len(raw_post_switch_command) > MAX_POST_SWITCH_COMMAND_LENGTH:
                raise ValueError(
                    f"The post-switch command can be at most {MAX_POST_SWITCH_COMMAND_LENGTH} characters."
                )
            try:
                shlex.split(raw_post_switch_command)
            except ValueError:
                raise ValueError(
                    "The post-switch command is not valid: enter one command line with balanced quotes."
                ) from None
        pixabay_api_key_var = vars(self).get("pixabay_api_key_var")
        pixabay_api_key = _coerce_pixabay_api_key(
            str(pixabay_api_key_var.get()) if pixabay_api_key_var is not None else ""
        )
        unsplash_api_key_var = vars(self).get("unsplash_api_key_var")
        unsplash_api_key = _coerce_unsplash_api_key(
            str(unsplash_api_key_var.get()) if unsplash_api_key_var is not None else ""
        )
        flickr_api_key_var = vars(self).get("flickr_api_key_var")
        flickr_api_key = _coerce_flickr_api_key(
            str(flickr_api_key_var.get()) if flickr_api_key_var is not None else ""
        )
        immich_api_key_var = vars(self).get("immich_api_key_var")
        immich_api_key = _coerce_immich_api_key(
            str(immich_api_key_var.get()) if immich_api_key_var is not None else ""
        )
        postcard_count = max(1, min(100, int(postcard_count_var.get()))) if postcard_count_var is not None else 4
        postcard_size = (
            max(0.0, min(1.0, float(postcard_size_var.get()))) if postcard_size_var is not None else 0.5
        )
        postcard_span = bool(postcard_span_var.get()) if postcard_span_var is not None else False
        postcard_tilt = bool(postcard_tilt_var.get()) if postcard_tilt_var is not None else True
        postcard_captions_var = vars(self).get("postcard_captions_var")
        postcard_captions = bool(postcard_captions_var.get()) if postcard_captions_var is not None else False
        postcard_background = (
            str(postcard_background_var.get()).strip().lower()
            if postcard_background_var is not None
            else POSTCARD_BACKGROUND_CHOICES[0]
        )
        if postcard_background not in POSTCARD_BACKGROUND_CHOICES:
            postcard_background = POSTCARD_BACKGROUND_CHOICES[0]
        polaroid_count = max(1, min(100, int(count_var.get()))) if count_var is not None else 4
        polaroid_size = max(0.0, min(1.0, float(size_var.get()))) if size_var is not None else 0.5
        polaroid_span = bool(span_var.get()) if span_var is not None else False
        polaroid_tilt = bool(tilt_var.get()) if tilt_var is not None else True
        polaroid_captions_var = vars(self).get("polaroid_captions_var")
        polaroid_captions = bool(polaroid_captions_var.get()) if polaroid_captions_var is not None else False
        polaroid_background_var = vars(self).get("polaroid_background_var")
        polaroid_background = (
            str(polaroid_background_var.get()).strip().lower()
            if polaroid_background_var is not None
            else POSTCARD_BACKGROUND_CHOICES[0]
        )
        if polaroid_background not in POSTCARD_BACKGROUND_CHOICES:
            polaroid_background = POSTCARD_BACKGROUND_CHOICES[0]
        polaroid_spacing_var = vars(self).get("polaroid_spacing_var")
        polaroid_spacing = DEFAULT_POLAROID_SPACING
        if polaroid_spacing_var is not None:
            try:
                polaroid_spacing = max(0, min(100, int(polaroid_spacing_var.get()))) / 100.0
            except (ValueError, tk.TclError):
                raise ValueError(
                    "Minimum spacing must be a whole number between 0 and 100."
                ) from None
        polaroid_overlap_var = vars(self).get("polaroid_overlap_var")
        polaroid_overlap = DEFAULT_POLAROID_OVERLAP
        if polaroid_overlap_var is not None:
            try:
                polaroid_overlap = max(0, min(100, int(polaroid_overlap_var.get()))) / 100.0
            except (ValueError, tk.TclError):
                raise ValueError(
                    "Maximum overlap must be a whole number between 0 and 100."
                ) from None
        collage_count_var = vars(self).get("collage_count_var")
        collage_count = DEFAULT_COLLAGE_COUNT
        if collage_count_var is not None:
            try:
                collage_count = max(
                    COLLAGE_COUNT_MIN, min(COLLAGE_COUNT_MAX, int(collage_count_var.get()))
                )
            except (ValueError, tk.TclError):
                raise ValueError(
                    "Pictures per collage must be a whole number "
                    f"between {COLLAGE_COUNT_MIN} and {COLLAGE_COUNT_MAX}."
                ) from None
        startup_delay_var = vars(self).get("startup_delay_var")
        startup_delay_minutes = DEFAULT_STARTUP_DELAY_MINUTES
        if startup_delay_var is not None:
            try:
                candidate = float(startup_delay_var.get())
                # Non-finite values ("nan", "inf") are malformed for this field
                # and must not silently save as the 720-minute cap, matching
                # the config loader's treatment of non-finite saved values.
                if not math.isfinite(candidate):
                    raise ValueError
                startup_delay_minutes = max(0.0, min(MAX_STARTUP_DELAY_MINUTES, candidate))
            except (ValueError, tk.TclError):
                raise ValueError(
                    "Startup delay must be a number of minutes between "
                    f"0 and {MAX_STARTUP_DELAY_MINUTES:g}."
                ) from None
        fade_transition_var = vars(self).get("fade_transition_var")
        fade_transition_seconds = DEFAULT_FADE_TRANSITION_SECONDS
        if fade_transition_var is not None:
            try:
                candidate = float(fade_transition_var.get())
                if not math.isfinite(candidate):
                    raise ValueError
                fade_transition_seconds = max(0.0, min(MAX_FADE_TRANSITION_SECONDS, candidate))
            except (ValueError, tk.TclError):
                raise ValueError(
                    "Fade transition must be a number of seconds between "
                    f"0 and {MAX_FADE_TRANSITION_SECONDS:g} (0 = no fade)."
                ) from None
        fit_mode = FIT_MODE_LABEL_TO_VALUE.get(str(self.fit_mode_var.get()).strip(), "fit_bars")
        # Exclusions are managed on the Never Show Again page, not in these fields; carry the
        # current profile's list forward so saving or renaming never silently wipes it.
        existing = self.config_data.profiles.get(self.profile_var.get())
        excluded_images = list(existing.excluded_images) if existing is not None else []
        # Web sources live on the Sources page; carry the saved list forward when the
        # display list is absent (partial construction) so saving never silently wipes URLs.
        web_sources_display = vars(self).get("_web_sources_display")
        if web_sources_display is None:
            web_sources = list(existing.web_sources) if existing is not None else []
        else:
            web_sources: list[dict[str, str]] = []
            invalid_web_urls: list[str] = []
            seen_web_urls: set[str] = set()
            for kind, candidate in web_sources_display:
                url = validate_web_url(candidate)
                if url is None:
                    invalid_web_urls.append(str(candidate))
                    continue
                if kind == WEB_WALLHAVEN_TYPE:
                    if validate_wallhaven_url(url) is None:
                        invalid_web_urls.append(str(candidate))
                        continue
                    entry_kind = WEB_WALLHAVEN_TYPE
                elif kind == WEB_PIXABAY_TYPE:
                    if validate_pixabay_url(url) is None:
                        invalid_web_urls.append(str(candidate))
                        continue
                    entry_kind = WEB_PIXABAY_TYPE
                elif kind == WEB_UNSPLASH_TYPE:
                    if validate_unsplash_url(url) is None:
                        invalid_web_urls.append(str(candidate))
                        continue
                    entry_kind = WEB_UNSPLASH_TYPE
                elif kind == WEB_FLICKR_TYPE:
                    if validate_flickr_url(url) is None:
                        invalid_web_urls.append(str(candidate))
                        continue
                    entry_kind = WEB_FLICKR_TYPE
                elif kind == WEB_IMMICH_TYPE:
                    if validate_immich_url(url) is None:
                        invalid_web_urls.append(str(candidate))
                        continue
                    entry_kind = WEB_IMMICH_TYPE
                elif kind == WEB_FEED_TYPE:
                    entry_kind = WEB_FEED_TYPE
                else:
                    entry_kind = WEB_SOURCE_TYPE
                if url in seen_web_urls:
                    continue
                seen_web_urls.add(url)
                web_sources.append({"type": entry_kind, "url": url})
            if len(web_sources) > MAX_WEB_SOURCES:
                raise ValueError(f"A profile can list at most {MAX_WEB_SOURCES} web sources.")
            if invalid_web_urls:
                shown = "\n".join(invalid_web_urls[:5])
                extra = f"\n…and {len(invalid_web_urls) - 5} more." if len(invalid_web_urls) > 5 else ""
                raise ValueError(
                    "Invalid web source URL(s) — use http/https image or feed URLs:\n" + shown + extra
                )
        # Overlay fields live on the Overlays page; carry the saved values forward when the
        # widgets are absent (partial construction) so saving never fails or wipes zones.
        overlay_title_var = vars(self).get("overlay_title_var")
        overlay_title = bool(overlay_title_var.get()) if overlay_title_var is not None else False
        overlay_artist_var = vars(self).get("overlay_artist_var")
        overlay_artist = bool(overlay_artist_var.get()) if overlay_artist_var is not None else False
        overlay_date_var = vars(self).get("overlay_date_var")
        overlay_date = bool(overlay_date_var.get()) if overlay_date_var is not None else False
        overlay_calendar_var = vars(self).get("overlay_calendar_var")
        overlay_calendar = bool(overlay_calendar_var.get()) if overlay_calendar_var is not None else False
        overlay_calendar_position_combo = vars(self).get("overlay_calendar_position_combo")
        overlay_calendar_position_var = vars(self).get("overlay_calendar_position_var")
        # The combo's display is authoritative for the user's choice (a
        # ttk.Combobox has no variable= binding); the var is the fallback.
        position_label = (
            overlay_calendar_position_combo.get()
            if overlay_calendar_position_combo is not None
            else (overlay_calendar_position_var.get() if overlay_calendar_position_var is not None else "")
        )
        position_values = {label: value for label, value in OVERLAY_CALENDAR_POSITION_CHOICES}
        overlay_calendar_position = position_values.get(position_label, DEFAULT_OVERLAY_CALENDAR_POSITION)
        overlay_calendar_view_combo = vars(self).get("overlay_calendar_view_combo")
        overlay_calendar_view_var = vars(self).get("overlay_calendar_view_var")
        view_label = (
            overlay_calendar_view_combo.get()
            if overlay_calendar_view_combo is not None
            else (overlay_calendar_view_var.get() if overlay_calendar_view_var is not None else "")
        )
        view_values = {label: value for label, value in OVERLAY_CALENDAR_VIEW_CHOICES}
        overlay_calendar_view = view_values.get(view_label, DEFAULT_OVERLAY_CALENDAR_VIEW)
        zones_display = vars(self).get("_no_draw_zones_display")
        if zones_display is None:
            no_draw_zones = list(existing.no_draw_zones) if existing is not None else []
        else:
            no_draw_zones = [
                NoDrawZone(monitor, left, top, width, height)
                for monitor, left, top, width, height in zones_display
            ]
        return Profile(
            name=name,
            interval_minutes=interval_minutes,
            mode=self.mode_var.get(),
            recursive=self.recursive_var.get(),
            min_image_size=min_image_size,
            ignore_hidden=ignore_hidden,
            ignore_patterns=ignore_patterns,
            image_types=image_types,
            sequential=sequential,
            match_orientation=match_orientation,
            rotate_on_startup=rotate_on_startup,
            night_black_screen=night_black_screen,
            night_start=night_start,
            night_end=night_end,
            mirror_lockscreen=mirror_lockscreen,
            suppress_process=raw_suppress_process,
            suppress_on_battery=suppress_on_battery,
            suppress_remote_session=suppress_remote_session,
            idle_only=idle_only,
            idle_seconds=idle_seconds,
            suppress_when_locked=suppress_when_locked,
            postcard_captions=postcard_captions,
            polaroid_captions=polaroid_captions,
            shared_folders=self._shared_sources_from_display(existing),
            monitor_folders={monitor: list(paths) for monitor, paths in self._current_monitor_folders().items()},
            black_hotkey=self.hotkey_var.get().strip() or DEFAULT_BLACK_HOTKEY,
            next_hotkey=next_hotkey,
            pause_hotkey=pause_hotkey,
            desktop=self.desktop_var.get(),
            effect=self.effect_var.get(),
            bar_color=self.bar_color_var.get(),
            fit_mode=fit_mode,
            postcard_background=postcard_background,
            postcard_count=postcard_count,
            postcard_size=postcard_size,
            postcard_span=postcard_span,
            postcard_tilt=postcard_tilt,
            polaroid_count=polaroid_count,
            polaroid_size=polaroid_size,
            polaroid_span=polaroid_span,
            polaroid_tilt=polaroid_tilt,
            polaroid_background=polaroid_background,
            polaroid_spacing=polaroid_spacing,
            polaroid_overlap=polaroid_overlap,
            collage_count=collage_count,
            startup_delay_minutes=startup_delay_minutes,
            fade_transition_seconds=fade_transition_seconds,
            redraw_on_topology_change=redraw_on_topology_change,
            excluded_images=excluded_images,
            excluded_paths=excluded_paths,
            disabled_sources=self._disabled_sources_from_display(existing),
            web_sources=web_sources,
            overlay_title=overlay_title,
            overlay_artist=overlay_artist,
            overlay_date=overlay_date,
            overlay_calendar=overlay_calendar,
            overlay_calendar_position=overlay_calendar_position,
            overlay_calendar_view=overlay_calendar_view,
            no_draw_zones=no_draw_zones,
            previous_hotkey=previous_hotkey,
            redraw_hotkey=redraw_hotkey,
            post_switch_command=raw_post_switch_command,
            pixabay_api_key=pixabay_api_key,
            unsplash_api_key=unsplash_api_key,
            flickr_api_key=flickr_api_key,
            immich_api_key=immich_api_key,
        )

    def _save_current(self, show_success: bool = True) -> bool:
        if self._any_worker_busy():
            return False
        try:
            name = self.profile_var.get()
            profile = self._profile_from_fields(name)
            self.config_data.profiles[name] = profile
            self.config_data.active_profile = name
            save_config(self.config_data)
            self._refresh_profiles()
            # The saved values become the new dirty-state baseline.
            self._loaded_profile = copy.deepcopy(profile)
            self._refresh_unsaved_indicator()
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))
            return False
        # The status line is reporting only: a failure there must not flip an
        # already-durable save into a reported failure.
        if show_success:
            self._set_status(f"Saved profile {name!r}.")
        return True

    def _on_profile_field_change(self, *_args: object) -> None:
        self._refresh_unsaved_indicator()

    @staticmethod
    def _profile_edit_fields(profile: Profile) -> dict[str, Any]:
        """The saved-profile fields that pending edits can change.

        ``excluded_images`` is persisted immediately by the Never Show Again
        page, and ``name`` identifies the profile rather than a pending edit
        (renaming has its own explicit save path), so neither marks the
        profile dirty.
        """
        data = dataclasses.asdict(profile)
        data.pop("excluded_images", None)
        data.pop("name", None)
        # disabled_sources is a set semantically: the UI emits it sorted while
        # the CLI appends in call order, so compare order-independently or a
        # profile saved from the CLI reads as perpetually "Unsaved".
        data["disabled_sources"] = sorted(data.get("disabled_sources") or ())
        return data

    def _current_profile_snapshot(self) -> Profile | None:
        """Build the profile from the current fields, or None when invalid."""
        try:
            return self._profile_from_fields(self.profile_var.get())
        except ValueError:
            return None

    def profile_is_dirty(self) -> bool:
        loaded = vars(self).get("_loaded_profile")
        if loaded is None:
            return False
        current = self._current_profile_snapshot()
        if current is None:
            # An invalid edit cannot match the saved values.
            return True
        return self._profile_edit_fields(current) != self._profile_edit_fields(loaded)

    def _refresh_unsaved_indicator(self) -> None:
        unsaved_var = vars(self).get("unsaved_var")
        if unsaved_var is None:
            return
        dirty = self.profile_is_dirty()
        unsaved_var.set("Unsaved" if dirty else "")
        revert_button = vars(self).get("profile_revert_button")
        if revert_button is not None:
            enabled = dirty and not self._any_worker_busy()
            revert_button.state(["!disabled"] if enabled else ["disabled"])

    def _revert_current(self) -> None:
        if self._any_worker_busy():
            return
        loaded = vars(self).get("_loaded_profile")
        if loaded is None or not self.profile_is_dirty():
            return
        self.profile_var.set(loaded.name)
        self._load_profile(loaded.name)

    def _on_profile_selected(self, _event: object = None) -> None:
        loaded = vars(self).get("_loaded_profile")
        loaded_name = loaded.name if loaded is not None else self.profile_var.get()
        new_name = self.profile_var.get()
        if new_name == loaded_name:
            return
        if not self.profile_is_dirty():
            self._load_profile(new_name)
            return
        save = messagebox.askyesnocancel(
            "Unsaved changes",
            (
                f"Profile {loaded_name!r} has unsaved changes.\n\n"
                f"Save them before switching to {new_name!r}?"
            ),
            parent=self,
        )
        if save is None:
            # Cancel: keep the loaded profile and restore the selection.
            self.profile_var.set(loaded_name)
            return
        if save:
            # Save the pending edits under the profile that owns them, then
            # switch; a failed save keeps the user on the current profile.
            self.profile_var.set(loaded_name)
            if not self._save_current(show_success=False):
                return
        self.profile_var.set(new_name)
        self._load_profile(new_name)

    def _ask_profile_name(self, title: str, prompt: str, *, initialvalue: str = "") -> str | None:
        return simpledialog.askstring(title, prompt, initialvalue=initialvalue, parent=self)

    def _default_new_profile_name(self) -> str:
        base = "New Profile"
        if base not in self.config_data.profiles:
            return base
        i = 2
        while f"{base} {i}" in self.config_data.profiles:
            i += 1
        return f"{base} {i}"

    def _validated_profile_name(self, raw_name: str | None, *, existing_name: str | None = None) -> str | None:
        if raw_name is None:
            return None
        name = raw_name.strip()
        if not name:
            messagebox.showerror("Invalid profile name", "Profile name cannot be blank.")
            return None
        if name != existing_name and name in self.config_data.profiles:
            messagebox.showerror("Profile exists", f"A profile named {name!r} already exists.")
            return None
        return name

    def _new_profile(self) -> None:
        if self._any_worker_busy():
            return
        suggested = self._default_new_profile_name()
        name = self._validated_profile_name(
            self._ask_profile_name("New profile", "Profile name:", initialvalue=suggested)
        )
        if not name:
            return
        self.config_data.profiles[name] = Profile(name=name)
        self.config_data.active_profile = name
        save_config(self.config_data)
        self._refresh_profiles()
        self.profile_var.set(name)
        self._load_profile(name)

    def _rename_profile(self) -> None:
        if self._any_worker_busy():
            return
        old_name = self.profile_var.get()
        if old_name not in self.config_data.profiles:
            messagebox.showerror("Rename failed", f"No profile named {old_name!r}.")
            return
        new_name = self._validated_profile_name(
            self._ask_profile_name("Rename profile", "Profile name:", initialvalue=old_name),
            existing_name=old_name,
        )
        if not new_name or new_name == old_name:
            return
        try:
            profile = self._profile_from_fields(new_name)
            self.config_data.profiles.pop(old_name)
            self.config_data.profiles[new_name] = profile
            self.config_data.active_profile = new_name
            save_config(self.config_data)
            self._refresh_profiles()
            self.profile_var.set(new_name)
            self._load_profile(new_name)
        except Exception as exc:
            messagebox.showerror("Rename failed", str(exc))

    def _delete_profile(self) -> None:
        if self._any_worker_busy():
            return
        name = self.profile_var.get()
        if len(self.config_data.profiles) <= 1:
            messagebox.showwarning("Cannot delete", "At least one profile is required.")
            return
        if not messagebox.askyesno("Delete profile", f"Delete profile {name!r}?"):
            return
        del self.config_data.profiles[name]
        self.config_data.active_profile = next(iter(self.config_data.profiles))
        save_config(self.config_data)
        self._refresh_profiles()
        self.profile_var.set(self.config_data.active_profile)
        self._load_profile(self.config_data.active_profile)

    def _refresh_profiles(self) -> None:
        values = sorted(self.config_data.profiles)
        self.profile_combo.configure(values=values)

    def _selected_public_collection(self) -> public_collections.PublicCollection:
        selected_name = self.collections_name_var.get()
        for collection in public_collections.PUBLIC_COLLECTIONS:
            if collection.name == selected_name:
                return collection
        raise public_collections.CollectionDownloadError(f"Unknown public collection: {selected_name}")

    def _refresh_collection_description(self) -> None:
        try:
            self.collections_description_var.set(self._selected_public_collection().description)
        except public_collections.CollectionDownloadError as exc:
            self.collections_description_var.set(str(exc))

    def _browse_collections_root(self) -> None:
        current = Path(self.collections_root_var.get().strip() or Path.home()).expanduser()
        initial = current if current.is_dir() else current.parent
        selected = self._ask_folder(initialdir=str(initial), title="Choose a folder for public collections")
        if selected:
            self.collections_root_var.set(str(Path(selected).expanduser().absolute()))

    def _open_collection_source(self, source: public_collections.RecommendedSource) -> None:
        if source not in public_collections.RECOMMENDED_SOURCES:
            messagebox.showerror("Could not open source", "The selected collection source is not trusted.", parent=self)
            return
        opener = shutil.which("xdg-open")
        if opener is None:
            messagebox.showerror(
                "Could not open source",
                f"xdg-open is unavailable. Open this address manually:\n{source.url}",
                parent=self,
            )
            return
        try:
            subprocess.Popen(
                [opener, source.url],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
                shell=False,
            )
        except OSError as exc:
            messagebox.showerror("Could not open source", str(exc), parent=self)

    def _download_public_collection(self) -> None:
        if self._any_worker_busy():
            return
        try:
            collection = self._selected_public_collection()
            count = int(self.collections_count_var.get())
            if count < 10 or count > 100:
                raise ValueError("Choose between 10 and 100 images.")
            root_text = self.collections_root_var.get().strip()
            if not root_text:
                raise ValueError("Choose a collection library folder.")
            root = Path(root_text).expanduser().absolute()
            destination = root / collection.slug
        except (ValueError, public_collections.CollectionDownloadError) as exc:
            messagebox.showerror("Could not start collection download", str(exc), parent=self)
            return

        self._collection_cancel.clear()
        self._collection_busy = True
        self.collections_status_var.set("Starting collection download...")
        self._refresh_worker_controls()

        def progress(completed: int, total: int, name: str) -> None:
            self._operation_results.put(("collection-progress", (completed, total, name), None))

        def run() -> None:
            try:
                proxy = load_config(create=False).web_proxy
                result = public_collections.download_public_collection(
                    collection.slug,
                    destination,
                    count,
                    cancelled=self._collection_cancel.is_set,
                    progress=progress,
                    proxy=proxy,
                )
            except Exception as exc:
                self._operation_results.put(("collection-done", None, exc))
            else:
                self._operation_results.put(("collection-done", result, None))

        worker = threading.Thread(target=run, name="mbs-public-collection-download", daemon=False)
        self._collection_worker = worker
        try:
            worker.start()
        except Exception:
            self._collection_worker = None
            self._collection_busy = False
            self._refresh_worker_controls()
            raise

    def _cancel_public_collection_download(self) -> None:
        if self._optional_attr("_collection_busy", False):
            self._collection_cancel.set()
            self.collections_status_var.set("Cancellation requested; finishing the current safe download step...")

    def _ask_folder(self, *, initialdir: str | None = None, title: str | None = None) -> str:
        if initialdir and title:
            return filedialog.askdirectory(initialdir=initialdir, title=title)
        if initialdir:
            return filedialog.askdirectory(initialdir=initialdir)
        if title:
            return filedialog.askdirectory(title=title)
        return filedialog.askdirectory()

    def _add_shared_folder(self, *, initialdir: str | None = None, title: str | None = None) -> None:
        folder = self._ask_folder(initialdir=initialdir, title=title)
        if folder:
            self._append_shared_source(folder)

    def _add_shared_folder_from_root(self) -> None:
        self._add_shared_folder(initialdir="/", title="Add a wallpaper folder from any mounted drive")

    def _append_shared_source(self, location: str) -> bool:
        """Add one shared source row (deduped). Returns False on duplicates."""
        location = location.strip()
        if not location or location in self._shared_sources_display:
            return False
        self._shared_sources_display.append(location)
        self._refresh_shared_sources_view()
        self._refresh_unsaved_indicator()
        return True

    def _ask_picture(self) -> str:
        pictures = Path.home() / "Pictures"
        initial_directory = pictures if pictures.is_dir() else Path.home()
        return filedialog.askopenfilename(
            parent=self,
            initialdir=str(initial_directory),
            title="Add an individual wallpaper picture",
            filetypes=(
                ("Supported pictures", SUPPORTED_PICTURE_PATTERNS),
                ("All files", "*"),
            ),
        )

    def _add_shared_picture(self) -> None:
        selected = self._ask_picture()
        if not selected:
            return
        try:
            picture = _selected_source_picture(selected)
        except Exception as exc:
            messagebox.showerror("Could not add picture", str(exc), parent=self)
            return
        if not self._append_shared_source(str(picture)):
            self._set_status(f"Picture already in the shared source list: {picture}")
            return
        self._set_status(
            f"Added to the shared source list: {picture} — choose Save Profile to keep this change."
        )

    def _remove_selected_shared_source(self) -> None:
        if self._any_worker_busy():
            return
        location = self._selected_tree_location(self.shared_sources_tree)
        if location is None:
            self._set_status("Select a source row first, then choose Remove.")
            return
        if location not in self._shared_sources_display:
            self._refresh_shared_sources_view()
            return
        self._shared_sources_display.remove(location)
        # Prune the disable state too: otherwise re-adding the same path in
        # this session would resurrect it as Disabled on the next save.
        self._disabled_sources_display.discard(_source_match_key(location))
        self._refresh_shared_sources_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"Removed from the shared source list: {location} — choose Save Profile to keep this change."
        )

    def _reveal_selected_shared_source(self) -> None:
        location = self._selected_tree_location(self.shared_sources_tree)
        if location is None:
            self._set_status("Select a source row first, then choose Reveal.")
            return
        path = Path(location)
        try:
            if path.is_dir():
                _open_desktop_target(
                    path,
                    failure_subject="the selected source folder",
                    recovery="Check the desktop file manager.",
                )
            elif path.is_file():
                _open_desktop_target(
                    path.parent,
                    failure_subject="the selected picture's containing folder",
                    recovery="Check the desktop file manager.",
                )
            else:
                messagebox.showerror(
                    "Source not found",
                    f"This source no longer exists:\n{location}\n\nRemove the row if you no longer want it in the profile.",
                    parent=self,
                )
        except Exception as exc:
            messagebox.showerror("Could not reveal source", str(exc), parent=self)

    def _set_selected_shared_source_disabled(self, disabled: bool) -> None:
        """Temporarily disable or re-enable the selected shared source row."""
        if self._any_worker_busy():
            return
        location = self._selected_tree_location(self.shared_sources_tree)
        if location is None:
            self._set_status(
                "Select a source row first, then choose "
                + ("Disable" if disabled else "Enable")
                + "."
            )
            return
        if location not in self._shared_sources_display:
            self._refresh_shared_sources_view()
            return
        key = _source_match_key(location)
        if disabled and key in self._disabled_sources_display:
            self._set_status(f"Already disabled: {location}")
            return
        if not disabled and key not in self._disabled_sources_display:
            self._set_status(f"Already enabled: {location}")
            return
        if disabled:
            self._disabled_sources_display.add(key)
            action = "Disabled"
        else:
            self._disabled_sources_display.discard(key)
            action = "Re-enabled"
        self._refresh_shared_sources_view()
        # The refresh rebuilds every row and clears the selection; keep the
        # toggled row selected so a repeat click reports "Already disabled"/
        # "Already enabled" instead of asking to select a row again.
        self._restore_shared_row_selection(location)
        self._refresh_monitor_assignments_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"{action}: {location} — it stays in the list but rotation skips it "
            "until you change it back. Choose Save Profile to keep this change."
        )

    def _restore_shared_row_selection(self, location: str) -> None:
        """Re-select the row for ``location`` after a shared-tree refresh."""
        for child in self.shared_sources_tree.get_children():
            values = self.shared_sources_tree.item(child, "values")
            if len(values) > 1 and str(values[1]) == location:
                self.shared_sources_tree.selection_set(child)
                return

    def _disable_selected_shared_source(self) -> None:
        self._set_selected_shared_source_disabled(True)

    def _enable_selected_shared_source(self) -> None:
        self._set_selected_shared_source_disabled(False)

    def _web_source_entries(self) -> list[tuple[str, str]]:
        """Current (kind, url) pairs from the web source rows, deduped by URL."""
        entries: list[tuple[str, str]] = []
        seen: set[str] = set()
        for kind, url in self._web_sources_display:
            if url in seen:
                continue
            seen.add(url)
            entries.append((kind, url))
        return entries

    def _add_web_source_from_entry(self, kind: str = WEB_SOURCE_TYPE) -> None:
        is_feed = kind == WEB_FEED_TYPE
        noun = "feed URL" if is_feed else "direct image URL"
        button = "Add feed" if is_feed else "Add URL"
        if self._any_worker_busy():
            return
        raw = self.web_url_entry.get().strip()
        if not raw:
            self._set_status(
                f"Enter a {noun} (http:// or https://) and choose {button}."
                + (" Feeds are RSS/Atom documents whose items carry pictures." if is_feed else "")
            )
            return
        url = validate_web_url(raw)
        if url is None:
            messagebox.showerror(
                "Invalid web source URL",
                f"Not a usable {noun} (use http:// or https://):\n{raw}",
                parent=self,
            )
            return
        existing = [url for _kind, url in self._web_source_entries()]
        if url in existing:
            self._set_status(f"That URL is already listed: {url}")
            return
        if len(existing) >= MAX_WEB_SOURCES:
            messagebox.showerror(
                "Too many web sources",
                f"A profile can list at most {MAX_WEB_SOURCES} web sources (image URLs, feeds, Wallhaven, Pixabay, Unsplash, Flickr and Immich searches combined).",
                parent=self,
            )
            return
        self._web_sources_display.append((kind, url))
        self._refresh_web_sources_view()
        self.web_url_entry.delete(0, tk.END)
        self._refresh_unsaved_indicator()
        what = "RSS/Atom feed" if is_feed else "web source"
        self._set_status(
            f"Added {what}: {url} — choose Save Profile to keep this profile change."
        )

    def _choose_wallhaven_search_fields(self) -> dict[str, str] | None:
        """Modal dialog to build one Wallhaven search; None when cancelled.

        Returns the raw field values (search text, minimum resolution,
        colors, sorting choice); the caller validates them with the shared
        sources rules.
        """
        selected: dict[str, dict[str, str] | None] = {"value": None}

        dialog = tk.Toplevel(self)
        dialog.title("Add Wallhaven search")
        dialog.transient(self)
        dialog.resizable(False, False)

        q_var = tk.StringVar()
        atleast_var = tk.StringVar()
        colors_var = tk.StringVar()
        sort_var = tk.StringVar(value=WALLHAVEN_SORT_CHOICES[0][0])

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="Wallhaven search (keyless public image search). Every filter is optional; "
            "leave them all empty for the newest wallpapers.",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(frame, text="Search text (fuzzy tags/keywords):").pack(anchor="w")
        q_entry = ttk.Entry(frame, textvariable=q_var, width=42)
        q_entry.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Minimum resolution (WIDTHxHEIGHT):").pack(anchor="w")
        ttk.Entry(frame, textvariable=atleast_var, width=42).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Colors (comma-separated, from the Wallhaven palette):").pack(anchor="w")
        ttk.Entry(frame, textvariable=colors_var, width=42).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Sort by:").pack(anchor="w")
        sort_combo = ttk.Combobox(
            frame,
            textvariable=sort_var,
            values=[label for label, _value in WALLHAVEN_SORT_CHOICES],
            state="readonly",
            width=30,
        )
        sort_combo.pack(fill=tk.X, pady=(0, 10))

        def ok() -> None:
            sort_value = dict(WALLHAVEN_SORT_CHOICES).get(sort_var.get().strip(), "")
            selected["value"] = {
                "q": q_var.get(),
                "atleast": atleast_var.get(),
                "colors": colors_var.get(),
                "sorting": sort_value,
            }
            dialog.destroy()

        def cancel() -> None:
            selected["value"] = None
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=cancel).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(buttons, text="Add", command=ok).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        q_entry.focus_set()
        dialog.bind("<Return>", lambda _event: ok())
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.wait_window()
        return selected["value"]

    def _add_wallhaven_search(self) -> None:
        if self._any_worker_busy():
            return
        params = self._choose_wallhaven_search_fields()
        if params is None:
            return
        url = build_wallhaven_search_url(**params)
        if url is None:
            messagebox.showerror(
                "Invalid Wallhaven search",
                "\n".join(wallhaven_search_field_errors(**params)) or "Invalid search fields.",
                parent=self,
            )
            return
        existing = [entry_url for _kind, entry_url in self._web_source_entries()]
        if url in existing:
            self._set_status(f"That Wallhaven search is already listed: {url}")
            return
        if len(existing) >= MAX_WEB_SOURCES:
            messagebox.showerror(
                "Too many web sources",
                f"A profile can list at most {MAX_WEB_SOURCES} web sources "
                f"(image URLs, feeds, Wallhaven, Pixabay, Unsplash, Flickr and Immich searches combined).",
                parent=self,
            )
            return
        self._web_sources_display.append((WEB_WALLHAVEN_TYPE, url))
        self._refresh_web_sources_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"Added Wallhaven search: {url} — choose Save Profile to keep this profile change."
        )

    def _choose_pixabay_search_fields(self) -> dict[str, str] | None:
        """Modal dialog to build one Pixabay search; None when cancelled.

        Returns the raw field values (search text, orientation, category,
        minimum width, order choice); the caller validates them with the
        shared sources rules.
        """
        selected: dict[str, dict[str, str] | None] = {"value": None}

        dialog = tk.Toplevel(self)
        dialog.title("Add Pixabay search")
        dialog.transient(self)
        dialog.resizable(False, False)

        q_var = tk.StringVar()
        orientation_var = tk.StringVar(value="All")
        category_var = tk.StringVar(value="Any")
        min_width_var = tk.StringVar()
        order_var = tk.StringVar(value="Most popular")

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="Pixabay search (free API key from pixabay.com). Every filter is optional; "
            "leave them all empty for the most popular pictures. The profile's API key is "
            "used when the listing refreshes, and is never stored in the search URL.",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(frame, text="Search text (keyword search; empty = any pictures):").pack(anchor="w")
        q_entry = ttk.Entry(frame, textvariable=q_var, width=42)
        q_entry.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Orientation:").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=orientation_var,
            values=["All", "Horizontal", "Vertical"],
            state="readonly",
            width=30,
        ).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Category:").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=category_var,
            values=["Any", *PIXABAY_CATEGORIES],
            state="readonly",
            width=30,
        ).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Minimum width (pixels; empty = no limit):").pack(anchor="w")
        ttk.Entry(frame, textvariable=min_width_var, width=42).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Order by:").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=order_var,
            values=["Most popular", "Latest"],
            state="readonly",
            width=30,
        ).pack(fill=tk.X, pady=(0, 10))

        def ok() -> None:
            orientation = {
                "All": "",
                "Horizontal": "horizontal",
                "Vertical": "vertical",
            }.get(orientation_var.get().strip(), "")
            category_raw = category_var.get().strip()
            category = "" if category_raw in ("", "Any") else category_raw.lower()
            order = {
                "Most popular": "popular",
                "Latest": "latest",
            }.get(order_var.get().strip(), "")
            selected["value"] = {
                "q": q_var.get(),
                "orientation": orientation,
                "category": category,
                "min_width": min_width_var.get(),
                "order": order,
            }
            dialog.destroy()

        def cancel() -> None:
            selected["value"] = None
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=cancel).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(buttons, text="Add", command=ok).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        q_entry.focus_set()
        dialog.bind("<Return>", lambda _event: ok())
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.wait_window()
        return selected["value"]

    def _add_pixabay_search(self) -> None:
        if self._any_worker_busy():
            return
        if not str(self.pixabay_api_key_var.get()).strip():
            messagebox.showerror(
                "Pixabay API key missing",
                "Store a free Pixabay API key first (this page's Pixabay API key row, or: "
                "mint-background-switcher web-source pixabay-key KEY).",
                parent=self,
            )
            return
        params = self._choose_pixabay_search_fields()
        if params is None:
            return
        url = build_pixabay_search_url(**params)
        if url is None:
            messagebox.showerror(
                "Invalid Pixabay search",
                "\n".join(pixabay_search_field_errors(**params)) or "Invalid search fields.",
                parent=self,
            )
            return
        existing = [entry_url for _kind, entry_url in self._web_source_entries()]
        if url in existing:
            self._set_status(f"That Pixabay search is already listed: {url}")
            return
        if len(existing) >= MAX_WEB_SOURCES:
            messagebox.showerror(
                "Too many web sources",
                f"A profile can list at most {MAX_WEB_SOURCES} web sources "
                f"(image URLs, feeds, Wallhaven, Pixabay, Unsplash, Flickr and Immich searches combined).",
                parent=self,
            )
            return
        self._web_sources_display.append((WEB_PIXABAY_TYPE, url))
        self._refresh_web_sources_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"Added Pixabay search: {url} — choose Save Profile to keep this profile change."
        )

    def _choose_unsplash_search_fields(self) -> dict[str, str] | None:
        """Modal dialog to build one Unsplash search; None when cancelled.

        Returns the raw field values (search text, orientation, minimum
        width, order choice); the caller validates them with the shared
        sources rules.
        """
        selected: dict[str, dict[str, str] | None] = {"value": None}

        dialog = tk.Toplevel(self)
        dialog.title("Add Unsplash search")
        dialog.transient(self)
        dialog.resizable(False, False)

        q_var = tk.StringVar()
        orientation_var = tk.StringVar(value="All")
        min_width_var = tk.StringVar()
        order_var = tk.StringVar(value="Relevance")

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="Unsplash search (free API key from unsplash.com). Every filter is "
            "optional; leave them all empty for the most relevant pictures. The "
            "profile's API key is used when the listing refreshes, and is never "
            "stored in the search URL.",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(frame, text="Search text (keyword search; empty = any pictures):").pack(anchor="w")
        q_entry = ttk.Entry(frame, textvariable=q_var, width=42)
        q_entry.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Orientation:").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=orientation_var,
            values=["All", "Landscape", "Portrait"],
            state="readonly",
            width=30,
        ).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Minimum width (pixels; empty = no limit):").pack(anchor="w")
        ttk.Entry(frame, textvariable=min_width_var, width=42).pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Order by:").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=order_var,
            values=["Relevance", "Latest"],
            state="readonly",
            width=30,
        ).pack(fill=tk.X, pady=(0, 10))

        def ok() -> None:
            orientation = {
                "All": "",
                "Landscape": "landscape",
                "Portrait": "portrait",
            }.get(orientation_var.get().strip(), "")
            order = {
                "Relevance": "",
                "Latest": "latest",
            }.get(order_var.get().strip(), "")
            selected["value"] = {
                "q": q_var.get(),
                "orientation": orientation,
                "min_width": min_width_var.get(),
                "order": order,
            }
            dialog.destroy()

        def cancel() -> None:
            selected["value"] = None
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=cancel).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(buttons, text="Add", command=ok).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        q_entry.focus_set()
        dialog.bind("<Return>", lambda _event: ok())
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.wait_window()
        return selected["value"]

    def _add_unsplash_search(self) -> None:
        if self._any_worker_busy():
            return
        if not str(self.unsplash_api_key_var.get()).strip():
            messagebox.showerror(
                "Unsplash API key missing",
                "Store a free Unsplash API key first (this page's Unsplash API key field, or: "
                "mint-background-switcher web-source unsplash-key KEY).",
                parent=self,
            )
            return
        params = self._choose_unsplash_search_fields()
        if params is None:
            return
        url = build_unsplash_search_url(**params)
        if url is None:
            messagebox.showerror(
                "Invalid Unsplash search",
                "\n".join(unsplash_search_field_errors(**params)) or "Invalid search fields.",
                parent=self,
            )
            return
        existing = [entry_url for _kind, entry_url in self._web_source_entries()]
        if url in existing:
            self._set_status(f"That Unsplash search is already listed: {url}")
            return
        if len(existing) >= MAX_WEB_SOURCES:
            messagebox.showerror(
                "Too many web sources",
                f"A profile can list at most {MAX_WEB_SOURCES} web sources "
                f"(image URLs, feeds, Wallhaven, Pixabay, Unsplash, Flickr and Immich searches combined).",
                parent=self,
            )
            return
        self._web_sources_display.append((WEB_UNSPLASH_TYPE, url))
        self._refresh_web_sources_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"Added Unsplash search: {url} — choose Save Profile to keep this profile change."
        )

    def _choose_flickr_search_fields(self) -> dict[str, str] | None:
        """Modal dialog to build one Flickr search; None when cancelled.

        Returns the raw field values (search text, sort choice); the caller
        validates them with the shared sources rules.
        """
        selected: dict[str, dict[str, str] | None] = {"value": None}

        dialog = tk.Toplevel(self)
        dialog.title("Add Flickr search")
        dialog.transient(self)
        dialog.resizable(False, False)

        q_var = tk.StringVar()
        # The default keeps the API's own default order (most recently
        # posted); "Relevance" sends an explicit sort, so the default
        # never silently changes what an empty search returns.
        sort_var = tk.StringVar(value="Recently posted")

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="Flickr search (free API key from flickr.com). Every filter is "
            "optional; leave them empty for the default (most recent) pictures. "
            "Flickr results are safe-for-work. The profile's API key is used when "
            "the listing refreshes, and is never stored in the search URL.",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(frame, text="Search text (keyword search; empty = any pictures):").pack(anchor="w")
        q_entry = ttk.Entry(frame, textvariable=q_var, width=42)
        q_entry.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Sort by:").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=sort_var,
            values=list(FLICKR_SORT_LABELS),
            state="readonly",
            width=30,
        ).pack(fill=tk.X, pady=(0, 10))

        def ok() -> None:
            sort = FLICKR_SORT_LABELS.get(sort_var.get().strip(), "")
            selected["value"] = {"q": q_var.get(), "sort": sort}
            dialog.destroy()

        def cancel() -> None:
            selected["value"] = None
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=cancel).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(buttons, text="Add", command=ok).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        q_entry.focus_set()
        dialog.bind("<Return>", lambda _event: ok())
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.wait_window()
        return selected["value"]

    def _add_flickr_search(self) -> None:
        if self._any_worker_busy():
            return
        if not str(self.flickr_api_key_var.get()).strip():
            messagebox.showerror(
                "Flickr API key missing",
                "Store a free Flickr API key first (this page's Flickr key field, or: "
                "mint-background-switcher web-source flickr-key KEY).",
                parent=self,
            )
            return
        params = self._choose_flickr_search_fields()
        if params is None:
            return
        url = build_flickr_search_url(**params)
        if url is None:
            messagebox.showerror(
                "Invalid Flickr search",
                "\n".join(flickr_search_field_errors(**params)) or "Invalid search fields.",
                parent=self,
            )
            return
        existing = [entry_url for _kind, entry_url in self._web_source_entries()]
        if url in existing:
            self._set_status(f"That Flickr search is already listed: {url}")
            return
        if len(existing) >= MAX_WEB_SOURCES:
            messagebox.showerror(
                "Too many web sources",
                f"A profile can list at most {MAX_WEB_SOURCES} web sources "
                f"(image URLs, feeds, Wallhaven, Pixabay, Unsplash, Flickr and Immich searches combined).",
                parent=self,
            )
            return
        self._web_sources_display.append((WEB_FLICKR_TYPE, url))
        self._refresh_web_sources_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"Added Flickr search: {url} — choose Save Profile to keep this profile change."
        )

    def _choose_immich_search_fields(self) -> dict[str, object] | None:
        """Modal dialog to build one Immich search; None when cancelled.

        Returns the raw field values (server address, order choice,
        favorites flag); the caller validates them with the shared sources
        rules.
        """
        selected: dict[str, dict[str, object] | None] = {"value": None}

        dialog = tk.Toplevel(self)
        dialog.title("Add Immich search")
        dialog.transient(self)
        dialog.resizable(False, False)

        server_var = tk.StringVar()
        # "Newest first" is the default: it builds the bare endpoint URL,
        # so the dialog default never silently narrows a bare search.
        order_var = tk.StringVar(value="Newest first")
        favorites_var = tk.BooleanVar(value=False)
        order_values = {label: value for value, label in IMMICH_ORDER_LABELS.items()}

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            frame,
            text="Immich search (your own Immich photo library; API key from "
            "your Immich server's user settings). The server address is "
            "required; the other filters are optional. The profile's API key "
            "is used when the listing refreshes, and is never stored in the "
            "search URL.",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(frame, text="Server address (for example http://localhost:2283):").pack(anchor="w")
        server_entry = ttk.Entry(frame, textvariable=server_var, width=42)
        server_entry.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(frame, text="Order by:").pack(anchor="w")
        ttk.Combobox(
            frame,
            textvariable=order_var,
            values=list(order_values),
            state="readonly",
            width=30,
        ).pack(fill=tk.X, pady=(0, 10))
        ttk.Checkbutton(
            frame,
            text="Favorites only",
            variable=favorites_var,
        ).pack(anchor="w", pady=(0, 8))

        def ok() -> None:
            selected["value"] = {
                "server_url": server_var.get(),
                "order": order_values.get(order_var.get().strip(), "desc"),
                "favorites": bool(favorites_var.get()),
            }
            dialog.destroy()

        def cancel() -> None:
            selected["value"] = None
            dialog.destroy()

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=cancel).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(buttons, text="Add", command=ok).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        server_entry.focus_set()
        dialog.bind("<Return>", lambda _event: ok())
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.wait_window()
        return selected["value"]

    def _add_immich_search(self) -> None:
        if self._any_worker_busy():
            return
        if not str(self.immich_api_key_var.get()).strip():
            messagebox.showerror(
                "Immich API key missing",
                "Store your Immich API key first (create one in your Immich "
                "server's user settings) in this page's Immich key field, or: "
                "mint-background-switcher web-source immich-key KEY.",
                parent=self,
            )
            return
        params = self._choose_immich_search_fields()
        if params is None:
            return
        url = build_immich_search_url(
            str(params["server_url"]), order=str(params["order"]), favorites=bool(params["favorites"])
        )
        if url is None:
            messagebox.showerror(
                "Invalid Immich search",
                "\n".join(
                    immich_search_field_errors(
                        str(params["server_url"]), str(params["order"]), bool(params["favorites"])
                    )
                )
                or "Invalid search fields.",
                parent=self,
            )
            return
        existing = [entry_url for _kind, entry_url in self._web_source_entries()]
        if url in existing:
            self._set_status(f"That Immich search is already listed: {url}")
            return
        if len(existing) >= MAX_WEB_SOURCES:
            messagebox.showerror(
                "Too many web sources",
                f"A profile can list at most {MAX_WEB_SOURCES} web sources "
                f"(image URLs, feeds, Wallhaven, Pixabay, Unsplash, Flickr and Immich searches combined).",
                parent=self,
            )
            return
        self._web_sources_display.append((WEB_IMMICH_TYPE, url))
        self._refresh_web_sources_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"Added Immich search: {url} — choose Save Profile to keep this profile change."
        )

    def _remove_selected_web_source(self) -> None:
        if self._any_worker_busy():
            return
        url = self._selected_tree_location(self.web_sources_tree)
        if url is None:
            self._set_status("Select a web source row first, then choose Remove.")
            return
        matching = [entry for entry in self._web_sources_display if entry[1] == url]
        if not matching:
            self._refresh_web_sources_view()
            return
        self._web_sources_display.remove(matching[0])
        self._refresh_web_sources_view()
        self._refresh_unsaved_indicator()
        self._set_status(
            f"Removed web source: {url} — choose Save Profile to keep this profile change."
        )

    def _reveal_selected_web_source(self) -> None:
        url = self._selected_tree_location(self.web_sources_tree)
        if url is None:
            self._set_status("Select a web source row first, then choose Reveal.")
            return
        try:
            _open_desktop_target(
                Path(url),
                failure_subject="the selected web source URL",
                recovery="Check the default web browser.",
            )
        except Exception as exc:
            messagebox.showerror("Could not reveal web source", str(exc), parent=self)

    def _web_sources_display_matches_saved(self) -> bool:
        if vars(self).get("_web_sources_display") is None:
            return True
        profile = self.config_data.profiles.get(self.profile_var.get())
        saved = [(entry["type"], entry["url"]) for entry in profile.web_sources] if profile is not None else []
        return self._web_source_entries() == saved

    def _refresh_web_sources(self) -> None:
        if self._any_worker_busy() or self._web_refresh_busy:
            return
        if not self._web_sources_display_matches_saved():
            self._set_status(
                "Choose Save Profile first so the listed URLs are kept, then Refresh Now."
            )
            return
        name = self.profile_var.get()
        try:
            profile = load_config(create=False).get_profile(name)
        except Exception as exc:
            messagebox.showerror("Could not refresh web sources", str(exc), parent=self)
            return
        if not profile.web_sources:
            self._set_status(
                "This profile lists no web sources yet. Add direct image URLs, RSS/Atom feeds, "
                "or Wallhaven, Pixabay, Unsplash, Flickr and Immich searches, choose Save Profile, then Refresh Now."
            )
            return
        self._web_refresh_cancel.clear()
        self._web_refresh_busy = True
        self._refresh_worker_controls()

        def run() -> None:
            try:
                statuses = refresh_web_sources_now(name, cancelled=self._web_refresh_cancel.is_set)
            except Exception as exc:
                self._operation_results.put(("web-refresh-done", None, exc))
            else:
                self._operation_results.put(("web-refresh-done", statuses, None))

        worker = threading.Thread(target=run, name="mbs-web-source-refresh", daemon=False)
        self._web_refresh_worker = worker
        try:
            worker.start()
        except Exception:
            self._web_refresh_worker = None
            self._web_refresh_busy = False
            self._refresh_worker_controls()
            raise

    def _optional_attr(self, name: str, default=None):
        try:
            return object.__getattribute__(self, name)
        except AttributeError:
            return default

    def _current_monitor_folders(self) -> dict[str, list[str]]:
        data = self._optional_attr("monitor_folders_data")
        if isinstance(data, dict):
            return {str(monitor): [str(path) for path in paths] for monitor, paths in data.items()}
        return {}

    def _write_monitor_folders(self, folders: dict[str, list[str]]) -> None:
        self.monitor_folders_data = {str(monitor): list(paths) for monitor, paths in folders.items() if paths}
        self._refresh_monitor_assignments_view()
        self._refresh_unsaved_indicator()

    def _insert_monitor_folder(self, monitor: str, folder: str) -> None:
        monitor = monitor.strip()
        folder = folder.strip()
        if not monitor or not folder:
            return
        folders = self._current_monitor_folders()
        monitor_folders = folders.setdefault(monitor, [])
        if folder not in monitor_folders:
            monitor_folders.append(folder)
        self._write_monitor_folders(folders)

    def _remove_monitor_folder(self, monitor: str, folder: str) -> None:
        monitor = monitor.strip()
        folder = folder.strip()
        if not monitor or not folder:
            return
        folders = self._current_monitor_folders()
        remaining = [path for path in folders.get(monitor, []) if path != folder]
        if remaining:
            folders[monitor] = remaining
        else:
            folders.pop(monitor, None)
        self._write_monitor_folders(folders)

    def _choose_monitor_folder_to_remove(self) -> tuple[str, str] | None:
        folders = self._current_monitor_folders()
        monitors = [monitor for monitor, paths in sorted(folders.items()) if paths]
        if not monitors:
            self._set_status("There are no per-monitor folder assignments to remove.")
            return None

        selected: dict[str, tuple[str, str] | None] = {"value": None}
        dialog = tk.Toplevel(self)
        dialog.title("Remove per-monitor folder")
        dialog.transient(self)
        dialog.grab_set()
        dialog.resizable(False, False)

        monitor_var = tk.StringVar(value=monitors[0])
        folder_var = tk.StringVar(value=folders[monitors[0]][0])

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Remove which per-monitor folder?").pack(anchor="w", pady=(0, 8))
        ttk.Label(frame, text="Screen:").pack(anchor="w")
        monitor_combo = ttk.Combobox(frame, textvariable=monitor_var, values=monitors, state="readonly", width=32)
        monitor_combo.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(frame, text="Folder:").pack(anchor="w")
        folder_combo = ttk.Combobox(frame, textvariable=folder_var, values=folders[monitors[0]], state="readonly", width=60)
        folder_combo.pack(fill=tk.X, pady=(0, 8))

        def refresh_folders(_event=None) -> None:
            paths = folders.get(monitor_var.get(), [])
            folder_combo.configure(values=paths)
            folder_var.set(paths[0] if paths else "")

        def ok() -> None:
            selected["value"] = (monitor_var.get().strip(), folder_var.get().strip())
            dialog.destroy()

        def cancel() -> None:
            selected["value"] = None
            dialog.destroy()

        monitor_combo.bind("<<ComboboxSelected>>", refresh_folders)
        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(buttons, text="Cancel", command=cancel).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(buttons, text="Remove", command=ok).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.wait_window()
        return selected["value"]

    def _remove_monitor_folder_from_dialog(self) -> None:
        choice = self._choose_monitor_folder_to_remove()
        if not choice:
            return
        monitor, folder = choice
        self._remove_monitor_folder(monitor, folder)

    def _reveal_selected_monitor_folder(self) -> None:
        location = self._selected_tree_location(self.monitor_assignments_tree)
        if location is None:
            self._set_status("Select a per-monitor assignment row first, then choose Reveal.")
            return
        path = Path(location)
        try:
            if not path.is_dir():
                messagebox.showerror(
                    "Source not found",
                    f"This per-monitor folder no longer exists:\n{location}\n\nRemove the assignment if you no longer want it.",
                    parent=self,
                )
                return
            _open_desktop_target(
                path,
                failure_subject="the selected per-monitor folder",
                recovery="Check the desktop file manager.",
            )
        except Exception as exc:
            messagebox.showerror("Could not reveal folder", str(exc), parent=self)

    def _shuffle_monitor_assignments_pending(self) -> None:
        if self.mode_var.get() != "per-monitor":
            messagebox.showerror(
                "Per-monitor layout required",
                "Switch the layout to Per-monitor first: shuffling reassigns the per-monitor folders.",
                parent=self,
            )
            return
        folders = self._current_monitor_folders()
        assigned = {monitor: list(paths) for monitor, paths in folders.items() if paths}
        if len(assigned) < 2:
            messagebox.showerror(
                "Nothing to shuffle",
                "Assign folders to at least two monitors first, then shuffle the assignments.",
                parent=self,
            )
            return
        shuffled, changed = compute_shuffled_assignments(assigned, random.SystemRandom())
        if not changed:
            self._set_status(
                "This shuffle matches the current assignments, so nothing was changed."
            )
            return
        self._write_monitor_folders(shuffled)
        self._refresh_unsaved_indicator()
        self._set_status(
            "The per-monitor folders were shuffled. Choose Save Profile to keep the change "
            "(or Save & Apply Now to also apply a new wallpaper right away)."
        )

    def _available_monitor_names(self) -> list[str]:
        names = list(dict.fromkeys(self._optional_attr("monitor_names", []) or []))
        for monitor in self._current_monitor_folders():
            if monitor not in names:
                names.append(monitor)
        return names

    def _choose_monitor_for_folder(self, folder: str) -> str:
        monitors = self._available_monitor_names()
        if not monitors:
            messagebox.showerror("No monitors detected", "No screens are available to assign this folder to.")
            return ""

        selected = {"monitor": ""}
        dialog = tk.Toplevel(self)
        dialog.title("Choose screen")
        dialog.transient(self)
        dialog.grab_set()
        dialog.resizable(False, False)

        default = self.monitor_folder_var.get().strip()
        if default not in monitors:
            default = monitors[0]
        choice = tk.StringVar(value=default)

        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=f"Use this folder on which screen?\n{folder}", justify=tk.LEFT).pack(anchor="w", pady=(0, 8))
        for monitor in monitors:
            ttk.Radiobutton(frame, text=monitor, variable=choice, value=monitor).pack(anchor="w")

        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X, pady=(10, 0))

        def ok() -> None:
            selected["monitor"] = choice.get().strip()
            dialog.destroy()

        def cancel() -> None:
            selected["monitor"] = ""
            dialog.destroy()

        ttk.Button(buttons, text="Cancel", command=cancel).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(buttons, text="Add", command=ok).pack(side=tk.RIGHT)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.wait_window()
        return selected["monitor"]

    def _add_monitor_folder_from_root(self) -> None:
        folder = self._ask_folder(initialdir="/", title="Choose a wallpaper folder for one screen")
        if not folder:
            return
        monitor = self._choose_monitor_for_folder(folder)
        if not monitor:
            return
        try:
            self._insert_monitor_folder(monitor, folder)
            self.monitor_folder_var.set(monitor)
        except Exception as exc:
            messagebox.showerror("Could not add folder", str(exc))

    def _zone_display_label(self, monitor: str, left: int, top: int, width: int, height: int) -> str:
        screen = "All screens" if not monitor else monitor
        return f"{screen} — x={left}, y={top}, w={width}, h={height}"

    def _refresh_no_draw_zones_list(self) -> None:
        self.no_draw_zones_list.delete(0, tk.END)
        for zone in self._no_draw_zones_display:
            self.no_draw_zones_list.insert(tk.END, self._zone_display_label(*zone))

    def _add_no_draw_zone(self) -> None:
        monitor = self.no_draw_monitor_combo.get()
        monitor = "" if monitor == "All screens" else monitor
        values: dict[str, int] = {}
        for name, entry in (
            ("X", self.no_draw_x_entry),
            ("Y", self.no_draw_y_entry),
            ("W", self.no_draw_w_entry),
            ("H", self.no_draw_h_entry),
        ):
            text = entry.get().strip()
            try:
                values[name] = int(text)
            except ValueError:
                self.no_draw_zones_status_var.set(f"{name} must be a whole number of pixels.")
                return
        left, top, width, height = values["X"], values["Y"], values["W"], values["H"]
        if not 0 <= left <= MAX_ZONE_COORD or not 0 <= top <= MAX_ZONE_COORD:
            self.no_draw_zones_status_var.set(f"X and Y must be between 0 and {MAX_ZONE_COORD:,} pixels.")
            return
        if not 1 <= width <= MAX_ZONE_COORD or not 1 <= height <= MAX_ZONE_COORD:
            self.no_draw_zones_status_var.set(f"Width and height must be between 1 and {MAX_ZONE_COORD:,} pixels.")
            return
        zone = (monitor, left, top, width, height)
        if zone in self._no_draw_zones_display:
            self.no_draw_zones_status_var.set("That zone is already in the list.")
            return
        if len(self._no_draw_zones_display) >= MAX_NO_DRAW_ZONES:
            self.no_draw_zones_status_var.set(f"At most {MAX_NO_DRAW_ZONES} zones can be saved per profile.")
            return
        self._no_draw_zones_display.append(zone)
        self._refresh_no_draw_zones_list()
        for entry in (self.no_draw_x_entry, self.no_draw_y_entry, self.no_draw_w_entry, self.no_draw_h_entry):
            entry.delete(0, tk.END)
        self.no_draw_zones_status_var.set(f"Added zone: {self._zone_display_label(*zone)}. Save the profile to keep it.")
        self._refresh_unsaved_indicator()

    def _remove_selected_no_draw_zone(self) -> None:
        selection = self.no_draw_zones_list.curselection()
        if not selection:
            self.no_draw_zones_status_var.set("Select a zone in the list first.")
            return
        removed = self._no_draw_zones_display.pop(selection[0])
        self._refresh_no_draw_zones_list()
        self.no_draw_zones_status_var.set(f"Removed zone: {self._zone_display_label(*removed)}. Save the profile to keep it.")
        self._refresh_unsaved_indicator()

    def _any_worker_busy(self) -> bool:
        return bool(
            self._optional_attr("_update_busy", False)
            or self._optional_attr("_apply_busy", False)
            or self._optional_attr("_migration_busy", False)
            or self._optional_attr("_collection_busy", False)
            or self._optional_attr("_web_refresh_busy", False)
            or self._optional_attr("_restore_background_busy", False)
        )

    def _refresh_worker_controls(self) -> None:
        busy = self._any_worker_busy()
        self.close_button.state(["disabled"] if busy else ["!disabled"])
        self.apply_button.configure(text="Applying..." if self._apply_busy else "Save & Apply Now")
        self.apply_button.state(["disabled"] if busy else ["!disabled"])
        for button in (
            self.profile_new_button,
            self.profile_rename_button,
            self.profile_delete_button,
            self.profile_save_button,
            self.shared_add_folder_button,
            self.shared_add_picture_button,
            self.shared_browse_drives_button,
            self.shared_remove_button,
            self.shared_reveal_button,
            self.working_browse_button,
            self.working_create_button,
            self.working_use_button,
            self.collections_browse_button,
            self.collections_download_button,
            self.black_button,
            self.restore_background_button,
            self.export_button,
            self.export_settings_button,
            self.import_settings_button,
            self.reset_defaults_button,
            self.current_pictures_button,
            self.register_hotkeys_button,
            self.web_add_url_button,
            self.web_remove_button,
            self.web_refresh_button,
            self.web_reveal_button,
        ):
            button.state(["disabled"] if busy else ["!disabled"])
        for control in (
            self.profile_combo,
            self.collections_combo,
            self.collections_count_spinbox,
            self.collections_root_entry,
            self.collections_add_source_checkbutton,
        ):
            control.state(["disabled"] if busy else ["!disabled"])
        for button in self.collection_source_buttons:
            button.state(["disabled"] if busy else ["!disabled"])
        self.working_cancel_button.state(["!disabled"] if self._migration_busy else ["disabled"])
        self.collections_cancel_button.state(["!disabled"] if self._collection_busy else ["disabled"])
        if busy:
            self.update_button.state(["disabled"])
            self.rollback_button.state(["disabled"])
        else:
            self.update_button.state(["!disabled"])
            self._refresh_rollback_button()
        # The Revert button is governed by the dirty state; recompute it here
        # so worker-busy changes keep it disabled while an operation runs.
        self._refresh_unsaved_indicator()

    def _apply_web_proxy(self) -> None:
        """Validate and save the web proxy setting (application scope)."""

        raw = self.web_proxy_var.get()
        normalized = normalize_web_proxy(raw)
        if normalized is None:
            self.web_proxy_status_var.set(
                "Invalid proxy address. Use host:port or http://host:port (port 1-65535)."
            )
            self._set_status("The proxy address is invalid; nothing was saved.")
            return
        try:
            saved = set_web_proxy(raw)
        except Exception as exc:
            self.web_proxy_status_var.set("Could not save the proxy setting.")
            messagebox.showerror("Could not save the web proxy", str(exc), parent=self)
            return
        self.web_proxy_var.set(saved)
        # Keep the in-memory config in step so a later profile save writes the
        # new proxy back unchanged, without reloading the rest of config_data.
        self.config_data.web_proxy = saved
        self.web_proxy_status_var.set(_web_proxy_status_text(saved))
        if saved:
            self._set_status(f"Web proxy saved: {saved}. Web downloads now route through it.")
        else:
            self._set_status("Web proxy cleared; web downloads use a direct connection.")

    def _browse_working_directory(self) -> None:
        current = Path(self.working_directory_var.get().strip() or "/").expanduser()
        initial = current if current.is_dir() else current.parent
        selected = self._ask_folder(initialdir=str(initial), title="Choose an empty MBS working folder")
        if selected:
            self.working_directory_var.set(str(Path(selected).expanduser().absolute()))
            self.working_status_var.set("Selected but not active. Click Use Folder to validate and copy managed files.")

    def _create_working_directory(self) -> None:
        parent = self._ask_folder(initialdir="/", title="Choose where to create an MBS working folder")
        if not parent:
            return
        name = simpledialog.askstring(
            "Create working folder",
            "New folder name:",
            initialvalue="MBS Working Files",
            parent=self,
        )
        if name is None:
            return
        try:
            created = create_working_directory(parent, name, self.config_data)
        except Exception as exc:
            messagebox.showerror("Could not create working folder", str(exc), parent=self)
            return
        self.working_directory_var.set(str(created))
        self.working_status_var.set("Folder created and validated. Click Use Folder to activate it.")

    def _use_working_directory(self) -> None:
        if self._any_worker_busy():
            return
        selected = self.working_directory_var.get().strip()
        if not selected:
            messagebox.showerror("Working folder required", "Choose or create a working folder first.", parent=self)
            return
        current = configured_working_directory(self.config_data)
        candidate = Path(selected).expanduser().absolute()
        if candidate.resolve(strict=False) == current.resolve(strict=False):
            self.working_directory_var.set(str(current))
            self.working_status_var.set(_active_working_directory_status(current))
            return
        create_candidate = not candidate.exists()
        if create_candidate and not candidate.parent.is_dir():
            messagebox.showerror(
                "Working folder parent missing",
                f"Create or choose the parent folder first:\n{candidate.parent}",
                parent=self,
            )
            return
        creation_note = "\n\nThis folder does not exist and will be created." if create_candidate else ""
        if not messagebox.askyesno(
            "Change working folder?",
            (
                f"Copy generated wallpapers and the library index from:\n{current}\n\nto:\n{candidate}\n\n"
                "The old files will be retained for recovery. Source wallpaper folders are never moved."
                f"{creation_note}"
            ),
            parent=self,
        ):
            return
        if not self._save_current(show_success=False):
            return
        if create_candidate:
            try:
                candidate = create_working_directory(candidate.parent, candidate.name, self.config_data)
            except Exception as exc:
                messagebox.showerror("Could not create working folder", str(exc), parent=self)
                return
            self.working_directory_var.set(str(candidate))

        self._migration_cancel.clear()
        self._migration_busy = True
        self.working_status_var.set("Preparing working-folder migration...")
        self._refresh_worker_controls()

        def progress(completed: int, total: int, name: str) -> None:
            self._operation_results.put(("migration-progress", (completed, total, name), None))

        def run() -> None:
            try:
                result = migrate_working_directory(
                    self.config_data,
                    candidate,
                    cancelled=self._migration_cancel.is_set,
                    progress=progress,
                )
            except Exception as exc:
                self._operation_results.put(("migration-done", None, exc))
            else:
                self._operation_results.put(("migration-done", result, None))

        worker = threading.Thread(target=run, name="mbs-working-folder-migration", daemon=False)
        self._migration_worker = worker
        try:
            worker.start()
        except Exception:
            self._migration_worker = None
            self._migration_busy = False
            self._refresh_worker_controls()
            raise

    def _cancel_working_migration(self) -> None:
        if self._optional_attr("_migration_busy", False):
            self._migration_cancel.set()
            self.working_status_var.set("Cancellation requested; waiting for the current verified copy step...")

    def _default_export_filename(self) -> str:
        return f"mbs-settings-{datetime.now():%Y%m%d-%H%M%S}.json"

    @staticmethod
    def _profile_count_text(count: int) -> str:
        return f"{count} profile" if count == 1 else f"{count} profiles"

    def _export_settings(self) -> None:
        if self._any_worker_busy():
            self.backup_status_var.set("Wait for the background work to finish, then export.")
            return
        destination = filedialog.asksaveasfilename(
            parent=self,
            title="Export settings",
            defaultextension=".json",
            initialfile=self._default_export_filename(),
            filetypes=[
                ("Mint Background Switcher settings (*.json)", "*.json"),
                ("All files", "*.*"),
            ],
        )
        if not destination:
            return
        try:
            path = config_io.export_config(self.config_data, Path(destination))
        except Exception as exc:
            self.backup_status_var.set("Export failed.")
            messagebox.showerror("Export failed", str(exc), parent=self)
            return
        count_text = self._profile_count_text(len(self.config_data.profiles))
        self.backup_status_var.set(f"Exported {count_text} to {path}")
        self._set_status(
            f"Exported {count_text} to {path}. "
            "The export contains the saved settings; unsaved editor changes are not included."
        )

    def _import_settings(self) -> None:
        if self._any_worker_busy():
            self.backup_status_var.set("Wait for the background work to finish, then import.")
            return
        source = filedialog.askopenfilename(
            parent=self,
            title="Import settings",
            filetypes=[
                ("Mint Background Switcher settings (*.json)", "*.json"),
                ("All files", "*.*"),
            ],
        )
        if not source:
            return
        try:
            candidate = config_io.load_export(Path(source))
        except Exception as exc:
            self.backup_status_var.set("Import failed: the selected file is not a valid settings export.")
            messagebox.showerror(
                "Import failed",
                f"The selected file is not a valid settings export:\n{exc}",
                parent=self,
            )
            return
        count_text = self._profile_count_text(len(candidate.profiles))
        if not messagebox.askokcancel(
            "Import settings",
            (
                f"Replace ALL profiles and settings with the contents of\n{source}?\n\n"
                f"Importing makes {count_text} from that file the only settings in this "
                "installation. Export a backup first if you want to restore the current "
                "settings later."
            ),
            parent=self,
        ):
            return
        try:
            imported = config_io.import_settings(Path(source), config_file())
        except Exception as exc:
            self.backup_status_var.set("Import failed.")
            messagebox.showerror("Import failed", str(exc), parent=self)
            return
        count_text = self._profile_count_text(len(imported.profiles))
        self.config_data = imported
        self.profile_var.set(imported.active_profile)
        self._refresh_profiles()
        self._load_profile(imported.active_profile)
        working_directory = configured_working_directory(imported)
        self.working_directory_var.set(str(working_directory))
        self.working_status_var.set(_active_working_directory_status(working_directory))
        self.web_proxy_var.set(str(imported.web_proxy or ""))
        self.web_proxy_status_var.set(_web_proxy_status_text(self.web_proxy_var.get()))
        self.backup_status_var.set(f"Imported {count_text} from {source}")
        self._set_status(
            f"Imported {count_text} from {source}. "
            "The imported settings are active; the background loop uses them from its next rotation."
        )

    def _reset_to_defaults(self) -> None:
        if self._any_worker_busy():
            self.backup_status_var.set("Wait for the background work to finish, then reset.")
            return
        count_text = self._profile_count_text(len(self.config_data.profiles))
        if not messagebox.askokcancel(
            "Reset settings to defaults",
            (
                f"Replace ALL {count_text} with a single factory default profile?\n\n"
                "This removes every custom profile and restores the built-in default "
                "values for every option. The working-folder and web-proxy settings "
                "are kept. Export a backup first if you want to restore the current "
                "settings later.\n\n"
                "The background loop picks up the reset settings on its next rotation."
            ),
            parent=self,
        ):
            return
        try:
            reset, _previous = config_io.reset_to_defaults(config_file())
        except Exception as exc:
            self.backup_status_var.set("Reset failed.")
            messagebox.showerror("Reset failed", str(exc), parent=self)
            return
        self.config_data = reset
        self.profile_var.set(reset.active_profile)
        self._refresh_profiles()
        self._load_profile(reset.active_profile)
        working_directory = configured_working_directory(reset)
        self.working_directory_var.set(str(working_directory))
        self.working_status_var.set(_active_working_directory_status(working_directory))
        self.web_proxy_var.set(str(reset.web_proxy or ""))
        self.web_proxy_status_var.set(_web_proxy_status_text(self.web_proxy_var.get()))
        self.backup_status_var.set("Settings reset to the factory defaults.")
        self._set_status(
            "Settings reset to the factory defaults. "
            "The working-folder and web-proxy settings were kept; the background loop "
            "uses the reset settings from its next rotation."
        )

    def _set_apply_busy(self, busy: bool) -> None:
        self._apply_busy = busy
        self._refresh_worker_controls()

    def _poll_operation_results(self) -> None:
        try:
            while True:
                kind, result, error = self._operation_results.get_nowait()
                if kind == "availability-row":
                    tree, seq, location, result, type_column = result
                    self._apply_row_availability(seq, tree, location, result, type_column)
                    continue
                if kind == "migration-progress":
                    completed, total, name = result
                    self.working_status_var.set(f"Copying {completed}/{total}: {name}")
                    continue
                if kind == "migration-done":
                    if self._migration_worker is not None:
                        self._migration_worker.join()
                    self._migration_worker = None
                    self._migration_busy = False
                    self._refresh_worker_controls()
                    if error is not None:
                        if isinstance(error, WorkingDirectoryMigrationCancelled):
                            self.working_status_var.set("Working-folder migration cancelled; the previous folder remains active.")
                        else:
                            self.working_status_var.set("Working-folder migration failed; the previous folder remains active.")
                            messagebox.showerror("Working folder change failed", str(error), parent=self)
                    else:
                        self.config_data = load_config()
                        self.working_directory_var.set(str(result.destination))
                        self.working_status_var.set(_active_working_directory_status(result.destination))
                        self._set_status(
                            f"MBS now uses {result.destination}. "
                            f"Previous generated files were retained at {result.source}."
                        )
                    continue
                if kind == "collection-progress":
                    completed, total, name = result
                    if completed:
                        self.collections_status_var.set(f"Downloading {completed}/{total}: {name}")
                    else:
                        self.collections_status_var.set(str(name))
                    continue
                if kind == "collection-done":
                    if self._collection_worker is not None:
                        self._collection_worker.join()
                    self._collection_worker = None
                    self._collection_busy = False
                    self._refresh_worker_controls()
                    if error is not None:
                        if isinstance(error, public_collections.CollectionDownloadCancelled):
                            self.collections_status_var.set("Collection download cancelled; no new partial files were kept.")
                        else:
                            self.collections_status_var.set("Collection download failed.")
                            messagebox.showerror("Collection download failed", str(error), parent=self)
                        continue

                    source_note = "The profile source list was not changed."
                    if self.collections_add_source_var.get():
                        self._append_shared_source(str(result.destination))
                        if self._save_current(show_success=False):
                            source_note = "The collection folder was added to the selected profile and saved."
                        else:
                            source_note = "The images were downloaded, but the profile source change could not be saved."
                    self.collections_status_var.set(
                        f"Ready: {result.downloaded} new, {result.existing} already present, {result.failed} unavailable."
                    )
                    unavailable = (
                        f"\n{result.failed} could not be downloaded from eligible provider results."
                        if result.failed
                        else ""
                    )
                    messagebox.showinfo(
                        "Collection downloaded",
                        (
                            f"{result.collection.name}: {result.downloaded} new, "
                            f"{result.existing} already present.{unavailable}\n\n"
                            f"Folder:\n{result.destination}\n\n"
                            f"Provenance manifest:\n{result.manifest_path}\n\n{source_note}"
                        ),
                        parent=self,
                    )
                    continue
                if kind == "web-refresh-done":
                    if self._web_refresh_worker is not None:
                        self._web_refresh_worker.join()
                    self._web_refresh_worker = None
                    self._web_refresh_busy = False
                    self._refresh_worker_controls()
                    if error is not None:
                        messagebox.showerror("Web source refresh failed", str(error), parent=self)
                        continue
                    statuses = result
                    refreshed = sum(1 for s in statuses if s.status == "refreshed")
                    cached = sum(1 for s in statuses if s.status == "cached")
                    stale = sum(1 for s in statuses if s.status == "stale-kept")
                    failed = [s for s in statuses if s.status == "failed"]
                    empty = [s for s in statuses if s.status == "empty"]
                    if failed:
                        first = failed[0]
                        messagebox.showwarning(
                            "Web source refresh finished with failures",
                            (
                                f"Refreshed {refreshed}, kept {cached} fresh"
                                + (f", {stale} kept its cached copy" if stale else "")
                                + (f", {len(empty)} listed no images" if empty else "")
                                + f", {len(failed)} failed.\n\nFirst failure:\n{first.url}\n{first.detail[:200]}"
                            ),
                            parent=self,
                        )
                    else:
                        messagebox.showinfo(
                            "Web sources refreshed",
                            (
                                f"Refreshed {refreshed}, kept {cached} fresh"
                                + (f", {stale} kept its cached copy (URL offline)" if stale else "")
                                + (f", {len(empty)} listed no images" if empty else "")
                                + "."
                            ),
                            parent=self,
                        )
                    # Re-render availability (N cached) from the updated cache.
                    self._refresh_web_sources_view()
                    continue
                if kind == "apply-progress":
                    count, _path = result
                    self.apply_button.configure(text=f"Scanning... {count}")
                    continue
                if kind == "hotkeys-done":
                    if self._apply_worker is not None:
                        self._apply_worker.join()
                    self._apply_worker = None
                    self._set_apply_busy(False)
                    if error is not None:
                        messagebox.showerror("Register hotkeys failed", str(error), parent=self)
                    else:
                        lines = "\n".join(f"{label}: {binding}" for label, binding in result)
                        messagebox.showinfo(
                            "Hotkeys registered",
                            f"Cinnamon custom hotkeys for profile {self.profile_var.get()!r}:\n{lines}\n\n"
                            "They take effect immediately; re-register after future updates "
                            "from Settings or with the command-line register-hotkey action.",
                            parent=self,
                        )
                    continue
                if kind == "apply-rejected":
                    if self._apply_worker is not None:
                        self._apply_worker.join()
                    self._apply_worker = None
                    self._set_apply_busy(False)
                    previous_config, reason = result
                    # Roll the activation back so the previous profile keeps
                    # operating; the user's profile list and fields follow.
                    # Re-saving matters: the daemon and the next Settings
                    # session read the config from disk.
                    self.config_data = Config.from_dict(previous_config)
                    save_config(self.config_data)
                    self._refresh_profiles()
                    self.profile_var.set(self.config_data.active_profile)
                    self._load_profile(self.config_data.active_profile)
                    messagebox.showwarning(
                        "Profile switch rejected",
                        (
                            f"{reason}.\n\n"
                            f"The previous profile {self.config_data.active_profile!r} "
                            "remains active."
                        ),
                        parent=self,
                    )
                    continue
                if kind == "diagnostics-done":
                    if self._diagnostics_worker is not None:
                        self._diagnostics_worker.join()
                    self._diagnostics_worker = None
                    self._diagnostics_busy = False
                    self.diagnostics_button.state(["!disabled"])
                    if error is not None:
                        self.status_var.set("Diagnostics failed; see the error dialog.")
                        messagebox.showerror(
                            f"Diagnostics — {APP_NAME}",
                            f"Collecting the diagnostics report failed:\n\n{error}",
                            parent=self,
                        )
                    else:
                        self._show_diagnostics_report(result)
                    continue
                if kind == "restore-background-done":
                    if self._restore_background_worker is not None:
                        self._restore_background_worker.join()
                    self._restore_background_worker = None
                    self._restore_background_busy = False
                    self._refresh_worker_controls()
                    if error is not None:
                        if isinstance(error, SwitchCancelled):
                            self._set_status("Restore cancelled.")
                        elif isinstance(
                            error,
                            (
                                NoRestorableBackgroundError,
                                RestorableBackgroundMissingError,
                                RestorableBackgroundMismatchError,
                            ),
                        ):
                            self._set_status(str(error))
                            messagebox.showwarning("Restore Background", str(error), parent=self)
                        else:
                            self._set_status("Restore failed; see the error dialog.")
                            messagebox.showerror("Restore Background failed", str(error), parent=self)
                    else:
                        note = getattr(result, "restore_note", "") or "Background restored."
                        self._set_status(note)
                        messagebox.showinfo("Background restored", note, parent=self)
                    continue
                if kind in {"apply-done", "black-done"}:
                    if self._apply_worker is not None:
                        self._apply_worker.join()
                    self._apply_worker = None
                    self._set_apply_busy(False)
                    if error is not None:
                        if kind == "black-done" and isinstance(error, SwitchCancelled):
                            continue
                        title = "Black screen failed" if kind == "black-done" else "Apply failed"
                        messagebox.showerror(title, str(error), parent=self)
                    else:
                        if kind == "apply-done" and getattr(result, "action", None) == "black-fallback":
                            title = "Safe black fallback"
                            detail = (
                                "No usable source images were available, so a black wallpaper was applied. "
                                "Check the selected profile folders and try again."
                            )
                        else:
                            title = "Black screen" if kind == "black-done" else "Applied"
                            detail = (
                                f"Generated {result.wallpaper}; rotation is paused."
                                if kind == "black-done"
                                else f"Generated {result.wallpaper}"
                            )
                        lockscreen_note = getattr(result, "lockscreen_note", "") or ""
                        if lockscreen_note:
                            detail = f"{detail}\n\n{lockscreen_note}"
                        overlay_note = getattr(result, "overlay_note", "") or ""
                        if overlay_note:
                            detail = f"{detail}\n\n{overlay_note}"
                        post_switch_note = getattr(result, "post_switch_note", "") or ""
                        if post_switch_note:
                            detail = f"{detail}\n\n{post_switch_note}"
                        source_note = getattr(result, "source_note", "") or ""
                        if source_note:
                            detail = f"{detail}\n\n{source_note}"
                        messagebox.showinfo(title, detail, parent=self)
        except queue.Empty:
            pass
        try:
            self.after(100, self._poll_operation_results)
        except tk.TclError:
            pass

    def _export_current_wallpaper(self) -> None:
        if self._any_worker_busy():
            return
        selected = filedialog.asksaveasfilename(
            parent=self,
            title="Save current wallpaper",
            defaultextension=".png",
            initialfile="current-background.png",
            filetypes=(("PNG image", "*.png"), ("All files", "*.*")),
            confirmoverwrite=False,
        )
        if not selected:
            return

        destination = Path(selected).expanduser()
        try:
            try:
                saved = save_current_wallpaper(destination)
            except FileExistsError:
                if not destination.exists() and not destination.is_symlink():
                    raise
                if not messagebox.askyesno(
                    "Replace existing file?",
                    f"A file already exists at:\n{destination}\n\nReplace it?",
                    parent=self,
                ):
                    return
                saved = save_current_wallpaper(destination, overwrite=True)
            self._set_status(f"Saved the current wallpaper to {saved}.")
        except Exception as exc:
            messagebox.showerror("Save current wallpaper failed", str(exc), parent=self)

    def _open_cached_pictures(self) -> None:
        if self._any_worker_busy():
            return
        existing_window = self._optional_attr("_cached_pictures_window", None)
        try:
            if existing_window is not None and existing_window.winfo_exists():
                existing_window.deiconify()
                existing_window.lift()
                existing_window.focus_force()
                return
        except tk.TclError:
            self._cached_pictures_window = None
        # Lazy import: the headless CLI paths never need tkinter for this page.
        from .cached_pictures import CachedPicturesWindow

        working_directory = Path(self.working_directory_var.get().strip() or ".")
        cache_dir = web_source_cache_dir(working_directory)

        def loader() -> list[CachedPicture]:
            config = load_config(create=False)
            entries = all_web_source_entries(config)
            return list_cached_pictures(cache_dir, entries)

        window = CachedPicturesWindow(self, loader, cache_dir)
        self._cached_pictures_window = window

    def _view_current_pictures(self) -> None:
        if self._any_worker_busy():
            return

        existing_window = self._optional_attr("_current_pictures_window", None)
        try:
            if existing_window is not None and existing_window.winfo_exists():
                refresh = self._optional_attr("_refresh_current_pictures", None)
                if callable(refresh):
                    refresh()
                existing_window.deiconify()
                existing_window.lift()
                existing_window.focus_force()
                return
        except tk.TclError:
            self._current_pictures_window = None

        images = current_source_images()
        if not images:
            self._set_status(
                "No source pictures are recorded for the current wallpaper. Choose Save & Apply Now first."
            )
            return

        window = tk.Toplevel(self)
        self._current_pictures_window = window
        window.title("Current Pictures")
        window.transient(self)
        window.geometry("760x360")
        window.minsize(520, 260)

        content = ttk.Frame(window, padding=12)
        content.pack(fill=tk.BOTH, expand=True)
        count_var = tk.StringVar(
            value=(
                f"{len(images)} unique source picture{'s' if len(images) != 1 else ''} "
                "were used in the current wallpaper."
            )
        )
        ttk.Label(content, textvariable=count_var).pack(anchor="w", pady=(0, 8))

        list_frame = ttk.Frame(content)
        list_frame.pack(fill=tk.BOTH, expand=True)
        picture_list = tk.Listbox(list_frame, selectmode=tk.EXTENDED, exportselection=False)
        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=picture_list.yview)
        picture_list.configure(yscrollcommand=scrollbar.set)
        picture_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        excluded_now = excluded_path_set(self.profile_var.get())

        def display_label(image: Path) -> str:
            if str(image) in excluded_now:
                return f"{image} [excluded]"
            try:
                resolved = str(image.resolve())
            except OSError:
                resolved = ""
            return f"{image} [excluded]" if resolved in excluded_now else str(image)

        for image in images:
            picture_list.insert(tk.END, display_label(image))
        picture_list.selection_set(0)
        picture_list.activate(0)

        status_var = tk.StringVar(
            value="Select a source picture, then open it, open its folder, or add it to Never Show Again."
        )
        ttk.Label(content, textvariable=status_var, anchor="w").pack(fill=tk.X, pady=(8, 4))
        buttons = ttk.Frame(content)
        buttons.pack(fill=tk.X)
        opening = [False]

        open_button = ttk.Button(buttons, text="Open Picture")
        open_button.pack(side=tk.LEFT)
        open_folder_button = ttk.Button(buttons, text="Open Containing Folder")
        open_folder_button.pack(side=tk.LEFT, padx=(6, 0))
        never_button = ttk.Button(buttons, text="Never Show Again")
        never_button.pack(side=tk.LEFT, padx=(6, 0))

        def set_open_controls_enabled(enabled: bool) -> None:
            state = ["!disabled"] if enabled else ["disabled"]
            open_button.state(state)
            open_folder_button.state(state)

        def refresh_sources() -> bool:
            nonlocal excluded_now
            latest = current_source_images()
            if latest == images:
                return False
            images[:] = latest
            excluded_now = excluded_path_set(self.profile_var.get())
            picture_list.delete(0, tk.END)
            for image in images:
                picture_list.insert(tk.END, display_label(image))
            count_var.set(
                f"{len(images)} unique source picture{'s' if len(images) != 1 else ''} "
                "were used in the current wallpaper."
            )
            if images:
                picture_list.selection_set(0)
                picture_list.activate(0)
                if not opening[0]:
                    set_open_controls_enabled(True)
                status_var.set("The wallpaper changed; the source list was refreshed. Select a picture to open.")
            else:
                set_open_controls_enabled(False)
                status_var.set("The current wallpaper has no recorded source pictures.")
            return True

        def open_selected(*, containing_folder: bool = False) -> None:
            if opening[0]:
                return
            if refresh_sources():
                return
            selected = picture_list.curselection()
            if not selected:
                messagebox.showinfo("Select a picture", "Select a source picture to open.", parent=window)
                return
            selected_picture = images[int(selected[0])]
            result_queue: queue.Queue[tuple[Path | None, Exception | None]] = queue.Queue()
            opening[0] = True
            set_open_controls_enabled(False)
            status_var.set(
                "Opening the selected picture's containing folder..."
                if containing_folder
                else "Opening the selected picture..."
            )

            def launch() -> None:
                try:
                    opener = _open_containing_folder if containing_folder else _open_picture
                    opened = opener(selected_picture)
                except Exception as exc:
                    result_queue.put((None, exc))
                else:
                    result_queue.put((opened, None))

            def poll_result() -> None:
                try:
                    opened, error = result_queue.get_nowait()
                except queue.Empty:
                    try:
                        window.after(50, poll_result)
                    except tk.TclError:
                        pass
                    return
                opening[0] = False
                try:
                    if images:
                        set_open_controls_enabled(True)
                    if error is not None:
                        status_var.set(
                            "The containing folder could not be opened."
                            if containing_folder
                            else "The selected picture could not be opened."
                        )
                        messagebox.showerror(
                            "Open folder failed" if containing_folder else "Open picture failed",
                            str(error),
                            parent=window,
                        )
                    elif opened is not None:
                        status_var.set(
                            f"Sent the folder containing {selected_picture.name} to the desktop file manager."
                            if containing_folder
                            else f"Sent {opened.name} to the default desktop application."
                        )
                except tk.TclError:
                    pass

            worker = threading.Thread(
                target=launch,
                name="mbs-picture-folder-opener" if containing_folder else "mbs-picture-opener",
                daemon=False,
            )
            try:
                worker.start()
            except Exception as exc:
                opening[0] = False
                set_open_controls_enabled(True)
                status_var.set(
                    "The containing folder could not be opened."
                    if containing_folder
                    else "The selected picture could not be opened."
                )
                messagebox.showerror(
                    "Open folder failed" if containing_folder else "Open picture failed",
                    str(exc),
                    parent=window,
                )
                return
            window.after(50, poll_result)

        open_button.configure(command=open_selected)
        open_folder_button.configure(command=lambda: open_selected(containing_folder=True))

        def exclude_selected() -> None:
            nonlocal excluded_now
            if opening[0]:
                return
            if refresh_sources():
                return
            selected = picture_list.curselection()
            if not selected:
                messagebox.showinfo("Select a picture", "Select one or more source pictures to exclude.", parent=window)
                return
            name = self.profile_var.get()
            paths = [str(images[index]) for index in selected]
            try:
                added = exclude_current_images(name, paths)
            except Exception as exc:
                messagebox.showerror("Could not exclude pictures", str(exc), parent=window)
                return
            self._sync_profile_exclusions(name)
            self._refresh_excluded_tab()
            if added:
                kept = set(selected)
                excluded_now = excluded_path_set(name)
                picture_list.delete(0, tk.END)
                for image in images:
                    picture_list.insert(tk.END, display_label(image))
                picture_list.selection_set(sorted(kept))
                status_var.set(_excluded_count_status(len(added), action="excluded"))
            else:
                status_var.set("The selected pictures are already on the never-show-again list.")

        never_button.configure(command=exclude_selected)
        ttk.Button(buttons, text="Refresh", command=refresh_sources).pack(side=tk.LEFT, padx=(6, 0))

        clear_in_progress = [False]

        def clear_background_clicked() -> None:
            if opening[0] or clear_in_progress[0]:
                return
            chosen = colorchooser.askcolor(
                title="Choose the clear background color",
                parent=window,
            )[1]
            if not chosen:
                return
            clear_result_queue: queue.Queue[tuple[str | None, Exception | None]] = queue.Queue()
            profile_name = self.profile_var.get()
            clear_in_progress[0] = True
            set_open_controls_enabled(False)
            status_var.set(f"Setting the background to solid {chosen}...")

            def run_clear() -> None:
                try:
                    clear_background(profile_name, color=chosen)
                except Exception as exc:
                    clear_result_queue.put((None, exc))
                else:
                    clear_result_queue.put((chosen, None))

            def poll_clear() -> None:
                try:
                    color, error = clear_result_queue.get_nowait()
                except queue.Empty:
                    try:
                        window.after(50, poll_clear)
                    except tk.TclError:
                        pass
                    return
                clear_in_progress[0] = False
                try:
                    if images:
                        set_open_controls_enabled(True)
                    if error is not None:
                        status_var.set("The background could not be cleared.")
                        messagebox.showerror("Clear background failed", str(error), parent=window)
                    else:
                        status_var.set(
                            f"Background set to solid {color}. Rotation continues normally."
                        )
                        messagebox.showinfo(
                            "Background cleared",
                            f"The desktop was set to a solid {color} background. Rotation "
                            "continues normally; use Previous to restore the last picture.",
                            parent=window,
                        )
                except tk.TclError:
                    pass

            clear_worker = threading.Thread(
                target=run_clear, name="mbs-clear-background", daemon=False
            )
            try:
                clear_worker.start()
            except Exception as exc:
                clear_in_progress[0] = False
                set_open_controls_enabled(True)
                status_var.set("The background could not be cleared.")
                messagebox.showerror("Clear background failed", str(exc), parent=window)
                return
            window.after(50, poll_clear)

        clear_button = ttk.Button(buttons, text="Clear Background…")
        clear_button.pack(side=tk.LEFT, padx=(6, 0))
        clear_button.configure(command=clear_background_clicked)

        def close_window() -> None:
            self._current_pictures_window = None
            self._refresh_current_pictures = None
            window.destroy()

        ttk.Button(buttons, text="Close", command=close_window).pack(side=tk.RIGHT)
        window.protocol("WM_DELETE_WINDOW", close_window)
        picture_list.bind("<Double-Button-1>", lambda _event: open_selected())
        picture_list.bind("<Return>", lambda _event: open_selected())
        picture_list.focus_set()

        self.current_pictures_list = picture_list
        self.open_picture_button = open_button
        self.open_picture_folder_button = open_folder_button
        self.never_show_again_button = never_button
        self.clear_background_button = clear_button
        self.current_picture_status_var = status_var
        self._refresh_current_pictures = refresh_sources

    def _current_tab_topic_key(self) -> str | None:
        """Map the currently selected settings tab to its help topic key."""

        selected = str(self.notebook.select() or "")
        if not selected:
            return None
        for attr in (
            "sources_tab",
            "layout_tab",
            "overlays_tab",
            "rotation_tab",
            "conditions_tab",
            "excluded_tab",
            "collections_tab",
            "storage_tab",
            "about_tab",
        ):
            tab = getattr(self, attr, None)
            if tab is not None and str(tab) == selected:
                return topic_for_tab(attr.removesuffix("_tab")).key
        return None

    def _show_help(self, topic_key: str | None = None) -> None:
        """Open the built-in help window (context-sensitive, single instance).

        ``topic_key`` overrides the context default (the currently selected
        settings tab); ``None`` opens on the matching topic or
        :data:`DEFAULT_TOPIC_KEY`. Re-opening help lifts the existing window
        instead of stacking another one.
        """

        if self._help_window is not None:
            if self._help_window.winfo_exists():
                self._help_window.lift()
                self._help_window.focus_set()
                return
            # Stale reference to a destroyed window (e.g. killed externally);
            # rebuild instead of lifting a dead widget.
            self._help_window = None
        topics = list_topics()
        requested = topic_key or self._current_tab_topic_key() or DEFAULT_TOPIC_KEY
        titles = [topic.title for topic in topics]
        index = 0
        for i, topic in enumerate(topics):
            if topic.key == requested:
                index = i
                break
        window = tk.Toplevel(self)
        window.title(f"Help — {APP_NAME}")
        window.minsize(560, 420)
        window.resizable(True, True)
        top = ttk.Frame(window, padding=(10, 10, 10, 0))
        top.pack(fill=tk.X)
        ttk.Label(top, text="Topic:").pack(side=tk.LEFT, padx=(0, 6))
        combo = ttk.Combobox(top, state="readonly", values=titles)
        combo.current(index)
        combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        text = tk.Text(window, wrap="word", state="disabled", padx=12, pady=10, relief=tk.FLAT)
        scrollbar = ttk.Scrollbar(window, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0), pady=(8, 0))

        def show_topic(_event=None) -> None:
            chosen = topics[combo.current() or 0]
            text.configure(state="normal")
            text.delete("1.0", "end")
            text.insert("1.0", chosen.body)
            text.configure(state="disabled")

        combo.bind("<<ComboboxSelected>>", show_topic)
        show_topic()

        def close_help() -> None:
            self._help_window = None
            window.destroy()

        buttons = ttk.Frame(window, padding=(10, 0, 10, 10))
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Close", command=close_help).pack(side=tk.RIGHT)
        window.protocol("WM_DELETE_WINDOW", close_help)
        self._help_window = window
        window.focus_set()

    def _show_diagnostics(self) -> None:
        """Collect a read-only diagnostics report in the background and show it.

        The report window is a single instance: generating again while it is
        open replaces its contents instead of stacking another window. The
        collection runs off the GUI thread (tool probes involve subprocesses)
        and reports back through the shared operation-results queue, the same
        thread-safe handoff the apply/refresh workers use.
        """

        if self._diagnostics_busy:
            return
        self._diagnostics_busy = True
        self.diagnostics_button.state(["disabled"])
        self.status_var.set("Gathering diagnostics...")

        def run() -> None:
            try:
                report = collect_diagnostics()
            except Exception as exc:
                self._operation_results.put(("diagnostics-done", None, exc))
            else:
                self._operation_results.put(("diagnostics-done", report, None))

        worker = threading.Thread(target=run, name="mbs-settings-diagnostics", daemon=False)
        self._diagnostics_worker = worker
        try:
            worker.start()
        except Exception:
            self._diagnostics_worker = None
            self._diagnostics_busy = False
            self.diagnostics_button.state(["!disabled"])
            self.status_var.set("Ready.")
            raise

    def _show_diagnostics_report(self, report: dict) -> None:
        """Open (or reuse) the report window and fill it with the report text."""

        # The latest collected report: Copy/Save always act on the current
        # generation, even when the window was created by an earlier one.
        self._diagnostics_report = report
        text = render_report(report)
        window = self._diagnostics_window
        if window is not None and not window.winfo_exists():
            self._diagnostics_window = None
            window = None
        if window is None:
            window = tk.Toplevel(self)
            window.title(f"Diagnostics — {APP_NAME}")
            window.minsize(640, 480)
            window.resizable(True, True)
            report_view: tk.Text = tk.Text(
                window,
                wrap="none",
                state="disabled",
                padx=12,
                pady=10,
                relief=tk.FLAT,
                font=("Courier", 10),
            )
            y_scrollbar = ttk.Scrollbar(window, orient="vertical", command=report_view.yview)
            x_scrollbar = ttk.Scrollbar(window, orient="horizontal", command=report_view.xview)
            report_view.configure(yscrollcommand=y_scrollbar.set, xscrollcommand=x_scrollbar.set)
            x_scrollbar.pack(side=tk.BOTTOM, fill=tk.X)
            y_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            report_view.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0), pady=(10, 0))
            self._diagnostics_text_view = report_view
            buttons = ttk.Frame(window, padding=(10, 0, 10, 10))
            buttons.pack(fill=tk.X)

            def copy_report() -> None:
                current_view = self._diagnostics_text_view
                if current_view is None:
                    return
                window.clipboard_clear()
                window.clipboard_append(current_view.get("1.0", "end-1c"))
                self.status_var.set("Diagnostics report copied to the clipboard.")

            def save_report() -> None:
                if self._diagnostics_report is None:
                    return
                stamp = datetime.now().strftime("%Y-%m-%d")
                destination = filedialog.asksaveasfilename(
                    parent=window,
                    title="Save diagnostics report",
                    initialfile=f"mint-background-switcher-diagnostics-{stamp}.txt",
                    defaultextension=".txt",
                    filetypes=[("Text report", "*.txt"), ("All files", "*")],
                )
                if not destination:
                    return
                try:
                    saved = write_report(
                        destination,
                        self._diagnostics_report,
                        as_json=str(destination).lower().endswith(".json"),
                    )
                except OSError as write_exc:
                    self.status_var.set("Saving the diagnostics report failed.")
                    messagebox.showerror(
                        f"Diagnostics — {APP_NAME}",
                        f"Could not save the report:\n\n{write_exc}",
                        parent=window,
                    )
                    return
                self.status_var.set(f"Diagnostics report saved to {saved}.")

            def close_diagnostics() -> None:
                self._diagnostics_window = None
                window.destroy()

            ttk.Button(buttons, text="Copy Report", command=copy_report).pack(side=tk.LEFT, padx=(0, 6))
            ttk.Button(buttons, text="Save As...", command=save_report).pack(side=tk.LEFT)
            ttk.Button(buttons, text="Close", command=close_diagnostics).pack(side=tk.RIGHT)
            window.protocol("WM_DELETE_WINDOW", close_diagnostics)
            self._diagnostics_window = window
        view = self._diagnostics_text_view
        if view is None:
            # Unreachable: the text view is created together with the window.
            self.status_var.set("Diagnostics report could not be displayed.")
            return
        view.configure(state="normal")
        view.delete("1.0", "end")
        view.insert("1.0", text)
        view.configure(state="disabled")
        self.status_var.set("Diagnostics report ready.")
        window.lift()
        window.focus_set()

    def _show_about(self) -> None:
        messagebox.showinfo(
            f"About {APP_NAME}",
            (
                f"{APP_NAME}\n"
                f"Version {__version__}\n\n"
                "A local-first Linux Mint/Cinnamon wallpaper switcher "
                "for multi-monitor desktops.\n\n"
                f"MIT License\n{PROJECT_URL}"
            ),
            parent=self,
        )

    def _refresh_rollback_button(self) -> None:
        try:
            available = updater.rollback_candidate() is not None
        except Exception:
            available = False
        if self._optional_attr("_update_busy", False):
            available = False
        self.rollback_button.state(["!disabled"] if available else ["disabled"])

    def _toggle_autostart(self) -> None:
        """Start at login is a machine-level switch (not profile-scoped): apply it at once.

        Enabling writes the same tray-mode autostart entry the updater
        preserves across updates; disabling removes it. On failure the
        checkbox reverts so the UI never disagrees with disk.
        """
        try:
            if self.autostart_var.get():
                path = enable_autostart(tray_command())
                self.status_var.set(f"Start at login enabled ({path.name}); it starts with the tray icon.")
            else:
                removed = disable_autostart()
                if removed:
                    self.status_var.set(f"Start at login disabled ({len(removed)} entry removed).")
                else:
                    self.status_var.set("Start at login disabled.")
        except Exception as exc:
            self.autostart_var.set(not self.autostart_var.get())
            self.status_var.set(f"Could not update start at login: {exc}")

    def _refresh_update_status(self) -> None:
        try:
            active = updater.active_install()
            managed_runtime = updater.is_managed_runtime()
        except Exception:
            active = None
            managed_runtime = False
        if active is not None and managed_runtime:
            status = f"Managed updates active (version {active.version})"
        elif active is not None:
            status = f"Managed version {active.version} ready after restart"
        else:
            status = "Managed updates not set up"
        self.update_status_var.set(status)

    def _set_update_busy(self, busy: bool, label: str = "Check for Updates...") -> None:
        self._update_busy = busy
        self.update_button.configure(text=label if busy else "Check for Updates...")
        if busy:
            self.update_status_var.set(label)
        else:
            self._refresh_update_status()
        self._refresh_worker_controls()

    def _request_close(self) -> None:
        if self._optional_attr("_update_busy", False):
            messagebox.showinfo(
                "Update in progress",
                "Keep Settings open until the current update operation finishes.",
                parent=self,
            )
            return
        if (
            self._optional_attr("_migration_busy", False)
            or self._optional_attr("_apply_busy", False)
            or self._optional_attr("_collection_busy", False)
        ):
            if self._optional_attr("_migration_busy", False):
                self._migration_cancel.set()
            if self._optional_attr("_apply_busy", False):
                self._apply_cancel.set()
            if self._optional_attr("_collection_busy", False):
                self._collection_cancel.set()
            messagebox.showinfo(
                "Operation in progress",
                "Cancellation was requested. Keep Settings open until the current safe step finishes.",
                parent=self,
            )
            return
        if self._optional_attr("_restore_background_busy", False):
            messagebox.showinfo(
                "Restore in progress",
                "Keep Settings open until the background restore finishes.",
                parent=self,
            )
            return
        if self.profile_is_dirty():
            name = self.profile_var.get()
            save = messagebox.askyesnocancel(
                "Unsaved changes",
                f"Profile {name!r} has unsaved changes.\n\nSave them before closing Settings?",
                parent=self,
            )
            if save is None:
                return
            if save and not self._save_current(show_success=False):
                # The save failed and reported its error; keep Settings open.
                return
        # First-run guidance: closing Settings for the first time records
        # that the user has seen the app, hiding the welcome hint and the
        # tray "first run" item from now on.
        mark_first_run_seen()
        self.destroy()

    def _start_update_task(
        self,
        label: str,
        work: Callable[[], Any],
        on_success: Callable[[Any], None],
        error_title: str,
    ) -> None:
        if self._any_worker_busy():
            return
        self._set_update_busy(True, label)

        def run() -> None:
            try:
                result = work()
            except Exception as exc:
                self._update_results.put((None, None, error_title, exc))
            else:
                self._update_results.put((on_success, result, error_title, None))

        worker = threading.Thread(target=run, name="mbs-update-worker", daemon=False)
        self._update_worker = worker
        try:
            worker.start()
        except Exception:
            self._update_worker = None
            self._set_update_busy(False)
            raise

    def _poll_update_results(self) -> None:
        try:
            while True:
                on_success, result, error_title, error = self._update_results.get_nowait()
                if self._update_worker is not None:
                    self._update_worker.join()
                self._update_worker = None
                self._set_update_busy(False)
                if error is not None:
                    messagebox.showerror(error_title, str(error), parent=self)
                elif on_success is not None:
                    on_success(result)
        except queue.Empty:
            pass
        try:
            self.after(100, self._poll_update_results)
        except tk.TclError:
            pass

    def _check_for_updates(self) -> None:
        self._start_update_task(
            "Checking...",
            lambda: updater.check_for_updates(__version__),
            self._handle_update_check,
            "Update check failed",
        )

    def _handle_update_check(self, check: updater.UpdateCheck) -> None:
        if check.update_available:
            install = messagebox.askyesno(
                "Update available",
                (
                    f"Version {check.latest.version} is available.\n"
                    f"You are running version {check.current_version}.\n\n"
                    "Download, verify, and install it for your user account now?"
                ),
                parent=self,
            )
            if install:
                self._install_checked_release(check.latest)
            return

        if updater.version_key(check.current_version) > updater.version_key(check.latest.version):
            self._set_status(
                f"This copy is version {check.current_version}, newer than the latest public "
                f"release ({check.latest.version})."
            )
            return

        if not updater.is_managed_runtime():
            install = messagebox.askyesno(
                "Set up managed updates",
                (
                    f"Version {check.current_version} is up to date.\n\n"
                    "This copy is not running from the managed installation. Install a managed copy "
                    "now so future releases can be installed from Settings?"
                ),
                parent=self,
            )
            if install:
                self._install_checked_release(check.latest)
            return

        self._set_status(
            f"Mint Background Switcher {check.current_version} is the latest public release."
        )

    def _install_checked_release(self, release: updater.ReleaseInfo) -> None:
        self._start_update_task(
            "Installing...",
            lambda: updater.install_release(release),
            self._handle_install_success,
            "Update failed",
        )

    def _handle_install_success(self, result: updater.InstallResult) -> None:
        self._handle_activation_success(
            result,
            title="Update installed",
            summary=f"Mint Background Switcher {result.record.version} is installed and activated.",
        )

    def _handle_rollback_success(self, result: updater.InstallResult) -> None:
        self._handle_activation_success(
            result,
            title="Rollback activated",
            summary=f"Mint Background Switcher was rolled back to version {result.record.version}.",
        )

    def _handle_activation_success(self, result: updater.InstallResult, *, title: str, summary: str) -> None:
        self._refresh_rollback_button()
        self._refresh_update_status()
        if result.restarted_background_modes:
            background_status = "The active MBS background process was restarted automatically."
        else:
            background_status = (
                "Any running tray or safe-start process will use the activated version after it is restarted "
                "or at your next login."
            )
        warning_text = ""
        if result.warnings:
            warning_text = "\n\n" + "\n".join(result.warnings)
        restart = messagebox.askyesno(
            title,
            (
                f"{summary}\n\n"
                f"{background_status}\n\n"
                "Restart Settings into the managed installation now?\n\n"
                "Unsaved profile changes in this Settings window will be lost."
                f"{warning_text}"
            ),
            parent=self,
        )
        if restart:
            self._restart_managed_settings()

    def _rollback_update(self) -> None:
        candidate = updater.rollback_candidate()
        if candidate is None:
            self._set_status("No previous managed version is available yet.")
            return
        if not messagebox.askyesno(
            "Roll back",
            f"Roll back to Mint Background Switcher {candidate.version}?",
            parent=self,
        ):
            return
        self._start_update_task(
            "Rolling Back...",
            updater.rollback_install,
            self._handle_rollback_success,
            "Rollback failed",
        )

    def _restart_managed_settings(self) -> None:
        try:
            updater.restart_settings()
        except Exception as exc:
            messagebox.showerror("Restart failed", str(exc), parent=self)
            return
        self.destroy()

    def _apply_next(self) -> None:
        if self._any_worker_busy():
            return
        # Snapshot the config before the save so a rejected switch can roll
        # back the activation and keep operating the previous profile.
        previous_config = self.config_data.to_dict()
        if not self._save_current(show_success=False):
            return
        profile_name = self.profile_var.get()
        self._apply_cancel.clear()
        self._set_apply_busy(True)

        def progress(count: int, path: str) -> None:
            self._operation_results.put(("apply-progress", (count, path), None))

        def run() -> None:
            try:
                result = switch_once(
                    profile_name,
                    cancelled=self._apply_cancel.is_set,
                    progress=progress,
                )
            except CollectionUnavailableError as exc:
                # The selected profile's collection is on an unresponsive
                # drive. Reject the switch; the poller rolls the activation
                # back so the previous profile keeps operating.
                self._operation_results.put(("apply-rejected", (previous_config, str(exc)), None))
            except Exception as exc:
                self._operation_results.put(("apply-done", None, exc))
            else:
                self._operation_results.put(("apply-done", result, None))

        worker = threading.Thread(target=run, name="mbs-settings-apply", daemon=False)
        self._apply_worker = worker
        try:
            worker.start()
        except Exception:
            self._apply_worker = None
            self._set_apply_busy(False)
            raise

    def _register_hotkeys(self) -> None:
        if self._any_worker_busy():
            return
        if not self._save_current(show_success=False):
            return
        summary = (
            ("Next", self.next_hotkey_var.get().strip() or DEFAULT_NEXT_HOTKEY),
            ("Previous", self.previous_hotkey_var.get().strip() or DEFAULT_PREVIOUS_HOTKEY),
            ("Redraw Current", self.redraw_hotkey_var.get().strip() or DEFAULT_REDRAW_HOTKEY),
            ("Pause/Resume", self.pause_hotkey_var.get().strip() or DEFAULT_PAUSE_HOTKEY),
            ("Black screen", self.hotkey_var.get().strip() or DEFAULT_BLACK_HOTKEY),
        )
        self._set_apply_busy(True)

        def run() -> None:
            try:
                register_all_cinnamon_hotkeys()
            except Exception as exc:
                self._operation_results.put(("hotkeys-done", None, exc))
            else:
                self._operation_results.put(("hotkeys-done", summary, None))

        worker = threading.Thread(target=run, name="mbs-settings-register-hotkeys", daemon=False)
        self._apply_worker = worker
        try:
            worker.start()
        except Exception:
            self._apply_worker = None
            self._set_apply_busy(False)
            raise

    def _black_screen(self) -> None:
        if self._any_worker_busy():
            return
        # Emergency privacy action: the black screen is applied from the
        # saved settings without persisting unrelated pending profile edits
        # (safe edit lifecycle, roadmap increment 5). The sticky black-screen
        # behavior itself is unchanged.
        profile_name = self.profile_var.get()
        self._apply_cancel.clear()
        self._set_apply_busy(True)

        def run() -> None:
            try:
                result = black_screen(profile_name, cancelled=self._apply_cancel.is_set)
            except Exception as exc:
                self._operation_results.put(("black-done", None, exc))
            else:
                self._operation_results.put(("black-done", result, None))

        worker = threading.Thread(target=run, name="mbs-settings-black-screen", daemon=False)
        self._apply_worker = worker
        try:
            worker.start()
        except Exception:
            self._apply_worker = None
            self._set_apply_busy(False)
            raise

    def _restore_background(self) -> None:
        """Re-apply the desktop background recorded before MBS's first apply.

        The "no record yet" case is answered on the GUI thread (a state-file
        read) so the user gets immediate feedback; the real work — which
        writes desktop settings — runs in a worker like every other
        desktop-touching action.
        """

        if self._any_worker_busy() or self._restore_background_busy:
            return
        try:
            # Unlocked read: the GUI thread must not block behind a slow
            # state_transaction (e.g. an in-flight save-current copy). The
            # worker re-checks under the lock anyway.
            recorded = load_state_unlocked().pre_mbs_background
        except Exception:
            recorded = None
        if recorded is None:
            self._set_status(
                "No pre-MBS background is recorded on this machine yet. "
                "MBS records the desktop background before its first apply; "
                "apply a wallpaper, then restore it from here."
            )
            return
        if not messagebox.askyesno(
            "Restore Background",
            "Put back the desktop background that was set before MBS applied "
            "its first wallpaper?\n\nThis changes what is shown on your desktop "
            "now; rotation and the current profile are left untouched.",
            parent=self,
        ):
            return
        self._restore_background_busy = True
        self.restore_background_button.state(["disabled"])
        self.close_button.state(["disabled"])
        self._set_status("Restoring the pre-MBS background...")

        def run() -> None:
            try:
                result = restore_background()
            except Exception as exc:
                self._operation_results.put(("restore-background-done", None, exc))
            else:
                self._operation_results.put(("restore-background-done", result, None))

        worker = threading.Thread(target=run, name="mbs-settings-restore-background", daemon=False)
        self._restore_background_worker = worker
        try:
            worker.start()
        except Exception:
            self._restore_background_worker = None
            self._restore_background_busy = False
            self._refresh_worker_controls()
            self._set_status("Ready.")
            raise


def main() -> None:
    app = SettingsApp()
    app.mainloop()
