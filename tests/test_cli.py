import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from mint_background_switcher import __version__, cli
from mint_background_switcher.cli import build_parser
from mint_background_switcher.service import (
    NoRestorableBackgroundError,
    RestorableBackgroundMismatchError,
    RestorableBackgroundMissingError,
)


def test_version_flag_reports_package_version(capsys):
    parser = build_parser()

    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["--version"])

    assert exc.value.code == 0
    assert f"mint-background-switcher {__version__}" in capsys.readouterr().out


def test_help_lists_all_topics(capsys):
    from mint_background_switcher.help_topics import list_topics

    assert cli.main(["help"]) == 0
    out = capsys.readouterr().out
    for topic in list_topics():
        assert topic.key in out
        assert topic.title in out


def test_help_shows_a_topic_by_key_and_title_case_insensitively(capsys):
    from mint_background_switcher.help_topics import get_topic

    for lookup in ("black-screen", "Black Screen", "black screen"):
        assert cli.main(["help", lookup]) == 0
        out = capsys.readouterr().out
        topic = get_topic("black-screen")
        assert topic is not None
        assert topic.title in out
        assert topic.body in out


def test_help_unknown_topic_lists_available_keys_and_exits_nonzero(capsys):
    from mint_background_switcher.help_topics import list_topics

    assert cli.main(["help", "no-such-topic"]) != 0
    captured = capsys.readouterr()
    assert "no-such-topic" in captured.err
    for topic in list_topics():
        assert topic.key in captured.out


def test_save_current_command_passes_destination_and_force(monkeypatch, capsys, tmp_path):
    destination = tmp_path / "saved.png"
    calls = []

    def fake_save_current(path, *, overwrite=False):
        calls.append((path, overwrite))
        return destination

    monkeypatch.setattr(cli, "save_current_wallpaper", fake_save_current)

    assert cli.main(["save-current", str(destination), "--force"]) == 0
    assert calls == [(str(destination), True)]
    assert capsys.readouterr().out.strip() == str(destination)


def test_clear_background_command_passes_profile_color_and_dry_run(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    calls = []

    class _Result:
        profile = "P"
        wallpaper = tmp_path / "P-clear.png"
        images = []
        monitors = []
        applied = False
        action = "clear-background"
        lockscreen_note = ""
        overlay_note = ""
        post_switch_note = ""
        shuffle_note = ""
        source_note = ""
        restore_note = ""
        web_sources = []

    def fake_clear_background(profile, *, color="black", dry_run=False):
        calls.append((profile, color, dry_run))
        return _Result()

    monkeypatch.setattr(cli, "clear_background", fake_clear_background)

    assert cli.main(["clear-background", "--profile", "P", "--color", "#123456", "--dry-run"]) == 0
    assert calls == [("P", "#123456", True)]
    out = capsys.readouterr().out
    assert "action=clear-background" in out
    assert "applied=False" in out

    # The color default is "black" when --color is omitted.
    assert cli.main(["clear-background"]) == 0
    assert calls[-1] == (None, "black", False)


def test_clear_background_command_reports_unknown_color(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))

    def fake_clear_background(profile, *, color="black", dry_run=False):
        raise ValueError("unknown color 'nope' (use a name like 'black' or a #RRGGBB value)")

    monkeypatch.setattr(cli, "clear_background", fake_clear_background)

    assert cli.main(["clear-background", "--color", "nope"]) == 1
    err = capsys.readouterr().err
    assert "unknown color" in err


def test_pause_toggle_command_flips_paused_flag(monkeypatch, tmp_path):
    from mint_background_switcher.state import load_state

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    assert cli.main(["pause-toggle"]) == 0
    assert load_state().paused is True
    assert cli.main(["pause-toggle"]) == 0
    assert load_state().paused is False


def test_register_hotkey_dry_run_selects_action(monkeypatch, tmp_path, capsys):
    import mint_background_switcher.hotkeys as hotkeys
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P", next_hotkey="<Ctrl>n")}))
    monkeypatch.setattr(hotkeys.shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(hotkeys, "source_wrapper_argv", lambda: ["/tmp/mbs"])

    assert cli.main(["register-hotkey", "--action", "next", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "/tmp/mbs next" in out
    assert hotkeys.HOTKEY_ACTIONS["next"].custom_path in out

    assert cli.main(["register-hotkey", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "/tmp/mbs black-screen" in out
    assert "pause-toggle" not in out


def test_register_hotkey_all_dry_run_covers_every_action(monkeypatch, tmp_path, capsys):
    import mint_background_switcher.hotkeys as hotkeys
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))
    monkeypatch.setattr(hotkeys.shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(hotkeys, "source_wrapper_argv", lambda: ["/tmp/mbs"])

    assert cli.main(["register-hotkey", "--all", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "#next " in out
    assert "#pause-resume " in out
    assert "#black-screen " in out


def test_register_hotkey_all_rejects_explicit_binding(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    with pytest.raises(SystemExit) as exc:
        cli.main(["register-hotkey", "--all", "--binding", "<Ctrl>b", "--dry-run"])
    assert exc.value.code == 2


def test_web_source_add_list_remove_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    assert cli.main(["web-source", "add", "https://example.com/a.jpg"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"profile": "P", "web_sources": [{"type": "url", "url": "https://example.com/a.jpg"}]}

    # duplicates and invalid URLs are rejected without mutating the profile
    assert cli.main(["web-source", "add", "https://example.com/a.jpg"]) == 1
    assert cli.main(["web-source", "add", "ftp://example.com/a.jpg"]) == 1
    assert cli.main(["web-source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"] == [{"type": "url", "url": "https://example.com/a.jpg"}]

    assert cli.main(["web-source", "remove", "https://example.com/a.jpg"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"] == []
    assert cli.main(["web-source", "remove", "https://example.com/a.jpg"]) == 1


def test_web_source_add_feed_flag_stores_feed_type(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    assert cli.main(["web-source", "add", "https://example.com/feed.rss", "--feed"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "P",
        "web_sources": [{"type": "feed", "url": "https://example.com/feed.rss"}],
    }

    # without --flag the same URL would be a direct image entry; the feed URL is already listed
    assert cli.main(["web-source", "add", "https://example.com/feed.rss"]) == 1
    assert cli.main(["web-source", "add", "ftp://example.com/feed.rss", "--feed"]) == 1
    assert cli.main(["web-source", "remove", "https://example.com/feed.rss"]) == 0


def test_web_source_add_wallhaven_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # no filters: the bare search listing URL
    assert cli.main(["web-source", "add-wallhaven"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "P",
        "web_sources": [{"type": "wallhaven", "url": "https://wallhaven.cc/api/v1/search"}],
    }

    # filters build the query string; duplicates are rejected
    assert (
        cli.main(
            [
                "web-source",
                "add-wallhaven",
                "--q",
                "landscape sunset",
                "--atleast",
                "1920x1080",
                "--colors",
                "0066cc,ea4c88",
                "--sort",
                "views",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"] == [
        {"type": "wallhaven", "url": "https://wallhaven.cc/api/v1/search"},
        {
            "type": "wallhaven",
            "url": (
                "https://wallhaven.cc/api/v1/search"
                "?q=landscape+sunset&atleast=1920x1080&colors=0066cc%2Cea4c88&sorting=views"
            ),
        },
    ]
    assert (
        cli.main(["web-source", "add-wallhaven", "--q", "landscape sunset", "--atleast", "1920x1080", "--colors", "0066cc,ea4c88", "--sort", "views"])
        == 1
    )

    # invalid fields are rejected without mutating the profile
    assert cli.main(["web-source", "add-wallhaven", "--atleast", "10x10"]) == 1
    with pytest.raises(SystemExit) as exc:  # unknown --sort choice is an argparse error
        cli.main(["web-source", "add-wallhaven", "--sort", "popular"])
    assert exc.value.code == 2
    assert cli.main(["web-source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["web_sources"]) == 2

    assert (
        cli.main(
            [
                "web-source",
                "remove",
                "https://wallhaven.cc/api/v1/search?q=landscape+sunset&atleast=1920x1080&colors=0066cc%2Cea4c88&sorting=views",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"] == [{"type": "wallhaven", "url": "https://wallhaven.cc/api/v1/search"}]


def test_web_source_add_pixabay_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # no filters: the bare most-popular listing
    assert cli.main(["web-source", "add-pixabay"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "P",
        "web_sources": [
            {"type": "pixabay", "url": "https://pixabay.com/api/?safesearch=true&per_page=10"}
        ],
    }

    # filters build the query string; duplicates are rejected
    assert (
        cli.main(
            [
                "web-source",
                "add-pixabay",
                "--q",
                "landscape sunset",
                "--orientation",
                "horizontal",
                "--category",
                "backgrounds",
                "--min-width",
                "1920",
                "--order",
                "latest",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"][1] == {
        "type": "pixabay",
        "url": (
            "https://pixabay.com/api/"
            "?q=landscape+sunset&orientation=horizontal&category=backgrounds"
            "&min_width=1920&order=latest&safesearch=true&per_page=10"
        ),
    }
    assert (
        cli.main(
            [
                "web-source",
                "add-pixabay",
                "--q",
                "landscape sunset",
                "--orientation",
                "horizontal",
                "--category",
                "backgrounds",
                "--min-width",
                "1920",
                "--order",
                "latest",
            ]
        )
        == 1
    )

    # invalid fields are rejected without mutating the profile
    assert cli.main(["web-source", "add-pixabay", "--min-width", "100001"]) == 1
    with pytest.raises(SystemExit) as exc:  # unknown --order choice is an argparse error
        cli.main(["web-source", "add-pixabay", "--order", "oldest"])
    assert exc.value.code == 2
    assert cli.main(["web-source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["web_sources"]) == 2


def test_web_source_pixabay_key_set_show_clear_never_prints_the_key(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, load_config, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # set stores the key and reports only whether one is set
    assert cli.main(["web-source", "pixabay-key", "freekey-123"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "pixabay_api_key_set": True}
    assert "freekey-123" not in raw

    # show reports the same state without the value
    assert cli.main(["web-source", "pixabay-key"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "pixabay_api_key_set": True}
    assert "freekey-123" not in raw

    saved = load_config(create=False)
    assert saved.get_profile().pixabay_api_key == "freekey-123"

    # unusable values are stored as empty and reported as not set
    assert cli.main(["web-source", "pixabay-key", "ab cd"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "pixabay_api_key_set": False}
    assert "ab cd" not in raw
    assert load_config(create=False).get_profile().pixabay_api_key == ""

    # clear removes it; clearing and setting at once is rejected
    assert cli.main(["web-source", "pixabay-key", "freekey-123", "--clear"]) == 1
    assert "freekey-123" not in capsys.readouterr().out
    assert cli.main(["web-source", "pixabay-key", "--clear"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "pixabay_api_key_set": False}
    assert load_config(create=False).get_profile().pixabay_api_key == ""


def test_web_source_refresh_failure_output_never_contains_pixabay_key(monkeypatch, tmp_path, capsys):
    # The real _fetch_url embeds the full request URL (which carries the
    # profile's API key) in its error text; the CLI refresh output must
    # still never contain the key.
    from mint_background_switcher import sources as sources_module
    from mint_background_switcher.config import Config, Profile, save_config
    from mint_background_switcher.sources import WebSourceFetchError

    key = "secretkey-9876543210"
    search_url = "https://pixabay.com/api/?q=landscape"
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    work = tmp_path / "work"
    work.mkdir()
    (work / ".mint-background-switcher-storage.json").write_text(
        json.dumps({"application": "mint-background-switcher", "schema": 1}), encoding="utf-8"
    )
    cfg = Config(active_profile="P", profiles={"P": Profile(name="P")})
    cfg.working_directory = str(work)
    cfg.get_profile("P").web_sources = [{"type": "pixabay", "url": search_url}]
    cfg.get_profile("P").pixabay_api_key = key
    save_config(cfg)

    def boom(url, *args, **kwargs):
        raise WebSourceFetchError(
            f"<urlopen error [Errno -3] Temporary failure in name resolution> ({url})"
        )

    monkeypatch.setattr(sources_module, "_fetch_url", boom)
    assert cli.main(["web-source", "refresh"]) == 0
    raw = capsys.readouterr().out
    assert key not in raw
    assert "key=" not in raw
    assert search_url in raw
    assert "Temporary failure in name resolution" in raw


def test_web_source_add_unsplash_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # no filters: the bare most-relevant listing
    assert cli.main(["web-source", "add-unsplash"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "P",
        "web_sources": [
            {"type": "unsplash", "url": "https://api.unsplash.com/search/photos?per_page=10"}
        ],
    }

    # filters build the query string; duplicates are rejected
    assert (
        cli.main(
            [
                "web-source",
                "add-unsplash",
                "--q",
                "landscape sunset",
                "--orientation",
                "landscape",
                "--min-width",
                "1920",
                "--order",
                "latest",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"][1] == {
        "type": "unsplash",
        "url": (
            "https://api.unsplash.com/search/photos"
            "?query=landscape+sunset&orientation=landscape&min_width=1920&order_by=latest&per_page=10"
        ),
    }
    assert (
        cli.main(
            [
                "web-source",
                "add-unsplash",
                "--q",
                "landscape sunset",
                "--orientation",
                "landscape",
                "--min-width",
                "1920",
                "--order",
                "latest",
            ]
        )
        == 1
    )

    # invalid fields are rejected without mutating the profile
    assert cli.main(["web-source", "add-unsplash", "--min-width", "100001"]) == 1
    with pytest.raises(SystemExit) as exc:  # unknown --order choice is an argparse error
        cli.main(["web-source", "add-unsplash", "--order", "oldest"])
    assert exc.value.code == 2
    assert cli.main(["web-source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["web_sources"]) == 2


def test_web_source_unsplash_key_set_show_clear_never_prints_the_key(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, load_config, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # set stores the key and reports only whether one is set
    assert cli.main(["web-source", "unsplash-key", "freekey-123"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "unsplash_api_key_set": True}
    assert "freekey-123" not in raw

    # show reports the same state without the value
    assert cli.main(["web-source", "unsplash-key"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "unsplash_api_key_set": True}
    assert "freekey-123" not in raw

    saved = load_config(create=False)
    assert saved.get_profile().unsplash_api_key == "freekey-123"

    # unusable values are stored as empty and reported as not set
    assert cli.main(["web-source", "unsplash-key", "ab cd"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "unsplash_api_key_set": False}
    assert "ab cd" not in raw
    assert load_config(create=False).get_profile().unsplash_api_key == ""

    # clear removes it; clearing and setting at once is rejected
    assert cli.main(["web-source", "unsplash-key", "freekey-123", "--clear"]) == 1
    assert "freekey-123" not in capsys.readouterr().out
    assert cli.main(["web-source", "unsplash-key", "--clear"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "unsplash_api_key_set": False}
    assert load_config(create=False).get_profile().unsplash_api_key == ""


def test_web_source_refresh_failure_output_never_contains_unsplash_key(monkeypatch, tmp_path, capsys):
    # The real _fetch_url embeds the full request URL in its error text. For
    # Unsplash the request URL is the bare stored search URL (the key
    # travels in an Authorization header), so the CLI refresh output must
    # never contain the key.
    from mint_background_switcher import sources as sources_module
    from mint_background_switcher.config import Config, Profile, save_config
    from mint_background_switcher.sources import WebSourceFetchError

    key = "secretkey-9876543210"
    search_url = "https://api.unsplash.com/search/photos?query=landscape"
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    work = tmp_path / "work"
    work.mkdir()
    (work / ".mint-background-switcher-storage.json").write_text(
        json.dumps({"application": "mint-background-switcher", "schema": 1}), encoding="utf-8"
    )
    cfg = Config(active_profile="P", profiles={"P": Profile(name="P")})
    cfg.working_directory = str(work)
    cfg.get_profile("P").web_sources = [{"type": "unsplash", "url": search_url}]
    cfg.get_profile("P").unsplash_api_key = key
    save_config(cfg)

    def boom(url, *args, **kwargs):
        raise WebSourceFetchError(
            f"<urlopen error [Errno -3] Temporary failure in name resolution> ({url})"
        )

    monkeypatch.setattr(sources_module, "_fetch_url", boom)
    assert cli.main(["web-source", "refresh"]) == 0
    raw = capsys.readouterr().out
    assert key not in raw
    assert "client_id" not in raw
    assert "Client-ID" not in raw
    assert search_url in raw
    assert "Temporary failure in name resolution" in raw


def test_web_source_add_flickr_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # no filters: the bare listing (the API then returns its default order)
    assert cli.main(["web-source", "add-flickr"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "P",
        "web_sources": [
            {
                "type": "flickr",
                "url": "https://api.flickr.com/services/rest/?method=flickr.photos.search&per_page=10",
            }
        ],
    }

    # filters build the query string; duplicates are rejected
    assert (
        cli.main(
            [
                "web-source",
                "add-flickr",
                "--q",
                "landscape sunset",
                "--sort",
                "interestingness-desc",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"][1] == {
        "type": "flickr",
        "url": (
            "https://api.flickr.com/services/rest/"
            "?method=flickr.photos.search&text=landscape+sunset&sort=interestingness-desc&per_page=10"
        ),
    }
    assert (
        cli.main(
            [
                "web-source",
                "add-flickr",
                "--q",
                "landscape sunset",
                "--sort",
                "interestingness-desc",
            ]
        )
        == 1
    )

    # invalid fields are rejected without mutating the profile
    assert cli.main(["web-source", "add-flickr", "--q", "x" * 101]) == 1
    with pytest.raises(SystemExit) as exc:  # unknown --sort choice is an argparse error
        cli.main(["web-source", "add-flickr", "--sort", "oldest"])
    assert exc.value.code == 2
    assert cli.main(["web-source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["web_sources"]) == 2


def test_web_source_flickr_key_set_show_clear_never_prints_the_key(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, load_config, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # set stores the key and reports only whether one is set
    assert cli.main(["web-source", "flickr-key", "freekey-123"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "flickr_api_key_set": True}
    assert "freekey-123" not in raw

    # show reports the same state without the value
    assert cli.main(["web-source", "flickr-key"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "flickr_api_key_set": True}
    assert "freekey-123" not in raw

    saved = load_config(create=False)
    assert saved.get_profile().flickr_api_key == "freekey-123"

    # unusable values are stored as empty and reported as not set
    assert cli.main(["web-source", "flickr-key", "ab cd"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "flickr_api_key_set": False}
    assert "ab cd" not in raw
    assert load_config(create=False).get_profile().flickr_api_key == ""

    # clear removes it; clearing and setting at once is rejected
    assert cli.main(["web-source", "flickr-key", "freekey-123", "--clear"]) == 1
    assert "freekey-123" not in capsys.readouterr().out
    assert cli.main(["web-source", "flickr-key", "--clear"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "flickr_api_key_set": False}
    assert load_config(create=False).get_profile().flickr_api_key == ""


def test_web_source_refresh_failure_output_never_contains_flickr_key(monkeypatch, tmp_path, capsys):
    # The real _fetch_url embeds the full request URL in its error text.
    # For Flickr the request URL carries the profile's key, so the CLI
    # refresh output must contain only the stored keyless search URL.
    from mint_background_switcher import sources as sources_module
    from mint_background_switcher.config import Config, Profile, save_config
    from mint_background_switcher.sources import WebSourceFetchError

    key = "secretkey-9876543210"
    search_url = "https://api.flickr.com/services/rest/?method=flickr.photos.search&text=landscape&per_page=10"
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    work = tmp_path / "work"
    work.mkdir()
    (work / ".mint-background-switcher-storage.json").write_text(
        json.dumps({"application": "mint-background-switcher", "schema": 1}), encoding="utf-8"
    )
    cfg = Config(active_profile="P", profiles={"P": Profile(name="P")})
    cfg.working_directory = str(work)
    cfg.get_profile("P").web_sources = [{"type": "flickr", "url": search_url}]
    cfg.get_profile("P").flickr_api_key = key
    save_config(cfg)

    def boom(url, *args, **kwargs):
        raise WebSourceFetchError(
            f"<urlopen error [Errno -3] Temporary failure in name resolution> ({url})"
        )

    monkeypatch.setattr(sources_module, "_fetch_url", boom)
    assert cli.main(["web-source", "refresh"]) == 0
    raw = capsys.readouterr().out
    assert key not in raw
    assert "api_key" not in raw
    assert search_url in raw
    assert "Temporary failure in name resolution" in raw


def test_web_source_add_immich_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # defaults: the bare listing URL (newest first, all pictures)
    assert cli.main(["web-source", "add-immich", "--server", "http://localhost:2283"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "P",
        "web_sources": [
            {"type": "immich", "url": "http://localhost:2283/api/search/metadata"},
        ],
    }

    # filters build the query string; duplicates are rejected
    assert (
        cli.main(
            [
                "web-source",
                "add-immich",
                "--server",
                "http://photo.home.lan:2283/immich",
                "--order",
                "asc",
                "--favorites",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["web_sources"][1] == {
        "type": "immich",
        "url": "http://photo.home.lan:2283/immich/api/search/metadata?order=asc&favorites=1",
    }
    assert (
        cli.main(
            [
                "web-source",
                "add-immich",
                "--server",
                "http://photo.home.lan:2283/immich",
                "--order",
                "asc",
                "--favorites",
            ]
        )
        == 1
    )

    # invalid fields are rejected without mutating the profile
    assert cli.main(["web-source", "add-immich", "--server", "not a url"]) == 1
    assert cli.main(["web-source", "add-immich", "--server", "http://localhost:2283/api/search/metadata"]) == 1
    with pytest.raises(SystemExit) as exc:  # unknown --order choice is an argparse error
        cli.main(["web-source", "add-immich", "--server", "http://localhost:2283", "--order", "oldest"])
    assert exc.value.code == 2
    assert cli.main(["web-source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["web_sources"]) == 2


def test_web_source_immich_key_set_show_clear_never_prints_the_key(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, load_config, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    # set stores the key and reports only whether one is set
    assert cli.main(["web-source", "immich-key", "secretkey-123"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "immich_api_key_set": True}
    assert "secretkey-123" not in raw

    # show reports the same state without the value
    assert cli.main(["web-source", "immich-key"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "immich_api_key_set": True}
    assert "secretkey-123" not in raw

    saved = load_config(create=False)
    assert saved.get_profile().immich_api_key == "secretkey-123"

    # unusable values are stored as empty and reported as not set
    assert cli.main(["web-source", "immich-key", "ab cd"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "immich_api_key_set": False}
    assert "ab cd" not in raw
    assert load_config(create=False).get_profile().immich_api_key == ""

    # clear removes it; clearing and setting at once is rejected
    assert cli.main(["web-source", "immich-key", "secretkey-123", "--clear"]) == 1
    assert "secretkey-123" not in capsys.readouterr().out
    assert cli.main(["web-source", "immich-key", "--clear"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw) == {"profile": "P", "immich_api_key_set": False}
    assert load_config(create=False).get_profile().immich_api_key == ""


def test_web_source_refresh_failure_output_never_contains_immich_key(monkeypatch, tmp_path, capsys):
    # The key travels only in request headers, so no request URL carries it;
    # the CLI refresh output must contain only the stored keyless search URL.
    from mint_background_switcher import sources as sources_module
    from mint_background_switcher.config import Config, Profile, save_config
    from mint_background_switcher.sources import WebSourceFetchError

    key = "secretkey-9876543210"
    search_url = "http://localhost:2283/api/search/metadata"
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    work = tmp_path / "work"
    work.mkdir()
    (work / ".mint-background-switcher-storage.json").write_text(
        json.dumps({"application": "mint-background-switcher", "schema": 1}), encoding="utf-8"
    )
    cfg = Config(active_profile="P", profiles={"P": Profile(name="P")})
    cfg.working_directory = str(work)
    cfg.get_profile("P").web_sources = [{"type": "immich", "url": search_url}]
    cfg.get_profile("P").immich_api_key = key
    save_config(cfg)

    # The listing POST goes through the immich fetcher (urllib directly,
    # GET-only _fetch_url is never touched); its error echo carries the
    # keyless URL only.
    def boom_fetcher(_key, proxy=""):
        def fetcher(url):
            raise WebSourceFetchError(
                f"<urlopen error [Errno -3] Temporary failure in name resolution> ({url})"
            )

        return fetcher

    monkeypatch.setattr(sources_module, "_immich_listing_fetcher", boom_fetcher)
    assert cli.main(["web-source", "refresh"]) == 0
    raw = capsys.readouterr().out
    assert key not in raw
    assert "x-api-key" not in raw
    assert search_url in raw
    assert "Temporary failure in name resolution" in raw


def test_exclude_path_add_list_remove_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    folder = str(tmp_path / "wallpapers")
    single = str(tmp_path / "skip.png")

    # add normalizes trailing slashes and reports the profile's current list
    assert cli.main(["exclude-path", "add", f"{folder}/"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"profile": "P", "added": [folder], "excluded_paths": [folder]}

    # duplicates are a no-op (not an error)
    assert cli.main(["exclude-path", "add", folder]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["added"] == []
    assert out["excluded_paths"] == [folder]

    assert cli.main(["exclude-path", "add", single]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["excluded_paths"] == [folder, single]
    assert cli.main(["exclude-path", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"profile": "P", "excluded_paths": [folder, single]}

    # relative paths are rejected without mutating the profile
    assert cli.main(["exclude-path", "add", "relative/path"]) == 1
    err = capsys.readouterr().err
    assert "absolute" in err
    assert cli.main(["exclude-path", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"profile": "P", "excluded_paths": [folder, single]}

    assert cli.main(["exclude-path", "remove", folder, single]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["removed"] == [folder, single]
    assert out["excluded_paths"] == []

    # removing something not excluded is a no-op, not an error
    assert cli.main(["exclude-path", "remove", "/never/added"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["removed"] == []


def test_source_disable_enable_list_round_trip(monkeypatch, tmp_path, capsys):
    from mint_background_switcher.config import Config, Profile, save_config

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    save_config(Config(active_profile="P", profiles={"P": Profile(name="P")}))

    folder = str(tmp_path / "wallpapers")
    single = str(tmp_path / "keep.png")
    cfg = Config(active_profile="P", profiles={"P": Profile(name="P", shared_folders=[folder, single])})
    save_config(cfg)

    # list reports every shared source with its enabled state and whether
    # it is currently reachable (neither path exists yet, so both are
    # unavailable)
    assert cli.main(["source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "profile": "P",
        "shared_sources": [
            {"source": folder, "enabled": True, "available": False},
            {"source": single, "enabled": True, "available": False},
        ],
    }

    # creating the sources flips their availability live in the list
    Path(folder).mkdir(parents=True, exist_ok=True)
    Path(single).write_bytes(b"not-a-picture-yet")
    assert cli.main(["source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert all(entry["available"] is True for entry in out["shared_sources"])

    # disable normalizes trailing slashes and reports the source as disabled
    assert cli.main(["source", "disable", f"{folder}/"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] == folder
    assert out["shared_sources"] == [
        {"source": folder, "enabled": False, "available": True},
        {"source": single, "enabled": True, "available": True},
    ]

    # re-enabling restores the enabled state
    assert cli.main(["source", "enable", folder]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["changed"] == folder
    assert out["shared_sources"][0]["enabled"] is True

    # disabling a path that is not a listed source fails without mutating
    assert cli.main(["source", "disable", str(tmp_path / "missing.png")]) == 1
    err = capsys.readouterr().err
    assert "not a source in the profile" in err

    # relative paths are rejected
    assert cli.main(["source", "disable", "relative/path"]) == 1
    assert "absolute" in capsys.readouterr().err
    assert cli.main(["source", "list"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert all(entry["enabled"] for entry in out["shared_sources"])


def _restore_result(restore_note: str, applied: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        action="restore-background",
        profile="P",
        wallpaper=None,
        monitors=[object(), object()],
        images=[],
        applied=applied,
        lockscreen_note=None,
        overlay_note=None,
        post_switch_note=None,
        shuffle_note=None,
        restore_note=restore_note,
        web_sources=None,
    )


def test_restore_background_command_prints_result(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(
        cli,
        "restore_background",
        lambda *a, **kw: _restore_result("restored image /home/user/bg.png on cinnamon"),
    )

    assert cli.main(["restore-background"]) == 0
    out = capsys.readouterr().out
    assert "action=restore-background" in out
    assert "wallpaper=-" in out
    assert "monitors=2" in out
    assert "applied=True" in out
    assert "restored=restored image /home/user/bg.png on cinnamon" in out


def test_restore_background_command_passes_profile_and_dry_run(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    calls = []

    def fake_restore(profile, *, dry_run):
        calls.append((profile, dry_run))
        return _restore_result("dry-run-restore:cinnamon:image", applied=False)

    monkeypatch.setattr(cli, "restore_background", fake_restore)

    assert cli.main(["restore-background", "--profile", "P", "--dry-run"]) == 0
    assert calls == [("P", True)]
    assert "applied=False" in capsys.readouterr().out


def test_restore_background_command_reports_no_record(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))

    def fake_restore(*_a, **_kw):
        raise NoRestorableBackgroundError("No pre-MBS background was recorded on this machine.")

    monkeypatch.setattr(cli, "restore_background", fake_restore)

    assert cli.main(["restore-background"]) == 1
    captured = capsys.readouterr()
    assert "error: No pre-MBS background was recorded on this machine." in captured.err
    assert captured.out == ""


def test_restore_background_command_reports_missing_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))

    def fake_restore(*_a, **_kw):
        raise RestorableBackgroundMissingError("Recorded background file is missing: /home/user/bg.png")

    monkeypatch.setattr(cli, "restore_background", fake_restore)

    assert cli.main(["restore-background"]) == 1
    assert "error: Recorded background file is missing: /home/user/bg.png" in capsys.readouterr().err


def test_restore_background_command_reports_desktop_mismatch(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))

    def fake_restore(*_a, **_kw):
        raise RestorableBackgroundMismatchError(
            "The recorded background was set on a different desktop (mate, current: cinnamon)."
        )

    monkeypatch.setattr(cli, "restore_background", fake_restore)

    assert cli.main(["restore-background"]) == 1
    assert "different desktop" in capsys.readouterr().err


def test_parser_accepts_restore_background_subcommand():
    args = build_parser().parse_args(["restore-background", "--profile", "P", "--dry-run"])
    assert args.command == "restore-background"
    assert args.profile == "P"
    assert args.dry_run is True
