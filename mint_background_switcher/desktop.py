"""Desktop wallpaper application helpers."""

from __future__ import annotations

import ast
import math
import os
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from .images import build_fade_frames

LOCKSCREEN_MIRRORED = "mirrored"
LOCKSCREEN_AUTOMATIC = "automatic"
LOCKSCREEN_UNSUPPORTED = "unsupported"
LOCKSCREEN_FAILED = "failed"
LOCKSCREEN_DRY_RUN = "dry-run"


@dataclass(frozen=True, slots=True)
class LockscreenMirrorResult:
    """Outcome of mirroring a wallpaper to the session lock screen."""

    status: str
    detail: str


def file_uri(path: str | Path) -> str:
    return Path(path).expanduser().resolve().as_uri()


def _uri_to_path(uri: str) -> Path | None:
    """Turn a ``file://`` URI back into a local path (None when unparseable)."""

    try:
        if not uri.startswith("file://"):
            return None
        return Path(urllib.parse.unquote(urllib.parse.urlparse(uri).path))
    except (ValueError, OSError):
        return None


def open_desktop_target(target: Path, *, failure_subject: str, recovery: str) -> Path:
    """Launch one existing path through xdg-open without invoking a shell."""

    opener = shutil.which("xdg-open")
    if opener is None:
        raise RuntimeError(f"xdg-open is unavailable; install xdg-utils to open {failure_subject}")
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
        # the validated opener has stayed alive this long, let the detached
        # handoff continue instead of blocking the caller or terminating it.
        return target
    if return_code != 0:
        raise RuntimeError(
            f"xdg-open could not open {failure_subject} (exit status {return_code}). {recovery}"
        )
    return target


def _parse_gsettings_output(value: str) -> object:
    value = value.strip()
    if value == "true":
        return True
    if value == "false":
        return False
    try:
        return ast.literal_eval(value)
    except (SyntaxError, ValueError):
        return value


def _gsettings_arg(value: str | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _get_gsettings(schema: str, key: str) -> object | None:
    if not shutil.which("gsettings"):
        raise RuntimeError("gsettings is not available")
    try:
        output = subprocess.check_output(
            ["gsettings", "get", schema, key],
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except subprocess.CalledProcessError:
        return None
    return _parse_gsettings_output(output)


def _set_gsettings(schema: str, key: str, value: str | bool, dry_run: bool, *, skip_if_current: bool = True) -> None:
    if dry_run:
        return
    if not shutil.which("gsettings"):
        raise RuntimeError("gsettings is not available")
    if skip_if_current:
        current = _get_gsettings(schema, key)
        if current == value:
            return
    subprocess.run(["gsettings", "set", schema, key, _gsettings_arg(value)], check=True)


def _try_set_gsettings(schema: str, key: str, value: str | bool, dry_run: bool, *, skip_if_current: bool = True) -> None:
    try:
        _set_gsettings(schema, key, value, dry_run, skip_if_current=skip_if_current)
    except subprocess.CalledProcessError:
        pass


def detect_desktop() -> str:
    values = [
        os.environ.get("XDG_CURRENT_DESKTOP", ""),
        os.environ.get("DESKTOP_SESSION", ""),
        os.environ.get("GDMSESSION", ""),
    ]
    joined = " ".join(values).lower()
    if "cinnamon" in joined:
        return "cinnamon"
    if "mate" in joined:
        return "mate"
    if "gnome" in joined or "ubuntu" in joined or "pop" in joined:
        return "gnome"
    if "xfce" in joined or "xubuntu" in joined:
        return "xfce"
    if "kde" in joined or "plasma" in joined:
        return "kde"
    return "unknown"


def _read_solid_color(schema: str) -> dict | None:
    primary = _get_gsettings(schema, "primary-color")
    secondary = _get_gsettings(schema, "secondary-color")
    shading = _get_gsettings(schema, "color-shading-type")
    if not isinstance(primary, str) or not primary:
        return None
    return {
        "primary_color": primary,
        "secondary_color": secondary if isinstance(secondary, str) else primary,
        # "horizontal" is the schema default for both backends; an empty read
        # falls back to it (any other value would fail the later gsettings set).
        "color_shading_type": shading if isinstance(shading, str) and shading else "horizontal",
    }


def read_background(desktop: str = "auto") -> dict | None:
    """Read the desktop background the backend currently shows.

    Returns a snapshot dict — ``{"desktop", "kind": "image"|"color", ...}``
    — that :meth:`DesktopSetter.apply_background` can re-apply unchanged, so
    the recorded background can be put back any time (JBS "clear the
    background" parity). Backends without a restorable setting (feh-based
    XFCE, unknown desktops) or a desktop with no background configured
    return ``None``. Raises ``RuntimeError`` when ``gsettings`` is missing,
    because callers decide whether that is worth recording.
    """

    resolved = detect_desktop() if desktop == "auto" else desktop.lower()
    if resolved in {"cinnamon", "gnome"}:
        schema = (
            "org.cinnamon.desktop.background" if resolved == "cinnamon" else "org.gnome.desktop.background"
        )
        options = _get_gsettings(schema, "picture-options")
        if options == "none":
            color = _read_solid_color(schema)
            if color is None:
                return None
            return {"desktop": resolved, "kind": "color", **color}
        uri = _get_gsettings(schema, "picture-uri")
        if not isinstance(uri, str) or not uri:
            return None
        snapshot: dict = {
            "desktop": resolved,
            "kind": "image",
            "picture_uri": uri,
            "picture_options": options if isinstance(options, str) and options else "spanned",
        }
        if resolved == "gnome":
            dark = _get_gsettings(schema, "picture-uri-dark")
            if isinstance(dark, str) and dark and dark != uri:
                snapshot["picture_uri_dark"] = dark
        return snapshot
    if resolved == "mate":
        schema = "org.mate.background"
        filename = _get_gsettings(schema, "picture-filename")
        if not isinstance(filename, str) or not filename:
            return None
        options = _get_gsettings(schema, "picture-options")
        return {
            "desktop": "mate",
            "kind": "image",
            "picture_filename": filename,
            "picture_options": options if isinstance(options, str) and options else "spanned",
        }
    return None


def background_snapshot_path(snapshot: dict) -> Path | None:
    """The on-disk file an image snapshot points at (None if absent/invalid).

    URI-based backends (Cinnamon/GNOME) store ``file://`` URIs; MATE stores
    the raw filename. Non-image snapshots return ``None``.
    """

    if not isinstance(snapshot, dict) or snapshot.get("kind") != "image":
        return None
    desktop = str(snapshot.get("desktop") or "")
    if desktop == "mate":
        raw = str(snapshot.get("picture_filename") or "")
        if not raw:
            return None
        return Path(raw).expanduser()
    return _uri_to_path(str(snapshot.get("picture_uri") or ""))


class DesktopSetter:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run

    def _resolve_desktop(self, desktop: str) -> str:
        return detect_desktop() if desktop == "auto" else desktop.lower()

    def resolve_desktop(self, desktop: str = "auto") -> str:
        """The concrete backend name ``desktop`` refers to on this session."""

        return self._resolve_desktop(desktop)

    def supports_solid_black(self, desktop: str = "auto") -> bool:
        return self._resolve_desktop(desktop) in {"cinnamon", "gnome"}

    def mirror_lockscreen(self, image_path: str | Path, desktop: str = "auto") -> LockscreenMirrorResult:
        """Mirror an applied wallpaper to the session lock screen.

        GNOME exposes a per-user lock-screen image (``org.gnome.desktop.screensaver``),
        so the same generated wallpaper is written there explicitly. Cinnamon shows
        the desktop wallpaper on its lock screen by itself, so mirroring is
        automatic and needs no extra write. Desktops without a per-user
        lock-screen image setting report that the lock screen keeps its own image.
        A failed mirror never breaks the desktop wallpaper path: the failure is
        returned as a result instead of raised.
        """
        image = Path(image_path).expanduser().resolve()
        resolved = self._resolve_desktop(desktop)
        if self.dry_run:
            if not image.exists():
                raise FileNotFoundError(image)
            if resolved == "gnome":
                return LockscreenMirrorResult(
                    LOCKSCREEN_DRY_RUN,
                    "Would update the GNOME lock screen image.",
                )
            if resolved == "cinnamon":
                return LockscreenMirrorResult(
                    LOCKSCREEN_AUTOMATIC,
                    "Cinnamon's lock screen already shows the desktop wallpaper.",
                )
            return LockscreenMirrorResult(
                LOCKSCREEN_UNSUPPORTED,
                "This desktop keeps its own lock screen image; no per-user lock-screen setting is available.",
            )
        if resolved == "gnome":
            try:
                self._apply_gnome_lockscreen(image)
            except Exception as exc:
                return LockscreenMirrorResult(LOCKSCREEN_FAILED, f"Could not update the GNOME lock screen: {exc}")
            return LockscreenMirrorResult(
                LOCKSCREEN_MIRRORED,
                "GNOME lock screen updated to match the wallpaper.",
            )
        if resolved == "cinnamon":
            return LockscreenMirrorResult(
                LOCKSCREEN_AUTOMATIC,
                "Cinnamon's lock screen already shows the desktop wallpaper.",
            )
        return LockscreenMirrorResult(
            LOCKSCREEN_UNSUPPORTED,
            "This desktop keeps its own lock screen image; no per-user lock-screen setting is available.",
        )

    def _apply_gnome_lockscreen(self, image_path: Path) -> None:
        schema = "org.gnome.desktop.screensaver"
        uri = file_uri(image_path)
        _set_gsettings(schema, "picture-uri", uri, self.dry_run)
        _try_set_gsettings(schema, "picture-uri-dark", uri, self.dry_run)
        _try_set_gsettings(schema, "picture-options", "spanned", self.dry_run)

    def apply(self, image_path: str | Path, desktop: str = "auto") -> list[str]:
        image_path = Path(image_path).expanduser().resolve()
        if self.dry_run:
            if not image_path.exists():
                raise FileNotFoundError(image_path)
            return [f"dry-run:{desktop}"]
        desktop = self._resolve_desktop(desktop)
        if desktop == "cinnamon":
            self._apply_cinnamon(image_path)
            return ["cinnamon"]
        if desktop == "gnome":
            self._apply_gnome(image_path)
            return ["gnome"]
        if desktop == "mate":
            self._apply_mate(image_path)
            return ["mate"]
        if desktop == "xfce":
            self._apply_feh(image_path)
            return ["xfce-feh-fallback"]
        if shutil.which("feh"):
            self._apply_feh(image_path)
            return ["feh"]
        if shutil.which("gsettings"):
            try:
                self._apply_cinnamon(image_path)
                return ["cinnamon-fallback"]
            except subprocess.CalledProcessError:
                self._apply_gnome(image_path)
                return ["gnome-fallback"]
        raise RuntimeError("Could not determine how to set wallpaper on this desktop")

    def apply_black(self, image_path: str | Path | None = None, desktop: str = "auto") -> list[str]:
        """Apply an all-black desktop as directly as the backend allows.

        Cinnamon and GNOME can show a solid black background without loading a new
        image, which avoids their slow image crossfade path. Other desktops fall
        back to applying the prebuilt black composite.
        """
        resolved_desktop = self._resolve_desktop(desktop)
        image = Path(image_path).expanduser().resolve() if image_path is not None else None
        if self.dry_run:
            if image is not None and not image.exists():
                raise FileNotFoundError(image)
            return [f"dry-run-black:{desktop}"]
        if resolved_desktop == "cinnamon":
            self._apply_cinnamon_black()
            return ["cinnamon-black"]
        if resolved_desktop == "gnome":
            self._apply_gnome_black()
            return ["gnome-black"]
        if image is None:
            raise ValueError(f"Black screen image is required for desktop {resolved_desktop!r}")
        if resolved_desktop == "mate":
            self._apply_mate_black(image)
            return ["mate-black"]
        return self.apply(image, resolved_desktop)

    def apply_background(self, snapshot: dict) -> list[str]:
        """Re-apply a background recorded with :func:`read_background`.

        Image snapshots set the backend's picture keys to the recorded file
        and options; color snapshots restore the recorded solid-color keys.
        The desktop recorded in the snapshot is authoritative — a snapshot
        from another desktop cannot be applied here.
        """

        if not isinstance(snapshot, dict):
            raise ValueError("background snapshot must be a dict")
        kind = snapshot.get("kind")
        resolved = self._resolve_desktop(str(snapshot.get("desktop") or "auto"))
        if resolved not in {"cinnamon", "gnome", "mate"}:
            raise ValueError(f"backgrounds recorded for desktop {resolved!r} cannot be restored")
        if self.dry_run:
            return [f"dry-run-restore:{resolved}:{kind}"]
        if kind == "image":
            if resolved == "cinnamon":
                path = _uri_to_path(str(snapshot.get("picture_uri") or ""))
                if path is None or not path.is_file():
                    raise FileNotFoundError(f"recorded background file is missing: {snapshot.get('picture_uri')}")
                schema = "org.cinnamon.desktop.background"
                _set_gsettings(schema, "picture-uri", file_uri(path), self.dry_run)
                _set_gsettings(schema, "picture-options", str(snapshot.get("picture_options") or "spanned"), self.dry_run)
                return ["cinnamon"]
            if resolved == "gnome":
                path = _uri_to_path(str(snapshot.get("picture_uri") or ""))
                if path is None or not path.is_file():
                    raise FileNotFoundError(f"recorded background file is missing: {snapshot.get('picture_uri')}")
                schema = "org.gnome.desktop.background"
                uri = file_uri(path)
                _set_gsettings(schema, "picture-uri", uri, self.dry_run)
                dark = _uri_to_path(str(snapshot.get("picture_uri_dark") or ""))
                # A recorded dark picture that has since been deleted would
                # leave dark mode pointing at a missing file; fall back to
                # the (verified) primary picture instead.
                if dark is None or not dark.is_file():
                    _try_set_gsettings(schema, "picture-uri-dark", uri, self.dry_run)
                else:
                    _try_set_gsettings(schema, "picture-uri-dark", file_uri(dark), self.dry_run)
                _set_gsettings(schema, "picture-options", str(snapshot.get("picture_options") or "spanned"), self.dry_run)
                return ["gnome"]
            # MATE stores the raw filename, not a URI.
            filename = str(snapshot.get("picture_filename") or "")
            if not filename or not Path(filename).expanduser().is_file():
                raise FileNotFoundError(f"recorded background file is missing: {filename}")
            _set_gsettings("org.mate.background", "background-fade", False, self.dry_run)
            _set_gsettings("org.mate.background", "picture-options", str(snapshot.get("picture_options") or "spanned"), self.dry_run)
            _set_gsettings("org.mate.background", "picture-filename", filename, self.dry_run)
            return ["mate"]
        if kind == "color":
            if resolved not in {"cinnamon", "gnome"}:
                raise ValueError(f"solid color backgrounds cannot be restored on desktop {resolved!r}")
            schema = (
                "org.cinnamon.desktop.background" if resolved == "cinnamon" else "org.gnome.desktop.background"
            )
            _set_gsettings(schema, "primary-color", str(snapshot.get("primary_color") or "#00000000"), self.dry_run)
            _set_gsettings(
                schema, "secondary-color", str(snapshot.get("secondary_color") or snapshot.get("primary_color") or "#00000000"), self.dry_run
            )
            _set_gsettings(schema, "color-shading-type", str(snapshot.get("color_shading_type") or "horizontal"), self.dry_run)
            _set_gsettings(schema, "picture-options", "none", self.dry_run)
            return [f"{resolved}-color"]
        raise ValueError(f"unknown background snapshot kind: {kind!r}")

    def _apply_cinnamon(self, image_path: Path) -> None:
        schema = "org.cinnamon.desktop.background"
        _set_gsettings(schema, "picture-uri", file_uri(image_path), self.dry_run)
        _set_gsettings(schema, "picture-options", "spanned", self.dry_run)

    def _disable_cinnamon_background_transitions(self) -> None:
        _try_set_gsettings("org.cinnamon.muffin", "background-transition", "none", self.dry_run)
        _try_set_gsettings("org.nemo.desktop", "background-fade", False, self.dry_run)

    def _restore_cinnamon_background_transitions(self, saved: tuple[object | None, object | None]) -> None:
        transition, fade = saved
        if isinstance(transition, (str, bool)):
            _try_set_gsettings("org.cinnamon.muffin", "background-transition", str(transition), self.dry_run)
        if isinstance(fade, (str, bool)):
            _try_set_gsettings("org.nemo.desktop", "background-fade", fade, self.dry_run)

    def apply_with_fade(
        self,
        new_path: str | Path,
        old_path: str | Path | None,
        seconds: float,
        desktop: str = "auto",
    ) -> list[str]:
        """Apply ``new_path``, crossfading from ``old_path`` when possible.

        The fade is rendered client-side: a short sequence of blended frames is
        applied one by one, then the real new file finishes the transition so
        the bytes on the desktop are exactly the recorded wallpaper. The fade
        is only used on backends that re-read the background on every change
        (Cinnamon, GNOME, MATE); anything that cannot fade — a dry run, a
        disabled or zero-length fade, a missing old file, an unsupported
        backend, or a failure mid-fade — falls back to a plain immediate
        apply, so a fade problem can never break the switch. The fade runs to
        completion within the configured duration and is not interruptible
        mid-run; a reboot while a frame is active can leave the compositor
        pointing at a since-cleaned-up frame until the next switch re-applies
        a real file.
        """
        new = Path(new_path).expanduser()
        try:
            seconds = float(seconds)
        except (TypeError, ValueError, OverflowError):
            return self.apply(new_path, desktop)
        if self.dry_run or not math.isfinite(seconds) or seconds <= 0 or old_path is None:
            return self.apply(new_path, desktop)
        old = Path(old_path).expanduser()
        if not old.is_file():
            return self.apply(new_path, desktop)
        try:
            if old.resolve(strict=False) == new.resolve(strict=False):
                return self.apply(new_path, desktop)
        except OSError:
            pass
        resolved = self._resolve_desktop(desktop)
        if resolved not in {"cinnamon", "gnome", "mate"}:
            return self.apply(new_path, desktop)
        saved_transitions: tuple[object | None, object | None] | None = None
        if resolved == "cinnamon":
            # The fade is ours: keep the compositor from crossfading every
            # frame on top of it. Remember the user's own settings so they
            # are restored once the fade finishes and the suppression only
            # lasts for the duration of the fade.
            saved_transitions = (
                _get_gsettings("org.cinnamon.muffin", "background-transition"),
                _get_gsettings("org.nemo.desktop", "background-fade"),
            )
            self._disable_cinnamon_background_transitions()
        try:
            with tempfile.TemporaryDirectory(prefix="mbs-fade-") as tmp:
                frames = build_fade_frames(old, new, tmp)
                interval = max(0.02, seconds / (len(frames) + 1))
                for frame in frames:
                    self.apply(frame, resolved)
                    time.sleep(interval)
                # Finish inside the temp dir so the frame files stay on disk
                # until the real wallpaper is active.
                return self.apply(new_path, resolved)
        except Exception:
            return self.apply(new_path, desktop)
        finally:
            if saved_transitions is not None:
                self._restore_cinnamon_background_transitions(saved_transitions)

    def _apply_cinnamon_black(self) -> None:
        schema = "org.cinnamon.desktop.background"
        _set_gsettings(schema, "primary-color", "#000000", self.dry_run)
        _set_gsettings(schema, "secondary-color", "#000000", self.dry_run)
        _set_gsettings(schema, "color-shading-type", "solid", self.dry_run)
        _set_gsettings(schema, "picture-options", "none", self.dry_run)

    def _apply_gnome(self, image_path: Path) -> None:
        schema = "org.gnome.desktop.background"
        uri = file_uri(image_path)
        _set_gsettings(schema, "picture-uri", uri, self.dry_run)
        try:
            _set_gsettings(schema, "picture-uri-dark", uri, self.dry_run)
        except subprocess.CalledProcessError:
            pass
        _set_gsettings(schema, "picture-options", "spanned", self.dry_run)

    def _apply_gnome_black(self) -> None:
        schema = "org.gnome.desktop.background"
        _set_gsettings(schema, "primary-color", "#000000", self.dry_run)
        _set_gsettings(schema, "secondary-color", "#000000", self.dry_run)
        _set_gsettings(schema, "color-shading-type", "solid", self.dry_run)
        _set_gsettings(schema, "picture-options", "none", self.dry_run)

    def _apply_mate(self, image_path: Path) -> None:
        _set_gsettings("org.mate.background", "background-fade", False, self.dry_run)
        _set_gsettings("org.mate.background", "picture-options", "spanned", self.dry_run)
        _set_gsettings("org.mate.background", "picture-filename", str(image_path), self.dry_run)

    def _apply_mate_black(self, image_path: Path) -> None:
        _set_gsettings("org.mate.background", "background-fade", False, self.dry_run)
        _set_gsettings("org.mate.background", "picture-options", "spanned", self.dry_run)
        _set_gsettings("org.mate.background", "picture-filename", str(image_path), self.dry_run)

    def _apply_feh(self, image_path: Path) -> None:
        if self.dry_run:
            return
        subprocess.run(["feh", "--bg-scale", "--no-xinerama", str(image_path)], check=True)
