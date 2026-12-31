import json
import os
from datetime import datetime

from mint_background_switcher.config import (
    MAX_EXCLUDED_IMAGES,
    MAX_EXCLUDED_PATH_LENGTH,
    MAX_EXCLUDED_SOURCE_PATHS,
    MAX_EXCLUDED_SOURCE_PATH_LENGTH,
    MAX_IGNORE_PATTERN_LENGTH,
    MAX_IGNORE_PATTERNS,
    MAX_IMAGE_TYPES,
    MAX_HOTKEY_LENGTH,
    POSTCARD_BACKGROUND_CHOICES,
    Config,
    Profile,
    in_night_window,
    load_config,
    parse_night_time,
    replace_working_directory,
    save_config,
)


def test_config_roundtrip():
    cfg = Config(
        active_profile="P",
        profiles={
            "P": Profile(
                name="P",
                mode="per-monitor",
                shared_folders=["/pics"],
                monitor_folders={"HDMI-1": ["/a", "/b"]},
            )
        },
        working_directory="/working",
    )
    data = cfg.to_dict()
    loaded = Config.from_dict(json.loads(json.dumps(data)))
    profile = loaded.get_profile()
    assert loaded.active_profile == "P"
    assert loaded.working_directory == "/working"
    assert profile.mode == "per-monitor"
    assert profile.folders_for_monitor("HDMI-1") == ["/a", "/b"]
    assert profile.folders_for_monitor("missing") == ["/pics"]


def test_min_image_size_roundtrip_and_coercion():
    assert Profile(name="P").min_image_size == 0

    loaded = Profile.from_dict("P", {"min_image_size": 720})
    assert loaded.min_image_size == 720
    assert loaded.to_dict()["min_image_size"] == 720

    assert Profile.from_dict("P", {}).min_image_size == 0
    assert Profile.from_dict("P", {"min_image_size": "1080"}).min_image_size == 1080
    assert Profile.from_dict("P", {"min_image_size": -80}).min_image_size == 0
    assert Profile.from_dict("P", {"min_image_size": "not-a-number"}).min_image_size == 0
    assert Profile.from_dict("P", {"min_image_size": None}).min_image_size == 0
    assert Profile.from_dict("P", {"min_image_size": 10_000_000}).min_image_size == 100_000


def test_ignore_hidden_roundtrip_and_coercion():
    assert Profile(name="P").ignore_hidden is False

    loaded = Profile.from_dict("P", {"ignore_hidden": True})
    assert loaded.ignore_hidden is True
    assert loaded.to_dict()["ignore_hidden"] is True

    assert Profile.from_dict("P", {}).ignore_hidden is False
    assert Profile.from_dict("P", {"ignore_hidden": "true"}).ignore_hidden is True
    assert Profile.from_dict("P", {"ignore_hidden": "no"}).ignore_hidden is False
    assert Profile.from_dict("P", {"ignore_hidden": "garbage"}).ignore_hidden is False
    assert Profile.from_dict("P", {"ignore_hidden": None}).ignore_hidden is False


def test_match_orientation_roundtrip_and_coercion():
    assert Profile(name="P").match_orientation is False

    loaded = Profile.from_dict("P", {"match_orientation": True})
    assert loaded.match_orientation is True
    assert loaded.to_dict()["match_orientation"] is True

    assert Profile.from_dict("P", {}).match_orientation is False
    assert Profile.from_dict("P", {"match_orientation": "true"}).match_orientation is True
    assert Profile.from_dict("P", {"match_orientation": "no"}).match_orientation is False
    assert Profile.from_dict("P", {"match_orientation": "garbage"}).match_orientation is False
    assert Profile.from_dict("P", {"match_orientation": None}).match_orientation is False


def test_ignore_patterns_roundtrip_and_coercion():
    assert Profile(name="P").ignore_patterns == []

    loaded = Profile.from_dict("P", {"ignore_patterns": ["thumb*.jpg", "banner-*.png"]})
    assert loaded.ignore_patterns == ["thumb*.jpg", "banner-*.png"]
    assert loaded.to_dict()["ignore_patterns"] == ["thumb*.jpg", "banner-*.png"]

    assert Profile.from_dict("P", {}).ignore_patterns == []
    # Non-list values are dropped rather than raised on.
    assert Profile.from_dict("P", {"ignore_patterns": "thumb*"}).ignore_patterns == []
    assert Profile.from_dict("P", {"ignore_patterns": None}).ignore_patterns == []

    # Whitespace is trimmed and duplicates are removed (order-preserving).
    assert Profile.from_dict("P", {"ignore_patterns": [" a ", "a", "b", "b "]}).ignore_patterns == [
        "a",
        "b",
    ]
    # Blank-only entries are dropped.
    assert Profile.from_dict("P", {"ignore_patterns": ["", "   "]}).ignore_patterns == []
    # Oversized pattern lists are capped; over-long patterns are dropped.
    many = [f"p{i}*" for i in range(MAX_IGNORE_PATTERNS + 10)]
    assert len(Profile.from_dict("P", {"ignore_patterns": many}).ignore_patterns) == MAX_IGNORE_PATTERNS
    at_limit = "x" * MAX_IGNORE_PATTERN_LENGTH
    assert Profile.from_dict("P", {"ignore_patterns": [at_limit]}).ignore_patterns == [at_limit]
    assert Profile.from_dict("P", {"ignore_patterns": ["x" * (MAX_IGNORE_PATTERN_LENGTH + 1)]}).ignore_patterns == []


def test_excluded_paths_roundtrip_and_coercion():
    assert Profile(name="P").excluded_paths == []

    loaded = Profile.from_dict("P", {"excluded_paths": ["/photos/sunsets", "~/Pictures/wallpapers"]})
    assert loaded.excluded_paths == ["/photos/sunsets", os.path.expanduser("~/Pictures/wallpapers")]
    assert all(os.path.isabs(path) for path in loaded.excluded_paths)
    assert loaded.to_dict()["excluded_paths"] == loaded.excluded_paths

    # Missing and non-list values fall back to an empty list.
    assert Profile.from_dict("P", {}).excluded_paths == []
    assert Profile.from_dict("P", {"excluded_paths": "/photos/sunsets"}).excluded_paths == []
    assert Profile.from_dict("P", {"excluded_paths": None}).excluded_paths == []

    # Relative entries are dropped (never reinterpreted against a working directory).
    assert Profile.from_dict("P", {"excluded_paths": ["photos/sunsets"]}).excluded_paths == []
    # Whitespace is trimmed, duplicates collapse, order is preserved.
    assert Profile.from_dict("P", {"excluded_paths": [" /a ", "/a", "/a/", "/b"]}).excluded_paths == ["/a", "/b"]
    # Blank entries are dropped; oversized lists are capped; over-long entries are dropped.
    assert Profile.from_dict("P", {"excluded_paths": ["", "   "]}).excluded_paths == []
    many = [f"/pics/{i}" for i in range(MAX_EXCLUDED_SOURCE_PATHS + 10)]
    assert len(Profile.from_dict("P", {"excluded_paths": many}).excluded_paths) == MAX_EXCLUDED_SOURCE_PATHS
    at_limit = "/" + "x" * (MAX_EXCLUDED_SOURCE_PATH_LENGTH - 1)
    assert Profile.from_dict("P", {"excluded_paths": [at_limit]}).excluded_paths == [at_limit]
    over = "/" + "x" * (MAX_EXCLUDED_SOURCE_PATH_LENGTH - 1 + 1)
    assert Profile.from_dict("P", {"excluded_paths": [over]}).excluded_paths == []


def test_disabled_sources_roundtrip_and_coercion():
    from mint_background_switcher.config import MAX_DISABLED_SOURCES

    assert Profile(name="P").disabled_sources == []

    loaded = Profile.from_dict("P", {"disabled_sources": ["/photos/sunsets", "~/Pictures/wallpapers"]})
    assert loaded.disabled_sources == ["/photos/sunsets", os.path.expanduser("~/Pictures/wallpapers")]
    assert all(os.path.isabs(path) for path in loaded.disabled_sources)
    assert loaded.to_dict()["disabled_sources"] == loaded.disabled_sources

    # Missing and non-list values fall back to an empty list.
    assert Profile.from_dict("P", {}).disabled_sources == []
    assert Profile.from_dict("P", {"disabled_sources": "/photos/sunsets"}).disabled_sources == []
    assert Profile.from_dict("P", {"disabled_sources": None}).disabled_sources == []

    # Relative entries are dropped (never reinterpreted against a working directory).
    assert Profile.from_dict("P", {"disabled_sources": ["photos/sunsets"]}).disabled_sources == []
    # Whitespace is trimmed, duplicates collapse, order is preserved.
    assert Profile.from_dict("P", {"disabled_sources": [" /a ", "/a", "/a/", "/b"]}).disabled_sources == ["/a", "/b"]
    # Blank entries are dropped; oversized lists are capped; over-long entries are dropped.
    assert Profile.from_dict("P", {"disabled_sources": ["", "   "]}).disabled_sources == []
    many = [f"/pics/{i}" for i in range(MAX_DISABLED_SOURCES + 10)]
    assert len(Profile.from_dict("P", {"disabled_sources": many}).disabled_sources) == MAX_DISABLED_SOURCES
    at_limit = "/" + "x" * (MAX_EXCLUDED_SOURCE_PATH_LENGTH - 1)
    assert Profile.from_dict("P", {"disabled_sources": [at_limit]}).disabled_sources == [at_limit]
    over = "/" + "x" * (MAX_EXCLUDED_SOURCE_PATH_LENGTH - 1 + 1)
    assert Profile.from_dict("P", {"disabled_sources": [over]}).disabled_sources == []


def test_enabled_shared_folders_respect_disabled_sources():
    profile = Profile(
        name="P",
        shared_folders=["/a", "/b", "/c"],
        disabled_sources=["/b"],
    )
    assert profile.enabled_shared_folders == ["/a", "/c"]
    # None disabled -> all shared folders.
    assert Profile(name="P", shared_folders=["/a", "/b"]).enabled_shared_folders == ["/a", "/b"]
    # A trailing-slash spelling difference still matches (canonical comparison).
    p2 = Profile(name="P", shared_folders=["/a/"], disabled_sources=["/a"])
    assert p2.enabled_shared_folders == []


def test_enabled_folders_for_monitor_falls_back_to_enabled_shared():
    profile = Profile(
        name="P",
        shared_folders=["/shared-a", "/shared-b"],
        monitor_folders={"mon": ["/mon-a", "/shared-a"]},
        disabled_sources=["/mon-a", "/shared-a"],
    )
    # Explicit assignment fully disabled -> fall back to enabled shared.
    assert profile.enabled_folders_for_monitor("mon") == ["/shared-b"]
    # Unassigned monitor -> enabled shared.
    assert profile.enabled_folders_for_monitor("other") == ["/shared-b"]

    profile2 = Profile(
        name="P",
        shared_folders=["/shared-a"],
        monitor_folders={"mon": ["/mon-a", "/mon-b"]},
        disabled_sources=["/mon-a"],
    )
    # Partially disabled assignment keeps the remaining folders.
    assert profile2.enabled_folders_for_monitor("mon") == ["/mon-b"]
    # enabled_monitor_folders only filters explicit assignments.
    assert profile2.enabled_monitor_folders == {"mon": ["/mon-b"]}


def test_image_types_roundtrip_and_coercion():
    assert Profile(name="P").image_types == []

    loaded = Profile.from_dict("P", {"image_types": ["jpg", "png", "webp"]})
    assert loaded.image_types == ["jpg", "png", "webp"]
    assert loaded.to_dict()["image_types"] == ["jpg", "png", "webp"]

    assert Profile.from_dict("P", {}).image_types == []
    # Non-list values are dropped rather than raised on.
    assert Profile.from_dict("P", {"image_types": "jpg"}).image_types == []
    assert Profile.from_dict("P", {"image_types": None}).image_types == []

    # Tokens are normalized to lowercase, dot-free form and duplicates collapse.
    assert Profile.from_dict("P", {"image_types": [" JPG ", ".jpg", "Jpg", "png"]}).image_types == [
        "jpg",
        "png",
    ]
    # Blank-only entries are dropped.
    assert Profile.from_dict("P", {"image_types": ["", "   "]}).image_types == []
    # Oversized lists are capped and over-long tokens are dropped.
    many = [f"type{i}" for i in range(MAX_IMAGE_TYPES + 10)]
    assert len(Profile.from_dict("P", {"image_types": many}).image_types) == MAX_IMAGE_TYPES
    assert Profile.from_dict("P", {"image_types": ["x" * 33]}).image_types == []


def test_sequential_roundtrip_and_coercion():
    assert Profile(name="P").sequential is False

    loaded = Profile.from_dict("P", {"sequential": True})
    assert loaded.sequential is True
    assert loaded.to_dict()["sequential"] is True

    assert Profile.from_dict("P", {}).sequential is False
    assert Profile.from_dict("P", {"sequential": "true"}).sequential is True
    assert Profile.from_dict("P", {"sequential": "no"}).sequential is False
    assert Profile.from_dict("P", {"sequential": "garbage"}).sequential is False
    assert Profile.from_dict("P", {"sequential": None}).sequential is False


def test_rotate_on_startup_roundtrip_and_coercion():
    assert Profile(name="P").rotate_on_startup is True

    loaded = Profile.from_dict("P", {"rotate_on_startup": False})
    assert loaded.rotate_on_startup is False
    assert loaded.to_dict()["rotate_on_startup"] is False

    assert Profile.from_dict("P", {}).rotate_on_startup is True
    assert Profile.from_dict("P", {"rotate_on_startup": "false"}).rotate_on_startup is False
    assert Profile.from_dict("P", {"rotate_on_startup": "off"}).rotate_on_startup is False
    assert Profile.from_dict("P", {"rotate_on_startup": "garbage"}).rotate_on_startup is True
    assert Profile.from_dict("P", {"rotate_on_startup": None}).rotate_on_startup is True


def test_stale_profile_save_preserves_newer_working_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    initial = Config(active_profile="P", profiles={"P": Profile(name="P")})
    save_config(initial)
    stale_editor = load_config()
    replace_working_directory("/new/working", expected=None)
    stale_editor.profiles["P"].mode = "postcard"

    save_config(stale_editor)

    saved = load_config()
    assert saved.working_directory == "/new/working"
    assert saved.profiles["P"].mode == "postcard"


def test_missing_or_invalid_working_directory_uses_default():
    missing = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    invalid = Config.from_dict(
        {"active_profile": "P", "working_directory": ["not", "a", "path"], "profiles": {"P": {}}}
    )

    assert missing.working_directory is None
    assert invalid.working_directory is None


def test_same_mode_is_valid():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "same"}}})
    assert cfg.get_profile().mode == "same"


def test_montage_mode_is_valid():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "MONTAGE"}}})
    assert cfg.get_profile().mode == "montage"


def test_collage_mode_is_valid():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "COLLAGE"}}})
    assert cfg.get_profile().mode == "collage"


def test_collage_count_roundtrip_with_backward_compatible_default_and_bounds():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "collage"}}})
    assert defaults.get_profile().collage_count == 5
    assert defaults.to_dict()["profiles"]["P"]["collage_count"] == 5

    configured = Config.from_dict({"active_profile": "P", "profiles": {"P": {"collage_count": "4"}}})
    assert configured.get_profile().collage_count == 4
    assert configured.to_dict()["profiles"]["P"]["collage_count"] == 4

    high = Config.from_dict({"active_profile": "P", "profiles": {"P": {"collage_count": 999}}})
    boundary = Config.from_dict({"active_profile": "P", "profiles": {"P": {"collage_count": 40}}})
    low = Config.from_dict({"active_profile": "P", "profiles": {"P": {"collage_count": 0}}})
    malformed = Config.from_dict({"active_profile": "P", "profiles": {"P": {"collage_count": "junk"}}})
    missing = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    assert high.get_profile().collage_count == 40
    assert boundary.get_profile().collage_count == 40
    assert low.get_profile().collage_count == 2
    assert malformed.get_profile().collage_count == 5
    assert missing.get_profile().collage_count == 5


def test_startup_delay_minutes_roundtrip_with_backward_compatible_default_and_bounds():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    assert defaults.get_profile().startup_delay_minutes == 0.0
    assert defaults.to_dict()["profiles"]["P"]["startup_delay_minutes"] == 0.0

    configured = Config.from_dict({"active_profile": "P", "profiles": {"P": {"startup_delay_minutes": "2.5"}}})
    assert configured.get_profile().startup_delay_minutes == 2.5
    assert configured.to_dict()["profiles"]["P"]["startup_delay_minutes"] == 2.5

    high = Config.from_dict({"active_profile": "P", "profiles": {"P": {"startup_delay_minutes": 999999}}})
    negative = Config.from_dict({"active_profile": "P", "profiles": {"P": {"startup_delay_minutes": -5}}})
    malformed = Config.from_dict({"active_profile": "P", "profiles": {"P": {"startup_delay_minutes": "junk"}}})
    none_value = Config.from_dict({"active_profile": "P", "profiles": {"P": {"startup_delay_minutes": None}}})
    nan_value = Config.from_dict({"active_profile": "P", "profiles": {"P": {"startup_delay_minutes": float("nan")}}})
    assert high.get_profile().startup_delay_minutes == 720.0
    assert negative.get_profile().startup_delay_minutes == 0.0
    assert malformed.get_profile().startup_delay_minutes == 0.0
    assert none_value.get_profile().startup_delay_minutes == 0.0
    assert nan_value.get_profile().startup_delay_minutes == 0.0


def test_postcard_mode_is_valid():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "POSTCARD"}}})
    assert cfg.get_profile().mode == "postcard"


def test_postcard_options_roundtrip_with_backward_compatible_defaults_and_bounds():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "postcard"}}})
    assert defaults.get_profile().postcard_count == 4
    assert defaults.get_profile().postcard_size == 0.5
    assert defaults.get_profile().postcard_span is False
    assert defaults.get_profile().postcard_tilt is True
    assert defaults.get_profile().postcard_background == "dark"

    configured = Config.from_dict(
        {
            "active_profile": "P",
            "profiles": {
                "P": {
                    "mode": "postcard",
                    "postcard_count": "7",
                    "postcard_size": "0.8",
                    "postcard_span": True,
                    "postcard_tilt": False,
                    "postcard_background": "CORKBOARD",
                }
            },
        }
    )
    profile = configured.get_profile()
    assert (
        profile.postcard_count,
        profile.postcard_size,
        profile.postcard_span,
        profile.postcard_tilt,
        profile.postcard_background,
    ) == (
        7,
        0.8,
        True,
        False,
        "corkboard",
    )
    saved = configured.to_dict()["profiles"]["P"]
    assert (
        saved["postcard_count"],
        saved["postcard_size"],
        saved["postcard_span"],
        saved["postcard_tilt"],
        saved["postcard_background"],
    ) == (
        7,
        0.8,
        True,
        False,
        "corkboard",
    )

    malformed_tilt = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"postcard_tilt": ["not", "a", "boolean"]}}}
    )
    assert malformed_tilt.get_profile().postcard_tilt is True

    invalid_background = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"postcard_background": "not-a-style"}}}
    )
    assert invalid_background.get_profile().postcard_background == "dark"

    high = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"postcard_count": 999, "postcard_size": 2}}}
    )
    low = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"postcard_count": 0, "postcard_size": -1}}}
    )
    assert (high.get_profile().postcard_count, high.get_profile().postcard_size) == (100, 1.0)
    assert (low.get_profile().postcard_count, low.get_profile().postcard_size) == (1, 0.0)


def test_all_postcard_background_choices_roundtrip():
    for background in POSTCARD_BACKGROUND_CHOICES:
        configured = Config.from_dict(
            {"active_profile": "P", "profiles": {"P": {"postcard_background": background.upper()}}}
        )
        assert configured.get_profile().postcard_background == background
        assert configured.to_dict()["profiles"]["P"]["postcard_background"] == background


def test_all_postcard_background_choices_roundtrip_through_file(tmp_path):
    profiles = {
        f"Profile {index}": Profile(name=f"Profile {index}", postcard_background=background)
        for index, background in enumerate(POSTCARD_BACKGROUND_CHOICES)
    }
    path = tmp_path / "config.json"
    save_config(Config(active_profile="Profile 0", profiles=profiles), path)

    loaded = load_config(path, create=False)

    assert {
        name: profile.postcard_background
        for name, profile in loaded.profiles.items()
    } == {
        f"Profile {index}": background
        for index, background in enumerate(POSTCARD_BACKGROUND_CHOICES)
    }


def test_default_profile_polaroid_background_is_dark():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "polaroid"}}})
    assert defaults.get_profile().polaroid_background == "dark"


def test_polaroid_background_is_case_insensitive_and_invalid_falls_back_to_dark():
    configured = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"polaroid_background": "Watercolor Paper"}}}
    )
    assert configured.get_profile().polaroid_background == "watercolor paper"
    saved = configured.to_dict()["profiles"]["P"]
    assert saved["polaroid_background"] == "watercolor paper"

    invalid_background = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"polaroid_background": "not-a-style"}}}
    )
    assert invalid_background.get_profile().polaroid_background == "dark"


def test_all_polaroid_background_choices_roundtrip():
    for background in POSTCARD_BACKGROUND_CHOICES:
        configured = Config.from_dict(
            {"active_profile": "P", "profiles": {"P": {"polaroid_background": background.upper()}}}
        )
        assert configured.get_profile().polaroid_background == background
        assert configured.to_dict()["profiles"]["P"]["polaroid_background"] == background


def test_all_polaroid_background_choices_roundtrip_through_file(tmp_path):
    profiles = {
        f"Profile {index}": Profile(name=f"Profile {index}", polaroid_background=background)
        for index, background in enumerate(POSTCARD_BACKGROUND_CHOICES)
    }
    path = tmp_path / "config.json"
    save_config(Config(active_profile="Profile 0", profiles=profiles), path)

    loaded = load_config(path, create=False)

    assert {
        name: profile.polaroid_background
        for name, profile in loaded.profiles.items()
    } == {
        f"Profile {index}": background
        for index, background in enumerate(POSTCARD_BACKGROUND_CHOICES)
    }


def test_postcard_and_polaroid_captions_roundtrip():
    for enabled in (False, True):
        profile = Profile(name="P", postcard_captions=enabled, polaroid_captions=enabled)
        assert profile.to_dict()["postcard_captions"] is enabled
        assert profile.to_dict()["polaroid_captions"] is enabled
        loaded = Profile.from_dict("P", profile.to_dict())
        assert (loaded.postcard_captions, loaded.polaroid_captions) == (enabled, enabled)


def test_caption_flags_default_off_and_coerce_non_booleans():
    profile = Profile(name="P")
    assert profile.postcard_captions is False
    assert profile.polaroid_captions is False
    loaded = Profile.from_dict("P", {"postcard_captions": "yes", "polaroid_captions": 1})
    assert loaded.postcard_captions is True
    assert loaded.polaroid_captions is True
    empty = Profile.from_dict("P", {})
    assert empty.postcard_captions is False
    assert empty.polaroid_captions is False


def test_postcard_background_preserves_legacy_profile_positional_arguments():
    profile = Profile(
        "P",
        5.0,
        "postcard",
        False,
        ["/pictures"],
        {},
        "<Alt>b",
        "x11",
        "sepia",
        "auto",
        7,
        0.8,
        True,
        6,
        0.7,
        True,
        False,
        False,
    )

    assert profile.postcard_count == 7
    assert profile.postcard_size == 0.8
    assert profile.postcard_span is True
    assert profile.polaroid_count == 6
    assert profile.polaroid_size == 0.7
    assert profile.polaroid_span is True
    assert profile.polaroid_tilt is False
    assert profile.postcard_tilt is False
    assert profile.postcard_background == "dark"


def test_polaroid_mode_is_valid():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "POLAROID"}}})
    assert cfg.get_profile().mode == "polaroid"


def test_polaroid_options_roundtrip_with_backward_compatible_defaults_and_bounds():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "polaroid"}}})
    assert defaults.get_profile().polaroid_count == 4
    assert defaults.get_profile().polaroid_size == 0.5
    assert defaults.get_profile().polaroid_span is False
    assert defaults.get_profile().polaroid_tilt is True

    configured = Config.from_dict(
        {
            "active_profile": "P",
            "profiles": {
                "P": {
                    "mode": "polaroid",
                    "polaroid_count": "7",
                    "polaroid_size": "0.8",
                    "polaroid_span": True,
                    "polaroid_tilt": False,
                }
            },
        }
    )
    assert configured.get_profile().polaroid_count == 7
    assert configured.get_profile().polaroid_size == 0.8
    assert configured.get_profile().polaroid_span is True
    assert configured.get_profile().polaroid_tilt is False
    assert configured.to_dict()["profiles"]["P"]["polaroid_count"] == 7
    assert configured.to_dict()["profiles"]["P"]["polaroid_size"] == 0.8
    assert configured.to_dict()["profiles"]["P"]["polaroid_span"] is True
    assert configured.to_dict()["profiles"]["P"]["polaroid_tilt"] is False
    # Layout limits default to the historic unrestricted behavior.
    assert defaults.get_profile().polaroid_spacing == 0.0
    assert defaults.get_profile().polaroid_overlap == 1.0

    limited = Config.from_dict(
        {
            "active_profile": "P",
            "profiles": {
                "P": {
                    "mode": "polaroid",
                    "polaroid_spacing": 0.25,
                    "polaroid_overlap": 0.5,
                }
            },
        }
    )
    assert limited.get_profile().polaroid_spacing == 0.25
    assert limited.get_profile().polaroid_overlap == 0.5
    assert limited.to_dict()["profiles"]["P"]["polaroid_spacing"] == 0.25
    assert limited.to_dict()["profiles"]["P"]["polaroid_overlap"] == 0.5

    malformed_tilt = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"polaroid_tilt": ["not", "a", "boolean"]}}}
    )
    assert malformed_tilt.get_profile().polaroid_tilt is True

    high = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"polaroid_count": 999, "polaroid_size": 2}}}
    )
    low = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"polaroid_count": 0, "polaroid_size": -1}}}
    )
    assert (high.get_profile().polaroid_count, high.get_profile().polaroid_size) == (100, 1.0)
    assert (low.get_profile().polaroid_count, low.get_profile().polaroid_size) == (1, 0.0)


def test_polaroid_layout_limits_clamp_and_fall_back():
    # (value, expected_overlap, expected_spacing): invalid values fall back
    # to each field's own default (0.0 for spacing, 1.0 for overlap).
    cases = [
        ("0.25", 0.25, 0.25),
        (1, 1.0, 1.0),
        (0, 0.0, 0.0),
        (1.5, 1.0, 1.0),  # clamped to the valid 0..1 range
        (-0.4, 0.0, 0.0),  # clamped to the valid 0..1 range
        ("garbage", 1.0, 0.0),
        (None, 1.0, 0.0),
    ]
    for value, expected_overlap, expected_spacing in cases:
        assert Profile.from_dict("P", {"polaroid_overlap": value}).polaroid_overlap == expected_overlap
        assert Profile.from_dict("P", {"polaroid_spacing": value}).polaroid_spacing == expected_spacing


def test_effects_roundtrip_and_invalid_effect_falls_back():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"effect": "GRAYSCALE"}}})
    assert cfg.get_profile().effect == "grayscale"
    assert cfg.to_dict()["profiles"]["P"]["effect"] == "grayscale"

    sepia = Config.from_dict({"active_profile": "P", "profiles": {"P": {"effect": "SEPIA"}}})
    assert sepia.get_profile().effect == "sepia"
    assert sepia.to_dict()["profiles"]["P"]["effect"] == "sepia"

    desaturate = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"effect": "DESATURATE"}}}
    )
    assert desaturate.get_profile().effect == "desaturate"
    assert desaturate.to_dict()["profiles"]["P"]["effect"] == "desaturate"

    saturate = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"effect": "SATURATE"}}}
    )
    assert saturate.get_profile().effect == "saturate"
    assert saturate.to_dict()["profiles"]["P"]["effect"] == "saturate"

    contrast = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"effect": "CONTRAST"}}}
    )
    assert contrast.get_profile().effect == "contrast"
    assert contrast.to_dict()["profiles"]["P"]["effect"] == "contrast"

    brighten = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"effect": "BRIGHTEN"}}}
    )
    assert brighten.get_profile().effect == "brighten"
    assert brighten.to_dict()["profiles"]["P"]["effect"] == "brighten"

    darken = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"effect": "DARKEN"}}}
    )
    assert darken.get_profile().effect == "darken"
    assert darken.to_dict()["profiles"]["P"]["effect"] == "darken"

    random_effect = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"effect": "RANDOM"}}}
    )
    assert random_effect.get_profile().effect == "random"
    assert random_effect.to_dict()["profiles"]["P"]["effect"] == "random"

    blur = Config.from_dict({"active_profile": "P", "profiles": {"P": {"effect": "BLUR"}}})
    assert blur.get_profile().effect == "blur"
    assert blur.to_dict()["profiles"]["P"]["effect"] == "blur"

    vignette = Config.from_dict({"active_profile": "P", "profiles": {"P": {"effect": "VIGNETTE"}}})
    assert vignette.get_profile().effect == "vignette"
    assert vignette.to_dict()["profiles"]["P"]["effect"] == "vignette"

    calendar = Config.from_dict({"active_profile": "P", "profiles": {"P": {"effect": "CALENDAR"}}})
    assert calendar.get_profile().effect == "calendar"
    assert calendar.to_dict()["profiles"]["P"]["effect"] == "calendar"

    invert = Config.from_dict({"active_profile": "P", "profiles": {"P": {"effect": "INVERT"}}})
    assert invert.get_profile().effect == "invert"
    assert invert.to_dict()["profiles"]["P"]["effect"] == "invert"

    invalid = Config.from_dict({"active_profile": "P", "profiles": {"P": {"effect": "posterize"}}})
    assert invalid.get_profile().effect == "none"


def test_letterbox_bar_styles_roundtrip_and_invalid_value_falls_back():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"bar_color": "AUTO"}}})
    assert cfg.get_profile().bar_color == "auto"
    assert cfg.to_dict()["profiles"]["P"]["bar_color"] == "auto"

    blurred = Config.from_dict({"active_profile": "P", "profiles": {"P": {"bar_color": "BLURRED"}}})
    assert blurred.get_profile().bar_color == "blurred"
    assert blurred.to_dict()["profiles"]["P"]["bar_color"] == "blurred"

    invalid = Config.from_dict({"active_profile": "P", "profiles": {"P": {"bar_color": "rainbow"}}})
    assert invalid.get_profile().bar_color == "black"


def test_display_fit_mode_roundtrips_and_invalid_value_falls_back():
    from mint_background_switcher.config import FIT_MODE_CHOICES

    assert FIT_MODE_CHOICES[0] == "fit_bars"
    # Default profile keeps the historical fit-with-bars behavior.
    default = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    assert default.get_profile().fit_mode == "fit_bars"
    assert default.to_dict()["profiles"]["P"]["fit_mode"] == "fit_bars"

    cropped = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"fit_mode": "SCALE_AND_CROP"}}}
    )
    assert cropped.get_profile().fit_mode == "scale_and_crop"
    assert cropped.to_dict()["profiles"]["P"]["fit_mode"] == "scale_and_crop"

    invalid = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"fit_mode": "tile"}}}
    )
    assert invalid.get_profile().fit_mode == "fit_bars"


def test_invalid_mode_falls_back_to_shared():
    cfg = Config.from_dict({"active_profile": "P", "profiles": {"P": {"mode": "crop"}}})
    assert cfg.get_profile().mode == "shared"


def test_bad_profile_types_fall_back_safely():
    cfg = Config.from_dict({
        "active_profile": "P",
        "profiles": {
            "P": {
                "interval_minutes": "not-a-number",
                "shared_folders": "/not/char/split",
                "monitor_folders": {"HDMI-1": "/also/not/char/split"},
            }
        },
    })
    profile = cfg.get_profile()
    assert profile.interval_minutes == 10.0
    assert profile.shared_folders == []
    assert profile.monitor_folders == {}


def test_interval_coerce_clamps_to_documented_bounds():
    from mint_background_switcher.config import (
        MAX_INTERVAL_MINUTES,
        MIN_INTERVAL_MINUTES,
        _coerce_interval,
    )

    assert _coerce_interval("15") == 15.0
    assert _coerce_interval(MIN_INTERVAL_MINUTES) == MIN_INTERVAL_MINUTES
    assert _coerce_interval(MAX_INTERVAL_MINUTES) == MAX_INTERVAL_MINUTES
    # Out-of-range saved values clamp to the nearest bound instead of
    # freezing (inf) or spinning (sub-0.1) the rotation.
    assert _coerce_interval(0) == MIN_INTERVAL_MINUTES
    assert _coerce_interval(0.05) == MIN_INTERVAL_MINUTES
    assert _coerce_interval(999_999_999) == MAX_INTERVAL_MINUTES
    # Non-finite and non-numeric saved values fall back to the default so a
    # corrupted setting cannot look like a valid extreme schedule.
    assert _coerce_interval(float("nan")) == 10.0
    assert _coerce_interval(float("inf")) == 10.0
    assert _coerce_interval("-inf") == 10.0
    assert _coerce_interval(None) == 10.0
    assert _coerce_interval("garbage") == 10.0


def test_saved_out_of_range_interval_is_clamped_on_load():
    from mint_background_switcher.config import MAX_INTERVAL_MINUTES

    cfg = Config.from_dict({
        "active_profile": "P",
        "profiles": {"P": {"interval_minutes": 999_999_999}},
    })
    assert cfg.get_profile().interval_minutes == MAX_INTERVAL_MINUTES


def test_parse_night_time_accepts_canonical_hh_mm_only():
    assert parse_night_time("22:00") == (22, 0)
    assert parse_night_time("06:05") == (6, 5)
    assert parse_night_time(" 00:00 ") == (0, 0)
    assert parse_night_time("23:59") == (23, 59)
    assert parse_night_time("9:05") is None
    assert parse_night_time("22:0") is None
    assert parse_night_time("24:00") is None
    assert parse_night_time("22:60") is None
    assert parse_night_time("2200") is None
    assert parse_night_time("22:00:00") is None
    assert parse_night_time("٢٢:٠٠") is None
    assert parse_night_time("") is None
    assert parse_night_time("garbage") is None
    assert parse_night_time(None) is None
    assert parse_night_time(2200) is None


def test_night_window_boundaries_and_midnight_wrap():
    # Non-wrapping window: start inclusive, end exclusive.
    assert in_night_window("06:00", "22:00", datetime(2026, 10, 30, 6, 0)) is True
    assert in_night_window("06:00", "22:00", datetime(2026, 10, 30, 12, 30)) is True
    assert in_night_window("06:00", "22:00", datetime(2026, 10, 30, 21, 59)) is True
    assert in_night_window("06:00", "22:00", datetime(2026, 10, 30, 22, 0)) is False
    assert in_night_window("06:00", "22:00", datetime(2026, 10, 30, 5, 59)) is False
    # Wrapping window across midnight.
    assert in_night_window("22:00", "06:00", datetime(2026, 10, 30, 22, 0)) is True
    assert in_night_window("22:00", "06:00", datetime(2026, 10, 30, 23, 30)) is True
    assert in_night_window("22:00", "06:00", datetime(2026, 10, 31, 0, 0)) is True
    assert in_night_window("22:00", "06:00", datetime(2026, 10, 31, 5, 59)) is True
    assert in_night_window("22:00", "06:00", datetime(2026, 10, 31, 6, 0)) is False
    assert in_night_window("22:00", "06:00", datetime(2026, 10, 30, 12, 0)) is False
    assert in_night_window("22:00", "06:00", datetime(2026, 10, 30, 21, 59)) is False


def test_night_window_invalid_or_equal_times_disable_the_window():
    assert in_night_window("22:00", "22:00", datetime(2026, 10, 30, 23, 0)) is False
    assert in_night_window("06:00", "06:00", datetime(2026, 10, 30, 6, 0)) is False
    assert in_night_window("25:00", "06:00", datetime(2026, 10, 30, 23, 0)) is False
    assert in_night_window("22:00", "not-a-time", datetime(2026, 10, 30, 23, 0)) is False
    assert in_night_window(None, "06:00", datetime(2026, 10, 30, 23, 0)) is False


def test_night_black_screen_roundtrip_and_coercion():
    profile = Profile(name="P")
    assert profile.night_black_screen is False
    assert profile.night_start == "22:00"
    assert profile.night_end == "06:00"

    loaded = Profile.from_dict(
        "P", {"night_black_screen": True, "night_start": "21:30", "night_end": "07:15"}
    )
    assert loaded.night_black_screen is True
    assert loaded.night_start == "21:30"
    assert loaded.night_end == "07:15"
    dumped = loaded.to_dict()
    assert dumped["night_black_screen"] is True
    assert dumped["night_start"] == "21:30"
    assert dumped["night_end"] == "07:15"
    assert Profile.from_dict("P", dumped).night_start == "21:30"

    assert Profile.from_dict("P", {}).night_black_screen is False
    assert Profile.from_dict("P", {"night_black_screen": "on"}).night_black_screen is True
    assert Profile.from_dict("P", {"night_black_screen": "garbage"}).night_black_screen is False
    bad_times = Profile.from_dict("P", {"night_black_screen": True, "night_start": "9:5", "night_end": 123})
    assert bad_times.night_start == "22:00"
    assert bad_times.night_end == "06:00"
    # Coerced defaults are valid times, so the window behaves like the default window.
    assert in_night_window(bad_times.night_start, bad_times.night_end, datetime(2026, 10, 30, 23, 0)) is True
    assert in_night_window(bad_times.night_start, bad_times.night_end, datetime(2026, 10, 30, 12, 0)) is False


def test_mirror_lockscreen_roundtrip_and_coercion():
    profile = Profile(name="P")
    assert profile.mirror_lockscreen is False

    loaded = Profile.from_dict("P", {"mirror_lockscreen": True})
    assert loaded.mirror_lockscreen is True
    dumped = loaded.to_dict()
    assert dumped["mirror_lockscreen"] is True
    assert Profile.from_dict("P", dumped).mirror_lockscreen is True

    assert Profile.from_dict("P", {}).mirror_lockscreen is False
    assert Profile.from_dict("P", {"mirror_lockscreen": "on"}).mirror_lockscreen is True
    assert Profile.from_dict("P", {"mirror_lockscreen": "garbage"}).mirror_lockscreen is False


def test_run_conditions_roundtrip_and_coercion():
    profile = Profile(
        name="P",
        suppress_process="mpv",
        suppress_on_battery=True,
        suppress_remote_session=True,
        idle_only=True,
        idle_seconds=420,
        suppress_when_locked=True,
    )
    dumped = profile.to_dict()
    assert dumped["suppress_process"] == "mpv"
    assert dumped["suppress_on_battery"] is True
    assert dumped["suppress_remote_session"] is True
    assert dumped["idle_only"] is True
    assert dumped["idle_seconds"] == 420
    assert dumped["suppress_when_locked"] is True
    reloaded = Profile.from_dict("P", dumped)
    assert reloaded.suppress_process == "mpv"
    assert reloaded.suppress_on_battery is True
    assert reloaded.suppress_remote_session is True
    assert reloaded.idle_only is True
    assert reloaded.idle_seconds == 420
    assert reloaded.suppress_when_locked is True

    # Defaults stay disabled.
    defaults = Profile.from_dict("P", {})
    assert defaults.suppress_process == ""
    assert defaults.suppress_on_battery is False
    assert defaults.suppress_remote_session is False
    assert defaults.idle_only is False
    assert defaults.idle_seconds == 300
    assert defaults.suppress_when_locked is False

    # A name longer than the 15-character comm limit is dropped, not truncated.
    assert Profile.from_dict("P", {"suppress_process": "x" * 15}).suppress_process == "x" * 15
    assert Profile.from_dict("P", {"suppress_process": "x" * 16}).suppress_process == ""
    assert Profile.from_dict("P", {"suppress_process": 123}).suppress_process == ""
    assert Profile.from_dict("P", {"suppress_process": " mpv "}).suppress_process == "mpv"

    # Idle seconds are clamped and coerced.
    assert Profile.from_dict("P", {"idle_seconds": "700"}).idle_seconds == 700
    assert Profile.from_dict("P", {"idle_seconds": -5}).idle_seconds == 0
    assert Profile.from_dict("P", {"idle_seconds": 999_999}).idle_seconds == 86_400
    assert Profile.from_dict("P", {"idle_seconds": True}).idle_seconds == 300
    assert Profile.from_dict("P", {"idle_seconds": "garbage"}).idle_seconds == 300


def test_profile_excluded_images_round_trip_coerces_dedupes_and_bounds():
    profile = Profile.from_dict(
        "P",
        {
            "excluded_images": [
                " /a/b.png ",
                "/a/b.png",
                "/c/d.png",
                None,
                "",
                "x" * (MAX_EXCLUDED_PATH_LENGTH + 1),
            ]
        },
    )
    assert profile.excluded_images == ["/a/b.png", "/c/d.png"]
    assert Profile.from_dict("P", {}).excluded_images == []
    assert Profile.from_dict("P", {"excluded_images": "not-a-list"}).excluded_images == []

    data = Profile(name="P", excluded_images=["/a/b.png", "/c/d.png"]).to_dict()
    assert data["excluded_images"] == ["/a/b.png", "/c/d.png"]
    assert Profile.from_dict("P", data).excluded_images == ["/a/b.png", "/c/d.png"]

    capped = Profile.from_dict(
        "P",
        {"excluded_images": [f"/img/{idx}.png" for idx in range(MAX_EXCLUDED_IMAGES + 10)]},
    )
    assert len(capped.excluded_images) == MAX_EXCLUDED_IMAGES


def test_hotkey_bindings_round_trip_and_default_for_legacy_configs():
    # Configs written before 0.2.19 have no next/pause bindings at all.
    legacy = Profile.from_dict("P", {"black_hotkey": "<Ctrl>b"})
    assert legacy.black_hotkey == "<Ctrl>b"
    assert legacy.next_hotkey == "<Primary><Alt>n"
    assert legacy.pause_hotkey == "<Primary><Alt>p"

    profile = Profile(
        name="P",
        black_hotkey="<Ctrl>b",
        next_hotkey="<Super>x",
        pause_hotkey="<Alt>p",
    )
    data = profile.to_dict()
    assert data["next_hotkey"] == "<Super>x"
    assert data["pause_hotkey"] == "<Alt>p"
    reloaded = Profile.from_dict("P", data)
    assert (reloaded.black_hotkey, reloaded.next_hotkey, reloaded.pause_hotkey) == (
        "<Ctrl>b",
        "<Super>x",
        "<Alt>p",
    )


def test_hotkey_bindings_reject_unusable_saved_values():
    assert Profile.from_dict("P", {"next_hotkey": "   "}).next_hotkey == "<Primary><Alt>n"
    assert Profile.from_dict("P", {"pause_hotkey": "bad\nbinding"}).pause_hotkey == "<Primary><Alt>p"
    assert (
        Profile.from_dict("P", {"black_hotkey": "<Ctrl>" * (MAX_HOTKEY_LENGTH // 4 + 1)}).black_hotkey
        == "<Primary><Alt>b"
    )
    assert Profile.from_dict("P", {"next_hotkey": 42}).next_hotkey == "<Primary><Alt>n"


def test_redraw_on_topology_change_roundtrip_with_backward_compatible_default():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    assert defaults.get_profile().redraw_on_topology_change is True
    assert defaults.to_dict()["profiles"]["P"]["redraw_on_topology_change"] is True

    off = Config.from_dict({"active_profile": "P", "profiles": {"P": {"redraw_on_topology_change": False}}})
    assert off.get_profile().redraw_on_topology_change is False
    assert off.to_dict()["profiles"]["P"]["redraw_on_topology_change"] is False

    malformed = Config.from_dict({"active_profile": "P", "profiles": {"P": {"redraw_on_topology_change": "junk"}}})
    none_value = Config.from_dict({"active_profile": "P", "profiles": {"P": {"redraw_on_topology_change": None}}})
    assert malformed.get_profile().redraw_on_topology_change is True
    assert none_value.get_profile().redraw_on_topology_change is True


def test_fade_transition_roundtrip_with_backward_compatible_default():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    assert defaults.get_profile().fade_transition_seconds == 0.0
    assert defaults.to_dict()["profiles"]["P"]["fade_transition_seconds"] == 0.0

    faded = Config.from_dict({"active_profile": "P", "profiles": {"P": {"fade_transition_seconds": 2.5}}})
    assert faded.get_profile().fade_transition_seconds == 2.5
    assert faded.to_dict()["profiles"]["P"]["fade_transition_seconds"] == 2.5


def test_fade_transition_clamps_out_of_range_and_falls_back_on_malformed_values():
    high = Config.from_dict({"active_profile": "P", "profiles": {"P": {"fade_transition_seconds": 15.0}}})
    negative = Config.from_dict({"active_profile": "P", "profiles": {"P": {"fade_transition_seconds": -3.0}}})
    malformed = Config.from_dict({"active_profile": "P", "profiles": {"P": {"fade_transition_seconds": "junk"}}})
    none_value = Config.from_dict({"active_profile": "P", "profiles": {"P": {"fade_transition_seconds": None}}})
    nan_value = Config.from_dict({"active_profile": "P", "profiles": {"P": {"fade_transition_seconds": float("nan")}}})
    assert high.get_profile().fade_transition_seconds == 10.0
    assert negative.get_profile().fade_transition_seconds == 0.0
    assert malformed.get_profile().fade_transition_seconds == 0.0
    assert none_value.get_profile().fade_transition_seconds == 0.0
    assert nan_value.get_profile().fade_transition_seconds == 0.0


def test_pixabay_api_key_roundtrip_with_backward_compatible_default():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    assert defaults.get_profile().pixabay_api_key == ""
    assert defaults.to_dict()["profiles"]["P"]["pixabay_api_key"] == ""

    keyed = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"pixabay_api_key": "  free-key-123 "}}}
    )
    assert keyed.get_profile().pixabay_api_key == "free-key-123"
    assert keyed.to_dict()["profiles"]["P"]["pixabay_api_key"] == "free-key-123"


def test_pixabay_api_key_drops_unusable_values():
    # over-long keys are dropped, never truncated (a truncated key would
    # only fail at fetch time)
    too_long = Config.from_dict({"active_profile": "P", "profiles": {"P": {"pixabay_api_key": "x" * 129}}})
    assert too_long.get_profile().pixabay_api_key == ""
    boundary = Config.from_dict({"active_profile": "P", "profiles": {"P": {"pixabay_api_key": "x" * 128}}})
    assert boundary.get_profile().pixabay_api_key == "x" * 128
    with_whitespace = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"pixabay_api_key": "ab cd"}}}
    )
    assert with_whitespace.get_profile().pixabay_api_key == ""
    non_string = Config.from_dict({"active_profile": "P", "profiles": {"P": {"pixabay_api_key": 12345}}})
    assert non_string.get_profile().pixabay_api_key == ""
    none_value = Config.from_dict({"active_profile": "P", "profiles": {"P": {"pixabay_api_key": None}}})
    assert none_value.get_profile().pixabay_api_key == ""


def test_unsplash_api_key_roundtrip_with_backward_compatible_default():
    defaults = Config.from_dict({"active_profile": "P", "profiles": {"P": {}}})
    assert defaults.get_profile().unsplash_api_key == ""
    assert defaults.to_dict()["profiles"]["P"]["unsplash_api_key"] == ""

    keyed = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"unsplash_api_key": "  free-key-123 "}}}
    )
    assert keyed.get_profile().unsplash_api_key == "free-key-123"
    assert keyed.to_dict()["profiles"]["P"]["unsplash_api_key"] == "free-key-123"


def test_unsplash_api_key_drops_unusable_values():
    too_long = Config.from_dict({"active_profile": "P", "profiles": {"P": {"unsplash_api_key": "x" * 129}}})
    assert too_long.get_profile().unsplash_api_key == ""
    boundary = Config.from_dict({"active_profile": "P", "profiles": {"P": {"unsplash_api_key": "x" * 128}}})
    assert boundary.get_profile().unsplash_api_key == "x" * 128
    with_whitespace = Config.from_dict(
        {"active_profile": "P", "profiles": {"P": {"unsplash_api_key": "ab cd"}}}
    )
    assert with_whitespace.get_profile().unsplash_api_key == ""
    non_string = Config.from_dict({"active_profile": "P", "profiles": {"P": {"unsplash_api_key": 12345}}})
    assert non_string.get_profile().unsplash_api_key == ""
    none_value = Config.from_dict({"active_profile": "P", "profiles": {"P": {"unsplash_api_key": None}}})
    assert none_value.get_profile().unsplash_api_key == ""
