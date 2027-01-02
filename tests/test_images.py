from datetime import date
import colorsys
import os
from pathlib import Path
import random
import subprocess
import sys

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat
import pytest

from mint_background_switcher import images as images_module
from mint_background_switcher.config import (
    COLLAGE_COUNT_MAX,
    COLLAGE_COUNT_MIN,
    POSTCARD_BACKGROUND_CHOICES,
    RANDOM_EFFECT_CHOICES,
)
from mint_background_switcher.images import (
    BRIGHTNESS_FACTOR,
    CALENDAR_HIGHLIGHT_COLOR,
    CONTRAST_FACTOR,
    DARKEN_FACTOR,
    POLAROID_BACKGROUND_COLOR,
    POLAROID_FRAME_COLOR,
    POSTCARD_BACKGROUND_COLORS,
    POSTCARD_BACKGROUND_COLOR,
    POSTCARD_CORKBOARD_COLOR,
    SOLID_COLOR_NAMES,
    _collage_cells,
    _collage_tile,
    _corkboard_texture,
    _polaroid_tile,
    _postcard_tile,
    _procedural_surface_texture,
    _procedural_surface_work_size,
    _random_card_position,
    _random_spanning_card_position,
    add_three_month_calendar,
    apply_effect,
    compose_black,
    compose_collage,
    compose_montage,
    compose_per_monitor,
    compose_polaroid,
    compose_postcard,
    compose_solid_color,
    compose_span,
    normalize_excluded_path,
    normalized_excluded_paths,
    parse_solid_color,
    path_is_excluded,
    fit_image,
    fit_with_black_bars,
    image_min_dimension,
    image_orientation,
    is_usable_image,
    meets_min_image_size,
    name_matches_ignore_patterns,
    normalize_image_types,
    scan_images,
)
from mint_background_switcher.monitor import Monitor


PROCEDURAL_SURFACES = tuple(POSTCARD_BACKGROUND_COLORS)[2:]
TEXTURED_BACKGROUNDS = tuple(POSTCARD_BACKGROUND_COLORS)[1:]


def test_postcard_config_and_renderer_background_choices_match():
    assert tuple(POSTCARD_BACKGROUND_COLORS) == POSTCARD_BACKGROUND_CHOICES
    expected_procedural = frozenset(POSTCARD_BACKGROUND_CHOICES[2:])
    assert images_module._PROCEDURAL_SURFACE_STYLES == expected_procedural
    assert set(images_module._SURFACE_STYLE_SEEDS) == expected_procedural
    assert set(images_module._SURFACE_NOISE_RECIPES) == expected_procedural
    assert set(images_module._SURFACE_DETAIL_RENDERERS) == expected_procedural
    assert all(
        len(color) == 3 and all(isinstance(channel, int) and 0 <= channel <= 255 for channel in color)
        for color in POSTCARD_BACKGROUND_COLORS.values()
    )


def test_procedural_surface_work_size_is_bounded():
    assert _procedural_surface_work_size(11520, 2160) == (5760, 1080)
    for width, height in ((20000, 10000), (100000, 100), (3840, 6480)):
        work_width, work_height = _procedural_surface_work_size(width, height)
        assert work_width * work_height <= images_module._PROCEDURAL_SURFACE_MAX_WORK_PIXELS
        assert 1 <= work_width <= width
        assert 1 <= work_height <= height


def test_fit_with_black_bars_preserves_whole_wide_image():
    img = Image.new("RGB", (100, 50), (255, 0, 0))
    fitted = fit_with_black_bars(img, (200, 200))
    assert fitted.size == (200, 200)
    assert fitted.getpixel((10, 10)) == (0, 0, 0)
    assert fitted.getpixel((100, 100)) == (255, 0, 0)
    assert fitted.getpixel((10, 190)) == (0, 0, 0)


def test_fit_with_black_bars_preserves_whole_tall_image():
    img = Image.new("RGB", (50, 100), (0, 255, 0))
    fitted = fit_with_black_bars(img, (200, 200))
    assert fitted.size == (200, 200)
    assert fitted.getpixel((10, 100)) == (0, 0, 0)
    assert fitted.getpixel((100, 100)) == (0, 255, 0)
    assert fitted.getpixel((190, 100)) == (0, 0, 0)


def test_fit_with_automatic_bars_uses_image_average_color():
    img = Image.new("RGB", (100, 50), (120, 60, 30))
    fitted = fit_with_black_bars(img, (200, 200), bar_color="auto")

    assert fitted.getpixel((10, 10)) == (120, 60, 30)
    assert fitted.getpixel((100, 100)) == (120, 60, 30)
    assert fitted.getpixel((10, 190)) == (120, 60, 30)


def test_fit_with_blurred_edges_keeps_the_whole_foreground_and_does_not_mutate_source():
    source = Image.new("RGB", (100, 50), (240, 20, 20))
    for x in range(50, source.width):
        for y in range(source.height):
            source.putpixel((x, y), (20, 20, 240))
    before = source.tobytes()

    fitted = fit_with_black_bars(source, (100, 100), bar_color="blurred")

    assert source.tobytes() == before
    assert fitted.mode == "RGB"
    assert fitted.size == (100, 100)
    assert fitted.getpixel((0, 50)) == (240, 20, 20)
    assert fitted.getpixel((99, 50)) == (20, 20, 240)
    blurred_seam = fitted.getpixel((50, 5))
    assert isinstance(blurred_seam, tuple)
    assert blurred_seam[0] > 20
    assert blurred_seam[2] > 20
    assert blurred_seam != fitted.getpixel((50, 50))


def _legacy_fit_with_black_bars(image, size, bar_color="black"):
    """Byte-for-byte copy of the v0.2.14 ``fit_with_black_bars`` algorithm.

    Kept as an independent reference so the fit_bars backward-compatibility
    claim is pinned against the pre-0.2.15 implementation, not against the
    current code path itself.
    """
    target_w, target_h = size
    if target_w <= 0 or target_h <= 0:
        raise ValueError(f"Invalid target size: {size}")
    if bar_color == "blurred":
        blur_radius = max(4.0, min(target_w, target_h) * 0.025)
        canvas = ImageOps.fit(
            image.convert("RGB"),
            (target_w, target_h),
            method=Image.Resampling.LANCZOS,
        ).filter(ImageFilter.GaussianBlur(radius=blur_radius))
    elif bar_color == "auto":
        fill = images_module.automatic_bar_color(image)
        canvas = Image.new("RGB", (target_w, target_h), fill)
    elif bar_color == "black":
        fill = (0, 0, 0)
        canvas = Image.new("RGB", (target_w, target_h), fill)
    else:
        raise ValueError(f"Unsupported letterbox bar style: {bar_color}")
    working = image.copy()
    working.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
    x = (target_w - working.width) // 2
    y = (target_h - working.height) // 2
    canvas.paste(working, (x, y))
    return canvas


def test_fit_image_fit_bars_matches_historical_default():
    """The default fit mode must match the v0.2.14 algorithm in all bar styles."""
    img = Image.new("RGB", (240, 160), (10, 220, 90))
    img.paste((200, 10, 10), (40, 20, 120, 60))
    for bar_color in ("black", "auto", "blurred"):
        historical = _legacy_fit_with_black_bars(img, (200, 200), bar_color)
        assert fit_image(img, (200, 200), fit_mode="fit_bars", bar_color=bar_color).tobytes() == historical.tobytes()
    # The public alias delegates to the same code path.
    assert fit_with_black_bars(img, (200, 200)).tobytes() == fit_image(img, (200, 200)).tobytes()


def test_fit_image_center_mixed_aspect_keeps_bar_color():
    """Oversized in one dimension only: the other axis must keep its bar color.

    Regression test: a single combined crop box zero-padded the negative
    coordinates and replaced the bar-colored background with black.
    """
    img = Image.new("RGB", (200, 20), (255, 0, 0))
    fitted = fit_image(img, (100, 100), fit_mode="center", bar_color="auto")
    assert fitted.size == (100, 100)
    # Content rows 40..59 hold the cropped center of the picture.
    assert fitted.getpixel((50, 49)) == (255, 0, 0)
    # Bar rows carry the auto (average) color, not zero-padded black.
    assert fitted.getpixel((50, 5)) != (0, 0, 0)
    assert fitted.getpixel((50, 95)) != (0, 0, 0)
    blurred = fit_image(img, (100, 100), fit_mode="center", bar_color="blurred")
    assert blurred.getpixel((50, 5)) != (0, 0, 0)
    assert blurred.getpixel((50, 95)) != (0, 0, 0)


def test_fit_image_center_keeps_native_size_on_border():
    img = Image.new("RGB", (40, 20), (255, 0, 0))
    fitted = fit_image(img, (100, 100), fit_mode="center")
    assert fitted.size == (100, 100)
    # Native 40x20 picture centered at (30, 40).
    assert fitted.getpixel((30, 40)) == (255, 0, 0)
    assert fitted.getpixel((50, 50)) == (255, 0, 0)
    assert fitted.getpixel((29, 40)) == (0, 0, 0)
    assert fitted.getpixel((50, 39)) == (0, 0, 0)
    assert fitted.getpixel((69, 59)) == (255, 0, 0)
    assert fitted.getpixel((70, 59)) == (0, 0, 0)
    assert fitted.getpixel((5, 5)) == (0, 0, 0)


def test_fit_image_center_border_follows_bar_style():
    left_red = Image.new("RGB", (20, 10), (255, 0, 0))
    right_blue = Image.new("RGB", (20, 10), (0, 0, 255))
    img = Image.new("RGB", (40, 10))
    img.paste(left_red, (0, 0))
    img.paste(right_blue, (20, 0))
    fitted = fit_image(img, (100, 100), fit_mode="center", bar_color="auto")
    # Average of the two halves becomes the border color.
    assert fitted.getpixel((5, 5)) == (128, 0, 128)
    # The native picture is still visible and unscaled in the middle.
    assert fitted.getpixel((40, 50)) == (255, 0, 0)
    assert fitted.getpixel((60, 50)) == (0, 0, 255)


def test_fit_image_center_crops_wider_picture_to_center_region():
    img = Image.new("RGB", (200, 100))
    img.paste(Image.new("RGB", (100, 100), (255, 0, 0)), (0, 0))
    img.paste(Image.new("RGB", (100, 100), (0, 0, 255)), (100, 0))
    fitted = fit_image(img, (100, 100), fit_mode="center")
    assert fitted.size == (100, 100)
    # Central 100 columns: 50 red, then 50 blue. No border at all.
    assert fitted.getpixel((0, 50)) == (255, 0, 0)
    assert fitted.getpixel((49, 50)) == (255, 0, 0)
    assert fitted.getpixel((50, 50)) == (0, 0, 255)
    assert fitted.getpixel((99, 50)) == (0, 0, 255)


def test_fit_image_center_crops_taller_picture_to_center_region():
    img = Image.new("RGB", (100, 200))
    img.paste(Image.new("RGB", (100, 100), (0, 255, 0)), (0, 0))
    img.paste(Image.new("RGB", (100, 100), (128, 0, 128)), (0, 100))
    fitted = fit_image(img, (100, 100), fit_mode="center")
    assert fitted.getpixel((50, 0)) == (0, 255, 0)
    assert fitted.getpixel((50, 49)) == (0, 255, 0)
    assert fitted.getpixel((50, 50)) == (128, 0, 128)
    assert fitted.getpixel((50, 99)) == (128, 0, 128)


def test_fit_image_center_exact_size_picture_is_unchanged():
    img = Image.new("RGB", (100, 100), (10, 20, 30))
    img.putpixel((0, 0), (200, 100, 50))
    img.putpixel((99, 99), (50, 100, 200))
    fitted = fit_image(img, (100, 100), fit_mode="center")
    assert fitted.tobytes() == img.tobytes()


def test_fit_image_scale_to_fit_upscales_small_picture_to_touch_panel():
    img = Image.new("RGB", (40, 20), (255, 0, 0))
    fitted = fit_image(img, (100, 100), fit_mode="scale_to_fit")
    assert fitted.size == (100, 100)
    # Enlarged to 100x50 (one edge touches the panel), centered at y=25.
    assert fitted.getpixel((50, 50)) == (255, 0, 0)
    assert fitted.getpixel((5, 25)) == (255, 0, 0)
    assert fitted.getpixel((99, 74)) == (255, 0, 0)
    assert fitted.getpixel((5, 24)) == (0, 0, 0)
    assert fitted.getpixel((99, 75)) == (0, 0, 0)
    # fit_bars keeps the same small picture at its native size instead.
    native = fit_image(img, (100, 100), fit_mode="fit_bars")
    assert native.getpixel((5, 50)) == (0, 0, 0)
    assert native.getpixel((30, 40)) == (255, 0, 0)
    assert fitted.tobytes() != native.tobytes()


def test_fit_image_scale_to_fit_downscales_large_picture():
    img = Image.new("RGB", (400, 100), (255, 0, 0))
    fitted = fit_image(img, (100, 100), fit_mode="scale_to_fit")
    assert fitted.size == (100, 100)
    # Scaled to 100x25 and centered vertically at y=37.
    assert fitted.getpixel((50, 37)) == (255, 0, 0)
    assert fitted.getpixel((50, 61)) == (255, 0, 0)
    assert fitted.getpixel((50, 36)) == (0, 0, 0)
    assert fitted.getpixel((50, 62)) == (0, 0, 0)


def test_fit_image_stretch_fills_panel_exactly():
    img = Image.new("RGB", (40, 20), (255, 0, 0))
    fitted = fit_image(img, (100, 100), fit_mode="stretch")
    assert fitted.size == (100, 100)
    assert fitted.getpixel((0, 0)) == (255, 0, 0)
    assert fitted.getpixel((99, 99)) == (255, 0, 0)
    assert (0, 0, 0) not in (fitted.getpixel((1, 1)), fitted.getpixel((98, 98)))


def test_fit_image_scale_and_crop_covers_panel_without_distortion():
    # A centered red 50x50 square on a 200x100 canvas. Center-cropping to
    # 100x100 keeps the square 50px wide; a distorted stretch would squash
    # it to 25px.
    img = Image.new("RGB", (200, 100), (0, 100, 0))
    img.paste(Image.new("RGB", (50, 50), (255, 0, 0)), (75, 25))
    fitted = fit_image(img, (100, 100), fit_mode="scale_and_crop")
    assert fitted.size == (100, 100)
    assert fitted.getpixel((0, 0)) == (0, 100, 0)
    assert fitted.getpixel((99, 99)) == (0, 100, 0)
    middle_row = [fitted.getpixel((x, 50)) for x in range(100)]
    red_run = sum(1 for pixel in middle_row if pixel == (255, 0, 0))
    assert red_run == 50


def test_fit_image_scale_and_blur_matches_blurred_bar_style():
    img = Image.new("RGB", (100, 50))
    img.paste(Image.new("RGB", (50, 50), (240, 20, 20)), (0, 0))
    img.paste(Image.new("RGB", (50, 50), (20, 20, 240)), (50, 0))
    fitted = fit_image(img, (100, 100), fit_mode="scale_and_blur")
    assert fitted.tobytes() == fit_with_black_bars(img, (100, 100), bar_color="blurred").tobytes()


def test_fit_image_rejects_unknown_fit_mode():
    with pytest.raises(ValueError, match="Unsupported display fit mode"):
        fit_image(Image.new("RGB", (10, 10)), (50, 50), fit_mode="tile")


def test_fit_image_rejects_invalid_target_size():
    with pytest.raises(ValueError, match="Invalid target size"):
        fit_image(Image.new("RGB", (10, 10)), (0, 50), fit_mode="stretch")


def test_fit_image_bar_modes_reject_unknown_bar_style():
    img = Image.new("RGB", (10, 10), (1, 2, 3))
    for mode in ("fit_bars", "center", "scale_to_fit"):
        with pytest.raises(ValueError, match="Unsupported letterbox bar style"):
            fit_image(img, (50, 50), fit_mode=mode, bar_color="rainbow")
    # Barless modes ignore the bar style entirely.
    assert fit_image(img, (50, 50), fit_mode="stretch", bar_color="rainbow").size == (50, 50)
    assert fit_image(img, (50, 50), fit_mode="scale_and_crop", bar_color="rainbow").size == (50, 50)
    assert fit_image(img, (50, 50), fit_mode="scale_and_blur", bar_color="rainbow").size == (50, 50)


def test_fit_image_handles_one_pixel_picture_in_every_mode():
    img = Image.new("RGB", (1, 1), (9, 8, 7))
    # Modes that scale the picture up cover the panel center; thumbnail-
    # based modes keep the single pixel at ((64-1)//2, (48-1)//2).
    for mode in ("scale_to_fit", "stretch", "scale_and_crop"):
        fitted = fit_image(img, (64, 48), fit_mode=mode)
        assert fitted.size == (64, 48)
        assert fitted.getpixel((32, 24)) == (9, 8, 7)
    for mode in ("fit_bars", "center", "scale_and_blur"):
        fitted = fit_image(img, (64, 48), fit_mode=mode)
        assert fitted.size == (64, 48)
        assert fitted.getpixel((31, 23)) == (9, 8, 7)


def test_compose_per_monitor_applies_profile_fit_mode(tmp_path: Path):
    picture = tmp_path / "wide.png"
    wide = Image.new("RGB", (200, 100))
    wide.paste(Image.new("RGB", (100, 100), (255, 0, 0)), (0, 0))
    wide.paste(Image.new("RGB", (100, 100), (0, 0, 255)), (100, 0))
    wide.save(picture)
    monitors = [Monitor("A", 100, 100, 0, 0)]
    # Default: fit-with-bars scales the 200x100 picture to 100x50 with black bars.
    default_out = compose_per_monitor(monitors, {"A": str(picture)}, tmp_path / "default.png")
    default = Image.open(default_out)
    assert default.getpixel((5, 5)) == (0, 0, 0)
    # Stretch: the whole panel is covered.
    stretch_out = compose_per_monitor(
        monitors, {"A": str(picture)}, tmp_path / "stretch.png", fit_mode="stretch"
    )
    stretch = Image.open(stretch_out)
    assert stretch.getpixel((5, 5)) == (255, 0, 0)
    assert stretch.getpixel((99, 99)) == (0, 0, 255)
    # Center: the 200-wide picture shows its central 100 columns (50 red, 50 blue).
    center_out = compose_per_monitor(
        monitors, {"A": str(picture)}, tmp_path / "center.png", fit_mode="center"
    )
    center = Image.open(center_out)
    assert center.getpixel((0, 50)) == (255, 0, 0)
    assert center.getpixel((99, 50)) == (0, 0, 255)


def test_compose_span_applies_profile_fit_mode(tmp_path: Path):
    picture = tmp_path / "tall.png"
    Image.new("RGB", (50, 200), (0, 255, 0)).save(picture)
    monitors = [Monitor("A", 100, 100, 0, 0)]
    crop_out = compose_span(monitors, str(picture), tmp_path / "crop.png", fit_mode="scale_and_crop")
    crop = Image.open(crop_out)
    assert crop.size == (100, 100)
    assert crop.getpixel((0, 0)) == (0, 255, 0)
    assert crop.getpixel((99, 99)) == (0, 255, 0)
    assert (0, 0, 0) not in {crop.getpixel((0, 50)), crop.getpixel((50, 0)), crop.getpixel((50, 99))}


def test_compose_montage_applies_fit_mode_to_cells(tmp_path: Path):
    picture = tmp_path / "small.png"
    Image.new("RGB", (40, 20), (255, 0, 0)).save(picture)
    monitors = [Monitor("A", 100, 100, 0, 0)]
    by_monitor = {"A": [str(picture)] * 4}
    # Default cells fit the small picture onto black bars: panel corners are black.
    default_out = compose_montage(monitors, by_monitor, tmp_path / "default.png")
    default = Image.open(default_out)
    assert default.getpixel((0, 0)) == (0, 0, 0)
    # Center cells keep the native picture on a black border: cell (25,25) is
    # inside the 50x50 top-left cell, whose 40x20 picture occupies (5,15)-(45,35).
    center_out = compose_montage(monitors, by_monitor, tmp_path / "center.png", fit_mode="center")
    center = Image.open(center_out)
    assert center.getpixel((25, 25)) == (255, 0, 0)
    assert center.getpixel((0, 0)) == (0, 0, 0)
    # Stretch cells cover their cell fully.
    stretch_out = compose_montage(monitors, by_monitor, tmp_path / "stretch.png", fit_mode="stretch")
    stretch = Image.open(stretch_out)
    assert stretch.getpixel((0, 0)) == (255, 0, 0)
    assert stretch.getpixel((49, 49)) == (255, 0, 0)


def test_compose_span_reports_corrupt_source_as_decode_error(tmp_path: Path):
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"definitely not a PNG")
    with pytest.raises(images_module.ImageDecodeError) as excinfo:
        compose_span([Monitor("A", 100, 100, 0, 0)], str(corrupt), tmp_path / "out.png")
    assert excinfo.value.image_path == str(corrupt)
    assert not (tmp_path / "out.png").exists()


def test_compose_span_reports_truncated_image_as_decode_error(tmp_path: Path):
    source = tmp_path / "source.png"
    Image.new("RGB", (60, 40), (10, 20, 30)).save(source)
    data = source.read_bytes()
    truncated = tmp_path / "truncated.png"
    truncated.write_bytes(data[: len(data) // 2])
    with pytest.raises(images_module.ImageDecodeError) as excinfo:
        compose_span([Monitor("A", 100, 100, 0, 0)], str(truncated), tmp_path / "out.png")
    assert excinfo.value.image_path == str(truncated)


def test_compose_per_monitor_reports_corrupt_source_as_decode_error(tmp_path: Path):
    healthy = tmp_path / "ok.png"
    Image.new("RGB", (80, 60), (1, 2, 3)).save(healthy)
    corrupt = tmp_path / "bad.png"
    corrupt.write_bytes(b"not image bytes at all")
    with pytest.raises(images_module.ImageDecodeError) as excinfo:
        compose_per_monitor(
            [Monitor("A", 100, 100, 0, 0), Monitor("B", 100, 100, 100, 0)],
            {"A": str(healthy), "B": str(corrupt)},
            tmp_path / "out.png",
        )
    assert excinfo.value.image_path == str(corrupt)
    assert not (tmp_path / "out.png").exists()


def test_compose_montage_reports_corrupt_source_as_decode_error(tmp_path: Path):
    healthy = tmp_path / "ok.png"
    Image.new("RGB", (80, 60), (1, 2, 3)).save(healthy)
    corrupt = tmp_path / "bad.png"
    corrupt.write_bytes(b"garbage bytes")
    with pytest.raises(images_module.ImageDecodeError) as excinfo:
        compose_montage(
            [Monitor("A", 200, 120, 0, 0)],
            {"A": [str(healthy), str(corrupt), str(healthy), str(healthy)]},
            tmp_path / "out.png",
        )
    assert excinfo.value.image_path == str(corrupt)
    assert not (tmp_path / "out.png").exists()


def test_scan_images_recursive(tmp_path: Path):
    nested = tmp_path / "nested"
    nested.mkdir()
    (tmp_path / "a.jpg").write_bytes(b"not-real-but-extension-counts")
    (nested / "b.png").write_bytes(b"not-real-but-extension-counts")
    assert len(scan_images([str(tmp_path)], recursive=False)) == 1
    assert len(scan_images([str(tmp_path)], recursive=True)) == 2


def test_scan_images_accepts_an_individual_picture_source(tmp_path: Path):
    picture = tmp_path / "individual.PNG"
    picture.write_bytes(b"extension is sufficient for discovery")

    assert scan_images([str(picture)], recursive=False) == [str(picture.resolve())]


def test_image_min_dimension_reports_smallest_side(tmp_path: Path):
    landscape = tmp_path / "landscape.png"
    Image.new("RGB", (120, 80), (10, 20, 30)).save(landscape)
    portrait = tmp_path / "portrait.png"
    Image.new("RGB", (80, 120), (30, 20, 10)).save(portrait)

    assert image_min_dimension(landscape) == 80
    assert image_min_dimension(portrait) == 80


def test_image_min_dimension_returns_none_for_unreadable_sources(tmp_path: Path):
    missing = tmp_path / "missing.png"
    garbage = tmp_path / "garbage.png"
    garbage.write_bytes(b"not a decodable image")

    assert image_min_dimension(missing) is None
    assert image_min_dimension(garbage) is None


def test_image_orientation_classifies_by_header_dimensions(tmp_path: Path):
    landscape = tmp_path / "landscape.png"
    Image.new("RGB", (120, 80), (10, 20, 30)).save(landscape)
    portrait = tmp_path / "portrait.png"
    Image.new("RGB", (80, 120), (30, 20, 10)).save(portrait)
    square = tmp_path / "square.png"
    Image.new("RGB", (90, 90), (1, 1, 1)).save(square)

    assert image_orientation(landscape) == "landscape"
    assert image_orientation(portrait) == "portrait"
    assert image_orientation(square) == "square"


def test_image_orientation_returns_unknown_for_unreadable_sources(tmp_path: Path):
    missing = tmp_path / "missing.png"
    garbage = tmp_path / "garbage.png"
    garbage.write_bytes(b"not a decodable image")

    assert image_orientation(missing) == "unknown"
    assert image_orientation(garbage) == "unknown"


def test_meets_min_image_size_is_disabled_at_zero_and_excludes_small_pictures(tmp_path: Path):
    small = tmp_path / "small.png"
    Image.new("RGB", (60, 40), (1, 2, 3)).save(small)
    garbage = tmp_path / "garbage.png"
    garbage.write_bytes(b"not a decodable image")

    assert meets_min_image_size(small, 0) is True
    assert meets_min_image_size(garbage, 0) is True
    assert meets_min_image_size(small, 40) is True
    assert meets_min_image_size(small, 41) is False
    assert meets_min_image_size(garbage, 1) is False


def test_scan_images_filters_by_smallest_side(tmp_path: Path):
    nested = tmp_path / "nested"
    nested.mkdir()
    small = tmp_path / "small.png"
    Image.new("RGB", (90, 50), (1, 2, 3)).save(small)
    big = nested / "big.png"
    Image.new("RGB", (300, 200), (3, 2, 1)).save(big)
    (tmp_path / "notes.txt").write_text("not an image")

    assert len(scan_images([str(tmp_path)], recursive=True)) == 2
    assert scan_images([str(tmp_path)], recursive=True, min_image_size=100) == [str(big.resolve())]
    assert scan_images([str(small)], recursive=True, min_image_size=100) == []
    assert scan_images([str(small)], recursive=True, min_image_size=50) == [str(small.resolve())]


def test_scan_images_ignores_hidden_files_and_folders(tmp_path: Path):
    hidden = tmp_path / ".hidden"
    hidden.mkdir()
    visible = tmp_path / "visible.png"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(visible)
    hidden_file = tmp_path / ".hidden-file.png"
    Image.new("RGB", (40, 30), (3, 2, 1)).save(hidden_file)
    hidden_nested = hidden / "nested.png"
    Image.new("RGB", (40, 30), (2, 1, 3)).save(hidden_nested)

    default = scan_images([str(tmp_path)], recursive=True)
    assert sorted(default) == sorted(
        [str(visible.resolve()), str(hidden_file.resolve()), str(hidden_nested.resolve())]
    )

    filtered = scan_images([str(tmp_path)], recursive=True, ignore_hidden=True)
    assert filtered == [str(visible.resolve())]

    # An explicitly configured individual picture stays in rotation even when hidden.
    assert scan_images([str(hidden_file)], recursive=True, ignore_hidden=True) == [
        str(hidden_file.resolve())
    ]


def test_scan_images_nonrecursive_ignores_hidden_files(tmp_path: Path):
    visible = tmp_path / "visible.png"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(visible)
    hidden = tmp_path / ".hidden.png"
    Image.new("RGB", (40, 30), (3, 2, 1)).save(hidden)

    default = scan_images([str(tmp_path)], recursive=False)
    assert sorted(default) == sorted([str(visible.resolve()), str(hidden.resolve())])
    assert scan_images([str(tmp_path)], recursive=False, ignore_hidden=True) == [
        str(visible.resolve())
    ]


def test_name_matches_ignore_patterns():
    assert name_matches_ignore_patterns("photo.jpg", []) is False
    assert name_matches_ignore_patterns("thumb-1.jpg", ["thumb*.jpg"]) is True
    # Matching is case-insensitive on both the name and the pattern.
    assert name_matches_ignore_patterns("Thumb-1.JPG", ["thumb*.jpg"]) is True
    assert name_matches_ignore_patterns("thumb-1.jpg", ["THUMB*.JPG"]) is True
    assert name_matches_ignore_patterns("photo.jpg", ["banner*.png"]) is False
    # Patterns match the file name only, never the directory portion.
    assert name_matches_ignore_patterns("a/b/c/photo.jpg", ["c/photo.jpg"]) is False
    assert name_matches_ignore_patterns("a/b/c/photo.jpg", ["photo.jpg"]) is True
    # Multiple patterns: any match wins; blank patterns are ignored.
    assert name_matches_ignore_patterns("photo.jpg", ["thumb*", "photo.jpg"]) is True
    assert name_matches_ignore_patterns("photo.jpg", ["  ", "thumb*"]) is False
    # Path objects and surrounding whitespace are handled.
    assert name_matches_ignore_patterns(Path("x/Thumb-1.jpg"), ["  thumb*  "]) is True


def test_scan_images_ignores_name_patterns(tmp_path: Path):
    visible = tmp_path / "photo.jpg"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(visible)
    thumb = tmp_path / "thumb-1.jpg"
    Image.new("RGB", (40, 30), (2, 1, 3)).save(thumb)
    nested = tmp_path / "nested"
    nested.mkdir()
    banner = nested / "Banner-2.png"
    Image.new("RGB", (40, 30), (3, 2, 1)).save(banner)

    default = scan_images([str(tmp_path)], recursive=True)
    assert sorted(default) == sorted(
        [str(visible.resolve()), str(thumb.resolve()), str(banner.resolve())]
    )

    filtered = scan_images([str(tmp_path)], recursive=True, ignore_patterns=["thumb*", "banner*.png"])
    assert filtered == [str(visible.resolve())]

    # An explicitly configured individual picture stays in rotation even when matched.
    assert scan_images([str(thumb)], recursive=True, ignore_patterns=["thumb*"]) == [
        str(thumb.resolve())
    ]


def test_scan_images_nonrecursive_ignores_name_patterns(tmp_path: Path):
    visible = tmp_path / "photo.jpg"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(visible)
    thumb = tmp_path / "thumb-1.jpg"
    Image.new("RGB", (40, 30), (3, 2, 1)).save(thumb)

    assert scan_images([str(tmp_path)], recursive=False, ignore_patterns=["thumb*"]) == [
        str(visible.resolve())
    ]


def test_normalize_excluded_path_requires_absolute_after_expansion():
    assert normalize_excluded_path("/a/b") == "/a/b"
    assert normalize_excluded_path("/a/./b/../c") == "/a/c"
    assert normalize_excluded_path("/a/b/") == "/a/b"
    home = os.path.expanduser("~")
    assert normalize_excluded_path("~/Pictures") == os.path.join(home, "Pictures")
    # Empty, whitespace, control characters, and relative entries are unusable.
    assert normalize_excluded_path("") == ""
    assert normalize_excluded_path("   ") == ""
    assert normalize_excluded_path("photos/sunsets") == ""
    assert normalize_excluded_path("/a\nb") == ""
    assert normalize_excluded_path("/a\tb") == ""


def test_normalized_excluded_paths_drops_invalid_and_dedupes():
    home = os.path.expanduser("~")
    result = normalized_excluded_paths(
        ["/a/b", "/a/b", "/a", "relative", "", "~/Pictures", None, "/a/"]
    )
    assert result == tuple(sorted({"/a/b", "/a", os.path.join(home, "Pictures")}))
    assert normalized_excluded_paths(()) == ()
    assert normalized_excluded_paths(None) == ()


def test_path_is_excluded_matches_folder_trees_and_exact_files():
    # A folder entry covers the folder itself and everything under it.
    assert path_is_excluded("/photos/sunsets", ("/photos/sunsets",))
    assert path_is_excluded("/photos/sunsets/a.jpg", ("/photos/sunsets",))
    assert path_is_excluded("/photos/sunsets/deep/a.jpg", ("/photos/sunsets",))
    # Sibling paths with the same prefix are not excluded.
    assert not path_is_excluded("/photos/sunsetsX/a.jpg", ("/photos/sunsets",))
    # A file entry covers exactly that file.
    assert path_is_excluded("/photos/a.jpg", ("/photos/a.jpg",))
    assert not path_is_excluded("/photos/a.jpg.png", ("/photos/a.jpg",))
    assert not path_is_excluded("/photos/a.jpg", ())


def test_scan_images_excludes_folders_and_files(tmp_path: Path):
    kept = tmp_path / "kept.jpg"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(kept)
    excluded_folder = tmp_path / "excluded"
    excluded_folder.mkdir()
    hidden_inside = excluded_folder / "secret.png"
    Image.new("RGB", (40, 30), (2, 1, 3)).save(hidden_inside)
    single = tmp_path / "single.png"
    Image.new("RGB", (40, 30), (3, 2, 1)).save(single)

    default = scan_images([str(tmp_path)], recursive=True)
    assert len(default) == 3

    # Excluding a folder removes the folder and everything under it.
    assert scan_images([str(tmp_path)], recursive=True, excluded_paths=[str(excluded_folder)]) == [
        str(kept.resolve()),
        str(single.resolve()),
    ]
    # Excluding a file removes only that file.
    assert scan_images([str(tmp_path)], recursive=True, excluded_paths=[str(single)]) == sorted(
        [str(kept.resolve()), str(hidden_inside.resolve())]
    )
    # An exclusion matching a non-existent path changes nothing.
    assert scan_images([str(tmp_path)], recursive=True, excluded_paths=[str(tmp_path / "nope")]) == default
    # Excluding the scan root itself empties the scan.
    assert scan_images([str(tmp_path)], recursive=True, excluded_paths=[str(tmp_path)]) == []
    # Exclusion wins even for an explicitly configured individual picture source.
    assert scan_images([str(single)], recursive=True, excluded_paths=[str(single)]) == []
    # Non-matching entries and invalid entries are dropped rather than raised on.
    assert scan_images([str(tmp_path)], recursive=True, excluded_paths=["relative", ""]) == default


def test_normalize_image_types_canonicalize_and_drop_unsupported():
    assert normalize_image_types(None) == frozenset()
    assert normalize_image_types([]) == frozenset()
    assert normalize_image_types(["  ", ""]) == frozenset()
    # Case and leading dots are accepted; duplicates collapse.
    assert normalize_image_types(["JPG", ".png", "WEBP", "jpg"]) == {".jpg", ".png", ".webp"}
    # Unsupported tokens are dropped rather than widened.
    assert normalize_image_types(["jpg", "doc", ".pdf"]) == {".jpg"}


def test_scan_images_filters_image_types(tmp_path: Path):
    photo = tmp_path / "photo.jpg"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(photo)
    drawing = tmp_path / "drawing.png"
    Image.new("RGB", (40, 30), (2, 1, 3)).save(drawing)
    nested = tmp_path / "nested"
    nested.mkdir()
    scan = nested / "scan.png"
    Image.new("RGB", (40, 30), (3, 2, 1)).save(scan)

    default = scan_images([str(tmp_path)], recursive=True)
    assert sorted(default) == sorted(
        [str(photo.resolve()), str(drawing.resolve()), str(scan.resolve())]
    )

    filtered = scan_images([str(tmp_path)], recursive=True, image_types=["png"])
    assert filtered == sorted([str(drawing.resolve()), str(scan.resolve())])

    # Case and leading dots are accepted.
    assert scan_images([str(tmp_path)], recursive=True, image_types=[".JPG"]) == [str(photo.resolve())]

    # An explicitly configured individual picture respects the type filter.
    assert scan_images([str(drawing)], recursive=True, image_types=["jpg"]) == []
    assert scan_images([str(drawing)], recursive=True, image_types=["png"]) == [str(drawing.resolve())]


def test_scan_images_nonrecursive_filters_image_types(tmp_path: Path):
    photo = tmp_path / "photo.jpg"
    Image.new("RGB", (40, 30), (1, 2, 3)).save(photo)
    drawing = tmp_path / "drawing.png"
    Image.new("RGB", (40, 30), (3, 2, 1)).save(drawing)

    assert scan_images([str(tmp_path)], recursive=False, image_types=["jpg"]) == [str(photo.resolve())]


def test_is_usable_image_rejects_files_pillow_cannot_decode(tmp_path: Path):
    valid = tmp_path / "valid.png"
    broken = tmp_path / "broken.jpg"
    Image.new("RGB", (20, 10), (12, 34, 56)).save(valid)
    broken.write_bytes(b"not a decodable image")

    assert is_usable_image(valid) is True
    assert is_usable_image(broken) is False


def test_is_usable_image_verifies_container_without_loading_pixels(monkeypatch):
    calls = []

    class ProbeImage:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def verify(self):
            calls.append("verify")

        def load(self):
            raise AssertionError("validation decoded pixels before composition")

    monkeypatch.setattr(images_module.Image, "open", lambda _path: ProbeImage())

    assert is_usable_image("candidate.jpg") is True
    assert calls == ["verify"]


def test_apply_grayscale_effect_removes_color_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    Image.new("RGB", (8, 6), (200, 40, 10)).save(path)

    assert apply_effect(path, "grayscale") == path

    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.getchannel("R").tobytes() == processed.getchannel("G").tobytes()
        assert processed.getchannel("G").tobytes() == processed.getchannel("B").tobytes()


def test_apply_desaturate_effect_halves_color_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    source = Image.new("RGB", (2, 1))
    source.putpixel((0, 0), (200, 40, 10))
    source.putpixel((1, 0), (10, 100, 250))
    before = source.tobytes()
    source.save(path)

    assert apply_effect(path, "desaturate") == path

    assert source.tobytes() == before
    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == source.size
        assert processed.getpixel((0, 0)) == (142, 62, 47)
        assert processed.getpixel((1, 0)) == (50, 95, 170)
    assert list(tmp_path.glob(f".{path.name}.*.tmp")) == []


def test_apply_saturate_effect_boosts_color_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    source = Image.new("RGB", (3, 1))
    source.putpixel((0, 0), (200, 40, 10))
    source.putpixel((1, 0), (10, 100, 250))
    source.putpixel((2, 0), (128, 128, 128))
    before = source.tobytes()
    source.save(path)

    assert apply_effect(path, "saturate") == path

    assert source.tobytes() == before
    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == source.size
        assert processed.getpixel((0, 0)) == (255, 18, 0)
        assert processed.getpixel((1, 0)) == (0, 105, 255)
        assert processed.getpixel((2, 0)) == (128, 128, 128)
    assert list(tmp_path.glob(f".{path.name}.*.tmp")) == []


def _assert_pixel_within_tolerance(
    image: Image.Image, coord: tuple[int, int], expected: tuple[int, int, int], tolerance: int = 1
) -> None:
    # Pillow's ImageEnhance LUT rounding shifts individual channels by one
    # count between releases (13.0.0 vs 13.1.0), so pin the values with a
    # one-count tolerance instead of exact bytes.
    got = image.getpixel(coord)
    assert isinstance(got, tuple), got
    assert all(abs(g - e) <= tolerance for g, e in zip(got, expected)), (got, expected)


def test_apply_contrast_effect_deepens_tones_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    source = Image.new("RGB", (3, 1))
    source.putpixel((0, 0), (200, 40, 10))
    source.putpixel((1, 0), (10, 100, 250))
    source.putpixel((2, 0), (128, 128, 128))
    before = source.tobytes()
    source.save(path)

    assert CONTRAST_FACTOR == 1.25
    assert apply_effect(path, "contrast") == path

    assert source.tobytes() == before
    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == source.size
        _assert_pixel_within_tolerance(processed, (0, 0), (224, 24, 0))
        _assert_pixel_within_tolerance(processed, (1, 0), (0, 99, 255))
        _assert_pixel_within_tolerance(processed, (2, 0), (134, 134, 134))
    assert list(tmp_path.glob(f".{path.name}.*.tmp")) == []


def test_apply_brighten_effect_lifts_pixels_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    source = Image.new("RGB", (3, 1))
    source.putpixel((0, 0), (200, 40, 10))
    source.putpixel((1, 0), (10, 100, 250))
    source.putpixel((2, 0), (128, 128, 128))
    before = source.tobytes()
    source.save(path)

    assert BRIGHTNESS_FACTOR == 1.15
    assert apply_effect(path, "brighten") == path

    assert source.tobytes() == before
    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == source.size
        _assert_pixel_within_tolerance(processed, (0, 0), (230, 46, 11))
        _assert_pixel_within_tolerance(processed, (1, 0), (11, 115, 255))
        _assert_pixel_within_tolerance(processed, (2, 0), (147, 147, 147))
    assert list(tmp_path.glob(f".{path.name}.*.tmp")) == []


def test_apply_darken_effect_reduces_pixels_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    source = Image.new("RGB", (3, 1))
    source.putpixel((0, 0), (200, 40, 10))
    source.putpixel((1, 0), (10, 100, 250))
    source.putpixel((2, 0), (128, 128, 128))
    before = source.tobytes()
    source.save(path)

    assert DARKEN_FACTOR == 0.85
    assert apply_effect(path, "darken") == path

    assert source.tobytes() == before
    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == source.size
        _assert_pixel_within_tolerance(processed, (0, 0), (170, 34, 8))
        _assert_pixel_within_tolerance(processed, (1, 0), (8, 85, 212))
        _assert_pixel_within_tolerance(processed, (2, 0), (108, 108, 108))
    assert list(tmp_path.glob(f".{path.name}.*.tmp")) == []


def test_apply_random_effect_selects_darken_from_concrete_pool(tmp_path: Path):
    class DarkenRandom(random.Random):
        def choice(self, seq):
            expected = (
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
            concrete = tuple(seq[index] for index in range(len(seq)))
            assert concrete == expected
            assert concrete == RANDOM_EFFECT_CHOICES
            assert len(concrete) == len(set(concrete))
            assert {"none", "random"}.isdisjoint(concrete)
            return "darken"

    path = tmp_path / "random.png"
    expected_path = tmp_path / "expected.png"
    source = Image.new("RGB", (3, 1))
    source.putpixel((0, 0), (200, 40, 10))
    source.putpixel((1, 0), (10, 100, 250))
    source.putpixel((2, 0), (128, 128, 128))
    before = source.tobytes()
    source.save(path)
    source.save(expected_path)

    assert apply_effect(path, "random", rng=DarkenRandom()) == path
    assert apply_effect(expected_path, "darken") == expected_path

    assert source.tobytes() == before
    assert path.read_bytes() == expected_path.read_bytes()
    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == source.size
        _assert_pixel_within_tolerance(processed, (0, 0), (170, 34, 8))
        _assert_pixel_within_tolerance(processed, (1, 0), (8, 85, 212))
        _assert_pixel_within_tolerance(processed, (2, 0), (108, 108, 108))
    assert list(tmp_path.glob(f".{path.name}.*.tmp")) == []


def test_apply_sepia_effect_adds_warm_tone_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    Image.new("RGB", (8, 6), (200, 40, 10)).save(path)

    assert apply_effect(path, "sepia") == path

    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        pixel = processed.getpixel((0, 0))
        assert isinstance(pixel, tuple)
        red, green, blue = pixel[:3]
        assert red > green > blue


def test_apply_invert_effect_complements_pixels_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "color.png"
    source = Image.new("RGB", (2, 1))
    source.putpixel((0, 0), (0, 64, 255))
    source.putpixel((1, 0), (12, 34, 56))
    before = source.tobytes()
    source.save(path)

    assert apply_effect(path, "invert") == path

    assert source.tobytes() == before
    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == source.size
        assert processed.getpixel((0, 0)) == (255, 191, 0)
        assert processed.getpixel((1, 0)) == (243, 221, 199)
    assert list(tmp_path.glob(f".{path.name}.*.tmp")) == []


def test_apply_blur_effect_softens_sharp_edges_and_preserves_rgb(tmp_path: Path):
    path = tmp_path / "edge.png"
    source = Image.new("RGB", (21, 9), (0, 0, 0))
    for x in range(11, source.width):
        for y in range(source.height):
            source.putpixel((x, y), (255, 255, 255))
    source.save(path)
    before = path.read_bytes()

    assert apply_effect(path, "blur") == path

    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        edge = processed.getpixel((10, 4))
        assert isinstance(edge, tuple)
        assert 0 < edge[0] < 255
        assert edge[0] == edge[1] == edge[2]
    assert path.read_bytes() != before


def test_apply_vignette_effect_darkens_edges_and_preserves_center(tmp_path: Path):
    path = tmp_path / "white.png"
    Image.new("RGB", (41, 41), (255, 255, 255)).save(path)

    assert apply_effect(path, "vignette") == path

    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        center = processed.getpixel((20, 20))
        corner = processed.getpixel((0, 0))
        assert isinstance(center, tuple)
        assert isinstance(corner, tuple)
        assert center[0] > 240
        assert corner[0] < center[0]
        assert corner[0] == corner[1] == corner[2]


def test_three_month_calendar_overlay_is_deterministic_and_highlights_today():
    source = Image.new("RGB", (1200, 700), (80, 120, 160))
    today = date(2026, 7, 19)

    first = add_three_month_calendar(source, today=today)
    second = add_three_month_calendar(source, today=today)

    assert first.mode == "RGB"
    assert first.size == source.size
    assert first.tobytes() == second.tobytes()
    assert first.tobytes() != source.tobytes()
    expected_highlight = CALENDAR_HIGHLIGHT_COLOR[:3]
    colors = first.getcolors(maxcolors=first.width * first.height) or []
    assert expected_highlight in {color for _count, color in colors}


def test_apply_calendar_effect_writes_overlay_to_wallpaper(tmp_path: Path):
    path = tmp_path / "calendar.png"
    Image.new("RGB", (900, 500), (120, 80, 40)).save(path)
    before = path.read_bytes()

    assert apply_effect(path, "calendar") == path

    with Image.open(path) as processed:
        assert processed.mode == "RGB"
        assert processed.size == (900, 500)
        colors = processed.getcolors(maxcolors=processed.width * processed.height) or []
        assert CALENDAR_HIGHLIGHT_COLOR[:3] in {color for _count, color in colors}
    assert path.read_bytes() != before


def test_none_effect_leaves_composite_unchanged(tmp_path: Path):
    path = tmp_path / "color.png"
    Image.new("RGB", (2, 2), (200, 40, 10)).save(path)
    before = path.read_bytes()

    assert apply_effect(path, "none") == path
    assert path.read_bytes() == before


def test_compose_montage_places_four_fitted_images_on_each_monitor(tmp_path: Path):
    colors = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
    paths = []
    for index, color in enumerate(colors):
        path = tmp_path / f"montage-{index}.png"
        Image.new("RGB", (100, 100), color).save(path)
        paths.append(str(path))
    monitors = [Monitor("A", 200, 120, 0, 0)]

    output = compose_montage(monitors, {"A": paths}, tmp_path / "montage.png")

    with Image.open(output) as montage:
        assert montage.size == (200, 120)
        assert montage.getpixel((5, 30)) == (0, 0, 0)
        assert montage.getpixel((50, 30)) == colors[0]
        assert montage.getpixel((150, 30)) == colors[1]
        assert montage.getpixel((50, 90)) == colors[2]
        assert montage.getpixel((150, 90)) == colors[3]


def test_generated_wallpaper_replaces_symlink_without_touching_its_target(tmp_path: Path):
    source = tmp_path / "source.png"
    Image.new("RGB", (30, 20), (220, 40, 10)).save(source)
    unrelated = tmp_path / "unrelated.txt"
    unrelated.write_bytes(b"must remain untouched")
    working = tmp_path / "working"
    working.mkdir()
    output = working / "P-active-1.png"
    output.symlink_to(unrelated)

    result = compose_span([Monitor("A", 60, 40, 0, 0)], str(source), output)

    assert result == output
    assert not output.is_symlink()
    assert output.is_file()
    assert unrelated.read_bytes() == b"must remain untouched"
    with Image.open(output) as generated:
        assert generated.size == (60, 40)
    assert list(working.glob(f".{output.name}.*.tmp")) == []


def test_compose_collage_places_five_uncropped_images_on_each_monitor(tmp_path: Path):
    colors = ((230, 40, 50), (40, 200, 80), (50, 90, 230), (230, 190, 40), (180, 50, 210))
    paths = []
    for index, color in enumerate(colors):
        path = tmp_path / f"collage-{index}.png"
        Image.new("RGB", (120, 80), color).save(path)
        paths.append(str(path))
    source_bytes = {path: Path(path).read_bytes() for path in paths}
    monitors = [Monitor("A", 250, 160, 0, 0)]

    output = compose_collage(monitors, {"A": paths}, tmp_path / "collage.png")
    repeated = compose_collage(monitors, {"A": paths}, tmp_path / "collage-repeated.png")

    assert output.read_bytes() == repeated.read_bytes()
    assert {path: Path(path).read_bytes() for path in paths} == source_bytes
    with Image.open(output) as collage:
        assert collage.mode == "RGB"
        assert collage.size == (250, 160)
        rendered_colors = {
            color
            for _count, color in collage.getcolors(maxcolors=collage.width * collage.height) or []
            if isinstance(color, tuple) and len(color) == 3
        }
        assert set(colors).issubset(rendered_colors)
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []


def _assert_cells_tile_panel(width: int, height: int, cells: tuple) -> None:
    """Cells must be inside the panel, pairwise non-overlapping, and full-coverage."""
    assert len(cells) > 0
    total_area = 0
    for left, top, right, bottom in cells:
        assert 0 <= left < right <= width
        assert 0 <= top < bottom <= height
        total_area += (right - left) * (bottom - top)
    for first_index, first in enumerate(cells):
        for second in cells[first_index + 1 :]:
            overlap_x = min(first[2], second[2]) - max(first[0], second[0])
            overlap_y = min(first[3], second[3]) - max(first[1], second[1])
            assert overlap_x <= 0 or overlap_y <= 0, (first, second)
    assert total_area == width * height


def test_collage_cell_layouts_tile_the_panel_for_each_supported_count():
    for count in range(COLLAGE_COUNT_MIN, COLLAGE_COUNT_MAX + 1):
        cells = _collage_cells(1000, 600, count)
        assert len(cells) == count
        _assert_cells_tile_panel(1000, 600, cells)
        # Odd geometries must not create degenerate cells either.
        for width, height in ((250, 160), (300, 201), (1280, 720), (100, 50), (1600, 400), (400, 1600)):
            sized_cells = _collage_cells(width, height, count)
            assert len(sized_cells) == count
            _assert_cells_tile_panel(width, height, sized_cells)
            # The layout must be a pure function of the panel size and count.
            assert sized_cells == _collage_cells(width, height, count)


def test_collage_grid_seven_uses_full_rows_with_a_remainder_last_row():
    # 16:9 panel with 7 pictures: one full row of 4 cells plus a last row
    # of 3 cells that still spans the whole panel width.
    cells = _collage_cells(1920, 1080, 7)
    assert len(cells) == 7
    first_row = [cell for cell in cells if cell[1] == 0]
    last_row = [cell for cell in cells if cell[1] != 0]
    assert len(first_row) == 4
    assert len(last_row) == 3
    assert min(cell[0] for cell in last_row) == 0
    assert max(cell[2] for cell in last_row) == 1920


def test_collage_count_five_preserves_the_classic_asymmetric_mosaic():
    # 250x160: main_x=round(250*0.60)=150, left_y=round(160*0.62)=99,
    # right_y=round(160*0.42)=67, lower_left_x=150//2=75.
    cells = _collage_cells(250, 160, 5)
    assert cells == (
        (0, 0, 150, 99),
        (0, 99, 75, 160),
        (75, 99, 150, 160),
        (150, 0, 250, 67),
        (150, 67, 250, 160),
    )


def test_compose_collage_counts_render_every_picture(tmp_path: Path):
    monitors = [Monitor("A", 250, 160, 0, 0)]
    for count in range(COLLAGE_COUNT_MIN, COLLAGE_COUNT_MAX + 1):
        # Golden-angle hue steps keep every one of up to 40 source colors
        # distinct from each other and from the black letterbox bars.
        colors = [
            tuple(int(channel * 255) for channel in colorsys.hsv_to_rgb(((index * 137.508) % 360.0) / 360.0, 0.8, 0.95))
            for index in range(count)
        ]
        paths = []
        for index, color in enumerate(colors):
            path = tmp_path / f"collage-count-{count}-{index}.png"
            Image.new("RGB", (120, 80), color).save(path)
            paths.append(str(path))
        output = compose_collage(monitors, {"A": paths}, tmp_path / f"collage-count-{count}.png", count=count)
        with Image.open(output) as collage:
            assert collage.size == (250, 160)
            rendered_colors = {
                color
                for _count, color in collage.getcolors(maxcolors=collage.width * collage.height) or []
                if isinstance(color, tuple) and len(color) == 3
            }
            assert set(colors).issubset(rendered_colors)


def test_collage_tile_preserves_source_edges_and_fits_ultrawide_cells(tmp_path: Path):
    source = Image.new("RGB", (120, 80), (90, 90, 90))
    marker_colors = ((250, 20, 20), (20, 250, 20), (20, 20, 250), (250, 220, 20))
    marker_boxes = ((0, 0, 11, 11), (108, 0, 119, 11), (0, 68, 11, 79), (108, 68, 119, 79))
    for color, (left, top, right, bottom) in zip(marker_colors, marker_boxes):
        for x in range(left, right + 1):
            for y in range(top, bottom + 1):
                source.putpixel((x, y), color)
    path = tmp_path / "collage-edge-markers.png"
    source.save(path)

    standard = _collage_tile(str(path), (240, 160), bar_color="black")
    standard_colors = {
        color for _count, color in standard.getcolors(maxcolors=standard.width * standard.height) or []
    }
    assert set(marker_colors).issubset(standard_colors)

    ultrawide = _collage_tile(str(path), (1920, 540), bar_color="black")
    assert ultrawide.size == (1920, 540)
    ultrawide_colors = {
        color for _count, color in ultrawide.getcolors(maxcolors=ultrawide.width * ultrawide.height) or []
    }
    assert set(marker_colors).issubset(ultrawide_colors)


def test_collage_tile_rejects_pillow_decompression_bomb_warnings(monkeypatch, tmp_path: Path):
    path = tmp_path / "oversized-for-test.png"
    Image.new("RGB", (15, 10), (20, 40, 60)).save(path)
    monkeypatch.setattr(images_module.Image, "MAX_IMAGE_PIXELS", 100)

    with pytest.raises(images_module.ImageDecodeError):
        _collage_tile(str(path), (30, 20), bar_color="black")


def test_compose_postcard_randomizes_bare_uncropped_images_without_frames_or_pins(tmp_path: Path):
    legacy_pin_color = (188, 42, 42)
    colors = ((40, 180, 80), (40, 80, 220), (220, 200, 40), (40, 200, 200))
    paths = []
    for index, color in enumerate(colors):
        path = tmp_path / f"postcard-{index}.png"
        Image.new("RGB", (120, 80), color).save(path)
        paths.append(str(path))
    monitors = [Monitor("A", 240, 160, 0, 0)]

    source_bytes = {path: Path(path).read_bytes() for path in paths}
    output = compose_postcard(monitors, {"A": paths}, tmp_path / "postcard.png", rng=random.Random(13))
    repeated = compose_postcard(
        monitors,
        {"A": paths},
        tmp_path / "postcard-repeated.png",
        rng=random.Random(13),
    )
    moved = compose_postcard(
        monitors,
        {"A": paths},
        tmp_path / "postcard-moved.png",
        rng=random.Random(14),
    )

    assert output.read_bytes() == repeated.read_bytes()
    assert output.read_bytes() != moved.read_bytes()
    assert {path: Path(path).read_bytes() for path in paths} == source_bytes
    with Image.open(output) as postcard:
        assert postcard.mode == "RGB"
        assert postcard.size == (240, 160)
        assert postcard.getpixel((0, 0)) == POSTCARD_BACKGROUND_COLOR
        rendered_colors = {
            color
            for _count, color in postcard.getcolors(maxcolors=postcard.width * postcard.height) or []
            if isinstance(color, tuple) and len(color) == 3
        }
        assert set(colors).issubset(rendered_colors)
        assert legacy_pin_color not in rendered_colors
        assert POLAROID_FRAME_COLOR[:3] not in rendered_colors


def test_corkboard_texture_is_deterministic_non_flat_and_subtle():
    first = _corkboard_texture((240, 160), seed=7)
    repeated = _corkboard_texture((240, 160), seed=7)
    changed_seed = _corkboard_texture((240, 160), seed=8)

    assert first.mode == "RGB"
    assert first.size == (240, 160)
    assert first.tobytes() == repeated.tobytes()
    assert first.tobytes() != changed_seed.tobytes()
    colors = first.getcolors(maxcolors=first.width * first.height)
    assert colors is not None
    assert len(colors) > 20
    means = ImageStat.Stat(first).mean
    assert isinstance(means, list)
    for mean, base in zip(means, POSTCARD_CORKBOARD_COLOR):
        assert abs(mean - base) < 4
    for (low, high), base in zip(first.getextrema(), POSTCARD_CORKBOARD_COLOR):
        assert base - 50 <= low < base
        assert base < high <= base + 24


@pytest.mark.parametrize("style", PROCEDURAL_SURFACES)
def test_procedural_surface_is_deterministic_non_flat_and_subtle(style: str):
    first = _procedural_surface_texture((240, 160), style, seed=7)
    repeated = _procedural_surface_texture((240, 160), style, seed=7)
    changed_seed = _procedural_surface_texture((240, 160), style, seed=8)

    assert first.mode == "RGB"
    assert first.size == (240, 160)
    assert first.tobytes() == repeated.tobytes()
    assert first.tobytes() != changed_seed.tobytes()
    colors = first.getcolors(maxcolors=first.width * first.height)
    assert colors is not None
    assert len(colors) >= 10
    statistics = ImageStat.Stat(first)
    means = statistics.mean
    standard_deviations = statistics.stddev
    assert isinstance(means, list)
    assert isinstance(standard_deviations, list)
    assert min(standard_deviations) > 1.25
    for mean, base in zip(means, POSTCARD_BACKGROUND_COLORS[style]):
        assert abs(mean - base) < 6


@pytest.mark.parametrize("style", PROCEDURAL_SURFACES)
@pytest.mark.parametrize("size", [(1, 1), (17, 9), (241, 161)])
def test_procedural_surface_supports_edge_and_odd_sizes(style: str, size: tuple[int, int]):
    first = _procedural_surface_texture(size, style, seed=23)
    repeated = _procedural_surface_texture(size, style, seed=23)

    assert first.mode == "RGB"
    assert first.size == size
    assert first.tobytes() == repeated.tobytes()


def test_procedural_surfaces_are_cross_process_deterministic_across_hash_seeds():
    code = f"""
import hashlib
from mint_background_switcher.images import _procedural_surface_texture
styles = {PROCEDURAL_SURFACES!r}
print('|'.join(hashlib.sha256(_procedural_surface_texture((137, 83), style, seed=29).tobytes()).hexdigest() for style in styles))
"""
    outputs = []
    for hash_seed in ("1", "8675309"):
        environment = dict(os.environ)
        environment["PYTHONHASHSEED"] = hash_seed
        outputs.append(
            subprocess.check_output(
                [sys.executable, "-c", code],
                env=environment,
                text=True,
            ).strip()
        )

    assert outputs[0] == outputs[1]


def test_procedural_surfaces_do_not_consume_global_random_state():
    original_state = random.getstate()
    for style in PROCEDURAL_SURFACES:
        surface = _procedural_surface_texture((137, 83), style, seed=31)
        surface.close()
    assert random.getstate() == original_state


def test_all_procedural_surfaces_have_distinct_pixels():
    rendered = {
        style: _procedural_surface_texture((160, 100), style, seed=7).tobytes()
        for style in PROCEDURAL_SURFACES
    }

    assert len(set(rendered.values())) == len(PROCEDURAL_SURFACES)


def test_procedural_surfaces_retain_material_specific_structure():
    rendered = {
        style: _procedural_surface_texture((600, 320), style, seed=17)
        for style in PROCEDURAL_SURFACES
    }

    def directional_difference(image: Image.Image) -> tuple[float, float]:
        luminance = image.convert("L")
        horizontal = ImageChops.difference(
            luminance.crop((1, 0, image.width, image.height)),
            luminance.crop((0, 0, image.width - 1, image.height)),
        )
        vertical = ImageChops.difference(
            luminance.crop((0, 1, image.width, image.height)),
            luminance.crop((0, 0, image.width, image.height - 1)),
        )
        return ImageStat.Stat(horizontal).mean[0], ImageStat.Stat(vertical).mean[0]

    def count_outliers(style: str, threshold: int) -> int:
        image = rendered[style]
        base = POSTCARD_BACKGROUND_COLORS[style]
        pixels = image.tobytes()
        return sum(
            max(
                abs(pixels[index] - base[0]),
                abs(pixels[index + 1] - base[1]),
                abs(pixels[index + 2] - base[2]),
            )
            >= threshold
            for index in range(0, len(pixels), 3)
        )

    linen_dx, linen_dy = directional_difference(rendered["linen"])
    metal_dx, metal_dy = directional_difference(rendered["brushed metal"])
    slate_dx, slate_dy = directional_difference(rendered["slate"])
    sandstone_dx, sandstone_dy = directional_difference(rendered["sandstone"])

    assert linen_dx > 2.0 and linen_dy > 2.0
    assert 0.8 < linen_dx / linen_dy < 1.25
    assert metal_dy > metal_dx * 10
    assert slate_dy > slate_dx * 1.2
    assert sandstone_dy > sandstone_dx * 1.05
    # The fine-speckle count of the felt surface is sensitive to Pillow's
    # bilinear resampling (1857 on Pillow 13.0.0, 454 on 13.1.0); keep the
    # lower bound loose enough for both while still requiring visible speckle.
    assert 200 < count_outliers("felt", 6) < 5000
    assert 200 < count_outliers("kraft paper", 16) < 2000
    assert 50 < count_outliers("watercolor paper", 10) < 1000
    assert 20 < count_outliers("plaster", 16) < 500
    assert 50 < count_outliers("concrete", 24) < 1000
    assert 600 < count_outliers("terrazzo", 24) < 10000

    for image in rendered.values():
        image.close()


@pytest.mark.parametrize("span", [False, True])
def test_postcard_corkboard_background_textures_each_layout(span: bool, tmp_path: Path):
    monitors = [Monitor("A", 120, 80, 0, 0)]

    output = compose_postcard(
        monitors,
        {"A": []},
        tmp_path / f"corkboard-{span}.png",
        span=span,
        background="corkboard",
        rng=random.Random(13),
    )
    repeated = compose_postcard(
        monitors,
        {"A": []},
        tmp_path / f"corkboard-repeated-{span}.png",
        span=span,
        background="corkboard",
        rng=random.Random(99),
    )

    assert output.read_bytes() == repeated.read_bytes()
    with Image.open(output) as postcard:
        colors = postcard.getcolors(maxcolors=postcard.width * postcard.height)
        assert colors is not None
        assert len(colors) > 16


@pytest.mark.parametrize("background", PROCEDURAL_SURFACES)
@pytest.mark.parametrize("span", [False, True])
def test_postcard_procedural_background_textures_each_layout(
    background: str,
    span: bool,
    tmp_path: Path,
):
    monitors = [Monitor("A", 120, 80, 0, 0)]

    output = compose_postcard(
        monitors,
        {"A": []},
        tmp_path / f"surface-{background}-{span}.png",
        span=span,
        background=background,
        rng=random.Random(13),
    )
    repeated = compose_postcard(
        monitors,
        {"A": []},
        tmp_path / f"surface-repeated-{background}-{span}.png",
        span=span,
        background=background,
        rng=random.Random(99),
    )

    assert output.read_bytes() == repeated.read_bytes()
    with Image.open(output) as postcard:
        colors = postcard.getcolors(maxcolors=postcard.width * postcard.height)
        assert colors is not None
        assert len(colors) >= 10


@pytest.mark.parametrize("span", [False, True])
def test_postcard_dark_background_remains_a_solid_fill(span: bool, tmp_path: Path):
    output = compose_postcard(
        [Monitor("A", 120, 80, 0, 0)],
        {"A": []},
        tmp_path / f"dark-{span}.png",
        span=span,
        background="dark",
    )

    with Image.open(output) as postcard:
        assert postcard.getcolors(maxcolors=postcard.width * postcard.height) == [
            (postcard.width * postcard.height, POSTCARD_BACKGROUND_COLOR)
        ]


@pytest.mark.parametrize("background", TEXTURED_BACKGROUNDS)
def test_per_screen_textured_panels_do_not_repeat_the_same_texture(background: str, tmp_path: Path):
    output = compose_postcard(
        [Monitor("A", 120, 80, 0, 0), Monitor("B", 120, 80, 120, 0)],
        {"A": [], "B": []},
        tmp_path / f"two-{background}-panels.png",
        background=background,
    )

    with Image.open(output) as postcard:
        first_panel = postcard.crop((0, 0, 120, 80))
        second_panel = postcard.crop((120, 0, 240, 80))
        assert first_panel.tobytes() != second_panel.tobytes()


@pytest.mark.parametrize("background", TEXTURED_BACKGROUNDS)
@pytest.mark.parametrize("span", [False, True])
@pytest.mark.parametrize("tilt", [False, True])
def test_postcard_textures_do_not_consume_photo_rng_or_change_geometry(
    monkeypatch,
    tmp_path: Path,
    background: str,
    span: bool,
    tilt: bool,
):
    colors = {"a": (244, 21, 37, 255), "b": (18, 67, 241, 255)}

    def fake_postcard_tile(image_path, _cell_size, _angle, *, bar_color, caption):
        assert bar_color == "black"
        assert caption is False
        return Image.new("RGBA", (23, 17), colors[image_path])

    monkeypatch.setattr(images_module, "_postcard_tile", fake_postcard_tile)
    monitors = [Monitor("A", 120, 80, 0, 0), Monitor("B", 100, 80, 120, 0)]
    image_map = {"A": ["a", "b"], "B": ["a", "b"]}

    dark_rng = random.Random(47)
    dark_path = compose_postcard(
        monitors,
        image_map,
        tmp_path / f"dark-geometry-{span}.png",
        background="dark",
        span=span,
        tilt=tilt,
        rng=dark_rng,
    )
    textured_rng = random.Random(47)
    textured_path = compose_postcard(
        monitors,
        image_map,
        tmp_path / f"{background}-geometry-{span}.png",
        background=background,
        span=span,
        tilt=tilt,
        rng=textured_rng,
    )

    assert textured_rng.getstate() == dark_rng.getstate()
    with Image.open(dark_path) as dark, Image.open(textured_path) as textured:
        for color in colors.values():
            rgb = color[:3]
            dark_mask = {
                (x, y)
                for y in range(dark.height)
                for x in range(dark.width)
                if dark.getpixel((x, y)) == rgb
            }
            textured_mask = {
                (x, y)
                for y in range(textured.height)
                for x in range(textured.width)
                if textured.getpixel((x, y)) == rgb
            }
            assert textured_mask == dark_mask


def test_postcard_rejects_unknown_background(tmp_path: Path):
    output = tmp_path / "unknown-background.png"
    output.write_bytes(b"existing output")
    with pytest.raises(ValueError, match="Unsupported Postcard background"):
        compose_postcard(
            [Monitor("A", 120, 80, 0, 0)],
            {"A": []},
            output,
            background="not-a-style",
        )
    assert output.read_bytes() == b"existing output"


@pytest.mark.parametrize("background", ["linen", "terrazzo"])
@pytest.mark.parametrize("span", [False, True])
def test_postcard_textures_preserve_negative_origin_mixed_monitor_bounds(
    background: str,
    span: bool,
    tmp_path: Path,
):
    monitors = [
        Monitor("A", 120, 80, -120, -40),
        Monitor("B", 80, 100, 0, -20),
    ]
    output = compose_postcard(
        monitors,
        {"A": [], "B": []},
        tmp_path / f"mixed-geometry-{background}-{span}.png",
        background=background,
        span=span,
    )

    with Image.open(output) as wallpaper:
        assert wallpaper.mode == "RGB"
        assert wallpaper.size == (200, 120)


def test_postcard_tile_preserves_source_edges_and_fits_ultrawide_cells(tmp_path: Path):
    legacy_pin_color = (188, 42, 42, 255)
    source = Image.new("RGB", (120, 80), (90, 90, 90))
    marker_colors = ((250, 20, 20), (20, 250, 20), (20, 20, 250), (250, 220, 20))
    marker_boxes = ((0, 0, 11, 11), (108, 0, 119, 11), (0, 68, 11, 79), (108, 68, 119, 79))
    for color, (left, top, right, bottom) in zip(marker_colors, marker_boxes):
        for x in range(left, right + 1):
            for y in range(top, bottom + 1):
                source.putpixel((x, y), color)
    path = tmp_path / "edge-markers.png"
    source.save(path)

    straight = _postcard_tile(str(path), (240, 160), 0.0, bar_color="black")
    assert straight.size == (240, 160)
    straight_colors = {color for _count, color in straight.getcolors(maxcolors=straight.width * straight.height) or []}
    assert {(*color, 255) for color in marker_colors}.issubset(straight_colors)
    assert legacy_pin_color not in straight_colors
    assert POLAROID_FRAME_COLOR not in straight_colors

    ultrawide = _postcard_tile(str(path), (1920, 540), -8.0, bar_color="black")
    assert ultrawide.width <= 1920
    assert ultrawide.height <= 540


@pytest.mark.parametrize("span", [False, True])
def test_postcard_tilt_can_be_disabled_for_straight_photos(monkeypatch, tmp_path: Path, span: bool):
    angles = []

    class NoTiltRng(random.Random):
        def __init__(self, x=None):
            super().__init__(x)
            self.position_draws = 0

        def uniform(self, a, b):
            del a, b
            raise AssertionError("straight photos must not generate random angles")

        def randint(self, a, b):
            self.position_draws += 1
            return super().randint(a, b)

    def fake_postcard_tile(image_path, _cell_size, angle, *, bar_color, caption):
        assert image_path in {"a", "b", "c", "d"}
        assert bar_color == "black"
        assert caption is False
        angles.append(angle)
        return Image.new("RGBA", (20, 20), (60, 90, 220, 255))

    monkeypatch.setattr(images_module, "_postcard_tile", fake_postcard_tile)
    monitors = [Monitor("A", 100, 80, 0, 0), Monitor("B", 120, 80, 100, 0)]
    rng = NoTiltRng(17)

    output = compose_postcard(
        monitors,
        {"A": ["a", "b"], "B": ["c", "d"]},
        tmp_path / f"straight-postcard-{span}.png",
        span=span,
        tilt=False,
        rng=rng,
    )

    assert angles == [0.0, 0.0, 0.0, 0.0]
    assert rng.position_draws == 8
    with Image.open(output) as wallpaper:
        assert wallpaper.size == (220, 80)


def test_compose_polaroid_frames_four_uncropped_images_on_each_monitor(tmp_path: Path):
    colors = ((210, 50, 60), (50, 190, 90), (60, 90, 220), (220, 180, 40))
    paths = []
    for index, color in enumerate(colors):
        path = tmp_path / f"polaroid-{index}.png"
        Image.new("RGB", (120, 80), color).save(path)
        paths.append(str(path))
    source_bytes = {path: Path(path).read_bytes() for path in paths}
    monitors = [Monitor("A", 240, 160, 0, 0)]

    output = compose_polaroid(monitors, {"A": paths}, tmp_path / "polaroid.png", rng=random.Random(13))
    repeated = compose_polaroid(
        monitors,
        {"A": paths},
        tmp_path / "polaroid-repeated.png",
        rng=random.Random(13),
    )
    moved = compose_polaroid(monitors, {"A": paths}, tmp_path / "polaroid-moved.png", rng=random.Random(14))

    assert output.read_bytes() == repeated.read_bytes()
    assert output.read_bytes() != moved.read_bytes()
    assert {path: Path(path).read_bytes() for path in paths} == source_bytes
    with Image.open(output) as polaroid:
        assert polaroid.mode == "RGB"
        assert polaroid.size == (240, 160)
        assert polaroid.getpixel((0, 0)) == POLAROID_BACKGROUND_COLOR
        rendered_colors = {
            color
            for _count, color in polaroid.getcolors(maxcolors=polaroid.width * polaroid.height) or []
            if isinstance(color, tuple) and len(color) == 3
        }
        assert set(colors).issubset(rendered_colors)
        assert POLAROID_FRAME_COLOR[:3] in rendered_colors
    assert list(tmp_path.glob(f".{output.name}.*.tmp")) == []


@pytest.mark.parametrize("span", [False, True])
def test_polaroid_tilt_can_be_disabled_for_straight_prints(monkeypatch, tmp_path: Path, span: bool):
    angles = []

    class NoTiltRng(random.Random):
        def __init__(self, x=None):
            super().__init__(x)
            self.position_draws = 0

        def uniform(self, a, b):
            del a, b
            raise AssertionError("straight prints must not generate random angles")

        def randint(self, a, b):
            self.position_draws += 1
            return super().randint(a, b)

    def fake_polaroid_tile(image_path, _cell_size, angle, *, bar_color, caption):
        assert image_path in {"a", "b", "c", "d"}
        assert bar_color == "black"
        assert caption is False
        angles.append(angle)
        return Image.new("RGBA", (20, 20), (248, 246, 238, 255))

    monkeypatch.setattr(images_module, "_polaroid_tile", fake_polaroid_tile)
    monitors = [Monitor("A", 100, 80, 0, 0), Monitor("B", 120, 80, 100, 0)]
    rng = NoTiltRng(17)

    output = compose_polaroid(
        monitors,
        {"A": ["a", "b"], "B": ["c", "d"]},
        tmp_path / f"straight-{span}.png",
        span=span,
        tilt=False,
        rng=rng,
    )

    assert angles == [0.0, 0.0, 0.0, 0.0]
    assert rng.position_draws == 8
    with Image.open(output) as wallpaper:
        assert wallpaper.size == (220, 80)


def test_polaroid_tile_preserves_source_edges_and_fits_ultrawide_cells(tmp_path: Path):
    source = Image.new("RGB", (120, 80), (90, 90, 90))
    marker_colors = ((250, 20, 20), (20, 250, 20), (20, 20, 250), (250, 220, 20))
    marker_boxes = ((0, 0, 11, 11), (108, 0, 119, 11), (0, 68, 11, 79), (108, 68, 119, 79))
    for color, (left, top, right, bottom) in zip(marker_colors, marker_boxes):
        for x in range(left, right + 1):
            for y in range(top, bottom + 1):
                source.putpixel((x, y), color)
    path = tmp_path / "polaroid-edge-markers.png"
    source.save(path)

    straight = _polaroid_tile(str(path), (240, 160), 0.0, bar_color="black")
    straight_colors = {color for _count, color in straight.getcolors(maxcolors=straight.width * straight.height) or []}
    assert {(*color, 255) for color in marker_colors}.issubset(straight_colors)
    assert (0, 0, 0, 255) not in straight_colors

    ultrawide = _polaroid_tile(str(path), (1920, 540), 7.0, bar_color="black")
    assert ultrawide.width <= 1920
    assert ultrawide.height <= 540


def test_random_polaroid_positions_vary_and_keep_cards_fully_visible():
    rng = random.Random(29)
    positions = [_random_card_position((1920, 1080), (640, 480), rng) for _index in range(20)]

    assert len(set(positions)) > 1
    assert all(0 <= x <= 1280 and 0 <= y <= 600 for x, y in positions)


def test_random_spanning_positions_keep_centers_visible_but_allow_clipping():
    rng = random.Random(31)
    positions = [_random_spanning_card_position((1920, 1080), (640, 480), rng) for _index in range(100)]

    assert len(set(positions)) > 1
    assert all(0 <= x + 320 <= 1920 and 0 <= y + 240 <= 1080 for x, y in positions)
    assert any(x < 0 or y < 0 or x + 640 > 1920 or y + 480 > 1080 for x, y in positions)


def test_polaroid_span_allows_outer_clipping_and_monitor_crossing(monkeypatch, tmp_path: Path):
    colors = {"outer": (210, 50, 60, 255), "crossing": (60, 90, 220, 255)}
    positions = iter([(-20, 10), (80, 40)])
    anchor_rects = []

    class FixedRng:
        @staticmethod
        def uniform(_low, _high):
            return 0.0

        @staticmethod
        def shuffle(_items):
            return None

    monkeypatch.setattr(
        images_module,
        "_polaroid_tile",
        lambda image_path, _size, _angle, **_kwargs: Image.new("RGBA", (40, 40), colors[image_path]),
    )

    def fixed_position(*_args, anchor_rect=None, **_kwargs):
        anchor_rects.append(anchor_rect)
        return next(positions)

    monkeypatch.setattr(images_module, "_random_spanning_card_position", fixed_position)
    monitors = [Monitor("A", 100, 100, 0, 0), Monitor("B", 100, 100, 100, 0)]

    output = compose_polaroid(
        monitors,
        {"A": ["outer", "crossing"]},
        tmp_path / "spanning.png",
        span=True,
        rng=FixedRng(),
    )

    with Image.open(output) as wallpaper:
        assert wallpaper.size == (200, 100)
        assert wallpaper.getpixel((0, 20)) == colors["outer"][:3]
        assert wallpaper.getpixel((99, 50)) == colors["crossing"][:3]
        assert wallpaper.getpixel((100, 50)) == colors["crossing"][:3]
    assert anchor_rects == [(0, 0, 100, 100), (100, 0, 100, 100)]


def test_polaroid_span_is_reproducible_with_injected_rng(tmp_path: Path):
    paths = []
    for index, color in enumerate(((210, 50, 60), (50, 190, 90), (60, 90, 220), (220, 180, 40))):
        path = tmp_path / f"span-{index}.png"
        Image.new("RGB", (120 + index * 20, 80 + index * 10), color).save(path)
        paths.append(str(path))
    monitors = [Monitor("A", 240, 160, 0, 0), Monitor("B", 240, 160, 240, 0)]

    first = compose_polaroid(
        monitors,
        {"A": paths},
        tmp_path / "span-first.png",
        span=True,
        rng=random.Random(41),
    )
    repeated = compose_polaroid(
        monitors,
        {"A": paths},
        tmp_path / "span-repeated.png",
        span=True,
        rng=random.Random(41),
    )
    moved = compose_polaroid(
        monitors,
        {"A": paths},
        tmp_path / "span-moved.png",
        span=True,
        rng=random.Random(42),
    )

    assert first.read_bytes() == repeated.read_bytes()
    assert first.read_bytes() != moved.read_bytes()


def test_polaroid_size_setting_measurably_changes_print_size(tmp_path: Path):
    source = tmp_path / "red-square.png"
    Image.new("RGB", (100, 100), (220, 30, 30)).save(source)
    monitors = [Monitor("A", 400, 300, 0, 0)]
    images = {"A": [str(source)]}

    small_path = compose_polaroid(monitors, images, tmp_path / "small.png", size=0.0, rng=random.Random(7))
    large_path = compose_polaroid(monitors, images, tmp_path / "large.png", size=1.0, rng=random.Random(7))

    with Image.open(small_path) as small, Image.open(large_path) as large:
        background = (39, 44, 52)
        small_pixels = small.load()
        large_pixels = large.load()
        assert small_pixels is not None
        assert large_pixels is not None
        small_print_pixels = sum(
            small_pixels[x, y] != background for y in range(small.height) for x in range(small.width)
        )
        large_print_pixels = sum(
            large_pixels[x, y] != background for y in range(large.height) for x in range(large.width)
        )
        assert small.size == large.size == (400, 300)
        assert large_print_pixels > small_print_pixels * 2


@pytest.mark.parametrize(
    ("candidate", "placed", "spacing_px", "overlap_fraction", "expected"),
    [
        # Nothing placed yet: always fine.
        ((200, 200), [], 0, 0.0, True),
        # Non-overlapping: edge distance is the larger axis gap (here 40 px).
        ((340, 0), [(0, 0, 300, 300)], 0, 1.0, True),
        ((340, 0), [(0, 0, 300, 300)], 41, 1.0, False),
        ((340, 0), [(0, 0, 300, 300)], 40, 1.0, True),
        # Touching edges have zero distance: fine without spacing, not with.
        ((300, 0), [(0, 0, 300, 300)], 0, 1.0, True),
        ((300, 0), [(0, 0, 300, 300)], 1, 1.0, False),
        # Partial overlap (100x100 of the 90000 px area): capped by fraction.
        ((200, 200), [(0, 0, 300, 300)], 0, 0.0, False),
        ((200, 200), [(0, 0, 300, 300)], 0, 0.05, False),
        ((200, 200), [(0, 0, 300, 300)], 0, 1.0, True),
        # Full overlap: allowed only at the 1.0 cap (historic behavior).
        ((0, 0), [(0, 0, 300, 300)], 0, 0.99, False),
        ((0, 0), [(0, 0, 300, 300)], 0, 1.0, True),
        # A large print fully engulfing a small placed one: capped by the
        # smaller area, so 100% of the small print is covered.
        ((0, 0), [(0, 0, 100, 100)], 0, 0.99, False),
        ((0, 0), [(0, 0, 100, 100)], 0, 1.0, True),
    ],
)
def test_polaroid_placement_check_enforces_spacing_and_overlap(
    candidate, placed, spacing_px, overlap_fraction, expected
):
    card = (300, 300)
    x, y = candidate
    assert images_module._polaroid_placement_ok(
        x,
        y,
        card,
        placed,
        spacing_px=spacing_px,
        overlap_fraction=overlap_fraction,
    ) is expected


def _fake_scattered(monkeypatch, positions, card_size=(300, 300)):
    """Pin the tile size and the random-position sampler to a fixed sequence."""

    def fake_polaroid_tile(image_path, _cell_size, angle, *, bar_color, caption):
        del image_path, angle, bar_color, caption
        return Image.new("RGBA", card_size, (248, 246, 238, 255))

    drawn = []

    def fake_position(panel_size, _card_size, rng):
        del panel_size, rng
        position = positions[len(drawn) % len(positions)]
        drawn.append(position)
        return position

    monkeypatch.setattr(images_module, "_polaroid_tile", fake_polaroid_tile)
    monkeypatch.setattr(images_module, "_random_card_position", fake_position)
    return drawn


def test_polaroid_overlap_limit_rejects_conflicting_positions(monkeypatch, tmp_path: Path):
    center = (810, 390)  # 300x300 print centered on 1920x1080
    top_left = (0, 0)
    bottom_right = (1620, 780)
    # Five conflicting draws (on top of the first print) then two free corners.
    # Slot 0 goes to print 1, so print 2 sees slots 1-5 before the free corner.
    drawn = _fake_scattered(monkeypatch, [center] * 6 + [top_left, bottom_right])
    monitors = [Monitor("A", 1920, 1080, 0, 0)]

    output = compose_polaroid(
        monitors,
        {"A": ["a", "b"]},
        tmp_path / "polaroid-overlap.png",
        tilt=False,
        overlap=0.0,
        rng=random.Random(3),
    )

    # Print 1 takes the center on its first draw; print 2 rejects the five
    # overlapping draws and settles on the first free corner: 7 draws total.
    assert drawn == [center] * 6 + [top_left]
    with Image.open(output) as wallpaper:
        assert wallpaper.size == (1920, 1080)


def test_polaroid_spacing_rejects_close_non_overlapping_positions(monkeypatch, tmp_path: Path):
    center = (810, 390)
    close_right = (1150, 390)  # 40 px horizontal gap, no overlap
    far_corner = (1620, 780)  # >= 216 px away from the center on both axes
    drawn = _fake_scattered(monkeypatch, [center] * 6 + [close_right, far_corner])
    monitors = [Monitor("A", 1920, 1080, 0, 0)]

    output = compose_polaroid(
        monitors,
        {"A": ["a", "b"]},
        tmp_path / "polaroid-spacing.png",
        tilt=False,
        spacing=0.2,
        overlap=0.0,
        rng=random.Random(3),
    )

    # spacing = 20% of the smaller side = 216 px: print 2 rejects the five
    # overlapping draws AND the 40 px-away draw before taking the far corner,
    # so 8 draws total (a spacing-less check would stop at 7).
    assert drawn == [center] * 6 + [close_right, far_corner]
    with Image.open(output) as wallpaper:
        assert wallpaper.size == (1920, 1080)


def test_polaroid_span_applies_layout_limits(monkeypatch, tmp_path: Path):
    center = (810, 390)
    top_left = (0, 0)
    sequence = [center] * 6 + [top_left]
    drawn = []

    def fake_polaroid_tile(image_path, _cell_size, angle, *, bar_color, caption):
        del image_path, angle, bar_color, caption
        return Image.new("RGBA", (300, 300), (248, 246, 238, 255))

    def counting_spanning(canvas_size, card_size, rng, *, anchor_rect):
        del canvas_size, card_size, rng, anchor_rect
        position = sequence[len(drawn) % len(sequence)]
        drawn.append(position)
        return position

    monkeypatch.setattr(images_module, "_polaroid_tile", fake_polaroid_tile)
    monkeypatch.setattr(images_module, "_random_spanning_card_position", counting_spanning)
    monitors = [Monitor("A", 1920, 1080, 0, 0)]

    output = compose_polaroid(
        monitors,
        {"A": ["a", "b"]},
        tmp_path / "polaroid-span-limits.png",
        span=True,
        tilt=False,
        overlap=0.0,
        rng=random.Random(3),
    )

    # Same 5-reject-then-free-corner behavior in span mode.
    assert drawn == [center] * 6 + [top_left]
    with Image.open(output) as wallpaper:
        assert wallpaper.size == (1920, 1080)


def test_polaroid_layout_limits_fail_open_when_unsatisfiable(monkeypatch, tmp_path: Path):
    center = (810, 390)
    drawn = _fake_scattered(monkeypatch, [center])
    monitors = [Monitor("A", 1920, 1080, 0, 0)]

    output = compose_polaroid(
        monitors,
        {"A": ["a", "b", "c"]},
        tmp_path / "polaroid-fail-open.png",
        tilt=False,
        overlap=0.0,
        rng=random.Random(3),
    )

    # Every print after the first exhausts the retry budget on the single
    # conflicting position and is placed there anyway: 1 + 2 * 40 draws.
    assert len(drawn) == 1 + 2 * images_module.PLACEMENT_TRIES
    with Image.open(output) as wallpaper:
        assert wallpaper.size == (1920, 1080)


def test_polaroid_defaults_keep_historic_random_placement(tmp_path: Path):
    sources = []
    for index, color in enumerate(((210, 50, 60), (50, 190, 90), (60, 90, 220))):
        path = tmp_path / f"polaroid-default-{index}.png"
        Image.new("RGB", (120, 80), color).save(path)
        sources.append(str(path))
    monitors = [Monitor("A", 480, 320, 0, 0)]

    historic = compose_polaroid(
        monitors, {"A": sources}, tmp_path / "historic.png", rng=random.Random(13)
    )
    explicit_defaults = compose_polaroid(
        monitors,
        {"A": sources},
        tmp_path / "explicit-defaults.png",
        spacing=0.0,
        overlap=1.0,
        rng=random.Random(13),
    )

    assert historic.read_bytes() == explicit_defaults.read_bytes()


@pytest.mark.parametrize("background", POSTCARD_BACKGROUND_CHOICES)
def test_polaroid_background_matches_postcard_background_byte_for_byte(background: str, tmp_path: Path):
    monitors = [Monitor("A", 120, 80, 0, 0)]
    polaroid = compose_polaroid(monitors, {"A": []}, tmp_path / "polaroid.png", background=background)
    postcard = compose_postcard(monitors, {"A": []}, tmp_path / "postcard.png", background=background)

    assert Path(polaroid).read_bytes() == Path(postcard).read_bytes()


@pytest.mark.parametrize("background", TEXTURED_BACKGROUNDS)
@pytest.mark.parametrize("span", [False, True])
@pytest.mark.parametrize("tilt", [False, True])
def test_polaroid_textures_do_not_consume_photo_rng_or_change_geometry(
    monkeypatch,
    tmp_path: Path,
    background: str,
    span: bool,
    tilt: bool,
):
    colors = {"a": (244, 21, 37, 255), "b": (18, 67, 241, 255)}

    def fake_polaroid_tile(image_path, _cell_size, _angle, *, bar_color, caption):
        assert bar_color == "black"
        assert caption is False
        return Image.new("RGBA", (23, 17), colors[image_path])

    monkeypatch.setattr(images_module, "_polaroid_tile", fake_polaroid_tile)
    monitors = [Monitor("A", 120, 80, 0, 0), Monitor("B", 100, 80, 120, 0)]
    image_map = {"A": ["a", "b"], "B": ["a", "b"]}

    dark_rng = random.Random(47)
    dark_path = compose_polaroid(
        monitors,
        image_map,
        tmp_path / f"dark-geometry-{span}.png",
        background="dark",
        span=span,
        tilt=tilt,
        rng=dark_rng,
    )
    textured_rng = random.Random(47)
    textured_path = compose_polaroid(
        monitors,
        image_map,
        tmp_path / f"{background}-geometry-{span}.png",
        background=background,
        span=span,
        tilt=tilt,
        rng=textured_rng,
    )

    assert textured_rng.getstate() == dark_rng.getstate()
    with Image.open(dark_path) as dark, Image.open(textured_path) as textured:
        for color in colors.values():
            rgb = color[:3]
            dark_mask = {
                (x, y)
                for y in range(dark.height)
                for x in range(dark.width)
                if dark.getpixel((x, y)) == rgb
            }
            textured_mask = {
                (x, y)
                for y in range(textured.height)
                for x in range(textured.width)
                if textured.getpixel((x, y)) == rgb
            }
            assert textured_mask == dark_mask


def test_polaroid_rejects_unknown_background(tmp_path: Path):
    output = tmp_path / "unknown-background.png"
    output.write_bytes(b"existing output")
    with pytest.raises(ValueError, match="Unsupported Polaroid background"):
        compose_polaroid(
            [Monitor("A", 120, 80, 0, 0)],
            {"A": []},
            output,
            background="not-a-style",
        )
    assert output.read_bytes() == b"existing output"


def test_compose_per_monitor_and_black(tmp_path: Path):
    red = tmp_path / "red.png"
    blue = tmp_path / "blue.png"
    Image.new("RGB", (100, 50), (255, 0, 0)).save(red)
    Image.new("RGB", (50, 100), (0, 0, 255)).save(blue)
    monitors = [Monitor("A", 200, 200, 0, 0), Monitor("B", 100, 200, 200, 0)]
    out = compose_per_monitor(monitors, {"A": str(red), "B": str(blue)}, tmp_path / "wall.png")
    composite = Image.open(out)
    assert composite.size == (300, 200)
    assert composite.getpixel((10, 10)) == (0, 0, 0)
    assert composite.getpixel((100, 100)) == (255, 0, 0)
    assert composite.getpixel((250, 100)) == (0, 0, 255)
    black = compose_black(monitors, tmp_path / "black.png")
    black_img = Image.open(black)
    assert black_img.size == (300, 200)
    assert black_img.getpixel((299, 199)) == (0, 0, 0)


def test_parse_solid_color_accepts_names_hex_and_rejects_garbage():
    # Named colors map to their registered RGB triples.
    assert parse_solid_color("black") == (0, 0, 0)
    assert parse_solid_color("white") == (255, 255, 255)
    for name, rgb in SOLID_COLOR_NAMES.items():
        assert parse_solid_color(name) == rgb
    # Hex values, with or without the leading '#', case-insensitive.
    assert parse_solid_color("#ff0000") == (255, 0, 0)
    assert parse_solid_color("ff0000") == (255, 0, 0)
    assert parse_solid_color("  #0A1b2C ") == (10, 27, 44)
    # Already-parsed triples pass through when in range.
    assert parse_solid_color((255, 128, 0)) == (255, 128, 0)
    assert parse_solid_color([1, 2, 3]) == (1, 2, 3)
    # Anything else is rejected so a bad saved/typed color cannot paint.
    for bad in ("", "   ", "purplex", "#12345", "#1234567", "255,0,0", "red red", None, 42, (256, 0, 0), (-1, 0, 0), ("a", 0, 0)):
        with pytest.raises(ValueError):
            parse_solid_color(bad)


def test_compose_solid_color_renders_requested_rgb(tmp_path: Path):
    monitors = [Monitor("A", 200, 200, 0, 0), Monitor("B", 100, 200, 200, 0)]
    out = compose_solid_color(monitors, tmp_path / "clear.png", (10, 200, 30))
    img = Image.open(out)
    assert img.size == (300, 200)
    # Every corner and the middle carry the requested solid color.
    assert img.getpixel((0, 0)) == (10, 200, 30)
    assert img.getpixel((149, 100)) == (10, 200, 30)
    assert img.getpixel((299, 199)) == (10, 200, 30)


def _caption_band_colors(image: Image.Image, bottom: int, height: int) -> set:
    band = image.crop((0, height - bottom, image.width, height))
    return {color for _count, color in band.getcolors(maxcolors=band.width * band.height) or []}


def test_postcard_tile_caption_draws_filename_inside_photo(tmp_path: Path):
    source = Image.new("RGB", (120, 80), (90, 90, 90))
    path = tmp_path / "sunset photo.png"
    source.save(path)

    bare = _postcard_tile(str(path), (240, 160), 0.0, bar_color="black")
    captioned = _postcard_tile(str(path), (240, 160), 0.0, bar_color="black", caption=True)

    assert captioned.size == bare.size == (240, 160)
    assert bare.tobytes() != captioned.tobytes()
    # The photo body above the caption band is untouched.
    assert bare.crop((0, 0, 240, 136)).tobytes() == captioned.crop((0, 0, 240, 136)).tobytes()
    colors = _caption_band_colors(captioned, 24, 160)
    assert any(color[:3] == (255, 255, 255) and color[3] >= 200 for color in colors)
    assert any(color[:3] == (0, 0, 0) and 120 <= color[3] <= 255 for color in colors)


def test_postcard_tile_caption_omitted_when_disabled(tmp_path: Path):
    source = Image.new("RGB", (120, 80), (90, 90, 90))
    path = tmp_path / "sunset photo.png"
    source.save(path)

    bare = _postcard_tile(str(path), (240, 160), 0.0, bar_color="black")
    captioned_off = _postcard_tile(str(path), (240, 160), 0.0, bar_color="black", caption=False)

    assert bare.tobytes() == captioned_off.tobytes()


def test_postcard_tile_caption_fits_very_long_file_names(tmp_path: Path):
    source = Image.new("RGB", (120, 80), (90, 90, 90))
    path = tmp_path / ("a" * 120 + ".png")
    source.save(path)

    captioned = _postcard_tile(str(path), (240, 160), 0.0, bar_color="black", caption=True)

    assert captioned.size == (240, 160)
    colors = _caption_band_colors(captioned, 24, 160)
    assert any(color[:3] == (255, 255, 255) and color[3] >= 200 for color in colors)
    # An untruncated 120-character name would overflow both tile edges.
    for x in (0, 1, 2, 3, 236, 237, 238, 239):
        edge_colors = _caption_band_colors(captioned.crop((x, 136, x + 1, 160)), 24, 24)
        assert not any(color[:3] == (255, 255, 255) and color[3] >= 200 for color in edge_colors)


def test_polaroid_tile_caption_omitted_when_disabled(tmp_path: Path):
    source = Image.new("RGB", (120, 80), (200, 30, 30))
    path = tmp_path / "beach.png"
    source.save(path)

    bare = _polaroid_tile(str(path), (240, 260), 0.0, bar_color="black")
    captioned_off = _polaroid_tile(str(path), (240, 260), 0.0, bar_color="black", caption=False)

    assert bare.tobytes() == captioned_off.tobytes()


def test_polaroid_tile_caption_draws_filename_on_bottom_border(tmp_path: Path):
    source = Image.new("RGB", (120, 80), (200, 30, 30))
    path = tmp_path / "beach.png"
    source.save(path)

    bare = _polaroid_tile(str(path), (240, 260), 0.0, bar_color="black")
    captioned = _polaroid_tile(str(path), (240, 260), 0.0, bar_color="black", caption=True)

    assert captioned.size == bare.size
    assert bare.tobytes() != captioned.tobytes()
    width, height = captioned.size
    bare_band = bare.crop((0, height - 30, width, height))
    bare_colors = {color for _count, color in bare_band.getcolors(maxcolors=bare_band.width * bare_band.height) or []}
    assert all(color == POLAROID_FRAME_COLOR for color in bare_colors)
    caption_colors = _caption_band_colors(captioned, 30, height)
    assert any(color[:3] == (52, 52, 52) and color[3] >= 250 for color in caption_colors)


@pytest.mark.parametrize("span", [False, True])
def test_postcard_captions_do_not_consume_photo_rng_or_change_geometry(monkeypatch, tmp_path: Path, span: bool):
    colors = {"a": (244, 21, 37, 255), "b": (18, 67, 241, 255)}
    seen_captions = []

    def fake_postcard_tile(image_path, _cell_size, _angle, *, bar_color, caption):
        assert bar_color == "black"
        seen_captions.append(caption)
        return Image.new("RGBA", (23, 17), colors[image_path])

    monkeypatch.setattr(images_module, "_postcard_tile", fake_postcard_tile)
    monitors = [Monitor("A", 120, 80, 0, 0), Monitor("B", 100, 80, 120, 0)]
    image_map = {"A": ["a", "b"], "B": ["a", "b"]}
    outputs = {}
    final_states = {}
    for captions in (False, True):
        seen_captions.clear()
        rng = random.Random(47)
        output = compose_postcard(
            monitors,
            image_map,
            tmp_path / f"caption-geometry-{captions}-{span}.png",
            span=span,
            captions=captions,
            rng=rng,
        )
        outputs[captions] = output
        final_states[captions] = rng.getstate()
    assert seen_captions == [True] * 4
    assert final_states[False] == final_states[True]
    with Image.open(outputs[False]) as off, Image.open(outputs[True]) as on:
        assert off.size == on.size
        for color in colors.values():
            off_mask = {(x, y) for y in range(off.height) for x in range(off.width) if off.getpixel((x, y)) == color[:3]}
            on_mask = {(x, y) for y in range(on.height) for x in range(on.width) if on.getpixel((x, y)) == color[:3]}
            assert on_mask == off_mask


@pytest.mark.parametrize("framed", [False, True], ids=["postcard", "polaroid"])
@pytest.mark.parametrize("span", [False, True])
def test_compose_scattered_photos_with_captions_is_reproducible(tmp_path: Path, framed: bool, span: bool):
    paths = []
    for index, color in enumerate(((210, 50, 60), (50, 190, 90), (60, 90, 220), (220, 180, 40))):
        path = tmp_path / f"pic-{index}.png"
        Image.new("RGB", (120, 80), color).save(path)
        paths.append(str(path))
    monitors = [Monitor("A", 240, 160, 0, 0)]
    compose = compose_polaroid if framed else compose_postcard
    first = compose(monitors, {"A": paths}, tmp_path / "captions-1.png", span=span, captions=True, rng=random.Random(5))
    second = compose(monitors, {"A": paths}, tmp_path / "captions-2.png", span=span, captions=True, rng=random.Random(5))

    assert first.read_bytes() == second.read_bytes()


def _mean_brightness(path: Path) -> float:
    with Image.open(path) as image:
        image = image.convert("L")
        stat = ImageStat.Stat(image)
        return stat.mean[0]


def test_build_fade_frames_writes_blends_toward_new(tmp_path: Path):
    old = tmp_path / "old.png"
    new = tmp_path / "new.png"
    Image.new("RGB", (60, 40), (10, 10, 10)).save(old)   # near-black
    Image.new("RGB", (60, 40), (245, 245, 245)).save(new)  # near-white
    out_dir = tmp_path / "frames"

    frames = images_module.build_fade_frames(old, new, out_dir)

    assert len(frames) == images_module.FADE_INTERMEDIATE_FRAMES
    assert [path.name for path in frames] == [
        f"fade-{index:02d}.jpg" for index in range(1, images_module.FADE_INTERMEDIATE_FRAMES + 1)
    ]
    assert all(path.is_file() for path in frames)
    # Each frame decodes and its brightness strictly increases toward the new picture.
    brightness = [_mean_brightness(path) for path in frames]
    assert brightness[0] > 10 and brightness[-1] < 245
    assert all(later > earlier for earlier, later in zip(brightness, brightness[1:]))
    # The first frame is closer to the old picture, the last to the new one.
    assert abs(brightness[0] - 10) < abs(brightness[0] - 245)
    assert abs(brightness[-1] - 245) < abs(brightness[-1] - 10)


def test_build_fade_frames_resizes_mismatched_old_picture(tmp_path: Path):
    old = tmp_path / "old.png"
    new = tmp_path / "new.png"
    Image.new("RGB", (120, 80), (30, 30, 30)).save(old)
    Image.new("RGB", (90, 60), (200, 200, 200)).save(new)

    frames = images_module.build_fade_frames(old, new, tmp_path / "frames")

    assert len(frames) == images_module.FADE_INTERMEDIATE_FRAMES
    with Image.open(frames[0]) as frame:
        assert frame.size == (90, 60)


def test_build_fade_frames_rejects_unreadable_input(tmp_path: Path):
    old = tmp_path / "old.png"
    Image.new("RGB", (40, 30), (0, 0, 0)).save(old)
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"this is not an image")

    with pytest.raises(images_module.ImageDecodeError):
        images_module.build_fade_frames(old, broken, tmp_path / "frames")


def test_build_fade_frames_bounds_frame_count(tmp_path: Path):
    old = tmp_path / "old.png"
    new = tmp_path / "new.png"
    Image.new("RGB", (20, 10), (0, 0, 0)).save(old)
    Image.new("RGB", (20, 10), (255, 255, 255)).save(new)

    assert len(images_module.build_fade_frames(old, new, tmp_path / "a", frames=3)) == 3
    assert len(images_module.build_fade_frames(old, new, tmp_path / "b", frames=0)) == 1
    assert len(images_module.build_fade_frames(old, new, tmp_path / "c", frames=999)) == 64
