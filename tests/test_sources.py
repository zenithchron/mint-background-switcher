"""Web picture sources: URL validation, config coercion, and refresh behavior."""

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from mint_background_switcher.config import Profile
from mint_background_switcher.sources import (
    FLICKR_MAX_IMAGES,
    FLICKR_SEARCH_BASE,
    IMMICH_MAX_IMAGES,
    IMMICH_ORDERS,
    MAX_WEB_SOURCES,
    PIXABAY_MAX_IMAGES,
    PIXABAY_SEARCH_BASE,
    UNSPLASH_MAX_IMAGES,
    UNSPLASH_SEARCH_BASE,
    WEB_FEED_TYPE,
    WEB_FLICKR_TYPE,
    WEB_IMMICH_TYPE,
    WEB_PIXABAY_TYPE,
    WEB_UNSPLASH_TYPE,
    WEB_WALLHAVEN_TYPE,
    WALLHAVEN_MAX_IMAGES,
    WALLHAVEN_SEARCH_BASE,
    WebSourceCancelled,
    WebSourceFetchError,
    build_flickr_search_url,
    build_immich_search_url,
    build_pixabay_search_url,
    build_unsplash_search_url,
    build_wallhaven_search_url,
    coerce_web_sources,
    extract_feed_image_urls,
    extract_flickr_image_urls,
    extract_immich_image_urls,
    extract_pixabay_image_urls,
    extract_unsplash_image_urls,
    extract_wallhaven_image_urls,
    flickr_listing_error,
    flickr_search_field_errors,
    immich_search_field_errors,
    pixabay_search_field_errors,
    refresh_web_sources,
    unsplash_search_field_errors,
    validate_flickr_url,
    validate_immich_url,
    validate_pixabay_url,
    validate_unsplash_url,
    validate_web_url,
    validate_wallhaven_url,
    wallhaven_search_field_errors,
    web_source_cached_count,
    web_source_cache_dir,
    web_source_stem,
)


def _png_bytes(color=(10, 200, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _feed_xml(items: list[str]) -> bytes:
    """Build a minimal RSS 2.0 feed with one image enclosure per item."""
    body = "\n".join(
        f"<item><title>item {index}</title><enclosure url=\"{url}\" type=\"image/jpeg\" length=\"1\"/></item>"
        for index, url in enumerate(items)
    )
    return f"<rss version=\"2.0\"><channel>{body}</channel></rss>".encode()


def _profile_with(
    *entries: dict,
    pixabay_api_key: str = "",
    unsplash_api_key: str = "",
    flickr_api_key: str = "",
    immich_api_key: str = "",
) -> Profile:
    return Profile(
        name="P",
        shared_folders=[],
        web_sources=list(entries),
        pixabay_api_key=pixabay_api_key,
        unsplash_api_key=unsplash_api_key,
        flickr_api_key=flickr_api_key,
        immich_api_key=immich_api_key,
    )


class _FakeFetcher:
    """Callable fetcher with scripted per-URL responses; records call order."""

    def __init__(self, **by_url):
        self.by_url = by_url
        self.calls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        if url not in self.by_url:
            raise WebSourceFetchError(f"no scripted response ({url})")
        value = self.by_url[url]
        if isinstance(value, Exception):
            raise value
        return value


def _profile(*urls: str) -> Profile:
    return Profile(
        name="P",
        shared_folders=[],
        web_sources=[{"type": "url", "url": url} for url in urls],
    )


def test_validate_web_url_accepts_direct_image_urls():
    assert validate_web_url("https://example.com/pic.jpg") == "https://example.com/pic.jpg"
    assert validate_web_url("http://localhost:8080/x.png") == "http://localhost:8080/x.png"
    assert validate_web_url("  https://Example.com/a/b.webp  ") == "https://Example.com/a/b.webp"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not a url",
        "ftp://example.com/x.jpg",
        "https://",
        "https:///x.jpg",
        "https://example.com/x .jpg",
        "https://user:pass@example.com/x.jpg",
        "https://[::1]/x.jpg",
        "https://example.com:0/x.jpg",
        "https://example.com:99999/x.jpg",
        "https://example.com:port/x.jpg",
        "https://-bad-.com/x.jpg",
        "https://example.com/x.jpg" + "a" * 2048,
        None,
        1234,
    ],
)
def test_validate_web_url_rejects_unusable_urls(raw):
    assert validate_web_url(raw) is None


def test_coerce_web_sources_drops_invalid_and_dedupes():
    entries = coerce_web_sources(
        [
            "nope",
            {"url": "ftp://example.com/x.jpg"},
            {"url": "https://example.com/ok.png"},
            {"url": "https://example.com/ok.png"},
            {"no_url_key": True},
        ]
    )
    assert entries == [{"type": "url", "url": "https://example.com/ok.png"}]


def test_coerce_web_sources_handles_non_lists_and_caps_count():
    assert coerce_web_sources(None) == []
    assert coerce_web_sources("https://example.com/x.jpg") == []
    urls = [f"https://example.com/p{i}.jpg" for i in range(MAX_WEB_SOURCES + 5)]
    entries = coerce_web_sources([{"url": url} for url in urls] * 2)
    assert len(entries) == MAX_WEB_SOURCES
    assert [entry["url"] for entry in entries] == urls[:MAX_WEB_SOURCES]


def test_web_source_cached_count_direct_url(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    url = "https://example.com/pic.jpg"
    entry = {"type": "url", "url": url}
    # No cache directory yet: fail-open zero.
    assert web_source_cached_count(cache_dir, entry) == 0
    cache_dir.mkdir(parents=True)
    assert web_source_cached_count(cache_dir, entry) == 0
    (cache_dir / (web_source_stem(url) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 1


def test_web_source_cached_count_feed_counts_sidecar_listed_pictures(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    img_b = "https://example.com/b.jpg"
    entry = {"type": WEB_FEED_TYPE, "url": feed_url}
    assert web_source_cached_count(cache_dir, entry) == 0
    cache_dir.mkdir(parents=True)
    # The sidecar lists both stems but only one cached file exists.
    (cache_dir / feed_stem_sidecar_name(feed_url)).write_text(
        json.dumps([web_source_stem(img_a), web_source_stem(img_b)]), encoding="utf-8"
    )
    (cache_dir / (web_source_stem(img_a) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 1
    (cache_dir / (web_source_stem(img_b) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 2


def test_web_source_cached_count_is_fail_open(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    cache_dir.mkdir(parents=True)
    # A malformed sidecar reports zero instead of raising.
    feed_entry = {"type": WEB_FEED_TYPE, "url": "https://example.com/feed.rss"}
    (cache_dir / feed_stem_sidecar_name("https://example.com/feed.rss")).write_text(
        "{not json", encoding="utf-8"
    )
    assert web_source_cached_count(cache_dir, feed_entry) == 0
    # A non-dict-shaped entry also fails open.
    assert web_source_cached_count(cache_dir, {"type": "url"}) == 0


def test_profile_web_sources_round_trip_and_default(tmp_path, monkeypatch):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    from mint_background_switcher.config import Config, load_config, save_config

    save_config(
        Config(
            active_profile="P",
            profiles={"P": _profile("https://example.com/a.jpg")},
        )
    )
    loaded = load_config()
    assert loaded.get_profile("P").web_sources == [{"type": "url", "url": "https://example.com/a.jpg"}]

    fresh = Profile(name="Q")
    assert fresh.web_sources == []
    assert fresh.to_dict()["web_sources"] == []
    assert Profile.from_dict("Q", fresh.to_dict()).web_sources == []


def test_refresh_downloads_caches_and_respects_freshness_window(tmp_path):
    url = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{url: _png_bytes()})
    statuses = refresh_web_sources(_profile(url), tmp_path, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["refreshed"]
    assert fetcher.calls == [url]
    assert statuses[0].path is not None
    cached = Path(statuses[0].path)
    assert cached.is_file()
    assert cached.parent == web_source_cache_dir(tmp_path)
    assert cached.name == web_source_stem(url) + ".png"

    # within the 24-hour window the cached copy is reused without fetching
    statuses = refresh_web_sources(_profile(url), tmp_path, fetch=fetcher, now=1000.0 + 3600.0)
    assert [s.status for s in statuses] == ["cached"]
    assert fetcher.calls == [url]

    # force_refresh re-downloads immediately
    statuses = refresh_web_sources(
        _profile(url), tmp_path, fetch=fetcher, now=1000.0 + 3600.0, force_refresh=True
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert fetcher.calls == [url, url]


def test_refresh_dry_run_never_fetches_or_writes(tmp_path):
    url = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{url: _png_bytes()})
    statuses = refresh_web_sources(_profile(url), tmp_path, dry_run=True, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["skipped"]
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()

    # after a real download the dry run reports the cache without touching it
    refresh_web_sources(_profile(url), tmp_path, fetch=fetcher, now=1000.0)
    before = sorted(p.name for p in web_source_cache_dir(tmp_path).iterdir())
    statuses = refresh_web_sources(_profile(url), tmp_path, dry_run=True, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["cached"]
    assert fetcher.calls == [url]
    after = sorted(p.name for p in web_source_cache_dir(tmp_path).iterdir())
    assert before == after == [web_source_stem(url) + ".png"]


def test_refresh_failure_keeps_stale_cache(tmp_path):
    url = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{url: _png_bytes()})
    first = refresh_web_sources(_profile(url), tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].path is not None
    stale_path = Path(first[0].path)
    assert stale_path.is_file()

    # the URL goes offline after the freshness window; the cached copy survives
    fetcher.by_url[url] = WebSourceFetchError("connection timed out")
    statuses = refresh_web_sources(
        _profile(url), tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True
    )
    assert [s.status for s in statuses] == ["stale-kept"]
    assert statuses[0].path == str(stale_path)
    assert "connection timed out" in statuses[0].detail
    assert stale_path.is_file()


def test_refresh_failure_without_cache_reports_failed(tmp_path):
    url = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{url: WebSourceFetchError("DNS failure")})
    statuses = refresh_web_sources(_profile(url), tmp_path, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["failed"]
    assert "DNS failure" in statuses[0].detail
    assert statuses[0].path is None
    assert not web_source_cache_dir(tmp_path).exists()


def test_refresh_rejects_non_image_download(tmp_path):
    url = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{url: b"this is not an image"})
    statuses = refresh_web_sources(_profile(url), tmp_path, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["failed"]
    assert "not a decodable image" in statuses[0].detail
    assert not web_source_cache_dir(tmp_path).exists()


def test_refresh_prunes_removed_sources_and_keeps_unrelated_files(tmp_path):
    url_a = "https://example.com/a.jpg"
    url_b = "https://example.com/b.png"
    fetcher = _FakeFetcher(**{url_a: _png_bytes(), url_b: _png_bytes(color=(0, 0, 250))})
    refresh_web_sources(_profile(url_a, url_b), tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    unrelated = cache_dir / "notes.txt"
    unrelated.write_text("keep me")
    assert len(list(cache_dir.iterdir())) == 3

    # removing url_b from the profile prunes its cache file on the next refresh
    statuses = refresh_web_sources(_profile(url_a), tmp_path, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["cached"]
    remaining = sorted(p.name for p in cache_dir.iterdir())
    assert remaining == sorted([web_source_stem(url_a) + ".png", "notes.txt"])


def test_refresh_raises_when_cancelled_before_downloading(tmp_path):
    url = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{url: _png_bytes()})
    with pytest.raises(WebSourceCancelled):
        refresh_web_sources(_profile(url), tmp_path, fetch=fetcher, now=1000.0, cancelled=lambda: True)
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()


def test_coerce_web_sources_keeps_feed_type():
    entries = coerce_web_sources(
        [
            {"type": WEB_FEED_TYPE, "url": "https://example.com/feed.rss"},
            {"type": WEB_FEED_TYPE, "url": "https://example.com/feed.rss"},  # de-duped
            {"type": "url", "url": "https://example.com/a.jpg"},
            {"type": "bogus", "url": "https://example.com/b.jpg"},  # unknown -> direct URL
        ]
    )
    assert entries == [
        {"type": WEB_FEED_TYPE, "url": "https://example.com/feed.rss"},
        {"type": "url", "url": "https://example.com/a.jpg"},
        {"type": "url", "url": "https://example.com/b.jpg"},
    ]


def test_extract_feed_image_urls_rss_enclosures_in_order():
    feed = _feed_xml(
        ["https://example.com/one.jpg", "https://example.com/two.jpg", "https://example.com/three.jpg"]
    )
    urls = extract_feed_image_urls(feed, "https://example.com/feed.rss")
    assert urls == [
        "https://example.com/one.jpg",
        "https://example.com/two.jpg",
        "https://example.com/three.jpg",
    ]


def test_extract_feed_image_urls_atom_media_content_and_thumbnail():
    atom = (
        b'<feed xmlns="http://www.w3.org/2005/Atom" '
        b'xmlns:media="http://search.yahoo.com/mrss/">'
        b"<entry>"
        b'<media:content url="https://example.com/a.png" type="image/png"/>'
        b"</entry>"
        b"<entry>"
        b'<media:thumbnail url="https://example.com/b.webp"/>'
        b"</entry>"
        b"<entry><title>no picture</title></entry>"
        b"</feed>"
    )
    urls = extract_feed_image_urls(atom, "https://example.com/feed")
    assert urls == ["https://example.com/a.png", "https://example.com/b.webp"]


def test_extract_feed_image_urls_falls_back_to_img_in_description():
    feed = (
        b"<rss version=\"2.0\"><channel><item>"
        b"<description>see &lt;img src=&quot;https://example.com/shot.jpg&quot; alt=&quot;x&quot;/&gt; there</description>"
        b"</item></channel></rss>"
    )
    assert extract_feed_image_urls(feed, "https://example.com/feed.rss") == [
        "https://example.com/shot.jpg"
    ]


def test_extract_feed_image_urls_enclosure_beats_description():
    feed = (
        b"<rss version=\"2.0\"><channel><item>"
        b'<enclosure url="https://example.com/main.jpg" type="image/jpeg"/>'
        b"<description>&lt;img src='https://example.com/inline.png'/&gt;</description>"
        b"</item></channel></rss>"
    )
    assert extract_feed_image_urls(feed, "https://example.com/feed.rss") == ["https://example.com/main.jpg"]


def test_extract_feed_image_urls_finds_img_in_content_encoded():
    feed = (
        b'<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        b"<channel><item>"
        b"<title>post</title>"
        b"<content:encoded><![CDATA[<p>text</p><img src=\"https://example.com/full.jpg\"/>]]></content:encoded>"
        b"</item></channel></rss>"
    )
    assert extract_feed_image_urls(feed, "https://example.com/feed.rss") == [
        "https://example.com/full.jpg"
    ]


def test_extract_feed_image_urls_resolves_relative_and_drops_unusable():
    feed = (
        b"<rss version=\"2.0\"><channel>"
        b'<item><enclosure url="pictures/rel.jpg" type="image/jpeg"/></item>'
        b'<item><enclosure url="file:///tmp/local.png" type="image/png"/></item>'
        b'<item><enclosure url="https://example.com/ok.webp" type="image/webp"/></item>'
        b"</channel></rss>"
    )
    urls = extract_feed_image_urls(feed, "https://example.com/feed.rss")
    assert urls == ["https://example.com/pictures/rel.jpg", "https://example.com/ok.webp"]


def test_extract_feed_image_urls_dedupes_and_bounds_limit():
    many = [f"https://example.com/p{i}.jpg" for i in range(15)]
    many.insert(0, many[-1])  # duplicate of a later item
    feed = _feed_xml(many)
    urls = extract_feed_image_urls(feed, "https://example.com/feed.rss")
    assert len(urls) == 10
    assert len(set(urls)) == 10
    assert urls[0] == many[0]


def test_extract_feed_image_urls_malformed_or_empty_feed():
    assert extract_feed_image_urls(b"<rss><channel>", "https://example.com/feed.rss") == []
    assert extract_feed_image_urls(b"", "https://example.com/feed.rss") == []
    plain = b"<rss version=\"2.0\"><channel><item><title>no image</title></item></channel></rss>"
    assert extract_feed_image_urls(plain, "https://example.com/feed.rss") == []


def test_refresh_feed_downloads_listed_images(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    img_b = "https://example.com/b.png"
    fetcher = _FakeFetcher(
        **{feed_url: _feed_xml([img_a, img_b]), img_a: _png_bytes(), img_b: _png_bytes(color=(0, 200, 0))}
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert "2 image(s) listed, 2 downloaded" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    names = sorted(p.name for p in cache_dir.iterdir())
    assert names == sorted(
        [web_source_stem(img_a) + ".png", web_source_stem(img_b) + ".png", feed_stem_sidecar_name(feed_url)]
    )
    assert fetcher.calls == [feed_url, img_a, img_b]


def feed_stem_sidecar_name(feed_url: str) -> str:
    from mint_background_switcher.sources import FEED_SIDECAR_SUFFIX

    return web_source_stem(feed_url) + FEED_SIDECAR_SUFFIX


def test_refresh_feed_within_window_is_cached_without_fetching(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{feed_url: _feed_xml([img_a]), img_a: _png_bytes()})
    refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert fetcher.calls == [feed_url, img_a]

    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}),
        tmp_path,
        fetch=fetcher,
        now=1000.0 + 3600.0,
    )
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail
    assert fetcher.calls == [feed_url, img_a]  # no re-fetch inside the window


def test_refresh_feed_force_refresh_keeps_still_listed_images(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{feed_url: _feed_xml([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_FEED_TYPE, "url": feed_url})
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)

    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["refreshed"]
    assert "1 image(s) listed, 0 downloaded, 1 kept" in statuses[0].detail
    assert fetcher.calls == [feed_url, img_a, feed_url]  # feed refetched, image not


def test_refresh_feed_prunes_images_dropped_from_feed(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    img_b = "https://example.com/b.png"
    fetcher = _FakeFetcher(
        **{feed_url: _feed_xml([img_a, img_b]), img_a: _png_bytes(), img_b: _png_bytes(color=(0, 200, 0))}
    )
    profile = _profile_with({"type": WEB_FEED_TYPE, "url": feed_url})
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_b) + ".png")).is_file()

    # the feed now only lists img_a; img_b's cache file is pruned
    fetcher.by_url[feed_url] = _feed_xml([img_a])
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["refreshed"]
    assert not (cache_dir / (web_source_stem(img_b) + ".png")).is_file()
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_feed_removed_from_profile_prunes_sidecar_and_images(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{feed_url: _feed_xml([img_a]), img_a: _png_bytes()})
    refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / feed_stem_sidecar_name(feed_url)).is_file()

    # profile no longer lists the feed: a subsequent refresh prunes its files
    statuses = refresh_web_sources(_profile_with(), tmp_path, fetch=fetcher, now=1000.0)
    assert statuses == []
    assert not (cache_dir / feed_stem_sidecar_name(feed_url)).is_file()
    assert not (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_feed_removed_keeps_image_also_listed_directly(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{feed_url: _feed_xml([img_a]), img_a: _png_bytes()})
    profile = _profile_with(
        {"type": WEB_FEED_TYPE, "url": feed_url},
        {"type": "url", "url": img_a},  # the same picture is also a direct source
    )
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    image_file = cache_dir / (web_source_stem(img_a) + ".png")
    assert image_file.is_file()

    # the feed is removed but the direct URL stays: its picture must survive
    statuses = refresh_web_sources(
        _profile_with({"type": "url", "url": img_a}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["cached"]
    assert image_file.is_file()
    assert not (cache_dir / feed_stem_sidecar_name(feed_url)).is_file()


def test_refresh_feed_removed_keeps_image_still_listed_by_other_feed(tmp_path):
    feed_a = "https://example.com/feed-a.rss"
    feed_b = "https://example.com/feed-b.rss"
    img_a = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(
        **{
            feed_a: _feed_xml([img_a]),
            feed_b: _feed_xml([img_a]),
            img_a: _png_bytes(),
        }
    )
    profile = _profile_with(
        {"type": WEB_FEED_TYPE, "url": feed_a},
        {"type": WEB_FEED_TYPE, "url": feed_b},
    )
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    image_file = cache_dir / (web_source_stem(img_a) + ".png")
    assert image_file.is_file()

    # feed A is removed but feed B still lists the same picture: it must survive
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_b}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["cached"]
    assert image_file.is_file()
    assert not (cache_dir / feed_stem_sidecar_name(feed_a)).is_file()


def test_refresh_feed_offline_keeps_stale_images(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{feed_url: _feed_xml([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_FEED_TYPE, "url": feed_url})
    first = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"

    fetcher.by_url[feed_url] = WebSourceFetchError("connection timed out")
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "connection timed out" in statuses[0].detail
    assert (web_source_cache_dir(tmp_path) / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_feed_empty_feed_reports_empty(tmp_path):
    feed_url = "https://example.com/feed.rss"
    fetcher = _FakeFetcher(
        **{feed_url: b"<rss version=\"2.0\"><channel><item><title>words only</title></item></channel></rss>"}
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["empty"]
    assert "no image URLs" in statuses[0].detail


def test_refresh_feed_dry_run_never_fetches(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    fetcher = _FakeFetcher(**{feed_url: _feed_xml([img_a]), img_a: _png_bytes()})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, dry_run=True, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["skipped"]
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()

    refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, dry_run=True, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail


def test_refresh_feed_image_failure_reported_but_others_downloaded(tmp_path):
    feed_url = "https://example.com/feed.rss"
    img_a = "https://example.com/a.jpg"
    img_b = "https://example.com/b.png"
    fetcher = _FakeFetcher(
        **{
            feed_url: _feed_xml([img_a, img_b]),
            img_a: _png_bytes(),
            img_b: WebSourceFetchError("boom"),
        }
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert "1 downloaded" in statuses[0].detail
    assert "1 failed: boom" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()
    assert not any(p.name.startswith(web_source_stem(img_b)) for p in cache_dir.iterdir())


def test_refresh_feed_raises_when_cancelled(tmp_path):
    feed_url = "https://example.com/feed.rss"
    fetcher = _FakeFetcher(**{feed_url: _feed_xml([])})
    with pytest.raises(WebSourceCancelled):
        refresh_web_sources(
            _profile_with({"type": WEB_FEED_TYPE, "url": feed_url}),
            tmp_path,
            fetch=fetcher,
            now=1000.0,
            cancelled=lambda: True,
        )
    assert fetcher.calls == []


# ---------------------------------------------------------------------------
# Wallhaven search sources (keyless public image search)
# ---------------------------------------------------------------------------


def _wallhaven_listing(paths: list[str]) -> bytes:
    """Build a minimal Wallhaven search-listing JSON document."""
    items = [
        {"id": index + 1, "views": index, "path": path}
        for index, path in enumerate(paths)
    ]
    return json.dumps({"success": True, "data": items}).encode()


def test_validate_wallhaven_url_only_accepts_the_search_endpoint():
    assert validate_wallhaven_url(WALLHAVEN_SEARCH_BASE) == WALLHAVEN_SEARCH_BASE
    with_query = WALLHAVEN_SEARCH_BASE + "?q=landscape&sorting=views"
    assert validate_wallhaven_url(with_query) == with_query
    # http (not https), other hosts, other paths, and garbage are all rejected
    assert validate_wallhaven_url("http://wallhaven.cc/api/v1/search") is None
    assert validate_wallhaven_url("https://www.wallhaven.cc/api/v1/search") is None
    assert validate_wallhaven_url("https://wallhaven.cc/api/v1/latest") is None
    assert validate_wallhaven_url("https://wallhaven.cc/") is None
    assert validate_wallhaven_url("https://evil.example.com/api/v1/search") is None
    assert validate_wallhaven_url("not a url") is None
    assert validate_wallhaven_url(None) is None


def test_wallhaven_search_field_errors_all_optional():
    assert wallhaven_search_field_errors() == []
    assert wallhaven_search_field_errors(q="", atleast="", colors="", sorting="") == []


def test_wallhaven_search_field_errors_query_too_long():
    errors = wallhaven_search_field_errors(q="x" * 201)
    assert len(errors) == 1
    assert "200" in errors[0]
    # the boundary value is valid
    assert wallhaven_search_field_errors(q="x" * 200) == []


def test_wallhaven_search_field_errors_minimum_resolution():
    assert wallhaven_search_field_errors(atleast="1920x1080") == []
    assert wallhaven_search_field_errors(atleast="100x100") == []
    assert wallhaven_search_field_errors(atleast="999999x999999") == []
    for bad in ("99x1080", "1920", "1920X1080", "0x1080", "1000000x1080", "19.20x1080", "abc", "1920x1080x2"):
        assert wallhaven_search_field_errors(atleast=bad), bad
    assert wallhaven_search_field_errors(atleast=" 1920x1080 ") == []  # surrounding whitespace is tolerated


def test_wallhaven_search_field_errors_colors():
    assert wallhaven_search_field_errors(colors="0066cc,ea4c88") == []
    assert wallhaven_search_field_errors(colors="#0066cc, EA4C88") == []  # # prefix + case tolerated
    for bad in ("0066", "gggggg", "0066cc,zzzzzz", "12345"):
        assert wallhaven_search_field_errors(colors=bad), bad
    assert wallhaven_search_field_errors(colors="  ") == []  # blank means "no filter"


def test_wallhaven_search_field_errors_sorting():
    for good in ("date_added", "relevance", "random", "views", "favorites", "toplist"):
        assert wallhaven_search_field_errors(sorting=good) == []
    assert wallhaven_search_field_errors(sorting="popular")
    assert wallhaven_search_field_errors(sorting="") == []


def test_build_wallhaven_search_url_empty_search_is_bare_listing():
    assert build_wallhaven_search_url() == WALLHAVEN_SEARCH_BASE
    assert build_wallhaven_search_url(q="  ", atleast=" ", colors=" ", sorting="") == WALLHAVEN_SEARCH_BASE


def test_build_wallhaven_search_url_builds_query_from_fields():
    url = build_wallhaven_search_url(q="landscape sunset", atleast="1920x1080", colors="#0066cc, ea4c88", sorting="views")
    assert url == (
        WALLHAVEN_SEARCH_BASE
        + "?q=landscape+sunset&atleast=1920x1080&colors=0066cc%2Cea4c88&sorting=views"
    )
    # every produced URL passes the stored-entry validator
    assert validate_wallhaven_url(url) == url


def test_build_wallhaven_search_url_invalid_fields_return_none():
    assert build_wallhaven_search_url(q="x" * 201) is None
    assert build_wallhaven_search_url(atleast="10x10") is None
    assert build_wallhaven_search_url(colors="nope") is None
    assert build_wallhaven_search_url(sorting="popular") is None


def test_extract_wallhaven_image_urls_listing_paths_in_order():
    a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    b = "https://w.wallhaven.cc/wallpapers/cd.png"
    assert extract_wallhaven_image_urls(_wallhaven_listing([a, b])) == [a, b]


def test_extract_wallhaven_image_urls_dedupes_and_bounds_limit():
    a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    b = "https://w.wallhaven.cc/wallpapers/cd.png"
    listing = _wallhaven_listing([a, a, b] + [f"https://w.wallhaven.cc/wallpapers/e{i}.jpg" for i in range(20)])
    urls = extract_wallhaven_image_urls(listing)
    assert len(urls) == WALLHAVEN_MAX_IMAGES
    assert urls[0] == a
    assert urls[1] == b
    assert len(set(urls)) == len(urls)


def test_extract_wallhaven_image_urls_malformed_or_empty_listing():
    assert extract_wallhaven_image_urls(b"") == []
    assert extract_wallhaven_image_urls(b"{not json") == []
    assert extract_wallhaven_image_urls(b"[1, 2, 3]") == []
    assert extract_wallhaven_image_urls(b"{'success': true}") == []
    assert extract_wallhaven_image_urls(json.dumps({"data": "nope"}).encode()) == []
    assert extract_wallhaven_image_urls(json.dumps({"data": [1, "x", None]}).encode()) == []
    # entries without a usable http(s) path are skipped
    listing = json.dumps(
        {"data": [{"path": "ftp://wallhaven.cc/x.jpg"}, {"path": 5}, {"path": "not a url"}, {"id": 9}]}
    ).encode()
    assert extract_wallhaven_image_urls(listing) == []


def test_coerce_web_sources_keeps_wallhaven_type_and_drops_wrong_endpoint():
    search = WALLHAVEN_SEARCH_BASE + "?q=landscape"
    entries = coerce_web_sources(
        [
            {"type": WEB_WALLHAVEN_TYPE, "url": search},
            # a wallhaven-typed entry pointing anywhere else is dropped
            {"type": WEB_WALLHAVEN_TYPE, "url": "https://evil.example.com/api/v1/search"},
            {"type": WEB_WALLHAVEN_TYPE, "url": "https://wallhaven.cc/wallpaper"},
            # the same search URL de-dupes against the kept entry (first wins)
            {"url": search},
        ]
    )
    assert entries == [{"type": WEB_WALLHAVEN_TYPE, "url": search}]


def test_web_source_cached_count_wallhaven_counts_sidecar_listed_pictures(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    search_url = WALLHAVEN_SEARCH_BASE + "?q=landscape"
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    img_b = "https://w.wallhaven.cc/wallpapers/cd.png"
    entry = {"type": WEB_WALLHAVEN_TYPE, "url": search_url}
    assert web_source_cached_count(cache_dir, entry) == 0
    cache_dir.mkdir(parents=True)
    (cache_dir / feed_stem_sidecar_name(search_url)).write_text(
        json.dumps([web_source_stem(img_a), web_source_stem(img_b)]), encoding="utf-8"
    )
    (cache_dir / (web_source_stem(img_a) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 1
    (cache_dir / (web_source_stem(img_b) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 2


def test_refresh_wallhaven_downloads_listed_images(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE + "?q=landscape&sorting=views"
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    img_b = "https://w.wallhaven.cc/wallpapers/cd.png"
    fetcher = _FakeFetcher(
        **{search_url: _wallhaven_listing([img_a, img_b]), img_a: _png_bytes(), img_b: _png_bytes(color=(0, 200, 0))}
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert "2 image(s) listed, 2 downloaded" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    names = sorted(p.name for p in cache_dir.iterdir())
    assert names == sorted(
        [
            web_source_stem(img_a) + ".png",
            web_source_stem(img_b) + ".png",
            feed_stem_sidecar_name(search_url),
        ]
    )
    assert fetcher.calls == [search_url, img_a, img_b]


def test_refresh_wallhaven_within_window_is_cached_without_fetching(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    fetcher = _FakeFetcher(**{search_url: _wallhaven_listing([img_a]), img_a: _png_bytes()})
    entry = {"type": WEB_WALLHAVEN_TYPE, "url": search_url}
    refresh_web_sources(_profile_with(entry), tmp_path, fetch=fetcher, now=1000.0)
    assert fetcher.calls == [search_url, img_a]

    statuses = refresh_web_sources(
        _profile_with(entry), tmp_path, fetch=fetcher, now=1000.0 + 3600.0
    )
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail
    assert fetcher.calls == [search_url, img_a]  # no re-fetch inside the window


def test_refresh_wallhaven_prunes_images_dropped_from_search(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE + "?q=landscape"
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    img_b = "https://w.wallhaven.cc/wallpapers/cd.png"
    fetcher = _FakeFetcher(
        **{search_url: _wallhaven_listing([img_a, img_b]), img_a: _png_bytes(), img_b: _png_bytes()}
    )
    profile = _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url})
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_b) + ".png")).is_file()

    # the search now only lists img_a; img_b's cache file is pruned
    fetcher.by_url[search_url] = _wallhaven_listing([img_a])
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["refreshed"]
    assert not (cache_dir / (web_source_stem(img_b) + ".png")).is_file()
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_wallhaven_removed_from_profile_prunes_sidecar_and_images(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    fetcher = _FakeFetcher(**{search_url: _wallhaven_listing([img_a]), img_a: _png_bytes()})
    refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / feed_stem_sidecar_name(search_url)).is_file()

    # profile no longer lists the search: a subsequent refresh prunes its files
    statuses = refresh_web_sources(_profile_with(), tmp_path, fetch=fetcher, now=1000.0)
    assert statuses == []
    assert not (cache_dir / feed_stem_sidecar_name(search_url)).is_file()
    assert not (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_wallhaven_removed_keeps_image_still_listed_by_other_search(tmp_path):
    search_a = WALLHAVEN_SEARCH_BASE + "?q=landscape"
    search_b = WALLHAVEN_SEARCH_BASE + "?q=sunset"
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    fetcher = _FakeFetcher(
        **{search_a: _wallhaven_listing([img_a]), search_b: _wallhaven_listing([img_a]), img_a: _png_bytes()}
    )
    refresh_web_sources(
        _profile_with(
            {"type": WEB_WALLHAVEN_TYPE, "url": search_a},
            {"type": WEB_WALLHAVEN_TYPE, "url": search_b},
        ),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    cache_dir = web_source_cache_dir(tmp_path)
    image_file = cache_dir / (web_source_stem(img_a) + ".png")
    assert image_file.is_file()

    # search A is removed but search B still lists the same picture: it must survive
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_b}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["cached"]
    assert image_file.is_file()
    assert not (cache_dir / feed_stem_sidecar_name(search_a)).is_file()


def test_refresh_wallhaven_offline_keeps_stale_images(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    fetcher = _FakeFetcher(**{search_url: _wallhaven_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url})
    first = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"

    fetcher.by_url[search_url] = WebSourceFetchError("connection timed out")
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "connection timed out" in statuses[0].detail
    assert (web_source_cache_dir(tmp_path) / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_wallhaven_empty_listing_reports_empty(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE + "?q=nothing-found-here"
    fetcher = _FakeFetcher(**{search_url: _wallhaven_listing([])})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["empty"]
    assert "no image URLs" in statuses[0].detail


def test_refresh_wallhaven_dry_run_never_fetches(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    fetcher = _FakeFetcher(**{search_url: _wallhaven_listing([img_a]), img_a: _png_bytes()})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}),
        tmp_path,
        dry_run=True,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["skipped"]
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()

    refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}),
        tmp_path,
        dry_run=True,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail


def test_refresh_wallhaven_image_failure_reported_but_others_downloaded(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE
    img_a = "https://w.wallhaven.cc/wallpapers/ab.jpg"
    img_b = "https://w.wallhaven.cc/wallpapers/cd.png"
    fetcher = _FakeFetcher(
        **{search_url: _wallhaven_listing([img_a, img_b]), img_a: _png_bytes(), img_b: WebSourceFetchError("boom")}
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert "1 downloaded" in statuses[0].detail
    assert "1 failed: boom" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()
    assert not any(p.name.startswith(web_source_stem(img_b)) for p in cache_dir.iterdir())


def test_refresh_wallhaven_raises_when_cancelled(tmp_path):
    search_url = WALLHAVEN_SEARCH_BASE
    fetcher = _FakeFetcher(**{search_url: _wallhaven_listing([])})
    with pytest.raises(WebSourceCancelled):
        refresh_web_sources(
            _profile_with({"type": WEB_WALLHAVEN_TYPE, "url": search_url}),
            tmp_path,
            fetch=fetcher,
            now=1000.0,
            cancelled=lambda: True,
        )
    assert fetcher.calls == []


# ---------------------------------------------------------------------------
# Pixabay search sources
# ---------------------------------------------------------------------------

PIXABAY_KEY = "freekey-0123456789"


def _pixabay_listing(urls: list[str]) -> bytes:
    """Build a minimal Pixabay search-listing JSON document."""
    hits = [{"id": index + 1, "largeImageURL": url} for index, url in enumerate(urls)]
    return json.dumps({"total": len(hits), "totalHits": len(hits), "hits": hits}).encode()


def test_validate_pixabay_url_only_accepts_the_search_endpoint():
    assert validate_pixabay_url(PIXABAY_SEARCH_BASE) == PIXABAY_SEARCH_BASE
    with_query = PIXABAY_SEARCH_BASE + "?q=landscape&safesearch=true"
    assert validate_pixabay_url(with_query) == with_query
    # http (not https), other hosts, other paths, and garbage are all rejected
    assert validate_pixabay_url("http://pixabay.com/api/") is None
    assert validate_pixabay_url("https://www.pixabay.com/api/") is None
    assert validate_pixabay_url("https://pixabay.com/api/latest") is None
    assert validate_pixabay_url("https://pixabay.com/") is None
    assert validate_pixabay_url("https://evil.example.com/api/") is None
    assert validate_pixabay_url("not a url") is None
    assert validate_pixabay_url(None) is None
    # a stored URL carrying the API key is dropped, never fetched
    assert validate_pixabay_url(PIXABAY_SEARCH_BASE + f"?q=x&key={PIXABAY_KEY}") is None


def test_pixabay_search_field_errors_all_optional():
    assert pixabay_search_field_errors() == []
    assert pixabay_search_field_errors(q="", orientation="", category="", min_width="", order="") == []


def test_pixabay_search_field_errors_query_too_long():
    errors = pixabay_search_field_errors(q="x" * 101)
    assert len(errors) == 1
    assert "100" in errors[0]
    # the boundary value is valid
    assert pixabay_search_field_errors(q="x" * 100) == []


def test_pixabay_search_field_errors_orientation_category_order():
    for good in ("all", "horizontal", "vertical"):
        assert pixabay_search_field_errors(orientation=good) == []
    assert pixabay_search_field_errors(orientation="diagonal")
    for good in ("backgrounds", "nature", "animals", "food"):
        assert pixabay_search_field_errors(category=good) == []
    assert pixabay_search_field_errors(category="not-a-category")
    for good in ("popular", "latest"):
        assert pixabay_search_field_errors(order=good) == []
    assert pixabay_search_field_errors(order="oldest")
    assert pixabay_search_field_errors(orientation="", category="", order="") == []


def test_pixabay_search_field_errors_min_width():
    assert pixabay_search_field_errors(min_width="1920") == []
    assert pixabay_search_field_errors(min_width="0") == []
    assert pixabay_search_field_errors(min_width="100000") == []
    for bad in ("100001", "-1", "19.20", "abc", ""):
        if bad:
            assert pixabay_search_field_errors(min_width=bad), bad
    assert pixabay_search_field_errors(min_width=" 1920 ") == []  # surrounding whitespace is tolerated


def test_build_pixabay_search_url_builds_query_from_fields():
    url = build_pixabay_search_url(
        q="landscape sunset", orientation="horizontal", category="backgrounds", min_width="1920", order="latest"
    )
    assert url == (
        PIXABAY_SEARCH_BASE
        + "?q=landscape+sunset&orientation=horizontal&category=backgrounds&min_width=1920&order=latest"
        + "&safesearch=true&per_page=10"
    )
    # every produced URL passes the stored-entry validator and never carries a key
    assert validate_pixabay_url(url) == url
    assert "key=" not in url


def test_build_pixabay_search_url_invalid_fields_return_none():
    assert build_pixabay_search_url(q="x" * 101) is None
    assert build_pixabay_search_url(orientation="diagonal") is None
    assert build_pixabay_search_url(category="nope") is None
    assert build_pixabay_search_url(min_width="100001") is None
    assert build_pixabay_search_url(order="oldest") is None


def test_extract_pixabay_image_urls_prefers_best_available_field():
    listing = json.dumps(
        {
            "hits": [
                {
                    "imageURL": "https://cdn.pixabay.com/photo/a.jpg",
                    "fullHDURL": "https://cdn.pixabay.com/photo/a-hd.jpg",
                    "largeImageURL": "https://cdn.pixabay.com/photo/a-large.jpg",
                },
                {
                    "fullHDURL": "https://cdn.pixabay.com/photo/b-hd.jpg",
                    "largeImageURL": "https://cdn.pixabay.com/photo/b-large.jpg",
                },
                {"largeImageURL": "https://cdn.pixabay.com/photo/c.jpg"},
            ]
        }
    ).encode()
    assert extract_pixabay_image_urls(listing) == [
        "https://cdn.pixabay.com/photo/a.jpg",
        "https://cdn.pixabay.com/photo/b-hd.jpg",
        "https://cdn.pixabay.com/photo/c.jpg",
    ]


def test_extract_pixabay_image_urls_dedupes_and_bounds_limit():
    a = "https://cdn.pixabay.com/photo/a.jpg"
    b = "https://cdn.pixabay.com/photo/b.jpg"
    listing = _pixabay_listing([a, a, b] + [f"https://cdn.pixabay.com/photo/e{i}.jpg" for i in range(20)])
    urls = extract_pixabay_image_urls(listing)
    assert len(urls) == PIXABAY_MAX_IMAGES
    assert urls[0] == a
    assert urls[1] == b
    assert len(set(urls)) == len(urls)


def test_extract_pixabay_image_urls_malformed_or_empty_listing():
    assert extract_pixabay_image_urls(b"") == []
    assert extract_pixabay_image_urls(b"{not json") == []
    assert extract_pixabay_image_urls(b"[1, 2, 3]") == []
    assert extract_pixabay_image_urls(json.dumps({"total": 0}).encode()) == []
    assert extract_pixabay_image_urls(json.dumps({"hits": "nope"}).encode()) == []
    assert extract_pixabay_image_urls(json.dumps({"hits": [1, "x", None]}).encode()) == []
    # hits without a usable http(s) image URL are skipped
    listing = json.dumps(
        {"hits": [{"largeImageURL": "ftp://pixabay.com/x.jpg"}, {"largeImageURL": 5}, {"pageURL": "https://pixabay.com/p/1"}]}
    ).encode()
    assert extract_pixabay_image_urls(listing) == []


def test_coerce_web_sources_keeps_pixabay_type_and_drops_keyed_url():
    search = PIXABAY_SEARCH_BASE + "?q=landscape"
    entries = coerce_web_sources(
        [
            {"type": WEB_PIXABAY_TYPE, "url": search},
            # a pixabay-typed entry pointing anywhere else is dropped
            {"type": WEB_PIXABAY_TYPE, "url": "https://evil.example.com/api/"},
            # a stored URL carrying the API key is dropped, never fetched
            {"type": WEB_PIXABAY_TYPE, "url": PIXABAY_SEARCH_BASE + f"?q=x&key={PIXABAY_KEY}"},
            # the same search URL de-dupes against the kept entry (first wins)
            {"url": search},
        ]
    )
    assert entries == [{"type": WEB_PIXABAY_TYPE, "url": search}]


def test_web_source_cached_count_pixabay_counts_sidecar_listed_pictures(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    img_b = "https://cdn.pixabay.com/photo/b.jpg"
    entry = {"type": WEB_PIXABAY_TYPE, "url": search_url}
    assert web_source_cached_count(cache_dir, entry) == 0
    cache_dir.mkdir(parents=True)
    (cache_dir / feed_stem_sidecar_name(search_url)).write_text(
        json.dumps([web_source_stem(img_a), web_source_stem(img_b)]), encoding="utf-8"
    )
    (cache_dir / (web_source_stem(img_a) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 1
    (cache_dir / (web_source_stem(img_b) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 2


def test_refresh_pixabay_appends_profile_key_to_listing_request(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    fetcher = _FakeFetcher(**{listing_url: _pixabay_listing([img_a]), img_a: _png_bytes()})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert fetcher.calls == [listing_url, img_a]
    # the stored search URL never carries the key
    assert "key=" not in search_url
    cache_dir = web_source_cache_dir(tmp_path)
    names = sorted(p.name for p in cache_dir.iterdir())
    assert names == sorted(
        [
            web_source_stem(img_a) + ".png",
            feed_stem_sidecar_name(search_url),
        ]
    )


def test_refresh_pixabay_within_window_is_cached_without_fetching(tmp_path):
    search_url = PIXABAY_SEARCH_BASE
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    listing_url = PIXABAY_SEARCH_BASE + f"?key={PIXABAY_KEY}"
    fetcher = _FakeFetcher(**{listing_url: _pixabay_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert fetcher.calls == [listing_url, img_a]

    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 3600.0)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail
    assert fetcher.calls == [listing_url, img_a]  # no re-fetch inside the window


def test_refresh_pixabay_missing_key_fails_without_fetching(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    fetcher = _FakeFetcher()
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "no Pixabay API key set" in statuses[0].detail
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()


def test_refresh_pixabay_key_removed_keeps_stale_images(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    fetcher = _FakeFetcher(**{listing_url: _pixabay_listing([img_a]), img_a: _png_bytes()})
    with_key = _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY)
    first = refresh_web_sources(with_key, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()

    # the profile lost its key: cached copies survive, nothing is fetched
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}),
        tmp_path,
        fetch=fetcher,
        now=1000.0 + 90_000.0,
        force_refresh=True,
    )
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "no Pixabay API key set" in statuses[0].detail
    assert "cached copies kept" in statuses[0].detail
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_pixabay_rejected_key_reports_rejection(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    fetcher = _FakeFetcher(**{listing_url: WebSourceFetchError("HTTP Error 400: Bad Request")})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "Pixabay rejected the request (HTTP 400)" in statuses[0].detail


def test_refresh_pixabay_fetch_failure_detail_never_contains_the_api_key(tmp_path):
    # The real _fetch_url wraps every failure as
    # WebSourceFetchError(f"{reason} ({full request URL})") — the request
    # URL carries the profile's API key. The status detail is shown in CLI
    # output and the Settings refresh dialog, so it must carry only the
    # stored keyless search URL.
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    fetcher = _FakeFetcher(
        **{
            listing_url: WebSourceFetchError(
                f"<urlopen error [Errno -3] Temporary failure in name resolution> ({listing_url})"
            )
        }
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert PIXABAY_KEY not in statuses[0].detail
    assert "key=" not in statuses[0].detail
    assert search_url in statuses[0].detail
    assert "Temporary failure in name resolution" in statuses[0].detail


def test_refresh_pixabay_prunes_images_dropped_from_search(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    img_b = "https://cdn.pixabay.com/photo/b.jpg"
    fetcher = _FakeFetcher(
        **{listing_url: _pixabay_listing([img_a, img_b]), img_a: _png_bytes(), img_b: _png_bytes()}
    )
    profile = _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_b) + ".png")).is_file()

    # the search now only lists img_a; img_b's cache file is pruned
    fetcher.by_url[listing_url] = _pixabay_listing([img_a])
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["refreshed"]
    assert not (cache_dir / (web_source_stem(img_b) + ".png")).is_file()
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_pixabay_removed_from_profile_prunes_sidecar_and_images(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    fetcher = _FakeFetcher(**{listing_url: _pixabay_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / feed_stem_sidecar_name(search_url)).is_file()

    # profile no longer lists the search: a subsequent refresh prunes its files
    statuses = refresh_web_sources(_profile_with(pixabay_api_key=PIXABAY_KEY), tmp_path, fetch=fetcher, now=1000.0)
    assert statuses == []
    assert not (cache_dir / feed_stem_sidecar_name(search_url)).is_file()
    assert not (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_pixabay_offline_keeps_stale_images(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    fetcher = _FakeFetcher(**{listing_url: _pixabay_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY)
    first = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"

    fetcher.by_url[listing_url] = WebSourceFetchError("connection timed out")
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "connection timed out" in statuses[0].detail
    assert (web_source_cache_dir(tmp_path) / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_pixabay_empty_listing_reports_empty(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=nothing-found-here"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=nothing-found-here&key={PIXABAY_KEY}"
    fetcher = _FakeFetcher(**{listing_url: _pixabay_listing([])})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["empty"]
    assert "no image URLs" in statuses[0].detail


def test_refresh_pixabay_dry_run_never_fetches(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    fetcher = _FakeFetcher(**{listing_url: _pixabay_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY)
    statuses = refresh_web_sources(profile, tmp_path, dry_run=True, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["skipped"]
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()

    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    statuses = refresh_web_sources(profile, tmp_path, dry_run=True, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail


def test_refresh_pixabay_image_failure_reported_but_others_downloaded(tmp_path):
    search_url = PIXABAY_SEARCH_BASE + "?q=landscape"
    listing_url = PIXABAY_SEARCH_BASE + f"?q=landscape&key={PIXABAY_KEY}"
    img_a = "https://cdn.pixabay.com/photo/a.jpg"
    img_b = "https://cdn.pixabay.com/photo/b.jpg"
    fetcher = _FakeFetcher(
        **{listing_url: _pixabay_listing([img_a, img_b]), img_a: _png_bytes(), img_b: WebSourceFetchError("boom")}
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert "1 downloaded" in statuses[0].detail
    assert "1 failed: boom" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()
    assert not any(p.name.startswith(web_source_stem(img_b)) for p in cache_dir.iterdir())


def test_refresh_pixabay_raises_when_cancelled(tmp_path):
    search_url = PIXABAY_SEARCH_BASE
    fetcher = _FakeFetcher()
    with pytest.raises(WebSourceCancelled):
        refresh_web_sources(
            _profile_with({"type": WEB_PIXABAY_TYPE, "url": search_url}, pixabay_api_key=PIXABAY_KEY),
            tmp_path,
            fetch=fetcher,
            now=1000.0,
            cancelled=lambda: True,
        )
    assert fetcher.calls == []


UNSPLASH_KEY = "unsplashkey-0123456789"


def _unsplash_listing(urls: list[str]) -> bytes:
    """Build a minimal Unsplash search-listing JSON document."""
    results = [{"urls": {"raw": url}} for url in urls]
    return json.dumps({"total": len(results), "results": results}).encode()


def test_validate_unsplash_url_only_accepts_the_search_endpoint():
    assert validate_unsplash_url(UNSPLASH_SEARCH_BASE) == UNSPLASH_SEARCH_BASE
    with_query = UNSPLASH_SEARCH_BASE + "?query=landscape&orientation=landscape"
    assert validate_unsplash_url(with_query) == with_query
    # http (not https), other hosts, other paths, and garbage are all rejected
    assert validate_unsplash_url("http://api.unsplash.com/search/photos") is None
    assert validate_unsplash_url("https://www.unsplash.com/search/photos") is None
    assert validate_unsplash_url("https://api.unsplash.com/photos") is None
    assert validate_unsplash_url("https://api.unsplash.com/") is None
    assert validate_unsplash_url("https://evil.example.com/search/photos") is None
    assert validate_unsplash_url("not a url") is None
    assert validate_unsplash_url(None) is None
    # a stored URL carrying the API key (or any non-MBS parameter) is dropped, never fetched
    assert validate_unsplash_url(UNSPLASH_SEARCH_BASE + f"?query=x&client_id={UNSPLASH_KEY}") is None


def test_unsplash_search_field_errors_all_optional():
    assert unsplash_search_field_errors() == []
    assert unsplash_search_field_errors(q="", orientation="", min_width="", order="") == []


def test_unsplash_search_field_errors_query_too_long():
    errors = unsplash_search_field_errors(q="x" * 101)
    assert len(errors) == 1
    assert "100" in errors[0]
    # the boundary value is valid
    assert unsplash_search_field_errors(q="x" * 100) == []


def test_unsplash_search_field_errors_orientation_order():
    for good in ("landscape", "portrait"):
        assert unsplash_search_field_errors(orientation=good) == []
    assert unsplash_search_field_errors(orientation="diagonal")
    for good in ("relevant", "latest"):
        assert unsplash_search_field_errors(order=good) == []
    assert unsplash_search_field_errors(order="oldest")
    assert unsplash_search_field_errors(orientation="", order="") == []


def test_unsplash_search_field_errors_min_width():
    assert unsplash_search_field_errors(min_width="1920") == []
    assert unsplash_search_field_errors(min_width="0") == []
    assert unsplash_search_field_errors(min_width="100000") == []
    for bad in ("100001", "-1", "19.20", "abc", ""):
        if bad:
            assert unsplash_search_field_errors(min_width=bad), bad
    assert unsplash_search_field_errors(min_width=" 1920 ") == []  # surrounding whitespace is tolerated


def test_build_unsplash_search_url_builds_query_from_fields():
    url = build_unsplash_search_url(
        q="landscape sunset", orientation="landscape", min_width="1920", order="latest"
    )
    assert url == (
        UNSPLASH_SEARCH_BASE
        + "?query=landscape+sunset&orientation=landscape&min_width=1920&order_by=latest"
        + "&per_page=10"
    )
    # every produced URL passes the stored-entry validator and never carries a key
    assert validate_unsplash_url(url) == url
    assert "client_id" not in url and UNSPLASH_KEY not in url


def test_build_unsplash_search_url_invalid_fields_return_none():
    assert build_unsplash_search_url(q="x" * 101) is None
    assert build_unsplash_search_url(orientation="diagonal") is None
    assert build_unsplash_search_url(min_width="100001") is None
    assert build_unsplash_search_url(order="oldest") is None


def test_extract_unsplash_image_urls_prefers_best_available_field():
    listing = json.dumps(
        {
            "results": [
                {
                    "urls": {
                        "raw": "https://images.unsplash.com/photo-a-raw.jpg",
                        "full": "https://images.unsplash.com/photo-a-full.jpg",
                        "regular": "https://images.unsplash.com/photo-a-regular.jpg",
                    }
                },
                {
                    "urls": {
                        "full": "https://images.unsplash.com/photo-b-full.jpg",
                        "regular": "https://images.unsplash.com/photo-b-regular.jpg",
                    }
                },
                {"urls": {"regular": "https://images.unsplash.com/photo-c-regular.jpg"}},
            ]
        }
    ).encode()
    assert extract_unsplash_image_urls(listing) == [
        "https://images.unsplash.com/photo-a-raw.jpg",
        "https://images.unsplash.com/photo-b-full.jpg",
        "https://images.unsplash.com/photo-c-regular.jpg",
    ]


def test_extract_unsplash_image_urls_dedupes_and_bounds_limit():
    a = "https://images.unsplash.com/photo-a-raw.jpg"
    b = "https://images.unsplash.com/photo-b-raw.jpg"
    listing = _unsplash_listing([a, a, b] + [f"https://images.unsplash.com/photo-e{i}-raw.jpg" for i in range(20)])
    urls = extract_unsplash_image_urls(listing)
    assert len(urls) == UNSPLASH_MAX_IMAGES
    assert urls[0] == a
    assert urls[1] == b
    assert len(set(urls)) == len(urls)


def test_extract_unsplash_image_urls_malformed_or_empty_listing():
    assert extract_unsplash_image_urls(b"") == []
    assert extract_unsplash_image_urls(b"{not json") == []
    assert extract_unsplash_image_urls(b"[1, 2, 3]") == []
    assert extract_unsplash_image_urls(json.dumps({"total": 0}).encode()) == []
    assert extract_unsplash_image_urls(json.dumps({"results": "nope"}).encode()) == []
    assert extract_unsplash_image_urls(json.dumps({"results": [1, "x", None]}).encode()) == []
    # results without a usable http(s) image URL are skipped
    listing = json.dumps(
        {"results": [{"urls": {"raw": "ftp://unsplash.com/x.jpg"}}, {"urls": {"raw": 5}}, {"urls": {"id": "https://unsplash.com/p/1"}}]}
    ).encode()
    assert extract_unsplash_image_urls(listing) == []


def test_coerce_web_sources_keeps_unsplash_type_and_drops_keyed_url():
    search = UNSPLASH_SEARCH_BASE + "?query=landscape"
    entries = coerce_web_sources(
        [
            {"type": WEB_UNSPLASH_TYPE, "url": search},
            # an unsplash-typed entry pointing anywhere else is dropped
            {"type": WEB_UNSPLASH_TYPE, "url": "https://evil.example.com/search/photos"},
            # a stored URL carrying the API key is dropped, never fetched
            {"type": WEB_UNSPLASH_TYPE, "url": UNSPLASH_SEARCH_BASE + f"?query=x&client_id={UNSPLASH_KEY}"},
            # the same search URL de-dupes against the kept entry (first wins)
            {"url": search},
        ]
    )
    assert entries == [{"type": WEB_UNSPLASH_TYPE, "url": search}]


def test_web_source_cached_count_unsplash_counts_sidecar_listed_pictures(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    img_b = "https://images.unsplash.com/photo-b-raw.jpg"
    entry = {"type": WEB_UNSPLASH_TYPE, "url": search_url}
    assert web_source_cached_count(cache_dir, entry) == 0
    cache_dir.mkdir(parents=True)
    (cache_dir / feed_stem_sidecar_name(search_url)).write_text(
        json.dumps([web_source_stem(img_a), web_source_stem(img_b)]), encoding="utf-8"
    )
    (cache_dir / (web_source_stem(img_a) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 1
    (cache_dir / (web_source_stem(img_b) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 2


def test_refresh_unsplash_sends_key_as_header_not_in_any_url(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    fetcher = _FakeFetcher(**{search_url: _unsplash_listing([img_a]), img_a: _png_bytes()})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]
    # the listing request is the bare stored search URL: the key travels in
    # an Authorization header, so no fetched URL may ever carry it
    assert fetcher.calls == [search_url, img_a]
    assert all(UNSPLASH_KEY not in url and "client_id" not in url for url in fetcher.calls)
    cache_dir = web_source_cache_dir(tmp_path)
    names = sorted(p.name for p in cache_dir.iterdir())
    assert names == sorted(
        [
            web_source_stem(img_a) + ".png",
            feed_stem_sidecar_name(search_url),
        ]
    )


def test_refresh_unsplash_min_width_is_client_side_never_in_request_url(tmp_path):
    """The search API accepts no width parameter: min_width stays in the
    stored URL, is stripped from the fetched URL, and filters the results."""
    stored_url = UNSPLASH_SEARCH_BASE + "?query=wide&min_width=1920&per_page=10"
    request_url = UNSPLASH_SEARCH_BASE + "?query=wide&per_page=10"
    small = "https://images.unsplash.com/photo-small.jpg"
    large = "https://images.unsplash.com/photo-large.jpg"
    unmeasured = "https://images.unsplash.com/photo-unknown-size.jpg"
    document = json.dumps(
        {
            "total": 3,
            "results": [
                {"width": 800, "urls": {"raw": small}},
                {"width": 4000, "urls": {"raw": large}},
                {"urls": {"raw": unmeasured}},
            ],
        }
    ).encode()
    fetcher = _FakeFetcher(
        **{request_url: document, large: _png_bytes(), unmeasured: _png_bytes()}
    )
    statuses = refresh_web_sources(
        _profile_with(
            {"type": WEB_UNSPLASH_TYPE, "url": stored_url}, unsplash_api_key=UNSPLASH_KEY
        ),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]

    # the request went to the stored search minus the client-side filter
    assert fetcher.calls == [request_url, large, unmeasured]
    assert "min_width" not in request_url
    assert small not in fetcher.calls

    # the narrow picture was skipped, the wide and unmeasured ones cached
    cache_dir = web_source_cache_dir(tmp_path)
    names = {p.name for p in cache_dir.iterdir()}
    assert web_source_stem(large) + ".png" in names
    assert web_source_stem(unmeasured) + ".png" in names
    assert web_source_stem(small) + ".png" not in names
    assert feed_stem_sidecar_name(stored_url) in names
    assert UNSPLASH_KEY not in str(statuses)


def test_extract_unsplash_image_urls_filters_by_min_width():
    def listing(results):
        return json.dumps({"total": len(results), "results": results}).encode()

    document = listing(
        [
            {"width": 800, "urls": {"raw": "https://images.unsplash.com/small.jpg"}},
            {"width": 1920, "urls": {"raw": "https://images.unsplash.com/exact.jpg"}},
            {"urls": {"raw": "https://images.unsplash.com/unmeasured.jpg"}},
            {"width": "not-a-number", "urls": {"raw": "https://images.unsplash.com/bad-width.jpg"}},
        ]
    )
    assert extract_unsplash_image_urls(document, min_width=1920) == [
        "https://images.unsplash.com/exact.jpg",
        "https://images.unsplash.com/unmeasured.jpg",
        "https://images.unsplash.com/bad-width.jpg",
    ]
    # without the filter every usable URL is returned
    assert extract_unsplash_image_urls(document) == [
        "https://images.unsplash.com/small.jpg",
        "https://images.unsplash.com/exact.jpg",
        "https://images.unsplash.com/unmeasured.jpg",
        "https://images.unsplash.com/bad-width.jpg",
    ]


def test_validate_unsplash_url_rejects_legacy_order_parameter():
    # the API parameter is order_by; a hand-edited legacy 'order=' entry is
    # not a search MBS can refresh, so it is dropped
    assert validate_unsplash_url(UNSPLASH_SEARCH_BASE + "?order=latest&per_page=10") is None
    assert validate_unsplash_url(UNSPLASH_SEARCH_BASE + "?order_by=latest&per_page=10") == (
        UNSPLASH_SEARCH_BASE + "?order_by=latest&per_page=10"
    )


def test_refresh_unsplash_within_window_is_cached_without_fetching(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    fetcher = _FakeFetcher(**{search_url: _unsplash_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert fetcher.calls == [search_url, img_a]

    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 3600.0)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail
    assert fetcher.calls == [search_url, img_a]  # no re-fetch inside the window


def test_refresh_unsplash_missing_key_fails_without_fetching(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    fetcher = _FakeFetcher()
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "no Unsplash API key set" in statuses[0].detail
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()


def test_refresh_unsplash_key_removed_keeps_stale_images(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    fetcher = _FakeFetcher(**{search_url: _unsplash_listing([img_a]), img_a: _png_bytes()})
    with_key = _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY)
    first = refresh_web_sources(with_key, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()

    # the profile lost its key: cached copies survive, nothing is fetched
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}),
        tmp_path,
        fetch=fetcher,
        now=1000.0 + 90_000.0,
        force_refresh=True,
    )
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "no Unsplash API key set" in statuses[0].detail
    assert "cached copies kept" in statuses[0].detail
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_unsplash_rejected_key_reports_rejection(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    fetcher = _FakeFetcher(**{search_url: WebSourceFetchError("HTTP Error 401: Unauthorized")})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "Unsplash rejected the API key (HTTP 401)" in statuses[0].detail


def test_refresh_unsplash_rate_limited_reports_retry(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    fetcher = _FakeFetcher(**{search_url: WebSourceFetchError("HTTP Error 429: Too Many Requests")})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "Unsplash rate limit reached (HTTP 429)" in statuses[0].detail


def test_refresh_unsplash_rejected_search_reports_rejection(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    fetcher = _FakeFetcher(**{search_url: WebSourceFetchError("HTTP Error 400: Bad Request")})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "Unsplash rejected the search (HTTP 400)" in statuses[0].detail


def test_refresh_unsplash_fetch_failure_detail_never_contains_the_api_key(tmp_path):
    # The real _fetch_url wraps every failure as
    # WebSourceFetchError(f"{reason} ({full request URL})"). For Unsplash the
    # request URL is the bare stored search URL (the key travels in a header),
    # so the status detail can only contain the key if something regresses.
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    fetcher = _FakeFetcher(
        **{
            search_url: WebSourceFetchError(
                f"<urlopen error [Errno -3] Temporary failure in name resolution> ({search_url})"
            )
        }
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert UNSPLASH_KEY not in statuses[0].detail
    assert "client_id" not in statuses[0].detail
    assert "Client-ID" not in statuses[0].detail
    assert search_url in statuses[0].detail
    assert "Temporary failure in name resolution" in statuses[0].detail


def test_refresh_unsplash_prunes_images_dropped_from_search(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    img_b = "https://images.unsplash.com/photo-b-raw.jpg"
    fetcher = _FakeFetcher(
        **{search_url: _unsplash_listing([img_a, img_b]), img_a: _png_bytes(), img_b: _png_bytes()}
    )
    profile = _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_b) + ".png")).is_file()

    # the search now only lists img_a; img_b's cache file is pruned
    fetcher.by_url[search_url] = _unsplash_listing([img_a])
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["refreshed"]
    assert not (cache_dir / (web_source_stem(img_b) + ".png")).is_file()
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_unsplash_removed_from_profile_prunes_sidecar_and_images(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    fetcher = _FakeFetcher(**{search_url: _unsplash_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / feed_stem_sidecar_name(search_url)).is_file()

    # profile no longer lists the search: a subsequent refresh prunes its files
    statuses = refresh_web_sources(_profile_with(unsplash_api_key=UNSPLASH_KEY), tmp_path, fetch=fetcher, now=1000.0)
    assert statuses == []
    assert not (cache_dir / feed_stem_sidecar_name(search_url)).is_file()
    assert not (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_unsplash_offline_keeps_stale_images(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    fetcher = _FakeFetcher(**{search_url: _unsplash_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY)
    first = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"

    fetcher.by_url[search_url] = WebSourceFetchError("connection timed out")
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "connection timed out" in statuses[0].detail
    assert (web_source_cache_dir(tmp_path) / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_unsplash_empty_listing_reports_empty(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=nothing-found-here"
    fetcher = _FakeFetcher(**{search_url: _unsplash_listing([])})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["empty"]
    assert "no image URLs" in statuses[0].detail


def test_refresh_unsplash_dry_run_never_fetches(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    fetcher = _FakeFetcher(**{search_url: _unsplash_listing([img_a]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY)
    statuses = refresh_web_sources(profile, tmp_path, dry_run=True, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["skipped"]
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()

    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    statuses = refresh_web_sources(profile, tmp_path, dry_run=True, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail


def test_refresh_unsplash_image_failure_reported_but_others_downloaded(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE + "?query=landscape"
    img_a = "https://images.unsplash.com/photo-a-raw.jpg"
    img_b = "https://images.unsplash.com/photo-b-raw.jpg"
    fetcher = _FakeFetcher(
        **{search_url: _unsplash_listing([img_a, img_b]), img_a: _png_bytes(), img_b: WebSourceFetchError("boom")}
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert "1 downloaded" in statuses[0].detail
    assert "1 failed: boom" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()
    assert not any(p.name.startswith(web_source_stem(img_b)) for p in cache_dir.iterdir())


def test_refresh_unsplash_raises_when_cancelled(tmp_path):
    search_url = UNSPLASH_SEARCH_BASE
    fetcher = _FakeFetcher()
    with pytest.raises(WebSourceCancelled):
        refresh_web_sources(
            _profile_with({"type": WEB_UNSPLASH_TYPE, "url": search_url}, unsplash_api_key=UNSPLASH_KEY),
            tmp_path,
            fetch=fetcher,
            now=1000.0,
            cancelled=lambda: True,
        )
    assert fetcher.calls == []


# ---------------------------------------------------------------------------
# Flickr search sources
# ---------------------------------------------------------------------------

FLICKR_KEY = "flickrkey-0123456789"


def _flickr_listing(photos: list[dict]) -> bytes:
    """A JSONP-wrapped Flickr photos.search success document."""
    return ("jsonFlickrApi(" + json.dumps({"stat": "ok", "photos": {"photo": photos}}) + ")").encode()


def _flickr_fail_document(code: int, message: str) -> bytes:
    """A JSONP-wrapped Flickr failure document (Flickr answers HTTP 200)."""
    return ("jsonFlickrApi(" + json.dumps({"stat": "fail", "code": code, "message": message}) + ")").encode()


def test_validate_flickr_url_only_accepts_the_search_endpoint():
    assert validate_flickr_url(FLICKR_SEARCH_BASE) == FLICKR_SEARCH_BASE
    # the same endpoint without its trailing slash canonicalizes to the base
    assert validate_flickr_url("https://api.flickr.com/services/rest") == FLICKR_SEARCH_BASE
    with_query = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    assert validate_flickr_url(with_query) == with_query
    assert validate_flickr_url("http://api.flickr.com/services/rest/") is None
    assert validate_flickr_url("https://www.flickr.com/services/rest/") is None
    assert validate_flickr_url("https://api.flickr.com/services/") is None
    assert validate_flickr_url("https://api.flickr.com/services/rest/extra") is None
    assert validate_flickr_url("https://evil.example.com/services/rest/") is None
    assert validate_flickr_url("not a url") is None
    assert validate_flickr_url(None) is None
    # a stored URL carrying the API key is not a search MBS can refresh
    assert validate_flickr_url(FLICKR_SEARCH_BASE + f"?method=flickr.photos.search&api_key={FLICKR_KEY}") is None
    # any other parameter a hand-edited entry might carry is dropped too
    assert validate_flickr_url(FLICKR_SEARCH_BASE + "?method=flickr.photos.search&extras=url_l") is None
    # a different method is not this search
    assert validate_flickr_url(FLICKR_SEARCH_BASE + "?method=flickr.photos.getInfo&per_page=10") is None


def test_flickr_search_field_errors_all_optional():
    assert flickr_search_field_errors() == []
    assert flickr_search_field_errors(q="", sort="") == []
    for sort in ("relevance", "date-posted-desc", "interestingness-desc"):
        assert flickr_search_field_errors(sort=sort) == []


def test_flickr_search_field_errors_query_too_long():
    errors = flickr_search_field_errors(q="x" * 101)
    assert any("100 characters" in error for error in errors)
    assert flickr_search_field_errors(q="x" * 100) == []


def test_flickr_search_field_errors_unknown_sort():
    assert flickr_search_field_errors(sort="oldest")
    assert "Unknown sort choice." in flickr_search_field_errors(sort="oldest")


def test_build_flickr_search_url_builds_query_from_fields():
    # no filters: the bare listing (the API then returns its default order)
    bare = build_flickr_search_url()
    assert bare == FLICKR_SEARCH_BASE + "?method=flickr.photos.search&per_page=10"
    assert validate_flickr_url(bare) == bare

    url = build_flickr_search_url(q="landscape sunset", sort="interestingness-desc")
    assert url == (
        FLICKR_SEARCH_BASE
        + "?method=flickr.photos.search&text=landscape+sunset&sort=interestingness-desc&per_page=10"
    )
    assert validate_flickr_url(url) == url
    # the stored URL never carries the key
    assert FLICKR_KEY not in (bare or "") and FLICKR_KEY not in (url or "")


def test_build_flickr_search_url_invalid_fields_return_none():
    assert build_flickr_search_url(q="x" * 101) is None
    assert build_flickr_search_url(sort="oldest") is None


def test_extract_flickr_image_urls_prefers_best_available_field():
    listing = _flickr_listing(
        [
            {
                "id": "1",
                "url_o": "https://live.staticflickr.com/1/1-original.jpg",
                "url_z": "https://live.staticflickr.com/1/1-1600.jpg",
                "url_l": "https://live.staticflickr.com/1/1-1024.jpg",
                "url_c": "https://live.staticflickr.com/1/1-800c.jpg",
            },
            {"id": "2", "url_z": "https://live.staticflickr.com/2/2-1600.jpg", "url_l": "https://live.staticflickr.com/2/2-1024.jpg"},
            {"id": "3", "url_l": "https://live.staticflickr.com/3/3-1024.jpg"},
        ]
    )
    assert extract_flickr_image_urls(listing) == [
        "https://live.staticflickr.com/1/1-original.jpg",
        "https://live.staticflickr.com/2/2-1600.jpg",
        "https://live.staticflickr.com/3/3-1024.jpg",
    ]


def test_extract_flickr_image_urls_accepts_plain_json_and_single_photo_dict():
    plain = json.dumps({"stat": "ok", "photos": {"photo": [{"url_l": "https://live.staticflickr.com/9/9.jpg"}]}}).encode()
    assert extract_flickr_image_urls(plain) == ["https://live.staticflickr.com/9/9.jpg"]
    # Flickr answers a one-photo result with a dict, not a list
    single = json.dumps({"stat": "ok", "photos": {"photo": {"url_l": "https://live.staticflickr.com/8/8.jpg"}}}).encode()
    assert extract_flickr_image_urls(single) == ["https://live.staticflickr.com/8/8.jpg"]


def test_extract_flickr_image_urls_dedupes_and_bounds_limit():
    a = {"url_l": "https://live.staticflickr.com/dup/dup.jpg"}
    listing = _flickr_listing([a, dict(a)] + [{"url_l": f"https://live.staticflickr.com/e{i}/e{i}.jpg"} for i in range(20)])
    urls = extract_flickr_image_urls(listing)
    assert len(urls) == FLICKR_MAX_IMAGES
    assert urls[0] == "https://live.staticflickr.com/dup/dup.jpg"
    assert len(set(urls)) == len(urls)


def test_extract_flickr_image_urls_malformed_or_empty_listing():
    assert extract_flickr_image_urls(b"") == []
    assert extract_flickr_image_urls(b"{not json") == []
    assert extract_flickr_image_urls(b"[1, 2, 3]") == []
    assert extract_flickr_image_urls(json.dumps({"stat": "ok", "total": 0}).encode()) == []
    assert extract_flickr_image_urls(json.dumps({"stat": "ok", "photos": "nope"}).encode()) == []
    assert extract_flickr_image_urls(json.dumps({"stat": "ok", "photos": {"photo": [1, "x", None]}}).encode()) == []
    # a stat: fail document lists no pictures
    assert extract_flickr_image_urls(_flickr_fail_document(100, "Invalid API Key")) == []
    # photos without a usable http(s) image URL are skipped
    listing = _flickr_listing(
        [{"url_l": "ftp://flickr.com/x.jpg"}, {"url_o": 5}, {"id": "https://flickr.com/photos/1"}]
    )
    assert extract_flickr_image_urls(listing) == []


def test_flickr_listing_error_maps_fail_codes():
    assert flickr_listing_error(json.dumps({"stat": "ok", "photos": {}}).encode()) is None
    assert "rejected the API key" in (flickr_listing_error(_flickr_fail_document(100, "Invalid API Key")) or "")
    assert "rate limit" in (flickr_listing_error(_flickr_fail_document(101, "Request limits exceeded")) or "")
    assert "temporarily unavailable" in (flickr_listing_error(_flickr_fail_document(3, "Service not available")) or "")
    unknown = flickr_listing_error(_flickr_fail_document(9999, "Something unusual"))
    assert unknown is not None
    assert "code 9999" in unknown and "Something unusual" in unknown
    # the friendly message never carries the request URL or the key
    for document in (
        _flickr_fail_document(100, f"Invalid API Key (api_key={FLICKR_KEY})"),
        _flickr_fail_document(101, "limit"),
    ):
        assert FLICKR_KEY not in (flickr_listing_error(document) or "")


def test_flickr_listing_error_maps_numeric_string_codes():
    # a proxied or hand-built fail document may carry the code as a string
    document = json.dumps({"stat": "fail", "code": "100", "message": "Invalid API Key"}).encode()
    assert "rejected the API key" in (flickr_listing_error(document) or "")
    unknown = flickr_listing_error(json.dumps({"stat": "fail", "code": "nope", "message": "odd"}).encode())
    assert unknown is not None
    assert "odd" in unknown


def test_coerce_web_sources_keeps_flickr_type_and_drops_keyed_url():
    search = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    entries = coerce_web_sources(
        [
            {"type": WEB_FLICKR_TYPE, "url": search},
            # a flickr-typed entry pointing anywhere else is dropped
            {"type": WEB_FLICKR_TYPE, "url": "https://evil.example.com/services/rest/"},
            # a stored URL carrying the API key is dropped, never fetched
            {"type": WEB_FLICKR_TYPE, "url": FLICKR_SEARCH_BASE + f"?method=flickr.photos.search&api_key={FLICKR_KEY}"},
            # the same search URL de-dupes against the kept entry (first wins)
            {"url": search},
        ]
    )
    assert entries == [{"type": WEB_FLICKR_TYPE, "url": search}]


def test_web_source_cached_count_flickr_counts_sidecar_listed_pictures(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    img_a = "https://live.staticflickr.com/1/1.jpg"
    img_b = "https://live.staticflickr.com/2/2.jpg"
    entry = {"type": WEB_FLICKR_TYPE, "url": search_url}
    assert web_source_cached_count(cache_dir, entry) == 0
    cache_dir.mkdir(parents=True)
    (cache_dir / feed_stem_sidecar_name(search_url)).write_text(
        json.dumps([web_source_stem(img_a), web_source_stem(img_b)]), encoding="utf-8"
    )
    (cache_dir / (web_source_stem(img_a) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 1
    (cache_dir / (web_source_stem(img_b) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 2


def test_refresh_flickr_appends_key_to_listing_request_not_stored_url(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + "?method=flickr.photos.search&text=landscape&per_page=10"
        + f"&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    img_a = "https://live.staticflickr.com/1/1.jpg"
    fetcher = _FakeFetcher(**{listing_url: _flickr_listing([{"url_l": img_a}]), img_a: _png_bytes()})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]
    # the key rides on the listing request only; the stored URL is keyless
    assert fetcher.calls == [listing_url, img_a]
    assert FLICKR_KEY not in search_url
    cache_dir = web_source_cache_dir(tmp_path)
    names = sorted(p.name for p in cache_dir.iterdir())
    assert names == sorted(
        [web_source_stem(img_a) + ".png", feed_stem_sidecar_name(search_url)]
    )


def test_refresh_flickr_within_window_is_cached_without_fetching(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    img_a = "https://live.staticflickr.com/1/1.jpg"
    fetcher = _FakeFetcher(**{listing_url: _flickr_listing([{"url_l": img_a}]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert fetcher.calls == [listing_url, img_a]

    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 3600.0)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail
    assert fetcher.calls == [listing_url, img_a]  # no re-fetch inside the window


def test_refresh_flickr_missing_key_fails_without_fetching(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    fetcher = _FakeFetcher()
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}), tmp_path, fetch=fetcher, now=1000.0
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "no Flickr API key set" in statuses[0].detail
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()


def test_refresh_flickr_key_removed_keeps_stale_images(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    img_a = "https://live.staticflickr.com/1/1.jpg"
    fetcher = _FakeFetcher(**{listing_url: _flickr_listing([{"url_l": img_a}]), img_a: _png_bytes()})
    with_key = _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY)
    first = refresh_web_sources(with_key, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()

    # the profile lost its key: cached copies survive, nothing is fetched
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}),
        tmp_path,
        fetch=fetcher,
        now=1000.0 + 90_000.0,
        force_refresh=True,
    )
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "no Flickr API key set" in statuses[0].detail
    assert "cached copies kept" in statuses[0].detail
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_flickr_rejected_request_reports_rejection(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    fetcher = _FakeFetcher(**{listing_url: WebSourceFetchError("HTTP Error 400: Bad Request")})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "Flickr rejected the request (HTTP 400)" in statuses[0].detail


def test_refresh_flickr_fail_document_reports_error_without_url_or_key(tmp_path):
    # Flickr answers most API failures with HTTP 200 and a stat: fail
    # document; the friendly message must not echo the request URL (which
    # carries the key)
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    fetcher = _FakeFetcher(**{listing_url: _flickr_fail_document(100, "Invalid API Key (Key has invalid format)")})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "rejected the API key" in statuses[0].detail
    assert FLICKR_KEY not in statuses[0].detail
    assert "api_key" not in statuses[0].detail
    assert listing_url not in statuses[0].detail


def test_refresh_flickr_fetch_failure_detail_never_contains_the_api_key(tmp_path):
    # The real _fetch_url wraps every failure as
    # WebSourceFetchError(f"{reason} ({full request URL})"). For Flickr the
    # request URL carries the profile's key, so the status detail must be
    # rewritten to the stored keyless search URL.
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    fetcher = _FakeFetcher(
        **{
            listing_url: WebSourceFetchError(
                f"<urlopen error [Errno -3] Temporary failure in name resolution> ({listing_url})"
            )
        }
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert FLICKR_KEY not in statuses[0].detail
    assert "api_key" not in statuses[0].detail
    assert search_url in statuses[0].detail
    assert "Temporary failure in name resolution" in statuses[0].detail


def test_refresh_flickr_prunes_images_dropped_from_search(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    img_a = "https://live.staticflickr.com/1/1.jpg"
    img_b = "https://live.staticflickr.com/2/2.jpg"
    fetcher = _FakeFetcher(
        **{listing_url: _flickr_listing([{"url_l": img_a}, {"url_l": img_b}]), img_a: _png_bytes(), img_b: _png_bytes()}
    )
    profile = _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_b) + ".png")).is_file()

    # the search now only lists img_a; img_b's cache file is pruned
    fetcher.by_url[listing_url] = _flickr_listing([{"url_l": img_a}])
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["refreshed"]
    assert not (cache_dir / (web_source_stem(img_b) + ".png")).is_file()
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_flickr_removed_from_profile_prunes_sidecar_and_images(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    img_a = "https://live.staticflickr.com/1/1.jpg"
    fetcher = _FakeFetcher(**{listing_url: _flickr_listing([{"url_l": img_a}]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / feed_stem_sidecar_name(search_url)).is_file()

    # profile no longer lists the search: a subsequent refresh prunes its files
    statuses = refresh_web_sources(_profile_with(flickr_api_key=FLICKR_KEY), tmp_path, fetch=fetcher, now=1000.0)
    assert statuses == []
    assert not (cache_dir / feed_stem_sidecar_name(search_url)).is_file()
    assert not (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_flickr_offline_keeps_stale_images(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    img_a = "https://live.staticflickr.com/1/1.jpg"
    fetcher = _FakeFetcher(**{listing_url: _flickr_listing([{"url_l": img_a}]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY)
    first = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"

    fetcher.by_url[listing_url] = WebSourceFetchError("connection timed out")
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "connection timed out" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(img_a) + ".png")).is_file()


def test_refresh_flickr_dry_run_never_fetches(tmp_path):
    search_url = FLICKR_SEARCH_BASE + "?method=flickr.photos.search&text=landscape&per_page=10"
    listing_url = (
        FLICKR_SEARCH_BASE
        + f"?method=flickr.photos.search&text=landscape&per_page=10&api_key={FLICKR_KEY}&format=json&extras=url_o%2Curl_z%2Curl_l%2Curl_c"
    )
    img_a = "https://live.staticflickr.com/1/1.jpg"
    fetcher = _FakeFetcher(**{listing_url: _flickr_listing([{"url_l": img_a}]), img_a: _png_bytes()})
    profile = _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY)

    # no cache yet: a dry run reports skipped and fetches nothing
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0, dry_run=True)
    assert [s.status for s in statuses] == ["skipped"]
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()

    # after a real refresh, the dry run reports the cached copy
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, dry_run=True)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail


def test_refresh_flickr_raises_when_cancelled(tmp_path):
    search_url = FLICKR_SEARCH_BASE
    fetcher = _FakeFetcher()
    with pytest.raises(WebSourceCancelled):
        refresh_web_sources(
            _profile_with({"type": WEB_FLICKR_TYPE, "url": search_url}, flickr_api_key=FLICKR_KEY),
            tmp_path,
            fetch=fetcher,
            now=1000.0,
            cancelled=lambda: True,
        )
    assert fetcher.calls == []


# ---------------------------------------------------------------------------
# Immich search sources (self-hosted)
# ---------------------------------------------------------------------------

IMMICH_KEY = "immichkey-0123456789"
IMMICH_SERVER = "http://localhost:2283"
IMMICH_SEARCH_URL = IMMICH_SERVER + "/api/search/metadata"
IMMICH_ASSET_A = "0f8fad5b-d9cb-469f-a165-70867728950e"
IMMICH_ASSET_B = "7d1b8f2e-3a4c-4e5d-9f0a-1b2c3d4e5f60"


def _immich_preview_url(asset_id: str) -> str:
    return f"{IMMICH_SERVER}/api/assets/{asset_id}/thumbnail?size=preview"


def _immich_listing(items: list) -> bytes:
    """A current Immich search document: {"assets": {"items": [...]}}."""
    return json.dumps({"assets": {"items": items}}).encode()


def test_validate_immich_url_only_accepts_the_search_endpoint():
    assert validate_immich_url(IMMICH_SEARCH_URL) == IMMICH_SEARCH_URL
    # the server address alone (no endpoint) is not a stored search URL
    assert validate_immich_url(IMMICH_SERVER) is None
    assert validate_immich_url(IMMICH_SERVER + "/api/assets/x/file") is None
    with_query = IMMICH_SEARCH_URL + "?order=asc&favorites=1"
    assert validate_immich_url(with_query) == with_query
    # the default order canonicalizes back to the bare endpoint URL
    assert validate_immich_url(IMMICH_SEARCH_URL + "?order=desc") == IMMICH_SEARCH_URL
    assert validate_immich_url(IMMICH_SEARCH_URL + "?order=desc&favorites=1") == (
        IMMICH_SEARCH_URL + "?favorites=1"
    )
    # a reverse-proxy path prefix is kept, not stripped
    proxied = "http://photo.home.lan/immich/api/search/metadata"
    assert validate_immich_url(proxied) == proxied
    assert validate_immich_url("https://example.com/api/search/metadata/extra") is None
    assert validate_immich_url("http://localhost:2283/api/search/metadata/") is None
    assert validate_immich_url("not a url") is None
    assert validate_immich_url(None) is None
    # any parameter MBS does not build (or a bad value) drops the entry
    assert validate_immich_url(IMMICH_SEARCH_URL + "?order=oldest") is None
    assert validate_immich_url(IMMICH_SEARCH_URL + "?favorites=2") is None
    assert validate_immich_url(IMMICH_SEARCH_URL + "?order=desc&bogus=1") is None
    assert validate_immich_url(IMMICH_SEARCH_URL + "?order=desc&order=asc") is None


def test_immich_search_field_errors_server_required():
    errors = immich_search_field_errors("")
    assert any("server URL is required" in error for error in errors)
    assert immich_search_field_errors("http://localhost:2283") == []
    assert immich_search_field_errors("http://localhost:2283", order="asc", favorites=True) == []
    for order in IMMICH_ORDERS:
        assert immich_search_field_errors("http://localhost:2283", order=order) == []


def test_immich_search_field_errors_invalid_server():
    assert any(
        "http:// or https:// address" in error for error in immich_search_field_errors("not a url")
    )
    assert any(
        "http:// or https:// address" in error for error in immich_search_field_errors("ftp://localhost:2283")
    )
    assert immich_search_field_errors("http://" + "a" * 200 + ":2283")
    assert immich_search_field_errors("http://localhost:2283" + "a" * 190)
    # pasting the full endpoint is caught, a proxy prefix is fine
    errors = immich_search_field_errors(IMMICH_SEARCH_URL)
    assert any("do not include the /api/search/metadata endpoint" in error.lower() for error in errors)
    assert immich_search_field_errors("http://photo.home.lan/immich") == []


def test_immich_search_field_errors_unknown_order():
    assert "Unknown order choice." in immich_search_field_errors("http://localhost:2283", order="oldest")


def test_build_immich_search_url_builds_query_from_fields():
    bare = build_immich_search_url("http://localhost:2283")
    assert bare == IMMICH_SEARCH_URL
    assert validate_immich_url(bare) == bare
    # trailing slash is normalized; the default order adds nothing
    assert build_immich_search_url("http://localhost:2283/") == IMMICH_SEARCH_URL
    asc = build_immich_search_url("http://localhost:2283", order="asc")
    assert asc == IMMICH_SEARCH_URL + "?order=asc"
    assert validate_immich_url(asc) == asc
    both = build_immich_search_url("http://photo.home.lan:2283/immich", order="asc", favorites=True)
    assert both == "http://photo.home.lan:2283/immich/api/search/metadata?order=asc&favorites=1"
    assert validate_immich_url(both) == both
    # the URL never carries an API key
    for url in (bare, asc, both):
        assert IMMICH_KEY not in url and "key=" not in url


def test_build_immich_search_url_invalid_fields_return_none():
    assert build_immich_search_url("") is None
    assert build_immich_search_url("not a url") is None
    assert build_immich_search_url("http://localhost:2283", order="oldest") is None
    assert build_immich_search_url(IMMICH_SEARCH_URL) is None


def test_extract_immich_image_urls_accepts_listing_shapes():
    listing = _immich_listing(
        [
            {"id": IMMICH_ASSET_A, "type": "IMAGE"},
            {"id": IMMICH_ASSET_B, "type": "IMAGE", "extra": "ignored"},
        ]
    )
    assert extract_immich_image_urls(listing, IMMICH_SEARCH_URL) == [
        _immich_preview_url(IMMICH_ASSET_A),
        _immich_preview_url(IMMICH_ASSET_B),
    ]
    # older v1.x servers answer with a top-level items list or a bare list
    plain = json.dumps({"items": [{"id": IMMICH_ASSET_A, "type": "IMAGE"}]}).encode()
    assert extract_immich_image_urls(plain, IMMICH_SEARCH_URL) == [_immich_preview_url(IMMICH_ASSET_A)]
    bare_list = json.dumps([{"id": IMMICH_ASSET_B, "type": "IMAGE"}]).encode()
    assert extract_immich_image_urls(bare_list, IMMICH_SEARCH_URL) == [_immich_preview_url(IMMICH_ASSET_B)]


def test_extract_immich_image_urls_skips_videos_non_uuids_and_junk():
    listing = _immich_listing(
        [
            {"id": IMMICH_ASSET_A, "type": "VIDEO"},
            {"id": IMMICH_ASSET_B, "type": "AUDIO"},
            {"id": "not-a-uuid", "type": "IMAGE"},
            {"id": "", "type": "IMAGE"},
            {"type": "IMAGE"},
            "not a dict",
            42,
            None,
            # a type-less entry is kept (older servers omit it)
            {"id": IMMICH_ASSET_A},
        ]
    )
    assert extract_immich_image_urls(listing, IMMICH_SEARCH_URL) == [_immich_preview_url(IMMICH_ASSET_A)]


def test_extract_immich_image_urls_dedupes_and_bounds_limit():
    items = (
        [{"id": IMMICH_ASSET_A, "type": "IMAGE"}]
        + [{"id": IMMICH_ASSET_A, "type": "IMAGE"}]
        + [
            {
                "id": f"11111111-2222-3333-4444-{i:012d}",
                "type": "IMAGE",
            }
            for i in range(IMMICH_MAX_IMAGES + 5)
        ]
    )
    urls = extract_immich_image_urls(_immich_listing(items), IMMICH_SEARCH_URL)
    assert len(urls) == IMMICH_MAX_IMAGES
    assert urls[0] == _immich_preview_url(IMMICH_ASSET_A)
    assert len(set(urls)) == len(urls)


def test_extract_immich_image_urls_malformed_or_empty_listing():
    assert extract_immich_image_urls(b"", IMMICH_SEARCH_URL) == []
    assert extract_immich_image_urls(b"{not json", IMMICH_SEARCH_URL) == []
    assert extract_immich_image_urls(b"[1, 2, 3]", IMMICH_SEARCH_URL) == []
    assert extract_immich_image_urls(json.dumps({"assets": {}}).encode(), IMMICH_SEARCH_URL) == []
    assert extract_immich_image_urls(json.dumps({"assets": "nope"}).encode(), IMMICH_SEARCH_URL) == []
    assert extract_immich_image_urls(json.dumps({"assets": {"items": "nope"}}).encode(), IMMICH_SEARCH_URL) == []
    assert extract_immich_image_urls(json.dumps({"assets": {"items": [1, "x", None]}}).encode(), IMMICH_SEARCH_URL) == []
    # a server front page (mis-addressed URL) lists no pictures
    assert extract_immich_image_urls(b"<html><body>Immich</body></html>", IMMICH_SEARCH_URL) == []


def test_coerce_web_sources_keeps_immich_type_and_drops_invalid_url():
    entries = coerce_web_sources(
        [
            {"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL},
            # an immich-typed entry without the search endpoint is dropped
            {"type": WEB_IMMICH_TYPE, "url": IMMICH_SERVER + "/api/assets/x/file"},
            # a stored URL carrying an unknown parameter is dropped, never fetched
            {"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL + "?order=desc&bogus=1"},
            # the same search URL de-dupes against the kept entry (first wins)
            {"url": IMMICH_SEARCH_URL},
        ]
    )
    assert entries == [{"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}]


def test_web_source_cached_count_immich_counts_sidecar_listed_pictures(tmp_path):
    cache_dir = web_source_cache_dir(tmp_path)
    entry = {"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}
    assert web_source_cached_count(cache_dir, entry) == 0
    cache_dir.mkdir(parents=True)
    preview_a = _immich_preview_url(IMMICH_ASSET_A)
    preview_b = _immich_preview_url(IMMICH_ASSET_B)
    (cache_dir / feed_stem_sidecar_name(IMMICH_SEARCH_URL)).write_text(
        json.dumps([web_source_stem(preview_a), web_source_stem(preview_b)]), encoding="utf-8"
    )
    (cache_dir / (web_source_stem(preview_a) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 1
    (cache_dir / (web_source_stem(preview_b) + ".png")).write_bytes(_png_bytes())
    assert web_source_cached_count(cache_dir, entry) == 2


def test_refresh_immich_sends_keyless_urls_and_caches_pictures(tmp_path):
    listing = _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}])
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: listing, _immich_preview_url(IMMICH_ASSET_A): _png_bytes()})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]
    # the listing POST and the preview download are the only requests;
    # neither URL (and therefore no status text) can carry the key
    assert fetcher.calls == [IMMICH_SEARCH_URL, _immich_preview_url(IMMICH_ASSET_A)]
    assert IMMICH_KEY not in IMMICH_SEARCH_URL
    cache_dir = web_source_cache_dir(tmp_path)
    names = sorted(p.name for p in cache_dir.iterdir())
    assert names == sorted(
        [web_source_stem(_immich_preview_url(IMMICH_ASSET_A)) + ".png", feed_stem_sidecar_name(IMMICH_SEARCH_URL)]
    )
    assert "1 image(s) listed, 1 downloaded, 0 kept" in statuses[0].detail


def test_refresh_immich_preserves_reverse_proxy_path_prefix(tmp_path):
    # A server behind a reverse-proxy path prefix (documented and accepted
    # by the dialog/CLI) must keep the prefix on the listing POST and on
    # every preview download — the rebuilt URLs hit the configured address.
    server = "http://photo.home.lan/immich"
    search_url = server + "/api/search/metadata"
    preview_a = f"{server}/api/assets/{IMMICH_ASSET_A}/thumbnail?size=preview"
    listing = _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}])
    fetcher = _FakeFetcher(**{search_url: listing, preview_a: _png_bytes()})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_IMMICH_TYPE, "url": search_url}, immich_api_key=IMMICH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["refreshed"]
    assert fetcher.calls == [search_url, preview_a]
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(preview_a) + ".png")).is_file()


def test_refresh_immich_within_window_is_cached_without_fetching(tmp_path):
    listing = _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}])
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: listing, _immich_preview_url(IMMICH_ASSET_A): _png_bytes()})
    profile = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert fetcher.calls == [IMMICH_SEARCH_URL, _immich_preview_url(IMMICH_ASSET_A)]

    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 3600.0)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail
    assert fetcher.calls == [IMMICH_SEARCH_URL, _immich_preview_url(IMMICH_ASSET_A)]  # no re-fetch inside the window


def test_refresh_immich_missing_key_fails_without_fetching(tmp_path):
    fetcher = _FakeFetcher()
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "no Immich API key set" in statuses[0].detail
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()


def test_refresh_immich_key_removed_keeps_stale_images(tmp_path):
    listing = _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}])
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: listing, _immich_preview_url(IMMICH_ASSET_A): _png_bytes()})
    with_key = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)
    first = refresh_web_sources(with_key, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(_immich_preview_url(IMMICH_ASSET_A)) + ".png")).is_file()

    # the profile lost its key: cached copies survive, nothing is fetched
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}),
        tmp_path,
        fetch=fetcher,
        now=1000.0 + 90_000.0,
        force_refresh=True,
    )
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "no Immich API key set" in statuses[0].detail
    assert "cached copies kept" in statuses[0].detail
    assert (cache_dir / (web_source_stem(_immich_preview_url(IMMICH_ASSET_A)) + ".png")).is_file()


def test_refresh_immich_rejected_request_reports_rejection(tmp_path):
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: WebSourceFetchError("HTTP Error 401: Unauthorized")})
    profile = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["failed"]
    assert "Immich rejected the API key (HTTP 401/403)" in statuses[0].detail
    # a 403 (valid key without permission) reports the same guidance
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: WebSourceFetchError("HTTP Error 403: Forbidden")})
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["failed"]
    assert "Immich rejected the API key (HTTP 401/403)" in statuses[0].detail


def test_refresh_immich_wrong_server_404_reports_address(tmp_path):
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: WebSourceFetchError("HTTP Error 404: Not Found")})
    profile = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert [s.status for s in statuses] == ["failed"]
    assert "no Immich server answered at that address (HTTP 404)" in statuses[0].detail


def test_refresh_immich_html_answer_reports_page_error(tmp_path):
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: b"<html><body>not the API</body></html>"})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert "answered with a web page" in statuses[0].detail


def test_refresh_immich_empty_listing_reports_empty(tmp_path):
    fetcher = _FakeFetcher(**{IMMICH_SEARCH_URL: _immich_listing([])})
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["empty"]
    assert "search lists no image URLs" in statuses[0].detail


def test_refresh_immich_fetch_failure_detail_never_contains_the_api_key(tmp_path):
    # The key travels only in request headers, so no request URL can carry
    # it; the status detail (which may echo a URL) must never contain it.
    fetcher = _FakeFetcher(
        **{
            IMMICH_SEARCH_URL: WebSourceFetchError(
                f"<urlopen error [Errno -3] Temporary failure in name resolution> ({IMMICH_SEARCH_URL})"
            )
        }
    )
    statuses = refresh_web_sources(
        _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY),
        tmp_path,
        fetch=fetcher,
        now=1000.0,
    )
    assert [s.status for s in statuses] == ["failed"]
    assert IMMICH_KEY not in statuses[0].detail
    assert "x-api-key" not in statuses[0].detail
    assert IMMICH_SEARCH_URL in statuses[0].detail
    assert "Temporary failure in name resolution" in statuses[0].detail


def test_refresh_immich_prunes_images_dropped_from_search(tmp_path):
    preview_a = _immich_preview_url(IMMICH_ASSET_A)
    preview_b = _immich_preview_url(IMMICH_ASSET_B)
    fetcher = _FakeFetcher(
        **{
            IMMICH_SEARCH_URL: _immich_listing(
                [{"id": IMMICH_ASSET_A, "type": "IMAGE"}, {"id": IMMICH_ASSET_B, "type": "IMAGE"}]
            ),
            preview_a: _png_bytes(),
            preview_b: _png_bytes(),
        }
    )
    profile = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(preview_b) + ".png")).is_file()

    # the search now only lists asset A; B's cache file is pruned
    fetcher.by_url[IMMICH_SEARCH_URL] = _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}])
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["refreshed"]
    assert not (cache_dir / (web_source_stem(preview_b) + ".png")).is_file()
    assert (cache_dir / (web_source_stem(preview_a) + ".png")).is_file()


def test_refresh_immich_removed_from_profile_prunes_sidecar_and_images(tmp_path):
    preview_a = _immich_preview_url(IMMICH_ASSET_A)
    fetcher = _FakeFetcher(
        **{IMMICH_SEARCH_URL: _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}]), preview_a: _png_bytes()}
    )
    profile = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / feed_stem_sidecar_name(IMMICH_SEARCH_URL)).is_file()

    # profile no longer lists the search: a subsequent refresh prunes its files
    statuses = refresh_web_sources(_profile_with(immich_api_key=IMMICH_KEY), tmp_path, fetch=fetcher, now=1000.0)
    assert statuses == []
    assert not (cache_dir / feed_stem_sidecar_name(IMMICH_SEARCH_URL)).is_file()
    assert not (cache_dir / (web_source_stem(preview_a) + ".png")).is_file()


def test_refresh_immich_offline_keeps_stale_images(tmp_path):
    preview_a = _immich_preview_url(IMMICH_ASSET_A)
    fetcher = _FakeFetcher(
        **{IMMICH_SEARCH_URL: _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}]), preview_a: _png_bytes()}
    )
    profile = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)
    first = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    assert first[0].status == "refreshed"

    fetcher.by_url[IMMICH_SEARCH_URL] = WebSourceFetchError("connection timed out")
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, force_refresh=True)
    assert [s.status for s in statuses] == ["stale-kept"]
    assert "connection timed out" in statuses[0].detail
    cache_dir = web_source_cache_dir(tmp_path)
    assert (cache_dir / (web_source_stem(preview_a) + ".png")).is_file()


def test_refresh_immich_dry_run_never_fetches(tmp_path):
    preview_a = _immich_preview_url(IMMICH_ASSET_A)
    fetcher = _FakeFetcher(
        **{IMMICH_SEARCH_URL: _immich_listing([{"id": IMMICH_ASSET_A, "type": "IMAGE"}]), preview_a: _png_bytes()}
    )
    profile = _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY)

    # no cache yet: a dry run reports skipped and fetches nothing
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0, dry_run=True)
    assert [s.status for s in statuses] == ["skipped"]
    assert fetcher.calls == []
    assert not web_source_cache_dir(tmp_path).exists()

    # after a real refresh, the dry run reports the cached copy
    refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0)
    statuses = refresh_web_sources(profile, tmp_path, fetch=fetcher, now=1000.0 + 90_000.0, dry_run=True)
    assert [s.status for s in statuses] == ["cached"]
    assert "1 image(s) cached" in statuses[0].detail


def test_refresh_immich_raises_when_cancelled(tmp_path):
    fetcher = _FakeFetcher()
    with pytest.raises(WebSourceCancelled):
        refresh_web_sources(
            _profile_with({"type": WEB_IMMICH_TYPE, "url": IMMICH_SEARCH_URL}, immich_api_key=IMMICH_KEY),
            tmp_path,
            fetch=fetcher,
            now=1000.0,
            cancelled=lambda: True,
        )
    assert fetcher.calls == []
