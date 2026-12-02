from pathlib import Path

import pytest

from mint_background_switcher import autostart
from mint_background_switcher.autostart import (
    desktop_exec_line,
    disable_autostart,
    enable_autostart,
    ensure_application_entry,
)


def test_desktop_exec_line_quotes_spaces_and_escapes_percent():
    line = desktop_exec_line(["/tmp/Mint Background Switcher/run", "50%", "tray"])
    assert '"/tmp/Mint Background Switcher/run"' in line
    assert "50%%" in line
    assert line.endswith(" tray")


def test_desktop_exec_line_rejects_control_chars():
    with pytest.raises(ValueError):
        desktop_exec_line(["bad\narg"])


def test_enable_autostart_defaults_to_safe_start(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    path = enable_autostart(["/tmp/Mint Background Switcher/run", "safe-start"], delay_seconds=15)
    text = path.read_text(encoding="utf-8")
    assert 'Exec="/tmp/Mint Background Switcher/run" safe-start' in text
    assert "X-GNOME-Autostart-Delay=15" in text
    assert "Comment=Safely start wallpaper rotation after Cinnamon is ready" in text


def test_enable_autostart_without_command_uses_safe_start(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr("mint_background_switcher.autostart.source_wrapper_argv", lambda: ["/tmp/run"])

    path = enable_autostart()

    assert "Exec=/tmp/run safe-start" in path.read_text(encoding="utf-8")


def test_disable_autostart_removes_all_mbs_entries(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    autostart_dir = tmp_path / "config" / "autostart"
    autostart_dir.mkdir(parents=True)
    primary = autostart_dir / "mint-background-switcher.desktop"
    primary.write_text("Exec=mint-background-switcher safe-start\n", encoding="utf-8")
    legacy = autostart_dir / "old.desktop"
    legacy.write_text("Exec=/tmp/mint_background_switcher tray\n", encoding="utf-8")
    unrelated = autostart_dir / "keep.desktop"
    unrelated.write_text("Exec=something-else\n", encoding="utf-8")

    removed = disable_autostart()

    assert sorted(p.name for p in removed) == ["mint-background-switcher.desktop", "old.desktop"]
    assert not primary.exists()
    assert not legacy.exists()
    assert unrelated.exists()


def test_ensure_application_entry_defaults_to_guarded_safe_start(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(autostart, "safe_start_command", lambda: ["/tmp/run", "safe-start"])

    path = ensure_application_entry()

    assert path == tmp_path / "data" / "applications" / "mint-background-switcher.desktop"
    text = path.read_text(encoding="utf-8")
    assert "Type=Application" in text
    assert "Exec=/tmp/run safe-start" in text
    assert "Icon=preferences-desktop-wallpaper" in text
    assert "Terminal=false" in text


def test_ensure_application_entry_uses_explicit_command(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))

    path = ensure_application_entry(["/opt/mint background/mbs", "safe-start"])

    assert 'Exec="/opt/mint background/mbs" safe-start' in path.read_text(encoding="utf-8")


def test_ensure_application_entry_rejects_control_characters(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    with pytest.raises(ValueError):
        ensure_application_entry(["/tmp/run\nsettings"])
