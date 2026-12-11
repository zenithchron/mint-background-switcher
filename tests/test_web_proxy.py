"""Tests for optional HTTP(S) proxy support (JBS parity, roadmap section 7).

Covers the proxy address validator, config persistence (round-trip,
fail-open coercion, reset/import semantics), proxy-aware downloads for web
picture sources and Public Collections (through a real local HTTP proxy
process), the CLI ``web-proxy`` subcommand, diagnostics reporting, and the
Settings UI surface.
"""

from __future__ import annotations

import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from mint_background_switcher import cli, config_io, diagnostics, public_collections, settings_ui
from mint_background_switcher.config import Config, Profile, load_config, save_config
from mint_background_switcher import service
from mint_background_switcher.sources import (
    WEB_SOURCE_TYPE,
    WebSourceFetchError,
    normalize_web_proxy,
    refresh_web_sources,
    web_source_cache_dir,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _minimal_jpeg() -> bytes:
    image = Image.new("RGB", (8, 8), (200, 30, 60))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


class _RecordingProxyHandler(BaseHTTPRequestHandler):
    """A minimal forward proxy: records absolute-form requests and returns a
    fixed payload; records and refuses CONNECT tunnels. Never resolves any
    hostname itself."""

    server_version = "MBSFakeProxy/1.0"

    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        self.server.requests.append(  # type: ignore[attr-defined]
            {"method": "GET", "path": self.path, "headers": dict(self.headers)}
        )
        payload = getattr(self.server, "payload", b"PROXIED")
        content_type = getattr(self.server, "content_type", "text/plain")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_CONNECT(self) -> None:  # noqa: N802
        # HTTPS through a proxy starts with a CONNECT tunnel request. Record the
        # tunnel target and refuse it, so routing is proven without any real
        # TLS peer or network access.
        self.server.requests.append(  # type: ignore[attr-defined]
            {"method": "CONNECT", "path": self.path, "headers": dict(self.headers)}
        )
        self.send_error(403, "test proxy refuses tunnels")

    def do_HEAD(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format, *args) -> None:  # keep test output quiet
        pass


@pytest.fixture()
def proxy_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RecordingProxyHandler)
    server.requests = []  # type: ignore[attr-defined]
    server.payload = b"PROXIED"  # type: ignore[attr-defined]
    server.content_type = "text/plain"  # type: ignore[attr-defined]
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def _proxy_url(server: ThreadingHTTPServer) -> str:
    host, port = server.server_address[:2]
    return f"http://{host}:{port}"


@pytest.fixture()
def isolated_config(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    return tmp_path


# ---------------------------------------------------------------------------
# normalize_web_proxy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("host:3128", "http://host:3128"),
        ("HTTP://Host:8080", "http://host:8080"),
        ("https://Proxy.EXAMPLE:3128", "https://proxy.example:3128"),
        ("  10.0.0.5:1080  ", "http://10.0.0.5:1080"),
        # Surrounding whitespace, including a pasted line ending, is ignored.
        ("http://host:8080\r\n", "http://host:8080"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalize_web_proxy_accepts(raw, expected):
    assert normalize_web_proxy(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        3128,
        "host",  # no port
        "host:0",
        "host:65536",
        "host:80abc",
        "host:-1",
        "ftp://host:21",
        "http://user:pass@host:8080",
        "http://[::1]:8080",
        "http://host:8080:9",
        "http:///8080",
        "http://host:8080/path",
        "http://host :8080",
        # Control characters inside the address (header injection) are rejected.
        "http://ho\rst:8080",
        "http://host:8080\r\nX-Injected: 1",
        "http://" + "a" * 254 + ":8080",
    ],
)
def test_normalize_web_proxy_rejects(raw):
    assert normalize_web_proxy(raw) is None


# ---------------------------------------------------------------------------
# Config persistence
# ---------------------------------------------------------------------------


def test_config_default_has_no_proxy():
    assert Config.default().web_proxy == ""


def test_config_round_trip_preserves_proxy():
    config = Config.default()
    config.web_proxy = "http://proxy.example:3128"
    restored = Config.from_dict(config.to_dict())
    assert restored.web_proxy == "http://proxy.example:3128"


def test_config_to_dict_contains_web_proxy_key():
    assert "web_proxy" in Config.default().to_dict()


def test_config_missing_proxy_key_defaults_to_direct():
    data = Config.default().to_dict()
    del data["web_proxy"]
    assert Config.from_dict(data).web_proxy == ""


def test_config_invalid_proxy_fails_open_to_direct():
    data = Config.default().to_dict()
    data["web_proxy"] = "not-a-proxy"
    assert Config.from_dict(data).web_proxy == ""
    data["web_proxy"] = "host:99999"
    assert Config.from_dict(data).web_proxy == ""


# ---------------------------------------------------------------------------
# service.get_web_proxy / set_web_proxy
# ---------------------------------------------------------------------------


def test_set_and_get_web_proxy_persists(isolated_config):
    saved = service.set_web_proxy("127.0.0.1:3128")
    assert saved == "http://127.0.0.1:3128"
    assert service.get_web_proxy() == "http://127.0.0.1:3128"
    stored = json.loads((isolated_config / "config" / "config.json").read_text())
    assert stored["web_proxy"] == "http://127.0.0.1:3128"


def test_set_web_proxy_normalizes_scheme_and_case(isolated_config):
    saved = service.set_web_proxy("HTTPS://Proxy.HOST:8443")
    assert saved == "https://proxy.host:8443"


def test_set_web_proxy_invalid_raises_and_writes_nothing(isolated_config):
    with pytest.raises(ValueError):
        service.set_web_proxy("bogus")
    assert not (isolated_config / "config" / "config.json").exists()
    assert service.get_web_proxy() == ""


def test_set_web_proxy_empty_clears(isolated_config):
    service.set_web_proxy("127.0.0.1:3128")
    assert service.set_web_proxy("") == ""
    assert service.get_web_proxy() == ""
    stored = json.loads((isolated_config / "config" / "config.json").read_text())
    assert stored["web_proxy"] == ""


def test_set_web_proxy_preserves_other_settings(isolated_config):
    service.set_web_proxy("127.0.0.1:3128")
    config = load_config(create=False)
    config.working_directory = str(isolated_config / "work")
    save_config(config)
    service.set_web_proxy("127.0.0.1:9999")
    reloaded = load_config(create=False)
    assert reloaded.web_proxy == "http://127.0.0.1:9999"
    assert reloaded.working_directory == str(isolated_config / "work")


def test_refresh_web_sources_now_passes_saved_proxy(isolated_config, monkeypatch):
    save_config(
        Config(
            active_profile="P",
            profiles={
                "P": Profile(
                    name="P",
                    web_sources=[{"type": WEB_SOURCE_TYPE, "url": "https://example.com/a.jpg"}],
                )
            },
        )
    )
    service.set_web_proxy("127.0.0.1:3128")
    seen: list[str] = []

    def fake_refresh(profile, working_directory, *, dry_run=False, force_refresh=False, cancelled=None, proxy=""):
        seen.append(proxy)
        return []

    monkeypatch.setattr(service, "refresh_web_sources", fake_refresh)
    service.refresh_web_sources_now("P")
    assert seen == ["http://127.0.0.1:3128"]


# ---------------------------------------------------------------------------
# Reset / import semantics
# ---------------------------------------------------------------------------


def test_reset_to_defaults_keeps_proxy(isolated_config):
    service.set_web_proxy("127.0.0.1:3128")
    fresh, previous = config_io.reset_to_defaults(cli.config_file())
    assert previous is not None and previous.web_proxy == "http://127.0.0.1:3128"
    assert fresh.web_proxy == "http://127.0.0.1:3128"
    stored = json.loads(cli.config_file().read_text())
    assert stored["web_proxy"] == "http://127.0.0.1:3128"


def test_import_settings_applies_proxy(isolated_config):
    service.set_web_proxy("127.0.0.1:3128")
    source = isolated_config / "export.json"
    config_io.export_config(load_config(), source)
    stored_before = json.loads(cli.config_file().read_text())
    # Write a different proxy into the export's config to prove the import value wins.
    data = json.loads(source.read_text())
    assert data["config"]["web_proxy"] == "http://127.0.0.1:3128"
    data["config"]["web_proxy"] = "http://other.host:8080"
    source.write_text(json.dumps(data))
    imported = config_io.import_settings(source, cli.config_file())
    assert imported.web_proxy == "http://other.host:8080"
    stored_after = json.loads(cli.config_file().read_text())
    assert stored_after["web_proxy"] == "http://other.host:8080"
    assert stored_before["web_proxy"] == "http://127.0.0.1:3128"


# ---------------------------------------------------------------------------
# Proxy-aware web source downloads (through a real local proxy)
# ---------------------------------------------------------------------------


def test_fetch_url_routes_through_proxy(proxy_server):
    from mint_background_switcher import sources

    data = sources._fetch_url("http://example.invalid/image.jpg", proxy=_proxy_url(proxy_server))
    assert data == b"PROXIED"
    assert proxy_server.requests  # type: ignore[attr-defined]
    assert proxy_server.requests[0]["path"].startswith("http://example.invalid/")  # type: ignore[attr-defined]


def test_fetch_url_without_proxy_fails_for_unresolvable_host():
    from mint_background_switcher import sources

    with pytest.raises(WebSourceFetchError):
        sources._fetch_url("http://example.invalid/image.jpg")


def test_refresh_web_sources_downloads_through_proxy(proxy_server, tmp_path):
    proxy_server.payload = _minimal_jpeg()  # type: ignore[attr-defined]
    proxy_server.content_type = "image/jpeg"  # type: ignore[attr-defined]
    profile = Profile(
        name="Default",
        web_sources=[{"type": WEB_SOURCE_TYPE, "url": "http://example.invalid/cat.jpg"}],
    )
    statuses = refresh_web_sources(
        profile,
        tmp_path,
        now=1_000_000.0,
        proxy=_proxy_url(proxy_server),
    )
    assert len(statuses) == 1
    assert statuses[0].status == "refreshed"
    assert statuses[0].path is not None
    assert Path(statuses[0].path).is_file()
    assert proxy_server.requests  # type: ignore[attr-defined]
    assert proxy_server.requests[0]["path"].startswith("http://example.invalid/cat.jpg")  # type: ignore[attr-defined]


def test_refresh_web_sources_without_proxy_reports_failure(tmp_path):
    profile = Profile(
        name="Default",
        web_sources=[{"type": WEB_SOURCE_TYPE, "url": "http://example.invalid/cat.jpg"}],
    )
    statuses = refresh_web_sources(profile, tmp_path, now=1_000_000.0)
    assert statuses[0].status == "failed"
    # A failed download leaves nothing behind (the cache folder may not exist yet).
    cache_dir = web_source_cache_dir(tmp_path)
    assert not cache_dir.exists() or not any(cache_dir.iterdir())


# ---------------------------------------------------------------------------
# Proxy-aware Public Collections metadata (through a real local proxy)
# ---------------------------------------------------------------------------


def test_collection_metadata_routes_through_proxy(proxy_server):
    # Collection metadata is HTTPS-only, so the request must open its tunnel at
    # the proxy. The fake proxy records and refuses the CONNECT, so the search
    # fails cleanly without contacting the provider.
    url = "https://images-api.nasa.gov/search?q=mars"
    with pytest.raises(public_collections.CollectionDownloadError):
        public_collections._get_json(url, opener=public_collections.urlopen, proxy=_proxy_url(proxy_server))
    assert proxy_server.requests  # type: ignore[attr-defined]
    assert proxy_server.requests[0]["method"] == "CONNECT"  # type: ignore[attr-defined]
    assert proxy_server.requests[0]["path"] == "images-api.nasa.gov:443"  # type: ignore[attr-defined]


def test_collection_image_download_routes_through_proxy(proxy_server, tmp_path):
    asset = public_collections.CollectionAsset(
        provider_id="nasa-1",
        title="Nebula",
        creator="NASA",
        source_url="https://images.nasa.gov/details/nasa-1",
        download_url="https://images-assets.nasa.gov/image/nasa-1/nasa-1~orig.jpg",
        license_name="NASA media usage guidelines",
        license_url="https://www.nasa.gov/nasa-brand-center/images-and-media/",
        extension=".jpg",
    )
    with pytest.raises(public_collections.CollectionDownloadError):
        public_collections._download_asset(
            asset,
            tmp_path,
            opener=public_collections.urlopen,
            cancelled=None,
            proxy=_proxy_url(proxy_server),
        )
    assert proxy_server.requests[0]["method"] == "CONNECT"  # type: ignore[attr-defined]
    assert proxy_server.requests[0]["path"] == "images-assets.nasa.gov:443"  # type: ignore[attr-defined]
    assert not any(tmp_path.iterdir())  # no partial download is kept


def test_collection_safe_opener_uses_proxy_and_keep_default_without():
    assert public_collections._safe_opener_for(frozenset({"a"}), "") is not None
    default_metadata = public_collections._safe_opener_for(public_collections._ALLOWED_METADATA_HOSTS)
    default_image = public_collections._safe_opener_for(public_collections._ALLOWED_IMAGE_HOSTS)
    assert default_metadata is public_collections._METADATA_URL_OPENER
    assert default_image is public_collections._IMAGE_URL_OPENER


# ---------------------------------------------------------------------------
# CLI web-proxy subcommand
# ---------------------------------------------------------------------------


def _run_cli(isolated_config, capsys, *argv: str) -> tuple[int, str, str]:
    # cli.main returns the exit status; the console script passes it to sys.exit.
    code = cli.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_cli_web_proxy_set_show_clear(isolated_config, capsys):
    code, out, _err = _run_cli(isolated_config, capsys, "web-proxy", "set", "127.0.0.1:3128")
    assert code == 0
    assert json.loads(out) == {"web_proxy": "http://127.0.0.1:3128"}

    code, out, _err = _run_cli(isolated_config, capsys, "web-proxy", "show")
    assert code == 0
    assert json.loads(out) == {"web_proxy": "http://127.0.0.1:3128"}

    code, out, _err = _run_cli(isolated_config, capsys, "web-proxy", "clear")
    assert code == 0
    assert json.loads(out) == {"web_proxy": ""}


def test_cli_web_proxy_set_invalid_fails(isolated_config, capsys):
    code, _out, err = _run_cli(isolated_config, capsys, "web-proxy", "set", "bogus")
    assert code == 1
    assert "web-proxy failed" in err
    assert not cli.config_file().exists()


def test_cli_web_proxy_show_fresh_install(isolated_config, capsys):
    code, out, _err = _run_cli(isolated_config, capsys, "web-proxy", "show")
    assert code == 0
    assert json.loads(out) == {"web_proxy": ""}


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------


def test_diagnostics_report_web_proxy(isolated_config):
    service.set_web_proxy("127.0.0.1:3128")
    report = diagnostics.collect_diagnostics()
    assert report["cache"]["web_proxy"] == "http://127.0.0.1:3128"
    text = diagnostics.render_report(report)
    assert "Web proxy: http://127.0.0.1:3128" in text


def test_diagnostics_report_direct_connection_when_unset(isolated_config):
    report = diagnostics.collect_diagnostics()
    assert report["cache"]["web_proxy"] == ""
    text = diagnostics.render_report(report)
    assert "Web proxy: none (direct connection)" in text


# ---------------------------------------------------------------------------
# Settings UI surface
# ---------------------------------------------------------------------------


def test_web_proxy_status_text_states():
    assert "No proxy set" in settings_ui._web_proxy_status_text("")
    assert settings_ui._web_proxy_status_text("  ") .startswith("No proxy set")
    active = settings_ui._web_proxy_status_text("127.0.0.1:3128")
    assert active.startswith("Active: http://127.0.0.1:3128")
    invalid = settings_ui._web_proxy_status_text("bogus")
    assert "Invalid proxy address" in invalid


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_apply_proxy_saves_and_updates_status(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.web_proxy_var.get() == ""

        app.web_proxy_var.set("127.0.0.1:3128")
        app._apply_web_proxy()
        app.update_idletasks()
        app.update()
        assert app.web_proxy_var.get() == "http://127.0.0.1:3128"
        assert app.web_proxy_status_var.get().startswith("Active: http://127.0.0.1:3128")
        stored = json.loads((tmp_path / "config" / "config.json").read_text())
        assert stored["web_proxy"] == "http://127.0.0.1:3128"

        # Invalid input: rejected with feedback, config untouched.
        app.web_proxy_var.set("not a proxy")
        app._apply_web_proxy()
        app.update_idletasks()
        app.update()
        assert "Invalid proxy address" in app.web_proxy_status_var.get()
        stored = json.loads((tmp_path / "config" / "config.json").read_text())
        assert stored["web_proxy"] == "http://127.0.0.1:3128"
    finally:
        import gc

        app.destroy()
        del app
        gc.collect()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="requires a graphical display or Xvfb")
def test_settings_clear_proxy_via_apply(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(settings_ui, "detect_monitors", lambda: [])
    service.set_web_proxy("127.0.0.1:3128")
    app = settings_ui.SettingsApp()
    try:
        app.update_idletasks()
        app.update()
        assert app.web_proxy_var.get() == "http://127.0.0.1:3128"
        app.web_proxy_var.set("")
        app._apply_web_proxy()
        app.update_idletasks()
        app.update()
        assert app.web_proxy_var.get() == ""
        assert "No proxy set" in app.web_proxy_status_var.get()
        stored = json.loads((tmp_path / "config" / "config.json").read_text())
        assert stored["web_proxy"] == ""
    finally:
        import gc

        app.destroy()
        del app
        gc.collect()
