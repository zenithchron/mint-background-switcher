"""Tests for temporary source availability reporting.

A source folder that is missing or unreadable when a switch happens (a
pulled drive, an unmounted share) must be reported in one line instead of
failing silently: the switch keeps running on the remaining sources (or
falls back to the safe black wallpaper when none remain), and the note
surfaces in ``next`` output, the Settings Apply dialog, the background
loop log, ``source list``, and the diagnostics report.
"""

import json
import os
import queue
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from mint_background_switcher import cli, service
from mint_background_switcher.config import Config, Profile, save_config
from mint_background_switcher.desktop import LockscreenMirrorResult
from mint_background_switcher.diagnostics import collect_diagnostics, render_report
from mint_background_switcher.library_index import root_availability_state
from mint_background_switcher import settings_ui


def _write_images(folder, count=4):
    folder.mkdir(parents=True, exist_ok=True)
    for idx in range(count):
        Image.new("RGB", (80 + idx * 10, 40 + idx * 5), (idx * 40, 0, 255 - idx * 40)).save(
            folder / f"img{idx}.png"
        )


class _RecordingDesktopSetter:
    def __init__(self, dry_run: bool = False, solid_black: bool = False):
        self.dry_run = dry_run
        self.solid_black = solid_black
        self.calls = []

    def apply(self, image_path, desktop="auto"):
        self.calls.append(("apply", str(image_path), desktop, self.dry_run))
        return ["fake"]

    def apply_black(self, image_path=None, desktop="auto"):
        self.calls.append(("apply_black", None if image_path is None else str(image_path), desktop, self.dry_run))
        return ["fake-black"]

    def supports_solid_black(self, desktop="auto"):
        return self.solid_black

    def mirror_lockscreen(self, image_path, desktop="auto"):
        return LockscreenMirrorResult("unsupported", "test stub: no per-user lock-screen setting")


def _setup(monkeypatch, tmp_path: Path, *, profile: Profile | None = None):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    holder = {"setter": None}

    def factory(dry_run=False):
        setter = _RecordingDesktopSetter(dry_run=dry_run)
        holder["setter"] = setter
        return setter

    monkeypatch.setattr(service, "DesktopSetter", factory)
    save_config(Config(active_profile="P", profiles={"P": profile or Profile(name="P")}))
    return holder


# --- root_availability_state (unit) ----------------------------------------


def test_root_availability_state_directory_with_images_is_available(tmp_path):
    folder = tmp_path / "pics"
    _write_images(folder, 2)
    assert root_availability_state(str(folder)) == "available"


def test_root_availability_state_empty_directory_is_available(tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()
    assert root_availability_state(str(folder)) == "available"


def test_root_availability_state_missing_path_is_unavailable(tmp_path):
    assert root_availability_state(str(tmp_path / "gone")) == "unavailable"


def test_root_availability_state_readable_file_is_available(tmp_path):
    picture = tmp_path / "pic.png"
    picture.write_bytes(b"not even a real picture")
    assert root_availability_state(str(picture)) == "available"


def test_root_availability_state_broken_symlink_is_unavailable(tmp_path):
    link = tmp_path / "broken"
    link.symlink_to(str(tmp_path / "nowhere"))
    assert root_availability_state(str(link)) == "unavailable"


def test_root_availability_state_empty_string_is_unavailable():
    assert root_availability_state("") == "unavailable"


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses permission bits, so the probe cannot see the denial",
)
def test_root_availability_state_unreadable_directory_is_unavailable(tmp_path):
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o000)
    try:
        assert root_availability_state(str(folder)) == "unavailable"
    finally:
        folder.chmod(0o755)


# --- switch_once source note -----------------------------------------------


def test_switch_once_all_sources_available_has_no_source_note(monkeypatch, tmp_path):
    image_dir = tmp_path / "images"
    _write_images(image_dir)
    _setup(monkeypatch, tmp_path, profile=Profile(name="P", shared_folders=[str(image_dir)]))

    result = service.switch_once()

    assert result.applied is True
    assert result.action == "next"
    assert result.source_note == ""


def test_switch_once_reports_one_missing_of_two_sources_and_keeps_rotating(monkeypatch, tmp_path):
    kept = tmp_path / "kept"
    gone = tmp_path / "gone"
    _write_images(kept)
    _setup(
        monkeypatch,
        tmp_path,
        profile=Profile(name="P", shared_folders=[str(kept), str(gone)]),
    )

    result = service.switch_once()

    assert result.applied is True
    assert result.action == "next"
    assert result.source_note == (
        f"1 of 2 sources unavailable: {gone}; rotation continued with the remaining sources"
    )


def test_switch_once_all_sources_missing_reports_and_falls_back_to_black(monkeypatch, tmp_path):
    first = tmp_path / "drive-one"
    second = tmp_path / "drive-two"
    _setup(
        monkeypatch,
        tmp_path,
        profile=Profile(name="P", shared_folders=[str(first), str(second)]),
    )

    result = service.switch_once()

    assert result.action == "black-fallback"
    assert result.source_note == (
        f"All 2 sources unavailable: {first}, {second}; no usable sources remain"
    )


def test_switch_once_ignores_disabled_missing_sources(monkeypatch, tmp_path):
    kept = tmp_path / "kept"
    gone = tmp_path / "gone"
    _write_images(kept)
    _setup(
        monkeypatch,
        tmp_path,
        profile=Profile(
            name="P",
            shared_folders=[str(kept), str(gone)],
            disabled_sources=[str(gone)],
        ),
    )

    result = service.switch_once()

    assert result.applied is True
    assert result.source_note == ""


def test_switch_once_dry_run_reports_missing_sources_without_applying(monkeypatch, tmp_path):
    kept = tmp_path / "kept"
    gone = tmp_path / "gone"
    _write_images(kept)
    _setup(monkeypatch, tmp_path, profile=Profile(name="P", shared_folders=[str(kept), str(gone)]))

    result = service.switch_once(dry_run=True)

    assert result.applied is False
    assert result.source_note == (
        f"1 of 2 sources unavailable: {gone}; rotation continued with the remaining sources"
    )


def test_switch_once_reports_missing_per_monitor_source(monkeypatch, tmp_path):
    kept = tmp_path / "kept"
    gone = tmp_path / "gone"
    _write_images(kept)
    _setup(
        monkeypatch,
        tmp_path,
        profile=Profile(
            name="P",
            mode="monitor",
            shared_folders=[str(kept)],
            monitor_folders={"A": [str(kept), str(gone)]},
        ),
    )

    result = service.switch_once()

    assert result.source_note == (
        f"1 of 2 sources unavailable: {gone}; rotation continued with the remaining sources"
    )


def test_switch_once_profile_without_local_sources_has_no_source_note(monkeypatch, tmp_path):
    _setup(
        monkeypatch,
        tmp_path,
        profile=Profile(name="P", web_sources=[{"url": "https://example.com/feed.xml", "type": "feed"}]),
    )

    result = service.switch_once(dry_run=True)

    assert result.source_note == ""


# --- source list CLI --------------------------------------------------------


def test_source_list_reports_availability(monkeypatch, tmp_path, capsys):
    folder = tmp_path / "wallpapers"
    folder.mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(
        Config(
            active_profile="P",
            profiles={"P": Profile(name="P", shared_folders=[str(folder), str(tmp_path / "gone")])},
        )
    )

    assert cli.main(["source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["shared_sources"] == [
        {"source": str(folder), "enabled": True, "available": True},
        {"source": str(tmp_path / "gone"), "enabled": True, "available": False},
    ]


# --- next CLI output --------------------------------------------------------


def test_next_output_includes_source_note(monkeypatch, tmp_path, capsys):
    kept = tmp_path / "kept"
    gone = tmp_path / "gone"
    _write_images(kept)
    _setup(monkeypatch, tmp_path, profile=Profile(name="P", shared_folders=[str(kept), str(gone)]))

    assert cli.main(["next"]) == 0
    out = capsys.readouterr().out
    assert f"sources=1 of 2 sources unavailable: {gone}" in out


# --- diagnostics -------------------------------------------------------------


def test_diagnostics_report_lists_unavailable_sources(monkeypatch, tmp_path):
    kept = tmp_path / "kept"
    gone = tmp_path / "gone"
    _write_images(kept)
    _setup(monkeypatch, tmp_path, profile=Profile(name="P", shared_folders=[str(kept), str(gone)]))

    report = collect_diagnostics()
    entry = next(p for p in report["profiles"]["profiles"] if p["name"] == "P")
    assert entry["unavailable_sources"] == [str(gone)]
    text = render_report(report)
    assert "Unavailable sources (missing or unreadable right now): 1" in text
    assert f"- {gone}" in text


def test_diagnostics_report_has_no_unavailable_sources_when_all_present(monkeypatch, tmp_path):
    kept = tmp_path / "kept"
    _write_images(kept)
    _setup(monkeypatch, tmp_path, profile=Profile(name="P", shared_folders=[str(kept)]))

    report = collect_diagnostics()
    entry = next(p for p in report["profiles"]["profiles"] if p["name"] == "P")
    assert entry["unavailable_sources"] == []
    assert "Unavailable sources" not in render_report(report)


# --- Settings Apply dialog ---------------------------------------------------


def _run_apply_poll(dummy, kind, result, error=None):
    dummy._operation_results.put((kind, result, error))
    dummy._poll_operation_results()


def test_apply_done_dialog_includes_source_note(monkeypatch):
    dummy = object.__new__(settings_ui.SettingsApp)
    dummy._operation_results = queue.Queue()
    dummy._apply_worker = None
    dummy._set_apply_busy = lambda busy: None
    setattr(dummy, "after", lambda *args: None)
    shown = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, parent=None: shown.append((title, message)))

    result = SimpleNamespace(
        wallpaper=Path("/tmp/generated.png"),
        action="next",
        lockscreen_note="",
        overlay_note="",
        post_switch_note="",
        source_note="1 of 2 sources unavailable: /media/drive; rotation continued with the remaining sources",
    )
    _run_apply_poll(dummy, "apply-done", result)

    assert len(shown) == 1
    title, message = shown[0]
    assert title == "Applied"
    assert "1 of 2 sources unavailable: /media/drive" in message


def test_safe_black_fallback_dialog_includes_source_note(monkeypatch):
    dummy = object.__new__(settings_ui.SettingsApp)
    dummy._operation_results = queue.Queue()
    dummy._apply_worker = None
    dummy._set_apply_busy = lambda busy: None
    setattr(dummy, "after", lambda *args: None)
    shown = []
    monkeypatch.setattr(settings_ui.messagebox, "showinfo", lambda title, message, parent=None: shown.append((title, message)))

    result = SimpleNamespace(
        wallpaper=None,
        action="black-fallback",
        lockscreen_note="",
        overlay_note="",
        post_switch_note="",
        source_note="All 1 source unavailable: /media/drive; no usable sources remain",
    )
    _run_apply_poll(dummy, "apply-done", result)

    assert len(shown) == 1
    title, message = shown[0]
    assert title == "Safe black fallback"
    assert "All 1 source unavailable: /media/drive" in message
