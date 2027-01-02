import os
import random
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageEnhance, ImageOps

from mint_background_switcher import service
from mint_background_switcher.config import (
    MAX_EXCLUDED_SOURCE_PATHS,
    RANDOM_EFFECT_CHOICES,
    Config,
    Profile,
    load_config,
    save_config,
)
from mint_background_switcher.desktop import LockscreenMirrorResult
from mint_background_switcher.images import BRIGHTNESS_FACTOR, CONTRAST_FACTOR, DARKEN_FACTOR
from mint_background_switcher.monitor import Monitor
from mint_background_switcher.service import (
    MAX_EXCLUDED_IMAGES,
    NoRestorableBackgroundError,
    RestorableBackgroundMismatchError,
    RestorableBackgroundMissingError,
    add_excluded_images,
    add_excluded_source_paths,
    black_screen,
    clear_background,
    clear_excluded_images,
    current_source_images,
    exclude_current_images,
    get_excluded_images,
    list_excluded_source_paths,
    previous_wallpaper,
    remove_excluded_images,
    remove_excluded_source_paths,
    night_schedule_action,
    resume,
    save_current_wallpaper,
    switch_once,
)
from mint_background_switcher.state import RuntimeState, load_state, save_state
from mint_background_switcher.working_storage import WorkingDirectoryError, prepare_working_directory


def _write_images(folder: Path, count: int = 4) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for idx in range(count):
        Image.new("RGB", (80 + idx * 10, 40 + idx * 5), (idx * 40, 0, 255 - idx * 40)).save(folder / f"img{idx}.png")


def _setup_profile(monkeypatch, tmp_path: Path) -> None:
    class _FakeDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            return ["fake"]

        def apply_black(self, *_args, **_kwargs):
            return ["fake-black"]

        def supports_solid_black(self, *_args, **_kwargs):
            return False

    config_dir = tmp_path / "config"
    cache_dir = tmp_path / "cache"
    image_dir = tmp_path / "images"
    _write_images(image_dir)
    monkeypatch.setenv("MBS_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("MBS_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0,B:120x80+100+0")
    monkeypatch.setattr("mint_background_switcher.service.DesktopSetter", _FakeDesktopSetter)
    save_config(
        Config(
            active_profile="P",
            profiles={"P": Profile(name="P", shared_folders=[str(image_dir)], desktop="unknown")},
        )
    )


def test_individual_picture_source_rotates_in_dry_run_and_live_modes(monkeypatch, tmp_path: Path):
    class _FakeDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            return ["fake"]

        def apply_black(self, *_args, **_kwargs):
            raise AssertionError("a valid individual picture must not use black fallback")

    picture = tmp_path / "favorite.png"
    Image.new("RGB", (100, 80), (25, 100, 175)).save(picture)
    source_bytes = picture.read_bytes()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    monkeypatch.setattr(service, "DesktopSetter", _FakeDesktopSetter)
    save_config(
        Config(
            active_profile="P",
            profiles={"P": Profile(name="P", shared_folders=[str(picture)])},
        )
    )

    preview = switch_once("P", dry_run=True, rng=random.Random(2))
    live = switch_once("P", dry_run=False, rng=random.Random(2))

    assert preview.images == live.images == [str(picture.resolve())]
    assert preview.action == live.action == "next"
    assert preview.applied is False
    assert live.applied is True
    assert picture.read_bytes() == source_bytes
    assert load_state().last_images == [str(picture.resolve())]
    assert (tmp_path / "cache" / "library-index.sqlite3").is_file()
    with Image.open(live.wallpaper) as wallpaper:
        assert wallpaper.size == (100, 80)
        assert wallpaper.getpixel((50, 40)) == (25, 100, 175)


def test_current_source_images_is_unique_ordered_and_read_only(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    first = tmp_path / "pictures" / "first.png"
    second = tmp_path / "pictures" / "second.png"
    missing = tmp_path / "pictures" / "missing.png"
    first.parent.mkdir()
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    original = RuntimeState(
        paused=True,
        last_wallpaper=str(tmp_path / "current.png"),
        last_images=[str(first), str(second), str(first), "", str(missing)],
    )
    save_state(original)

    assert current_source_images() == [first, second, missing]
    assert load_state().to_dict() == original.to_dict()
    assert first.read_bytes() == b"first"
    assert second.read_bytes() == b"second"


def test_dry_run_next_black_and_resume_do_not_persist_state(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:shared": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before = load_state().to_dict()

    next_result = switch_once("P", dry_run=True, rng=random.Random(1))
    assert next_result.applied is False
    assert load_state().to_dict() == before

    black_result = black_screen("P", dry_run=True)
    assert black_result.applied is False
    assert black_result.wallpaper.name == "P-dry-run-black.png"
    assert black_result.wallpaper.exists()
    assert not (tmp_path / "cache" / "P-black.png").exists()
    assert load_state().to_dict() == before

    resume_result = resume("P", dry_run=True)
    assert resume_result.applied is False
    assert load_state().to_dict() == before
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()


def test_black_screen_honors_cancellation_before_side_effects(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    original = RuntimeState(paused=False, black_screen=False, last_wallpaper="sentinel.png")
    save_state(original)

    with pytest.raises(service.SwitchCancelled, match="cancelled"):
        black_screen("P", cancelled=lambda: True)

    assert load_state().to_dict() == original.to_dict()
    assert not (tmp_path / "cache" / "P-black.png").exists()


def test_solid_black_applies_before_generating_fallback(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    calls = []

    class _SolidBlackSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def supports_solid_black(self, desktop: str = "auto") -> bool:
            calls.append(("supports", desktop))
            return True

        def apply_black(self, image_path=None, desktop: str = "auto"):
            calls.append(("apply_black", image_path, desktop))
            return ["solid-black"]

    def fake_detect_monitors():
        calls.append(("detect_monitors",))
        return [service.Monitor("A", 100, 80, 0, 0)]

    def fake_compose_black(monitors, output_path):
        calls.append(("compose_black", len(monitors), Path(output_path).name))
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"black")
        return Path(output_path)

    monkeypatch.setattr(service, "DesktopSetter", _SolidBlackSetter)
    monkeypatch.setattr(service, "detect_monitors", fake_detect_monitors)
    monkeypatch.setattr(service, "compose_black", fake_compose_black)

    result = black_screen("P", dry_run=False)

    assert calls[:5] == [
        ("supports", "unknown"),
        ("apply_black", None, "unknown"),
        ("apply_black", None, "unknown"),
        ("detect_monitors",),
        ("compose_black", 1, "P-black.png"),
    ]
    assert result.wallpaper.name == "P-black.png"
    assert load_state().black_screen is True


def test_clear_background_dry_run_does_not_persist_state(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before = load_state().to_dict()

    result = clear_background("P", color="white", dry_run=True)

    assert result.applied is False
    assert result.action == "clear-background"
    assert result.wallpaper is not None
    assert result.wallpaper.name == "P-dry-run-clear.png"
    assert result.wallpaper.exists()
    # A live clear wallpaper must not be created by the dry run.
    assert not (tmp_path / "cache" / "P-clear.png").exists()
    # A dry run must not touch runtime state at all.
    assert load_state().to_dict() == before


def test_clear_background_resumes_rotation_and_records_previous(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    calls: list[tuple] = []

    class _SolidSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, image_path, desktop="auto"):
            calls.append(("apply", Path(image_path).name, desktop))
            return ["solid"]

        def supports_solid_black(self, desktop="auto"):
            return True

        def apply_black(self, image_path=None, desktop="auto"):
            raise AssertionError("clear background must not use the black-screen path")

    def fake_detect_monitors():
        calls.append(("detect_monitors",))
        return [service.Monitor("A", 100, 80, 0, 0)]

    def fake_compose_solid_color(monitors, output_path, rgb):
        calls.append(("compose_solid_color", len(monitors), Path(output_path).name, tuple(rgb)))
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"solid")
        return Path(output_path)

    # Start from a paused/black state whose current wallpaper has a real file
    # and recorded source images, so it is restorable via "previous".
    old_wallpaper = tmp_path / "cache" / "P-active-0.png"
    old_wallpaper.parent.mkdir(parents=True, exist_ok=True)
    old_wallpaper.write_bytes(b"old")
    old_image = tmp_path / "images" / "img0.png"
    save_state(
        RuntimeState(
            paused=True,
            black_screen=True,
            active_profile="P",
            last_wallpaper=str(old_wallpaper),
            last_images=[str(old_image)],
        )
    )

    monkeypatch.setattr(service, "DesktopSetter", _SolidSetter)
    monkeypatch.setattr(service, "detect_monitors", fake_detect_monitors)
    monkeypatch.setattr(service, "compose_solid_color", fake_compose_solid_color)

    result = clear_background("P", color="#ff0000", dry_run=False)

    assert result.applied is True
    assert result.action == "clear-background"
    assert result.wallpaper is not None
    assert result.wallpaper.name == "P-clear.png"
    # The requested color is parsed to an RGB triple and composed.
    assert ("compose_solid_color", 1, "P-clear.png", (255, 0, 0)) in calls
    # The solid file is what gets applied to the desktop.
    assert any(c[0] == "apply" and c[1] == "P-clear.png" for c in calls)

    state = load_state()
    # Non-sticky: rotation resumes, no sticky black/pause is left behind.
    assert state.black_screen is False
    assert state.black_reason == ""
    assert state.paused is False
    # The solid composite is now the current wallpaper with no source images.
    assert state.last_wallpaper is not None
    assert state.last_wallpaper.endswith("P-clear.png")
    assert state.last_images == []
    # The wallpaper that was cleared is restorable via "previous".
    restored = previous_wallpaper("P", dry_run=True)
    assert restored.action == "previous"
    assert restored.wallpaper is not None
    assert restored.wallpaper.name == "P-prev-0.png"


def test_clear_background_rejects_unknown_color(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="unknown color"):
        clear_background("P", color="definitely-not-a-color", dry_run=True)


def test_clear_background_honors_cancellation_before_side_effects(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    original = RuntimeState(paused=False, black_screen=False, last_wallpaper="sentinel.png")
    save_state(original)

    with pytest.raises(service.SwitchCancelled, match="cancelled"):
        clear_background("P", color="black", cancelled=lambda: True)

    assert load_state().to_dict() == original.to_dict()
    assert not (tmp_path / "cache" / "P-clear.png").exists()


def test_live_next_uses_alternating_prebuilt_files(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    first = switch_once("P", dry_run=False, rng=random.Random(3))
    first_state = load_state()
    second = switch_once("P", dry_run=False, rng=random.Random(4))
    second_state = load_state()
    preview = switch_once("P", dry_run=True, rng=random.Random(5))

    assert first.wallpaper.name == "P-active-1.png"
    assert second.wallpaper.name == "P-active-0.png"
    assert first.wallpaper != second.wallpaper
    assert first_state.wallpaper_slot == 1
    assert second_state.wallpaper_slot == 0
    assert preview.wallpaper.name == "P-dry-run.png"
    assert load_state().wallpaper_slot == second_state.wallpaper_slot


def test_live_next_uses_configured_working_directory(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    custom = tmp_path / "external" / "MBS Working Files"
    custom.parent.mkdir()
    custom.mkdir()
    prepare_working_directory(custom, cfg)
    cfg.working_directory = str(custom)
    save_config(cfg)

    result = switch_once("P", dry_run=False, rng=random.Random(3))

    assert result.wallpaper.parent == custom.resolve()
    assert result.wallpaper.exists()
    assert not (tmp_path / "cache" / result.wallpaper.name).exists()
    assert (custom / "library-index.sqlite3").is_file()


def test_first_indexed_rotation_clears_all_legacy_path_pools(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    legacy_paths = [f"/legacy/library/image-{index:05d}.jpg" for index in range(5000)]
    save_state(
        RuntimeState(
            remaining={
                "profile:P:shared": list(legacy_paths),
                "profile:Other:postcard": list(legacy_paths),
            }
        )
    )

    switch_once("P", dry_run=False, rng=random.Random(3))

    assert load_state().remaining == {}
    assert (tmp_path / "config" / "state.json").stat().st_size < 2_000


def test_missing_custom_working_directory_fails_closed(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.working_directory = str(tmp_path / "unmounted" / "MBS")
    save_config(cfg)

    with pytest.raises(WorkingDirectoryError, match="does not exist"):
        switch_once("P", dry_run=False, rng=random.Random(3))

    assert list((tmp_path / "cache").glob("P-*.png")) == []


def test_cancelled_rotation_does_not_apply_or_commit_state(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "span"
    save_config(cfg)
    before = load_state().to_dict()
    cancelled = False

    def compose_then_cancel(_monitors, _image, output_path, *, bar_color="black", fit_mode="fit_bars"):
        nonlocal cancelled
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"completed inactive wallpaper")
        cancelled = True
        return Path(output_path)

    monkeypatch.setattr(service, "compose_span", compose_then_cancel)
    monkeypatch.setattr(
        service.DesktopSetter,
        "apply",
        lambda *_args, **_kwargs: pytest.fail("cancelled wallpaper was applied"),
    )

    with pytest.raises(service.SwitchCancelled, match="cancelled"):
        switch_once("P", dry_run=False, cancelled=lambda: cancelled)

    assert load_state().to_dict() == before
    profile = cfg.get_profile("P")
    index = service.LibraryIndex(tmp_path / "cache")
    snapshot = index.ensure(profile.shared_folders, recursive=profile.recursive)
    assert index.remaining_count(snapshot.signature, "profile:P:span") == 0


def test_save_current_wallpaper_copies_composite_without_changing_state(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    current = switch_once("P", dry_run=False, rng=random.Random(3))
    before = load_state().to_dict()
    destination = tmp_path / "saved" / "desktop.png"

    saved = save_current_wallpaper(destination)

    assert saved == destination.resolve()
    assert saved.read_bytes() == current.wallpaper.read_bytes()
    assert load_state().to_dict() == before


def test_save_current_wallpaper_requires_force_to_overwrite(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    current = switch_once("P", dry_run=False, rng=random.Random(3))
    destination = tmp_path / "desktop.png"
    destination.write_bytes(b"existing")
    destination.chmod(0o600)

    with pytest.raises(FileExistsError, match="Destination already exists"):
        save_current_wallpaper(destination)

    staged_modes = []
    original_copyfileobj = service.shutil.copyfileobj

    def observe_staged_mode(source_file, destination_file):
        staged_modes.append(os.fstat(destination_file.fileno()).st_mode & 0o777)
        original_copyfileobj(source_file, destination_file)

    monkeypatch.setattr(service.shutil, "copyfileobj", observe_staged_mode)
    saved = save_current_wallpaper(destination, overwrite=True)
    assert staged_modes == [0o600]
    assert saved.read_bytes() == current.wallpaper.read_bytes()
    assert saved.stat().st_mode & 0o777 == 0o600


def test_save_current_wallpaper_new_file_respects_umask(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    switch_once("P", dry_run=False, rng=random.Random(3))
    destination = tmp_path / "desktop.png"

    previous_umask = os.umask(0o077)
    try:
        saved = save_current_wallpaper(destination)
    finally:
        os.umask(previous_umask)

    assert saved.stat().st_mode & 0o777 == 0o600


def test_save_current_wallpaper_requires_explicit_png_file(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    switch_once("P", dry_run=False, rng=random.Random(3))
    directory = tmp_path / "exports.png"
    directory.mkdir()

    with pytest.raises(ValueError, match="must use a .png extension"):
        save_current_wallpaper(tmp_path / "desktop.jpg")
    with pytest.raises(ValueError, match="not a directory"):
        save_current_wallpaper(directory)


def test_save_current_wallpaper_rejects_symlink_without_touching_target(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    switch_once("P", dry_run=False, rng=random.Random(3))
    target = tmp_path / "unrelated.png"
    target.write_bytes(b"unrelated")
    destination = tmp_path / "desktop.png"
    destination.symlink_to(target)

    with pytest.raises(ValueError, match="must not be a symbolic link"):
        save_current_wallpaper(destination, overwrite=True)

    assert destination.is_symlink()
    assert target.read_bytes() == b"unrelated"


def test_save_current_wallpaper_copy_failure_preserves_destination(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    switch_once("P", dry_run=False, rng=random.Random(3))
    destination = tmp_path / "desktop.png"
    destination.write_bytes(b"existing")

    def fail_mid_copy(source_file, destination_file):
        destination_file.write(source_file.read(8))
        raise OSError("simulated copy failure")

    monkeypatch.setattr(service.shutil, "copyfileobj", fail_mid_copy)

    with pytest.raises(OSError, match="simulated copy failure"):
        save_current_wallpaper(destination, overwrite=True)

    assert destination.read_bytes() == b"existing"
    assert list(tmp_path.glob(".desktop.png.*.tmp")) == []


def test_save_current_wallpaper_holds_rotation_lock_until_snapshot_is_staged(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    current = switch_once("P", dry_run=False, rng=random.Random(3))
    expected = current.wallpaper.read_bytes()
    destination = tmp_path / "desktop.png"
    copy_started = threading.Event()
    allow_copy_to_finish = threading.Event()
    rotation_started = threading.Event()
    rotation_finished = threading.Event()
    errors: list[BaseException] = []
    original_copyfileobj = service.shutil.copyfileobj

    def delayed_copy(source_file, destination_file):
        destination_file.write(source_file.read(8))
        copy_started.set()
        if not allow_copy_to_finish.wait(timeout=2):
            raise TimeoutError("test did not release staged copy")
        original_copyfileobj(source_file, destination_file)

    def save_worker():
        try:
            save_current_wallpaper(destination)
        except BaseException as exc:  # pragma: no cover - assertion reports thread failures
            errors.append(exc)

    def rotate_worker():
        rotation_started.set()
        try:
            switch_once("P", dry_run=False, rng=random.Random(4))
            switch_once("P", dry_run=False, rng=random.Random(5))
        except BaseException as exc:  # pragma: no cover - assertion reports thread failures
            errors.append(exc)
        finally:
            rotation_finished.set()

    monkeypatch.setattr(service.shutil, "copyfileobj", delayed_copy)
    save_thread = threading.Thread(target=save_worker)
    rotate_thread = threading.Thread(target=rotate_worker)
    save_thread.start()
    assert copy_started.wait(timeout=2)
    rotate_thread.start()
    assert rotation_started.wait(timeout=2)

    assert not rotation_finished.wait(timeout=0.1)
    allow_copy_to_finish.set()
    save_thread.join(timeout=3)
    rotate_thread.join(timeout=3)

    assert not save_thread.is_alive()
    assert not rotate_thread.is_alive()
    assert errors == []
    assert destination.read_bytes() == expected


def test_save_current_wallpaper_serializes_with_black_screen(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    current = black_screen("P", dry_run=False)
    expected = current.wallpaper.read_bytes()
    destination = tmp_path / "desktop.png"
    copy_started = threading.Event()
    allow_copy_to_finish = threading.Event()
    black_invoked = threading.Event()
    solid_black_applied = threading.Event()
    compose_started = threading.Event()
    errors: list[BaseException] = []
    solid_black_calls = []
    original_copyfileobj = service.shutil.copyfileobj

    class _SolidBlackSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def supports_solid_black(self, desktop: str = "auto") -> bool:
            return True

        def apply_black(self, image_path=None, desktop: str = "auto"):
            solid_black_calls.append((image_path, desktop))
            if image_path is None:
                solid_black_applied.set()
            return ["solid-black"]

    def delayed_copy(source_file, destination_file):
        destination_file.write(source_file.read(8))
        copy_started.set()
        if not allow_copy_to_finish.wait(timeout=2):
            raise TimeoutError("test did not release staged copy")
        original_copyfileobj(source_file, destination_file)

    def replacement_black(monitors, output_path):
        compose_started.set()
        Path(output_path).write_bytes(b"replacement-black-wallpaper")
        return Path(output_path)

    def save_worker():
        try:
            save_current_wallpaper(destination)
        except BaseException as exc:  # pragma: no cover - assertion reports thread failures
            errors.append(exc)

    def black_worker():
        black_invoked.set()
        try:
            black_screen("P", dry_run=False)
        except BaseException as exc:  # pragma: no cover - assertion reports thread failures
            errors.append(exc)

    monkeypatch.setattr(service.shutil, "copyfileobj", delayed_copy)
    monkeypatch.setattr(service, "compose_black", replacement_black)
    monkeypatch.setattr(service, "DesktopSetter", _SolidBlackSetter)
    save_thread = threading.Thread(target=save_worker)
    black_thread = threading.Thread(target=black_worker)
    save_thread.start()
    assert copy_started.wait(timeout=2)
    black_thread.start()
    assert black_invoked.wait(timeout=2)
    assert solid_black_applied.wait(timeout=0.5)

    assert solid_black_calls == [(None, "unknown")]
    assert not compose_started.wait(timeout=0.1)
    allow_copy_to_finish.set()
    save_thread.join(timeout=3)
    black_thread.join(timeout=3)

    assert not save_thread.is_alive()
    assert not black_thread.is_alive()
    assert errors == []
    assert solid_black_calls == [(None, "unknown"), (None, "unknown")]
    assert destination.read_bytes() == expected


def test_save_current_wallpaper_rejects_missing_source(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    missing = tmp_path / "missing.png"
    save_state(RuntimeState(last_wallpaper=str(missing)))

    with pytest.raises(FileNotFoundError, match="Current wallpaper file is missing"):
        save_current_wallpaper(tmp_path / "desktop.png")


def test_save_current_wallpaper_rejects_special_destination(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    switch_once("P", dry_run=False, rng=random.Random(3))
    destination = tmp_path / "desktop.png"
    os.mkfifo(destination)

    with pytest.raises(ValueError, match="must be a regular file"):
        save_current_wallpaper(destination, overwrite=True)


def test_save_current_wallpaper_rejects_cache_file_as_destination(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    current = switch_once("P", dry_run=False, rng=random.Random(3))
    before = current.wallpaper.read_bytes()

    with pytest.raises(ValueError, match="must differ from the current cache file"):
        save_current_wallpaper(current.wallpaper, overwrite=True)

    assert current.wallpaper.read_bytes() == before


def test_save_current_wallpaper_requires_live_wallpaper(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    with pytest.raises(RuntimeError, match="run 'next' first"):
        save_current_wallpaper(tmp_path / "desktop.png")


def test_same_mode_uses_one_shared_image_for_every_monitor(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "same"
    save_config(cfg)
    captured = {}

    def fake_compose_per_monitor(monitors, image_by_monitor, output_path, *, bar_color="black", fit_mode="fit_bars"):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["image_by_monitor"] = dict(image_by_monitor)
        captured["bar_color"] = bar_color
        captured["fit_mode"] = fit_mode
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"same")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_per_monitor", fake_compose_per_monitor)

    result = switch_once("P", dry_run=False, rng=random.Random(7))
    state = load_state()

    assert result.action == "next"
    assert len(result.images) == 1
    assert captured["monitors"] == ["A", "B"]
    assert captured["image_by_monitor"] == {"A": result.images[0], "B": result.images[0]}
    assert captured["bar_color"] == "black"
    assert captured["fit_mode"] == "fit_bars"
    assert "profile:P:same" not in state.remaining


def test_switch_once_passes_profile_fit_mode_to_composers(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.fit_mode = "scale_and_crop"
    save_config(cfg)
    captured = {}

    def fake_compose_per_monitor(monitors, image_by_monitor, output_path, *, bar_color="black", fit_mode="fit_bars"):
        captured["fit_mode"] = fit_mode
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"same")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_per_monitor", fake_compose_per_monitor)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    assert result.action == "next"
    assert captured["fit_mode"] == "scale_and_crop"


def test_sequential_profile_rotates_live_in_folder_order_and_wraps(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.sequential = True
    save_config(cfg)
    ordered = sorted(service.scan_images([str(tmp_path / "images")], recursive=True))
    assert len(ordered) == 4

    seen = [switch_once("P", dry_run=False).images[0] for _ in range(5)]

    assert seen[:4] == ordered
    assert seen[4] == ordered[0]


def test_random_profile_stays_unordered_with_sequential_flag_absent(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    save_config(cfg)

    assert cfg.get_profile("P").sequential is False
    result = switch_once("P", dry_run=False, rng=random.Random(7))
    assert result.images[0] in service.scan_images([str(tmp_path / "images")], recursive=True)


def test_live_rotation_respects_image_types_filter(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    extra = tmp_path / "images" / "extra.jpg"
    Image.new("RGB", (90, 45), (10, 20, 30)).save(extra)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.image_types = ["png"]
    save_config(cfg)

    seen = [switch_once("P", dry_run=False, rng=random.Random(7)).images[0] for _ in range(4)]

    assert all(path.endswith(".png") for path in seen)
    assert str(extra.resolve()) not in seen


def test_dry_run_respects_image_types_filter(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    extra = tmp_path / "images" / "extra.jpg"
    Image.new("RGB", (90, 45), (10, 20, 30)).save(extra)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.image_types = ["png"]
    save_config(cfg)

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "next"
    assert result.images[0].endswith(".png")
    assert str(extra.resolve()) not in [str(path) for path in result.images]


def test_montage_mode_uses_four_images_per_monitor(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "montage"
    save_config(cfg)
    captured = {}

    def fake_compose_montage(monitors, images_by_monitor, output_path, *, bar_color="black", fit_mode="fit_bars"):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["images_by_monitor"] = {name: list(paths) for name, paths in images_by_monitor.items()}
        captured["bar_color"] = bar_color
        captured["fit_mode"] = fit_mode
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"montage")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_montage", fake_compose_montage)

    result = switch_once("P", dry_run=False, rng=random.Random(7))
    state = load_state()

    assert result.action == "next"
    assert len(result.images) == 8
    assert captured["monitors"] == ["A", "B"]
    assert captured["images_by_monitor"] == {"A": result.images[:4], "B": result.images[4:]}
    assert all(len(paths) == 4 for paths in captured["images_by_monitor"].values())
    assert captured["bar_color"] == "black"
    assert captured["fit_mode"] == "fit_bars"
    assert "profile:P:montage" not in state.remaining


def test_collage_mode_uses_five_images_per_monitor(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "collage"
    save_config(cfg)
    captured = {}

    def fake_compose_collage(monitors, images_by_monitor, output_path, *, bar_color="black", fit_mode="fit_bars", count=5):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["images_by_monitor"] = {name: list(paths) for name, paths in images_by_monitor.items()}
        captured["bar_color"] = bar_color
        captured["fit_mode"] = fit_mode
        captured["count"] = count
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"collage")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_collage", fake_compose_collage)
    draw_counts = []
    original_draw = service.LibrarySelection.draw

    def observed_draw(selection, signature, bucket, count, *, rng=None, sequential=False, orientations=None):
        draw_counts.append((bucket, count))
        return original_draw(
            selection,
            signature,
            bucket,
            count,
            rng=rng,
            sequential=sequential,
            orientations=orientations,
        )

    monkeypatch.setattr(service.LibrarySelection, "draw", observed_draw)

    result = switch_once("P", dry_run=False, rng=random.Random(7))
    state = load_state()

    assert result.action == "next"
    assert len(result.images) == 10
    assert captured["monitors"] == ["A", "B"]
    assert captured["images_by_monitor"] == {"A": result.images[:5], "B": result.images[5:]}
    assert all(len(paths) == 5 for paths in captured["images_by_monitor"].values())
    assert captured["bar_color"] == "black"
    assert captured["fit_mode"] == "fit_bars"
    assert captured["count"] == 5
    assert "profile:P:collage" not in state.remaining
    assert draw_counts == [("profile:P:collage", 10)]


def test_collage_mode_uses_configured_picture_count_per_monitor(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "collage"
    cfg.get_profile("P").collage_count = 3
    save_config(cfg)
    captured = {}

    def fake_compose_collage(monitors, images_by_monitor, output_path, *, bar_color="black", fit_mode="fit_bars", count=5):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["images_by_monitor"] = {name: list(paths) for name, paths in images_by_monitor.items()}
        captured["count"] = count
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"collage")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_collage", fake_compose_collage)
    draw_counts = []
    original_draw = service.LibrarySelection.draw

    def observed_draw(selection, signature, bucket, count, *, rng=None, sequential=False, orientations=None):
        draw_counts.append((bucket, count))
        return original_draw(
            selection,
            signature,
            bucket,
            count,
            rng=rng,
            sequential=sequential,
            orientations=orientations,
        )

    monkeypatch.setattr(service.LibrarySelection, "draw", observed_draw)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    assert result.action == "next"
    assert len(result.images) == 6
    assert captured["monitors"] == ["A", "B"]
    assert captured["images_by_monitor"] == {"A": result.images[:3], "B": result.images[3:]}
    assert all(len(paths) == 3 for paths in captured["images_by_monitor"].values())
    assert captured["count"] == 3
    assert draw_counts == [("profile:P:collage", 6)]


def test_collage_dry_run_skips_malformed_images_without_changing_sources_or_state(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "collage"
    save_config(cfg)
    image_dir = tmp_path / "images"
    broken = image_dir / "broken.jpg"
    broken.write_bytes(b"not a decodable image")
    source_bytes = {path: path.read_bytes() for path in image_dir.iterdir()}
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:collage": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "next"
    assert result.applied is False
    assert len(result.images) == 10
    assert str(broken.resolve()) not in result.images
    assert result.wallpaper.exists()
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not (tmp_path / "cache" / "library-index.sqlite3").exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_collage_mode_uses_black_fallback_when_all_images_are_malformed(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "collage"
    cfg.get_profile("P").effect = "invert"
    save_config(cfg)
    image_dir = tmp_path / "images"
    for image_path in image_dir.glob("*.png"):
        image_path.unlink()
    (image_dir / "broken.jpg").write_bytes(b"not a decodable image")

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "black-fallback"
    assert result.applied is False
    assert result.images == []
    assert result.wallpaper.exists()
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]


def test_collage_decode_retry_is_bounded_before_safe_black_fallback(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "collage"
    save_config(cfg)
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=24)
    attempts = []

    def fail_selected_source(_monitors, images_by_monitor, _output_path, *, bar_color="black", fit_mode="fit_bars", count=5):
        selected = [path for paths in images_by_monitor.values() for path in paths]
        attempts.append(selected)
        raise service.ImageDecodeError(selected[0])

    monkeypatch.setattr(service, "compose_collage", fail_selected_source)

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "black-fallback"
    assert result.images == []
    assert len(attempts) == 10
    assert len({batch[0] for batch in attempts}) == 10
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]


def test_span_mode_skips_corrupt_source_and_uses_healthy_image(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "span"
    save_config(cfg)
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=3)
    corrupt = image_dir / "corrupt.png"
    corrupt.write_bytes(b"not image bytes")

    for seed in range(12):
        result = switch_once("P", dry_run=True, rng=random.Random(seed))
        assert result.action == "next"
        assert len(result.images) == 1
        assert result.images[0] != str(corrupt.resolve())


def test_span_mode_all_corrupt_sources_fall_back_to_black(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "span"
    save_config(cfg)
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=2)
    for path in image_dir.iterdir():
        path.write_bytes(b"corrupt")

    result = switch_once("P", dry_run=True, rng=random.Random(3))

    assert result.action == "black-fallback"
    assert result.images == []
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]


def test_same_mode_skips_corrupt_source_and_uses_healthy_image(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0,B:120x80+100+0")
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=3)
    corrupt = image_dir / "corrupt.png"
    corrupt.write_bytes(b"not image bytes")
    cfg = service.load_config()
    cfg.get_profile("P").mode = "same"
    save_config(cfg)

    for seed in range(12):
        result = switch_once("P", dry_run=True, rng=random.Random(seed))
        assert result.action == "next"
        assert len(result.images) == 1
        assert result.images[0] != str(corrupt.resolve())


def test_shared_mode_skips_corrupt_source_and_uses_healthy_images(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0,B:120x80+100+0")
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=3)
    corrupt = image_dir / "corrupt.png"
    corrupt.write_bytes(b"not image bytes")
    cfg = service.load_config()
    cfg.get_profile("P").mode = "shared"
    save_config(cfg)

    for seed in range(12):
        result = switch_once("P", dry_run=True, rng=random.Random(seed))
        assert result.action == "next"
        assert len(result.images) == 2
        assert all(path != str(corrupt.resolve()) for path in result.images)


def test_montage_mode_skips_corrupt_source_and_uses_healthy_images(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=8)
    corrupt = image_dir / "corrupt.png"
    corrupt.write_bytes(b"not image bytes")
    cfg = service.load_config()
    cfg.get_profile("P").mode = "montage"
    save_config(cfg)

    for seed in range(8):
        result = switch_once("P", dry_run=True, rng=random.Random(seed))
        assert result.action == "next"
        assert len(result.images) == 8
        assert all(path != str(corrupt.resolve()) for path in result.images)


def test_per_monitor_mode_skips_corrupt_source_and_uses_healthy_images(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0,B:120x80+100+0")
    folder_a = tmp_path / "images-a"
    folder_b = tmp_path / "images-b"
    _write_images(folder_a, count=2)
    (folder_a / "corrupt.png").write_bytes(b"not image bytes")
    _write_images(folder_b, count=2)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "per-monitor"
    profile.monitor_folders = {"A": [str(folder_a)], "B": [str(folder_b)]}
    save_config(cfg)

    for seed in range(12):
        result = switch_once("P", dry_run=True, rng=random.Random(seed))
        assert result.action == "next"
        assert len(result.images) == 2
        assert all(path != str((folder_a / "corrupt.png").resolve()) for path in result.images)
        # Each monitor keeps its own folder's picture (no cross-monitor leak).
        assert sum(1 for path in result.images if Path(path).parent == folder_a.resolve()) == 1
        assert sum(1 for path in result.images if Path(path).parent == folder_b.resolve()) == 1


def test_all_corrupt_sources_fall_back_to_black_in_every_mode(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=2)
    for path in image_dir.iterdir():
        path.write_bytes(b"corrupt")
    cfg = service.load_config()
    profile = cfg.get_profile("P")

    for mode in ("span", "same", "shared", "montage"):
        profile.mode = mode
        save_config(cfg)
        result = switch_once("P", dry_run=True, rng=random.Random(3))
        assert result.action == "black-fallback"
        assert result.images == []

    profile.mode = "per-monitor"
    profile.monitor_folders = {"A": [str(image_dir)], "B": [str(image_dir)]}
    save_config(cfg)
    result = switch_once("P", dry_run=True, rng=random.Random(3))
    assert result.action == "black-fallback"
    assert result.images == []


def test_per_monitor_partial_pool_drain_black_fallback_reports_no_images(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    folder_a = tmp_path / "only-corrupt"
    folder_a.mkdir()
    (folder_a / "corrupt.png").write_bytes(b"not an image")
    folder_b = tmp_path / "healthy"
    _write_images(folder_b, count=1)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "per-monitor"
    profile.monitor_folders = {"A": [str(folder_a)], "B": [str(folder_b)]}
    save_config(cfg)

    result = switch_once("P", dry_run=True, rng=random.Random(5))

    assert result.action == "black-fallback"
    assert result.images == []
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]


def test_live_span_switch_persistently_discards_corrupt_source(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "span"
    save_config(cfg)
    image_dir = tmp_path / "images"
    for path in list(image_dir.iterdir()):
        path.unlink()
    healthy = image_dir / "good.png"
    Image.new("RGB", (160, 100), (8, 8, 168)).save(healthy)
    corrupt = image_dir / "corrupt.png"
    corrupt.write_bytes(b"truncated or wrong bytes")
    calls: list[tuple] = []

    class _FakeDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            calls.append("apply")

        def apply_black(self, _image_path, _desktop: str = "auto"):
            calls.append("apply_black")

    monkeypatch.setattr("mint_background_switcher.service.DesktopSetter", _FakeDesktopSetter)

    for seed in range(3):
        result = switch_once("P", dry_run=False, rng=random.Random(seed))
        assert result.action == "next"
        assert result.images == [str(healthy)]
    assert calls == ["apply"] * 3
    # The corrupt source file itself is never modified or deleted.
    assert corrupt.read_bytes() == b"truncated or wrong bytes"


def test_live_span_switch_all_corrupt_sources_falls_back_to_black(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "span"
    save_config(cfg)
    image_dir = tmp_path / "images"
    _write_images(image_dir, count=2)
    for path in image_dir.iterdir():
        path.write_bytes(b"corrupt")
    calls: list[tuple] = []

    class _FakeDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            calls.append(("apply",))

        def apply_black(self, image_path, desktop: str = "auto"):
            calls.append(("apply_black", Path(image_path).name, desktop, self.dry_run))

    monkeypatch.setattr("mint_background_switcher.service.DesktopSetter", _FakeDesktopSetter)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    assert result.action == "black-fallback"
    assert result.images == []
    assert calls == [("apply_black", "P-active-1.png", "unknown", False)]


def test_postcard_mode_uses_configured_images_per_monitor_size_tilt_and_background(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "postcard"
    profile.postcard_count = 7
    profile.postcard_size = 0.8
    profile.postcard_tilt = False
    profile.postcard_background = "brushed metal"
    save_config(cfg)
    captured = {}

    def fake_compose_postcard(
        monitors,
        images_by_monitor,
        output_path,
        *,
        bar_color="black",
        size=0.5,
        span=False,
        tilt=True,
        background="dark",
        captions=False,
        rng=None,
    ):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["images_by_monitor"] = {name: list(paths) for name, paths in images_by_monitor.items()}
        captured["bar_color"] = bar_color
        captured["size"] = size
        captured["span"] = span
        captured["tilt"] = tilt
        captured["background"] = background
        captured["captions"] = captions
        captured["rng"] = rng
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"postcard")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_postcard", fake_compose_postcard)
    draw_counts = []
    original_draw = service.LibrarySelection.draw

    def observed_draw(selection, signature, bucket, count, *, rng=None, sequential=False, orientations=None):
        draw_counts.append((bucket, count))
        return original_draw(
            selection,
            signature,
            bucket,
            count,
            rng=rng,
            sequential=sequential,
            orientations=orientations,
        )

    monkeypatch.setattr(service.LibrarySelection, "draw", observed_draw)

    result = switch_once("P", dry_run=False, rng=random.Random(7))
    state = load_state()

    assert result.action == "next"
    assert len(result.images) == 14
    assert captured["monitors"] == ["A", "B"]
    assert captured["images_by_monitor"] == {"A": result.images[:7], "B": result.images[7:]}
    assert all(len(paths) == 7 for paths in captured["images_by_monitor"].values())
    assert captured["bar_color"] == "black"
    assert captured["size"] == 0.8
    assert captured["span"] is False
    assert captured["tilt"] is False
    assert captured["background"] == "brushed metal"
    assert isinstance(captured["rng"], random.Random)
    assert "profile:P:postcard" not in state.remaining
    assert draw_counts == [("profile:P:postcard", 14)]


def test_postcard_captions_flag_is_passed_to_composer(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "postcard"
    profile.postcard_captions = True
    save_config(cfg)
    captured = {}

    def fake_compose_postcard(monitors, images_by_monitor, output_path, **kwargs):
        captured.update(kwargs)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"postcard")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_postcard", fake_compose_postcard)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    assert result.action == "next"
    assert captured["captions"] is True


def test_postcard_span_uses_configured_count_across_combined_desktop(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "postcard"
    profile.postcard_count = 7
    profile.postcard_span = True
    save_config(cfg)
    captured = {}

    def fake_compose_postcard(monitors, images_by_monitor, output_path, **kwargs):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["images_by_monitor"] = {name: list(paths) for name, paths in images_by_monitor.items()}
        captured.update(kwargs)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"spanning-postcard")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_postcard", fake_compose_postcard)
    draw_counts = []
    original_draw = service.LibrarySelection.draw

    def observed_draw(selection, signature, bucket, count, *, rng=None, sequential=False, orientations=None):
        draw_counts.append((bucket, count))
        return original_draw(
            selection,
            signature,
            bucket,
            count,
            rng=rng,
            sequential=sequential,
            orientations=orientations,
        )

    monkeypatch.setattr(service.LibrarySelection, "draw", observed_draw)

    result = switch_once("P", dry_run=False, rng=random.Random(9))

    assert result.action == "next"
    assert len(result.images) == 7
    assert captured["monitors"] == ["A", "B"]
    assert captured["images_by_monitor"] == {"A": result.images}
    assert captured["span"] is True
    assert draw_counts == [("profile:P:postcard", 7)]


def test_postcard_dry_run_skips_malformed_images_without_changing_state(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "postcard"
    profile.postcard_tilt = False
    save_config(cfg)
    image_dir = tmp_path / "images"
    (image_dir / "img3.png").unlink()
    broken = image_dir / "broken.jpg"
    broken.write_bytes(b"not a decodable image")
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:postcard": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "next"
    assert result.applied is False
    assert len(result.images) == 8
    assert str(broken.resolve()) not in result.images
    assert result.wallpaper.exists()
    assert load_state().to_dict() == before
    assert not (tmp_path / "cache" / "library-index.sqlite3").exists()


def test_postcard_mode_uses_black_fallback_when_all_images_are_malformed(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "postcard"
    cfg.get_profile("P").effect = "invert"
    save_config(cfg)
    image_dir = tmp_path / "images"
    for image_path in image_dir.glob("*.png"):
        image_path.unlink()
    (image_dir / "broken.jpg").write_bytes(b"not a decodable image")

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "black-fallback"
    assert result.applied is False
    assert result.images == []
    assert result.wallpaper.exists()
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]


def test_polaroid_mode_uses_configured_images_per_monitor_size_and_tilt(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "polaroid"
    cfg.get_profile("P").polaroid_count = 7
    cfg.get_profile("P").polaroid_size = 0.8
    cfg.get_profile("P").polaroid_tilt = False
    cfg.get_profile("P").polaroid_spacing = 0.25
    cfg.get_profile("P").polaroid_overlap = 0.5
    save_config(cfg)
    captured = {}

    def fake_compose_polaroid(
        monitors,
        images_by_monitor,
        output_path,
        *,
        bar_color="black",
        size=0.5,
        span=False,
        tilt=True,
        background="dark",
        captions=False,
        spacing=0.0,
        overlap=1.0,
        rng=None,
    ):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["images_by_monitor"] = {name: list(paths) for name, paths in images_by_monitor.items()}
        captured["bar_color"] = bar_color
        captured["size"] = size
        captured["span"] = span
        captured["tilt"] = tilt
        captured["background"] = background
        captured["captions"] = captions
        captured["spacing"] = spacing
        captured["overlap"] = overlap
        captured["rng"] = rng
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"polaroid")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_polaroid", fake_compose_polaroid)
    draw_counts = []
    original_draw = service.LibrarySelection.draw

    def observed_draw(selection, signature, bucket, count, *, rng=None, sequential=False, orientations=None):
        draw_counts.append((bucket, count))
        return original_draw(
            selection,
            signature,
            bucket,
            count,
            rng=rng,
            sequential=sequential,
            orientations=orientations,
        )

    monkeypatch.setattr(service.LibrarySelection, "draw", observed_draw)

    result = switch_once("P", dry_run=False, rng=random.Random(7))
    state = load_state()

    assert result.action == "next"
    assert len(result.images) == 14
    assert len(set(result.images[:4])) == 4
    assert len(set(result.images)) == 4
    assert captured["monitors"] == ["A", "B"]
    assert captured["images_by_monitor"] == {"A": result.images[:7], "B": result.images[7:]}
    assert all(len(paths) == 7 for paths in captured["images_by_monitor"].values())
    assert captured["bar_color"] == "black"
    assert captured["size"] == 0.8
    assert captured["span"] is False
    assert captured["tilt"] is False
    assert captured["background"] == "dark"
    assert captured["spacing"] == 0.25
    assert captured["overlap"] == 0.5
    assert isinstance(captured["rng"], random.Random)
    assert "profile:P:polaroid" not in state.remaining
    assert draw_counts == [("profile:P:polaroid", 14)]


def test_polaroid_mode_uses_configured_background(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "polaroid"
    profile.polaroid_background = "watercolor paper"
    save_config(cfg)
    captured = {}

    def fake_compose_polaroid(monitors, images_by_monitor, output_path, **kwargs):
        captured.update(kwargs)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"backgrounded-polaroid")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_polaroid", fake_compose_polaroid)

    result = switch_once("P", dry_run=False, rng=random.Random(11))

    assert result.action == "next"
    assert captured["background"] == "watercolor paper"


def test_polaroid_span_uses_configured_count_across_combined_desktop(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "polaroid"
    profile.polaroid_count = 7
    profile.polaroid_span = True
    save_config(cfg)
    captured = {}

    def fake_compose_polaroid(monitors, images_by_monitor, output_path, **kwargs):
        captured["monitors"] = [monitor.name for monitor in monitors]
        captured["images_by_monitor"] = {name: list(paths) for name, paths in images_by_monitor.items()}
        captured.update(kwargs)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"spanning-polaroid")
        return Path(output_path)

    monkeypatch.setattr(service, "compose_polaroid", fake_compose_polaroid)
    draw_counts = []
    original_draw = service.LibrarySelection.draw

    def observed_draw(selection, signature, bucket, count, *, rng=None, sequential=False, orientations=None):
        draw_counts.append((bucket, count))
        return original_draw(
            selection,
            signature,
            bucket,
            count,
            rng=rng,
            sequential=sequential,
            orientations=orientations,
        )

    monkeypatch.setattr(service.LibrarySelection, "draw", observed_draw)

    result = switch_once("P", dry_run=False, rng=random.Random(9))

    assert result.action == "next"
    assert len(result.images) == 7
    assert captured["monitors"] == ["A", "B"]
    assert captured["images_by_monitor"] == {"A": result.images}
    assert captured["span"] is True
    assert draw_counts == [("profile:P:polaroid", 7)]


def test_polaroid_dry_run_skips_malformed_images_without_changing_sources_or_state(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "polaroid"
    save_config(cfg)
    image_dir = tmp_path / "images"
    (image_dir / "img3.png").unlink()
    broken = image_dir / "broken.jpg"
    broken.write_bytes(b"not a decodable image")
    source_bytes = {path: path.read_bytes() for path in image_dir.iterdir()}
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:polaroid": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "next"
    assert result.applied is False
    assert len(result.images) == 8
    assert str(broken.resolve()) not in result.images
    assert result.wallpaper.exists()
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not (tmp_path / "cache" / "library-index.sqlite3").exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_polaroid_truncated_jpeg_falls_back_without_changing_source_or_state(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "polaroid"
    save_config(cfg)
    image_dir = tmp_path / "images"
    for image_path in image_dir.glob("*.png"):
        image_path.unlink()
    truncated = image_dir / "truncated.jpg"
    Image.new("RGB", (120, 80), (20, 80, 160)).save(truncated, format="JPEG", quality=90)
    truncated.write_bytes(truncated.read_bytes()[:-1])
    source_bytes = truncated.read_bytes()
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:polaroid": [str(truncated)]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()

    assert service.is_usable_image(truncated) is True
    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "black-fallback"
    assert result.applied is False
    assert result.images == []
    assert truncated.read_bytes() == source_bytes
    assert load_state().to_dict() == before_state
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]


def test_polaroid_live_redraws_when_a_selected_source_disappears(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "polaroid"
    save_config(cfg)
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}
    compose_polaroid = service.compose_polaroid
    attempts = []
    removed = []

    def remove_one_selected_source(
        monitors,
        images_by_monitor,
        output_path,
        *,
        bar_color="black",
        size=0.5,
        span=False,
        tilt=True,
        background="dark",
        captions=False,
        spacing=0.0,
        overlap=1.0,
        rng=None,
    ):
        attempts.append({name: list(paths) for name, paths in images_by_monitor.items()})
        if not removed:
            victim = Path(images_by_monitor["A"][0])
            victim.unlink()
            removed.append(victim)
        return compose_polaroid(
            monitors,
            images_by_monitor,
            output_path,
            bar_color=bar_color,
            size=size,
            span=span,
            tilt=tilt,
            background=background,
            captions=captions,
            spacing=spacing,
            overlap=overlap,
            rng=rng,
        )

    monkeypatch.setattr(service, "compose_polaroid", remove_one_selected_source)

    first = switch_once("P", dry_run=False, rng=random.Random(7))
    second = switch_once("P", dry_run=False, rng=random.Random(8))

    victim = removed[0]
    assert first.action == second.action == "next"
    assert len(first.images) == len(second.images) == 8
    assert str(victim) not in first.images
    assert str(victim) not in second.images
    assert len(attempts) == 3
    assert load_state().last_images == second.images
    for path, payload in source_bytes.items():
        if path != victim:
            assert path.read_bytes() == payload


def test_polaroid_mode_uses_black_fallback_when_all_images_are_malformed(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "polaroid"
    cfg.get_profile("P").effect = "invert"
    save_config(cfg)
    image_dir = tmp_path / "images"
    for image_path in image_dir.glob("*.png"):
        image_path.unlink()
    (image_dir / "broken.jpg").write_bytes(b"not a decodable image")

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "black-fallback"
    assert result.applied is False
    assert result.images == []
    assert result.wallpaper.exists()
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]


def test_grayscale_effect_is_applied_before_wallpaper(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").effect = "grayscale"
    save_config(cfg)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.getchannel("R").tobytes() == wallpaper.getchannel("G").tobytes()
        assert wallpaper.getchannel("G").tobytes() == wallpaper.getchannel("B").tobytes()


def test_random_effect_dry_run_uses_rotation_rng_and_preserves_sources_and_state(
    monkeypatch, tmp_path: Path
):
    choices = []

    class InvertRandom(random.Random):
        def choice(self, seq):
            choices.append(tuple(seq[index] for index in range(len(seq))))
            return "invert"

    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "same"
    cfg.get_profile("P").effect = "random"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    result = switch_once("P", dry_run=True, rng=InvertRandom(7))

    assert choices == [RANDOM_EFFECT_CHOICES]
    assert result.applied is False
    assert len(result.images) == 1
    with Image.open(result.images[0]) as selected:
        source_pixel = selected.convert("RGB").getpixel((0, 0))
        assert isinstance(source_pixel, tuple)
        expected_pixel = tuple(255 - int(channel) for channel in source_pixel[:3])
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.getpixel((50, 40)) == expected_pixel
        assert wallpaper.getpixel((0, 0)) == (255, 255, 255)
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()


def test_sepia_effect_is_applied_before_wallpaper(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").effect = "sepia"
    save_config(cfg)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    with Image.open(result.wallpaper) as wallpaper:
        for y in range(wallpaper.height):
            for x in range(wallpaper.width):
                pixel = wallpaper.getpixel((x, y))
                if isinstance(pixel, tuple) and pixel != (0, 0, 0):
                    red, green, blue = pixel[:3]
                    assert red > green > blue
                    return
    raise AssertionError("sepia wallpaper has no colored pixels")


def test_invert_effect_dry_run_preserves_sources_state_and_black_screen(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "same"
    cfg.get_profile("P").effect = "invert"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.applied is False
    assert len(result.images) == 1
    with Image.open(result.images[0]) as selected:
        source_pixel = selected.convert("RGB").getpixel((0, 0))
        assert isinstance(source_pixel, tuple)
        expected_pixel = tuple(255 - int(channel) for channel in source_pixel[:3])
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.getpixel((50, 40)) == expected_pixel
        assert wallpaper.getpixel((0, 0)) == (255, 255, 255)
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_desaturate_effect_dry_run_preserves_sources_state_and_black_screen(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "same"
    cfg.get_profile("P").effect = "desaturate"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.applied is False
    assert len(result.images) == 1
    with Image.open(result.images[0]) as selected:
        rgb_source = selected.convert("RGB")
        expected = Image.blend(rgb_source, ImageOps.grayscale(rgb_source).convert("RGB"), 0.5)
        expected_pixel = expected.getpixel((0, 0))
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.getpixel((50, 40)) == expected_pixel
        assert wallpaper.getpixel((0, 0)) == (0, 0, 0)
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_saturate_effect_dry_run_preserves_sources_state_and_black_screen(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mode = "same"
    cfg.get_profile("P").effect = "saturate"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.applied is False
    assert len(result.images) == 1
    with Image.open(result.images[0]) as selected:
        expected = ImageEnhance.Color(selected.convert("RGB")).enhance(1.5)
        expected_pixel = expected.getpixel((0, 0))
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.getpixel((50, 40)) == expected_pixel
        assert wallpaper.getpixel((0, 0)) == (0, 0, 0)
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_contrast_effect_dry_run_preserves_sources_state_and_black_screen(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.effect = "none"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    plain_result = switch_once("P", dry_run=True, rng=random.Random(7))
    with Image.open(plain_result.wallpaper) as plain:
        expected = ImageEnhance.Contrast(plain.convert("RGB")).enhance(CONTRAST_FACTOR)
        expected_bytes = expected.tobytes()

    cfg = service.load_config()
    cfg.get_profile("P").effect = "contrast"
    save_config(cfg)
    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.applied is False
    assert result.images == plain_result.images
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.tobytes() == expected_bytes
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_brighten_effect_dry_run_preserves_sources_state_and_black_screen(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.effect = "none"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    plain_result = switch_once("P", dry_run=True, rng=random.Random(7))
    with Image.open(plain_result.wallpaper) as plain:
        expected = ImageEnhance.Brightness(plain.convert("RGB")).enhance(BRIGHTNESS_FACTOR)
        expected_bytes = expected.tobytes()

    cfg = service.load_config()
    cfg.get_profile("P").effect = "brighten"
    save_config(cfg)
    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.applied is False
    assert result.images == plain_result.images
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.tobytes() == expected_bytes
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_darken_effect_dry_run_preserves_sources_state_and_black_screen(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.effect = "none"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    plain_result = switch_once("P", dry_run=True, rng=random.Random(7))
    with Image.open(plain_result.wallpaper) as plain:
        expected = ImageEnhance.Brightness(plain.convert("RGB")).enhance(DARKEN_FACTOR)
        expected_bytes = expected.tobytes()

    cfg = service.load_config()
    cfg.get_profile("P").effect = "darken"
    save_config(cfg)
    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.applied is False
    assert result.images == plain_result.images
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.tobytes() == expected_bytes
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_automatic_bar_color_is_applied_to_each_monitor(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").bar_color = "auto"
    save_config(cfg)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    with Image.open(result.images[0]) as source:
        expected = source.convert("RGB").getpixel((0, 0))
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.getpixel((0, 0)) == expected


def test_blurred_edges_dry_run_preserves_sources_state_and_black_screen(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mode = "same"
    profile.bar_color = "blurred"
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:same": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before_state = load_state().to_dict()
    image_dir = tmp_path / "images"
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.applied is False
    assert len(result.images) == 1
    with Image.open(result.wallpaper) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (220, 80)
        assert wallpaper.getpixel((0, 0)) != (0, 0, 0)
    assert {path: path.read_bytes() for path in source_bytes} == source_bytes
    assert load_state().to_dict() == before_state
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()

    black_result = black_screen("P", dry_run=True)
    with Image.open(black_result.wallpaper) as wallpaper:
        assert wallpaper.getcolors(maxcolors=wallpaper.width * wallpaper.height) == [
            (wallpaper.width * wallpaper.height, (0, 0, 0))
        ]
    assert load_state().to_dict() == before_state


def test_live_black_screen_stays_paused_until_live_next(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    black_screen("P", dry_run=False)
    state = load_state()
    assert state.black_screen is True
    assert state.paused is True

    switch_once("P", dry_run=False, rng=random.Random(2))
    state = load_state()
    assert state.black_screen is False
    assert state.paused is False
    assert state.last_images


def test_missing_shared_folder_uses_nonsticky_black_fallback(monkeypatch, tmp_path: Path):
    calls = []

    class _FakeDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            calls.append(("apply",))

        def apply_black(self, image_path, desktop: str = "auto"):
            calls.append(("apply_black", Path(image_path).name, desktop, self.dry_run))

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    monkeypatch.setattr("mint_background_switcher.service.DesktopSetter", _FakeDesktopSetter)
    save_config(
        Config(
            active_profile="P",
            profiles={"P": Profile(name="P", shared_folders=[str(tmp_path / "missing")], desktop="unknown")},
        )
    )
    save_state(RuntimeState(paused=True, black_screen=True, active_profile="P"))

    result = switch_once("P", dry_run=False, rng=random.Random(2))
    state = load_state()

    assert result.action == "black-fallback"
    assert result.images == []
    assert result.wallpaper.name == "P-active-1.png"
    assert result.wallpaper.exists()
    assert calls == [("apply_black", "P-active-1.png", "unknown", False)]
    assert state.black_screen is False
    assert state.paused is False
    assert state.last_images == []


def test_missing_per_monitor_folder_falls_back_without_consuming_queues(monkeypatch, tmp_path: Path):
    calls = []

    class _FakeDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            calls.append(("apply",))

        def apply_black(self, image_path, desktop: str = "auto"):
            calls.append(("apply_black", Path(image_path).name, desktop, self.dry_run))

    image_dir = tmp_path / "images"
    _write_images(image_dir, count=1)
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0,B:120x80+100+0")
    monkeypatch.setattr("mint_background_switcher.service.DesktopSetter", _FakeDesktopSetter)
    save_config(
        Config(
            active_profile="P",
            profiles={
                "P": Profile(
                    name="P",
                    mode="per-monitor",
                    monitor_folders={"A": [str(image_dir)], "B": [str(tmp_path / "missing-drive")]},
                    desktop="unknown",
                )
            },
        )
    )

    result = switch_once("P", dry_run=False, rng=random.Random(2))
    state = load_state()

    assert result.action == "black-fallback"
    assert result.images == []
    assert calls == [("apply_black", "P-active-1.png", "unknown", False)]
    assert state.remaining == {}


def test_dry_run_black_fallback_does_not_persist_state(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.shared_folders = [str(tmp_path / "missing")]
    save_config(cfg)
    original = RuntimeState(
        paused=True,
        black_screen=True,
        active_profile="P",
        remaining={"profile:P:shared": ["/tmp/sentinel.png"]},
        last_wallpaper="old.png",
        last_images=["old-image.png"],
    )
    save_state(original)
    before = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(2))

    assert result.action == "black-fallback"
    assert result.applied is False
    assert result.wallpaper.name == "P-dry-run.png"
    assert result.wallpaper.exists()
    assert load_state().to_dict() == before


def test_min_image_size_excludes_small_pictures_in_dry_run(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    allowed = {str((image_dir / "img2.png").resolve()), str((image_dir / "img3.png").resolve())}
    cfg = service.load_config()
    cfg.get_profile("P").min_image_size = 50
    save_config(cfg)
    original = load_state().to_dict()
    source_bytes = {path: path.read_bytes() for path in image_dir.glob("*.png")}

    result = switch_once("P", dry_run=True, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is False
    assert len(result.images) == 2
    assert set(result.images) <= allowed
    assert {path: path.read_bytes() for path in image_dir.glob("*.png")} == source_bytes
    assert load_state().to_dict() == original
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()


def test_min_image_size_excludes_small_pictures_from_live_indexed_rotation(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    allowed = {str((image_dir / "img2.png").resolve()), str((image_dir / "img3.png").resolve())}
    cfg = service.load_config()
    cfg.get_profile("P").min_image_size = 50
    save_config(cfg)

    result = switch_once("P", dry_run=False, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is True
    assert set(result.images) <= allowed
    assert load_state().last_images == result.images
    assert (tmp_path / "cache" / "library-index.sqlite3").is_file()


def test_ignore_hidden_excludes_hidden_sources_in_dry_run(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    hidden_dir = image_dir / ".hidden"
    hidden_dir.mkdir()
    (image_dir / ".hidden-file.png").write_bytes(b"hidden")
    (hidden_dir / "nested.png").write_bytes(b"hidden")
    allowed = {
        str((image_dir / f"img{idx}.png").resolve())
        for idx in range(4)
    }
    cfg = service.load_config()
    cfg.get_profile("P").ignore_hidden = True
    save_config(cfg)
    original = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is False
    assert set(result.images) <= allowed
    assert load_state().to_dict() == original
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()


def test_ignore_hidden_excludes_hidden_sources_from_live_indexed_rotation(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    hidden_dir = image_dir / ".hidden"
    hidden_dir.mkdir()
    (image_dir / ".hidden-file.png").write_bytes(b"hidden")
    (hidden_dir / "nested.png").write_bytes(b"hidden")
    allowed = {
        str((image_dir / f"img{idx}.png").resolve())
        for idx in range(4)
    }
    cfg = service.load_config()
    cfg.get_profile("P").ignore_hidden = True
    save_config(cfg)

    result = switch_once("P", dry_run=False, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is True
    assert set(result.images) <= allowed
    assert (tmp_path / "cache" / "library-index.sqlite3").is_file()


def test_ignore_hidden_default_off_still_rotates_hidden_sources(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    (image_dir / ".hidden-file.png").write_bytes(b"hidden")

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "next"
    assert set(result.images) <= {
        str(path.resolve()) for path in image_dir.iterdir() if path.is_file()
    }


def test_ignore_patterns_excludes_matched_sources_in_dry_run(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    Image.new("RGB", (90, 50), (1, 1, 1)).save(image_dir / "thumb-1.png")
    Image.new("RGB", (90, 50), (2, 2, 2)).save(image_dir / "Banner-2.png")
    allowed = {
        str((image_dir / f"img{idx}.png").resolve())
        for idx in range(4)
    }
    cfg = service.load_config()
    cfg.get_profile("P").ignore_patterns = ["thumb*", "banner*.png"]
    save_config(cfg)
    original = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is False
    assert set(result.images) <= allowed
    assert load_state().to_dict() == original
    assert not service.LibraryIndex(tmp_path / "cache").database_path.exists()


def test_ignore_patterns_excludes_matched_sources_from_live_indexed_rotation(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    Image.new("RGB", (90, 50), (1, 1, 1)).save(image_dir / "thumb-1.png")
    Image.new("RGB", (90, 50), (2, 2, 2)).save(image_dir / "Banner-2.png")
    allowed = {
        str((image_dir / f"img{idx}.png").resolve())
        for idx in range(4)
    }
    cfg = service.load_config()
    cfg.get_profile("P").ignore_patterns = ["thumb*", "banner*.png"]
    save_config(cfg)

    result = switch_once("P", dry_run=False, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is True
    assert set(result.images) <= allowed
    assert (tmp_path / "cache" / "library-index.sqlite3").is_file()


def test_ignore_patterns_default_off_still_rotates_matched_sources(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    # Sorted first, so a sequential draw proves the matched file stays in the pool.
    matched = image_dir / "aaa-thumb-1.png"
    Image.new("RGB", (90, 50), (1, 1, 1)).save(matched)
    cfg = service.load_config()
    cfg.get_profile("P").sequential = True
    save_config(cfg)

    result = switch_once("P", dry_run=True, rng=random.Random(7))

    assert result.action == "next"
    assert str(matched.resolve()) in result.images


def test_min_image_size_exhausting_pool_falls_back_to_black(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").min_image_size = 100
    save_config(cfg)
    original = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(2))

    assert result.action == "black-fallback"
    assert result.applied is False
    assert result.wallpaper.exists()
    assert load_state().to_dict() == original


def test_orientation_requirements_gating():
    landscape = Monitor(name="A", width=200, height=100, x=0, y=0)
    landscape_b = Monitor(name="B", width=120, height=80, x=200, y=0)
    portrait = Monitor(name="C", width=100, height=200, x=0, y=200)
    square = Monitor(name="D", width=100, height=100, x=100, y=200)
    off = Profile(name="P")
    on = Profile(name="P", match_orientation=True)

    # Disabled profiles never get orientation requirements.
    assert service._orientation_requirements(off, [landscape, portrait], "shared") is None

    # Multi-picture layouts stay unfiltered even when enabled.
    for mode in ("montage", "collage", "postcard", "polaroid"):
        assert service._orientation_requirements(on, [landscape, portrait], mode) is None

    # One-picture-per-slot layouts get one requirement per monitor.
    assert service._orientation_requirements(on, [landscape, portrait], "shared") == ("landscape", "portrait")
    assert service._orientation_requirements(on, [landscape, portrait], "per-monitor") == ("landscape", "portrait")

    # A single shared picture only carries a requirement when every monitor
    # shares one non-square orientation.
    assert service._orientation_requirements(on, [landscape, landscape_b], "span") == ("landscape",)
    assert service._orientation_requirements(on, [portrait, portrait], "same") == ("portrait",)
    assert service._orientation_requirements(on, [landscape, portrait], "span") is None
    assert service._orientation_requirements(on, [landscape, square], "same") is None
    assert service._orientation_requirements(on, [square, square], "span") is None


def _setup_orientation_profile(
    monkeypatch, tmp_path: Path, image_dir: Path, monitors: str = "A:200x100+0+0,B:100x200+200+0"
) -> None:
    class _FakeDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            return ["fake"]

        def apply_black(self, *_args, **_kwargs):
            return ["fake-black"]

        def supports_solid_black(self, *_args, **_kwargs):
            return False

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_TEST_MONITORS", monitors)
    monkeypatch.setattr("mint_background_switcher.service.DesktopSetter", _FakeDesktopSetter)
    save_config(
        Config(
            active_profile="P",
            profiles={
                "P": Profile(
                    name="P",
                    shared_folders=[str(image_dir)],
                    desktop="unknown",
                    match_orientation=True,
                )
            },
        )
    )


def test_shared_mode_prefers_matching_monitor_orientations(monkeypatch, tmp_path: Path):
    image_dir = tmp_path / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    landscape = image_dir / "landscape.png"
    Image.new("RGB", (200, 100), (10, 20, 30)).save(landscape)
    portrait = image_dir / "portrait.png"
    Image.new("RGB", (100, 200), (30, 20, 10)).save(portrait)
    _setup_orientation_profile(monkeypatch, tmp_path, image_dir)

    preview = switch_once("P", dry_run=True, rng=random.Random(3))
    live = switch_once("P", dry_run=False, rng=random.Random(3))

    expected = [str(landscape.resolve()), str(portrait.resolve())]
    assert preview.action == live.action == "next"
    assert preview.images == expected
    assert live.images == expected
    assert preview.applied is False
    assert live.applied is True


def test_shared_mode_falls_back_when_pool_has_no_matching_orientation(monkeypatch, tmp_path: Path):
    image_dir = tmp_path / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    # Only portrait pictures for one landscape monitor: rotation must not block.
    first = image_dir / "portrait1.png"
    Image.new("RGB", (100, 200), (10, 20, 30)).save(first)
    second = image_dir / "portrait2.png"
    Image.new("RGB", (120, 240), (30, 20, 10)).save(second)
    _setup_orientation_profile(monkeypatch, tmp_path, image_dir)

    result = switch_once("P", dry_run=True, rng=random.Random(5))

    assert result.action == "next"
    assert sorted(result.images) == sorted([str(first.resolve()), str(second.resolve())])


def test_shared_mode_reuses_pictures_when_pool_is_smaller_than_monitor_count(monkeypatch, tmp_path: Path):
    image_dir = tmp_path / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    only = image_dir / "landscape.png"
    Image.new("RGB", (200, 100), (10, 20, 30)).save(only)
    # Two landscape monitors, one picture: both previews must wrap around and
    # reuse the picture instead of leaving a monitor without a wallpaper.
    _setup_orientation_profile(monkeypatch, tmp_path, image_dir, monitors="A:200x100+0+0,B:120x80+200+0")

    original = load_state().to_dict()
    preview = switch_once("P", dry_run=True, rng=random.Random(7))
    # The dry-run must not touch durable state.
    assert load_state().to_dict() == original
    live = switch_once("P", dry_run=False, rng=random.Random(7))

    expected = [str(only.resolve()), str(only.resolve())]
    assert preview.action == live.action == "next"
    assert preview.images == expected
    assert live.images == expected
    assert preview.applied is False
    assert live.applied is True


class _StopLoop(Exception):
    pass


def _run_loop_cycles(monkeypatch, tmp_path: Path, *, stop_after_sleeps: int, **run_kwargs) -> list:
    """Run run_loop until it has slept ``stop_after_sleeps`` times; return switch calls."""
    calls: list = []

    class FakeResult:
        wallpaper = str(tmp_path / "generated.png")
        monitors = ["monitor-a"]

    monkeypatch.setattr(
        service, "switch_once", lambda *args, **kwargs: calls.append((args, kwargs)) or FakeResult()
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= stop_after_sleeps:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", **run_kwargs)
    except _StopLoop:
        pass
    return calls


def test_run_loop_rotates_on_first_cycle_by_default(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    calls = _run_loop_cycles(monkeypatch, tmp_path, stop_after_sleeps=2)

    # Two full cycles before the sentinel: both switch.
    assert len(calls) == 2


def _run_loop_first_sleeps(monkeypatch, tmp_path: Path, *, stop_after_sleeps: int, **run_kwargs) -> tuple[list, list]:
    """Run run_loop until it has slept ``stop_after_sleeps`` times; return (switch calls, sleeps)."""
    calls: list = []

    class FakeResult:
        wallpaper = str(tmp_path / "generated.png")
        monitors = ["monitor-a"]

    monkeypatch.setattr(
        service, "switch_once", lambda *args, **kwargs: calls.append((args, kwargs)) or FakeResult()
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= stop_after_sleeps:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", **run_kwargs)
    except _StopLoop:
        pass
    return calls, sleeps


def _setup_startup_delay_profile(monkeypatch, tmp_path: Path, delay_minutes: float) -> None:
    _setup_profile(monkeypatch, tmp_path)
    save_config(
        Config(
            active_profile="P",
            profiles={
                "P": Profile(
                    name="P",
                    shared_folders=[str(tmp_path / "images")],
                    desktop="unknown",
                    startup_delay_minutes=delay_minutes,
                )
            },
        )
    )


def test_run_loop_startup_delay_defers_first_change_by_configured_minutes(monkeypatch, tmp_path: Path):
    _setup_startup_delay_profile(monkeypatch, tmp_path, 2.0)

    calls, sleeps = _run_loop_first_sleeps(monkeypatch, tmp_path, stop_after_sleeps=2)

    # The first sleep is the 2-minute startup delay (no immediate switch);
    # the second sleep is the 10-minute rotation interval after it.
    assert len(calls) == 1
    assert sleeps[0] == pytest.approx(120.0)
    assert sleeps[1] == pytest.approx(600.0)


def test_run_loop_default_startup_delay_keeps_immediate_first_change(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    calls, sleeps = _run_loop_first_sleeps(monkeypatch, tmp_path, stop_after_sleeps=2)

    # No startup delay: the first switch happens before any sleep, so the
    # first recorded sleep is already the rotation interval (and the second
    # cycle has switched again by the time it records its sleep).
    assert len(calls) == 2
    assert sleeps[0] == pytest.approx(600.0)


def test_run_loop_startup_delay_composes_with_defer_first(monkeypatch, tmp_path: Path):
    _setup_startup_delay_profile(monkeypatch, tmp_path, 30.0)

    calls, sleeps = _run_loop_first_sleeps(
        monkeypatch,
        tmp_path,
        stop_after_sleeps=1,
        defer_first=True,
        first_delay_min_seconds=90.0,
    )

    # The 30-minute delay beats both the one-interval safe-start floor
    # (10 minutes) and the 90-second readiness guard.
    assert len(calls) == 0
    assert sleeps[0] == pytest.approx(1800.0)


def test_run_loop_defer_first_interval_floor_wins_over_shorter_startup_delay(monkeypatch, tmp_path: Path):
    _setup_startup_delay_profile(monkeypatch, tmp_path, 2.0)

    calls, sleeps = _run_loop_first_sleeps(monkeypatch, tmp_path, stop_after_sleeps=1, defer_first=True)

    # Safe-start still floors the first change at one full rotation interval.
    assert len(calls) == 0
    assert sleeps[0] == pytest.approx(600.0)


def test_run_loop_startup_delay_prints_delay_note(monkeypatch, tmp_path: Path, capsys):
    _setup_startup_delay_profile(monkeypatch, tmp_path, 1.5)

    _run_loop_first_sleeps(monkeypatch, tmp_path, stop_after_sleeps=1)

    assert "Startup delay is 1.5 minute(s); first scheduled change in 90 second(s)" in capsys.readouterr().out


def test_run_loop_prints_overlay_note(monkeypatch, tmp_path: Path, capsys):
    # The background loop surfaces the overlay outcome exactly like the
    # lockscreen note (documented contract: Save & Apply Now, loop, CLI).
    _setup_profile(monkeypatch, tmp_path)
    note = "Overlay: picture info drawn on 1 panel."
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: SimpleNamespace(
            wallpaper=str(tmp_path / "generated.png"),
            monitors=["monitor-a"],
            lockscreen_note="",
            overlay_note=note,
        ),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 1:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass
    assert note in capsys.readouterr().out


def test_run_loop_skip_first_keeps_current_background_until_next_interval(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    calls = _run_loop_cycles(monkeypatch, tmp_path, stop_after_sleeps=2, skip_first=True)

    # The first eligible cycle is skipped; the second one rotates normally.
    assert len(calls) == 1


def test_run_loop_skip_first_is_not_consumed_while_black(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    save_state(RuntimeState(black_screen=True))

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            state = load_state()
            state.black_screen = False
            save_state(state)
        if len(sleeps) >= 3:
            raise _StopLoop

    calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: calls.append((args, kwargs))
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []
    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", skip_first=True)
    except _StopLoop:
        pass

    # Cycle 1 is black (skip not consumed), cycle 2 skips, cycle 3 rotates.
    assert len(calls) == 1
    assert len(sleeps) == 3


def test_run_loop_skip_first_is_not_consumed_while_paused(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    save_state(RuntimeState(paused=True))

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            state = load_state()
            state.paused = False
            save_state(state)
        if len(sleeps) >= 3:
            raise _StopLoop

    calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: calls.append((args, kwargs))
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []
    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", skip_first=True)
    except _StopLoop:
        pass

    # Cycle 1 is paused (skip not consumed), cycle 2 skips, cycle 3 rotates.
    assert len(calls) == 1
    assert len(sleeps) == 3


def test_night_schedule_action_matrix():
    night_on = Profile(name="P", night_black_screen=True, night_start="22:00", night_end="06:00")
    night_off = Profile(name="P", night_black_screen=False)
    inside = datetime(2026, 10, 30, 23, 0)
    outside = datetime(2026, 10, 31, 12, 0)
    awake = RuntimeState()
    black_night = RuntimeState(black_screen=True, black_reason="night")
    black_manual = RuntimeState(black_screen=True, black_reason="manual")

    # Schedule disabled: never active.
    assert night_schedule_action(night_off, awake, inside) == "off"
    assert night_schedule_action(night_off, black_night, outside) == "off"
    # Window active: enter when awake, hold when already black (any reason).
    assert night_schedule_action(night_on, awake, inside) == "enter"
    assert night_schedule_action(night_on, black_night, inside) == "black"
    assert night_schedule_action(night_on, black_manual, inside) == "black"
    # Window ended: resume only a schedule-caused black screen.
    assert night_schedule_action(night_on, black_night, outside) == "exit"
    assert night_schedule_action(night_on, black_manual, outside) == "black"
    assert night_schedule_action(night_on, awake, outside) == "off"


def test_black_screen_records_night_reason_and_rotation_clears_it(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    black_screen("P", reason="night")
    state = load_state()
    assert state.black_screen is True
    assert state.black_reason == "night"
    assert state.paused is True

    switch_once("P", rng=random.Random(7))
    state = load_state()
    assert state.black_screen is False
    assert state.black_reason == ""

    black_screen("P")
    state = load_state()
    assert state.black_screen is True
    assert state.black_reason == "manual"


def test_run_loop_enters_night_black_and_resumes_when_window_ends(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    config = load_config()
    config.get_profile("P").night_black_screen = True
    config.get_profile("P").night_start = "22:00"
    config.get_profile("P").night_end = "06:00"
    save_config(config)

    ticks = iter([True, True, False])
    monkeypatch.setattr(service, "in_night_window", lambda start, end, now: next(ticks))
    black_calls: list = []

    def fake_black_screen(profile_name=None, *, dry_run=False, cancelled=None, reason="manual"):
        black_calls.append((profile_name, reason))
        with service.state_transaction() as state:
            state.black_screen = True
            state.black_reason = "night" if reason == "night" else "manual"
            state.paused = True
        return SimpleNamespace(wallpaper=str(tmp_path / "black.png"), monitors=["monitor-a"])

    monkeypatch.setattr(service, "black_screen", fake_black_screen)
    switch_calls: list = []

    def fake_switch_once(profile_name=None, *, dry_run=False, clear_black=True, **_kwargs):
        switch_calls.append(profile_name)
        with service.state_transaction() as state:
            state.black_screen = False
            state.black_reason = ""
            state.paused = False
        return SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"])

    monkeypatch.setattr(service, "switch_once", fake_switch_once)
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # Tick 1 enters the night black screen; tick 2 holds it while black;
    # tick 3 resumes rotation when the window ends.
    assert black_calls == [("P", "night")]
    assert switch_calls == ["P"]
    # While black the loop polls on the short interval; the resume tick sleeps
    # for the full profile interval.
    assert sleeps == [60.0, 60.0, max(config.get_profile("P").interval_minutes * 60.0, 5.0)]
    assert load_state().black_screen is False


def test_run_loop_does_not_auto_resume_manual_black_screen(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    config = load_config()
    config.get_profile("P").night_black_screen = True
    save_config(config)
    save_state(RuntimeState(black_screen=True, black_reason="manual"))

    monkeypatch.setattr(service, "in_night_window", lambda start, end, now: False)
    switch_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: switch_calls.append(args)
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # A manual black screen outlives the night window until the user resumes it.
    assert switch_calls == []
    assert load_state().black_screen is True
    assert load_state().black_reason == "manual"


def test_run_loop_suppressed_conditions_pause_rotation(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    monkeypatch.setattr(service, "active_run_conditions", lambda profile: ["mpv is running"])
    switch_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: switch_calls.append((args, kwargs))
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # Every tick is suppressed: nothing switches, and retries use the short cadence.
    assert switch_calls == []
    assert len(sleeps) == 3
    assert all(5.0 <= seconds <= 60.0 for seconds in sleeps)


def test_run_loop_suppression_clearing_resumes_rotation(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    suppressed = {"active": True}
    monkeypatch.setattr(service, "active_run_conditions", lambda profile: ["mpv is running"] if suppressed["active"] else [])
    switch_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: switch_calls.append((args, kwargs))
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            suppressed["active"] = False
        if len(sleeps) >= 2:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # Tick 1 is suppressed; once the condition clears, the next tick rotates.
    assert len(switch_calls) == 1
    assert len(sleeps) == 2


def test_run_loop_probe_exception_fails_open(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    def boom(profile):
        raise RuntimeError("probe exploded")

    monkeypatch.setattr(service, "active_run_conditions", boom)
    switch_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: switch_calls.append((args, kwargs))
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 1:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # A failing probe means "no condition holds": the loop kept running and
    # the first tick rotated as if no condition were configured.
    assert len(switch_calls) == 1
    assert len(sleeps) == 1


def test_run_loop_suppression_does_not_consume_skip_first(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    suppressed = {"active": True}
    monkeypatch.setattr(service, "active_run_conditions", lambda profile: ["mpv is running"] if suppressed["active"] else [])
    switch_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: switch_calls.append((args, kwargs))
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            suppressed["active"] = False
        if len(sleeps) >= 3:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", skip_first=True)
    except _StopLoop:
        pass

    # Tick 1 is suppressed (skip not consumed), tick 2 consumes the skip, tick 3 rotates.
    assert len(switch_calls) == 1
    assert len(sleeps) == 3


def test_run_loop_dry_run_ignores_run_conditions(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    monkeypatch.setattr(service, "active_run_conditions", lambda profile: ["mpv is running"])
    switch_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: switch_calls.append((args, kwargs))
        or SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"]),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 1:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", dry_run=True)
    except _StopLoop:
        pass

    # Dry-run previews keep their historic behavior and ignore run conditions.
    assert len(switch_calls) == 1
    assert switch_calls[0][1]["dry_run"] is True


def test_run_loop_night_exit_suppressed_defers_resume(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    config = load_config()
    config.get_profile("P").night_black_screen = True
    save_config(config)
    save_state(RuntimeState(black_screen=True, black_reason="night"))
    monkeypatch.setattr(service, "in_night_window", lambda start, end, now: False)
    suppressed = {"active": True}
    monkeypatch.setattr(service, "active_run_conditions", lambda profile: ["mpv is running"] if suppressed["active"] else [])
    switch_calls: list = []

    def fake_switch(*args, **kwargs):
        switch_calls.append((args, kwargs))
        state = load_state()
        state.black_screen = False
        state.black_reason = ""
        state.paused = False
        save_state(state)
        return SimpleNamespace(wallpaper=str(tmp_path / "generated.png"), monitors=["monitor-a"])

    monkeypatch.setattr(service, "switch_once", fake_switch)
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 1:
            suppressed["active"] = False
        if len(sleeps) >= 2:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # The night window ended but conditions held, so the resume is deferred
    # until the conditions clear; then rotation resumes with the black lifted.
    assert len(switch_calls) == 1
    assert len(sleeps) == 2
    assert load_state().black_screen is False


def _mirror_recording_setter(mirror_calls, status="mirrored", note="GNOME lock screen updated to match the wallpaper."):
    class _MirrorSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            return ["fake"]

        def apply_black(self, *_args, **_kwargs):
            return ["fake-black"]

        def supports_solid_black(self, *_args, **_kwargs):
            return False

        def mirror_lockscreen(self, image_path, desktop: str = "auto"):
            mirror_calls.append((Path(image_path).name, desktop, self.dry_run))
            return LockscreenMirrorResult(status, note)

    return _MirrorSetter


def test_rotation_reports_lockscreen_mirror_note_when_enabled(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.desktop = "gnome"
    profile.mirror_lockscreen = True
    save_config(cfg)
    mirror_calls: list = []
    monkeypatch.setattr(service, "DesktopSetter", _mirror_recording_setter(mirror_calls))

    result = switch_once("P", dry_run=False, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is True
    assert result.lockscreen_note == "GNOME lock screen updated to match the wallpaper."
    assert mirror_calls == [(result.wallpaper.name, "gnome", False)]


def test_rotation_skips_lockscreen_mirror_when_disabled(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)

    class _NoMirrorSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, *_args, **_kwargs):
            return ["fake"]

        def apply_black(self, *_args, **_kwargs):
            return ["fake-black"]

        def supports_solid_black(self, *_args, **_kwargs):
            return False

        def mirror_lockscreen(self, *_args, **_kwargs):
            raise AssertionError("mirror must not be called when the profile toggle is off")

    monkeypatch.setattr(service, "DesktopSetter", _NoMirrorSetter)

    result = switch_once("P", dry_run=False, rng=random.Random(2))

    assert result.action == "next"
    assert result.lockscreen_note == ""


def test_dry_run_rotation_reports_lockscreen_mirror_without_side_effects(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.desktop = "cinnamon"
    profile.mirror_lockscreen = True
    save_config(cfg)
    mirror_calls: list = []
    monkeypatch.setattr(
        service,
        "DesktopSetter",
        _mirror_recording_setter(
            mirror_calls,
            status="automatic",
            note="Cinnamon's lock screen already shows the desktop wallpaper.",
        ),
    )
    original = load_state().to_dict()

    result = switch_once("P", dry_run=True, rng=random.Random(2))

    assert result.action == "next"
    assert result.applied is False
    assert result.lockscreen_note == "Cinnamon's lock screen already shows the desktop wallpaper."
    assert mirror_calls == [("P-dry-run.png", "cinnamon", True)]
    assert load_state().to_dict() == original


def test_black_screen_reports_lockscreen_mirror_note(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mirror_lockscreen = True
    save_config(cfg)
    mirror_calls: list = []
    monkeypatch.setattr(service, "DesktopSetter", _mirror_recording_setter(mirror_calls))

    result = black_screen("P", dry_run=False)

    assert result.action == "black-screen"
    assert result.applied is True
    assert result.lockscreen_note == "GNOME lock screen updated to match the wallpaper."
    assert mirror_calls == [(result.wallpaper.name, "unknown", False)]


def test_dry_run_black_screen_reports_lockscreen_mirror(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    cfg.get_profile("P").mirror_lockscreen = True
    save_config(cfg)
    mirror_calls: list = []
    monkeypatch.setattr(service, "DesktopSetter", _mirror_recording_setter(mirror_calls))
    original = load_state().to_dict()

    result = black_screen("P", dry_run=True)

    assert result.applied is False
    assert result.lockscreen_note == "GNOME lock screen updated to match the wallpaper."
    assert mirror_calls == [("P-dry-run-black.png", "unknown", True)]
    assert load_state().to_dict() == original


def test_empty_folder_black_fallback_reports_lockscreen_mirror(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = service.load_config()
    profile = cfg.get_profile("P")
    profile.mirror_lockscreen = True
    profile.shared_folders = [str(tmp_path / "missing")]
    save_config(cfg)
    mirror_calls: list = []
    monkeypatch.setattr(service, "DesktopSetter", _mirror_recording_setter(mirror_calls))

    result = switch_once("P", dry_run=True, rng=random.Random(2))

    assert result.action == "black-fallback"
    assert result.lockscreen_note == "GNOME lock screen updated to match the wallpaper."
    assert mirror_calls == [("P-dry-run.png", "unknown", True)]


def test_exclusion_list_persists_add_remove_and_clear(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    first = str(tmp_path / "one.png")
    second = str(tmp_path / "two.png")
    assert get_excluded_images("P") == []
    added = add_excluded_images("P", [f"{first} ", first, second])
    assert added == [first, second]
    assert get_excluded_images("P") == [first, second]

    removed = remove_excluded_images("P", [first, str(tmp_path / "missing.png")])
    assert removed == [first]
    assert get_excluded_images("P") == [second]

    assert clear_excluded_images("P") == 1
    assert get_excluded_images("P") == []


def test_add_excluded_images_stops_at_config_limit(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    added = add_excluded_images("P", [f"/library/{idx:04d}.png" for idx in range(MAX_EXCLUDED_IMAGES + 25)])

    assert len(added) == MAX_EXCLUDED_IMAGES
    assert get_excluded_images("P") == added


def test_excluded_source_paths_persist_add_remove_and_list(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    folder = str(tmp_path / "wallpapers")
    single = str(tmp_path / "skip.png")
    assert list_excluded_source_paths("P") == []
    # Trailing slashes normalize to the same entry; order is preserved.
    added = add_excluded_source_paths("P", [f"{folder}/", folder, single])
    assert added == [folder, single]
    assert list_excluded_source_paths("P") == [folder, single]

    removed = remove_excluded_source_paths("P", [folder, str(tmp_path / "missing")])
    assert removed == [folder]
    assert list_excluded_source_paths("P") == [single]

    # Relative paths are rejected rather than reinterpreted against a cwd.
    with pytest.raises(ValueError, match="absolute"):
        add_excluded_source_paths("P", ["relative/path"])


def test_add_excluded_source_paths_stops_at_config_limit(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    added = add_excluded_source_paths(
        "P", [f"/library/{idx:04d}" for idx in range(MAX_EXCLUDED_SOURCE_PATHS + 5)]
    )

    assert len(added) == MAX_EXCLUDED_SOURCE_PATHS
    assert list_excluded_source_paths("P") == added


def test_excluded_source_paths_never_rotate_in_dry_run_or_live(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    excluded_folder = tmp_path / "excluded-folder"
    excluded_folder.mkdir()
    Image.new("RGB", (60, 40), (9, 9, 9)).save(excluded_folder / "nope.png")
    cfg = load_config()
    profile = cfg.get_profile("P")
    profile.shared_folders = [str(tmp_path / "images"), str(excluded_folder)]
    profile.sequential = True
    profile.excluded_paths = [str(excluded_folder)]
    save_config(cfg)
    image_dir = tmp_path / "images"
    expected = {str(path.resolve()) for path in image_dir.glob("*.png")}

    # Dry-run previews are deterministic: the pool head must never come from the excluded folder.
    for seed in range(6):
        preview = switch_once("P", dry_run=True, rng=random.Random(seed))
        assert preview.action == "next"
        assert all(not str(image).startswith(str(excluded_folder)) for image in preview.images)

    seen: set[str] = set()
    for seed in range(6):
        live = switch_once("P", dry_run=False, rng=random.Random(seed))
        assert live.action == "next"
        seen.update(live.images)
    assert seen == expected


def test_set_source_disabled_round_trip_and_errors(monkeypatch, tmp_path: Path):
    from mint_background_switcher.config import MAX_DISABLED_SOURCES
    from mint_background_switcher.service import (
        list_shared_sources,
        set_source_disabled,
    )

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    folder = str(tmp_path / "wallpapers")
    single = str(tmp_path / "skip.png")

    # A source must be listed in the profile before it can be disabled.
    with pytest.raises(ValueError, match="not a source in the profile"):
        set_source_disabled("P", folder, disabled=True)

    cfg = load_config()
    cfg.get_profile("P").shared_folders = [folder, single]
    save_config(cfg)

    # Disable normalizes trailing slashes and is idempotent.
    assert set_source_disabled("P", f"{folder}/", disabled=True) == folder
    assert set_source_disabled("P", folder, disabled=True) == folder
    assert [entry["source"] for entry in list_shared_sources("P")] == [folder, single]
    assert [entry["enabled"] for entry in list_shared_sources("P")] == [False, True]

    # Relative paths are rejected rather than reinterpreted against a cwd.
    with pytest.raises(ValueError, match="absolute"):
        set_source_disabled("P", "relative/path", disabled=True)

    # Re-enabling removes the entry; disabling a non-listed path is an error.
    assert set_source_disabled("P", folder, disabled=False) == folder
    assert [entry["enabled"] for entry in list_shared_sources("P")] == [True, True]
    with pytest.raises(ValueError, match="not a source in the profile"):
        set_source_disabled("P", str(tmp_path / "missing"), disabled=True)

    # The disabled list is capped at the config limit.
    many = [f"/library/{idx:04d}" for idx in range(MAX_DISABLED_SOURCES + 5)]
    cfg = load_config()
    cfg.get_profile("P").shared_folders = many
    save_config(cfg)
    for path in many[: MAX_DISABLED_SOURCES]:
        set_source_disabled("P", path, disabled=True)
    with pytest.raises(ValueError, match="can be disabled"):
        set_source_disabled("P", many[MAX_DISABLED_SOURCES], disabled=True)


def test_set_source_disabled_monitor_assignment_round_trip(monkeypatch, tmp_path: Path):
    """A monitor-specific assignment can be disabled through the same path."""
    from mint_background_switcher.service import set_source_disabled

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(
        Config(
            active_profile="P",
            profiles={"P": Profile(name="P", monitor_folders={"DP-1": ["/mnt/wallpapers"]})},
        )
    )
    assert set_source_disabled("P", "/mnt/wallpapers", disabled=True) == "/mnt/wallpapers"
    saved = load_config().get_profile("P")
    assert saved.disabled_sources == ["/mnt/wallpapers"]
    # A fully disabled monitor assignment empties its per-monitor pool, and
    # the per-monitor accessor falls back to the enabled shared pool.
    assert saved.enabled_monitor_folders.get("DP-1") == []
    assert saved.enabled_folders_for_monitor("DP-1") == []
    assert set_source_disabled("P", "/mnt/wallpapers", disabled=False) == "/mnt/wallpapers"
    assert load_config().get_profile("P").disabled_sources == []


def test_disabled_sources_never_rotate_and_reenable_restores_pool(monkeypatch, tmp_path: Path):
    from mint_background_switcher.service import (
        list_shared_sources,
        set_source_disabled,
    )

    _setup_profile(monkeypatch, tmp_path)
    disabled_folder = tmp_path / "disabled-folder"
    disabled_folder.mkdir()
    _write_images(disabled_folder, count=3)
    image_dir = tmp_path / "images"
    expected = {str(path.resolve()) for path in image_dir.glob("*.png")}

    cfg = load_config()
    profile = cfg.get_profile("P")
    profile.shared_folders = [str(image_dir), str(disabled_folder)]
    profile.sequential = True
    profile.disabled_sources = [str(disabled_folder)]
    save_config(cfg)

    # While disabled, the folder's pictures never enter the pool.
    seen: set[str] = set()
    for seed in range(6):
        live = switch_once("P", dry_run=False, rng=random.Random(seed))
        assert live.action == "next"
        assert all(not str(image).startswith(str(disabled_folder)) for image in live.images)
        seen.update(live.images)
    assert seen == expected

    # Re-enabling puts the folder back in rotation without touching the list.
    assert set_source_disabled("P", str(disabled_folder), disabled=False) == str(disabled_folder)
    seen = set()
    for seed in range(9):
        live = switch_once("P", dry_run=False, rng=random.Random(seed))
        assert live.action == "next"
        seen.update(live.images)
    assert seen == expected | {str(path.resolve()) for path in disabled_folder.glob("*.png")}
    # The disabled row is still listed, just enabled again.
    assert [entry["enabled"] for entry in list_shared_sources("P")] == [True, True]


def test_excluded_pictures_never_rotate_and_all_excluded_falls_back_to_black(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = load_config()
    cfg.get_profile("P").sequential = True
    save_config(cfg)
    image_dir = tmp_path / "images"
    excluded_raw = str(next(image_dir.glob("*.png")))
    add_excluded_images("P", [excluded_raw])
    excluded = str(Path(excluded_raw).resolve())

    seen = set()
    # Dry-run previews are deterministic and do not persist state: they always
    # preview the pool head, which must never be the excluded picture.
    for seed in range(4):
        preview = switch_once("P", dry_run=True, rng=random.Random(seed))
        assert preview.action == "next"
        assert excluded not in preview.images
        seen.update(preview.images)
    # Live rotations persist the queue and cycle through the remaining pool.
    for seed in range(9):
        live = switch_once("P", dry_run=False, rng=random.Random(seed))
        assert live.action == "next"
        assert excluded not in live.images
        seen.update(live.images)

    assert seen == {str(path.resolve()) for path in image_dir.glob("*.png")} - {excluded}

    for path in image_dir.glob("*.png"):
        if str(path) != excluded_raw:
            add_excluded_images("P", [str(path)])

    result = switch_once("P", dry_run=True, rng=random.Random(7))
    assert result.action == "black-fallback"
    assert result.images == []
    assert result.wallpaper.exists()


def test_exclude_current_images_uses_recorded_sources(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    cfg = load_config()
    cfg.get_profile("P").sequential = True
    save_config(cfg)

    first = switch_once("P", dry_run=False, rng=random.Random(3))
    assert first.applied is True
    assert current_source_images() == [Path(image) for image in first.images]

    excluded = exclude_current_images("P")

    assert excluded == first.images
    assert get_excluded_images("P") == first.images


def test_toggle_pause_flips_flag_without_switching(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))

    state = service.toggle_pause()
    assert state.paused is True
    assert service.load_state().paused is True

    state = service.toggle_pause()
    assert state.paused is False
    assert service.load_state().paused is False

    # Toggling alone must not apply or generate any wallpaper.
    assert service.load_state().last_images == []
    assert list((tmp_path / "config").rglob("*.png")) == []
    assert not (tmp_path / "cache").exists()


def _unresponsive_probe():
    return lambda folders, **_kwargs: SimpleNamespace(
        status="unresponsive", reason="no response within 5 second(s)"
    )


def test_switch_once_rejects_unresponsive_collection_without_touching_state(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    before = load_state().to_dict()
    monkeypatch.setattr(service, "probe_folders", _unresponsive_probe())
    with pytest.raises(service.CollectionUnavailableError) as excinfo:
        switch_once("P")
    assert "P" in str(excinfo.value)
    # The rejection must leave durable state and the working directory alone.
    assert load_state().to_dict() == before
    assert list((tmp_path / "cache").rglob("*.png")) == []


def test_switch_once_dry_run_rejects_unresponsive_collection(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    monkeypatch.setattr(service, "probe_folders", _unresponsive_probe())
    with pytest.raises(service.CollectionUnavailableError):
        switch_once("P", dry_run=True)


def test_switch_once_rejects_probe_infrastructure_error(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    monkeypatch.setattr(
        service,
        "probe_folders",
        lambda folders, **_kwargs: SimpleNamespace(status="error", reason="spawn failed"),
    )
    with pytest.raises(service.CollectionUnavailableError):
        switch_once("P")


def test_switch_once_probes_the_selected_profiles_folders(monkeypatch, tmp_path):
    # The probe must see the deduplicated union of the selected profile's
    # shared and per-monitor folders — exactly what the switch will read —
    # and must probe recursively so a mount that dies mid-scan is rejected
    # instead of wedging the rotation scan.
    _setup_profile(monkeypatch, tmp_path)
    image_dir = str(tmp_path / "images")
    per_monitor = str(tmp_path / "per-monitor")
    probed: list = []
    kwargs_seen: list = []

    def _probe(folders, **kwargs):
        probed.append(list(folders))
        kwargs_seen.append(dict(kwargs))
        return SimpleNamespace(status="ok", reason="")

    monkeypatch.setattr(service, "probe_folders", _probe)
    cfg = load_config()
    cfg.get_profile("P").monitor_folders = {"A": [per_monitor, image_dir]}
    save_config(cfg)
    switch_once("P", dry_run=True)
    assert probed == [[image_dir, per_monitor]]
    assert kwargs_seen[0]["recursive"] is True
    assert kwargs_seen[0]["timeout"] == service.RECURSIVE_PROBE_TIMEOUT_SECONDS


def test_run_loop_keeps_wallpaper_and_retries_when_collection_unresponsive(
    monkeypatch, tmp_path: Path, capsys
):
    _setup_profile(monkeypatch, tmp_path)
    calls: list = []

    def boom(*args, **kwargs):
        calls.append((args, kwargs))
        raise service.CollectionUnavailableError(
            "the picture collection for profile 'P' is unavailable "
            "(no response within 5 second(s)); the switch was rejected"
        )

    monkeypatch.setattr(service, "switch_once", boom)
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # Two ticks were attempted and both rejected; the loop kept going and
    # announced the kept wallpaper instead of the generic error prefix.
    assert len(calls) == 2
    out = capsys.readouterr().out
    assert "keeping the current wallpaper" in out
    assert "Mint Background Switcher error" not in out
    assert len(sleeps) == 2


class _WebFakeDesktopSetter:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run

    def apply(self, *_args, **_kwargs):
        return ["fake"]

    def apply_black(self, *_args, **_kwargs):
        return ["fake-black"]

    def supports_solid_black(self, *_args, **_kwargs):
        return False


def _web_source_test_env(monkeypatch, tmp_path: Path, profile: Profile) -> None:
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    monkeypatch.setattr(service, "DesktopSetter", _WebFakeDesktopSetter)
    save_config(Config(active_profile="P", profiles={"P": profile}))


def test_switch_once_rotates_web_source_images_and_reports_status(monkeypatch, tmp_path: Path):
    from mint_background_switcher.sources import WebSourceStatus

    web_dir = tmp_path / "webcache"
    web_dir.mkdir()
    web_image = web_dir / "photo.png"
    Image.new("RGB", (100, 80), (200, 40, 90)).save(web_image)
    url = "https://example.com/a.jpg"
    _web_source_test_env(
        monkeypatch,
        tmp_path,
        Profile(name="P", web_sources=[{"type": "url", "url": url}]),
    )

    service.set_web_proxy("127.0.0.1:3128")
    calls: dict = {}

    def fake_refresh(profile, working_directory, *, dry_run=False, force_refresh=False, cancelled=None, proxy=""):
        calls["dry_run"] = dry_run
        calls["proxy"] = proxy
        return [WebSourceStatus(url=url, status="cached", path=str(web_image))]

    monkeypatch.setattr(service, "refresh_web_sources", fake_refresh)
    monkeypatch.setattr(service, "web_source_cache_dir", lambda working_directory: web_dir)

    result = switch_once("P", dry_run=False, rng=random.Random(7))

    # a web-only pool rotates the cached web image and reports the source status
    assert calls["dry_run"] is False
    # the saved web proxy reaches the web source refresh
    assert calls["proxy"] == "http://127.0.0.1:3128"
    assert result.action == "next"
    assert result.applied is True
    assert result.images == [str(web_image.resolve())]
    assert result.web_sources == [
        {"url": url, "status": "cached", "path": str(web_image), "detail": ""}
    ]


def test_switch_once_web_source_dry_run_reports_cache_without_network(monkeypatch, tmp_path: Path):
    from mint_background_switcher.sources import WebSourceStatus

    web_dir = tmp_path / "webcache"
    web_dir.mkdir()
    web_image = web_dir / "photo.png"
    Image.new("RGB", (100, 80), (200, 40, 90)).save(web_image)
    url = "https://example.com/a.jpg"
    _web_source_test_env(
        monkeypatch,
        tmp_path,
        Profile(name="P", web_sources=[{"type": "url", "url": url}]),
    )

    dry_flags: list[bool] = []
    proxies: list[str] = []

    def fake_refresh(profile, working_directory, *, dry_run=False, force_refresh=False, cancelled=None, proxy=""):
        dry_flags.append(dry_run)
        proxies.append(proxy)
        return [WebSourceStatus(url=url, status="cached", path=str(web_image))]

    monkeypatch.setattr(service, "refresh_web_sources", fake_refresh)
    monkeypatch.setattr(service, "web_source_cache_dir", lambda working_directory: web_dir)

    result = switch_once("P", dry_run=True, rng=random.Random(1))

    assert dry_flags == [True]
    assert proxies == [""]  # no proxy saved: direct connection
    assert result.action == "next"
    assert result.applied is False
    assert result.web_sources[0]["status"] == "cached"


def test_switch_once_still_rotates_local_folders_when_web_source_fails(monkeypatch, tmp_path: Path):
    from mint_background_switcher.sources import WebSourceStatus

    image_dir = tmp_path / "images"
    _write_images(image_dir)
    web_dir = tmp_path / "webcache"  # deliberately left empty: nothing cached
    url = "https://example.com/a.jpg"
    _web_source_test_env(
        monkeypatch,
        tmp_path,
        Profile(
            name="P",
            shared_folders=[str(image_dir)],
            web_sources=[{"type": "url", "url": url}],
        ),
    )

    def fake_refresh(profile, working_directory, *, dry_run=False, force_refresh=False, cancelled=None, proxy=""):
        return [WebSourceStatus(url=url, status="failed", detail="connection timed out")]

    monkeypatch.setattr(service, "refresh_web_sources", fake_refresh)
    monkeypatch.setattr(service, "web_source_cache_dir", lambda working_directory: web_dir)

    result = switch_once("P", dry_run=False, rng=random.Random(3))

    # a failed web source is reported but never blocks the local folders
    assert result.action == "next"
    assert result.images
    assert all(image.startswith(str(image_dir)) for image in result.images)
    assert result.web_sources == [
        {"url": url, "status": "failed", "path": None, "detail": "connection timed out"}
    ]


# ---------------------------------------------------------------------------
# Topology-change refresh (JBS monitor-change parity)
# ---------------------------------------------------------------------------


def _record_applies(monkeypatch, tmp_path: Path) -> list:
    """Install a DesktopSetter fake that records every apply path; return it."""
    applies: list = []

    class _RecordingDesktopSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, path, *_args, **_kwargs):
            applies.append(str(path))
            return ["fake"]

        def apply_black(self, *_args, **_kwargs):
            return ["fake-black"]

        def supports_solid_black(self, *_args, **_kwargs):
            return False

    monkeypatch.setattr(service, "DesktopSetter", _RecordingDesktopSetter)
    return applies


def test_switch_once_records_topology_fingerprint(monkeypatch, tmp_path: Path):
    from mint_background_switcher.monitor import parse_test_monitors, topology_fingerprint

    _setup_profile(monkeypatch, tmp_path)
    service.switch_once("P")
    state = load_state()
    monitors = parse_test_monitors(os.environ["MBS_TEST_MONITORS"])
    assert state.last_topology == topology_fingerprint(monitors)
    assert state.last_topology is not None


def test_redraw_on_topology_change_reapplies_recorded_wallpaper(monkeypatch, tmp_path: Path):
    from mint_background_switcher.monitor import parse_test_monitors, topology_fingerprint

    _setup_profile(monkeypatch, tmp_path)
    applies = _record_applies(monkeypatch, tmp_path)
    first = service.switch_once("P")
    recorded_images = [str(path) for path in first.images]

    # Unplug monitor B: the layout (and its fingerprint) changes.
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    result = service.refresh_on_topology_change("P")

    assert result is not None
    assert result.action == "topology-redraw"
    assert result.applied is True
    assert [str(path) for path in result.images] == recorded_images
    assert [monitor.name for monitor in result.monitors] == ["A"]
    assert result.wallpaper != first.wallpaper
    assert result.wallpaper.is_file()
    # The recomposed wallpaper went through the desktop setter.
    assert applies[-1] == str(result.wallpaper)
    state = load_state()
    assert state.last_wallpaper == str(result.wallpaper)
    assert state.last_topology == topology_fingerprint(parse_test_monitors(os.environ["MBS_TEST_MONITORS"]))
    # Idempotent: with the layout unchanged, nothing happens on the next check.
    assert service.refresh_on_topology_change("P") is None


def test_redraw_on_topology_change_recomposes_when_layout_grows(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    service.switch_once("P")
    # Plug in a third monitor: the recorded pictures must be recomposed for
    # the wider canvas (monitors beyond the recorded list reuse the last one).
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0,B:120x80+100+0,C:90x70+220+0")
    result = service.refresh_on_topology_change("P")

    assert result is not None
    assert [monitor.name for monitor in result.monitors] == ["A", "B", "C"]
    with Image.open(result.wallpaper) as canvas:
        assert canvas.size == (310, 80)


def test_redraw_on_topology_change_falls_back_to_composed_file_when_source_missing(
    monkeypatch, tmp_path: Path
):
    _setup_profile(monkeypatch, tmp_path)
    applies = _record_applies(monkeypatch, tmp_path)
    first = service.switch_once("P")
    # Simulate a pruned web-source cache file: one recorded source vanishes,
    # so a recomposition is impossible and the composed file is re-applied.
    Path(first.images[0]).unlink()

    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    result = service.refresh_on_topology_change("P")

    assert result is not None
    assert result.action == "topology-redraw"
    assert result.applied is True
    assert result.wallpaper == first.wallpaper
    assert applies[-1] == str(first.wallpaper)
    assert load_state().last_topology is not None
    assert service.refresh_on_topology_change("P") is None


def test_redraw_on_topology_change_disabled_in_profile(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    service.switch_once("P")
    old_topology = load_state().last_topology

    cfg = load_config()
    cfg.get_profile("P").redraw_on_topology_change = False
    save_config(cfg)
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")

    assert service.refresh_on_topology_change("P") is None
    # The layout is deliberately not recorded while the feature is off, so
    # re-enabling it redraws against the stale (pre-change) layout.
    assert load_state().last_topology == old_topology


def test_redraw_on_topology_change_without_recorded_wallpaper_only_records(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    assert load_state().last_topology is None
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")

    assert service.refresh_on_topology_change("P") is None
    state = load_state()
    assert state.last_topology is not None
    # Same layout: still nothing to do.
    assert service.refresh_on_topology_change("P") is None


def test_redraw_on_topology_change_while_black_only_records(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    service.switch_once("P")
    service.black_screen("P", reason="manual")
    old_topology = load_state().last_topology

    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    assert service.refresh_on_topology_change("P") is None
    state = load_state()
    assert state.black_screen is True
    # The layout is recorded so the loop does not re-check every tick, but
    # the desktop stays black.
    assert state.last_topology != old_topology
    assert state.last_topology is not None


def test_redraw_on_topology_change_fails_open_when_detection_breaks(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    service.switch_once("P")
    old_topology = load_state().last_topology

    def _boom(*_args, **_kwargs):
        raise RuntimeError("xrandr: command not found")

    monkeypatch.setattr(service, "detect_monitors", _boom)
    assert service.refresh_on_topology_change("P") is None
    assert load_state().last_topology == old_topology


def test_compose_recorded_images_reuses_last_picture_or_chunk(monkeypatch, tmp_path: Path):
    from mint_background_switcher.monitor import parse_test_monitors

    _setup_profile(monkeypatch, tmp_path)
    image_dir = tmp_path / "images"
    pics = [str((image_dir / f"img{i}.png").resolve()) for i in range(4)]
    three = parse_test_monitors("A:100x80+0+0,B:120x80+100+0,C:90x70+220+0")
    out = tmp_path / "out.png"

    per_monitor = Profile(name="PM", mode="per-monitor", shared_folders=[str(image_dir)], desktop="unknown")
    wallpaper, panels = service._compose_recorded_images(per_monitor, three, pics[:2], out)
    assert wallpaper.is_file()
    assert panels is not None and len(panels) == 3

    montage = Profile(name="MG", mode="montage", shared_folders=[str(image_dir)], desktop="unknown")
    out2 = tmp_path / "out2.png"
    wallpaper2, panels2 = service._compose_recorded_images(montage, three, pics, out2)
    assert wallpaper2.is_file()
    assert panels2 is None

    span = Profile(name="SP", mode="span", shared_folders=[str(image_dir)], desktop="unknown")
    out3 = tmp_path / "out3.png"
    wallpaper3, panels3 = service._compose_recorded_images(span, three, pics[:1], out3)
    assert wallpaper3.is_file()
    assert panels3 is not None and len(panels3) == 1

    # The remaining single-picture and multi-picture modes follow the same
    # reuse rules (one shared picture / last recorded chunk per monitor).
    same = Profile(name="SM", mode="same", shared_folders=[str(image_dir)], desktop="unknown")
    wallpaper4, panels4 = service._compose_recorded_images(same, three, pics[:1], tmp_path / "out4.png")
    assert wallpaper4.is_file()
    assert panels4 is not None and len(panels4) == 3

    collage = Profile(name="CO", mode="collage", shared_folders=[str(image_dir)], desktop="unknown")
    wallpaper5, panels5 = service._compose_recorded_images(collage, three, pics, tmp_path / "out5.png")
    assert wallpaper5.is_file()
    assert panels5 is None

    postcard = Profile(name="PC", mode="postcard", shared_folders=[str(image_dir)], desktop="unknown")
    wallpaper6, panels6 = service._compose_recorded_images(postcard, three, pics, tmp_path / "out6.png")
    assert wallpaper6.is_file()
    assert panels6 is None

    polaroid = Profile(name="PL", mode="polaroid", shared_folders=[str(image_dir)], desktop="unknown")
    wallpaper7, panels7 = service._compose_recorded_images(polaroid, three, pics, tmp_path / "out7.png")
    assert wallpaper7.is_file()
    assert panels7 is None


def test_watched_sleep_slices_into_topology_polls(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    profile = load_config().get_profile("P")
    sleeps: list = []
    monkeypatch.setattr(service.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(service, "_handle_topology_change_once", lambda *args, **kwargs: None)

    service._watched_sleep(95.0, profile, False, True)
    assert sleeps == [30.0, 30.0, 30.0, 5.0]
    sleeps.clear()
    # No wallpaper recorded, or feature disabled: a plain, unsliced sleep.
    service._watched_sleep(95.0, profile, False, False)
    assert sleeps == [95.0]
    sleeps.clear()
    profile.redraw_on_topology_change = False
    service._watched_sleep(95.0, profile, False, True)
    assert sleeps == [95.0]
    sleeps.clear()
    profile.redraw_on_topology_change = True
    service._watched_sleep(95.0, profile, True, True)
    assert sleeps == [95.0]


def test_run_loop_redraws_current_wallpaper_when_topology_changes(monkeypatch, tmp_path: Path, capsys):
    _setup_profile(monkeypatch, tmp_path)
    applies = _record_applies(monkeypatch, tmp_path)
    first = service.switch_once("P")

    # The layout changes while the loop is sleeping its rotation interval.
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    stub_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: stub_calls.append((args, kwargs))
        or SimpleNamespace(
            wallpaper=str(tmp_path / "stub.png"),
            monitors=["A"],
            lockscreen_note="",
            overlay_note="",
            post_switch_note="",
        ),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    # The scheduled switch is stubbed and fires once at tick start; the
    # topology redraw happens in the first 30s chunk of the interval sleep.
    assert len(stub_calls) == 1
    assert sleeps[0] == pytest.approx(service.TOPOLOGY_POLL_SECONDS)
    assert "Monitor layout changed" in capsys.readouterr().out
    state = load_state()
    assert state.last_wallpaper != str(first.wallpaper)
    assert applies[-1] == str(state.last_wallpaper)
    assert Path(applies[-1]).is_file()


def test_run_loop_topology_redraw_does_not_consume_rotate_at_startup_skip(
    monkeypatch, tmp_path: Path, capsys
):
    _setup_profile(monkeypatch, tmp_path)
    # A wallpaper is recorded, so the topology watch is active.
    service.switch_once("P")
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    stub_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: stub_calls.append((args, kwargs))
        or SimpleNamespace(
            wallpaper=str(tmp_path / "stub.png"),
            monitors=["A"],
            lockscreen_note="",
            overlay_note="",
            post_switch_note="",
        ),
    )
    sleeps: list = []
    stub_calls_at_tick1_end: list = []
    # The 10-minute default interval slices into 30-second topology polls.
    chunks_per_interval = int(600.0 // service.TOPOLOGY_POLL_SECONDS)

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == chunks_per_interval:
            # Last 30s chunk of tick 1: the whole skip tick has run.
            stub_calls_at_tick1_end.append(len(stub_calls))
        if len(sleeps) >= chunks_per_interval + 1:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", skip_first=True)
    except _StopLoop:
        pass
    out = capsys.readouterr().out

    # Tick 1 is the rotate-at-startup skip tick: even though the layout
    # changed mid-sleep, no scheduled switch happens — the topology redraw
    # is not a scheduled switch and must not consume the skip.
    assert "Rotate at startup is off" in out
    assert "Monitor layout changed" in out
    assert sleeps[0] == pytest.approx(service.TOPOLOGY_POLL_SECONDS)
    assert stub_calls_at_tick1_end == [0]
    # Tick 2: the normal rotation resumes, so the skip fired exactly once.
    assert len(stub_calls) == 1


def test_run_loop_dry_run_never_triggers_topology_redraw(monkeypatch, tmp_path: Path, capsys):
    _setup_profile(monkeypatch, tmp_path)
    applies = _record_applies(monkeypatch, tmp_path)
    first = service.switch_once("P")
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    stub_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: stub_calls.append(1)
        or SimpleNamespace(
            wallpaper=str(tmp_path / "stub.png"),
            monitors=["A"],
            lockscreen_note="",
            overlay_note="",
            post_switch_note="",
        ),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 1:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P", dry_run=True)
    except _StopLoop:
        pass

    # The interval is not sliced and the desktop is never touched.
    assert sleeps == [pytest.approx(600.0)]
    assert applies == [str(first.wallpaper)]
    assert "Monitor layout changed" not in capsys.readouterr().out


def test_run_loop_skips_topology_watch_when_profile_disables_it(monkeypatch, tmp_path: Path, capsys):
    _setup_profile(monkeypatch, tmp_path)
    service.switch_once("P")
    cfg = load_config()
    cfg.get_profile("P").redraw_on_topology_change = False
    save_config(cfg)
    monkeypatch.setenv("MBS_TEST_MONITORS", "A:100x80+0+0")
    stub_calls: list = []
    monkeypatch.setattr(
        service,
        "switch_once",
        lambda *args, **kwargs: stub_calls.append(1)
        or SimpleNamespace(
            wallpaper=str(tmp_path / "stub.png"),
            monitors=["A"],
            lockscreen_note="",
            overlay_note="",
            post_switch_note="",
        ),
    )
    sleeps: list = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 1:
            raise _StopLoop

    monkeypatch.setattr(service.time, "sleep", fake_sleep)
    try:
        service.run_loop("P")
    except _StopLoop:
        pass

    assert sleeps == [pytest.approx(600.0)]
    assert "Monitor layout changed" not in capsys.readouterr().out


def _fade_recording_setter(monkeypatch, calls: dict) -> None:
    class _FadeRecordingSetter:
        def __init__(self, dry_run: bool = False):
            self.dry_run = dry_run

        def apply(self, path, *_args, **_kwargs):
            calls["plain"].append(str(path))
            return ["fake"]

        def apply_with_fade(self, new_path, old_path, seconds, *_args, **_kwargs):
            calls["fade"].append((str(old_path), str(new_path), float(seconds)))
            calls["plain"].append(str(new_path))
            return ["fake-fade"]

        def apply_black(self, *_args, **_kwargs):
            calls["black"] = True
            return ["fake-black"]

        def supports_solid_black(self, *_args, **_kwargs):
            return False

    monkeypatch.setattr(service, "DesktopSetter", _FadeRecordingSetter)


def test_switch_crossfades_from_previous_wallpaper_when_fade_enabled(monkeypatch, tmp_path: Path):
    calls = {"plain": [], "fade": []}
    _setup_profile(monkeypatch, tmp_path)
    _fade_recording_setter(monkeypatch, calls)

    # First switch: no previous picture yet, so the wallpaper is applied plainly.
    first = switch_once("P")
    assert calls["fade"] == []
    assert calls["plain"] == [str(first.wallpaper)]

    # With a fade configured, the next switch crossfades from the previous one.
    cfg = load_config()
    cfg.get_profile("P").fade_transition_seconds = 2.5
    save_config(cfg)
    second = switch_once("P")
    assert calls["fade"] == [(str(first.wallpaper), str(second.wallpaper), 2.5)]
    # The recorded wallpaper is still the real new file, not a blend frame.
    assert load_state().last_wallpaper == str(second.wallpaper)


def test_switch_does_not_crossfade_from_a_black_screen(monkeypatch, tmp_path: Path):
    calls = {"plain": [], "fade": [], "black": False}
    _setup_profile(monkeypatch, tmp_path)
    _fade_recording_setter(monkeypatch, calls)

    first = switch_once("P")
    assert calls["plain"] == [str(first.wallpaper)]
    cfg = load_config()
    cfg.get_profile("P").fade_transition_seconds = 2.5
    save_config(cfg)

    black_screen("P")
    assert calls["black"] is True
    assert load_state().black_screen is True

    calls["plain"].clear()
    calls["fade"].clear()
    resumed = switch_once("P")
    # The black screen is a solid color, not a picture: no crossfade from it.
    assert calls["fade"] == []
    assert calls["plain"] == [str(resumed.wallpaper)]
    assert load_state().black_screen is False


def test_switch_with_fade_disabled_stays_plain(monkeypatch, tmp_path: Path):
    calls = {"plain": [], "fade": []}
    _setup_profile(monkeypatch, tmp_path)
    _fade_recording_setter(monkeypatch, calls)

    first = switch_once("P")
    second = switch_once("P")
    assert calls["fade"] == []
    assert calls["plain"] == [str(first.wallpaper), str(second.wallpaper)]


class _RestoreBackgroundSetter:
    """Fake DesktopSetter covering the restore-background surface."""

    def __init__(self, dry_run: bool = False, session_desktop: str = "cinnamon"):
        self.dry_run = dry_run
        self.session_desktop = session_desktop
        self.snapshots: list[dict] = []

    def resolve_desktop(self, desktop: str = "auto") -> str:
        return self.session_desktop if desktop == "auto" else desktop.lower()

    def apply_background(self, snapshot: dict) -> list[str]:
        self.snapshots.append(snapshot)
        if self.dry_run:
            return [f"dry-run-restore:{snapshot.get('desktop')}:{snapshot.get('kind')}"]
        return [f"fake-restore:{snapshot.get('kind')}"]


def _record_pre_mbs_background(snapshot: dict) -> None:
    state = load_state()
    state.pre_mbs_background = snapshot
    save_state(state)


def test_restore_background_reapplies_recorded_image(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    image = tmp_path / "bg.jpg"
    Image.new("RGB", (10, 10)).save(image)
    snapshot = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": image.resolve().as_uri(),
        "picture_options": "spanned",
    }
    state = load_state()
    state.last_wallpaper = "/tmp/old-wall.png"
    state.pre_mbs_background = snapshot
    state.paused = True
    state.black_screen = True
    state.active_profile = "P"
    save_state(state)
    setter = _RestoreBackgroundSetter()
    monkeypatch.setattr(service, "DesktopSetter", lambda **_kw: setter)

    result = service.restore_background("P")

    assert result.action == "restore-background"
    assert result.wallpaper is None
    assert result.applied is True
    assert setter.snapshots == [snapshot]
    assert f"image {image.resolve()}" in result.restore_note
    assert "fake-restore:image" in result.restore_note
    after = load_state()
    assert after.last_wallpaper == "/tmp/old-wall.png"  # rotation state untouched
    assert after.pre_mbs_background == snapshot  # record intact for repeated restores
    assert after.paused is True  # pause flag untouched
    assert after.black_screen is True  # black flag untouched
    assert after.active_profile == "P"  # profile untouched


def test_restore_background_reapplies_recorded_color(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    snapshot = {
        "desktop": "cinnamon",
        "kind": "color",
        "primary_color": "#ff0000ff",
        "secondary_color": "#00ff00ff",
        "color_shading_type": "vertical",
    }
    _record_pre_mbs_background(snapshot)
    setter = _RestoreBackgroundSetter()
    monkeypatch.setattr(service, "DesktopSetter", lambda **_kw: setter)

    result = service.restore_background("P")

    assert result.action == "restore-background"
    assert result.wallpaper is None
    assert "solid color #ff0000ff" in result.restore_note
    assert setter.snapshots == [snapshot]


def test_restore_background_dry_run_reports_without_applying(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    snapshot = {"desktop": "cinnamon", "kind": "color", "primary_color": "#01020304"}
    _record_pre_mbs_background(snapshot)
    setter = _RestoreBackgroundSetter(dry_run=True)
    monkeypatch.setattr(service, "DesktopSetter", lambda **_kw: setter)
    state_file = tmp_path / "config" / "state.json"
    before = state_file.read_bytes()

    result = service.restore_background("P", dry_run=True)

    assert result.applied is False
    assert setter.snapshots == [snapshot]
    assert "dry-run-restore:cinnamon:color" in result.restore_note
    assert state_file.read_bytes() == before  # dry-run rewrites nothing


def test_restore_background_without_record_reports_no_record(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    setter = _RestoreBackgroundSetter()
    monkeypatch.setattr(service, "DesktopSetter", lambda **_kw: setter)

    try:
        service.restore_background("P")
    except NoRestorableBackgroundError:
        pass
    else:
        raise AssertionError("no recorded background must raise NoRestorableBackgroundError")
    assert setter.snapshots == []


def test_restore_background_from_other_desktop_reports_mismatch(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    snapshot = {"desktop": "mate", "kind": "image", "picture_filename": "/home/user/bg.jpg"}
    _record_pre_mbs_background(snapshot)
    setter = _RestoreBackgroundSetter(session_desktop="cinnamon")
    monkeypatch.setattr(service, "DesktopSetter", lambda **_kw: setter)

    try:
        service.restore_background("P")
    except RestorableBackgroundMismatchError:
        pass
    else:
        raise AssertionError("desktop mismatch must raise RestorableBackgroundMismatchError")
    assert setter.snapshots == []  # nothing was applied


def test_restore_background_missing_file_reports_missing(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    snapshot = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": (tmp_path / "gone.jpg").resolve().as_uri(),
    }
    _record_pre_mbs_background(snapshot)
    setter = _RestoreBackgroundSetter()
    monkeypatch.setattr(service, "DesktopSetter", lambda **_kw: setter)

    try:
        service.restore_background("P")
    except RestorableBackgroundMissingError:
        pass
    else:
        raise AssertionError("missing recorded file must raise RestorableBackgroundMissingError")
    assert setter.snapshots == []


def test_first_switch_once_records_pre_mbs_background(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    snapshot = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": "file:///home/user/bg.jpg",
        "picture_options": "spanned",
    }
    monkeypatch.setattr(service, "read_background", lambda **_kw: snapshot)

    switch_once("P", dry_run=False, rng=random.Random(1))

    assert load_state().pre_mbs_background == snapshot


def test_second_switch_once_keeps_the_first_record(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    first = {"desktop": "cinnamon", "kind": "image", "picture_uri": "file:///home/user/first.jpg"}
    second = {"desktop": "cinnamon", "kind": "image", "picture_uri": "file:///home/user/second.jpg"}
    monkeypatch.setattr(service, "read_background", lambda **_kw: first)
    switch_once("P", dry_run=False, rng=random.Random(1))
    monkeypatch.setattr(service, "read_background", lambda **_kw: second)
    switch_once("P", dry_run=False, rng=random.Random(2))

    assert load_state().pre_mbs_background == first


def test_switch_once_dry_run_does_not_record_pre_mbs_background(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    calls = []

    def fake_read(**_kw):
        calls.append(1)
        return {"desktop": "cinnamon", "kind": "color", "primary_color": "#01020304"}

    monkeypatch.setattr(service, "read_background", fake_read)

    switch_once("P", dry_run=True, rng=random.Random(1))

    assert load_state().pre_mbs_background is None
    assert calls == []


def test_first_black_screen_records_pre_mbs_background(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    snapshot = {"desktop": "cinnamon", "kind": "color", "primary_color": "#01020304"}
    monkeypatch.setattr(service, "read_background", lambda **_kw: snapshot)

    black_screen("P", dry_run=False)

    assert load_state().pre_mbs_background == snapshot


def test_black_screen_dry_run_does_not_record_pre_mbs_background(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    calls = []

    def fake_read(**_kw):
        calls.append(1)
        return {"desktop": "cinnamon", "kind": "color", "primary_color": "#01020304"}

    monkeypatch.setattr(service, "read_background", fake_read)

    black_screen("P", dry_run=True)

    assert load_state().pre_mbs_background is None
    assert calls == []


def test_background_not_recorded_when_mbs_already_applied(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    calls = []

    def fake_read(**_kw):
        calls.append(1)
        return {"desktop": "cinnamon", "kind": "color", "primary_color": "#01020304"}

    monkeypatch.setattr(service, "read_background", fake_read)

    switch_once("P", dry_run=False, rng=random.Random(1))
    assert len(calls) == 1
    calls.clear()
    switch_once("P", dry_run=False, rng=random.Random(2))

    assert calls == []  # second switch never re-reads the desktop


def test_first_apply_black_then_switch_keeps_the_black_record(monkeypatch, tmp_path: Path):
    _setup_profile(monkeypatch, tmp_path)
    first = {"desktop": "cinnamon", "kind": "color", "primary_color": "#aabbccdd"}
    second = {"desktop": "cinnamon", "kind": "color", "primary_color": "#00000001"}
    monkeypatch.setattr(service, "read_background", lambda **_kw: first)
    black_screen("P", dry_run=False)
    monkeypatch.setattr(service, "read_background", lambda **_kw: second)
    switch_once("P", dry_run=False, rng=random.Random(1))

    assert load_state().pre_mbs_background == first
