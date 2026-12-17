import subprocess
from pathlib import Path

import pytest
from PIL import Image

from mint_background_switcher import desktop
from mint_background_switcher.desktop import DesktopSetter


def test_dry_run_apply_does_not_require_desktop_backend(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    monkeypatch.delenv("DESKTOP_SESSION", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))

    assert DesktopSetter(dry_run=True).apply(image, "auto") == ["dry-run:auto"]


def test_cinnamon_apply_skips_unchanged_options_and_sets_new_uri(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    commands = []

    def fake_check_output(args, **_kwargs):
        assert args[:2] == ["gsettings", "get"]
        key = args[-1]
        if key == "picture-options":
            return "'spanned'\n"
        return "'old'\n"

    def fake_run(args, **_kwargs):
        commands.append(args)

    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)

    assert DesktopSetter().apply(image, "cinnamon") == ["cinnamon"]

    assert [cmd[3] for cmd in commands] == ["picture-uri"]
    assert commands[0][-1] == desktop.file_uri(image)


def test_gnome_apply_sets_uris_before_revealing_wallpaper(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    commands = []

    def fake_check_output(args, **_kwargs):
        return "'old'\n"

    def fake_run(args, **_kwargs):
        commands.append(args)

    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)

    assert DesktopSetter().apply(image, "gnome") == ["gnome"]

    assert [cmd[3] for cmd in commands] == ["picture-uri", "picture-uri-dark", "picture-options"]
    assert commands[0][-1] == desktop.file_uri(image)
    assert commands[1][-1] == desktop.file_uri(image)
    assert commands[2][-1] == "spanned"


def test_cinnamon_black_uses_color_mode_without_picture_uri(monkeypatch, tmp_path: Path):
    image = tmp_path / "black.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    commands = []

    def fake_check_output(args, **_kwargs):
        key = args[-1]
        values = {
            "background-transition": "'blend'\n",
            "background-fade": "true\n",
            "primary-color": "'#ffffff'\n",
            "secondary-color": "'#ffffff'\n",
            "color-shading-type": "'vertical'\n",
            "picture-options": "'spanned'\n",
        }
        return values.get(key, "''\n")

    def fake_run(args, **_kwargs):
        commands.append(args)

    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)

    assert DesktopSetter().apply_black(image, "cinnamon") == ["cinnamon-black"]

    keys = [cmd[3] for cmd in commands]
    assert keys == [
        "primary-color",
        "secondary-color",
        "color-shading-type",
        "picture-options",
    ]
    assert "picture-uri" not in keys
    assert commands[-1][-1] == "none"


def test_mate_apply_disables_background_fade(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    commands = []

    def fake_check_output(args, **_kwargs):
        key = args[-1]
        if key == "background-fade":
            return "true\n"
        return "'old'\n"

    def fake_run(args, **_kwargs):
        commands.append(args)

    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)

    assert DesktopSetter().apply(image, "mate") == ["mate"]

    assert commands[0][3:] == ["background-fade", "false"]
    assert [cmd[3] for cmd in commands] == ["background-fade", "picture-options", "picture-filename"]


def test_dry_run_apply_validates_output_exists(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        DesktopSetter(dry_run=True).apply(tmp_path / "missing.png", "auto")


def test_dry_run_black_validates_output_exists(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        DesktopSetter(dry_run=True).apply_black(tmp_path / "missing.png", "auto")


def test_gnome_mirror_lockscreen_writes_screensaver_schema(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    commands = []

    def fake_check_output(args, **_kwargs):
        return "'old'\n"

    def fake_run(args, **_kwargs):
        commands.append(args)

    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)

    result = DesktopSetter().mirror_lockscreen(image, "gnome")

    assert result.status == desktop.LOCKSCREEN_MIRRORED
    assert [cmd[3] for cmd in commands] == ["picture-uri", "picture-uri-dark", "picture-options"]
    assert commands[0][:3] == ["gsettings", "set", "org.gnome.desktop.screensaver"]
    assert commands[0][-1] == desktop.file_uri(image)
    assert commands[2][-1] == "spanned"


def test_cinnamon_mirror_lockscreen_is_automatic_without_writes(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(
        desktop.subprocess,
        "check_output",
        lambda *_a, **_k: pytest.fail("Cinnamon mirroring must not read gsettings"),
    )
    monkeypatch.setattr(desktop.subprocess, "run", lambda *_a, **_k: pytest.fail("Cinnamon mirroring must not write gsettings"))

    result = DesktopSetter().mirror_lockscreen(image, "cinnamon")

    assert result.status == desktop.LOCKSCREEN_AUTOMATIC
    assert "Cinnamon" in result.detail


def test_mate_mirror_lockscreen_reports_unsupported_without_writes(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "run", lambda *_a, **_k: pytest.fail("unsupported desktops must not write gsettings"))

    result = DesktopSetter().mirror_lockscreen(image, "mate")

    assert result.status == desktop.LOCKSCREEN_UNSUPPORTED
    assert "keeps its own lock screen" in result.detail


def test_gnome_mirror_lockscreen_reports_failure_instead_of_raising(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)

    def fake_run(args, **_kwargs):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "check_output", lambda *_a, **_k: "'old'\n")
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)

    result = DesktopSetter().mirror_lockscreen(image, "gnome")

    assert result.status == desktop.LOCKSCREEN_FAILED
    assert "Could not update the GNOME lock screen" in result.detail


def test_gnome_mirror_lockscreen_missing_gsettings_reports_failure(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: None)

    result = DesktopSetter().mirror_lockscreen(image, "gnome")

    assert result.status == desktop.LOCKSCREEN_FAILED
    assert "gsettings is not available" in result.detail


def test_dry_run_gnome_mirror_lockscreen_reports_dry_run_without_writes(monkeypatch, tmp_path: Path):
    image = tmp_path / "wall.png"
    Image.new("RGB", (10, 10), (0, 0, 0)).save(image)
    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)
    monkeypatch.setattr(desktop.subprocess, "run", lambda *_a, **_k: pytest.fail("dry run must not write"))

    result = DesktopSetter(dry_run=True).mirror_lockscreen(image, "gnome")

    assert result.status == desktop.LOCKSCREEN_DRY_RUN


def test_dry_run_mirror_lockscreen_missing_image_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        DesktopSetter(dry_run=True).mirror_lockscreen(tmp_path / "missing.png", "gnome")


def _fade_fixtures(tmp_path: Path) -> tuple[Path, Path]:
    old = tmp_path / "old.png"
    new = tmp_path / "new.png"
    Image.new("RGB", (12, 12), (20, 20, 20)).save(old)
    Image.new("RGB", (12, 12), (230, 230, 230)).save(new)
    return old, new


def _cinnamon_gsettings_harness(monkeypatch) -> list:
    commands = []
    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)

    def fake_check_output(args, **_kwargs):
        assert args[:2] == ["gsettings", "get"]
        if args[-1] == "picture-options":
            return "'spanned'\n"
        return "'old'\n"

    monkeypatch.setattr(desktop.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(desktop.subprocess, "run", lambda args, **_kwargs: commands.append(args))
    return commands


def _picture_uri_sets(commands: list) -> list[str]:
    return [
        args[-1]
        for args in commands
        if len(args) >= 4 and args[:2] == ["gsettings", "set"] and args[-2] == "picture-uri"
    ]


def test_apply_with_fade_dry_run_applies_plain_without_frames(monkeypatch, tmp_path: Path):
    old, new = _fade_fixtures(tmp_path)
    commands = _cinnamon_gsettings_harness(monkeypatch)

    assert DesktopSetter(dry_run=True).apply_with_fade(new, old, 2.0, "cinnamon") == ["dry-run:cinnamon"]
    assert commands == []


def test_apply_with_fade_disabled_applies_plain(monkeypatch, tmp_path: Path):
    old, new = _fade_fixtures(tmp_path)
    commands = _cinnamon_gsettings_harness(monkeypatch)

    assert DesktopSetter().apply_with_fade(new, old, 0.0, "cinnamon") == ["cinnamon"]
    assert _picture_uri_sets(commands) == [desktop.file_uri(new)]


def test_apply_with_fade_missing_old_picture_applies_plain(monkeypatch, tmp_path: Path):
    _old, new = _fade_fixtures(tmp_path)
    commands = _cinnamon_gsettings_harness(monkeypatch)

    assert DesktopSetter().apply_with_fade(new, tmp_path / "gone.png", 2.0, "cinnamon") == ["cinnamon"]
    assert _picture_uri_sets(commands) == [desktop.file_uri(new)]


def test_apply_with_fade_same_picture_applies_plain(monkeypatch, tmp_path: Path):
    _old, new = _fade_fixtures(tmp_path)
    commands = _cinnamon_gsettings_harness(monkeypatch)

    assert DesktopSetter().apply_with_fade(new, new, 2.0, "cinnamon") == ["cinnamon"]
    assert _picture_uri_sets(commands) == [desktop.file_uri(new)]


def test_apply_with_fade_unsupported_backend_keeps_plain_apply_semantics(monkeypatch, tmp_path: Path):
    old, new = _fade_fixtures(tmp_path)
    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: None)

    with pytest.raises(RuntimeError):
        DesktopSetter().apply_with_fade(new, old, 2.0, "unknown")


def test_apply_with_fade_cinnamon_applies_frames_then_real_wallpaper(monkeypatch, tmp_path: Path):
    old, new = _fade_fixtures(tmp_path)
    commands = _cinnamon_gsettings_harness(monkeypatch)
    monkeypatch.setattr(desktop.time, "sleep", lambda *_args: None)

    assert DesktopSetter().apply_with_fade(new, old, 1.0, "cinnamon") == ["cinnamon"]

    uris = _picture_uri_sets(commands)
    assert uris[-1] == desktop.file_uri(new)
    frame_uris = uris[:-1]
    assert len(frame_uris) == 12
    frame_paths = [uri.removeprefix("file://") for uri in frame_uris]
    assert [Path(path).name for path in frame_paths] == [f"fade-{index:02d}.jpg" for index in range(1, 13)]
    assert all(Path(path).parent.name.startswith("mbs-fade-") for path in frame_paths)
    # Every frame file was cleaned up after the transition finished.
    assert all(not Path(path).exists() for path in frame_paths)
    # The compositor's own crossfade was suppressed for the duration of the fade.
    assert ["org.cinnamon.muffin", "background-transition", "none"] in [
        args[2:5] for args in commands if args[:2] == ["gsettings", "set"]
    ]


def test_apply_with_fade_gnome_applies_frames_then_real_wallpaper(monkeypatch, tmp_path: Path):
    old, new = _fade_fixtures(tmp_path)
    commands = _cinnamon_gsettings_harness(monkeypatch)
    monkeypatch.setattr(desktop.time, "sleep", lambda *_args: None)

    assert DesktopSetter().apply_with_fade(new, old, 1.0, "gnome") == ["gnome"]

    uris = _picture_uri_sets(commands)
    assert uris[-1] == desktop.file_uri(new)
    assert len(uris) == 13  # 12 blend frames, then the real wallpaper file
    # GNOME has no Cinnamon compositor to suppress.
    assert [args for args in commands if args[:2] == ["gsettings", "set"] and args[2] == "org.cinnamon.muffin"] == []


def test_apply_with_fade_frame_failure_falls_back_to_plain_apply(monkeypatch, tmp_path: Path):
    old, new = _fade_fixtures(tmp_path)
    commands = _cinnamon_gsettings_harness(monkeypatch)
    monkeypatch.setattr(desktop, "build_fade_frames", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")))

    assert DesktopSetter().apply_with_fade(new, old, 1.0, "cinnamon") == ["cinnamon"]
    # The plain fallback still applied the real wallpaper exactly once.
    assert _picture_uri_sets(commands) == [desktop.file_uri(new)]


def _background_gsettings(monkeypatch, values: dict, commands: list) -> None:
    """Fake gsettings for background read/apply tests.

    ``values`` maps the last argument (the schema key) to the raw gsettings
    output; unknown keys answer an empty string.
    """

    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: "/usr/bin/gsettings" if cmd == "gsettings" else None)

    def fake_check_output(args, **_kwargs):
        assert args[:2] == ["gsettings", "get"]
        return values.get(args[-1], "''\n")

    def fake_run(args, **_kwargs):
        commands.append(args)

    monkeypatch.setattr(desktop.subprocess, "check_output", fake_check_output)
    monkeypatch.setattr(desktop.subprocess, "run", fake_run)


def _set_keys(commands: list) -> list[str]:
    return [
        args[-2]
        for args in commands
        if len(args) >= 4 and args[:2] == ["gsettings", "set"]
    ]


def test_read_background_cinnamon_image_snapshot(monkeypatch):
    commands = []
    _background_gsettings(
        monkeypatch,
        {
            "picture-options": "'spanned'\n",
            "picture-uri": "'file:///home/user/pics/bg.jpg'\n",
        },
        commands,
    )

    assert desktop.read_background("cinnamon") == {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": "file:///home/user/pics/bg.jpg",
        "picture_options": "spanned",
    }


def test_read_background_gnome_records_dark_variant_only_when_different(monkeypatch):
    commands = []
    _background_gsettings(
        monkeypatch,
        {
            "picture-options": "'zoomed'\n",
            "picture-uri": "'file:///home/user/light.jpg'\n",
            "picture-uri-dark": "'file:///home/user/dark.jpg'\n",
        },
        commands,
    )

    assert desktop.read_background("gnome") == {
        "desktop": "gnome",
        "kind": "image",
        "picture_uri": "file:///home/user/light.jpg",
        "picture_options": "zoomed",
        "picture_uri_dark": "file:///home/user/dark.jpg",
    }

    commands = []
    _background_gsettings(
        monkeypatch,
        {
            "picture-options": "'zoomed'\n",
            "picture-uri": "'file:///home/user/light.jpg'\n",
            "picture-uri-dark": "''\n",
        },
        commands,
    )

    assert desktop.read_background("gnome") == {
        "desktop": "gnome",
        "kind": "image",
        "picture_uri": "file:///home/user/light.jpg",
        "picture_options": "zoomed",
    }


def test_read_background_cinnamon_solid_color(monkeypatch):
    commands = []
    _background_gsettings(
        monkeypatch,
        {
            "picture-options": "'none'\n",
            "primary-color": "'#ff0000ff'\n",
            "secondary-color": "'#00ff00ff'\n",
            "color-shading-type": "'vertical'\n",
        },
        commands,
    )

    assert desktop.read_background("cinnamon") == {
        "desktop": "cinnamon",
        "kind": "color",
        "primary_color": "#ff0000ff",
        "secondary_color": "#00ff00ff",
        "color_shading_type": "vertical",
    }

    # A "none" picture with no recorded color is not restorable.
    commands = []
    _background_gsettings(
        monkeypatch,
        {"picture-options": "'none'\n", "primary-color": "''\n"},
        commands,
    )
    assert desktop.read_background("cinnamon") is None


def test_read_background_mate_filename_snapshot(monkeypatch):
    commands = []
    _background_gsettings(
        monkeypatch,
        {
            "picture-filename": "'/home/user/pics/bg.jpg'\n",
            "picture-options": "'stretched'\n",
        },
        commands,
    )

    assert desktop.read_background("mate") == {
        "desktop": "mate",
        "kind": "image",
        "picture_filename": "/home/user/pics/bg.jpg",
        "picture_options": "stretched",
    }

    commands = []
    _background_gsettings(monkeypatch, {"picture-filename": "''\n"}, commands)
    assert desktop.read_background("mate") is None


def test_read_background_unsupported_or_unset_returns_none(monkeypatch):
    for backend in ("xfce", "kde", "unknown"):
        commands = []
        _background_gsettings(monkeypatch, {"picture-uri": "'file:///x'\n"}, commands)
        assert desktop.read_background(backend) is None

    # No picture URI configured means nothing to record.
    commands = []
    _background_gsettings(
        monkeypatch,
        {"picture-options": "'spanned'\n", "picture-uri": "''\n"},
        commands,
    )
    assert desktop.read_background("cinnamon") is None


def test_read_background_missing_gsettings_raises_for_callers_to_decide(monkeypatch):
    monkeypatch.setattr(desktop.shutil, "which", lambda cmd: None)
    for backend in ("cinnamon", "gnome", "mate"):
        try:
            desktop.read_background(backend)
        except RuntimeError:
            pass
        else:
            raise AssertionError(f"read_background({backend!r}) must raise without gsettings")


def test_background_snapshot_path_maps_image_snapshots_only():
    assert desktop.background_snapshot_path(
        {"desktop": "cinnamon", "kind": "image", "picture_uri": "file:///home/user/bg.jpg"}
    ) == Path("/home/user/bg.jpg")
    assert desktop.background_snapshot_path(
        {"desktop": "gnome", "kind": "image", "picture_uri": "file:///home/user/%20space/bg.jpg"}
    ) == Path("/home/user/ space/bg.jpg")
    assert desktop.background_snapshot_path(
        {"desktop": "mate", "kind": "image", "picture_filename": "/home/user/bg.jpg"}
    ) == Path("/home/user/bg.jpg")
    # Color snapshots and non-file URIs have no on-disk file.
    assert desktop.background_snapshot_path({"desktop": "cinnamon", "kind": "color"}) is None
    assert desktop.background_snapshot_path(
        {"desktop": "cinnamon", "kind": "image", "picture_uri": "http://example.com/bg.jpg"}
    ) is None
    assert desktop.background_snapshot_path(
        {"desktop": "cinnamon", "kind": "image", "picture_uri": ""}
    ) is None


def test_apply_background_cinnamon_image_sets_recorded_keys(monkeypatch, tmp_path: Path):
    image = tmp_path / "bg.jpg"
    image.write_bytes(b"png")
    commands = []
    _background_gsettings(monkeypatch, {"picture-uri": "'file:///somewhere/else'\n"}, commands)

    snapshot = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": desktop.file_uri(image),
        "picture_options": "zoomed",
    }
    assert DesktopSetter().apply_background(snapshot) == ["cinnamon"]
    assert _set_keys(commands) == ["picture-uri", "picture-options"]
    assert commands[0][-1] == desktop.file_uri(image)
    assert commands[1][-1] == "zoomed"


def test_apply_background_cinnamon_image_missing_file_raises(monkeypatch, tmp_path: Path):
    commands = []
    _background_gsettings(monkeypatch, {}, commands)
    snapshot = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": desktop.file_uri(tmp_path / "gone.jpg"),
    }
    try:
        DesktopSetter().apply_background(snapshot)
    except FileNotFoundError as exc:
        assert "gone.jpg" in str(exc)
    else:
        raise AssertionError("missing recorded file must raise FileNotFoundError")
    assert commands == []


def test_apply_background_gnome_color_restores_recorded_color(monkeypatch):
    commands = []
    _background_gsettings(monkeypatch, {"primary-color": "'#00000000'\n"}, commands)
    snapshot = {
        "desktop": "gnome",
        "kind": "color",
        "primary_color": "#11223344",
        "secondary_color": "#55667788",
        "color_shading_type": "diagonal",
    }

    assert DesktopSetter().apply_background(snapshot) == ["gnome-color"]
    assert _set_keys(commands) == [
        "primary-color",
        "secondary-color",
        "color-shading-type",
        "picture-options",
    ]
    assert commands[-1][-1] == "none"


def test_apply_background_gnome_image_restores_dark_picture_when_present(monkeypatch, tmp_path: Path):
    image = tmp_path / "bg.jpg"
    image.write_bytes(b"png")
    dark = tmp_path / "bg-dark.jpg"
    dark.write_bytes(b"png")
    commands = []
    _background_gsettings(monkeypatch, {"picture-uri": "'file:///somewhere/else'\n"}, commands)

    snapshot = {
        "desktop": "gnome",
        "kind": "image",
        "picture_uri": desktop.file_uri(image),
        "picture_uri_dark": desktop.file_uri(dark),
        "picture_options": "zoomed",
    }
    assert DesktopSetter().apply_background(snapshot) == ["gnome"]
    assert _set_keys(commands) == ["picture-uri", "picture-uri-dark", "picture-options"]
    assert commands[0][-1] == desktop.file_uri(image)
    assert commands[1][-1] == desktop.file_uri(dark)


def test_apply_background_gnome_image_deleted_dark_falls_back_to_primary(monkeypatch, tmp_path: Path):
    image = tmp_path / "bg.jpg"
    image.write_bytes(b"png")
    commands = []
    _background_gsettings(monkeypatch, {"picture-uri": "'file:///somewhere/else'\n"}, commands)

    snapshot = {
        "desktop": "gnome",
        "kind": "image",
        "picture_uri": desktop.file_uri(image),
        "picture_uri_dark": desktop.file_uri(tmp_path / "gone-dark.jpg"),
        "picture_options": "zoomed",
    }
    assert DesktopSetter().apply_background(snapshot) == ["gnome"]
    assert _set_keys(commands) == ["picture-uri", "picture-uri-dark", "picture-options"]
    # The recorded dark picture is gone: dark mode gets the verified
    # primary picture instead of a dangling URI.
    assert commands[1][-1] == desktop.file_uri(image)


def test_apply_background_mate_disables_fade_before_setting_filename(monkeypatch, tmp_path: Path):
    image = tmp_path / "bg.jpg"
    image.write_bytes(b"png")
    commands = []
    _background_gsettings(monkeypatch, {"background-fade": "true\n"}, commands)
    snapshot = {
        "desktop": "mate",
        "kind": "image",
        "picture_filename": str(image),
        "picture_options": "stretched",
    }

    assert DesktopSetter().apply_background(snapshot) == ["mate"]
    assert _set_keys(commands) == ["background-fade", "picture-options", "picture-filename"]
    assert commands[0][-1] == "false"
    assert commands[-1][-1] == str(image)


def test_apply_background_dry_run_writes_nothing(monkeypatch):
    commands = []
    _background_gsettings(monkeypatch, {}, commands)
    snapshot = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": "file:///home/user/bg.jpg",
    }
    assert DesktopSetter(dry_run=True).apply_background(snapshot) == ["dry-run-restore:cinnamon:image"]
    assert commands == []


def test_apply_background_rejects_snapshots_from_non_restorable_desktops(monkeypatch):
    commands = []
    _background_gsettings(monkeypatch, {}, commands)
    for desktop_name in ("xfce", "kde", "unknown"):
        try:
            DesktopSetter().apply_background(
                {"desktop": desktop_name, "kind": "image", "picture_uri": "file:///x/bg.jpg"}
            )
        except ValueError:
            pass
        else:
            raise AssertionError(f"desktop {desktop_name!r} must not be restorable")
    assert commands == []


def test_apply_background_unknown_kind_raises(monkeypatch):
    _background_gsettings(monkeypatch, {}, [])
    try:
        DesktopSetter().apply_background({"desktop": "cinnamon", "kind": "blob"})
    except ValueError:
        pass
    else:
        raise AssertionError("unknown snapshot kind must raise ValueError")


def test_resolve_desktop_reports_concrete_backend(monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "Cinnamon")
    monkeypatch.delenv("DESKTOP_SESSION", raising=False)
    monkeypatch.delenv("GDMSESSION", raising=False)
    setter = DesktopSetter()
    assert setter.resolve_desktop("auto") == "cinnamon"
    assert setter.resolve_desktop("GNOME") == "gnome"
