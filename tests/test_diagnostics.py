"""Tests for the read-only diagnostics report (Settings + CLI)."""

import json
from pathlib import Path

import pytest

from mint_background_switcher import cli, diagnostics
from mint_background_switcher.config import Config, Profile, load_config, save_config

# A valid (saveable) web source URL whose path, query, and fragment must
# never appear in a shareable report.
WEIRD_URL = "https://photos.example.com/private/feed?token=abc123&x=1#frag"
MASKED_URL = "https://photos.example.com"


def _write_profile_config(root: Path) -> None:
    profile = Profile(
        name="Default",
        mode="span",
        shared_folders=[str(root / "pics")],
        web_sources=[{"type": "url", "url": WEIRD_URL}],
        post_switch_command="notify-send hi",
        suppress_on_battery=True,
    )
    config = Config(active_profile="Default", profiles={"Default": profile})
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "pics").mkdir(exist_ok=True)
    save_config(config)


def test_mask_web_url_strips_path_query_userinfo_and_credentials():
    assert diagnostics.mask_web_url(WEIRD_URL) == MASKED_URL
    assert diagnostics.mask_web_url("https://example.com:8443/a/b?c=d") == "https://example.com:8443"
    assert diagnostics.mask_web_url("http://localhost:8080/pictures") == "http://localhost:8080"
    assert diagnostics.mask_web_url("ftp://files.example.com/x.png") == "<unparseable URL>"
    assert diagnostics.mask_web_url("not a url at all") == "<unparseable URL>"
    assert diagnostics.mask_web_url("") == "<empty>"
    assert diagnostics.mask_web_url(None) == "<empty>"
    assert diagnostics.mask_web_url("://broken") == "<unparseable URL>"


def test_cli_diagnostics_masks_web_urls_and_omits_post_switch_command(monkeypatch, tmp_path, capsys):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    _write_profile_config(tmp_path)

    assert cli.main(["diagnostics"]) == 0
    output = capsys.readouterr().out

    assert "Mint Background Switcher diagnostics" in output
    assert MASKED_URL in output
    # No part of the original URL beyond scheme://host may leak.
    for fragment in ("/private/feed", "token=abc123", "&x=1", "#frag"):
        assert fragment not in output
    # The post-switch command value is never included.
    assert "notify-send" not in output
    assert "Post-switch command: set" in output
    # Report sections must all be present.
    for section in (
        "Product",
        "Desktop",
        "Installation",
        "Working directory",
        "Runtime state",
        "Profiles",
        "Tools",
        "Condition detectors",
        "Hotkeys",
        "Autostart",
        "Web source cache",
        "Startup log",
    ):
        assert section in output
    assert "did not change any settings or state" in output


def test_cli_diagnostics_json_is_parseable_and_matches_text_sections(monkeypatch, tmp_path, capsys):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    _write_profile_config(tmp_path)

    assert cli.main(["diagnostics", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["product"]["version"]
    assert report["product"]["name"] == "Mint Background Switcher"
    assert report["profiles"]["profiles"][0]["web_sources"][0]["masked_url"] == MASKED_URL
    assert report["profiles"]["profiles"][0]["post_switch_command"] == "set"
    assert "desktop" in report and "conditions_now" in report and "startup_log_tail" in report


def test_cli_diagnostics_counts_wallhaven_searches_and_masks_them(monkeypatch, tmp_path, capsys):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    search_url = "https://wallhaven.cc/api/v1/search?q=landscape&sunset&sorting=views"
    profile = Profile(
        name="Default",
        mode="span",
        shared_folders=[],
        web_sources=[
            {"type": "feed", "url": "https://example.com/gallery.rss"},
            {"type": "wallhaven", "url": search_url},
        ],
    )
    save_config(Config(active_profile="Default", profiles={"Default": profile}))

    assert cli.main(["diagnostics"]) == 0
    output = capsys.readouterr().out

    assert "Web sources: 2 (1 feed(s), 1 Wallhaven search(es), 0 Pixabay search(es), 0 Unsplash search(es), 0 Flickr search(es), 0 Immich search(es)), shown masked" in output
    assert "https://wallhaven.cc (Wallhaven search)" in output
    assert "https://example.com (feed)" in output
    # No part of the search query may leak into the shareable report.
    for fragment in ("q=landscape", "sunset", "sorting=views"):
        assert fragment not in output


def test_cli_diagnostics_counts_unsplash_searches_and_masks_them(monkeypatch, tmp_path, capsys):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    search_url = "https://api.unsplash.com/search/photos?query=landscape"
    profile = Profile(
        name="Default",
        mode="span",
        shared_folders=[],
        web_sources=[
            {"type": "unsplash", "url": search_url},
        ],
        unsplash_api_key="unsplash-secret-key-123",
    )
    save_config(Config(active_profile="Default", profiles={"Default": profile}))

    assert cli.main(["diagnostics"]) == 0
    output = capsys.readouterr().out

    assert "Web sources: 1 (0 feed(s), 0 Wallhaven search(es), 0 Pixabay search(es), 1 Unsplash search(es), 0 Flickr search(es), 0 Immich search(es)), shown masked" in output
    assert "https://api.unsplash.com (Unsplash search)" in output
    assert "Unsplash API key: set (value never included)" in output
    # No part of the search query or the key may leak into the shareable report.
    for fragment in ("query=landscape", "unsplash-secret-key-123"):
        assert fragment not in output


def test_cli_diagnostics_counts_flickr_searches_and_masks_them(monkeypatch, tmp_path, capsys):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    search_url = "https://api.flickr.com/services/rest/?method=flickr.photos.search&text=landscape&per_page=10"
    profile = Profile(
        name="Default",
        mode="span",
        shared_folders=[],
        web_sources=[
            {"type": "flickr", "url": search_url},
        ],
        flickr_api_key="flickr-secret-key-123",
    )
    save_config(Config(active_profile="Default", profiles={"Default": profile}))

    assert cli.main(["diagnostics"]) == 0
    output = capsys.readouterr().out

    assert "Web sources: 1 (0 feed(s), 0 Wallhaven search(es), 0 Pixabay search(es), 0 Unsplash search(es), 1 Flickr search(es), 0 Immich search(es)), shown masked" in output
    assert "https://api.flickr.com (Flickr search)" in output
    assert "Flickr API key: set (value never included)" in output
    # No part of the search query, the key, or the key parameter may leak
    # into the shareable report.
    for fragment in ("text=landscape", "flickr-secret-key-123", "api_key="):
        assert fragment not in output


def test_cli_diagnostics_counts_immich_searches_and_masks_them(monkeypatch, tmp_path, capsys):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    search_url = "http://localhost:2283/api/search/metadata?order=asc&favorites=1"
    profile = Profile(
        name="Default",
        mode="span",
        shared_folders=[],
        web_sources=[
            {"type": "immich", "url": search_url},
        ],
        immich_api_key="immich-secret-key-123",
    )
    save_config(Config(active_profile="Default", profiles={"Default": profile}))

    assert cli.main(["diagnostics"]) == 0
    output = capsys.readouterr().out

    assert "Web sources: 1 (0 feed(s), 0 Wallhaven search(es), 0 Pixabay search(es), 0 Unsplash search(es), 0 Flickr search(es), 1 Immich search(es)), shown masked" in output
    assert "http://localhost:2283 (Immich search)" in output
    assert "Immich API key: set (value never included)" in output
    # No part of the search query, the key, or the key header may leak into
    # the shareable report.
    for fragment in ("order=asc", "favorites=1", "immich-secret-key-123", "x-api-key"):
        assert fragment not in output


def test_cli_diagnostics_output_writes_file_atomically(monkeypatch, tmp_path, capsys):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    _write_profile_config(tmp_path)
    target = tmp_path / "out" / "report.txt"

    assert cli.main(["diagnostics", "--output", str(target)]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed == str(target)
    text = target.read_text(encoding="utf-8")
    assert text.startswith("Mint Background Switcher diagnostics")
    assert MASKED_URL in text
    # A JSON destination gets JSON content.
    json_target = tmp_path / "out" / "report.json"
    assert cli.main(["diagnostics", "--json", "--output", str(json_target)]) == 0
    assert json.loads(json_target.read_text(encoding="utf-8"))["product"]["name"]


def test_collect_diagnostics_never_mutates_config_or_state(monkeypatch, tmp_path):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    _write_profile_config(tmp_path)
    config_dir = tmp_path / "config"
    before = {path.name: path.read_bytes() for path in config_dir.iterdir()}

    report = diagnostics.collect_diagnostics()

    after = {path.name: path.read_bytes() for path in config_dir.iterdir()}
    assert after == before
    assert "error" not in report.get("profiles", {})


def test_collect_diagnostics_is_fail_open_per_section(monkeypatch):
    monkeypatch.setattr(diagnostics, "detect_desktop", lambda: (_ for _ in ()).throw(RuntimeError("boom")))

    report = diagnostics.collect_diagnostics()

    assert "error" in report["desktop"]
    # The failing desktop probe must not poison unrelated sections.
    assert "error" not in report["product"]
    assert "error" not in report["installation"]
    text = diagnostics.render_report(report)
    assert "Desktop" in text and "Product" in text


def test_render_report_survives_missing_sections():
    text = diagnostics.render_report({"product": {"version": "0.0.0"}})
    assert "Version: 0.0.0" in text
    assert "unavailable" in text
    # Every section header renders even when the probe produced no data.
    for section in ("Desktop", "Installation", "Working directory", "Runtime state", "Profiles", "Tools"):
        assert section in text


def test_write_report_replaces_atomically_and_supports_json(tmp_path):
    report = {"product": {"name": "Mint Background Switcher", "version": "0.2.52"}, "generated_at": "now"}
    target = tmp_path / "report.txt"
    written = diagnostics.write_report(target, report)
    assert written == target
    assert target.read_text(encoding="utf-8").startswith("Mint Background Switcher diagnostics")
    json_target = tmp_path / "report.json"
    diagnostics.write_report(json_target, report, as_json=True)
    assert json.loads(json_target.read_text(encoding="utf-8"))["product"]["version"] == "0.2.52"
    # No temp files are left behind in the destination directory.
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]


def test_write_report_failure_leaves_no_temp_file(monkeypatch, tmp_path):
    target = tmp_path / "report.txt"

    def broken_replace(_old, _new):
        raise OSError("disk full")

    monkeypatch.setattr(diagnostics.os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk full"):
        diagnostics.write_report(target, {"product": {"name": "x", "version": "0"}})
    assert not target.exists()
    assert not [p for p in tmp_path.iterdir() if p.suffix == ".tmp"]


def test_load_config_unchanged_after_report(monkeypatch, tmp_path):
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    _write_profile_config(tmp_path)
    before = load_config()

    diagnostics.collect_diagnostics()

    after = load_config()
    assert before.active_profile == after.active_profile
    assert before.get_profile().web_sources == after.get_profile().web_sources
