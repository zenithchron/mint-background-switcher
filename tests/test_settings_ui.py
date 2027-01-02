import gc
import json
import os
from pathlib import Path
import threading
import time
import tkinter as tk
from types import SimpleNamespace

import pytest
from PIL import Image

from mint_background_switcher import settings_ui
from mint_background_switcher.availability import CollectionUnavailableError, ProbeResult
from mint_background_switcher.config import (
    Config,
    Profile,
    load_config,
    save_config,
)
from mint_background_switcher.monitor import Monitor


@pytest.fixture(autouse=True)
def _collect_destroyed_tk_objects_on_main_thread():
    """Keep repeated test-only Tk roots from being finalized by a worker thread."""

    yield
    gc.collect()


class _Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _Tree:
    """Minimal stand-in for the read-only ttk.Treeview source lists."""

    def __init__(self):
        self._items: dict[str, tuple] = {}
        self._counter = 0

    def get_children(self, _parent=""):
        return list(self._items)

    def delete(self, *ids):
        for item_id in ids:
            self._items.pop(item_id, None)

    def insert(self, _parent, _index, values=()):
        self._counter += 1
        item_id = f"item{self._counter}"
        self._items[item_id] = tuple(values)
        return item_id

    def item(self, item_id, option="values"):
        if option != "values":
            raise ValueError(option)
        return self._items[item_id]

    @property
    def rows(self):
        return [list(values) for values in self._items.values()]


class _Combo:
    def configure(self, **_kwargs):
        pass


def _pump_until(app, predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.update()
        time.sleep(0.01)
    assert predicate()


def test_settings_window_geometry_prefers_roomy_desktop_size():
    width, height, x, y, min_width, min_height = settings_ui._settings_window_geometry(2560, 1440, 850, 600)

    assert (width, height) == (settings_ui.SETTINGS_WINDOW_TARGET_WIDTH, settings_ui.SETTINGS_WINDOW_TARGET_HEIGHT)
    assert (min_width, min_height) == (settings_ui.SETTINGS_WINDOW_MIN_WIDTH, settings_ui.SETTINGS_WINDOW_MIN_HEIGHT)
    assert x == (2560 - width) // 2
    assert y == (1440 - height) // 3


def test_settings_window_geometry_centers_inside_selected_monitor():
    width, _height, x, _y, _min_width, _min_height = settings_ui._settings_window_geometry(
        5120,
        1440,
        942,
        595,
        monitor_rect=(0, 0, 2560, 1440),
    )

    assert x == 720
    assert x < 2560
    assert x + width < 2560


def test_settings_window_monitor_rect_uses_pointer_then_primary_then_leftmost():
    left = Monitor("Left", 2560, 1440, 0, 0, logical_width=2560, logical_height=1440)
    right = Monitor("Right", 2560, 1440, 2560, 0, logical_width=2560, logical_height=1440, logical_x=2560)
    primary = Monitor(
        "Primary",
        2560,
        1440,
        2560,
        0,
        primary=True,
        logical_width=2560,
        logical_height=1440,
        logical_x=2560,
    )

    assert settings_ui._monitor_window_rect(5120, 1440, [left, right], 3000, 100) == (2560, 0, 2560, 1440)
    assert settings_ui._monitor_window_rect(5120, 1440, [left, primary], None, None) == (2560, 0, 2560, 1440)
    assert settings_ui._monitor_window_rect(5120, 1440, [right, left], None, None) == (0, 0, 2560, 1440)


def test_settings_window_geometry_keeps_1024x768_screens_usable():
    width, height, x, y, min_width, min_height = settings_ui._settings_window_geometry(1024, 768, 1200, 900)

    assert width == 944
    assert height == 668
    assert (min_width, min_height) == (944, 668)
    assert x == 40
    assert y == 33


def test_active_working_directory_status_bounds_long_paths_and_preserves_identity():
    active = Path("/active") / ("long-path-segment-" * 20) / "working-files"
    active_text = str(active)
    left = (settings_ui.WORKING_DIRECTORY_STATUS_PATH_LIMIT - 3) // 2
    right = settings_ui.WORKING_DIRECTORY_STATUS_PATH_LIMIT - left - 3

    status = settings_ui._active_working_directory_status(active)

    assert active_text not in status
    assert status.startswith(f"Active: {active_text[:left]}...")
    assert f"{active_text[-right:]} - source images remain" in status


def test_elide_bounds_status_text():
    assert settings_ui._elide("short text", 120) == "short text"
    at_limit = "x" * 120
    assert settings_ui._elide(at_limit, 120) == at_limit

    elided = settings_ui._elide("y" * 121, 120)
    assert len(elided) == 120
    assert elided.endswith("…")
    assert elided == "y" * 119 + "…"

    # trailing whitespace is trimmed before the ellipsis is appended
    padded = settings_ui._elide("word " * 100, 50)
    assert len(padded) == 50
    assert padded.endswith("…")
    assert not padded[:-1].endswith(" ")


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_status_variables_elide_long_values(monkeypatch, tmp_path):
    """Every page status variable enforces its cap no matter who sets it."""
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "working"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()

    try:
        app.collections_status_var.set("Downloading 1/1: " + "name-" * 100 + "end.jpg")
        assert len(app.collections_status_var.get()) == settings_ui.PAGE_STATUS_TEXT_LIMIT
        assert app.collections_status_var.get().endswith("…")

        app.backup_status_var.set("Exported 3 profiles to " + "/deep/" * 100 + "export.json")
        assert len(app.backup_status_var.get()) == settings_ui.PATH_STATUS_TEXT_LIMIT
        assert app.backup_status_var.get().endswith("…")

        app.update_status_var.set("u" * 300)
        assert len(app.update_status_var.get()) == settings_ui.UPDATE_STATUS_TEXT_LIMIT

        app.no_draw_zones_status_var.set("z" * 300)
        assert len(app.no_draw_zones_status_var.get()) == settings_ui.PAGE_STATUS_TEXT_LIMIT

        app.excluded_status_var.set("e" * 300)
        assert len(app.excluded_status_var.get()) == settings_ui.PAGE_STATUS_TEXT_LIMIT

        app.web_proxy_status_var.set("p" * 300)
        assert len(app.web_proxy_status_var.get()) == settings_ui.PAGE_STATUS_TEXT_LIMIT

        app.working_status_var.set("Active: " + "/segment/" * 100 + "tail")
        assert len(app.working_status_var.get()) == settings_ui.PATH_STATUS_TEXT_LIMIT

        # short values pass through untouched (download progress test values
        # in the suite must keep matching exactly)
        app.collections_status_var.set("Downloading 1/10: Nebula")
        assert app.collections_status_var.get() == "Downloading 1/10: Nebula"
        app.backup_status_var.set("Settings reset to the factory defaults.")
        assert app.backup_status_var.get() == "Settings reset to the factory defaults."
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_long_status_text_keeps_settings_window_bounded(monkeypatch, tmp_path):
    """Long paths, file names, and profile names must not resize the window.

    Roadmap increment 6, step 3: with realistic long values on every
    dynamic status surface, the window's requested size stays inside the
    target window on all nine pages.
    """
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv(
        "MBS_CACHE_DIR",
        str(tmp_path / ("working-files-" + ("long-path-segment-" * 24))),
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()

    try:
        long_work = "/mnt/media/" + "very-long-media-label/" * 10 + "Wallpapers 2026"
        long_name = "an-extremely-long-descriptive-photograph-" + "x" * 120 + ".jpg"
        long_export = "/home/user/" + "deep-export-folder/" * 8 + "mbs-export.json"
        # The raw long path (bypassing the per-path elision helper) must
        # still be bounded by the status-variable cap.
        app.working_status_var.set(f"Active: {long_work} - source images remain in their original folders.")
        app.collections_status_var.set(f"Downloading 12/25: {long_name}")
        app.backup_status_var.set(f"Exported 3 profiles to {long_export}")
        app.profile_var.set("P" * 150)

        for page_attr in (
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
            app.notebook.select(getattr(app, page_attr))
            app.update_idletasks()
            app.update()
            assert app.winfo_reqwidth() <= settings_ui.SETTINGS_WINDOW_TARGET_WIDTH, page_attr
            assert app.winfo_reqheight() <= settings_ui.SETTINGS_WINDOW_TARGET_HEIGHT, page_attr

        # The profile name is unbounded user input; the scope labels elide it
        # while the selector keeps the full name.
        scope = app.profile_scope_var.get()
        assert scope.startswith("Profile settings for “P")
        assert scope.endswith("”")
        assert len(scope) <= len("Profile settings for “”") + settings_ui.PROFILE_NAME_DISPLAY_LIMIT
        collections_scope = app.collections_profile_scope_var.get()
        assert collections_scope.endswith("”.")
        assert len(collections_scope) <= (
            len("Optional source setup targets the selected profile: “”.")
            + settings_ui.PROFILE_NAME_DISPLAY_LIMIT
        )

        # The collections action row carries the checkbutton and both
        # download buttons plus the status label: with a long downloaded
        # file name the row must stay inside the pinned width and the
        # buttons must keep their full requested size.
        app.notebook.select(app.collections_tab)
        app.update_idletasks()
        app.update()
        assert len(app.collections_status_var.get()) == settings_ui.PAGE_STATUS_TEXT_LIMIT
        assert app.collections_download_button.winfo_width() >= app.collections_download_button.winfo_reqwidth()
        assert app.collections_cancel_button.winfo_width() >= app.collections_cancel_button.winfo_reqwidth()

        # Pinned minimum geometry: the same long values must not push the
        # collections page past the 944x668 window either.
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        assert app.collections_download_button.winfo_width() >= app.collections_download_button.winfo_reqwidth()
        assert app.collections_download_button.winfo_ismapped()
        assert app.collections_cancel_button.winfo_ismapped()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_profile_context_stays_visible_on_every_settings_page(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv(
        "MBS_CACHE_DIR",
        str(tmp_path / ("working-files-" + ("long-path-segment-" * 20))),
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    def assert_visible_inside_window(widget):
        assert widget.winfo_ismapped()
        assert widget.winfo_width() >= widget.winfo_reqwidth()
        assert widget.winfo_height() >= widget.winfo_reqheight()
        assert widget.winfo_rootx() >= app.winfo_rootx()
        assert widget.winfo_rooty() >= app.winfo_rooty()
        assert widget.winfo_rootx() + widget.winfo_width() <= app.winfo_rootx() + app.winfo_width()
        assert widget.winfo_rooty() + widget.winfo_height() <= app.winfo_rooty() + app.winfo_height()

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        assert (app.winfo_width(), app.winfo_height()) == (944, 668)
        context_controls = (
            app.profile_combo,
            app.profile_new_button,
            app.profile_rename_button,
            app.profile_delete_button,
            app.mode_menu,
            app.profile_save_button,
        )
        footer_controls = (
            app.status_label,
            app.apply_button,
            app.profile_revert_button,
            app.black_button,
            app.restore_background_button,
            app.export_button,
            app.current_pictures_button,
            app.footer_version_label,
            app.close_button,
        )
        assert not is_descendant(app.profile_context_frame, app.sources_tab)
        assert all(is_descendant(control, app.profile_context_frame) for control in context_controls)
        assert any(
            child.winfo_class() == "TLabel" and child.cget("text") == "Layout:"
            for child in app.profile_context_frame.winfo_children()
        )
        assert app.profile_save_button.cget("text") == "Save Profile"
        assert app.apply_button.cget("text") == "Save & Apply Now"
        assert app.footer_version_label.cget("text") == f"v{settings_ui.__version__}"
        assert app.winfo_reqwidth() <= settings_ui.SETTINGS_WINDOW_TARGET_WIDTH

        # The visible Unsaved indicator must fit the pinned geometry too.
        app.interval_var.set("15")
        app.update_idletasks()
        app.update()
        assert app.unsaved_var.get() == "Unsaved"
        assert_visible_inside_window(app.profile_context_frame)
        for control in context_controls:
            assert_visible_inside_window(control)
        app._revert_current()
        app.update_idletasks()
        app.update()
        assert app.unsaved_var.get() == ""

        menu = app.nametowidget(app.mode_menu["menu"])
        layout_values = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        assert layout_values == list(settings_ui.LAYOUT_CHOICES)
        for layout in settings_ui.LAYOUT_CHOICES:
            menu.invoke(layout_values.index(layout))
            app.update_idletasks()
            app.update()
            assert app.mode_var.get() == layout
            assert app.notebook.select() == str(app.layout_tab)
            assert app.layout_description_var.get() == settings_ui.LAYOUT_DESCRIPTIONS[layout]
            assert [
                name for name, panel in app.layout_panels.items() if panel.winfo_ismapped()
            ] == [layout]
            layout_controls = [app.layout_description_label, app.layout_panels[layout]]
            if layout == "postcard":
                layout_controls.extend(
                    (
                        app.postcard_count_spinbox,
                        app.postcard_size_scale,
                        app.postcard_span_checkbutton,
                        app.postcard_tilt_checkbutton,
                        app.postcard_captions_checkbutton,
                        app.postcard_background_menu,
                    )
                )
            elif layout == "polaroid":
                layout_controls.extend(
                    (
                        app.polaroid_count_spinbox,
                        app.polaroid_size_scale,
                        app.polaroid_span_checkbutton,
                        app.polaroid_tilt_checkbutton,
                        app.polaroid_captions_checkbutton,
                        app.polaroid_background_menu,
                        app.polaroid_spacing_spinbox,
                        app.polaroid_overlap_spinbox,
                    )
                )
            elif layout == "per-monitor":
                layout_controls.extend((app.monitor_assignments_tree, app.monitor_add_button, app.monitor_remove_button, app.monitor_reveal_button))
            elif layout == "collage":
                layout_controls.extend((app.collage_count_label, app.collage_count_spinbox, app.collage_count_help))
            for control in layout_controls:
                assert_visible_inside_window(control)

        pages = app.notebook.tabs()
        assert [app.notebook.tab(page, "text") for page in pages] == [
            "Sources",
            "Layout & Appearance",
            "Overlays",
            "Rotation & Shortcuts",
            "Conditions",
            "Never Show Again",
            "Public Collections",
            "Storage",
            "Updates & About",
        ]
        assert [app.notebook.tab(page, "underline") for page in pages] == [0, 0, 0, 0, 0, 0, 0, 1, 0]
        app.notebook.select(app.sources_tab)
        app.notebook.focus_force()
        app.update()
        app.event_generate("<Control-Tab>")
        app.update()
        assert app.notebook.select() == str(app.layout_tab)
        assert is_descendant(app.shared_sources_tree, app.sources_tab)
        assert is_descendant(app.recursive_checkbutton, app.sources_tab)
        assert is_descendant(app.ignore_hidden_checkbutton, app.sources_tab)
        assert is_descendant(app.min_image_size_entry, app.sources_tab)
        assert is_descendant(app.ignore_patterns_entry, app.sources_tab)
        assert is_descendant(app.match_orientation_checkbutton, app.sources_tab)
        assert is_descendant(app.effect_menu, app.layout_tab)
        assert is_descendant(app.bar_color_menu, app.layout_tab)
        assert is_descendant(app.overlay_title_checkbutton, app.overlays_tab)
        assert is_descendant(app.overlay_artist_checkbutton, app.overlays_tab)
        assert is_descendant(app.overlay_date_checkbutton, app.overlays_tab)
        assert is_descendant(app.no_draw_zones_list, app.overlays_tab)
        assert is_descendant(app.add_no_draw_zone_button, app.overlays_tab)
        assert is_descendant(app.remove_no_draw_zone_button, app.overlays_tab)
        assert is_descendant(app.interval_entry, app.rotation_tab)
        assert is_descendant(app.sequential_checkbutton, app.rotation_tab)
        assert is_descendant(app.hotkey_entry, app.rotation_tab)
        assert is_descendant(app.next_hotkey_entry, app.rotation_tab)
        assert is_descendant(app.pause_hotkey_entry, app.rotation_tab)
        assert is_descendant(app.previous_hotkey_entry, app.rotation_tab)
        assert is_descendant(app.register_hotkeys_button, app.rotation_tab)
        assert is_descendant(app.post_switch_command_entry, app.rotation_tab)
        assert is_descendant(app.fade_transition_entry, app.rotation_tab)
        assert is_descendant(app.desktop_menu, app.rotation_tab)
        assert is_descendant(app.suppress_process_checkbutton, app.conditions_tab)
        assert is_descendant(app.suppress_battery_checkbutton, app.conditions_tab)
        assert is_descendant(app.suppress_remote_checkbutton, app.conditions_tab)
        assert is_descendant(app.idle_only_checkbutton, app.conditions_tab)
        assert is_descendant(app.suppress_locked_checkbutton, app.conditions_tab)
        assert is_descendant(app.redraw_topology_checkbutton, app.conditions_tab)
        assert is_descendant(app.excluded_current_button, app.excluded_tab)
        assert is_descendant(app.excluded_list, app.excluded_tab)
        assert is_descendant(app.collections_download_button, app.collections_tab)
        assert is_descendant(app.working_directory_entry, app.storage_tab)
        assert is_descendant(app.update_button, app.about_tab)
        assert app.profile_scope_var.get() == "Profile settings for “Default”"
        assert app.collections_profile_scope_var.get() == (
            "Optional source setup targets the selected profile: “Default”."
        )

        page_controls = {
            str(app.sources_tab): (
                app.sources_scope_label,
                app.recursive_checkbutton,
                app.ignore_hidden_checkbutton,
                app.min_image_size_entry,
                app.ignore_patterns_entry,
                app.image_types_entry,
                app.match_orientation_checkbutton,
                app.shared_sources_tree,
                app.shared_remove_button,
                app.shared_reveal_button,
                app.shared_disable_button,
                app.shared_enable_button,
                app.web_sources_tree,
                app.web_url_entry,
                app.web_add_url_button,
                app.web_add_feed_button,
                app.web_add_wallhaven_button,
                app.web_remove_button,
                app.web_refresh_button,
                app.web_reveal_button,
                app.web_cached_pictures_button,
                app.pixabay_api_key_entry,
                app.web_add_pixabay_button,
                app.unsplash_api_key_entry,
                app.web_add_unsplash_button,
                app.flickr_api_key_entry,
                app.web_add_flickr_button,
                app.immich_api_key_entry,
                app.web_add_immich_button,
            ),
            str(app.layout_tab): (app.layout_scope_label, app.effect_menu, app.bar_color_menu, app.fit_mode_menu),
            str(app.overlays_tab): (
                app.overlays_scope_label,
                app.overlay_title_checkbutton,
                app.overlay_artist_checkbutton,
                app.overlay_date_checkbutton,
                app.overlay_calendar_checkbutton,
                app.overlay_calendar_position_combo,
                app.overlay_calendar_view_combo,
                app.no_draw_zones_list,
                app.no_draw_monitor_combo,
                app.no_draw_x_entry,
                app.no_draw_y_entry,
                app.no_draw_w_entry,
                app.no_draw_h_entry,
                app.add_no_draw_zone_button,
                app.remove_no_draw_zone_button,
            ),
            str(app.rotation_tab): (
                app.rotation_scope_label,
                app.interval_entry,
                app.sequential_checkbutton,
                app.rotate_on_startup_checkbutton,
                app.startup_delay_entry,
                app.night_black_screen_checkbutton,
                app.night_start_entry,
                app.night_end_entry,
                app.hotkey_entry,
                app.next_hotkey_entry,
                app.pause_hotkey_entry,
                app.previous_hotkey_entry,
                app.register_hotkeys_button,
                app.post_switch_command_entry,
                app.fade_transition_entry,
                app.desktop_menu,
                app.mirror_lockscreen_checkbutton,
            ),
            str(app.conditions_tab): (
                app.conditions_scope_label,
                app.suppress_process_checkbutton,
                app.suppress_process_name_entry,
                app.suppress_battery_checkbutton,
                app.suppress_remote_checkbutton,
                app.idle_only_checkbutton,
                app.idle_seconds_entry,
                app.suppress_locked_checkbutton,
                app.redraw_topology_checkbutton,
            ),
            str(app.excluded_tab): (
                app.excluded_scope_label,
                app.excluded_current_text,
                app.excluded_current_button,
                app.excluded_list,
                app.excluded_remove_button,
                app.excluded_clear_button,
            ),
            str(app.collections_tab): (
                app.collections_scope_label,
                app.collections_profile_label,
                app.collections_download_button,
                app.collections_safety_label,
            ),
            str(app.storage_tab): (
                app.storage_scope_label,
                app.working_directory_entry,
                app.working_use_button,
                app.web_proxy_entry,
                app.web_proxy_apply_button,
                app.web_proxy_status_label,
                app.export_settings_button,
                app.import_settings_button,
                app.backup_status_label,
            ),
            str(app.about_tab): (
                app.about_scope_label,
                app.update_button,
                app.rollback_button,
                app.diagnostics_button,
            ),
        }
        for page in pages:
            app.notebook.select(page)
            app.update_idletasks()
            app.update()
            assert app.mode_var.get() == "span"
            assert_visible_inside_window(app.profile_context_frame)
            for control in (*context_controls, *footer_controls, *page_controls[page]):
                assert_visible_inside_window(control)

        style = settings_ui.ttk.Style(app)
        if "clam" in style.theme_names():
            style.theme_use("clam")
            app.geometry("944x668+40+33")
            # Clam is the tightest theme for the strip: verify it with the
            # Unsaved indicator visible as well.
            app.interval_var.set("15")
            app.update_idletasks()
            app.update()
            assert app.unsaved_var.get() == "Unsaved"
            assert_visible_inside_window(app.profile_context_frame)
            for control in context_controls:
                assert_visible_inside_window(control)
            app._revert_current()
            app.update_idletasks()
            app.update()
            for layout in settings_ui.LAYOUT_CHOICES:
                menu.invoke(layout_values.index(layout))
                app.notebook.select(app.layout_tab)
                app.update_idletasks()
                app.update()
                clam_layout_controls = [
                    app.profile_context_frame,
                    *context_controls,
                    app.layout_scope_label,
                    app.effect_menu,
                    app.bar_color_menu,
                    app.fit_mode_menu,
                    app.layout_description_label,
                    app.layout_panels[layout],
                    *footer_controls,
                ]
                if layout == "postcard":
                    clam_layout_controls.extend(
                        (
                            app.postcard_count_spinbox,
                            app.postcard_size_scale,
                            app.postcard_span_checkbutton,
                            app.postcard_tilt_checkbutton,
                            app.postcard_captions_checkbutton,
                            app.postcard_background_menu,
                        )
                    )
                elif layout == "polaroid":
                    clam_layout_controls.extend(
                        (
                            app.polaroid_count_spinbox,
                            app.polaroid_size_scale,
                            app.polaroid_span_checkbutton,
                            app.polaroid_tilt_checkbutton,
                            app.polaroid_captions_checkbutton,
                            app.polaroid_background_menu,
                            app.polaroid_spacing_spinbox,
                            app.polaroid_overlap_spinbox,
                        )
                    )
                elif layout == "per-monitor":
                    clam_layout_controls.extend(
                        (
                            app.monitor_assignments_tree,
                            app.monitor_add_button,
                            app.monitor_remove_button,
                            app.monitor_reveal_button,
                            app.monitor_shuffle_button,
                        )
                    )
                elif layout == "collage":
                    clam_layout_controls.extend(
                        (
                            app.collage_options,
                            app.collage_count_label,
                            app.collage_count_spinbox,
                            app.collage_count_help,
                        )
                    )
                for control in clam_layout_controls:
                    assert_visible_inside_window(control)
                assert app.winfo_reqwidth() <= settings_ui.SETTINGS_WINDOW_TARGET_WIDTH
                assert app.winfo_reqheight() <= settings_ui.SETTINGS_WINDOW_TARGET_HEIGHT

            app.notebook.select(app.collections_tab)
            app.update_idletasks()
            app.update()
            for control in (
                app.profile_context_frame,
                *context_controls,
                *footer_controls,
                *page_controls[str(app.collections_tab)],
            ):
                assert_visible_inside_window(control)

            app.notebook.select(app.conditions_tab)
            app.update_idletasks()
            app.update()
            for control in (
                app.profile_context_frame,
                *context_controls,
                *footer_controls,
                *page_controls[str(app.conditions_tab)],
            ):
                assert_visible_inside_window(control)
            assert app.winfo_reqwidth() <= settings_ui.SETTINGS_WINDOW_TARGET_WIDTH
            assert app.winfo_reqheight() <= settings_ui.SETTINGS_WINDOW_TARGET_HEIGHT

            app.notebook.select(app.excluded_tab)
            app.update_idletasks()
            app.update()
            for control in (
                app.profile_context_frame,
                *context_controls,
                *footer_controls,
                *page_controls[str(app.excluded_tab)],
            ):
                assert_visible_inside_window(control)
            assert app.winfo_reqwidth() <= settings_ui.SETTINGS_WINDOW_TARGET_WIDTH
            assert app.winfo_reqheight() <= settings_ui.SETTINGS_WINDOW_TARGET_HEIGHT

            app.notebook.select(app.about_tab)
            app.update_idletasks()
            app.update()
            for control in (
                app.profile_context_frame,
                *context_controls,
                *footer_controls,
                *page_controls[str(app.about_tab)],
            ):
                assert_visible_inside_window(control)
            assert app.winfo_reqwidth() <= settings_ui.SETTINGS_WINDOW_TARGET_WIDTH
            assert app.winfo_reqheight() <= settings_ui.SETTINGS_WINDOW_TARGET_HEIGHT
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_tab_bar_is_two_rows_with_expected_split(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        top_row, bottom_row = app.notebook.rows
        assert top_row.winfo_ismapped()
        assert bottom_row.winfo_ismapped()
        assert top_row.winfo_height() > 0
        assert bottom_row.winfo_height() > 0

        top_tabs = [top_row.tab(tab_id, "text") for tab_id in top_row.tabs()]
        bottom_tabs = [bottom_row.tab(tab_id, "text") for tab_id in bottom_row.tabs()]
        assert top_tabs == ["Sources", "Layout & Appearance", "Overlays", "Rotation & Shortcuts"]
        assert bottom_tabs == ["Conditions", "Never Show Again", "Public Collections", "Storage", "Updates & About"]

        # All nine pages share the single content area under the two tab rows.
        for page in (
            app.sources_tab,
            app.layout_tab,
            app.overlays_tab,
            app.rotation_tab,
            app.conditions_tab,
            app.excluded_tab,
            app.collections_tab,
            app.storage_tab,
            app.about_tab,
        ):
            assert page.winfo_manager() in ("", "grid")
            assert page.master is app.notebook.page_area
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_tab_selection_syncs_between_rows(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        top_row, bottom_row = app.notebook.rows
        dim_style = settings_ui.TwoRowNotebook.DIM_STYLE

        # Startup state: Sources active in the top row, bottom row dimmed.
        # Each row's first tab is also that row's natively highlighted tab.
        app.update_idletasks()
        app.update()
        assert app.notebook.select() == str(app.sources_tab)
        top_tabs_by_id = {tab_id: top_row.tab(tab_id, "text") for tab_id in top_row.tabs()}
        bottom_tabs_by_id = {tab_id: bottom_row.tab(tab_id, "text") for tab_id in bottom_row.tabs()}
        assert top_tabs_by_id[str(top_row.select())] == "Sources"
        assert bottom_tabs_by_id[str(bottom_row.select())] == "Conditions"
        assert top_row.cget("style") == "TNotebook"
        assert bottom_row.cget("style") == dim_style

        # Programmatic selection of a bottom-row page switches the active row.
        app.notebook.select(app.about_tab)
        app.update_idletasks()
        app.update()
        assert app.notebook.select() == str(app.about_tab)
        assert app.about_tab.winfo_ismapped()
        assert not app.sources_tab.winfo_ismapped()
        assert top_row.cget("style") == dim_style
        assert bottom_row.cget("style") == "TNotebook"

        # A native selection change in the inactive row (a tab click that
        # moves that row's own selection) switches to the clicked page.
        overlays_tab_id = [tab_id for tab_id in top_row.tabs() if top_row.tab(tab_id, "text") == "Overlays"][0]
        top_row.select(overlays_tab_id)
        app.update_idletasks()
        app.update()
        assert app.notebook.select() == str(app.overlays_tab)
        assert app.overlays_tab.winfo_ismapped()
        assert not app.about_tab.winfo_ismapped()
        assert top_row.cget("style") == "TNotebook"
        assert bottom_row.cget("style") == dim_style
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_click_on_dimmed_rows_and_tab_traversal_across_rows(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        _top_row, bottom_row = app.notebook.rows

        # The bottom row's natively selected tab is Conditions while Sources
        # is active; clicking that already-selected tab must activate it even
        # though no <<NotebookTabChanged>> event fires for it.
        app.update_idletasks()
        app.update()
        assert app.notebook.select() == str(app.sources_tab)
        bottom_row.event_generate("<ButtonRelease-1>")
        app.update_idletasks()
        app.update()
        assert app.notebook.select() == str(app.conditions_tab)
        assert app.conditions_tab.winfo_ismapped()
        assert not app.sources_tab.winfo_ismapped()

        # Ctrl+Tab cycles across the row boundary: top row, then bottom row.
        app.notebook.select(app.rotation_tab)
        app.update()
        app.notebook.focus_force()
        app.update()
        for expected in (app.conditions_tab, app.excluded_tab):
            app.event_generate("<Control-Tab>")
            app.update()
            assert app.notebook.select() == str(expected)
        # Simulate the physical Shift+Tab: X11 delivers it as ISO_Left_Tab
        # with Shift|Control state (0x5).
        app.event_generate("<Key>", keysym="Tab", state=5)
        app.update()
        assert app.notebook.select() == str(app.conditions_tab)
    finally:
        app.destroy()
        del app
        gc.collect()


_TRAVERSABLE_CLASSES = (
    "TEntry",
    "TCombobox",
    "TButton",
    "TCheckbutton",
    "TRadiobutton",
    "TSpinbox",
    "Treeview",
    "Listbox",
    "Scale",
    "OptionMenu",
)


def _control_is_disabled(widget):
    try:
        return "disabled" in str(widget.state())
    except Exception:
        pass
    try:
        return str(widget.cget("state")) == "disabled"
    except Exception:
        return False


def _traversabel_descendants(widget, found=None):
    if found is None:
        found = {}
    for child in widget.winfo_children():
        if (
            child.winfo_class() in _TRAVERSABLE_CLASSES
            and child.winfo_ismapped()
            and not _control_is_disabled(child)
        ):
            found[str(child)] = child
        _traversabel_descendants(child, found)
    return found


_INPUT_WIDGET_CLASSES = ("TEntry", "TCombobox", "TSpinbox", "Scale", "OptionMenu")


def _label_text(widget):
    try:
        return str(widget.cget("text")).strip()
    except Exception:
        return ""


def _has_screen_reader_label(widget):
    """Whether assistive technology can announce a name for this input.

    Tk has no explicit label association: a screen reader (Orca via
    AT-SPI) reads the text near the widget in reading order. In this app
    that means a label in the input's own container, or one level up: a
    plain label with text, or a check/radio button whose text ends in a
    colon (the input holds that condition's value).
    """
    toplevel = widget.winfo_toplevel()
    containers = []
    for candidate in (widget.master, getattr(widget.master, "master", None)):
        if candidate is not None and candidate.winfo_toplevel() is toplevel:
            containers.append(candidate)
    for container in containers:
        for child in container.winfo_children():
            cls = child.winfo_class()
            if cls == "TLabel" and _label_text(child):
                return True
            if cls in ("TCheckbutton", "TRadiobutton") and _label_text(child).endswith(":"):
                return True
    return False


def _unlabeled_inputs(root, found=None):
    """Input controls under root that a screen reader would announce unnamed."""
    if found is None:
        found = {}
    if root.winfo_class() in _INPUT_WIDGET_CLASSES and not _has_screen_reader_label(root):
        found[str(root)] = root
    for child in root.winfo_children():
        _unlabeled_inputs(child, found)
    return found


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_ctrl_tab_switches_pages_from_any_focus_location(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        top_row, bottom_row = app.notebook.rows
        # The page switch must work from wherever the keyboard focus is:
        # a page control, an inner row notebook (the state right after a
        # tab click), the two-row frame, or the window itself.
        focus_targets = (
            app.min_image_size_entry,
            app.web_reveal_button,
            top_row,
            bottom_row,
            app.notebook,
            app,
        )
        for target in focus_targets:
            app.notebook.select(app.sources_tab)
            app.update_idletasks()
            app.update()
            target.focus_set()
            app.update()
            app.event_generate("<Control-Tab>")
            app.update()
            assert app.notebook.select() == str(app.layout_tab), (
                f"Ctrl+Tab from {target!r} did not advance exactly one page"
            )
            # Physical Shift+Tab: X11 delivers it as ISO_Left_Tab with
            # Shift|Control state (0x5).
            app.notebook.select(app.layout_tab)
            app.update_idletasks()
            app.update()
            target.focus_set()
            app.update()
            app.event_generate("<Key>", keysym="Tab", state=5)
            app.update()
            assert app.notebook.select() == str(app.sources_tab), (
                f"Ctrl+Shift+Tab from {target!r} did not go back one page"
            )
    finally:
        app.destroy()
        del app
        gc.collect()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_tab_traversal_reaches_every_enabled_control_on_every_page(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        pages = (
            ("sources", app.sources_tab),
            ("layout", app.layout_tab),
            ("overlays", app.overlays_tab),
            ("rotation", app.rotation_tab),
            ("conditions", app.conditions_tab),
            ("excluded", app.excluded_tab),
            ("collections", app.collections_tab),
            ("storage", app.storage_tab),
            ("about", app.about_tab),
        )
        for name, page in pages:
            app.notebook.select(page)
            app.update_idletasks()
            app.update()
            expected = _traversabel_descendants(page)
            page.focus_set()
            app.update()
            chain = []
            closed = False
            for _ in range(80):
                app.event_generate("<Tab>", when="now")
                app.update_idletasks()
                app.update()
                focused = app.focus_get()
                if focused is None:
                    break
                key = str(focused)
                if not chain:
                    chain.append(key)
                    continue
                if key == chain[0]:
                    closed = True
                    break
                if key in chain:
                    break
                chain.append(key)
            assert closed, f"the Tab cycle on the {name} page did not close after 80 steps"
            visited = set(chain)
            missing = []
            for path, widget in expected.items():
                if path in visited:
                    continue
                try:
                    label = str(widget.cget("text"))[:32]
                except Exception:
                    label = ""
                missing.append(f"{widget.winfo_class()} {label!r} {path}")
            assert not missing, f"Tab traversal on the {name} page never reaches: {missing}"
    finally:
        app.destroy()
        del app
        gc.collect()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_every_settings_input_has_a_screen_reader_label(monkeypatch, tmp_path):
    """Every input field in the Settings window carries meaning for assistive technology.

    Roadmap increment 6 (responsive and accessible polish): a screen
    reader announces a Tk input by the text near it, so every input on
    every page and layout panel — plus the persistent profile strip and
    footer — needs a label in its own or parent container.
    """
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        # All layout panels coexist in the widget tree (hidden until
        # selected), so one structural walk per page covers every panel.
        pages = (
            app.sources_tab,
            app.layout_tab,
            app.overlays_tab,
            app.rotation_tab,
            app.conditions_tab,
            app.excluded_tab,
            app.collections_tab,
            app.storage_tab,
            app.about_tab,
        )
        violations = {}
        for page in pages:
            violations.update(_unlabeled_inputs(page))
        # The profile strip and the footer share one persistent frame.
        violations.update(_unlabeled_inputs(app.profile_context_frame))
        assert not violations, "inputs without a screen-reader label: " + ", ".join(
            f"{w.winfo_class()} {path}" for path, w in violations.items()
        )

        # The two fields that were bare before 0.2.66: the URL entry now
        # has its own "URL:" label, and the night window reads
        # "from HH:MM to HH:MM".
        url_row = app.web_url_entry.master
        assert any(
            child.winfo_class() == "TLabel" and _label_text(child) == "URL:"
            for child in url_row.winfo_children()
        )
        night_row = app.night_start_entry.master
        night_labels = [
            _label_text(child) for child in night_row.winfo_children() if child.winfo_class() == "TLabel"
        ]
        assert "from" in night_labels and "to" in night_labels
    finally:
        app.destroy()
        del app
        gc.collect()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_web_source_dialogs_label_every_input(monkeypatch, tmp_path):
    """The five web-source dialogs must label every input the same way."""
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    # Keep the dialogs open so the test can walk them; wait_window would
    # block until a user clicks, and no test user will.
    monkeypatch.setattr(tk.Toplevel, "wait_window", lambda self: None)
    app = settings_ui.SettingsApp()
    try:
        # The keyed providers point at the key field instead of opening
        # a dialog unless a key is stored.
        for key_var in (
            app.pixabay_api_key_var,
            app.unsplash_api_key_var,
            app.flickr_api_key_var,
            app.immich_api_key_var,
        ):
            key_var.set("dialog-label-probe-key")
        openers = (
            ("Wallhaven", app._add_wallhaven_search),
            ("Pixabay", app._add_pixabay_search),
            ("Unsplash", app._add_unsplash_search),
            ("Flickr", app._add_flickr_search),
            ("Immich", app._add_immich_search),
        )
        for name, opener in openers:
            opener()
            app.update_idletasks()
            app.update()
            dialogs = [toplevel for toplevel in app.winfo_children() if isinstance(toplevel, tk.Toplevel)]
            assert len(dialogs) == 1, f"{name}: expected exactly one open dialog, found {len(dialogs)}"
            dialog = dialogs[0]
            violations = _unlabeled_inputs(dialog)
            assert not violations, (
                f"{name} dialog inputs without a screen-reader label: "
                + ", ".join(f"{w.winfo_class()} {path}" for path, w in violations.items())
            )
            try:
                dialog.grab_release()
            except tk.TclError:
                pass
            dialog.destroy()
            app.update_idletasks()
            app.update()
    finally:
        app.destroy()
        del app
        gc.collect()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_every_tab_still_opens_its_page(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        pages = [
            app.sources_tab,
            app.layout_tab,
            app.overlays_tab,
            app.rotation_tab,
            app.conditions_tab,
            app.excluded_tab,
            app.collections_tab,
            app.storage_tab,
            app.about_tab,
        ]
        for page in pages:
            app.notebook.select(page)
            app.update_idletasks()
            app.update()
            assert app.notebook.select() == str(page)
            assert page.winfo_ismapped()
            for other in pages:
                if other is not page:
                    assert not other.winfo_ismapped()
    finally:
        app.destroy()


def _find_widgets(window, widget_type):
    """Collect all descendants (and self) of ``window`` of ``widget_type``."""

    found = []
    if isinstance(window, widget_type):
        found.append(window)
    for child in window.winfo_children():
        found.extend(_find_widgets(child, widget_type))
    return found


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_help_button_opens_context_sensitive_single_instance_help_window(monkeypatch, tmp_path):
    from mint_background_switcher.help_topics import get_topic, list_topics

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        assert app._help_window is None
        # On the rotation page, help must open on the rotation topic.
        app.notebook.select(app.rotation_tab)
        app.update_idletasks()
        app.help_button.invoke()
        app.update_idletasks()
        window = app._help_window
        assert window is not None
        assert window.winfo_exists()
        assert "Help" in window.title()

        combo = _find_widgets(window, settings_ui.ttk.Combobox)[0]
        text = _find_widgets(window, tk.Text)[0]
        rotation_topic = get_topic("rotation")
        assert rotation_topic is not None
        assert combo.get() == rotation_topic.title
        assert rotation_topic.body in text.get("1.0", "end-1c")
        assert len(list_topics()) == len(combo["values"])

        # Switching tabs and re-invoking must lift the same window, not stack.
        app.notebook.select(app.sources_tab)
        app.update_idletasks()
        app.help_button.invoke()
        app.update_idletasks()
        assert app._help_window is window

        # An explicit topic override opens the requested topic directly.
        close = next(b for b in _find_widgets(window, settings_ui.ttk.Button) if b["text"] == "Close")
        close.invoke()
        app.update_idletasks()
        assert app._help_window is None
        app._show_help("black-screen")
        app.update_idletasks()
        window2 = app._help_window
        assert window2 is not None
        black_topic = get_topic("black-screen")
        assert black_topic is not None
        combo2 = _find_widgets(window2, settings_ui.ttk.Combobox)[0]
        text2 = _find_widgets(window2, tk.Text)[0]
        assert combo2.get() == black_topic.title
        assert black_topic.body in text2.get("1.0", "end-1c")
        # Close the help window before tearing the main window down.
        close2 = next(b for b in _find_widgets(window2, settings_ui.ttk.Button) if b["text"] == "Close")
        close2.invoke()
        app.update_idletasks()
        assert app._help_window is None
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_diagnostics_button_generates_read_only_report_window(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        assert app._diagnostics_window is None
        assert not app._diagnostics_busy
        app.notebook.select(app.about_tab)
        app.update_idletasks()
        app.diagnostics_button.invoke()
        _pump_until(app, lambda: app._diagnostics_window is not None, timeout=10)
        _pump_until(app, lambda: not app._diagnostics_busy, timeout=10)
        window = app._diagnostics_window
        assert window is not None
        assert window.winfo_exists()
        assert "Diagnostics" in window.title()
        assert app.status_var.get() == "Diagnostics report ready."
        assert app.diagnostics_button.instate(["!disabled"])

        view = app._diagnostics_text_view
        assert view is not None
        text = view.get("1.0", "end-1c")
        assert text.startswith("Mint Background Switcher diagnostics")
        assert "Product" in text and "Desktop" in text and "Profiles" in text
        assert "did not change any settings or state" in text

        # Re-generating must reuse the same window and replace its content.
        app.diagnostics_button.invoke()
        _pump_until(app, lambda: not app._diagnostics_busy, timeout=10)
        again = app._diagnostics_window
        assert again is window
        assert window.winfo_exists()

        # Copy/Save must act on the latest generation, not the window's
        # first one: replace the content with a distinguishable report.
        latest = app._diagnostics_report
        assert latest is not None
        replaced = {
            **latest,
            "product": {**latest["product"], "version": "9.9.9-diagnostics-test"},
        }
        app._show_diagnostics_report(replaced)
        assert app._diagnostics_report is replaced
        current_view = app._diagnostics_text_view
        assert current_view is not None
        assert "9.9.9-diagnostics-test" in current_view.get("1.0", "end-1c")
        copy = next(b for b in _find_widgets(window, settings_ui.ttk.Button) if b["text"] == "Copy Report")
        copy.invoke()
        for _ in range(10):
            window.update()
        assert "9.9.9-diagnostics-test" in window.clipboard_get()

        # Close button and WM delete both clear the single-instance slot.
        close = next(b for b in _find_widgets(window, settings_ui.ttk.Button) if b["text"] == "Close")
        close.invoke()
        app.update_idletasks()
        assert app._diagnostics_window is None
        assert not window.winfo_exists()

        app.diagnostics_button.invoke()
        _pump_until(app, lambda: app._diagnostics_window is not None, timeout=10)
        _pump_until(app, lambda: not app._diagnostics_busy, timeout=10)
        second = app._diagnostics_window
        assert second is not None
        assert second is not window
        assert second.winfo_exists()
        # Destroying the Toplevel directly leaves the slot stale; the next
        # generation must still work and replace the dead window.
        second.destroy()
        app.update_idletasks()
        app.diagnostics_button.invoke()
        _pump_until(
            app,
            lambda: app._diagnostics_window is not None and app._diagnostics_window.winfo_exists(),
            timeout=10,
        )
        _pump_until(app, lambda: not app._diagnostics_busy, timeout=10)
        revived = app._diagnostics_window
        assert revived is not None
        assert revived is not second
        assert revived.winfo_exists()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_first_run_status_hint_shows_without_config_and_clears_after_close(monkeypatch, tmp_path):
    from mint_background_switcher.state import is_first_run, load_state

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    assert is_first_run() is True
    app = settings_ui.SettingsApp()
    try:
        assert "First time?" in app.status_var.get()
    finally:
        # Closing Settings without unsaved changes records the first run.
        app._request_close()
    assert load_state().first_run_seen is True
    assert is_first_run() is False


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_no_first_run_hint_when_a_config_already_exists(monkeypatch, tmp_path):
    from mint_background_switcher.config import load_config
    from mint_background_switcher.state import is_first_run

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    load_config()  # creates the config file: this machine is not first-run
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    assert is_first_run() is False
    app = settings_ui.SettingsApp()
    try:
        assert "First time?" not in app.status_var.get()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_layout_workspace_tracks_profile_loading_and_pending_layout_changes(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.config_data.profiles["Prints"] = settings_ui.Profile(
            name="Prints",
            mode="polaroid",
            polaroid_count=9,
            polaroid_span=True,
            polaroid_spacing=0.25,
            polaroid_overlap=0.5,
        )
        app.profile_var.set("Prints")
        app.notebook.select(app.layout_tab)
        app._load_profile("Prints")
        app.update_idletasks()
        app.update()

        assert app.mode_var.get() == "polaroid"
        assert app.profile_scope_var.get() == "Profile settings for “Prints”"
        assert app.collections_profile_scope_var.get() == (
            "Optional source setup targets the selected profile: “Prints”."
        )
        assert app.layout_description_var.get() == settings_ui.LAYOUT_DESCRIPTIONS["polaroid"]
        assert app.layout_panels["polaroid"].winfo_ismapped()
        assert app.polaroid_options.winfo_ismapped()
        assert app.polaroid_count_var.get() == 9
        assert app.polaroid_span_var.get() is True
        assert app.polaroid_spacing_var.get() == 25
        assert app.polaroid_overlap_var.get() == 50

        app.mode_var.set("postcard")
        app.update_idletasks()
        app.update()
        assert app.layout_description_var.get() == settings_ui.LAYOUT_DESCRIPTIONS["postcard"]
        assert [
            name for name, panel in app.layout_panels.items() if panel.winfo_ismapped()
        ] == ["postcard"]
        assert app.notebook.select() == str(app.layout_tab)
    finally:
        app.destroy()


def test_open_picture_uses_default_desktop_opener_without_a_shell(monkeypatch, tmp_path):
    picture = tmp_path / "picture with spaces.png"
    picture.write_bytes(b"picture")
    calls = []
    monkeypatch.setattr(settings_ui.shutil, "which", lambda command: "/usr/bin/xdg-open" if command == "xdg-open" else None)

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(wait=lambda *, timeout: calls.append(("wait", timeout)) or 0)

    monkeypatch.setattr(settings_ui.subprocess, "Popen", fake_popen)

    opened = settings_ui._open_picture(picture)

    assert opened == picture.resolve()
    assert calls[0][0] == ["/usr/bin/xdg-open", str(picture.resolve())]
    assert calls[0][1]["shell"] is False
    assert calls[0][1]["close_fds"] is True
    assert calls[0][1]["start_new_session"] is True
    assert calls[0][1]["stdin"] is settings_ui.subprocess.DEVNULL
    assert calls[0][1]["stdout"] is settings_ui.subprocess.DEVNULL
    assert calls[0][1]["stderr"] is settings_ui.subprocess.DEVNULL
    assert calls[1] == ("wait", 5.0)


def test_open_containing_folder_uses_default_desktop_opener_without_a_shell(monkeypatch, tmp_path):
    folder = tmp_path / "folder with spaces"
    folder.mkdir()
    picture = folder / "picture.png"
    picture.write_bytes(b"picture")
    calls = []
    monkeypatch.setattr(settings_ui.shutil, "which", lambda command: "/usr/bin/xdg-open" if command == "xdg-open" else None)

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(wait=lambda *, timeout: calls.append(("wait", timeout)) or 0)

    monkeypatch.setattr(settings_ui.subprocess, "Popen", fake_popen)

    opened = settings_ui._open_containing_folder(picture)

    assert opened == folder.resolve()
    assert calls[0][0] == ["/usr/bin/xdg-open", str(folder.resolve())]
    assert calls[0][1]["shell"] is False
    assert calls[0][1]["close_fds"] is True
    assert calls[0][1]["start_new_session"] is True
    assert calls[0][1]["stdin"] is settings_ui.subprocess.DEVNULL
    assert calls[0][1]["stdout"] is settings_ui.subprocess.DEVNULL
    assert calls[0][1]["stderr"] is settings_ui.subprocess.DEVNULL
    assert calls[1] == ("wait", 5.0)


def test_open_picture_rejects_a_missing_source_before_launch(monkeypatch, tmp_path):
    monkeypatch.setattr(
        settings_ui.subprocess,
        "Popen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("missing source must not launch")),
    )

    with pytest.raises(FileNotFoundError, match="Current source picture is missing"):
        settings_ui._open_picture(tmp_path / "missing.png")


def test_open_containing_folder_rejects_a_missing_source_before_launch(monkeypatch, tmp_path):
    monkeypatch.setattr(
        settings_ui.subprocess,
        "Popen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("missing source must not launch")),
    )

    with pytest.raises(FileNotFoundError, match="Current source picture is missing"):
        settings_ui._open_containing_folder(tmp_path / "missing.png")


def test_open_picture_reports_when_desktop_opener_is_unavailable(monkeypatch, tmp_path):
    picture = tmp_path / "picture.png"
    picture.write_bytes(b"picture")
    monkeypatch.setattr(settings_ui.shutil, "which", lambda _command: None)

    with pytest.raises(RuntimeError, match="install xdg-utils"):
        settings_ui._open_picture(picture)


def test_open_picture_reports_a_nonzero_desktop_opener_exit(monkeypatch, tmp_path):
    picture = tmp_path / "picture.png"
    picture.write_bytes(b"picture")
    monkeypatch.setattr(settings_ui.shutil, "which", lambda _command: "/usr/bin/xdg-open")
    monkeypatch.setattr(
        settings_ui.subprocess,
        "Popen",
        lambda *_args, **_kwargs: SimpleNamespace(wait=lambda *, timeout: 3),
    )

    with pytest.raises(RuntimeError, match=r"exit status 3.*default image application"):
        settings_ui._open_picture(picture)


def test_open_containing_folder_reports_a_nonzero_desktop_opener_exit(monkeypatch, tmp_path):
    picture = tmp_path / "picture.png"
    picture.write_bytes(b"picture")
    monkeypatch.setattr(settings_ui.shutil, "which", lambda _command: "/usr/bin/xdg-open")
    monkeypatch.setattr(
        settings_ui.subprocess,
        "Popen",
        lambda *_args, **_kwargs: SimpleNamespace(wait=lambda *, timeout: 4),
    )

    with pytest.raises(RuntimeError, match=r"exit status 4.*desktop file manager"):
        settings_ui._open_containing_folder(picture)


def test_open_picture_accepts_a_long_running_desktop_handoff(monkeypatch, tmp_path):
    picture = tmp_path / "picture.png"
    picture.write_bytes(b"picture")
    monkeypatch.setattr(settings_ui.shutil, "which", lambda _command: "/usr/bin/xdg-open")

    def wait(*, timeout):
        raise settings_ui.subprocess.TimeoutExpired("/usr/bin/xdg-open", timeout)

    monkeypatch.setattr(
        settings_ui.subprocess,
        "Popen",
        lambda *_args, **_kwargs: SimpleNamespace(wait=wait),
    )

    assert settings_ui._open_picture(picture) == picture.resolve()


def test_view_current_pictures_reports_when_no_sources_are_recorded(monkeypatch):
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_any_worker_busy", lambda: False)
    setattr(dummy, "_optional_attr", lambda _name, default=None: default)
    setattr(dummy, "status_var", _Var("Ready."))
    monkeypatch.setattr(settings_ui, "current_source_images", lambda: [])
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must be non-modal")),
    )

    settings_ui.SettingsApp._view_current_pictures(dummy)

    assert dummy.status_var.get() == (
        "No source pictures are recorded for the current wallpaper. "
        "Choose Save & Apply Now first."
    )


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_view_current_pictures_is_visible_refreshes_and_opens_selected_source(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    sources = [first, second]
    monkeypatch.setattr(settings_ui, "current_source_images", lambda: list(sources))
    opened = []
    opened_folders = []
    opener_threads = []
    folder_opener_threads = []
    errors = []

    def fake_open(path):
        opener_threads.append(threading.get_ident())
        opened.append(path)
        return path

    def fake_open_folder(path):
        folder_opener_threads.append(threading.get_ident())
        opened_folders.append(path)
        return path.parent

    monkeypatch.setattr(settings_ui, "_open_picture", fake_open)
    monkeypatch.setattr(settings_ui, "_open_containing_folder", fake_open_folder)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message, kwargs)),
    )
    app = settings_ui.SettingsApp()
    main_thread = threading.get_ident()
    try:
        app.update_idletasks()
        app.update()

        def descendant_texts(widget):
            texts = []
            for child in widget.winfo_children():
                try:
                    text = child.cget("text")
                except settings_ui.tk.TclError:
                    text = ""
                if text:
                    texts.append(str(text))
                texts.extend(descendant_texts(child))
            return texts

        assert app.current_pictures_button.winfo_ismapped()
        assert app.current_pictures_button.winfo_width() > 1
        assert (
            app.current_pictures_button.winfo_x() + app.current_pictures_button.winfo_width()
            <= app.current_pictures_button.master.winfo_width()
        )
        assert app.title() == f"{settings_ui.APP_NAME} Settings — {settings_ui.__version__}"
        assert f"v{settings_ui.__version__}" in descendant_texts(app)

        app.current_pictures_button.invoke()
        app.update_idletasks()
        app.update()
        assert app._current_pictures_window is not None
        assert app._current_pictures_window.winfo_ismapped()
        assert app._current_pictures_window.winfo_width() <= app.winfo_screenwidth()
        assert app._current_pictures_window.winfo_height() <= app.winfo_screenheight()
        assert app.current_pictures_list.winfo_ismapped()
        assert app.open_picture_button.winfo_ismapped()
        assert app.open_picture_folder_button.winfo_ismapped()
        assert app.open_picture_folder_button.winfo_width() > 1
        assert app.current_pictures_list.get(0, settings_ui.tk.END) == (str(first), str(second))

        app.current_pictures_list.selection_clear(0, settings_ui.tk.END)
        app.current_pictures_list.selection_set(1)
        app.open_picture_folder_button.invoke()
        _pump_until(
            app,
            lambda: opened_folders == [second]
            and "folder containing" in app.current_picture_status_var.get().lower(),
        )
        assert folder_opener_threads and folder_opener_threads[-1] != main_thread

        app.open_picture_button.invoke()
        _pump_until(app, lambda: opened == [second] and second.name in app.current_picture_status_var.get())
        assert opener_threads and opener_threads[-1] != main_thread

        sources[:] = [first]
        app.current_pictures_button.invoke()
        app.update_idletasks()
        app.update()
        assert app.current_pictures_list.get(0, settings_ui.tk.END) == (str(first),)
        assert "source list was refreshed" in app.current_picture_status_var.get()

        sources[:] = [second]
        app.open_picture_button.invoke()
        app.update_idletasks()
        app.update()
        assert opened == [second]
        assert app.current_pictures_list.get(0, settings_ui.tk.END) == (str(second),)
        assert "source list was refreshed" in app.current_picture_status_var.get()
        app.open_picture_button.invoke()
        _pump_until(
            app,
            lambda: opened == [second, second] and app.open_picture_button.instate(["!disabled"]),
        )

        monkeypatch.setattr(
            settings_ui,
            "_open_containing_folder",
            lambda _path: (_ for _ in ()).throw(RuntimeError("file manager failed")),
        )
        app.open_picture_folder_button.invoke()
        _pump_until(app, lambda: len(errors) == 1)
        assert errors[-1][0] == "Open folder failed"
        assert errors[-1][1] == "file manager failed"
        assert errors[-1][2]["parent"] is app._current_pictures_window

        monkeypatch.setattr(
            settings_ui,
            "_open_picture",
            lambda _path: (_ for _ in ()).throw(RuntimeError("viewer failed")),
        )
        app.open_picture_button.invoke()
        _pump_until(app, lambda: len(errors) == 2)
        assert errors[-1][0] == "Open picture failed"
        assert errors[-1][1] == "viewer failed"
        assert errors[-1][2]["parent"] is app._current_pictures_window
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_current_pictures_clear_background_applies_chosen_color(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    first = tmp_path / "first.png"
    first.write_bytes(b"first")
    monkeypatch.setattr(settings_ui, "current_source_images", lambda: [first])
    clear_calls = []
    success_messages = []
    error_messages = []

    def fake_clear_background(profile, *, color="black", dry_run=False):
        clear_calls.append((profile, color, dry_run, threading.get_ident()))
        return None
    monkeypatch.setattr(
        settings_ui.colorchooser, "askcolor", lambda **_k: ((18, 52, 86), "#123456")
    )
    monkeypatch.setattr(settings_ui, "clear_background", fake_clear_background)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **_k: success_messages.append((title, message)),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **_k: error_messages.append((title, message)),
    )
    app = settings_ui.SettingsApp()
    main_thread = threading.get_ident()
    try:
        app.update_idletasks()
        app.update()
        app.current_pictures_button.invoke()
        app.update_idletasks()
        app.update()
        assert app.clear_background_button.winfo_ismapped()
        assert app.clear_background_button.winfo_width() > 1

        app.clear_background_button.invoke()
        _pump_until(
            app,
            lambda: len(clear_calls) == 1
            and "Background set to solid #123456" in app.current_picture_status_var.get(),
        )
        profile, color, dry_run, worker_thread = clear_calls[0]
        assert profile and color == "#123456" and dry_run is False
        # The apply ran off the Tk main thread so the UI stays responsive.
        assert worker_thread != main_thread
        # Success feedback surfaced, not an error.
        assert any("cleared" in title.lower() for title, _ in success_messages)
        assert not error_messages
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_current_pictures_clear_background_cancel_and_error(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    first = tmp_path / "first.png"
    first.write_bytes(b"first")
    monkeypatch.setattr(settings_ui, "current_source_images", lambda: [first])
    clear_calls = []
    error_messages = []

    def fake_clear_background(profile, *, color="black", dry_run=False):
        raise RuntimeError("desktop rejected the color")

    # First cancel the picker (no color chosen) -> no clear attempted.
    monkeypatch.setattr(settings_ui.colorchooser, "askcolor", lambda **_k: (None, None))
    monkeypatch.setattr(settings_ui, "clear_background", fake_clear_background)
    monkeypatch.setattr(
        settings_ui.messagebox, "showinfo", lambda *a, **k: None
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **_k: error_messages.append((title, message)),
    )
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.current_pictures_button.invoke()
        app.update_idletasks()
        app.update()

        # Cancel: the color dialog returns no color, so nothing is applied.
        app.clear_background_button.invoke()
        app.update()
        app.update()
        assert clear_calls == []

        # Now a color is chosen but the apply fails -> error feedback.
        monkeypatch.setattr(settings_ui.colorchooser, "askcolor", lambda **_k: ((0, 0, 0), "#000000"))
        app.clear_background_button.invoke()
        _pump_until(app, lambda: len(error_messages) == 1)
        assert error_messages[-1] == ("Clear background failed", "desktop rejected the color")
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_effect_menu_exposes_vignette_and_is_visible(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        messages = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )

        assert "vignette" in labels
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("vignette"))
        assert app.effect_var.get() == "vignette"
        assert app._save_current() is True
        assert saved_effects == ["vignette"]
        assert app.status_var.get() == "Saved profile 'Default'."
        assert messages == []
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_effect_menu_exposes_calendar_and_applies_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="/tmp/calendar-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )

        assert "calendar" in labels
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("calendar"))
        assert app.effect_var.get() == "calendar"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["calendar"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_effect_menu_exposes_invert_and_applies_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="invert-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "invert" in labels
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("invert"))
        assert app.effect_var.get() == "invert"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["invert"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(RuntimeError("invert preview failed")),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["invert", "invert"]
        assert errors == [("Apply failed", "invert preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb"
)
def test_settings_effect_menu_exposes_desaturate_and_applies_selection(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: (
                applied_profiles.append(profile)
                or SimpleNamespace(wallpaper="desaturate-preview.png")
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "desaturate" in labels
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("desaturate"))
        assert app.effect_var.get() == "desaturate"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["desaturate"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("desaturate preview failed")
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["desaturate", "desaturate"]
        assert errors == [("Apply failed", "desaturate preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb"
)
def test_settings_effect_menu_exposes_saturate_and_applies_selection(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: (
                applied_profiles.append(profile)
                or SimpleNamespace(wallpaper="saturate-preview.png")
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "saturate" in labels
        assert str(app.effect_menu).startswith(str(app.layout_tab))
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("saturate"))
        assert app.effect_var.get() == "saturate"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["saturate"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("saturate preview failed")
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["saturate", "saturate"]
        assert errors == [("Apply failed", "saturate preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb"
)
def test_settings_effect_menu_exposes_contrast_and_applies_selection(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: (
                applied_profiles.append(profile)
                or SimpleNamespace(wallpaper="contrast-preview.png")
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "contrast" in labels
        assert str(app.effect_menu).startswith(str(app.layout_tab))
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("contrast"))
        assert app.effect_var.get() == "contrast"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["contrast"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("contrast preview failed")
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["contrast", "contrast"]
        assert errors == [("Apply failed", "contrast preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb"
)
def test_settings_effect_menu_exposes_brighten_and_applies_selection(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", list)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: (
                applied_profiles.append(profile)
                or SimpleNamespace(wallpaper="brighten-preview.png")
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "brighten" in labels
        assert str(app.effect_menu).startswith(str(app.layout_tab))
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("brighten"))
        assert app.effect_var.get() == "brighten"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["brighten"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("brighten preview failed")
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["brighten", "brighten"]
        assert errors == [("Apply failed", "brighten preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb"
)
def test_settings_effect_menu_exposes_darken_and_applies_selection(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", list)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: (
                applied_profiles.append(profile)
                or SimpleNamespace(wallpaper="darken-preview.png")
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "darken" in labels
        assert str(app.effect_menu).startswith(str(app.layout_tab))
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("darken"))
        assert app.effect_var.get() == "darken"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["darken"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("darken preview failed")
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["darken", "darken"]
        assert errors == [("Apply failed", "darken preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb"
)
def test_settings_effect_menu_exposes_random_and_applies_selection(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.effect_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_effects = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_effects.append(config.get_profile("Default").effect),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: (
                applied_profiles.append(profile)
                or SimpleNamespace(wallpaper="random-preview.png")
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "random" in labels
        assert str(app.effect_menu).startswith(str(app.layout_tab))
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.effect_menu.winfo_ismapped()
        assert app.effect_menu.winfo_width() > 1
        menu.invoke(labels.index("random"))
        assert app.effect_var.get() == "random"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["random"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("random preview failed")
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_effects == ["random", "random"]
        assert errors == [("Apply failed", "random preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb"
)
def test_settings_letterbox_menu_exposes_blurred_edges_and_applies_selection(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.bar_color_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_styles = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_styles.append(config.get_profile("Default").bar_color),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="/tmp/blurred-edges-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert labels == ["black", "auto", "blurred"]
        assert str(app.bar_color_menu).startswith(str(app.layout_tab))
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.bar_color_menu.winfo_ismapped()
        assert app.bar_color_menu.winfo_width() > 1
        assert app.bar_color_help.winfo_ismapped()
        assert "whole picture visible" in app.bar_color_help.cget("text")
        assert (
            app.bar_color_help.winfo_rootx() + app.bar_color_help.winfo_width()
            <= app.bar_color_help.master.winfo_rootx() + app.bar_color_help.master.winfo_width()
        )
        menu.invoke(labels.index("blurred"))
        assert app.bar_color_var.get() == "blurred"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_styles == ["blurred"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("blurred edges preview failed")
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_styles == ["blurred", "blurred"]
        assert errors == [("Apply failed", "blurred edges preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_fit_mode_menu_exposes_all_modes_and_applies_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.fit_mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_fit_modes = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_fit_modes.append(config.get_profile("Default").fit_mode),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="/tmp/fit-mode-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert labels == [
            "Fit with bars",
            "Center (border color)",
            "Scale to fit",
            "Stretch",
            "Scale and crop (overscale)",
            "Scale and blur edges",
        ]
        # Default keeps the historical fit-with-bars behavior.
        assert app.fit_mode_var.get() == "Fit with bars"
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        app.update()
        assert app.fit_mode_menu.winfo_ismapped()
        assert app.fit_mode_menu.winfo_width() > 1

        menu.invoke(labels.index("Scale and crop (overscale)"))
        assert app.fit_mode_var.get() == "Scale and crop (overscale)"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_fit_modes == ["scale_and_crop"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"
        assert not errors

        # A persisted fit mode is restored into the menu on reload.
        from mint_background_switcher import config as mbs_config

        cfg = mbs_config.load_config()
        cfg.get_profile("Default").fit_mode = "scale_and_blur"
        mbs_config.save_config(cfg)
        app.config_data = mbs_config.load_config()
        app._load_profile("Default")
        app.update_idletasks()
        app.update()
        assert app.fit_mode_var.get() == "Scale and blur edges"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_mode_menu_exposes_montage_and_applies_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_modes = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_modes.append(config.get_profile("Default").mode),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="/tmp/montage-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "montage" in labels
        assert app.mode_menu.winfo_ismapped()
        assert app.mode_menu.winfo_width() > 1
        menu.invoke(labels.index("montage"))
        assert app.mode_var.get() == "montage"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["montage"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(RuntimeError("preview failed")),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["montage", "montage"]
        assert errors == [("Apply failed", "preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_black_screen_worker_keeps_tk_responsive_and_reports_on_tk_thread(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    release = threading.Event()
    try:
        monkeypatch.setattr(app, "_save_current", lambda show_success=True: True)
        started = threading.Event()
        worker_threads = []
        messages = []
        errors = []
        main_thread = threading.get_ident()

        def delayed_black(_profile, *, cancelled):
            worker_threads.append(threading.get_ident())
            started.set()
            while not release.wait(0.01):
                if cancelled():
                    raise settings_ui.SwitchCancelled("cancelled")
            return SimpleNamespace(wallpaper="/tmp/black.png")

        monkeypatch.setattr(settings_ui, "black_screen", delayed_black)
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append(
                (title, message, threading.get_ident())
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        app._black_screen()
        assert started.wait(2)
        heartbeat = []
        app.after(20, lambda: heartbeat.append(time.monotonic()))
        _pump_until(app, lambda: bool(heartbeat), timeout=1)
        assert app._apply_busy is True
        assert len(worker_threads) == 1
        assert worker_threads[0] != main_thread

        release.set()
        _pump_until(app, lambda: not app._apply_busy)
        assert errors == []
        assert messages[-1][0] == "Black screen"
        assert messages[-1][2] == main_thread
        assert app._apply_worker is None
    finally:
        release.set()
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_black_screen_close_requests_cancellation_and_joins_worker(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        monkeypatch.setattr(app, "_save_current", lambda show_success=True: True)
        started = threading.Event()
        cancellation_seen = threading.Event()
        errors = []

        def cancellable_black(_profile, *, cancelled):
            started.set()
            while True:
                if cancelled():
                    cancellation_seen.set()
                    raise settings_ui.SwitchCancelled("cancelled")
                time.sleep(0.01)

        monkeypatch.setattr(settings_ui, "black_screen", cancellable_black)
        monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        app._black_screen()
        assert started.wait(2)
        app._request_close()
        _pump_until(app, lambda: not app._apply_busy)

        assert cancellation_seen.is_set()
        assert errors == []
        assert app._apply_worker is None
        assert app.winfo_exists()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_mode_menu_exposes_collage_and_applies_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_modes = []
        applied_profiles = []
        messages = []
        errors = []
        monkeypatch.setattr(
            settings_ui,
            "save_config",
            lambda config: saved_modes.append(config.get_profile("Default").mode),
        )
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="/tmp/collage-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "collage" in labels
        assert app.mode_menu.winfo_ismapped()
        assert app.mode_menu.winfo_width() > 1
        assert app.title() == f"{settings_ui.APP_NAME} Settings — {settings_ui.__version__}"
        menu.invoke(labels.index("collage"))
        assert app.mode_var.get() == "collage"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["collage"]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        app._show_about()
        assert messages[-1][0] == f"About {settings_ui.APP_NAME}"
        assert f"Version {settings_ui.__version__}" in messages[-1][1]

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: SimpleNamespace(
                wallpaper="/tmp/collage-black-fallback.png",
                action="black-fallback",
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["collage", "collage"]
        assert messages[-1][0] == "Safe black fallback"
        assert "No usable source images" in messages[-1][1]

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(RuntimeError("collage preview failed")),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["collage", "collage", "collage"]
        assert errors == [("Apply failed", "collage preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_collage_options_are_visible_and_persist(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        menu = app.nametowidget(app.mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        menu.invoke(labels.index("collage"))
        app.update_idletasks()
        app.update()
        assert app.notebook.select() == str(app.layout_tab)
        assert app.layout_panels["collage"].winfo_ismapped()
        assert app.collage_options.winfo_ismapped()
        assert int(float(app.collage_count_spinbox.cget("from"))) == 2
        assert int(float(app.collage_count_spinbox.cget("to"))) == 40
        assert app.collage_count_label.cget("text") == "Pictures per collage:"
        assert app.collage_count_var.get() == 5
        assert app.unsaved_var.get() == "Unsaved"
        for control in (
            app.collage_count_label,
            app.collage_count_spinbox,
            app.collage_count_help,
        ):
            assert control.winfo_ismapped()
            assert control.winfo_width() >= control.winfo_reqwidth()

        app.collage_count_var.set(3)
        app.update_idletasks()
        assert app.unsaved_var.get() == "Unsaved"
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.collage_count == 3
        app._load_profile("Default")
        assert app.collage_count_var.get() == 3

        # Out-of-range spinbox values are clamped instead of failing the save.
        app.collage_count_var.set(41)
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").collage_count == 40

        # Invalid spinbox text fails the save with a friendly message instead
        # of a TclError, and still counts as an unsaved edit.
        app.collage_count_spinbox.delete(0, "end")
        app.collage_count_spinbox.insert(0, "x")
        app.update_idletasks()
        assert app.profile_is_dirty() is True
        errors = []
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )
        assert app._save_current(show_success=False) is False
        assert errors == [
            ("Save failed", "Pictures per collage must be a whole number between 2 and 40.")
        ]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_mode_menu_exposes_postcard_and_applies_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_modes = []
        saved_postcard_options = []
        applied_profiles = []
        messages = []
        errors = []

        def capture_config(config):
            profile = config.get_profile("Default")
            saved_modes.append(profile.mode)
            saved_postcard_options.append(
                (
                    profile.postcard_count,
                    profile.postcard_size,
                    profile.postcard_span,
                    profile.postcard_tilt,
                    profile.postcard_background,
                )
            )

        monkeypatch.setattr(settings_ui, "save_config", capture_config)
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="/tmp/postcard-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "postcard" in labels
        assert app.mode_menu.winfo_ismapped()
        assert app.mode_menu.winfo_width() > 1
        menu.invoke(labels.index("postcard"))
        app.update_idletasks()
        assert app.notebook.select() == str(app.layout_tab)
        assert app.layout_panels["postcard"].winfo_ismapped()
        assert app.postcard_options.winfo_ismapped()
        assert int(float(app.postcard_count_spinbox.cget("to"))) == 100
        assert app.postcard_count_label.cget("text") == "Postcard photos per screen:"
        assert app.postcard_span_checkbutton.winfo_ismapped()
        assert app.postcard_tilt_checkbutton.winfo_ismapped()
        assert app.postcard_tilt_checkbutton.cget("text") == "Randomly tilt photos"
        assert app.postcard_tilt_var.get() is True
        background_menu = app.nametowidget(app.postcard_background_menu["menu"])
        background_labels = [
            background_menu.entrycget(index, "label")
            for index in range(background_menu.index("end") + 1)
        ]
        assert background_labels == [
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
        ]
        assert app.postcard_background_menu.winfo_ismapped()
        assert app.postcard_background_help.winfo_ismapped()
        assert app.postcard_background_help.cget("text") == (
            "Textured backgrounds are generated locally—no photographic texture or download."
        )
        assert app.postcard_background_var.get() == "dark"
        app.postcard_background_var.set("watercolor paper")
        app.update_idletasks()
        options_right = app.postcard_options.winfo_rootx() + app.postcard_options.winfo_width()
        options_bottom = app.postcard_options.winfo_rooty() + app.postcard_options.winfo_height()
        for widget in (
            app.postcard_tilt_checkbutton,
            app.postcard_background_menu,
            app.postcard_background_help,
        ):
            assert widget.winfo_rootx() + widget.winfo_width() <= options_right
            assert widget.winfo_rooty() + widget.winfo_height() <= options_bottom
        app.postcard_background_var.set("dark")
        scale_style = app.postcard_size_scale.cget("style")
        assert int(float(settings_ui.ttk.Style(app).lookup(scale_style, "sliderlength"))) >= 32
        app.notebook.select(app.sources_tab)
        app.update_idletasks()
        assert app.mode_var.get() == "postcard"
        assert not app.postcard_options.winfo_ismapped()
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        assert app.postcard_options.winfo_ismapped()
        app.postcard_count_var.set(7)
        app.postcard_size_var.set(0.8)
        app.postcard_span_var.set(True)
        app.postcard_tilt_var.set(False)
        app.postcard_background_var.set("brushed metal")
        app.update_idletasks()
        assert app.postcard_count_label.cget("text") == "Postcard photos across all screens:"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["postcard"]
        assert saved_postcard_options == [(7, 0.8, True, False, "brushed metal")]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(RuntimeError("postcard preview failed")),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["postcard", "postcard"]
        assert saved_postcard_options == [
            (7, 0.8, True, False, "brushed metal"),
            (7, 0.8, True, False, "brushed metal"),
        ]
        assert errors == [("Apply failed", "postcard preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_mode_menu_exposes_polaroid_and_applies_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        saved_modes = []
        saved_polaroid_options = []
        applied_profiles = []
        messages = []
        errors = []

        def capture_config(config):
            profile = config.get_profile("Default")
            saved_modes.append(profile.mode)
            saved_polaroid_options.append(
                (
                    profile.polaroid_count,
                    profile.polaroid_size,
                    profile.polaroid_span,
                    profile.polaroid_tilt,
                    profile.polaroid_background,
                    profile.polaroid_spacing,
                    profile.polaroid_overlap,
                )
            )

        monkeypatch.setattr(settings_ui, "save_config", capture_config)
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied_profiles.append(profile)
            or SimpleNamespace(wallpaper="/tmp/polaroid-preview.png"),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kwargs: messages.append((title, message)),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showerror",
            lambda title, message, **_kwargs: errors.append((title, message)),
        )

        assert "polaroid" in labels
        tab_labels = [app.notebook.tab(tab_id, "text") for tab_id in app.notebook.tabs()]
        assert tab_labels == [
            "Sources",
            "Layout & Appearance",
            "Overlays",
            "Rotation & Shortcuts",
            "Conditions",
            "Never Show Again",
            "Public Collections",
            "Storage",
            "Updates & About",
        ]
        assert str(app.shared_sources_tree).startswith(str(app.sources_tab))
        assert str(app.monitor_assignments_tree).startswith(str(app.layout_panels["per-monitor"]))
        assert str(app.update_button).startswith(str(app.about_tab))
        assert app.mode_menu.winfo_ismapped()
        assert app.mode_menu.winfo_width() > 1
        assert app.title() == f"{settings_ui.APP_NAME} Settings — {settings_ui.__version__}"
        assert app.mode_var.get() == "shared"
        assert not app.polaroid_options.winfo_ismapped()
        menu.invoke(labels.index("polaroid"))
        app.update_idletasks()
        assert app.notebook.select() == str(app.layout_tab)
        assert app.mode_var.get() == "polaroid"
        assert app.layout_description_var.get() == settings_ui.LAYOUT_DESCRIPTIONS["polaroid"]
        assert app.layout_panels["polaroid"].winfo_ismapped()
        assert app.polaroid_options.winfo_ismapped()
        assert int(float(app.polaroid_count_spinbox.cget("to"))) == 100
        assert app.polaroid_count_label.cget("text") == "Polaroid photos per screen:"
        assert app.polaroid_span_checkbutton.winfo_ismapped()
        assert app.polaroid_tilt_checkbutton.winfo_ismapped()
        assert app.polaroid_tilt_checkbutton.cget("text") == "Randomly tilt prints"
        assert app.polaroid_tilt_var.get() is True
        assert (
            app.polaroid_tilt_checkbutton.winfo_rootx() + app.polaroid_tilt_checkbutton.winfo_width()
            <= app.polaroid_options.winfo_rootx() + app.polaroid_options.winfo_width()
        )
        assert (
            app.polaroid_tilt_checkbutton.winfo_rooty() + app.polaroid_tilt_checkbutton.winfo_height()
            <= app.polaroid_options.winfo_rooty() + app.polaroid_options.winfo_height()
        )
        background_menu = app.nametowidget(app.polaroid_background_menu["menu"])
        background_labels = [
            background_menu.entrycget(index, "label")
            for index in range(background_menu.index("end") + 1)
        ]
        assert background_labels == [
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
        ]
        assert app.polaroid_background_menu.winfo_ismapped()
        assert app.polaroid_background_help.winfo_ismapped()
        assert app.polaroid_background_help.cget("text") == (
            "Textured backgrounds are generated locally—no photographic texture or download."
        )
        assert app.polaroid_background_var.get() == "dark"
        assert app.polaroid_spacing_spinbox.winfo_ismapped()
        assert app.polaroid_overlap_spinbox.winfo_ismapped()
        assert app.polaroid_spacing_label.cget("text") == "Minimum spacing:"
        assert app.polaroid_overlap_label.cget("text") == "Maximum overlap:"
        assert app.polaroid_spacing_var.get() == 0
        assert app.polaroid_overlap_var.get() == 100
        assert int(float(app.polaroid_spacing_spinbox.cget("from"))) == 0
        assert int(float(app.polaroid_spacing_spinbox.cget("to"))) == 100
        assert int(float(app.polaroid_overlap_spinbox.cget("from"))) == 0
        assert int(float(app.polaroid_overlap_spinbox.cget("to"))) == 100
        app.polaroid_background_var.set("watercolor paper")
        app.update_idletasks()
        options_right = app.polaroid_options.winfo_rootx() + app.polaroid_options.winfo_width()
        options_bottom = app.polaroid_options.winfo_rooty() + app.polaroid_options.winfo_height()
        for widget in (
            app.polaroid_background_menu,
            app.polaroid_spacing_label,
            app.polaroid_spacing_spinbox,
            app.polaroid_overlap_label,
            app.polaroid_overlap_spinbox,
            app.polaroid_background_help,
        ):
            assert widget.winfo_rootx() + widget.winfo_width() <= options_right
            assert widget.winfo_rooty() + widget.winfo_height() <= options_bottom
        app.polaroid_background_var.set("dark")
        scale_style = app.polaroid_size_scale.cget("style")
        assert int(float(settings_ui.ttk.Style(app).lookup(scale_style, "sliderlength"))) >= 32
        app.notebook.select(app.sources_tab)
        app.update_idletasks()
        assert app.mode_var.get() == "polaroid"
        assert not app.polaroid_options.winfo_ismapped()
        app.notebook.select(app.layout_tab)
        app.update_idletasks()
        assert app.polaroid_options.winfo_ismapped()
        app.polaroid_count_var.set(7)
        app.polaroid_size_var.set(0.8)
        app.polaroid_span_var.set(True)
        app.polaroid_tilt_var.set(False)
        app.polaroid_background_var.set("watercolor paper")
        app.polaroid_spacing_var.set(25)
        app.polaroid_overlap_var.set(50)
        app.update_idletasks()
        assert app.polaroid_count_label.cget("text") == "Polaroid photos across all screens:"
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["polaroid"]
        assert saved_polaroid_options == [(7, 0.8, True, False, "watercolor paper", 0.25, 0.5)]
        assert applied_profiles == ["Default"]
        assert messages and messages[-1][0] == "Applied"

        app._show_about()
        assert messages[-1][0] == f"About {settings_ui.APP_NAME}"
        assert f"Version {settings_ui.__version__}" in messages[-1][1]

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: SimpleNamespace(
                wallpaper="/tmp/polaroid-black-fallback.png",
                action="black-fallback",
            ),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["polaroid", "polaroid"]
        assert saved_polaroid_options == [
            (7, 0.8, True, False, "watercolor paper", 0.25, 0.5),
            (7, 0.8, True, False, "watercolor paper", 0.25, 0.5),
        ]
        assert messages[-1][0] == "Safe black fallback"
        assert "No usable source images" in messages[-1][1]

        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda _profile, **_kwargs: (_ for _ in ()).throw(RuntimeError("polaroid preview failed")),
        )
        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)
        assert saved_modes == ["polaroid", "polaroid", "polaroid"]
        assert saved_polaroid_options == [
            (7, 0.8, True, False, "watercolor paper", 0.25, 0.5),
            (7, 0.8, True, False, "watercolor paper", 0.25, 0.5),
            (7, 0.8, True, False, "watercolor paper", 0.25, 0.5),
        ]
        assert errors == [("Apply failed", "polaroid preview failed")]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_polaroid_layout_limits_persist_and_reject_invalid_input(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        menu = app.nametowidget(app.mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
        menu.invoke(labels.index("polaroid"))
        app.update_idletasks()

        app.polaroid_spacing_var.set(12)
        app.polaroid_overlap_var.set(35)
        profile = app._profile_from_fields("Default")
        assert profile.polaroid_spacing == 0.12
        assert profile.polaroid_overlap == 0.35

        app.polaroid_spacing_var.set(400)  # out of range: clamped at save time
        assert app._profile_from_fields("Default").polaroid_spacing == 1.0

        app.polaroid_overlap_var.set("not a percent")
        with pytest.raises(ValueError, match="Maximum overlap must be a whole number between 0 and 100."):
            app._profile_from_fields("Default")
        app.polaroid_overlap_var.set(35)
        app.polaroid_spacing_var.set("twelve")
        with pytest.raises(ValueError, match="Minimum spacing must be a whole number between 0 and 100."):
            app._profile_from_fields("Default")
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_caption_checkbuttons_follow_mode_and_profile_fields(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        menu = app.nametowidget(app.mode_menu["menu"])
        labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]

        menu.invoke(labels.index("postcard"))
        app.update_idletasks()
        assert app.postcard_captions_checkbutton.winfo_ismapped()
        assert app.postcard_captions_checkbutton.cget("text") == "Show photo captions"
        assert app.postcard_captions_var.get() is False
        assert (
            app.postcard_captions_checkbutton.winfo_rootx() + app.postcard_captions_checkbutton.winfo_width()
            <= app.postcard_options.winfo_rootx() + app.postcard_options.winfo_width()
        )
        app.postcard_captions_var.set(True)
        profile = app._profile_from_fields("Default")
        assert profile.postcard_captions is True
        assert profile.polaroid_captions is False

        menu.invoke(labels.index("polaroid"))
        app.update_idletasks()
        assert app.polaroid_captions_checkbutton.winfo_ismapped()
        assert app.polaroid_captions_checkbutton.cget("text") == "Show photo captions"
        assert app.polaroid_captions_var.get() is False
        app.polaroid_captions_var.set(True)
        profile = app._profile_from_fields("Default")
        assert profile.polaroid_captions is True
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_loads_caption_flags_from_saved_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    saved = settings_ui.Config(
        active_profile="Default",
        profiles={
            "Default": settings_ui.Profile(
                name="Default",
                mode="postcard",
                postcard_captions=True,
                polaroid_captions=True,
            )
        },
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui, "load_config", lambda: saved)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.postcard_captions_var.get() is True
        assert app.polaroid_captions_var.get() is True
    finally:
        app.destroy()


def test_save_current_returns_false_on_validation_failure(monkeypatch):
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args: None)
    monkeypatch.setattr(settings_ui, "save_config", lambda _cfg: (_ for _ in ()).throw(AssertionError("should not save")))

    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "profile_var", _Var("P"))
    setattr(dummy, "interval_var", _Var("not-a-number"))
    setattr(dummy, "mode_var", _Var("shared"))
    setattr(dummy, "recursive_var", _Var(True))
    setattr(dummy, "hotkey_var", _Var("<Primary><Alt>b"))
    setattr(dummy, "desktop_var", _Var("auto"))
    setattr(dummy, "effect_var", _Var("none"))
    setattr(dummy, "bar_color_var", _Var("black"))
    setattr(dummy, "_shared_sources_display", ["/tmp/images"])
    setattr(dummy, "monitor_folders_data", {})
    setattr(dummy, "config_data", settings_ui.Config(active_profile="P", profiles={}))
    setattr(dummy, "profile_combo", _Combo())

    assert settings_ui.SettingsApp._save_current(dummy, show_success=False) is False
    assert errors and errors[0][0] == "Save failed"


def test_save_current_rejects_non_numeric_min_image_size(monkeypatch):
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args: None)
    monkeypatch.setattr(settings_ui, "save_config", lambda _cfg: (_ for _ in ()).throw(AssertionError("should not save")))

    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "profile_var", _Var("P"))
    setattr(dummy, "interval_var", _Var("10"))
    setattr(dummy, "mode_var", _Var("shared"))
    setattr(dummy, "recursive_var", _Var(True))
    setattr(dummy, "min_image_size_var", _Var("not-a-number"))
    setattr(dummy, "hotkey_var", _Var("<Primary><Alt>b"))
    setattr(dummy, "desktop_var", _Var("auto"))
    setattr(dummy, "effect_var", _Var("none"))
    setattr(dummy, "bar_color_var", _Var("black"))
    setattr(dummy, "_shared_sources_display", ["/tmp/images"])
    setattr(dummy, "monitor_folders_data", {})
    setattr(dummy, "config_data", settings_ui.Config(active_profile="P", profiles={}))
    setattr(dummy, "profile_combo", _Combo())

    assert settings_ui.SettingsApp._save_current(dummy, show_success=False) is False
    assert errors and errors[0][0] == "Save failed"
    assert "Minimum image size" in errors[0][1]


@pytest.mark.parametrize("raw_interval", ["not-a-number", "", "nan", "inf", "-inf"])
def test_save_current_rejects_non_numeric_interval_with_friendly_message(
    monkeypatch, raw_interval
):
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args: None)
    monkeypatch.setattr(settings_ui, "save_config", lambda _cfg: (_ for _ in ()).throw(AssertionError("should not save")))

    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "profile_var", _Var("P"))
    setattr(dummy, "interval_var", _Var(raw_interval))
    setattr(dummy, "mode_var", _Var("shared"))
    setattr(dummy, "recursive_var", _Var(True))
    setattr(dummy, "hotkey_var", _Var("<Primary><Alt>b"))
    setattr(dummy, "desktop_var", _Var("auto"))
    setattr(dummy, "effect_var", _Var("none"))
    setattr(dummy, "bar_color_var", _Var("black"))
    setattr(dummy, "_shared_sources_display", ["/tmp/images"])
    setattr(dummy, "monitor_folders_data", {})
    setattr(dummy, "config_data", settings_ui.Config(active_profile="P", profiles={}))
    setattr(dummy, "profile_combo", _Combo())

    assert settings_ui.SettingsApp._save_current(dummy, show_success=False) is False
    assert errors and errors[0][0] == "Save failed"
    assert (
        errors[0][1]
        == "Interval must be a number of minutes between 0.1 and 525600."
    )


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_min_image_size_entry_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.min_image_size_var.get() == "0"
        assert is_descendant(app.min_image_size_entry, app.sources_tab)
        assert app.min_image_size_entry.winfo_ismapped()
        assert app.min_image_size_entry.winfo_width() >= app.min_image_size_entry.winfo_reqwidth()

        app.min_image_size_var.set("720")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.min_image_size == 720

        app._load_profile("Default")
        assert app.min_image_size_var.get() == "720"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_ignore_hidden_checkbutton_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.ignore_hidden_var.get() is False
        assert is_descendant(app.ignore_hidden_checkbutton, app.sources_tab)
        assert app.ignore_hidden_checkbutton.winfo_ismapped()
        assert app.ignore_hidden_checkbutton.winfo_width() >= app.ignore_hidden_checkbutton.winfo_reqwidth()
        assert app.ignore_hidden_checkbutton.cget("text") == "Ignore hidden files and folders"

        app.ignore_hidden_var.set(True)
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.ignore_hidden is True

        app._load_profile("Default")
        assert app.ignore_hidden_var.get() is True
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_ignore_patterns_entry_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.ignore_patterns_var.get() == ""
        assert is_descendant(app.ignore_patterns_entry, app.sources_tab)
        assert app.ignore_patterns_entry.winfo_ismapped()
        assert app.ignore_patterns_entry.winfo_width() >= app.ignore_patterns_entry.winfo_reqwidth()

        app.ignore_patterns_var.set("thumb*.jpg, banner-*.png")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.ignore_patterns == ["thumb*.jpg", "banner-*.png"]

        app._load_profile("Default")
        assert app.ignore_patterns_var.get() == "thumb*.jpg, banner-*.png"

        # Case-insensitive duplicates are collapsed to the first occurrence.
        app.ignore_patterns_var.set("a*, A*, b*")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").ignore_patterns == ["a*", "b*"]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_excluded_paths_entry_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.excluded_source_paths_var.get() == ""
        assert is_descendant(app.excluded_source_paths_entry, app.sources_tab)
        assert app.excluded_source_paths_entry.winfo_ismapped()
        assert app.excluded_source_paths_entry.winfo_width() >= app.excluded_source_paths_entry.winfo_reqwidth()

        # Saved entries load back into the field, joined by commas.
        app.excluded_source_paths_var.set(f"{tmp_path / 'scratch'}, /photos/keep-out")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").excluded_paths == [
            str(tmp_path / "scratch"),
            "/photos/keep-out",
        ]
        app._load_profile("Default")
        assert app.excluded_source_paths_var.get() == f"{tmp_path / 'scratch'}, /photos/keep-out"

        # Saving normalizes trailing slashes and collapses duplicates.
        app.excluded_source_paths_var.set(f"{tmp_path / 'scratch'}/, {tmp_path / 'scratch'}, /photos/keep-out")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").excluded_paths == [
            str(tmp_path / "scratch"),
            "/photos/keep-out",
        ]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_excluded_paths_rejects_relative_entries(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.excluded_source_paths_var.set("photos/sunsets")
        assert app._save_current(show_success=False) is False
        assert errors and errors[0][0] == "Save failed"
        assert "absolute" in errors[0][1]
        assert settings_ui.load_config().get_profile("Default").excluded_paths == []
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_image_types_entry_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.image_types_var.get() == ""
        assert is_descendant(app.image_types_entry, app.sources_tab)
        assert app.image_types_entry.winfo_ismapped()
        assert app.image_types_entry.winfo_width() >= app.image_types_entry.winfo_reqwidth()

        app.image_types_var.set("jpg, .png, WEBP")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.image_types == ["jpg", "png", "webp"]

        app._load_profile("Default")
        assert app.image_types_var.get() == "jpg, png, webp"

        # Case-insensitive duplicates are collapsed to the first occurrence.
        app.image_types_var.set("jpg, JPG, png")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").image_types == ["jpg", "png"]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_image_types_save_rejects_unknown_types(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(
        settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message))
    )
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.image_types_var.set("jpg, doc")
        assert app._save_current() is False
        assert any(
            "'doc'" in message and "jpg, jpeg, png" in message for _title, message in errors
        )
        # A rejected save leaves the previous value in place.
        assert settings_ui.load_config().get_profile("Default").image_types == []
    finally:
        app.destroy()


def _assert_web_row_controls(app):
    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    for control in (
        app.web_sources_tree,
        app.web_url_entry,
        app.web_add_url_button,
        app.web_add_feed_button,
        app.web_add_wallhaven_button,
        app.web_remove_button,
        app.web_refresh_button,
        app.web_reveal_button,
        app.web_cached_pictures_button,
        app.pixabay_api_key_entry,
        app.web_add_pixabay_button,
        app.unsplash_api_key_entry,
        app.web_add_unsplash_button,
        app.flickr_api_key_entry,
        app.web_add_flickr_button,
        app.immich_api_key_entry,
        app.web_add_immich_button,
    ):
        assert is_descendant(control, app.sources_tab)
        assert control.winfo_ismapped()
        assert control.winfo_width() >= control.winfo_reqwidth()
        assert control.winfo_height() >= control.winfo_reqheight()


def _web_source_rows(app):
    """(type, location, scope, availability) values of every web source row."""
    return [
        [str(value) for value in app.web_sources_tree.item(child, "values")]
        for child in app.web_sources_tree.get_children()
    ]


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_web_source_row_fits_fixed_geometry_in_both_themes(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.web_add_url_button.cget("text") == "Add URL"
        assert app.web_add_feed_button.cget("text") == "Add feed"
        _assert_web_row_controls(app)

        # clam adds ~10px per ttk button; the row must still fit unclipped
        style = settings_ui.ttk.Style(app)
        if "clam" in style.theme_names():
            style.theme_use("clam")
            app.geometry("944x668+40+33")
            app.update_idletasks()
            app.update()
            _assert_web_row_controls(app)
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_feed_button_adds_prefixed_entry_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    infos = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **_kw: infos.append((title, message)))
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # Add URL still records a direct-image row.
        app.web_url_entry.delete(0, settings_ui.tk.END)
        app.web_url_entry.insert(0, "https://example.com/pic.jpg")
        app.web_add_url_button.invoke()
        app.update()
        assert _web_source_rows(app) == [
            ["Image URL", "https://example.com/pic.jpg", "Default", "Not cached yet"]
        ]

        # Add feed records a Feed row for the same URL list.
        app.web_url_entry.delete(0, settings_ui.tk.END)
        app.web_url_entry.insert(0, "https://example.com/gallery.rss")
        app.web_add_feed_button.invoke()
        app.update()
        assert _web_source_rows(app) == [
            ["Image URL", "https://example.com/pic.jpg", "Default", "Not cached yet"],
            ["Feed", "https://example.com/gallery.rss", "Default", "Not cached yet"],
        ]
        assert app.status_var.get() == (
            "Added RSS/Atom feed: https://example.com/gallery.rss — "
            "choose Save Profile to keep this profile change."
        )
        assert app.web_url_entry.get() == ""

        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.web_sources == [
            {"type": "url", "url": "https://example.com/pic.jpg"},
            {"type": "feed", "url": "https://example.com/gallery.rss"},
        ]

        # Reloading the profile shows the same typed rows again.
        infos.clear()
        app._load_profile("Default")
        assert _web_source_rows(app) == [
            ["Image URL", "https://example.com/pic.jpg", "Default", "Not cached yet"],
            ["Feed", "https://example.com/gallery.rss", "Default", "Not cached yet"],
        ]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_web_source_rejects_invalid_feed_url_and_duplicate(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    infos = []
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **_kw: infos.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # An invalid feed URL is rejected without touching the list.
        app.web_url_entry.insert(0, "ftp://example.com/feed.rss")
        app.web_add_feed_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Invalid web source URL"
        assert "feed URL" in errors[-1][1]
        assert _web_source_rows(app) == []

        # Adding the same URL a second time is reported as a duplicate.
        app.web_url_entry.delete(0, settings_ui.tk.END)
        app.web_url_entry.insert(0, "https://example.com/gallery.rss")
        app.web_add_feed_button.invoke()
        app.update()
        assert app.status_var.get() == (
            "Added RSS/Atom feed: https://example.com/gallery.rss — "
            "choose Save Profile to keep this profile change."
        )
        errors.clear()
        app.web_url_entry.delete(0, settings_ui.tk.END)
        app.web_url_entry.insert(0, "https://example.com/gallery.rss")
        app.web_add_feed_button.invoke()
        app.update()
        assert app.status_var.get() == "That URL is already listed: https://example.com/gallery.rss"
        assert _web_source_rows(app) == [
            ["Feed", "https://example.com/gallery.rss", "Default", "Not cached yet"]
        ]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_wallhaven_button_adds_entry_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    chosen = [
        {"q": "landscape sunset", "atleast": "1920x1080", "colors": "0066cc,ea4c88", "sorting": "views"}
    ]
    monkeypatch.setattr(app, "_choose_wallhaven_search_fields", lambda: chosen.pop(0))

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        app.web_add_wallhaven_button.invoke()
        app.update()
        expected_url = (
            "https://wallhaven.cc/api/v1/search"
            "?q=landscape+sunset&atleast=1920x1080&colors=0066cc%2Cea4c88&sorting=views"
        )
        assert _web_source_rows(app) == [["Wallhaven", expected_url, "Default", "Not cached yet"]]
        # The status line elides over STATUS_TEXT_LIMIT; the full URL stays in the row.
        full_status = f"Added Wallhaven search: {expected_url} — choose Save Profile to keep this profile change."
        limit = settings_ui.STATUS_TEXT_LIMIT
        assert app.status_var.get() == full_status[: limit - 1].rstrip() + "…"

        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.web_sources == [{"type": "wallhaven", "url": expected_url}]

        # Reloading the profile shows the same typed row again.
        app._load_profile("Default")
        assert _web_source_rows(app) == [["Wallhaven", expected_url, "Default", "Not cached yet"]]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_wallhaven_cancel_invalid_and_duplicate(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()

    # Cancellation (None) leaves the list untouched.
    monkeypatch.setattr(app, "_choose_wallhaven_search_fields", lambda: None)
    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        app.web_add_wallhaven_button.invoke()
        app.update()
        assert _web_source_rows(app) == []

        # Invalid fields surface a dialog error and leave the list untouched.
        monkeypatch.setattr(app, "_choose_wallhaven_search_fields", lambda: {"q": "", "atleast": "10x10", "colors": "", "sorting": ""})
        app.web_add_wallhaven_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Invalid Wallhaven search"
        assert "1920x1080" in errors[-1][1]
        assert _web_source_rows(app) == []

        # A valid add, then the same search again: duplicate is reported as status, not a row.
        monkeypatch.setattr(
            app, "_choose_wallhaven_search_fields", lambda: {"q": "landscape", "atleast": "", "colors": "", "sorting": ""}
        )
        app.web_add_wallhaven_button.invoke()
        app.update()
        search_url = "https://wallhaven.cc/api/v1/search?q=landscape"
        assert _web_source_rows(app) == [["Wallhaven", search_url, "Default", "Not cached yet"]]

        app.web_add_wallhaven_button.invoke()
        app.update()
        assert app.status_var.get() == f"That Wallhaven search is already listed: {search_url}"
        assert len(app.web_sources_tree.get_children()) == 1
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_pixabay_button_adds_entry_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    chosen = [
        {"q": "landscape sunset", "orientation": "horizontal", "category": "backgrounds", "min_width": "1920", "order": "latest"}
    ]
    monkeypatch.setattr(app, "_choose_pixabay_search_fields", lambda: chosen.pop(0))

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # with a key stored, the dialog fields flow into a typed row
        app.pixabay_api_key_var.set("freekey-123")
        app.web_add_pixabay_button.invoke()
        app.update()
        expected_url = (
            "https://pixabay.com/api/"
            "?q=landscape+sunset&orientation=horizontal&category=backgrounds"
            "&min_width=1920&order=latest&safesearch=true&per_page=10"
        )
        assert _web_source_rows(app) == [["Pixabay", expected_url, "Default", "Not cached yet"]]

        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.web_sources == [{"type": "pixabay", "url": expected_url}]
        assert saved.pixabay_api_key == "freekey-123"
        # the stored URL never carries the key
        assert "key=" not in expected_url and "freekey-123" not in expected_url

        # Reloading the profile shows the same typed row and the stored key again.
        app._load_profile("Default")
        assert _web_source_rows(app) == [["Pixabay", expected_url, "Default", "Not cached yet"]]
        assert app.pixabay_api_key_var.get() == "freekey-123"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_pixabay_requires_key_and_reports_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # without a stored key the button points at the key row and adds nothing
        monkeypatch.setattr(app, "_choose_pixabay_search_fields", lambda: {"q": "", "orientation": "", "category": "", "min_width": "", "order": ""})
        app.web_add_pixabay_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Pixabay API key missing"
        assert _web_source_rows(app) == []

        # with a key: cancellation (None) leaves the list untouched
        app.pixabay_api_key_var.set("freekey-123")
        monkeypatch.setattr(app, "_choose_pixabay_search_fields", lambda: None)
        app.web_add_pixabay_button.invoke()
        app.update()
        assert _web_source_rows(app) == []

        # invalid fields surface a dialog error and leave the list untouched
        monkeypatch.setattr(app, "_choose_pixabay_search_fields", lambda: {"q": "", "orientation": "", "category": "", "min_width": "100001", "order": ""})
        app.web_add_pixabay_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Invalid Pixabay search"
        assert "100000" in errors[-1][1]
        assert _web_source_rows(app) == []

        # a valid add, then the same search again: duplicate is reported as status, not a row
        monkeypatch.setattr(app, "_choose_pixabay_search_fields", lambda: {"q": "landscape", "orientation": "", "category": "", "min_width": "", "order": ""})
        app.web_add_pixabay_button.invoke()
        app.update()
        search_url = "https://pixabay.com/api/?q=landscape&safesearch=true&per_page=10"
        assert _web_source_rows(app) == [["Pixabay", search_url, "Default", "Not cached yet"]]

        app.web_add_pixabay_button.invoke()
        app.update()
        assert app.status_var.get() == f"That Pixabay search is already listed: {search_url}"
        assert len(app.web_sources_tree.get_children()) == 1
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_pixabay_key_row_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        assert app.pixabay_api_key_var.get() == ""
        app.pixabay_api_key_var.set("  freekey-456 ")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").pixabay_api_key == "freekey-456"

        # a fresh window loads the stored key into the row
        app.destroy()
        app = settings_ui.SettingsApp()
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.pixabay_api_key_var.get() == "freekey-456"

        # clearing the row and saving clears the stored key
        app.pixabay_api_key_var.set("")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").pixabay_api_key == ""
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_unsplash_button_adds_entry_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    chosen = [
        {"q": "landscape sunset", "orientation": "landscape", "min_width": "1920", "order": "latest"}
    ]
    monkeypatch.setattr(app, "_choose_unsplash_search_fields", lambda: chosen.pop(0))

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # with a key stored, the dialog fields flow into a typed row
        app.unsplash_api_key_var.set("freekey-123")
        app.web_add_unsplash_button.invoke()
        app.update()
        expected_url = (
            "https://api.unsplash.com/search/photos"
            "?query=landscape+sunset&orientation=landscape&min_width=1920&order_by=latest&per_page=10"
        )
        assert _web_source_rows(app) == [["Unsplash", expected_url, "Default", "Not cached yet"]]

        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.web_sources == [{"type": "unsplash", "url": expected_url}]
        assert saved.unsplash_api_key == "freekey-123"
        # the stored URL never carries the key
        assert "client_id" not in expected_url and "freekey-123" not in expected_url

        # Reloading the profile shows the same typed row and the stored key again.
        app._load_profile("Default")
        assert _web_source_rows(app) == [["Unsplash", expected_url, "Default", "Not cached yet"]]
        assert app.unsplash_api_key_var.get() == "freekey-123"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_unsplash_requires_key_and_reports_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # without a stored key the button points at the key row and adds nothing
        monkeypatch.setattr(app, "_choose_unsplash_search_fields", lambda: {"q": "", "orientation": "", "min_width": "", "order": ""})
        app.web_add_unsplash_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Unsplash API key missing"
        assert _web_source_rows(app) == []

        # with a key: cancellation (None) leaves the list untouched
        app.unsplash_api_key_var.set("freekey-123")
        monkeypatch.setattr(app, "_choose_unsplash_search_fields", lambda: None)
        app.web_add_unsplash_button.invoke()
        app.update()
        assert _web_source_rows(app) == []

        # invalid fields surface a dialog error and leave the list untouched
        monkeypatch.setattr(app, "_choose_unsplash_search_fields", lambda: {"q": "", "orientation": "", "min_width": "100001", "order": ""})
        app.web_add_unsplash_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Invalid Unsplash search"
        assert "100000" in errors[-1][1]
        assert _web_source_rows(app) == []

        # a valid add, then the same search again: duplicate is reported as status, not a row
        monkeypatch.setattr(app, "_choose_unsplash_search_fields", lambda: {"q": "landscape", "orientation": "", "min_width": "", "order": ""})
        app.web_add_unsplash_button.invoke()
        app.update()
        search_url = "https://api.unsplash.com/search/photos?query=landscape&per_page=10"
        assert _web_source_rows(app) == [["Unsplash", search_url, "Default", "Not cached yet"]]

        app.web_add_unsplash_button.invoke()
        app.update()
        assert app.status_var.get() == f"That Unsplash search is already listed: {search_url}"
        assert len(app.web_sources_tree.get_children()) == 1
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_unsplash_key_row_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        assert app.unsplash_api_key_var.get() == ""
        app.unsplash_api_key_var.set("  freekey-456 ")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").unsplash_api_key == "freekey-456"

        # a fresh window loads the stored key into the row
        app.destroy()
        app = settings_ui.SettingsApp()
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.unsplash_api_key_var.get() == "freekey-456"

        # clearing the row and saving clears the stored key
        app.unsplash_api_key_var.set("")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").unsplash_api_key == ""
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_flickr_button_adds_entry_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    chosen = [{"q": "landscape sunset", "sort": "interestingness-desc"}]
    monkeypatch.setattr(app, "_choose_flickr_search_fields", lambda: chosen.pop(0))

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # with a key stored, the dialog fields flow into a typed row
        app.flickr_api_key_var.set("freekey-123")
        app.web_add_flickr_button.invoke()
        app.update()
        expected_url = (
            "https://api.flickr.com/services/rest/"
            "?method=flickr.photos.search&text=landscape+sunset&sort=interestingness-desc&per_page=10"
        )
        assert _web_source_rows(app) == [["Flickr", expected_url, "Default", "Not cached yet"]]

        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.web_sources == [{"type": "flickr", "url": expected_url}]
        assert saved.flickr_api_key == "freekey-123"
        # the stored URL never carries the key
        assert "api_key" not in expected_url and "freekey-123" not in expected_url

        # Reloading the profile shows the same typed row and the stored key again.
        app._load_profile("Default")
        assert _web_source_rows(app) == [["Flickr", expected_url, "Default", "Not cached yet"]]
        assert app.flickr_api_key_var.get() == "freekey-123"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_flickr_requires_key_and_reports_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # without a stored key the button points at the key row and adds nothing
        monkeypatch.setattr(app, "_choose_flickr_search_fields", lambda: {"q": "", "sort": ""})
        app.web_add_flickr_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Flickr API key missing"
        assert _web_source_rows(app) == []

        # with a key: cancellation (None) leaves the list untouched
        app.flickr_api_key_var.set("freekey-123")
        monkeypatch.setattr(app, "_choose_flickr_search_fields", lambda: None)
        app.web_add_flickr_button.invoke()
        app.update()
        assert _web_source_rows(app) == []

        # invalid fields surface a dialog error and leave the list untouched
        monkeypatch.setattr(app, "_choose_flickr_search_fields", lambda: {"q": "x" * 101, "sort": ""})
        app.web_add_flickr_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Invalid Flickr search"
        assert "100 characters" in errors[-1][1]
        assert _web_source_rows(app) == []

        # a valid add, then the same search again: duplicate is reported as status, not a row
        monkeypatch.setattr(app, "_choose_flickr_search_fields", lambda: {"q": "landscape", "sort": ""})
        app.web_add_flickr_button.invoke()
        app.update()
        search_url = "https://api.flickr.com/services/rest/?method=flickr.photos.search&text=landscape&per_page=10"
        assert _web_source_rows(app) == [["Flickr", search_url, "Default", "Not cached yet"]]

        app.web_add_flickr_button.invoke()
        app.update()
        # the full duplicate message is longer than the status line's bound,
        # so it is elided — the prefix must still identify the search
        status = app.status_var.get()
        assert status.startswith("That Flickr search is already listed:")
        assert status.endswith("…")
        assert len(status) <= settings_ui.STATUS_TEXT_LIMIT
        assert len(app.web_sources_tree.get_children()) == 1
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_flickr_key_row_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        assert app.flickr_api_key_var.get() == ""
        app.flickr_api_key_var.set("  freekey-456 ")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").flickr_api_key == "freekey-456"

        # a fresh window loads the stored key into the row
        app.destroy()
        app = settings_ui.SettingsApp()
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.flickr_api_key_var.get() == "freekey-456"

        # clearing the row and saving clears the stored key
        app.flickr_api_key_var.set("")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").flickr_api_key == ""
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_immich_button_adds_entry_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    chosen = [{"server_url": "http://localhost:2283", "order": "desc", "favorites": False}]
    monkeypatch.setattr(app, "_choose_immich_search_fields", lambda: chosen.pop(0))

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # with a key stored, the dialog fields flow into a typed row
        app.immich_api_key_var.set("immichkey-123")
        app.web_add_immich_button.invoke()
        app.update()
        expected_url = "http://localhost:2283/api/search/metadata"
        assert _web_source_rows(app) == [["Immich", expected_url, "Default", "Not cached yet"]]

        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.web_sources == [{"type": "immich", "url": expected_url}]
        assert saved.immich_api_key == "immichkey-123"
        # the stored URL never carries the key
        assert "immichkey-123" not in expected_url and "x-api-key" not in expected_url

        # Reloading the profile shows the same typed row and the stored key again.
        app._load_profile("Default")
        assert _web_source_rows(app) == [["Immich", expected_url, "Default", "Not cached yet"]]
        assert app.immich_api_key_var.get() == "immichkey-123"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_immich_requires_key_and_reports_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        # without a stored key the button points at the key row and adds nothing
        monkeypatch.setattr(
            app, "_choose_immich_search_fields", lambda: {"server_url": "http://localhost:2283", "order": "desc", "favorites": False}
        )
        app.web_add_immich_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Immich API key missing"
        assert _web_source_rows(app) == []

        # with a key: cancellation (None) leaves the list untouched
        app.immich_api_key_var.set("immichkey-123")
        monkeypatch.setattr(app, "_choose_immich_search_fields", lambda: None)
        app.web_add_immich_button.invoke()
        app.update()
        assert _web_source_rows(app) == []

        # invalid fields surface a dialog error and leave the list untouched
        monkeypatch.setattr(
            app, "_choose_immich_search_fields", lambda: {"server_url": "http://localhost:2283/api/search/metadata", "order": "desc", "favorites": False}
        )
        app.web_add_immich_button.invoke()
        app.update()
        assert errors and errors[-1][0] == "Invalid Immich search"
        assert "/api/search/metadata" in errors[-1][1]
        assert _web_source_rows(app) == []

        # a valid add, then the same search again: duplicate is reported as status, not a row
        monkeypatch.setattr(
            app,
            "_choose_immich_search_fields",
            lambda: {"server_url": "http://photos.library.example.lan:2283/immich", "order": "asc", "favorites": True},
        )
        app.web_add_immich_button.invoke()
        app.update()
        search_url = "http://photos.library.example.lan:2283/immich/api/search/metadata?order=asc&favorites=1"
        assert _web_source_rows(app) == [["Immich", search_url, "Default", "Not cached yet"]]

        app.web_add_immich_button.invoke()
        app.update()
        # the full duplicate message is longer than the status line's bound,
        # so it is elided — the prefix must still identify the search
        status = app.status_var.get()
        assert status.startswith("That Immich search is already listed:")
        assert status.endswith("…")
        assert len(status) <= settings_ui.STATUS_TEXT_LIMIT
        assert len(app.web_sources_tree.get_children()) == 1
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_immich_key_row_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        assert app.immich_api_key_var.get() == ""
        app.immich_api_key_var.set("  immichkey-456 ")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").immich_api_key == "immichkey-456"

        # a fresh window loads the stored key into the row
        app.destroy()
        app = settings_ui.SettingsApp()
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.immich_api_key_var.get() == "immichkey-456"

        # clearing the row and saving clears the stored key
        app.immich_api_key_var.set("")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").immich_api_key == ""
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_remove_selected_web_source_handles_typed_rows(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        app._web_sources_display = [
            (settings_ui.WEB_SOURCE_TYPE, "https://example.com/pic.jpg"),
            (settings_ui.WEB_FEED_TYPE, "https://example.com/gallery.rss"),
            (settings_ui.WEB_WALLHAVEN_TYPE, "https://wallhaven.cc/api/v1/search?q=landscape"),
        ]
        app._refresh_web_sources_view()
        app.update()

        # Selecting the feed row removes exactly that typed entry.
        children = app.web_sources_tree.get_children()
        assert len(children) == 3
        app.web_sources_tree.selection_set(children[1])
        app.web_remove_button.invoke()
        app.update()
        assert _web_source_rows(app) == [
            ["Image URL", "https://example.com/pic.jpg", "Default", "Not cached yet"],
            ["Wallhaven", "https://wallhaven.cc/api/v1/search?q=landscape", "Default", "Not cached yet"],
        ]

        # Removing a middle row leaves no row behind for it.
        app._web_sources_display = [
            (settings_ui.WEB_SOURCE_TYPE, "https://example.com/a.jpg"),
            (settings_ui.WEB_SOURCE_TYPE, "https://example.com/b.jpg"),
            (settings_ui.WEB_SOURCE_TYPE, "https://example.com/c.jpg"),
        ]
        app._refresh_web_sources_view()
        app.update()
        children = app.web_sources_tree.get_children()
        app.web_sources_tree.selection_set(children[1])
        app.web_remove_button.invoke()
        app.update()
        assert _web_source_rows(app) == [
            ["Image URL", "https://example.com/a.jpg", "Default", "Not cached yet"],
            ["Image URL", "https://example.com/c.jpg", "Default", "Not cached yet"],
        ]

        # saving persists only the remaining direct URLs
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.web_sources == [
            {"type": "url", "url": "https://example.com/a.jpg"},
            {"type": "url", "url": "https://example.com/c.jpg"},
        ]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_web_source_save_rejects_invalid_line(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        # A malformed row that bypassed the add flow is still rejected at save time.
        app._web_sources_display = [(settings_ui.WEB_FEED_TYPE, "not a url")]
        app._refresh_web_sources_view()
        assert app._save_current() is False
        assert errors and errors[-1][0] == "Save failed"
        assert "Invalid web source URL(s)" in errors[-1][1]
        assert "http/https image or feed URLs" in errors[-1][1]
        # a rejected save leaves the previous profile in place
        assert settings_ui.load_config().get_profile("Default").web_sources == []
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_source_trees_render_typed_rows_with_availability(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    shared_dir = tmp_path / "wallpapers"
    shared_dir.mkdir()
    picture = shared_dir / "one.png"
    Image.new("RGB", (16, 10), (20, 80, 140)).save(picture)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()

        app._shared_sources_display = [str(shared_dir), str(picture), "/does/not/exist/missing.jpg"]
        app._refresh_shared_sources_view()
        app.update()
        # Availability is probed off the UI thread; pump until every row's
        # label has settled past the initial "Checking…".
        _pump_until(
            app,
            lambda: all(
                app.shared_sources_tree.item(child, "values")[3] != "Checking…"
                for child in app.shared_sources_tree.get_children()
            ),
        )
        rows = [
            [str(value) for value in app.shared_sources_tree.item(child, "values")]
            for child in app.shared_sources_tree.get_children()
        ]
        assert rows == [
            ["Folder", str(shared_dir), "Default", "Available"],
            ["Picture", str(picture), "Default", "Available"],
            ["Picture", "/does/not/exist/missing.jpg", "Default", "Missing"],
        ]

        app._web_sources_display = [
            (settings_ui.WEB_SOURCE_TYPE, "https://example.com/pic.jpg"),
            (settings_ui.WEB_FEED_TYPE, "https://example.com/gallery.rss"),
        ]
        app._refresh_web_sources_view()
        app.update()
        assert _web_source_rows(app) == [
            ["Image URL", "https://example.com/pic.jpg", "Default", "Not cached yet"],
            ["Feed", "https://example.com/gallery.rss", "Default", "Not cached yet"],
        ]

        setattr(app, "monitor_folders_data", {"DP-1": [str(shared_dir), "/does/not/exist"]})
        app._refresh_monitor_assignments_view()
        app.update()
        _pump_until(
            app,
            lambda: all(
                app.monitor_assignments_tree.item(child, "values")[2] != "Checking…"
                for child in app.monitor_assignments_tree.get_children()
            ),
        )
        monitor_rows = [
            [str(value) for value in app.monitor_assignments_tree.item(child, "values")]
            for child in app.monitor_assignments_tree.get_children()
        ]
        assert monitor_rows == [
            ["DP-1", str(shared_dir), "Available"],
            ["DP-1", "/does/not/exist", "Missing"],
        ]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_availability_probe_never_freezes_the_window(monkeypatch, tmp_path):
    """A source on an unresponsive mount must not freeze the settings window.

    This is the regression test for the original freeze: the reachability
    check runs on a worker thread with a bounded probe, so while it is
    blocked the UI thread keeps servicing events and the row settles on
    "Unresponsive" instead of the window hanging forever.
    """
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])

    def _blocking_probe(folders, **_kwargs):
        time.sleep(0.5)  # stand in for a kernel-level D-state block
        return ProbeResult(status="unresponsive", reason="no response within 5 second(s)")

    monkeypatch.setattr(settings_ui, "probe_folders", _blocking_probe)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        app._shared_sources_display = [str(tmp_path / "pics")]
        app._refresh_shared_sources_view()
        # While the probe is "blocked" on the dead mount, the UI thread must
        # stay responsive: this returns promptly instead of hanging.
        started = time.monotonic()
        app.update()
        assert time.monotonic() - started < 0.5
        row = app.shared_sources_tree.get_children()[0]
        assert str(app.shared_sources_tree.item(row, "values")[3]) == "Checking…"
        _pump_until(
            app,
            lambda: str(app.shared_sources_tree.item(row, "values")[3]) != "Checking…",
        )
        assert str(app.shared_sources_tree.item(row, "values")[3]) == "Unresponsive"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_disable_enable_shared_source_keeps_row_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    shared_dir = tmp_path / "wallpapers"
    shared_dir.mkdir()
    picture = shared_dir / "one.png"
    Image.new("RGB", (16, 10), (20, 80, 140)).save(picture)
    # Seed the profile with both sources so the dirty-state assertions below
    # observe only the disable/enable edits, not the seeding itself.
    save_config(
        Config(
            active_profile="Default",
            profiles={
                "Default": Profile(name="Default", shared_folders=[str(shared_dir), str(picture)])
            },
        )
    )
    app = settings_ui.SettingsApp()

    def rows():
        return [
            [str(value) for value in app.shared_sources_tree.item(child, "values")]
            for child in app.shared_sources_tree.get_children()
        ]

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        app._shared_sources_display = [str(shared_dir), str(picture)]
        app._refresh_shared_sources_view()
        app.update()
        folder_row = app.shared_sources_tree.get_children()[0]

        # No selection -> a hint, no state change.
        app.shared_disable_button.invoke()
        app.update()
        assert "Select a source row first" in app.status_var.get()
        assert not app.profile_is_dirty()

        # Disable: the row stays, its state becomes Disabled, and the edit is dirty.
        app.shared_sources_tree.selection_set(folder_row)
        app.shared_disable_button.invoke()
        app.update()
        assert rows()[0][0:3] == ["Folder", str(shared_dir), "Default"]
        assert rows()[0][3] == "Disabled"
        _pump_until(app, lambda: rows()[1][3] != "Checking…")
        assert rows()[1][3] == "Available"
        assert app.profile_is_dirty()

        # Disabling again is a no-op with feedback.
        app.shared_disable_button.invoke()
        app.update()
        assert "Already disabled" in app.status_var.get()

        # Re-enable restores the availability label and the clean state.
        app.shared_enable_button.invoke()
        app.update()
        _pump_until(app, lambda: rows()[0][3] != "Checking…")
        assert rows()[0][3] == "Available"
        assert not app.profile_is_dirty()

        # Disable + Save Profile persists disabled_sources while keeping the row.
        app.shared_sources_tree.selection_set(app.shared_sources_tree.get_children()[0])
        app.shared_disable_button.invoke()
        app.update()
        assert app._save_current() is True
        saved = load_config().get_profile("Default")
        assert saved.shared_folders == [str(shared_dir), str(picture)]
        assert saved.disabled_sources == [str(shared_dir)]

        # Reloading the profile renders the saved disabled state.
        app._load_profile("Default")
        app.update()
        assert rows()[0][3] == "Disabled"
        _pump_until(app, lambda: rows()[1][3] != "Checking…")
        assert rows()[1][3] == "Available"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_match_orientation_checkbutton_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.sources_tab)
        app.update()
        assert app.match_orientation_var.get() is False
        assert is_descendant(app.match_orientation_checkbutton, app.sources_tab)
        assert app.match_orientation_checkbutton.winfo_ismapped()
        assert app.match_orientation_checkbutton.winfo_width() >= app.match_orientation_checkbutton.winfo_reqwidth()
        assert app.match_orientation_checkbutton.cget("text") == "Match monitor orientation"

        app.match_orientation_var.set(True)
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.match_orientation is True

        app._load_profile("Default")
        assert app.match_orientation_var.get() is True
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_ignore_patterns_save_reports_limit_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    errors = []
    monkeypatch.setattr(
        settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message))
    )
    app = settings_ui.SettingsApp()

    try:
        app.update_idletasks()
        app.update()
        app.ignore_patterns_var.set(", ".join(f"p{i}*" for i in range(21)))
        assert app._save_current() is False
        assert any("20" in message for _title, message in errors)
        assert settings_ui.load_config().get_profile("Default").ignore_patterns == []

        errors.clear()
        app.ignore_patterns_var.set("x" * 121)
        assert app._save_current() is False
        assert any("120" in message for _title, message in errors)
        assert settings_ui.load_config().get_profile("Default").ignore_patterns == []
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_sequential_checkbutton_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        assert app.sequential_var.get() is False
        assert is_descendant(app.sequential_checkbutton, app.rotation_tab)
        assert app.sequential_checkbutton.winfo_ismapped()
        assert app.sequential_checkbutton.winfo_width() >= app.sequential_checkbutton.winfo_reqwidth()
        assert app.sequential_checkbutton.cget("text") == "Rotate pictures in folder order instead of random"

        app.sequential_var.set(True)
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.sequential is True

        app._load_profile("Default")
        assert app.sequential_var.get() is True
    finally:
        app.destroy()


def test_settings_rotate_on_startup_checkbutton_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        assert app.rotate_on_startup_var.get() is True
        assert is_descendant(app.rotate_on_startup_checkbutton, app.rotation_tab)
        assert app.rotate_on_startup_checkbutton.winfo_ismapped()
        assert app.rotate_on_startup_checkbutton.winfo_width() >= app.rotate_on_startup_checkbutton.winfo_reqwidth()
        assert (
            app.rotate_on_startup_checkbutton.cget("text")
            == "Rotate at startup (off keeps the current background after login)"
        )

        app.rotate_on_startup_var.set(False)
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.rotate_on_startup is False

        app._load_profile("Default")
        assert app.rotate_on_startup_var.get() is False
    finally:
        app.destroy()


def test_settings_loads_rotate_on_startup_flag_from_saved_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    saved = settings_ui.Config(
        active_profile="Default",
        profiles={"Default": settings_ui.Profile(name="Default", rotate_on_startup=False)},
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui, "load_config", lambda: saved)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.rotate_on_startup_var.get() is False
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_startup_delay_entry_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message))
    )
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        assert app.startup_delay_var.get() == "0"
        assert is_descendant(app.startup_delay_entry, app.rotation_tab)
        assert app.startup_delay_entry.winfo_ismapped()
        assert app.startup_delay_entry.winfo_width() >= app.startup_delay_entry.winfo_reqwidth()
        assert app.startup_delay_entry.winfo_height() >= app.startup_delay_entry.winfo_reqheight()

        # A valid delay persists and reloads.
        app.startup_delay_var.set("45")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.startup_delay_minutes == 45.0
        app._load_profile("Default")
        assert app.startup_delay_var.get() == "45"

        # Fractional minutes are allowed.
        app.startup_delay_var.set("3.25")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").startup_delay_minutes == 3.25
        app._load_profile("Default")
        assert app.startup_delay_var.get() == "3.25"

        # Non-numeric input is rejected without saving.
        app.startup_delay_var.set("soon")
        assert app._save_current() is False
        assert errors and "Startup delay must be a number of minutes" in errors[-1][1]
        assert settings_ui.load_config().get_profile("Default").startup_delay_minutes == 3.25

        # Non-finite input ("nan"/"inf") is rejected the same way instead of
        # silently saving as the 720-minute cap.
        app.startup_delay_var.set("nan")
        assert app._save_current() is False
        assert errors and "Startup delay must be a number of minutes" in errors[-1][1]
        assert settings_ui.load_config().get_profile("Default").startup_delay_minutes == 3.25
        app.startup_delay_var.set("inf")
        assert app._save_current() is False
        assert settings_ui.load_config().get_profile("Default").startup_delay_minutes == 3.25

        # Negative delays are clamped to 0 rather than rejected.
        app.startup_delay_var.set("-5")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").startup_delay_minutes == 0.0
        app._load_profile("Default")
        assert app.startup_delay_var.get() == "0"
    finally:
        app.destroy()


def test_settings_fade_transition_entry_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message))
    )
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        assert app.fade_transition_var.get() == "0"
        assert is_descendant(app.fade_transition_entry, app.rotation_tab)
        assert app.fade_transition_entry.winfo_ismapped()
        assert app.fade_transition_entry.winfo_width() >= app.fade_transition_entry.winfo_reqwidth()
        assert app.fade_transition_entry.winfo_height() >= app.fade_transition_entry.winfo_reqheight()

        # A valid fade duration persists and reloads.
        app.fade_transition_var.set("3.5")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").fade_transition_seconds == 3.5
        app._load_profile("Default")
        assert app.fade_transition_var.get() == "3.5"

        # Durations above the cap are clamped rather than rejected.
        app.fade_transition_var.set("99")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").fade_transition_seconds == 10.0
        app._load_profile("Default")
        assert app.fade_transition_var.get() == "10"

        # Negative values clamp to 0 (the instant-switch default).
        app.fade_transition_var.set("-4")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").fade_transition_seconds == 0.0
        app._load_profile("Default")
        assert app.fade_transition_var.get() == "0"

        # Non-numeric input is rejected without saving.
        app.fade_transition_var.set("slowly")
        assert app._save_current() is False
        assert errors and "Fade transition must be a number of seconds" in errors[-1][1]
        assert settings_ui.load_config().get_profile("Default").fade_transition_seconds == 0.0

        # Non-finite input ("nan"/"inf") is rejected the same way.
        app.fade_transition_var.set("nan")
        assert app._save_current() is False
        assert errors and "Fade transition must be a number of seconds" in errors[-1][1]
        assert settings_ui.load_config().get_profile("Default").fade_transition_seconds == 0.0
        app.fade_transition_var.set("inf")
        assert app._save_current() is False
        assert settings_ui.load_config().get_profile("Default").fade_transition_seconds == 0.0
    finally:
        app.destroy()


def test_settings_loads_startup_delay_from_saved_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    saved = settings_ui.Config(
        active_profile="Default",
        profiles={"Default": settings_ui.Profile(name="Default", startup_delay_minutes=3.25)},
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui, "load_config", lambda: saved)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.startup_delay_var.get() == "3.25"
    finally:
        app.destroy()


def test_settings_night_schedule_controls_are_visible_and_persist(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        # Disabled by default, with the standard 22:00-06:00 window and
        # the time fields greyed out while the schedule is off.
        assert app.night_black_screen_var.get() is False
        assert app.night_start_var.get() == "22:00"
        assert app.night_end_var.get() == "06:00"
        assert is_descendant(app.night_black_screen_checkbutton, app.rotation_tab)
        assert is_descendant(app.night_start_entry, app.rotation_tab)
        assert is_descendant(app.night_end_entry, app.rotation_tab)
        assert app.night_black_screen_checkbutton.winfo_ismapped()
        assert app.night_start_entry.winfo_ismapped()
        assert app.night_end_entry.winfo_ismapped()
        assert app.night_start_entry.winfo_width() >= app.night_start_entry.winfo_reqwidth()
        assert app.night_end_entry.winfo_width() >= app.night_end_entry.winfo_reqwidth()
        assert str(app.night_start_entry.cget("state")) == "disabled"

        app.night_black_screen_var.set(True)
        app.update()
        assert str(app.night_start_entry.cget("state")) == "normal"

        app.night_start_var.set("21:30")
        app.night_end_var.set("07:15")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.night_black_screen is True
        assert saved.night_start == "21:30"
        assert saved.night_end == "07:15"

        app._load_profile("Default")
        assert app.night_black_screen_var.get() is True
        assert app.night_start_var.get() == "21:30"
        assert app.night_end_var.get() == "07:15"
        assert str(app.night_start_entry.cget("state")) == "normal"
    finally:
        app.destroy()


def test_settings_night_window_rejects_invalid_time_on_save(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    errors: list = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda *_args: errors.append(_args))
    app = settings_ui.SettingsApp()
    try:
        app.night_black_screen_var.set(True)
        app.night_start_var.set("9:5")
        assert app._save_current() is False
        assert errors and "HH:MM" in str(errors[-1])

        app.night_start_var.set("22:00")
        app.night_end_var.set("22:00")
        assert app._save_current() is False
        assert errors and "differ" in str(errors[-1])

        saved = settings_ui.load_config().get_profile("Default")
        assert saved.night_black_screen is False
    finally:
        app.destroy()


def test_settings_loads_night_schedule_from_saved_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    saved = settings_ui.Config(
        active_profile="Default",
        profiles={
            "Default": settings_ui.Profile(
                name="Default",
                night_black_screen=True,
                night_start="23:00",
                night_end="05:45",
            )
        },
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui, "load_config", lambda: saved)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.night_black_screen_var.get() is True
        assert app.night_start_var.get() == "23:00"
        assert app.night_end_var.get() == "05:45"
    finally:
        app.destroy()


def test_settings_run_condition_controls_are_visible_and_persist(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.conditions_tab)
        app.update()
        # All conditions are off by default and the value fields are greyed out.
        assert app.suppress_process_var.get() is False
        assert app.suppress_battery_var.get() is False
        assert app.suppress_remote_var.get() is False
        assert app.idle_only_var.get() is False
        assert app.idle_seconds_var.get() == "300"
        assert app.suppress_locked_var.get() is False
        for control in (
            app.suppress_process_checkbutton,
            app.suppress_process_name_entry,
            app.suppress_battery_checkbutton,
            app.suppress_remote_checkbutton,
            app.idle_only_checkbutton,
            app.idle_seconds_entry,
            app.suppress_locked_checkbutton,
        ):
            assert is_descendant(control, app.conditions_tab)
            assert control.winfo_ismapped()
            assert control.winfo_width() >= control.winfo_reqwidth()
        assert str(app.suppress_process_name_entry.cget("state")) == "disabled"
        assert str(app.idle_seconds_entry.cget("state")) == "disabled"

        app.suppress_process_var.set(True)
        app.idle_only_var.set(True)
        app.update()
        assert str(app.suppress_process_name_entry.cget("state")) == "normal"
        assert str(app.idle_seconds_entry.cget("state")) == "normal"

        app.suppress_process_name_var.set("mpv")
        app.suppress_battery_var.set(True)
        app.suppress_remote_var.set(True)
        app.idle_seconds_var.set("420")
        app.suppress_locked_var.set(True)
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.suppress_process == "mpv"
        assert saved.suppress_on_battery is True
        assert saved.suppress_remote_session is True
        assert saved.idle_only is True
        assert saved.idle_seconds == 420
        assert saved.suppress_when_locked is True

        app._load_profile("Default")
        assert app.suppress_process_var.get() is True
        assert app.suppress_process_name_var.get() == "mpv"
        assert app.suppress_battery_var.get() is True
        assert app.suppress_remote_var.get() is True
        assert app.idle_only_var.get() is True
        assert app.idle_seconds_var.get() == "420"
        assert app.suppress_locked_var.get() is True
        assert str(app.suppress_process_name_entry.cget("state")) == "normal"

        # Turning the toggle off disables the value field and clears the value on save.
        app.suppress_process_var.set(False)
        app.update()
        assert str(app.suppress_process_name_entry.cget("state")) == "disabled"
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.suppress_process == ""
        assert saved.suppress_on_battery is True
    finally:
        app.destroy()


def test_settings_topology_redraw_control_is_visible_and_persists(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.conditions_tab)
        app.update()
        # On by default: a changed monitor layout re-draws the current wallpaper.
        assert app.redraw_topology_var.get() is True
        assert is_descendant(app.redraw_topology_checkbutton, app.conditions_tab)
        assert app.redraw_topology_checkbutton.winfo_ismapped()
        assert app.redraw_topology_checkbutton.winfo_width() >= app.redraw_topology_checkbutton.winfo_reqwidth()

        app.redraw_topology_var.set(False)
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.redraw_on_topology_change is False

        app._load_profile("Default")
        assert app.redraw_topology_var.get() is False

        app.redraw_topology_var.set(True)
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").redraw_on_topology_change is True
    finally:
        app.destroy()


def test_settings_run_conditions_reject_invalid_values_on_save(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    errors: list = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda *_args: errors.append(_args))
    app = settings_ui.SettingsApp()
    try:
        app.suppress_process_var.set(True)
        assert app._save_current() is False
        assert errors and "process name" in str(errors[-1])
        errors.clear()

        app.suppress_process_name_var.set("x" * 16)
        assert app._save_current() is False
        assert errors and "15 characters" in str(errors[-1])
        errors.clear()

        app.suppress_process_name_var.set("mpv")
        app.idle_only_var.set(True)
        app.idle_seconds_var.set("not-a-number")
        assert app._save_current() is False
        assert errors and "whole number" in str(errors[-1])
        errors.clear()

        app.idle_seconds_var.set("9999999")
        assert app._save_current() is False
        assert errors and "between 0" in str(errors[-1])

        saved = settings_ui.load_config().get_profile("Default")
        assert saved.suppress_process == ""
        assert saved.idle_only is False
    finally:
        app.destroy()


def test_settings_loads_run_conditions_from_saved_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    saved = settings_ui.Config(
        active_profile="Default",
        profiles={
            "Default": settings_ui.Profile(
                name="Default",
                suppress_process="mpv",
                suppress_on_battery=True,
                suppress_remote_session=True,
                idle_only=True,
                idle_seconds=420,
                suppress_when_locked=True,
            )
        },
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui, "load_config", lambda: saved)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.suppress_process_var.get() is True
        assert app.suppress_process_name_var.get() == "mpv"
        assert app.suppress_battery_var.get() is True
        assert app.suppress_remote_var.get() is True
        assert app.idle_only_var.get() is True
        assert app.idle_seconds_var.get() == "420"
        assert app.suppress_locked_var.get() is True
    finally:
        app.destroy()


def test_settings_mirror_lockscreen_toggles_saves_and_reloads(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        # Off by default, visible on the rotation tab inside the pinned window.
        assert app.mirror_lockscreen_var.get() is False
        assert is_descendant(app.mirror_lockscreen_checkbutton, app.rotation_tab)
        assert app.mirror_lockscreen_checkbutton.winfo_ismapped()
        assert app.mirror_lockscreen_checkbutton.winfo_width() >= app.mirror_lockscreen_checkbutton.winfo_reqwidth()

        app.mirror_lockscreen_var.set(True)
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.mirror_lockscreen is True

        app._load_profile("Default")
        assert app.mirror_lockscreen_var.get() is True
    finally:
        app.destroy()


def test_settings_loads_mirror_lockscreen_from_saved_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    saved = settings_ui.Config(
        active_profile="Default",
        profiles={
            "Default": settings_ui.Profile(
                name="Default",
                mirror_lockscreen=True,
            )
        },
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui, "load_config", lambda: saved)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.mirror_lockscreen_var.get() is True
    finally:
        app.destroy()


def test_settings_overlay_calendar_toggles_saves_and_reloads(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)

    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.overlays_tab)
        app.update()
        # Off by default, visible on the overlays tab inside the pinned window.
        assert app.overlay_calendar_var.get() is False
        assert app.overlay_calendar_position_var.get() == "Bottom right"
        assert app.overlay_calendar_view_var.get() == "One month"
        assert is_descendant(app.overlay_calendar_checkbutton, app.overlays_tab)
        assert app.overlay_calendar_checkbutton.winfo_ismapped()
        assert app.overlay_calendar_checkbutton.winfo_width() >= app.overlay_calendar_checkbutton.winfo_reqwidth()
        assert app.overlay_calendar_position_combo.winfo_ismapped()
        assert app.overlay_calendar_position_combo.winfo_width() >= app.overlay_calendar_position_combo.winfo_reqwidth()
        assert app.overlay_calendar_view_combo.winfo_ismapped()
        assert app.overlay_calendar_view_combo.winfo_width() >= app.overlay_calendar_view_combo.winfo_reqwidth()

        app.overlay_calendar_var.set(True)
        # Select the position and view through the real widgets (a user's
        # dropdown choices), not the backing StringVars: the save path must
        # pick up the combo displays.
        app.overlay_calendar_position_combo.set("Top left")
        app.overlay_calendar_view_combo.set("Three months")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.overlay_calendar is True
        assert saved.overlay_calendar_position == "top-left"
        assert saved.overlay_calendar_view == "three-month"

        # Change the widgets, then reload from the saved profile.
        app.overlay_calendar_var.set(False)
        app.overlay_calendar_position_combo.set("Bottom right")
        app.overlay_calendar_view_combo.set("One month")
        app._load_profile("Default")
        assert app.overlay_calendar_var.get() is True
        assert app.overlay_calendar_position_var.get() == "Top left"
        assert app.overlay_calendar_view_var.get() == "Three months"
        # The dropdown displays reflect the saved position and view after reload.
        assert app.overlay_calendar_position_combo.get() == "Top left"
        assert app.overlay_calendar_view_combo.get() == "Three months"
    finally:
        app.destroy()


def test_settings_loads_overlay_calendar_from_saved_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    saved = settings_ui.Config(
        active_profile="Default",
        profiles={
            "Default": settings_ui.Profile(
                name="Default",
                overlay_calendar=True,
                overlay_calendar_position="bottom-left",
                overlay_calendar_view="three-month",
            )
        },
    )
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui, "load_config", lambda: saved)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.overlay_calendar_var.get() is True
        assert app.overlay_calendar_position_var.get() == "Bottom left"
        assert app.overlay_calendar_view_var.get() == "Three months"
        # The dropdown displays match the saved position and view on startup.
        assert app.overlay_calendar_position_combo.get() == "Bottom left"
        assert app.overlay_calendar_view_combo.get() == "Three months"
    finally:
        app.destroy()


def test_apply_next_aborts_when_save_fails(monkeypatch):
    called = False

    def fail_if_called(*_args, **_kwargs):
        nonlocal called
        called = True

    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "profile_var", _Var("P"))
    setattr(
        dummy,
        "config_data",
        Config(active_profile="P", profiles={"P": Profile(name="P", desktop="unknown")}),
    )
    setattr(dummy, "_save_current", lambda **_kwargs: False)
    monkeypatch.setattr(settings_ui, "switch_once", fail_if_called)

    settings_ui.SettingsApp._apply_next(dummy)

    assert called is False


def test_export_current_wallpaper_uses_png_dialog_and_service(monkeypatch, tmp_path):
    destination = tmp_path / "current-background.png"
    dialogs = []
    saves = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "status_var", _Var("Ready."))

    monkeypatch.setattr(
        settings_ui.filedialog,
        "asksaveasfilename",
        lambda **kwargs: dialogs.append(kwargs) or str(destination),
    )
    monkeypatch.setattr(
        settings_ui,
        "save_current_wallpaper",
        lambda path, *, overwrite=False: saves.append((path, overwrite)) or destination,
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("wallpaper feedback must be non-modal")),
    )

    settings_ui.SettingsApp._export_current_wallpaper(dummy)

    assert dialogs[0]["parent"] is dummy
    assert dialogs[0]["defaultextension"] == ".png"
    assert dialogs[0]["initialfile"].endswith(".png")
    assert dialogs[0]["confirmoverwrite"] is False
    assert ("PNG image", "*.png") in dialogs[0]["filetypes"]
    assert saves == [(destination, False)]
    assert dummy.status_var.get().startswith("Saved the current wallpaper to ")


def test_export_current_wallpaper_confirms_file_created_after_dialog(monkeypatch, tmp_path):
    destination = tmp_path / "raced.png"
    saves = []
    confirmations = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "status_var", _Var("Ready."))

    def fake_save(path, *, overwrite=False):
        saves.append((path, overwrite))
        if not overwrite:
            destination.write_bytes(b"created after the dialog returned")
            raise FileExistsError(f"Destination already exists: {destination}")
        destination.write_bytes(b"replacement")
        return destination

    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_kwargs: str(destination))
    monkeypatch.setattr(settings_ui, "save_current_wallpaper", fake_save)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda title, message, **kwargs: confirmations.append((title, message, kwargs)) or True,
    )
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)

    settings_ui.SettingsApp._export_current_wallpaper(dummy)

    assert saves == [(destination, False), (destination, True)]
    assert confirmations and confirmations[0][0] == "Replace existing file?"
    assert str(destination) in confirmations[0][1]
    assert confirmations[0][2]["parent"] is dummy
    assert destination.read_bytes() == b"replacement"


def test_export_current_wallpaper_declining_overwrite_preserves_file(monkeypatch, tmp_path):
    destination = tmp_path / "existing.png"
    destination.write_bytes(b"keep me")
    saves = []
    dummy = object.__new__(settings_ui.SettingsApp)

    def fake_save(path, *, overwrite=False):
        saves.append((path, overwrite))
        if overwrite:
            raise AssertionError("declining replacement must not force an overwrite")
        raise FileExistsError(f"Destination already exists: {destination}")

    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_kwargs: str(destination))
    monkeypatch.setattr(settings_ui, "save_current_wallpaper", fake_save)
    monkeypatch.setattr(settings_ui.messagebox, "askyesno", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("declined replacement is not a save")),
    )

    settings_ui.SettingsApp._export_current_wallpaper(dummy)

    assert saves == [(destination, False)]
    assert destination.read_bytes() == b"keep me"


def test_export_current_wallpaper_cancel_is_side_effect_free(monkeypatch):
    dummy = object.__new__(settings_ui.SettingsApp)
    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_kwargs: "")
    monkeypatch.setattr(
        settings_ui,
        "save_current_wallpaper",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("cancel must not export")),
    )

    settings_ui.SettingsApp._export_current_wallpaper(dummy)


def test_export_current_wallpaper_reports_service_errors(monkeypatch, tmp_path):
    destination = tmp_path / "current.png"
    errors = []
    dummy = object.__new__(settings_ui.SettingsApp)
    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_kwargs: str(destination))
    monkeypatch.setattr(
        settings_ui,
        "save_current_wallpaper",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("nothing to save")),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message, kwargs)),
    )

    settings_ui.SettingsApp._export_current_wallpaper(dummy)

    assert errors and errors[0][0] == "Save current wallpaper failed"
    assert "nothing to save" in errors[0][1]


def test_about_dialog_reports_version_and_project(monkeypatch):
    messages = []
    dummy = object.__new__(settings_ui.SettingsApp)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **kwargs: messages.append((title, message, kwargs)),
    )

    settings_ui.SettingsApp._show_about(dummy)

    assert messages and messages[0][0] == "About Mint Background Switcher"
    assert f"Version {settings_ui.__version__}" in messages[0][1]
    assert settings_ui.PROJECT_URL in messages[0][1]
    assert messages[0][2]["parent"] is dummy


def test_shared_hard_drive_browse_adds_unique_folder():
    calls = []

    def fake_ask_folder(**kwargs):
        calls.append(kwargs)
        return "/media/example/Photos"

    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_shared_sources_display", ["/tmp/example/Pictures"])
    setattr(dummy, "_ask_folder", fake_ask_folder)

    settings_ui.SettingsApp._add_shared_folder_from_root(dummy)
    settings_ui.SettingsApp._add_shared_folder_from_root(dummy)

    assert calls[0]["initialdir"] == "/"
    assert calls[0]["title"]
    assert dummy._shared_sources_display == ["/tmp/example/Pictures", "/media/example/Photos"]


def test_add_shared_picture_validates_and_reports_selection(monkeypatch, tmp_path):
    picture = tmp_path / "selected picture.PNG"
    Image.new("RGB", (16, 10), (20, 80, 140)).save(picture)
    dialogs = []
    errors = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_shared_sources_display", ["/tmp/example/Pictures"])
    setattr(dummy, "status_var", _Var("Ready."))
    monkeypatch.setattr(
        settings_ui.filedialog,
        "askopenfilename",
        lambda **kwargs: dialogs.append(kwargs) or str(picture),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("add feedback must be non-modal")),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message, kwargs)),
    )

    settings_ui.SettingsApp._add_shared_picture(dummy)

    assert dialogs[0]["parent"] is dummy
    assert dialogs[0]["title"] == "Add an individual wallpaper picture"
    assert ("Supported pictures", settings_ui.SUPPORTED_PICTURE_PATTERNS) in dialogs[0]["filetypes"]
    assert dummy._shared_sources_display == ["/tmp/example/Pictures", str(picture.resolve())]
    assert dummy.status_var.get().startswith("Added to the shared source list: ")

    settings_ui.SettingsApp._add_shared_picture(dummy)

    assert dummy.status_var.get().startswith("Picture already in the shared source list: ")
    assert errors == []


def test_add_shared_picture_rejects_unsupported_unreadable_or_missing_files(monkeypatch, tmp_path):
    unsupported = tmp_path / "notes.txt"
    unsupported.write_text("not a picture", encoding="utf-8")
    unreadable = tmp_path / "unreadable.png"
    unreadable.write_bytes(b"not a decodable picture")
    line_break = tmp_path / "line\nbreak.png"
    Image.new("RGB", (16, 10), (20, 80, 140)).save(line_break)
    selections = iter(
        (str(unsupported), str(unreadable), str(line_break), str(tmp_path / "missing.png"))
    )
    errors = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_shared_sources_display", [])
    monkeypatch.setattr(settings_ui.filedialog, "askopenfilename", lambda **_kwargs: next(selections))
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message, kwargs)),
    )

    settings_ui.SettingsApp._add_shared_picture(dummy)
    settings_ui.SettingsApp._add_shared_picture(dummy)
    settings_ui.SettingsApp._add_shared_picture(dummy)
    settings_ui.SettingsApp._add_shared_picture(dummy)

    assert dummy._shared_sources_display == []
    assert [title for title, _message, _kwargs in errors] == [
        "Could not add picture",
        "Could not add picture",
        "Could not add picture",
        "Could not add picture",
    ]
    assert "supported picture file" in errors[0][1]
    assert "could not be read" in errors[1][1]
    assert "line breaks" in errors[2][1]
    assert "Could not access" in errors[3][1]
    assert all(error[2]["parent"] is dummy for error in errors)


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_add_picture_is_visible_and_saves_individual_source(monkeypatch, tmp_path):
    picture = tmp_path / "favorite\u2028picture.png"
    Image.new("RGB", (16, 10), (20, 80, 140)).save(picture)
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.filedialog, "askopenfilename", lambda **_kwargs: str(picture))
    messages = []
    errors = []
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **kwargs: messages.append((title, message, kwargs)),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message, kwargs)),
    )
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()

        assert app.shared_add_picture_button.cget("text") == "Add picture..."
        assert app.shared_add_picture_button.winfo_ismapped()
        assert app.shared_add_picture_button.winfo_width() > 1
        assert (
            app.shared_add_picture_button.winfo_x() + app.shared_add_picture_button.winfo_width()
            <= app.shared_add_picture_button.master.winfo_width()
        )

        app.shared_add_picture_button.invoke()
        app.profile_save_button.invoke()

        assert str(picture.resolve()) in app._shared_sources_display
        assert str(picture.resolve()) in settings_ui.load_config().get_profile("Default").shared_folders
        assert app.status_var.get() == "Saved profile 'Default'."
        assert errors == []
    finally:
        app.destroy()


def test_monitor_folder_flow_browses_then_asks_for_screen():
    events = []
    dummy = object.__new__(settings_ui.SettingsApp)
    tree = _Tree()
    setattr(dummy, "monitor_folder_var", _Var("DP-1"))
    setattr(dummy, "monitor_folders_data", {"DP-1": ["/old/dp"], "HDMI-1": ["/old/hdmi"]})
    setattr(dummy, "monitor_assignments_tree", tree)
    setattr(dummy, "_ask_folder", lambda **_kwargs: events.append("folder") or "/mnt/wallpapers")
    setattr(dummy, "_choose_monitor_for_folder", lambda folder: events.append(("screen", folder)) or "HDMI-1")

    settings_ui.SettingsApp._add_monitor_folder_from_root(dummy)

    assert events == ["folder", ("screen", "/mnt/wallpapers")]
    assert dummy.monitor_folders_data == {
        "DP-1": ["/old/dp"],
        "HDMI-1": ["/old/hdmi", "/mnt/wallpapers"],
    }
    assert dummy.monitor_folder_var.get() == "HDMI-1"
    assert [row[:2] for row in tree.rows] == [
        ["DP-1", "/old/dp"],
        ["HDMI-1", "/old/hdmi"],
        ["HDMI-1", "/mnt/wallpapers"],
    ]


def test_monitor_browse_creates_new_assignment(monkeypatch):
    messages = []
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message: messages.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    dummy = object.__new__(settings_ui.SettingsApp)
    tree = _Tree()
    setattr(dummy, "monitor_folder_var", _Var("HDMI-1"))
    setattr(dummy, "monitor_folders_data", {})
    setattr(dummy, "monitor_assignments_tree", tree)
    setattr(dummy, "_ask_folder", lambda **_kwargs: "/mnt/wallpapers")
    setattr(dummy, "_choose_monitor_for_folder", lambda folder: "HDMI-1")

    settings_ui.SettingsApp._add_monitor_folder_from_root(dummy)

    assert errors == []
    assert dummy.monitor_folders_data == {"HDMI-1": ["/mnt/wallpapers"]}
    assert dummy.monitor_folder_var.get() == "HDMI-1"
    assert [row[:2] for row in tree.rows] == [["HDMI-1", "/mnt/wallpapers"]]
    # The add flow reports no success dialog (pre-existing behavior); a failure
    # would surface as a showerror and is asserted away above.
    assert messages == []


def test_remove_monitor_folder_removes_only_selected_assignment():
    dummy = object.__new__(settings_ui.SettingsApp)
    tree = _Tree()
    setattr(dummy, "monitor_assignments_tree", tree)
    setattr(dummy, "monitor_folders_data", {"DP-1": ["/a", "/b"], "HDMI-1": ["/c"]})

    settings_ui.SettingsApp._remove_monitor_folder(dummy, "DP-1", "/a")

    assert dummy.monitor_folders_data == {"DP-1": ["/b"], "HDMI-1": ["/c"]}
    assert [row[:2] for row in tree.rows] == [["DP-1", "/b"], ["HDMI-1", "/c"]]


def test_remove_monitor_folder_dialog_can_delete_last_assignment():
    dummy = object.__new__(settings_ui.SettingsApp)
    tree = _Tree()
    setattr(dummy, "monitor_assignments_tree", tree)
    setattr(dummy, "monitor_folders_data", {"DP-1": ["/a"], "HDMI-1": ["/c"]})
    setattr(dummy, "_choose_monitor_folder_to_remove", lambda: ("DP-1", "/a"))

    settings_ui.SettingsApp._remove_monitor_folder_from_dialog(dummy)

    assert dummy.monitor_folders_data == {"HDMI-1": ["/c"]}
    assert [row[:2] for row in tree.rows] == [["HDMI-1", "/c"]]


def test_remove_monitor_folder_dialog_shows_message_when_empty(monkeypatch):
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must be non-modal")))
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "monitor_folders_data", {})
    setattr(dummy, "status_var", _Var("Ready."))

    assert settings_ui.SettingsApp._choose_monitor_folder_to_remove(dummy) is None
    assert dummy.status_var.get() == "There are no per-monitor folder assignments to remove."


def test_new_profile_prompts_for_name_and_saves(monkeypatch):
    saved = []
    loaded = []
    monkeypatch.setattr(settings_ui, "save_config", lambda cfg: saved.append(cfg.active_profile))
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "config_data", settings_ui.Config(active_profile="Default", profiles={"Default": settings_ui.Profile(name="Default")}))
    setattr(dummy, "profile_var", _Var("Default"))
    setattr(dummy, "profile_combo", _Combo())
    setattr(dummy, "_ask_profile_name", lambda *_args, **_kwargs: "Travel")
    setattr(dummy, "_load_profile", lambda name: loaded.append(name))

    settings_ui.SettingsApp._new_profile(dummy)

    assert "Travel" in dummy.config_data.profiles
    assert dummy.config_data.active_profile == "Travel"
    assert dummy.profile_var.get() == "Travel"
    assert saved == ["Travel"]
    assert loaded == ["Travel"]


def test_rename_profile_preserves_current_form_settings_and_saves(monkeypatch):
    saved = []
    loaded = []
    errors = []
    monkeypatch.setattr(settings_ui, "save_config", lambda cfg: saved.append(cfg.active_profile))
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    old_profile = settings_ui.Profile(
        name="Old",
        mode="shared",
        shared_folders=["/old-shared"],
        monitor_folders={"DP-1": ["/old"]},
        desktop="cinnamon",
    )
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "config_data", settings_ui.Config(active_profile="Old", profiles={"Old": old_profile}))
    setattr(dummy, "profile_var", _Var("Old"))
    setattr(dummy, "profile_combo", _Combo())
    setattr(dummy, "interval_var", _Var("15"))
    setattr(dummy, "mode_var", _Var("per-monitor"))
    setattr(dummy, "recursive_var", _Var(False))
    setattr(dummy, "hotkey_var", _Var("<Primary><Alt>x"))
    setattr(dummy, "next_hotkey_var", _Var("<Primary><Alt>n"))
    setattr(dummy, "pause_hotkey_var", _Var("<Primary><Alt>p"))
    setattr(dummy, "desktop_var", _Var("mate"))
    setattr(dummy, "effect_var", _Var("grayscale"))
    setattr(dummy, "bar_color_var", _Var("auto"))
    setattr(dummy, "fit_mode_var", _Var("Fit with bars"))
    setattr(dummy, "_shared_sources_display", ["/new-shared"])
    setattr(dummy, "monitor_folders_data", {"HDMI-1": ["/new-monitor"]})
    setattr(dummy, "_ask_profile_name", lambda *_args, **_kwargs: "Travel")
    setattr(dummy, "_load_profile", lambda name: loaded.append(name))

    settings_ui.SettingsApp._rename_profile(dummy)

    assert errors == []
    assert "Old" not in dummy.config_data.profiles
    renamed = dummy.config_data.profiles["Travel"]
    assert renamed.name == "Travel"
    assert renamed.interval_minutes == 15.0
    assert renamed.mode == "per-monitor"
    assert renamed.recursive is False
    assert renamed.shared_folders == ["/new-shared"]
    assert renamed.monitor_folders == {"HDMI-1": ["/new-monitor"]}
    assert renamed.black_hotkey == "<Primary><Alt>x"
    assert renamed.next_hotkey == "<Primary><Alt>n"
    assert renamed.pause_hotkey == "<Primary><Alt>p"
    assert renamed.desktop == "mate"
    assert renamed.effect == "grayscale"
    assert renamed.bar_color == "auto"
    assert dummy.profile_var.get() == "Travel"
    assert saved == ["Travel"]
    assert loaded == ["Travel"]


def test_rename_profile_cancel_has_no_save_side_effect(monkeypatch):
    saved = []
    dummy = object.__new__(settings_ui.SettingsApp)
    old_profile = settings_ui.Profile(name="Old", shared_folders=["/old"])
    setattr(dummy, "config_data", settings_ui.Config(active_profile="Old", profiles={"Old": old_profile}))
    setattr(dummy, "profile_var", _Var("Old"))
    setattr(dummy, "_ask_profile_name", lambda *_args, **_kwargs: None)
    setattr(dummy, "_save_current", lambda **_kwargs: (_ for _ in ()).throw(AssertionError("cancel should not save")))
    monkeypatch.setattr(settings_ui, "save_config", lambda cfg: saved.append(cfg.active_profile))

    settings_ui.SettingsApp._rename_profile(dummy)

    assert saved == []
    assert dummy.config_data.active_profile == "Old"
    assert dummy.config_data.profiles == {"Old": old_profile}


def test_blank_or_duplicate_profile_name_is_rejected(monkeypatch):
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "config_data", settings_ui.Config(active_profile="A", profiles={"A": settings_ui.Profile(name="A")}))

    assert settings_ui.SettingsApp._validated_profile_name(dummy, "  ") is None
    assert settings_ui.SettingsApp._validated_profile_name(dummy, "A") is None
    assert [title for title, _message in errors] == ["Invalid profile name", "Profile exists"]


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_exposes_working_folder_controls_at_1024x768(monkeypatch, tmp_path):
    cache = tmp_path / "cache"
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(cache))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()

        assert app.working_directory_var.get() == str(cache.absolute())
        assert app.shared_add_picture_button.winfo_ismapped()
        assert app.shared_add_picture_button.winfo_width() > 1

        app.notebook.select(app.storage_tab)
        app.update_idletasks()
        app.update()
        for widget in (
            app.working_directory_entry,
            app.working_browse_button,
            app.working_create_button,
            app.working_use_button,
            app.working_cancel_button,
            app.apply_button,
            app.black_button,
            app.export_button,
            app.close_button,
        ):
            assert widget.winfo_ismapped()
            assert widget.winfo_width() > 1
        active_status = app.working_status_var.get()
        assert "source images remain" in active_status.lower()
        assert active_status == settings_ui._active_working_directory_status(cache.absolute())
        app.working_directory_var.set(str(tmp_path / "different-working-folder"))
        assert app.working_status_var.get() == active_status
        assert app.winfo_x() >= 0
        assert app.winfo_y() >= 0
        assert app.winfo_x() + app.winfo_width() <= app.winfo_screenwidth()
        assert app.winfo_y() + app.winfo_height() <= app.winfo_screenheight()
        assert app.winfo_reqwidth() <= app.winfo_width()
        assert app.winfo_reqheight() <= app.winfo_height()
        assert app.close_button.winfo_rooty() + app.close_button.winfo_height() <= app.winfo_rooty() + app.winfo_height()
    finally:
        app.destroy()


def test_create_working_folder_explicitly_creates_one_child(monkeypatch, tmp_path):
    parent = tmp_path / "external"
    parent.mkdir()
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "config_data", settings_ui.Config())
    setattr(dummy, "working_directory_var", _Var(""))
    setattr(dummy, "working_status_var", _Var(""))
    setattr(dummy, "_ask_folder", lambda **_kwargs: str(parent))
    monkeypatch.setattr(settings_ui.simpledialog, "askstring", lambda *_args, **_kwargs: "MBS Working Files")

    settings_ui.SettingsApp._create_working_directory(dummy)

    created = parent / "MBS Working Files"
    assert created.is_dir()
    assert (created / settings_ui.MARKER_FILENAME).is_file()
    assert dummy.working_directory_var.get() == str(created.resolve())
    assert "created" in dummy.working_status_var.get().lower()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_typed_missing_working_folder_requires_confirmation_and_existing_parent(monkeypatch, tmp_path):
    source = tmp_path / "cache"
    parent = tmp_path / "external"
    parent.mkdir()
    target = parent / "Typed MBS Working Files"
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(source))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    confirmations = []
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda title, message, **kwargs: confirmations.append((title, message, kwargs)) or True,
    )
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()
    try:
        app.working_directory_var.set(str(target))
        app._use_working_directory()
        _pump_until(app, lambda: not app._migration_busy)

        assert target.is_dir()
        assert (target / settings_ui.MARKER_FILENAME).is_file()
        assert settings_ui.load_config().working_directory == str(target.resolve())
        assert len(confirmations) == 1
        assert "will be created" in confirmations[0][1]
    finally:
        app.destroy()


def test_typed_working_folder_with_missing_parent_is_rejected_without_confirmation(monkeypatch, tmp_path):
    target = tmp_path / "missing-parent" / "MBS"
    errors = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "config_data", settings_ui.Config())
    setattr(dummy, "working_directory_var", _Var(str(target)))
    setattr(dummy, "working_status_var", _Var(""))
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message, kwargs)),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("missing parent must not prompt")),
    )

    settings_ui.SettingsApp._use_working_directory(dummy)

    assert not target.exists()
    assert errors and errors[0][0] == "Working folder parent missing"


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_working_folder_migration_runs_off_tk_thread_and_retains_source(monkeypatch, tmp_path):
    source = tmp_path / "cache"
    source.mkdir()
    active = source / "Default-active-0.png"
    active.write_bytes(b"generated wallpaper")
    target = tmp_path / "external" / "MBS"
    target.parent.mkdir()
    target.mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(source))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    gate = threading.Event()
    real_migrate = settings_ui.migrate_working_directory

    def delayed_migration(*args, **kwargs):
        assert gate.wait(timeout=2)
        return real_migrate(*args, **kwargs)

    monkeypatch.setattr(settings_ui, "migrate_working_directory", delayed_migration)
    monkeypatch.setattr(settings_ui.messagebox, "askyesno", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("migration feedback must be non-modal")),
    )
    app = settings_ui.SettingsApp()
    try:
        app.working_directory_var.set(str(target))
        app._use_working_directory()
        app.update()

        assert app._migration_busy is True
        assert app._migration_worker is not None
        assert app._migration_worker.daemon is False
        assert app._migration_worker.is_alive()
        assert app.update_button.winfo_exists()

        gate.set()
        _pump_until(app, lambda: not app._migration_busy)

        assert settings_ui.load_config().working_directory == str(target.resolve())
        assert active.read_bytes() == b"generated wallpaper"
        assert (target / active.name).read_bytes() == b"generated wallpaper"
        assert app.status_var.get().startswith("MBS now uses")
        status = app.status_var.get()
        full_head = "MBS now uses " + str(target.resolve())
        if len(full_head) >= settings_ui.STATUS_TEXT_LIMIT:
            # The status line caps at STATUS_TEXT_LIMIT and elides the tail.
            # With long host tmp paths the full directory may not fit, so
            # assert the new directory is reported up to the cap, elided.
            assert status == full_head[: settings_ui.STATUS_TEXT_LIMIT - 1].rstrip() + "…"
        else:
            assert str(target.resolve()) in status
    finally:
        gate.set()
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_apply_next_runs_off_tk_thread(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    gate = threading.Event()
    infos = []

    def delayed_apply(_profile, **kwargs):
        kwargs["progress"](500, "/photos/500.jpg")
        assert gate.wait(timeout=2)
        return SimpleNamespace(wallpaper="/tmp/background.png")

    monkeypatch.setattr(settings_ui, "switch_once", delayed_apply)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **kwargs: infos.append((title, message, kwargs)),
    )
    app = settings_ui.SettingsApp()
    try:
        app._apply_next()
        assert app.apply_button.cget("text") == "Applying..."
        app.update()
        assert app._apply_busy is True
        assert app._apply_worker is not None
        assert app._apply_worker.daemon is False
        assert app._apply_worker.is_alive()
        for button in (
            app.apply_button,
            app.black_button,
            app.export_button,
            app.profile_save_button,
            app.working_use_button,
            app.close_button,
        ):
            assert "disabled" in button.state()

        _pump_until(app, lambda: app.apply_button.cget("text") == "Scanning... 500")

        app._request_close()
        assert app._apply_cancel.is_set()
        assert app.winfo_exists()
        assert infos and infos[-1][0] == "Operation in progress"

        gate.set()
        _pump_until(app, lambda: not app._apply_busy)
        assert app.apply_button.cget("text") == "Save & Apply Now"
        assert "disabled" not in app.black_button.state()
    finally:
        gate.set()
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_public_collection_download_runs_off_tk_thread_and_adds_saved_source(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    gate = threading.Event()
    started = threading.Event()
    messages = []

    def delayed_download(slug, destination, count, *, cancelled, progress, proxy=""):
        assert slug == "nasa-space"
        assert proxy == ""  # no proxy saved: direct connection
        assert count == 10
        destination = Path(destination)
        started.set()
        progress(1, count, "Nebula")
        assert gate.wait(timeout=2)
        assert not cancelled()
        destination.mkdir(parents=True)
        image = destination / "nebula.jpg"
        image.write_bytes(b"image")
        manifest = destination / settings_ui.public_collections.MANIFEST_FILENAME
        manifest.write_text("{}\n", encoding="utf-8")
        return settings_ui.public_collections.CollectionDownloadResult(
            settings_ui.public_collections.collection_by_slug(slug),
            destination,
            manifest,
            (image,),
            1,
            0,
            9,
        )

    monkeypatch.setattr(settings_ui.public_collections, "download_public_collection", delayed_download)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **kwargs: messages.append((title, message, kwargs)),
    )
    app = settings_ui.SettingsApp()
    try:
        app.config_data.profiles["Other"] = settings_ui.Profile(
            name="Other",
            shared_folders=[str(tmp_path / "Other Pictures")],
        )
        app._refresh_profiles()
        app.notebook.select(app.collections_tab)
        app.update_idletasks()
        assert app.collections_download_button.winfo_ismapped()
        assert app.collections_cancel_button.winfo_ismapped()
        assert app.collections_combo.winfo_ismapped()
        assert app.collections_count_spinbox.winfo_ismapped()
        assert app.collections_add_source_checkbutton.winfo_ismapped()
        app.collections_count_var.set(10)
        app.collections_root_var.set(str(tmp_path / "Public Collections"))
        app.collections_add_source_var.set(True)

        app._download_public_collection()
        assert started.wait(2)
        app.update()
        assert app._collection_busy is True
        assert app._collection_worker is not None
        assert app._collection_worker.daemon is False
        assert app._collection_worker.is_alive()
        assert "disabled" in app.profile_combo.state()
        assert app.profile_var.get() == "Default"
        assert app.collections_profile_scope_var.get() == (
            "Optional source setup targets the selected profile: “Default”."
        )
        assert "disabled" in app.collections_download_button.state()
        assert "disabled" not in app.collections_cancel_button.state()
        _pump_until(app, lambda: app.collections_status_var.get() == "Downloading 1/10: Nebula")

        gate.set()
        _pump_until(app, lambda: not app._collection_busy)

        destination = (tmp_path / "Public Collections" / "nasa-space").absolute()
        saved_config = settings_ui.load_config()
        assert str(destination) in saved_config.get_profile("Default").shared_folders
        assert str(destination) not in saved_config.get_profile("Other").shared_folders
        assert saved_config.get_profile("Other").shared_folders == [str(tmp_path / "Other Pictures")]
        assert "disabled" not in app.profile_combo.state()
        assert "readonly" in app.profile_combo.state()
        assert messages and messages[-1][0] == "Collection downloaded"
        assert "1 new" in messages[-1][1]
        assert "9 could not" in messages[-1][1]
    finally:
        gate.set()
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_public_collection_close_requests_cancellation_and_waits_for_worker(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    started = threading.Event()
    messages = []

    def cancellable_download(_slug, _destination, _count, *, cancelled, progress, proxy=""):
        started.set()
        progress(0, 10, "Searching collection...")
        deadline = time.monotonic() + 2
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.01)
        if cancelled():
            raise settings_ui.public_collections.CollectionDownloadCancelled("cancelled")
        raise AssertionError("cancellation was not requested")

    monkeypatch.setattr(settings_ui.public_collections, "download_public_collection", cancellable_download)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **kwargs: messages.append((title, message, kwargs)),
    )
    app = settings_ui.SettingsApp()
    try:
        app.collections_count_var.set(10)
        app.collections_root_var.set(str(tmp_path / "Public Collections"))
        app._download_public_collection()
        assert started.wait(2)

        app._request_close()

        assert app._collection_cancel.is_set()
        assert app.winfo_exists()
        assert messages and messages[-1][0] == "Operation in progress"
        _pump_until(app, lambda: not app._collection_busy)
        assert "cancelled" in app.collections_status_var.get().lower()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_public_collection_download_uses_saved_web_proxy(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    proxies: list[str] = []
    errors = []

    def recording_download(_slug, _destination, _count, *, cancelled, progress, proxy=""):
        proxies.append(proxy)
        raise settings_ui.public_collections.CollectionDownloadError("stopped by the test")

    monkeypatch.setattr(settings_ui.public_collections, "download_public_collection", recording_download)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message)),
    )
    app = settings_ui.SettingsApp()
    try:
        app.web_proxy_var.set("127.0.0.1:3128")
        app._apply_web_proxy()
        assert app.config_data.web_proxy == "http://127.0.0.1:3128"
        app.collections_count_var.set(10)
        app.collections_root_var.set(str(tmp_path / "Public Collections"))
        app._download_public_collection()
        _pump_until(app, lambda: bool(proxies) and not app._collection_busy)
        # the download worker routes through the proxy saved on the Storage page
        assert proxies == ["http://127.0.0.1:3128"]
        assert errors and errors[-1][0] == "Collection download failed"
    finally:
        import gc

        app.destroy()
        del app
        gc.collect()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_exposes_update_and_rollback_controls(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.update_button.cget("text") == "Check for Updates..."
        assert not app.update_button.winfo_ismapped()
        app.notebook.select(app.about_tab)
        app.update_idletasks()
        assert app.update_button.winfo_ismapped()
        assert app.rollback_button.cget("text") == "Roll Back..."
        assert app.rollback_button.winfo_ismapped()
        assert "disabled" in app.rollback_button.state()
        assert "managed updates" in app.update_status_var.get().lower()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_update_worker_keeps_tk_responsive_and_reports_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    gate = threading.Event()
    errors = []
    infos = []

    def fail_after_release():
        assert gate.wait(timeout=2)
        raise settings_ui.updater.UpdateError("network unavailable")

    monkeypatch.setattr(settings_ui.updater, "check_for_updates", lambda _version: fail_after_release())
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **kwargs: errors.append((title, message, kwargs)),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **kwargs: infos.append((title, message, kwargs)),
    )
    app = settings_ui.SettingsApp()
    try:
        app._check_for_updates()
        app.update()
        assert app.update_button.cget("text") == "Checking..."
        assert "disabled" in app.update_button.state()
        gate.set()
        deadline = time.monotonic() + 3
        while app._update_busy and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        assert app._update_busy is False
        assert "disabled" not in app.update_button.state()
        assert errors and errors[0][0] == "Update check failed"
        assert errors[0][1] == "network unavailable"
        assert infos == []
    finally:
        gate.set()
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_blocks_close_until_non_daemon_update_worker_finishes(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_INSTALL_ROOT", str(tmp_path / "managed"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    gate = threading.Event()
    messages = []
    closed = []
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda title, message, **kwargs: messages.append((title, message, kwargs)),
    )
    app = settings_ui.SettingsApp()
    real_destroy = app.destroy
    monkeypatch.setattr(app, "destroy", lambda: closed.append(True))
    try:
        app._start_update_task(
            "Installing...",
            lambda: gate.wait(timeout=2),
            lambda _result: None,
            "Update failed",
        )
        worker = app._update_worker
        assert worker is not None
        assert worker.daemon is False
        assert worker.is_alive()
        assert "disabled" in app.close_button.state()

        app._request_close()

        assert closed == []
        assert messages and messages[0][0] == "Update in progress"
        assert messages[0][2]["parent"] is app

        gate.set()
        deadline = time.monotonic() + 3
        while app._update_busy and time.monotonic() < deadline:
            app.update()
            time.sleep(0.01)
        worker.join(timeout=1)
        assert app._update_busy is False
        assert app._update_worker is None
        assert "disabled" not in app.close_button.state()

        app._request_close()
        assert closed == [True]
    finally:
        gate.set()
        real_destroy()


def test_update_check_prompts_to_install_newer_release(monkeypatch):
    release = settings_ui.updater.ReleaseInfo(
        "0.1.12",
        "v0.1.12",
        "a" * 40,
        "https://github.com/example/archive.tar.gz",
    )
    check = settings_ui.updater.UpdateCheck("0.1.11", release)
    prompts = []
    installs = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_install_checked_release", lambda selected: installs.append(selected))
    monkeypatch.setattr(settings_ui.updater, "is_managed_runtime", lambda: True)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda title, message, **kwargs: prompts.append((title, message, kwargs)) or True,
    )

    settings_ui.SettingsApp._handle_update_check(dummy, check)

    assert prompts and prompts[0][0] == "Update available"
    assert "0.1.11" in prompts[0][1] and "0.1.12" in prompts[0][1]
    assert prompts[0][2]["parent"] is dummy
    assert installs == [release]


def test_update_check_cancel_does_not_install(monkeypatch):
    release = settings_ui.updater.ReleaseInfo(
        "0.1.12",
        "v0.1.12",
        "a" * 40,
        "https://github.com/example/archive.tar.gz",
    )
    check = settings_ui.updater.UpdateCheck("0.1.11", release)
    installs = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_install_checked_release", lambda selected: installs.append(selected))
    monkeypatch.setattr(settings_ui.updater, "is_managed_runtime", lambda: True)
    monkeypatch.setattr(settings_ui.messagebox, "askyesno", lambda *_args, **_kwargs: False)

    settings_ui.SettingsApp._handle_update_check(dummy, check)

    assert installs == []


def test_up_to_date_unmanaged_copy_offers_managed_install(monkeypatch):
    release = settings_ui.updater.ReleaseInfo(
        settings_ui.__version__,
        f"v{settings_ui.__version__}",
        "b" * 40,
        "https://github.com/example/archive.tar.gz",
    )
    check = settings_ui.updater.UpdateCheck(settings_ui.__version__, release)
    prompts = []
    installs = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_install_checked_release", lambda selected: installs.append(selected))
    monkeypatch.setattr(settings_ui.updater, "is_managed_runtime", lambda: False)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda title, message, **kwargs: prompts.append((title, message, kwargs)) or True,
    )

    settings_ui.SettingsApp._handle_update_check(dummy, check)

    assert prompts and prompts[0][0] == "Set up managed updates"
    assert "managed copy" in prompts[0][1]
    assert installs == [release]


def test_up_to_date_managed_copy_reports_current_without_install(monkeypatch):
    release = settings_ui.updater.ReleaseInfo(
        settings_ui.__version__,
        f"v{settings_ui.__version__}",
        "c" * 40,
        "https://github.com/example/archive.tar.gz",
    )
    check = settings_ui.updater.UpdateCheck(settings_ui.__version__, release)
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(
        dummy,
        "_install_checked_release",
        lambda _selected: (_ for _ in ()).throw(AssertionError("up-to-date managed copy must not install")),
    )
    setattr(dummy, "status_var", _Var("Ready."))
    monkeypatch.setattr(settings_ui.updater, "is_managed_runtime", lambda: True)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("up-to-date feedback must be non-modal")),
    )

    settings_ui.SettingsApp._handle_update_check(dummy, check)

    assert dummy.status_var.get() == (
        f"Mint Background Switcher {settings_ui.__version__} is the latest public release."
    )


def test_successful_install_can_restart_into_managed_settings(monkeypatch, tmp_path):
    record = settings_ui.updater.InstallRecord("0.1.12", "d" * 40, "e" * 64, "2026-07-21T20:00:00+00:00", tmp_path)
    result = settings_ui.updater.InstallResult(
        record,
        None,
        tmp_path / "launcher",
        restarted_background_modes=("safe-start",),
    )
    restarts = []
    prompts = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_refresh_rollback_button", lambda: None)
    setattr(dummy, "_refresh_update_status", lambda: None)
    setattr(dummy, "_restart_managed_settings", lambda: restarts.append(True))
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda title, message, **kwargs: prompts.append((title, message, kwargs)) or True,
    )

    settings_ui.SettingsApp._handle_install_success(dummy, result)

    assert restarts == [True]
    assert prompts[0][0] == "Update installed"
    assert "background process was restarted automatically" in prompts[0][1].lower()
    assert "unsaved profile changes" in prompts[0][1].lower()


def test_successful_rollback_reports_rollback_before_restart(monkeypatch, tmp_path):
    record = settings_ui.updater.InstallRecord("0.1.11", "f" * 40, "a" * 64, "2026-07-21T20:00:00+00:00", tmp_path)
    previous = settings_ui.updater.InstallRecord("0.1.12", "e" * 40, "b" * 64, "2026-07-21T21:00:00+00:00", tmp_path / "new")
    result = settings_ui.updater.InstallResult(record, previous, tmp_path / "launcher")
    prompts = []
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_refresh_rollback_button", lambda: None)
    setattr(dummy, "_refresh_update_status", lambda: None)
    setattr(dummy, "_restart_managed_settings", lambda: None)
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda title, message, **kwargs: prompts.append((title, message, kwargs)) or False,
    )

    settings_ui.SettingsApp._handle_rollback_success(dummy, result)

    assert prompts[0][0] == "Rollback activated"
    assert "rolled back" in prompts[0][1].lower()
    assert "0.1.11" in prompts[0][1]


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_never_show_again_tab_excludes_removes_and_clears_current_wallpaper(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    picture = tmp_path / "wallpaper.png"
    picture.write_bytes(b"picture")
    monkeypatch.setattr(settings_ui, "current_source_images", lambda: [picture])
    confirmed = []
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askyesno",
        lambda title, message, **kwargs: (confirmed.append(title), True)[1],
    )
    expected = os.path.abspath(str(picture))
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.excluded_tab)
        app.update_idletasks()
        app.update()

        assert app.excluded_scope_label.winfo_ismapped()
        assert app.excluded_current_text.get("1.0", "end-1c") == str(picture)
        assert app.excluded_status_var.get() == "0 pictures will never show again for this profile."

        app.excluded_current_button.invoke()
        app.update()
        assert app.excluded_list.get(0, settings_ui.tk.END) == (expected,)
        assert settings_ui.get_excluded_images("Default") == [expected]
        assert app.config_data.profiles["Default"].excluded_images == [expected]
        assert app.excluded_status_var.get() == "Excluded 1 picture from the current wallpaper."

        app.excluded_current_button.invoke()
        app.update()
        assert app.excluded_status_var.get() == "The current wallpaper's pictures are already excluded."

        app.excluded_list.selection_set(0)
        app.excluded_remove_button.invoke()
        app.update()
        assert settings_ui.get_excluded_images("Default") == []
        assert app.excluded_status_var.get() == "Removed 1 picture from the never-show-again list."

        app.excluded_current_button.invoke()
        app.excluded_list.selection_set(0, settings_ui.tk.END)
        app.excluded_clear_button.invoke()
        app.update()
        assert confirmed == ["Clear never-show-again list"]
        assert settings_ui.get_excluded_images("Default") == []
        assert app.excluded_status_var.get() == "Cleared 1 picture from the never-show-again list."
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_saving_or_renaming_profile_preserves_never_show_again_list(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    picture = tmp_path / "wallpaper.png"
    picture.write_bytes(b"picture")
    monkeypatch.setattr(settings_ui, "current_source_images", lambda: [picture])
    saved = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **kwargs: saved.append((title, message)))
    expected = os.path.abspath(str(picture))
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.excluded_current_button.invoke()
        app.update()
        assert settings_ui.get_excluded_images("Default") == [expected]

        assert app._save_current(show_success=False) is True
        assert settings_ui.get_excluded_images("Default") == [expected]

        # Rename path: the rebuilt profile carries the list from the loaded profile.
        renamed = app._profile_from_fields("Renamed")
        assert renamed.excluded_images == [expected]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_current_pictures_dialog_never_show_again_marks_and_excludes_selection(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    sources = [first, second]
    monkeypatch.setattr(settings_ui, "current_source_images", lambda: list(sources))
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.current_pictures_button.invoke()
        app.update_idletasks()
        app.update()

        assert app.never_show_again_button.winfo_ismapped()
        assert app.current_pictures_list.get(0, settings_ui.tk.END) == (str(first), str(second))

        app.current_pictures_list.selection_clear(0, settings_ui.tk.END)
        app.current_pictures_list.selection_set(1)
        app.never_show_again_button.invoke()
        app.update()
        assert app.current_picture_status_var.get() == "Excluded 1 picture from the current wallpaper."
        assert settings_ui.get_excluded_images("Default") == [os.path.abspath(str(second))]
        assert app.current_pictures_list.get(0, settings_ui.tk.END) == (
            str(first),
            f"{second} [excluded]",
        )

        app.never_show_again_button.invoke()
        app.update()
        assert app.current_picture_status_var.get() == (
            "The selected pictures are already on the never-show-again list."
        )
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_hotkey_entries_are_visible_and_persist(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        for control in (
            app.next_hotkey_entry,
            app.pause_hotkey_entry,
            app.previous_hotkey_entry,
            app.hotkey_entry,
            app.register_hotkeys_button,
        ):
            assert control.winfo_ismapped()
            assert control.winfo_width() >= control.winfo_reqwidth()
            assert control.winfo_height() >= control.winfo_reqheight()

        assert app.next_hotkey_var.get() == "<Primary><Alt>n"
        assert app.pause_hotkey_var.get() == "<Primary><Alt>p"
        assert app.previous_hotkey_var.get() == "<Primary><Alt>Left"
        assert app.hotkey_var.get() == "<Primary><Alt>b"

        app.next_hotkey_var.set("<Ctrl>n")
        app.pause_hotkey_var.set("<Alt>p")
        app.previous_hotkey_var.set("<Ctrl>Left")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.next_hotkey == "<Ctrl>n"
        assert saved.pause_hotkey == "<Alt>p"
        assert saved.previous_hotkey == "<Ctrl>Left"
        assert saved.black_hotkey == "<Primary><Alt>b"

        app.next_hotkey_var.set("<Ctrl>x")
        app.pause_hotkey_var.set("<Ctrl>y")
        app.previous_hotkey_var.set("<Ctrl>Right")
        app._load_profile("Default")
        assert app.next_hotkey_var.get() == "<Ctrl>n"
        assert app.pause_hotkey_var.get() == "<Alt>p"
        assert app.previous_hotkey_var.get() == "<Ctrl>Left"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_post_switch_command_entry_is_visible_persists_and_rejects_invalid(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message))
    )
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.rotation_tab)
        app.update()
        assert app.post_switch_command_entry.winfo_ismapped()
        assert app.post_switch_command_entry.winfo_width() >= app.post_switch_command_entry.winfo_reqwidth()
        assert app.post_switch_command_entry.winfo_height() >= app.post_switch_command_entry.winfo_reqheight()
        assert app.post_switch_command_var.get() == ""

        # A valid command line persists and reloads.
        app.post_switch_command_var.set("/bin/echo hello world")
        assert app._save_current() is True
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.post_switch_command == "/bin/echo hello world"
        app._load_profile("Default")
        assert app.post_switch_command_var.get() == "/bin/echo hello world"

        # Over-long commands are rejected without saving.
        app.post_switch_command_var.set("x" * 301)
        assert app._save_current() is False
        assert errors and "at most 300 characters" in errors[-1][1]
        assert settings_ui.load_config().get_profile("Default").post_switch_command == "/bin/echo hello world"

        # Unbalanced quotes are rejected without saving.
        app.post_switch_command_var.set("/bin/echo 'unbalanced")
        assert app._save_current() is False
        assert errors and "balanced quotes" in errors[-1][1]
        assert settings_ui.load_config().get_profile("Default").post_switch_command == "/bin/echo hello world"

        # Empty command is allowed (disables the hook).
        app.post_switch_command_var.set("")
        assert app._save_current() is True
        assert settings_ui.load_config().get_profile("Default").post_switch_command == ""
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_register_hotkeys_button_reports_saved_bindings(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    infos, errors = [], []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **_kw: infos.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    calls = []
    monkeypatch.setattr(
        settings_ui,
        "register_all_cinnamon_hotkeys",
        lambda: calls.append(1) or {"next": [], "previous": [], "pause-resume": [], "black-screen": []},
    )
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update()
        app.next_hotkey_var.set("<Ctrl>n")
        app.register_hotkeys_button.invoke()
        _pump_until(app, lambda: bool(infos) or bool(errors))
        assert calls == [1]
        assert errors == []
        assert infos and infos[0][0] == "Hotkeys registered"
        message = infos[0][1]
        assert "Next: <Ctrl>n" in message
        assert "Previous: <Primary><Alt>Left" in message
        assert "Pause/Resume: <Primary><Alt>p" in message
        assert "Black screen: <Primary><Alt>b" in message
        saved = settings_ui.load_config().get_profile("Default")
        assert saved.next_hotkey == "<Ctrl>n"
        assert app.register_hotkeys_button.cget("state") != "disabled"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_register_hotkeys_reports_registration_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    infos, errors = [], []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **_kw: infos.append((title, message)))
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))

    def boom():
        raise RuntimeError("gsettings is required to register a Cinnamon hotkey")

    monkeypatch.setattr(settings_ui, "register_all_cinnamon_hotkeys", boom)
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update()
        app.register_hotkeys_button.invoke()
        _pump_until(app, lambda: bool(infos) or bool(errors))
        assert infos == []
        assert errors and errors[0][0] == "Register hotkeys failed"
        assert "gsettings is required" in errors[0][1]
    finally:
        app.destroy()


def test_save_current_persists_hotkey_bindings(monkeypatch):
    saved = []
    monkeypatch.setattr(settings_ui, "save_config", lambda cfg: saved.append(cfg))
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "profile_var", _Var("P"))
    setattr(dummy, "profile_combo", _Combo())
    setattr(dummy, "interval_var", _Var("10"))
    setattr(dummy, "mode_var", _Var("shared"))
    setattr(dummy, "recursive_var", _Var(True))
    setattr(dummy, "min_image_size_var", _Var("0"))
    setattr(dummy, "ignore_hidden_var", _Var(True))
    setattr(dummy, "ignore_patterns_var", _Var(""))
    setattr(dummy, "image_types_var", _Var("png,jpg"))
    setattr(dummy, "sequential_var", _Var(False))
    setattr(dummy, "match_orientation_var", _Var(False))
    setattr(dummy, "rotate_on_startup_var", _Var(False))
    setattr(dummy, "night_black_screen_var", _Var(False))
    setattr(dummy, "night_start_var", _Var("22:00"))
    setattr(dummy, "night_end_var", _Var("06:00"))
    setattr(dummy, "mirror_lockscreen_var", _Var(False))
    setattr(dummy, "suppress_process_var", _Var(False))
    setattr(dummy, "suppress_process_name_var", _Var(""))
    setattr(dummy, "suppress_battery_var", _Var(False))
    setattr(dummy, "suppress_remote_var", _Var(False))
    setattr(dummy, "idle_only_var", _Var(False))
    setattr(dummy, "idle_seconds_var", _Var("300"))
    setattr(dummy, "hotkey_var", _Var("<Ctrl>b"))
    setattr(dummy, "next_hotkey_var", _Var("<Super>n"))
    setattr(dummy, "pause_hotkey_var", _Var("<Super>p"))
    setattr(dummy, "desktop_var", _Var("auto"))
    setattr(dummy, "effect_var", _Var("none"))
    setattr(dummy, "bar_color_var", _Var("black"))
    setattr(dummy, "fit_mode_var", _Var("Fit with bars"))
    setattr(dummy, "_shared_sources_display", ["/shared"])
    setattr(dummy, "monitor_folders_data", {})
    setattr(dummy, "status_var", _Var("Ready."))
    setattr(dummy, "config_data", settings_ui.Config(active_profile="P", profiles={}))

    assert settings_ui.SettingsApp._save_current(dummy) is True
    profile = saved[0].profiles["P"]
    assert profile.black_hotkey == "<Ctrl>b"
    assert profile.next_hotkey == "<Super>n"
    assert profile.pause_hotkey == "<Super>p"


def test_save_current_partial_app_carries_forward_no_draw_zones(monkeypatch):
    # A partially constructed app (no Overlays page widgets) must save cleanly
    # and keep the saved profile's no-draw zones instead of wiping them.
    saved = []
    monkeypatch.setattr(settings_ui, "save_config", lambda cfg: saved.append(cfg))
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "profile_var", _Var("P"))
    setattr(dummy, "profile_combo", _Combo())
    setattr(dummy, "interval_var", _Var("10"))
    setattr(dummy, "mode_var", _Var("shared"))
    setattr(dummy, "recursive_var", _Var(True))
    setattr(dummy, "min_image_size_var", _Var("0"))
    setattr(dummy, "ignore_hidden_var", _Var(True))
    setattr(dummy, "ignore_patterns_var", _Var(""))
    setattr(dummy, "image_types_var", _Var("png,jpg"))
    setattr(dummy, "sequential_var", _Var(False))
    setattr(dummy, "match_orientation_var", _Var(False))
    setattr(dummy, "rotate_on_startup_var", _Var(False))
    setattr(dummy, "night_black_screen_var", _Var(False))
    setattr(dummy, "night_start_var", _Var("22:00"))
    setattr(dummy, "night_end_var", _Var("06:00"))
    setattr(dummy, "mirror_lockscreen_var", _Var(False))
    setattr(dummy, "suppress_process_var", _Var(False))
    setattr(dummy, "suppress_process_name_var", _Var(""))
    setattr(dummy, "suppress_battery_var", _Var(False))
    setattr(dummy, "suppress_remote_var", _Var(False))
    setattr(dummy, "idle_only_var", _Var(False))
    setattr(dummy, "idle_seconds_var", _Var("300"))
    setattr(dummy, "hotkey_var", _Var("<Ctrl>b"))
    setattr(dummy, "next_hotkey_var", _Var("<Super>n"))
    setattr(dummy, "pause_hotkey_var", _Var("<Super>p"))
    setattr(dummy, "desktop_var", _Var("auto"))
    setattr(dummy, "effect_var", _Var("none"))
    setattr(dummy, "bar_color_var", _Var("black"))
    setattr(dummy, "fit_mode_var", _Var("Fit with bars"))
    setattr(dummy, "_shared_sources_display", ["/shared"])
    setattr(dummy, "monitor_folders_data", {})
    setattr(dummy, "status_var", _Var("Ready."))
    setattr(
        dummy,
        "config_data",
        settings_ui.Config(
            active_profile="P",
            profiles={
                "P": settings_ui.Profile(
                    name="P",
                    no_draw_zones=[settings_ui.NoDrawZone("A", 1, 2, 3, 4)],
                )
            },
        ),
    )

    assert settings_ui.SettingsApp._save_current(dummy) is True
    assert saved[0].profiles["P"].no_draw_zones == [settings_ui.NoDrawZone("A", 1, 2, 3, 4)]


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_storage_page_shows_import_export_section(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()

    def is_descendant(widget, ancestor):
        parent = widget.master
        while parent is not None:
            if parent is ancestor:
                return True
            parent = getattr(parent, "master", None)
        return False

    try:
        app.update_idletasks()
        app.update()
        app.notebook.select(app.storage_tab)
        app.update()
        assert app.backup_frame.cget("text") == "Import / Export / Reset"
        for control in (
            app.backup_frame,
            app.export_settings_button,
            app.import_settings_button,
            app.reset_defaults_button,
            app.backup_status_label,
        ):
            assert is_descendant(control, app.storage_tab)
            assert control.winfo_ismapped()
        assert app.export_settings_button.cget("text") == "Export Settings..."
        assert app.import_settings_button.cget("text") == "Import Settings..."
        assert app.reset_defaults_button.cget("text") == "Reset to Defaults..."
        assert app.backup_status_var.get() == "No export, import, or reset done yet in this session."
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_export_settings_writes_file_and_reports_status(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    destination = tmp_path / "backup" / "mbs-settings.json"
    infos = []
    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_kwargs: str(destination))
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **_kw: infos.append((title, message)))
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("export must not fail")),
    )
    app = settings_ui.SettingsApp()
    try:
        app.update()
        app._export_settings()
        assert destination.exists()
        document = json.loads(destination.read_text(encoding="utf-8"))
        assert document["config"] == app.config_data.to_dict()
        assert "Exported 1 profile" in app.backup_status_var.get()
        assert app.status_var.get().startswith("Exported")
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_export_settings_dialog_cancel_writes_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_kwargs: "")
    app = settings_ui.SettingsApp()
    try:
        app.update()
        app._export_settings()
        assert app.backup_status_var.get() == "No export, import, or reset done yet in this session."
        assert not (tmp_path / "backup").exists()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_import_settings_replaces_config_and_refreshes_editor(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    donor = settings_ui.Config(
        active_profile="Work",
        working_directory="/working/imported",
        profiles={
            "Work": settings_ui.Profile(
                name="Work",
                shared_folders=["/pics/work"],
                interval_minutes=30.0,
                mode="span",
                effect="grayscale",
            ),
            "Weekend": settings_ui.Profile(name="Weekend", shared_folders=["/pics/weekend"]),
        },
    )
    donor_path = tmp_path / "donor.json"
    settings_ui.config_io.export_config(donor, donor_path)
    infos = []
    monkeypatch.setattr(settings_ui.filedialog, "askopenfilename", lambda **_kwargs: str(donor_path))
    monkeypatch.setattr(settings_ui.messagebox, "askokcancel", lambda *_a, **_k: True)
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **_kw: infos.append((title, message)))
    app = settings_ui.SettingsApp()
    try:
        app.update()
        app._import_settings()
        assert app.config_data.to_dict() == donor.to_dict()
        assert app.profile_var.get() == "Work"
        assert app.interval_var.get() == "30.0"
        assert app.mode_var.get() == "span"
        assert app.effect_var.get() == "grayscale"
        assert app._shared_sources_display == ["/pics/work"]
        assert tuple(app.profile_combo["values"]) == ("Weekend", "Work")
        assert app.profile_scope_var.get() == "Profile settings for “Work”"
        assert app.working_directory_var.get() == "/working/imported"
        assert "Imported 2 profiles" in app.backup_status_var.get()
        assert app.status_var.get().startswith("Imported")
        # The on-disk config was replaced, not merged.
        assert settings_ui.load_config().to_dict() == donor.to_dict()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_import_settings_confirm_dialog_describes_full_replacement(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    donor = settings_ui.Config(
        active_profile="W",
        profiles={"W": settings_ui.Profile(name="W", shared_folders=["/pics/w"])},
    )
    donor_path = tmp_path / "donor.json"
    settings_ui.config_io.export_config(donor, donor_path)
    confirmations = []
    monkeypatch.setattr(settings_ui.filedialog, "askopenfilename", lambda **_kwargs: str(donor_path))
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askokcancel",
        lambda title, message, **_kw: confirmations.append((title, message)) or False,
    )
    app = settings_ui.SettingsApp()
    try:
        app.update()
        app._import_settings()
        assert confirmations
        title, message = confirmations[0]
        assert title == "Import settings"
        assert str(donor_path) in message
        assert "Replace ALL profiles and settings" in message
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_import_settings_cancel_leaves_config_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    donor = settings_ui.Config(
        active_profile="W",
        profiles={"W": settings_ui.Profile(name="W", shared_folders=["/pics/w"])},
    )
    donor_path = tmp_path / "donor.json"
    settings_ui.config_io.export_config(donor, donor_path)
    monkeypatch.setattr(settings_ui.filedialog, "askopenfilename", lambda **_kwargs: str(donor_path))
    monkeypatch.setattr(settings_ui.messagebox, "askokcancel", lambda *_a, **_k: False)
    app = settings_ui.SettingsApp()
    try:
        app.update()
        before = app.config_data.to_dict()
        config_path = tmp_path / "config" / "config.json"
        before_bytes = config_path.read_bytes()
        app._import_settings()
        assert app.config_data.to_dict() == before
        assert config_path.read_bytes() == before_bytes
        assert app.backup_status_var.get() == "No export, import, or reset done yet in this session."
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_reset_to_defaults_replaces_config_and_refreshes_editor(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    home = tmp_path / "home"
    (home / "Pictures").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    current = settings_ui.Config(
        active_profile="Work",
        working_directory="/working/reset",
        profiles={
            "Work": settings_ui.Profile(
                name="Work",
                shared_folders=["/pics/work"],
                interval_minutes=30.0,
                mode="span",
            ),
            "Weekend": settings_ui.Profile(name="Weekend", shared_folders=["/pics/weekend"]),
        },
    )
    config_path = tmp_path / "config" / "config.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(json.dumps(current.to_dict()), encoding="utf-8")
    infos = []
    monkeypatch.setattr(settings_ui.messagebox, "askokcancel", lambda *_a, **_k: True)
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, **_kw: infos.append((title, message)))
    app = settings_ui.SettingsApp()
    try:
        app.update()
        app._reset_to_defaults()
        # The on-disk config is exactly the factory config with the working
        # directory preserved — not a merge with the old profiles.
        expected = settings_ui.Config.default()
        expected.working_directory = "/working/reset"
        assert settings_ui.load_config().to_dict() == expected.to_dict()
        assert app.config_data.to_dict() == expected.to_dict()
        assert app.profile_var.get() == "Default"
        assert tuple(app.profile_combo["values"]) == ("Default",)
        assert app.profile_scope_var.get() == "Profile settings for “Default”"
        assert app._shared_sources_display == [str(home / "Pictures")]
        assert app.working_directory_var.get() == "/working/reset"
        assert app.backup_status_var.get() == "Settings reset to the factory defaults."
        assert app.status_var.get().startswith("Settings reset to the factory defaults")
        assert "working-folder and web-proxy settings were kept" in app.status_var.get()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_reset_to_defaults_confirm_dialog_describes_full_replacement(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    current = settings_ui.Config(
        active_profile="Work",
        profiles={
            "Work": settings_ui.Profile(name="Work", shared_folders=["/pics/work"]),
            "Weekend": settings_ui.Profile(name="Weekend", shared_folders=["/pics/weekend"]),
        },
    )
    config_path = tmp_path / "config" / "config.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(json.dumps(current.to_dict()), encoding="utf-8")
    confirmations = []
    monkeypatch.setattr(
        settings_ui.messagebox,
        "askokcancel",
        lambda title, message, **_kw: confirmations.append((title, message)) or False,
    )
    app = settings_ui.SettingsApp()
    try:
        app.update()
        app._reset_to_defaults()
        assert confirmations
        title, message = confirmations[0]
        assert title == "Reset settings to defaults"
        assert "Replace ALL 2 profiles" in message
        assert "factory default profile" in message
        assert "working-folder and web-proxy settings are kept" in message
        assert "Export a backup first" in message
        before_bytes = config_path.read_bytes()
        assert before_bytes == json.dumps(current.to_dict()).encode("utf-8")
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_reset_to_defaults_cancel_leaves_config_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    current = settings_ui.Config(
        active_profile="Work",
        working_directory="/working/reset",
        profiles={
            "Work": settings_ui.Profile(name="Work", shared_folders=["/pics/work"]),
            "Weekend": settings_ui.Profile(name="Weekend", shared_folders=["/pics/weekend"]),
        },
    )
    config_path = tmp_path / "config" / "config.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(json.dumps(current.to_dict()), encoding="utf-8")
    monkeypatch.setattr(settings_ui.messagebox, "askokcancel", lambda *_a, **_k: False)
    app = settings_ui.SettingsApp()
    try:
        app.update()
        before = app.config_data.to_dict()
        before_bytes = config_path.read_bytes()
        app._reset_to_defaults()
        assert app.config_data.to_dict() == before
        assert config_path.read_bytes() == before_bytes
        assert app.backup_status_var.get() == "No export, import, or reset done yet in this session."
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_reset_to_defaults_reports_errors_without_touching_config(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    current = settings_ui.Config(
        active_profile="Work",
        profiles={"Work": settings_ui.Profile(name="Work", shared_folders=["/pics/work"])},
    )
    config_path = tmp_path / "config" / "config.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(json.dumps(current.to_dict()), encoding="utf-8")
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "askokcancel", lambda *_a, **_k: True)
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    monkeypatch.setattr(
        settings_ui.config_io,
        "reset_to_defaults",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("simulated write failure")),
    )
    app = settings_ui.SettingsApp()
    try:
        app.update()
        before_bytes = config_path.read_bytes()
        app._reset_to_defaults()
        assert errors and errors[0][0] == "Reset failed"
        assert "simulated write failure" in errors[0][1]
        assert app.backup_status_var.get() == "Reset failed."
        assert config_path.read_bytes() == before_bytes
        assert app.config_data.to_dict() == current.to_dict()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_import_settings_invalid_file_reports_error(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    bad = tmp_path / "bad.json"
    bad.write_text("this is not json", encoding="utf-8")
    errors = []
    monkeypatch.setattr(settings_ui.filedialog, "askopenfilename", lambda **_kwargs: str(bad))
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()
    try:
        app.update()
        before = app.config_data.to_dict()
        app._import_settings()
        assert errors and errors[0][0] == "Import failed"
        assert "not a valid settings export" in errors[0][1]
        assert app.config_data.to_dict() == before
        assert app.backup_status_var.get() == "Import failed: the selected file is not a valid settings export."
    finally:
        app.destroy()


def test_import_settings_blocked_while_worker_busy(monkeypatch):
    opened = []
    status = []
    monkeypatch.setattr(settings_ui.filedialog, "askopenfilename", lambda **_k: opened.append(1) or "/x")
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_migration_busy", True)
    setattr(dummy, "backup_status_var", SimpleNamespace(set=status.append, get=lambda: ""))

    settings_ui.SettingsApp._import_settings(dummy)

    assert not opened
    assert status and "Wait for the background work to finish" in status[0]


def test_export_settings_blocked_while_worker_busy(monkeypatch):
    opened = []
    status = []
    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_k: opened.append(1) or "/x")
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "_migration_busy", True)
    setattr(dummy, "backup_status_var", SimpleNamespace(set=status.append, get=lambda: ""))

    settings_ui.SettingsApp._export_settings(dummy)

    assert not opened
    assert status and "Wait for the background work to finish" in status[0]


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_export_settings_refuses_live_config_file(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    config_path = tmp_path / "config" / "config.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(settings_ui.Config.default(folder="/pics").to_dict()), encoding="utf-8")
    errors = []
    monkeypatch.setattr(settings_ui.filedialog, "asksaveasfilename", lambda **_kwargs: str(config_path))
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kw: errors.append((title, message)))
    app = settings_ui.SettingsApp()
    try:
        app.update()
        before = config_path.read_bytes()
        app._export_settings()
        assert errors and errors[0][0] == "Export failed"
        assert "refusing to export onto the live settings file" in errors[0][1]
        assert config_path.read_bytes() == before
        assert app.backup_status_var.get() == "Export failed."
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_apply_rejected_when_collection_unresponsive_keeps_previous_profile(
    monkeypatch, tmp_path
):
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    save_config(
        Config(
            active_profile="Default",
            profiles={
                "Default": Profile(
                    name="Default", shared_folders=[str(ok_dir)], desktop="unknown"
                ),
                "Network": Profile(
                    name="Network", shared_folders=[str(tmp_path / "dead")], desktop="unknown"
                ),
            },
        )
    )
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        # Point the UI at the profile whose collection sits on a (simulated)
        # dead drive and apply it.
        app.profile_var.set("Network")
        app._load_profile("Network")
        applied: list = []
        warnings: list = []
        monkeypatch.setattr(
            settings_ui,
            "switch_once",
            lambda profile, **_kwargs: applied.append(profile)
            or (_ for _ in ()).throw(
                CollectionUnavailableError(
                    "the picture collection for profile 'Network' is unavailable "
                    "(no response within 5 second(s)); the switch was rejected"
                )
            ),
        )
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showwarning",
            lambda title, message, **_kwargs: warnings.append((title, message)),
        )

        app._apply_next()
        _pump_until(app, lambda: not app._apply_busy)

        # The switch was attempted...
        assert applied == ["Network"]
        # ...rejected, and the previous profile is active in the UI,
        # in the live config, and on disk.
        assert app.config_data.active_profile == "Default"
        assert app.profile_var.get() == "Default"
        assert load_config().active_profile == "Default"
        assert warnings
        assert warnings[0][0] == "Profile switch rejected"
        assert "Network" in warnings[0][1]
    finally:
        app.destroy()


# --- Safe edit lifecycle (roadmap increment 5, v0.2.32) ---


def _two_profile_app(monkeypatch, tmp_path):
    """Real SettingsApp with Default and Second profiles, both saved on disk."""
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda *_args, **_kwargs: None)
    app = settings_ui.SettingsApp()
    monkeypatch.setattr(app, "_ask_profile_name", lambda *_args, **_kwargs: "Second")
    app._new_profile()
    return app


def _other_profile_name(app):
    current = app.profile_var.get()
    return "Default" if current == "Second" else "Second"


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_unsaved_indicator_tracks_field_edits(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        app.update_idletasks()
        app.update()
        assert app.profile_is_dirty() is False
        assert app.unsaved_var.get() == ""
        assert "disabled" in app.profile_revert_button.state()

        app.interval_var.set("15")
        assert app.profile_is_dirty() is True
        assert app.unsaved_var.get() == "Unsaved"
        assert "disabled" not in app.profile_revert_button.state()

        app.interval_var.set("10")  # back to the saved value
        assert app.profile_is_dirty() is False
        assert app.unsaved_var.get() == ""
        assert "disabled" in app.profile_revert_button.state()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_unsaved_indicator_treats_invalid_edit_as_dirty(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        app.min_image_size_var.set("not-a-number")
        assert app.profile_is_dirty() is True
        assert app.unsaved_var.get() == "Unsaved"
        app.min_image_size_var.set("0")
        assert app.profile_is_dirty() is False
        assert app.unsaved_var.get() == ""
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_broad_interval_values_save_clamped_and_roundtrip(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message: errors.append((title, message)))
    try:
        name = app.profile_var.get()

        # A yearly schedule — the top of the documented range — saves as-is.
        app.interval_var.set("525600")
        assert app._save_current(show_success=False) is True
        assert load_config().profiles[name].interval_minutes == 525600.0
        app._load_profile(name)
        assert app.interval_var.get() == "525600.0"

        # Out-of-range values clamp to the nearest bound at save time.
        app.interval_var.set("0")
        assert app._save_current(show_success=False) is True
        assert load_config().profiles[name].interval_minutes == 0.1
        app.interval_var.set("99999999")
        assert app._save_current(show_success=False) is True
        assert load_config().profiles[name].interval_minutes == 525600.0
        app.interval_var.set("0.1")
        assert app._save_current(show_success=False) is True
        assert load_config().profiles[name].interval_minutes == 0.1

        # Non-numeric input (including nan/inf, which used to save and freeze
        # the loop) fails the save without touching the saved profile.
        app.interval_var.set("not-a-number")
        assert app._save_current(show_success=False) is False
        assert load_config().profiles[name].interval_minutes == 0.1
        assert app.interval_var.get() == "not-a-number"  # the field is untouched
        assert errors and errors[0][0] == "Save failed"
        assert "Interval must be a number of minutes between 0.1 and 525600." in errors[0][1]
        app.interval_var.set("nan")
        assert app._save_current(show_success=False) is False
        assert load_config().profiles[name].interval_minutes == 0.1
        errors.clear()
        app.interval_var.set("inf")
        assert app._save_current(show_success=False) is False
        assert load_config().profiles[name].interval_minutes == 0.1
        assert errors and "Interval must be a number of minutes" in errors[0][1]
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_revert_restores_saved_values_without_writing(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        before = settings_ui.config_file().read_bytes()
        app.interval_var.set("15")
        assert app.profile_is_dirty() is True
        app._revert_current()
        assert app.interval_var.get() == "10.0"
        assert app.profile_is_dirty() is False
        assert app.unsaved_var.get() == ""
        assert "disabled" in app.profile_revert_button.state()
        assert settings_ui.config_file().read_bytes() == before
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_profile_switch_save_choice_saves_under_current_profile(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        original = app.profile_var.get()
        target = _other_profile_name(app)
        app.interval_var.set("15")
        monkeypatch.setattr(settings_ui.messagebox, "askyesnocancel", lambda *_args, **_kwargs: True)
        app.profile_var.set(target)
        app._on_profile_selected()
        assert app.profile_var.get() == target
        assert app.interval_var.get() == "10.0"  # target's saved value
        # The pending edit was saved under the profile that owns it, not the
        # profile being switched to.
        assert load_config().profiles[original].interval_minutes == 15.0
        assert load_config().profiles[target].interval_minutes == 10.0
        assert app.profile_is_dirty() is False
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_profile_switch_discard_choice_keeps_disk_unchanged(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        before = settings_ui.config_file().read_bytes()
        target = _other_profile_name(app)
        app.interval_var.set("15")
        monkeypatch.setattr(settings_ui.messagebox, "askyesnocancel", lambda *_args, **_kwargs: False)
        app.profile_var.set(target)
        app._on_profile_selected()
        assert app.profile_var.get() == target
        assert app.interval_var.get() == "10.0"
        assert app.profile_is_dirty() is False
        assert settings_ui.config_file().read_bytes() == before
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_profile_switch_cancel_choice_keeps_current_profile_and_edit(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        before = settings_ui.config_file().read_bytes()
        original = app.profile_var.get()
        target = _other_profile_name(app)
        app.interval_var.set("15")
        monkeypatch.setattr(settings_ui.messagebox, "askyesnocancel", lambda *_args, **_kwargs: None)
        app.profile_var.set(target)
        app._on_profile_selected()
        assert app.profile_var.get() == original
        assert app.interval_var.get() == "15"  # the pending edit survives the cancel
        assert app.profile_is_dirty() is True
        assert settings_ui.config_file().read_bytes() == before
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_profile_switch_without_edits_loads_immediately(monkeypatch, tmp_path):
    prompts = []
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        target = _other_profile_name(app)
        monkeypatch.setattr(
            settings_ui.messagebox,
            "askyesnocancel",
            lambda *_args, **_kwargs: prompts.append(1) or True,
        )
        app.profile_var.set(target)
        app._on_profile_selected()
        assert app.profile_var.get() == target
        assert prompts == []  # no prompt when there is nothing to save
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_close_cancel_keeps_settings_open(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        app.interval_var.set("15")
        monkeypatch.setattr(settings_ui.messagebox, "askyesnocancel", lambda *_args, **_kwargs: None)
        app._request_close()
        assert app.winfo_exists()
        assert app.profile_is_dirty() is True
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_close_discard_destroys_without_saving(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        closed = []
        before = settings_ui.config_file().read_bytes()
        monkeypatch.setattr(app, "destroy", lambda: closed.append(True))
        app.interval_var.set("15")
        monkeypatch.setattr(settings_ui.messagebox, "askyesnocancel", lambda *_args, **_kwargs: False)
        app._request_close()
        assert closed == [True]
        assert settings_ui.config_file().read_bytes() == before
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_close_save_persists_then_closes(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        closed = []
        monkeypatch.setattr(app, "destroy", lambda: closed.append(True))
        app.interval_var.set("15")
        monkeypatch.setattr(settings_ui.messagebox, "askyesnocancel", lambda *_args, **_kwargs: True)
        app._request_close()
        assert closed == [True]
        assert load_config().profiles[app._loaded_profile.name].interval_minutes == 15.0
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_black_screen_does_not_save_pending_edits(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        calls = []

        def fake_black(profile, *, cancelled):
            calls.append(profile)
            return SimpleNamespace(wallpaper="/tmp/black.png")

        monkeypatch.setattr(settings_ui, "black_screen", fake_black)
        before = settings_ui.config_file().read_bytes()
        app.interval_var.set("15")
        app._black_screen()
        _pump_until(app, lambda: not app._apply_busy)
        assert calls == [app.profile_var.get()]
        assert settings_ui.config_file().read_bytes() == before
        assert app.profile_is_dirty() is True  # the edit is still pending
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_row_edits_mark_profile_dirty_and_revert_restores(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        # Shared source rows
        assert app._append_shared_source(str(tmp_path / "new-folder"))
        assert app.profile_is_dirty() is True
        app._revert_current()
        assert app.profile_is_dirty() is False

        # Per-monitor folder rows
        app._insert_monitor_folder("HDMI-1", str(tmp_path / "monitor"))
        assert app.profile_is_dirty() is True

        # Web source rows
        app.web_url_entry.insert(0, "https://example.com/picture.jpg")
        app._add_web_source_from_entry()
        assert app.profile_is_dirty() is True

        # No-draw zone rows
        app.no_draw_x_entry.insert(0, "0")
        app.no_draw_y_entry.insert(0, "0")
        app.no_draw_w_entry.insert(0, "10")
        app.no_draw_h_entry.insert(0, "10")
        app._add_no_draw_zone()
        assert app.profile_is_dirty() is True

        # Back to a clean baseline, then exercise the overlay toggles.
        app._revert_current()
        assert app.profile_is_dirty() is False

        # Overlay toggles and calendar position/view
        app.overlay_title_var.set(True)
        assert app.profile_is_dirty() is True
        app.overlay_title_var.set(False)
        assert app.profile_is_dirty() is False
        app.overlay_calendar_position_combo.set("Top left")
        app.overlay_calendar_position_combo.event_generate("<<ComboboxSelected>>")
        assert app.profile_is_dirty() is True
        assert app.unsaved_var.get() == "Unsaved"
        app.overlay_calendar_view_combo.set("Three months")
        app.overlay_calendar_view_combo.event_generate("<<ComboboxSelected>>")
        assert app.profile_is_dirty() is True

        app._revert_current()
        assert app.profile_is_dirty() is False
        assert app.unsaved_var.get() == ""
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_exclusion_changes_do_not_mark_profile_dirty(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        name = app.profile_var.get()
        app.config_data.profiles[name].excluded_images = ["/tmp/picture.jpg"]
        app._refresh_unsaved_indicator()
        assert app.profile_is_dirty() is False
        assert app.unsaved_var.get() == ""
        # A real field edit still dirties the profile.
        app.interval_var.set("15")
        assert app.profile_is_dirty() is True
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_save_clears_unsaved_state_and_rebases(monkeypatch, tmp_path):
    app = _two_profile_app(monkeypatch, tmp_path)
    try:
        name = app.profile_var.get()
        app.interval_var.set("15")
        assert app.profile_is_dirty() is True
        assert app._save_current(show_success=False) is True
        assert app.profile_is_dirty() is False
        assert load_config().profiles[name].interval_minutes == 15.0
        # The saved value is the new baseline: editing away from it dirties,
        # editing back to the old value does not.
        app.interval_var.set("20")
        assert app.profile_is_dirty() is True
        app.interval_var.set("15")
        assert app.profile_is_dirty() is False
        app.interval_var.set("10")
        assert app.profile_is_dirty() is True
    finally:
        app.destroy()


class _ReversingRng:
    """Deterministic shuffle for pending-assignment shuffle tests."""

    def shuffle(self, x):
        x.reverse()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_shuffle_monitor_button_is_visible_on_per_monitor_panel(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.layout_tab)
        app.update()
        assert app.monitor_shuffle_button.cget("text") == "Shuffle Assignments"

        app.mode_var.set("per-monitor")
        app._refresh_layout_workspace()
        app.update()
        assert app.monitor_shuffle_button.winfo_ismapped()
        assert app.monitor_shuffle_button.winfo_width() >= app.monitor_shuffle_button.winfo_reqwidth()

        app.mode_var.set("shared")
        app._refresh_layout_workspace()
        app.update()
        assert not app.monitor_shuffle_button.winfo_ismapped()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_shuffle_monitor_assignments_updates_pending_and_marks_unsaved(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showinfo",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("shuffle feedback must be non-modal")),
    )
    monkeypatch.setattr(
        settings_ui.messagebox,
        "showerror",
        lambda title, message, **_kwargs: pytest.fail(f"unexpected error dialog: {title}: {message}"),
    )
    monkeypatch.setattr(settings_ui.random, "SystemRandom", lambda: _ReversingRng())
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        app.minsize(944, 668)
        app.geometry("944x668+40+33")
        app.update_idletasks()
        app.update()
        app.notebook.select(app.layout_tab)
        app.update()
        app.mode_var.set("per-monitor")
        app._refresh_layout_workspace()
        app.update()
        # Persist the layout change so the dirty-state baseline is the
        # per-monitor profile the test edits next.
        assert app._save_current(show_success=False) is True
        assert app.profile_is_dirty() is False

        app.monitor_folders_data = {"DP-1": ["/a/folder"], "HDMI-1": ["/b/folder"]}
        app._refresh_monitor_assignments_view()
        app.update()
        assert app.profile_is_dirty() is True

        app._shuffle_monitor_assignments_pending()
        app.update()

        assert app.monitor_folders_data == {"DP-1": ["/b/folder"], "HDMI-1": ["/a/folder"]}
        assert app.unsaved_var.get() == "Unsaved"
        rows = [
            [str(value) for value in app.monitor_assignments_tree.item(child, "values")]
            for child in app.monitor_assignments_tree.get_children()
        ]
        assert [row[:2] for row in rows] == [
            ["DP-1", "/b/folder"],
            ["HDMI-1", "/a/folder"],
        ]
        # Pending edit only: the saved profile has the per-monitor layout but
        # none of the shuffled folders until Save.
        saved = load_config().get_profile("Default")
        assert saved.mode == "per-monitor"
        assert saved.monitor_folders == {}
        assert app.status_var.get().startswith("The per-monitor folders were shuffled.")
    finally:
        app.destroy()


def test_shuffle_monitor_assignments_pending_requires_two_monitors(monkeypatch):
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kwargs: errors.append((title, message)))
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "mode_var", _Var("per-monitor"))
    setattr(dummy, "monitor_folders_data", {"DP-1": ["/a"]})
    setattr(dummy, "monitor_assignments_tree", _Tree())

    settings_ui.SettingsApp._shuffle_monitor_assignments_pending(dummy)

    assert errors
    assert "Nothing to shuffle" in errors[0][0]
    assert dummy.monitor_folders_data == {"DP-1": ["/a"]}


def test_shuffle_monitor_assignments_pending_requires_per_monitor_mode(monkeypatch):
    errors = []
    monkeypatch.setattr(settings_ui.messagebox, "showerror", lambda title, message, **_kwargs: errors.append((title, message)))
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "mode_var", _Var("shared"))
    setattr(dummy, "monitor_folders_data", {"DP-1": ["/a"], "HDMI-1": ["/b"]})
    setattr(dummy, "monitor_assignments_tree", _Tree())

    settings_ui.SettingsApp._shuffle_monitor_assignments_pending(dummy)

    assert errors
    assert "Per-monitor layout required" in errors[0][0]
    assert dummy.monitor_folders_data == {"DP-1": ["/a"], "HDMI-1": ["/b"]}


def test_shuffle_monitor_assignments_pending_reports_no_change(monkeypatch):
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must be non-modal")))
    dummy = object.__new__(settings_ui.SettingsApp)
    setattr(dummy, "mode_var", _Var("per-monitor"))
    setattr(dummy, "monitor_folders_data", {"DP-1": ["/same"], "HDMI-1": ["/same"]})
    setattr(dummy, "monitor_assignments_tree", _Tree())
    setattr(dummy, "status_var", _Var("Ready."))

    settings_ui.SettingsApp._shuffle_monitor_assignments_pending(dummy)

    assert dummy.status_var.get() == "This shuffle matches the current assignments, so nothing was changed."
    assert dummy.monitor_folders_data == {"DP-1": ["/same"], "HDMI-1": ["/same"]}


def test_settings_start_at_login_toggle_writes_and_removes_tray_entry(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        entry = Path(os.environ["XDG_CONFIG_HOME"]) / "autostart" / "mint-background-switcher.desktop"
        assert not app.autostart_checkbutton is None
        assert not app.autostart_var.get()
        assert not entry.exists()

        app.autostart_var.set(True)
        app._toggle_autostart()
        assert entry.exists()
        exec_line = next(
            line for line in entry.read_text(encoding="utf-8").splitlines() if line.startswith("Exec=")
        )
        assert exec_line.endswith("tray")
        assert "safe-start" not in exec_line
        assert "Start at login enabled" in app.status_var.get()

        app.autostart_var.set(False)
        app._toggle_autostart()
        assert not entry.exists()
        assert "Start at login disabled" in app.status_var.get()
    finally:
        app.destroy()


def _seed_pre_mbs_background() -> None:
    from mint_background_switcher.state import RuntimeState, save_state

    state = RuntimeState()
    state.pre_mbs_background = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": "file:///home/user/bg.png",
        "picture_options": "spanned",
    }
    save_state(state)


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_restore_background_reports_missing_record_without_worker(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.notebook.select(app.about_tab)
        app.update_idletasks()
        app.update()
        assert app.restore_background_button.winfo_ismapped()

        app._restore_background()
        app.update()

        assert app._restore_background_busy is False
        assert app._restore_background_worker is None
        assert "No pre-MBS background is recorded" in app.status_var.get()
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_restore_background_decline_leaves_desktop_untouched(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    _seed_pre_mbs_background()
    app = settings_ui.SettingsApp()
    calls = []
    try:
        monkeypatch.setattr(
            settings_ui,
            "restore_background",
            lambda **_kw: calls.append(1) or SimpleNamespace(restore_note="restored image /home/user/bg.png on cinnamon"),
        )
        monkeypatch.setattr(settings_ui.messagebox, "askyesno", lambda *a, **k: False)

        app._restore_background()
        app.update()

        assert calls == []
        assert app._restore_background_busy is False
        assert app._restore_background_worker is None
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_restore_background_worker_reports_result_on_tk_thread(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    _seed_pre_mbs_background()
    app = settings_ui.SettingsApp()
    messages = []
    try:
        result = SimpleNamespace(restore_note="restored image /home/user/bg.png on cinnamon")
        monkeypatch.setattr(settings_ui, "restore_background", lambda **_kw: result)
        monkeypatch.setattr(settings_ui.messagebox, "askyesno", lambda *a, **k: True)
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showinfo",
            lambda title, message, **_kw: messages.append((title, message)),
        )

        app._restore_background()
        assert app._restore_background_busy is True
        _pump_until(app, lambda: not app._restore_background_busy)

        assert app._restore_background_worker is None
        assert messages == [("Background restored", "restored image /home/user/bg.png on cinnamon")]
        assert app.status_var.get() == "restored image /home/user/bg.png on cinnamon"
    finally:
        app.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_restore_background_worker_reports_known_error(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    _seed_pre_mbs_background()
    app = settings_ui.SettingsApp()
    warnings = []
    try:
        def fake_restore(**_kw):
            raise settings_ui.NoRestorableBackgroundError("No pre-MBS background was recorded on this machine.")

        monkeypatch.setattr(settings_ui, "restore_background", fake_restore)
        monkeypatch.setattr(settings_ui.messagebox, "askyesno", lambda *a, **k: True)
        monkeypatch.setattr(
            settings_ui.messagebox,
            "showwarning",
            lambda title, message, **_kw: warnings.append((title, message)),
        )

        app._restore_background()
        _pump_until(app, lambda: not app._restore_background_busy)

        assert warnings == [("Restore Background", "No pre-MBS background was recorded on this machine.")]
        assert app.status_var.get().startswith("No pre-MBS background")
    finally:
        app.destroy()
