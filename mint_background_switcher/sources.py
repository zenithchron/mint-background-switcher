"""Web picture sources: the extension point for non-folder picture sources.

Seven provider types are shipped: direct image URLs, RSS/Atom picture feeds,
Wallhaven searches, Pixabay searches, Unsplash searches, Flickr searches, and
Immich searches
(a self-hosted Immich photo library). Each profile can
list up to ``MAX_WEB_SOURCES`` ``http(s)`` entries, where an entry either
points at one image file (``type == "url"``), at an RSS/Atom feed whose items
carry pictures (``type == "feed"``), at a Wallhaven search-listing API URL
(``type == "wallhaven"``), at a Pixabay search-listing API URL (``type ==
"pixabay"``), at an Unsplash search-listing API URL (``type ==
"unsplash"``), at a Flickr search-listing API URL (``type == "flickr"``), or
at an Immich search-listing API URL (``type == "immich"``).
On every switch the sources are resolved to cached copies
under the working directory's ``web_sources`` folder, and the cached files
join the rotation pool exactly like a local folder.

Design notes:

* Sources are fail-open: an unreachable, oversized, or non-image URL is
  reported for that source and never blocks rotation. If a URL was already
  downloaded, its cached copy keeps rotating while the URL is offline.
* Each URL is re-downloaded at most once per ``WEB_SOURCE_REFRESH_HOURS``;
  ``force_refresh`` re-downloads immediately. A feed or Wallhaven search is
  re-fetched on the same window; pictures that are still listed are kept,
  new ones are downloaded, and pictures no longer listed are pruned.
* Feed extraction is one picture per item, in feed order: an image
  ``enclosure``, then ``media:content``, then ``media:thumbnail``, then the
  first ``<img>`` in the item's content/description. Relative URLs resolve
  against the feed URL; non-http(s) URLs are dropped.
* Wallhaven extraction is the ``path`` field of each wallpaper in the
  search-listing response, in listing order, de-duplicated and bounded to
  the first ``WALLHAVEN_MAX_IMAGES`` entries. The listing is fetched from
  the keyless public API (no account, no API key) and never requests
  anything beyond the default SFW purity.
* Pixabay, Unsplash, Flickr, and Immich searches are the same scheme with a
  per-profile free API key. The key is never stored in the source URL:
  Pixabay and Flickr receive it as a query parameter (``key`` / ``api_key``)
  appended to the listing request, Unsplash as an ``Authorization:
*** Client-ID *** request header, and Immich as an ``x-api-key``
  request header on the JSON listing POST and every preview download, so
  the key can never appear in a
  stored entry, a log line, or a status detail (listing error text is
  rewritten to carry the stored keyless URL instead). Pixabay's and
  Unsplash's default content filter (safe for work) is used, and unauthenticated
  Flickr calls can only ever see safe content, so nothing beyond it is ever
  requested. Immich is a self-hosted library: the profile's server address
  is part of the stored search URL, the listing is a POST to the server's
  ``/api/search/metadata`` endpoint (newest-first by default, oldest-first
  or favorites-only as options), and pictures are the assets' ``preview``
  renditions (processed JPEGs that are always present and decodable).
* Dry runs never touch the network or the cache.
* Cache files are named ``<sha256(url) prefix>.<ext>``. Files for URLs that
  are no longer configured are pruned so removed sources stop rotating.
  Feed and Wallhaven-search ownership is tracked in a ``<stem>.images.json``
  sidecar so only the source that listed a picture can prune it.
* The rotation pipeline only ever sees local folders, so adding a provider
  never touches it again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING, Any

from PIL import Image

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids import cycles
    from .config import Config, Profile

WEB_SOURCE_TYPE = "url"
WEB_FEED_TYPE = "feed"
WEB_WALLHAVEN_TYPE = "wallhaven"
WEB_PIXABAY_TYPE = "pixabay"
WEB_UNSPLASH_TYPE = "unsplash"
WEB_FLICKR_TYPE = "flickr"
WEB_IMMICH_TYPE = "immich"
WEB_SOURCE_DIRNAME = "web_sources"
MAX_WEB_SOURCES = 20
MAX_WEB_SOURCE_URL_LENGTH = 2048
WEB_SOURCE_REFRESH_HOURS = 24.0
WEB_SOURCE_MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
WEB_SOURCE_TIMEOUT_SECONDS = 30
RSS_MAX_IMAGES_PER_FEED = 10
FEED_MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
FEED_SIDECAR_SUFFIX = ".images.json"
DOWNLOAD_CHUNK_BYTES = 1024 * 1024
USER_AGENT = "MintBackgroundSwitcher/0.2 (+https://github.com/zenithchron/mint-background-switcher)"

# Pixabay image search API (free key required; https://pixabay.com/api/docs/).
# The API key is never stored in the source URL: it lives on the profile and
# is appended to the listing request at refresh time.
PIXABAY_SEARCH_BASE = "https://pixabay.com/api/"
PIXABAY_MAX_IMAGES = 10
PIXABAY_MAX_QUERY_LENGTH = 100
PIXABAY_PER_PAGE = 10
# Response fields carrying a directly downloadable picture, best first:
# `imageURL` (full resolution) and `fullHDURL` (1920px) are only returned for
# activated accounts; `largeImageURL` (1280px) is returned for every key.
PIXABAY_IMAGE_FIELDS = ("imageURL", "fullHDURL", "largeImageURL")
# Filter values accepted by the API.
PIXABAY_ORIENTATIONS = ("all", "horizontal", "vertical")
PIXABAY_CATEGORIES = (
    "backgrounds", "fashion", "nature", "science", "education",
    "feelings", "health", "people", "religion", "places",
    "animals", "industry", "computer", "food", "sports",
    "transportation", "travel", "buildings", "business", "music",
)
PIXABAY_ORDERS = ("popular", "latest")
PIXABAY_MAX_MIN_WIDTH = 100_000

# Wallhaven search-listing API (keyless; https://wallhaven.cc/help/api).
WALLHAVEN_SEARCH_BASE = "https://wallhaven.cc/api/v1/search"
WALLHAVEN_MAX_IMAGES = 10
WALLHAVEN_MAX_QUERY_LENGTH = 200
# Sorting values accepted by the API ("date_added" is the API default).
WALLHAVEN_SORTINGS = ("date_added", "relevance", "random", "views", "favorites", "toplist")
# The complete fixed color palette the API's `colors` filter accepts.
WALLHAVEN_COLORS = frozenset(
    {
        "660000", "990000", "cc0000", "cc3333", "ea4c88",
        "993399", "663399", "333399", "0066cc", "0099cc",
        "66cccc", "77cc33", "669900", "336600", "666600",
        "999900", "cccc33", "ffff00", "ffcc33", "ff9900",
        "ff6600", "cc6633", "996633", "663300", "000000",
        "999999", "cccccc", "ffffff", "424153",
    }
)

# Unsplash image search API (free key required;
# https://unsplash.com/documentation#search-photos).
# The API key is never stored in the source URL: it lives on the profile and
# is sent as an ``Authorization: Client-ID <key>`` header on the listing
# request at refresh time.
UNSPLASH_SEARCH_BASE = "https://api.unsplash.com/search/photos"
UNSPLASH_MAX_IMAGES = 10
UNSPLASH_MAX_QUERY_LENGTH = 100
UNSPLASH_PER_PAGE = 10
# Response fields carrying a directly downloadable picture, best first:
# `raw` (full size, always returned), then `full` (maximum available size)
# and `regular` (1080px wide). The smaller fields are never used: wallpaper
# pictures are scaled to the display anyway.
UNSPLASH_IMAGE_FIELDS = ("raw", "full", "regular")
# Filter values accepted by the API.
UNSPLASH_ORIENTATIONS = ("landscape", "portrait")
UNSPLASH_ORDERS = ("relevant", "latest")
UNSPLASH_MAX_MIN_WIDTH = 100_000
# The only query parameters a stored Unsplash search URL may carry — the
# parameters MBS itself builds. A hand-edited entry with anything else (in
# particular any key-like parameter) is dropped, never fetched. `min_width`
# is a client-side result filter (the search API has no width parameter);
# it is stripped before the listing request and applied to the results.
_UNSPLASH_QUERY_PARAMS = frozenset({"query", "orientation", "order_by", "min_width", "per_page"})

# Flickr Photos search API (free key required;
# https://www.flickr.com/services/api/flickr.photos.search.html).
# The API key is never stored in the source URL: it lives on the profile and
# is appended to the listing request at refresh time.
FLICKR_SEARCH_BASE = "https://api.flickr.com/services/rest/"
FLICKR_SEARCH_METHOD = "flickr.photos.search"
FLICKR_MAX_IMAGES = 10
FLICKR_MAX_QUERY_LENGTH = 100
FLICKR_PER_PAGE = 10
# Response fields carrying a directly downloadable picture, best first:
# `url_o` (original size), then `url_z` (1600px), `url_l` (1024px) and
# `url_c` (800px). The smaller fields are never used: wallpaper pictures
# are scaled to the display anyway.
FLICKR_IMAGE_FIELDS = ("url_o", "url_z", "url_l", "url_c")
# Sorting values accepted by the API ("date-posted-desc" is the API default).
FLICKR_SORTS = ("relevance", "date-posted-desc", "interestingness-desc")
# The only query parameters a stored Flickr search URL may carry — the
# parameters MBS itself builds. A hand-edited entry with anything else (in
# particular the api_key parameter) is dropped, never fetched.
_FLICKR_QUERY_PARAMS = frozenset({"method", "text", "sort", "per_page"})
_FLICKR_JSONP_PREFIX = "jsonFlickrApi("

# Mirrors images.SUPPORTED_EXTENSIONS (importing images here would cycle
# through config).
_SUPPORTED_IMAGE_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
)
_FORMAT_EXTENSIONS = {
    "jpeg": ".jpg",
    "png": ".png",
    "webp": ".webp",
    "bmp": ".bmp",
    "gif": ".gif",
    "tiff": ".tiff",
}
_HOSTNAME_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")
_CACHE_FILE_RE = re.compile(
    r"^[0-9a-f]{20}\.(?:jpg|jpeg|png|webp|bmp|gif|tif|tiff)$", re.IGNORECASE
)
_STEM_RE = re.compile(r"^[0-9a-f]{20}$")
_FEED_SIDECAR_RE = re.compile(r"^[0-9a-f]{20}\.images\.json$")
_IMG_TAG_RE = re.compile(r"<img[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
# Wallhaven `atleast` filter: minimum WIDTHxHEIGHT, 100-999999 per side.
_WALLHAVEN_ATLEAST_RE = re.compile(r"^[1-9][0-9]{2,5}x[1-9][0-9]{2,5}$")
_WALLHAVEN_COLOR_RE = re.compile(r"^[0-9a-f]{6}$")


class WebSourceError(RuntimeError):
    """A web source could not be resolved."""


class WebSourceCancelled(WebSourceError):
    """The user cancelled a web source refresh."""


class WebSourceFetchError(WebSourceError):
    """A single URL could not be downloaded or is not a usable image."""


@dataclass(frozen=True, slots=True)
class WebSourceStatus:
    """Outcome of resolving one configured web source to a cached file."""

    url: str
    status: str  # "cached" | "refreshed" | "stale-kept" | "failed" | "skipped" | "empty"
    path: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"url": self.url, "status": self.status, "path": self.path, "detail": self.detail}


def validate_web_url(raw: Any) -> str | None:
    """Normalize and validate a web source URL (direct image URL or RSS/Atom feed).

    Returns the stripped URL when it is a plausible http(s) web source URL,
    or None when it is unusable. Strict on purpose: sources must be http(s)
    URLs, and garbage in the config must never reach the downloader.
    """
    if not isinstance(raw, str):
        return None
    url = raw.strip()
    if not url or len(url) > MAX_WEB_SOURCE_URL_LENGTH:
        return None
    if any(ch.isspace() or ord(ch) < 0x20 for ch in url):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    netloc = parts.netloc
    if not netloc or len(netloc) > 255 or "@" in netloc or " " in netloc:
        return None
    if netloc.startswith("["):
        return None  # IPv6 literal URLs are not supported
    hostname, sep, port = netloc.rpartition(":")
    if sep:
        if not port.isdigit() or not (1 <= int(port) <= 65535):
            return None
    else:
        hostname = netloc
    if not hostname or len(hostname) > 253 or not _HOSTNAME_RE.fullmatch(hostname):
        return None
    return url


def normalize_web_proxy(raw: Any) -> str | None:
    """Normalize and validate the optional web proxy setting.

    Accepts ``host:port`` or ``http(s)://host:port`` and returns the
    canonical ``http(s)://host:port`` form (a bare ``host:port`` defaults
    to the ``http`` scheme). The empty string is valid and means "direct
    connection". Surrounding whitespace, including a pasted line ending, is
    ignored. Returns None for anything unusable: missing or invalid port,
    unknown scheme, credentials, a path, IPv6 literals, or whitespace or
    control characters inside the address.
    """
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value:
        return ""
    if len(value) > 255 or any(ch.isspace() or ord(ch) < 0x20 for ch in value):
        return None
    url = value
    scheme = "http"
    if "://" in value:
        scheme, _, url = value.partition("://")
        scheme = scheme.lower()
        if scheme not in ("http", "https"):
            return None
    hostname, sep, port = url.rpartition(":")
    if not sep or not port.isdigit() or not (1 <= int(port) <= 65535):
        return None
    if not hostname or len(hostname) > 253 or not _HOSTNAME_RE.fullmatch(hostname):
        return None
    return f"{scheme}://{hostname.lower()}:{port}"


def validate_wallhaven_url(raw: Any) -> str | None:
    """Normalize/validate a stored Wallhaven search-listing URL.

    Only the keyless public search endpoint is a valid Wallhaven source:
    ``https://wallhaven.cc/api/v1/search`` with any query parameters.
    Returns the stripped URL when valid, else None (a hand-edited entry
    pointing anywhere else is dropped, never fetched).
    """
    url = validate_web_url(raw)
    if url is None:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return None  # the fixed public endpoint is https-only
    if parts.netloc.lower() != "wallhaven.cc" or parts.path != "/api/v1/search":
        return None
    return url


def wallhaven_search_field_errors(
    q: str = "", atleast: str = "", colors: str = "", sorting: str = ""
) -> list[str]:
    """Human-readable problems with Wallhaven search dialog fields.

    Empty list means the fields build a valid search URL. All fields are
    optional; the search terms, minimum resolution, color list, and sorting
    choice are each checked independently so every problem is reported at
    once.
    """
    errors: list[str] = []
    if not isinstance(q, str) or not isinstance(atleast, str) or not isinstance(colors, str) or not isinstance(sorting, str):
        return ["search fields must be text"]
    query = q.strip()
    if len(query) > WALLHAVEN_MAX_QUERY_LENGTH:
        errors.append(f"Search text is at most {WALLHAVEN_MAX_QUERY_LENGTH} characters.")
    minimum = atleast.strip()
    if minimum and not _WALLHAVEN_ATLEAST_RE.fullmatch(minimum):
        errors.append(
            "Minimum resolution must be WIDTHxHEIGHT between 100 and 999999 per side "
            "(for example 1920x1080)."
        )
    if colors.strip():
        parsed = _parse_wallhaven_colors(colors)
        if parsed is None:
            errors.append(
                "Colors must be a comma-separated list from the Wallhaven palette "
                "(6-digit hex like 0066cc, ea4c88, ffffff)."
            )
    if sorting and sorting not in WALLHAVEN_SORTINGS:
        errors.append("Unknown sorting choice.")
    return errors


def _parse_wallhaven_colors(raw: str) -> list[str] | None:
    """Split/normalize a comma-separated Wallhaven color list, or None."""
    picked: list[str] = []
    for chunk in raw.split(","):
        value = chunk.strip().lstrip("#").lower()
        if not value or not _WALLHAVEN_COLOR_RE.fullmatch(value) or value not in WALLHAVEN_COLORS:
            return None
        if value not in picked:
            picked.append(value)
    return picked or None


def build_wallhaven_search_url(
    q: str = "", atleast: str = "", colors: str = "", sorting: str = ""
) -> str | None:
    """Build the canonical Wallhaven search-listing URL for the given fields.

    Empty fields are omitted from the query string, so a fully empty search
    is the bare listing URL (the API then returns its default: the newest
    SFW wallpapers, sorted by date added). Returns None when any field is
    invalid (see ``wallhaven_search_field_errors``).
    """
    if wallhaven_search_field_errors(q, atleast, colors, sorting):
        return None
    params: dict[str, str] = {}
    query = q.strip()
    if query:
        params["q"] = query
    minimum = atleast.strip()
    if minimum:
        params["atleast"] = minimum
    if colors.strip():
        parsed = _parse_wallhaven_colors(colors)
        if parsed is not None:  # guaranteed by the field-error check above
            params["colors"] = ",".join(parsed)
    if sorting:
        params["sorting"] = sorting
    url = WALLHAVEN_SEARCH_BASE
    if params:
        url += "?" + urllib.parse.urlencode(params)
    return validate_wallhaven_url(url)


def extract_wallhaven_image_urls(data: bytes, limit: int = WALLHAVEN_MAX_IMAGES) -> list[str]:
    """Parse a Wallhaven search-listing response and return image URLs.

    Takes the ``path`` field of each wallpaper in ``data`` in listing order,
    de-duplicated and bounded by ``limit`` (default: the first
    ``WALLHAVEN_MAX_IMAGES``). Malformed JSON, a non-listing document,
    entries without a usable http(s) ``path``, and empty listings all yield
    an empty list — extraction is fail-open and never raises.
    """
    try:
        document = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return []
    if not isinstance(document, dict):
        return []
    items = document.get("data")
    if not isinstance(items, list):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for item in items:
        if len(urls) >= limit:
            break
        if not isinstance(item, dict):
            continue
        candidate = item.get("path")
        if not isinstance(candidate, str):
            continue
        url = validate_web_url(candidate)
        if url is not None and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def validate_pixabay_url(raw: Any) -> str | None:
    """Normalize/validate a stored Pixabay search-listing URL.

    Only the fixed public search endpoint is a valid Pixabay source:
    ``https://pixabay.com/api/`` (with or without the trailing slash) with any
    query parameters. Stored URLs must not carry the API key as a ``key``
    parameter — the key lives on the profile and is appended at fetch time —
    so a hand-edited entry containing one is dropped, never fetched. Returns
    the canonical URL (trailing slash preserved, original parameter order)
    when valid, else None.
    """
    url = validate_web_url(raw)
    if url is None:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return None  # the fixed public endpoint is https-only
    if parts.netloc.lower() != "pixabay.com" or parts.path not in ("/api", "/api/"):
        return None
    params = urllib.parse.parse_qsl(parts.query)
    if any(key == "key" for key, _ in params):
        return None
    if params:
        return f"{PIXABAY_SEARCH_BASE}?{urllib.parse.urlencode(params)}"
    return PIXABAY_SEARCH_BASE


def pixabay_search_field_errors(
    q: str = "",
    orientation: str = "",
    category: str = "",
    min_width: str = "",
    order: str = "",
) -> list[str]:
    """Human-readable problems with Pixabay search dialog fields.

    Empty list means the fields build a valid search URL. All fields are
    optional and each is checked independently so every problem is reported
    at once.
    """
    if not all(
        isinstance(value, str)
        for value in (q, orientation, category, min_width, order)
    ):
        return ["search fields must be text"]
    errors: list[str] = []
    query = q.strip()
    if len(query) > PIXABAY_MAX_QUERY_LENGTH:
        errors.append(f"Search text is at most {PIXABAY_MAX_QUERY_LENGTH} characters.")
    if orientation and orientation not in PIXABAY_ORIENTATIONS:
        errors.append("Unknown orientation choice.")
    if category and category not in PIXABAY_CATEGORIES:
        errors.append("Unknown category choice.")
    width = min_width.strip()
    if width:
        try:
            value = int(width)
        except ValueError:
            value = -1
        if value < 0 or value > PIXABAY_MAX_MIN_WIDTH:
            errors.append(
                f"Minimum width must be a whole number of pixels between 0 and "
                f"{PIXABAY_MAX_MIN_WIDTH} (for example 1920)."
            )
    if order and order not in PIXABAY_ORDERS:
        errors.append("Unknown order choice.")
    return errors


def build_pixabay_search_url(
    q: str = "",
    orientation: str = "",
    category: str = "",
    min_width: str = "",
    order: str = "",
) -> str | None:
    """Build the canonical Pixabay search-listing URL for the given fields.

    Empty fields are omitted from the query string; ``safesearch=true`` and
    the listing page size are always sent. Returns None when any field is
    invalid (see ``pixabay_search_field_errors``).
    """
    if pixabay_search_field_errors(q, orientation, category, min_width, order):
        return None
    params: dict[str, str] = {}
    query = q.strip()
    if query:
        params["q"] = query
    if orientation:
        params["orientation"] = orientation
    if category:
        params["category"] = category
    width = min_width.strip()
    if width:
        params["min_width"] = str(int(width))
    if order:
        params["order"] = order
    params["safesearch"] = "true"
    params["per_page"] = str(PIXABAY_PER_PAGE)
    url = PIXABAY_SEARCH_BASE + "?" + urllib.parse.urlencode(params)
    return validate_pixabay_url(url)


def extract_pixabay_image_urls(data: bytes, limit: int = PIXABAY_MAX_IMAGES) -> list[str]:
    """Parse a Pixabay search-listing response and return image URLs.

    For each hit in listing order, takes the best directly downloadable
    picture URL the hit offers (full resolution for activated accounts,
    1280px otherwise), de-duplicated and bounded by ``limit``. The page URL
    and preview-size URLs are never used. Malformed JSON, a non-listing
    document, and hits without a usable http(s) image URL are all skipped —
    extraction is fail-open and never raises.
    """
    try:
        document = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return []
    if not isinstance(document, dict):
        return []
    hits = document.get("hits")
    if not isinstance(hits, list):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for hit in hits:
        if len(urls) >= limit:
            break
        if not isinstance(hit, dict):
            continue
        for field in PIXABAY_IMAGE_FIELDS:
            candidate = hit.get(field)
            if not isinstance(candidate, str):
                continue
            url = validate_web_url(candidate)
            if url is not None and url not in seen:
                seen.add(url)
                urls.append(url)
                break
    return urls


def validate_unsplash_url(raw: Any) -> str | None:
    """Normalize/validate a stored Unsplash search-listing URL.

    Only the fixed public search endpoint is a valid Unsplash source:
    ``https://api.unsplash.com/search/photos`` carrying only the parameters
    MBS builds (query, orientation, order_by, min_width, per_page). The API key
    is never a query parameter — it travels in an authorization header — so
    a hand-edited entry carrying anything else is dropped, never fetched.
    Returns the canonical URL (original parameter order) when valid, else
    None.
    """
    url = validate_web_url(raw)
    if url is None:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return None  # the fixed public endpoint is https-only
    if parts.netloc.lower() != "api.unsplash.com" or parts.path != "/search/photos":
        return None
    params = urllib.parse.parse_qsl(parts.query)
    if any(key not in _UNSPLASH_QUERY_PARAMS for key, _ in params):
        return None
    if params:
        return f"{UNSPLASH_SEARCH_BASE}?{urllib.parse.urlencode(params)}"
    return UNSPLASH_SEARCH_BASE


def unsplash_search_field_errors(
    q: str = "",
    orientation: str = "",
    min_width: str = "",
    order: str = "",
) -> list[str]:
    """Human-readable problems with Unsplash search dialog fields.

    Empty list means the fields build a valid search URL. All fields are
    optional and each is checked independently so every problem is reported
    at once.
    """
    if not all(isinstance(value, str) for value in (q, orientation, min_width, order)):
        return ["search fields must be text"]
    errors: list[str] = []
    query = q.strip()
    if len(query) > UNSPLASH_MAX_QUERY_LENGTH:
        errors.append(f"Search text is at most {UNSPLASH_MAX_QUERY_LENGTH} characters.")
    if orientation and orientation not in UNSPLASH_ORIENTATIONS:
        errors.append("Unknown orientation choice.")
    width = min_width.strip()
    if width:
        try:
            value = int(width)
        except ValueError:
            value = -1
        if value < 0 or value > UNSPLASH_MAX_MIN_WIDTH:
            errors.append(
                f"Minimum width must be a whole number of pixels between 0 and "
                f"{UNSPLASH_MAX_MIN_WIDTH} (for example 1920)."
            )
    if order and order not in UNSPLASH_ORDERS:
        errors.append("Unknown order choice.")
    return errors


def build_unsplash_search_url(
    q: str = "",
    orientation: str = "",
    min_width: str = "",
    order: str = "",
) -> str | None:
    """Build the canonical Unsplash search-listing URL for the given fields.

    Empty fields are omitted from the query string; the listing page size is
    always sent. An all-empty search is the bare listing URL (the API then
    returns its default: the most relevant pictures). Returns None when any
    field is invalid (see ``unsplash_search_field_errors``). The URL never
    carries the API key. The ``order`` field is stored as the API's
    ``order_by`` parameter, and ``min_width`` is kept in the stored URL as
    part of the search definition — it is a client-side filter, stripped
    before the listing request and applied to the results (the search API
    accepts no width parameter).
    """
    if unsplash_search_field_errors(q, orientation, min_width, order):
        return None
    params: dict[str, str] = {}
    query = q.strip()
    if query:
        params["query"] = query
    if orientation:
        params["orientation"] = orientation
    width = min_width.strip()
    if width:
        params["min_width"] = str(int(width))
    if order:
        params["order_by"] = order
    params["per_page"] = str(UNSPLASH_PER_PAGE)
    url = UNSPLASH_SEARCH_BASE + "?" + urllib.parse.urlencode(params)
    return validate_unsplash_url(url)


def extract_unsplash_image_urls(
    data: bytes, limit: int = UNSPLASH_MAX_IMAGES, min_width: int = 0
) -> list[str]:
    """Parse an Unsplash search-listing response and return image URLs.

    For each result in listing order, takes the largest usable picture URL
    the result offers (``raw`` full size, then ``full``, then ``regular``),
    de-duplicated and bounded by ``limit``. With ``min_width`` set, results
    that report a width (``width`` field) below it are skipped; a result
    without a usable width is kept (fail-open). Malformed JSON, a non-listing
    document, and results without a usable http(s) image URL are all skipped
    — extraction is fail-open and never raises.
    """
    try:
        document = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return []
    if not isinstance(document, dict):
        return []
    results = document.get("results")
    if not isinstance(results, list):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for result in results:
        if len(urls) >= limit:
            break
        if not isinstance(result, dict):
            continue
        if min_width:
            reported_width = result.get("width")
            if isinstance(reported_width, int) and not isinstance(
                reported_width, bool
            ):
                if reported_width < min_width:
                    continue
        sizes = result.get("urls")
        if not isinstance(sizes, dict):
            continue
        for field in UNSPLASH_IMAGE_FIELDS:
            candidate = sizes.get(field)
            if not isinstance(candidate, str):
                continue
            url = validate_web_url(candidate)
            if url is not None and url not in seen:
                seen.add(url)
                urls.append(url)
                break
    return urls


def _unsplash_listing_fetcher(api_key: str, proxy: str = "") -> Callable[[str], bytes]:
    """A listing fetcher that sends the profile's key as a Client-ID header.

    Unsplash receives the API key as an ``Authorization: Client-ID <key>``
    request header rather than a query parameter, so the key never appears
    in any URL (and therefore never in a stored entry, a log line, or a
    status detail).
    """
    def fetcher(url: str) -> bytes:
        return _fetch_url(
            url,
            FEED_MAX_DOWNLOAD_BYTES,
            proxy=proxy,
            extra_headers={"Authorization": f"Client-ID {api_key}"},
        )

    return fetcher


def validate_flickr_url(raw: Any) -> str | None:
    """Normalize/validate a stored Flickr search-listing URL.

    Only the fixed public REST endpoint is a valid Flickr source:
    ``https://api.flickr.com/services/rest/`` (with or without the trailing
    slash) carrying the search method and only the parameters MBS builds
    (text, sort, per_page). The API key is never a query parameter — it is
    appended to the listing request at refresh time — so a hand-edited entry
    carrying an ``api_key`` (or any other) parameter is dropped, never
    fetched. Returns the canonical URL (original parameter order) when valid,
    else None.
    """
    url = validate_web_url(raw)
    if url is None:
        return None
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        return None  # the fixed public endpoint is https-only
    if parts.netloc.lower() != "api.flickr.com" or parts.path not in (
        "/services/rest",
        "/services/rest/",
    ):
        return None
    params = urllib.parse.parse_qsl(parts.query)
    if any(key not in _FLICKR_QUERY_PARAMS for key, _ in params):
        return None
    for key, value in params:
        if key == "method" and value != FLICKR_SEARCH_METHOD:
            return None
    if params:
        return f"{FLICKR_SEARCH_BASE}?{urllib.parse.urlencode(params)}"
    return FLICKR_SEARCH_BASE


def flickr_search_field_errors(q: str = "", sort: str = "") -> list[str]:
    """Human-readable problems with Flickr search dialog fields.

    Empty list means the fields build a valid search URL. Both fields are
    optional and each is checked independently so every problem is reported
    at once.
    """
    if not all(isinstance(value, str) for value in (q, sort)):
        return ["search fields must be text"]
    errors: list[str] = []
    query = q.strip()
    if len(query) > FLICKR_MAX_QUERY_LENGTH:
        errors.append(f"Search text is at most {FLICKR_MAX_QUERY_LENGTH} characters.")
    if sort and sort not in FLICKR_SORTS:
        errors.append("Unknown sort choice.")
    return errors


def build_flickr_search_url(q: str = "", sort: str = "") -> str | None:
    """Build the canonical Flickr search-listing URL for the given fields.

    Empty fields are omitted from the query string; the search method and
    the listing page size are always sent. An all-empty search is the bare
    search (the API then returns its default: the most recently posted
    pictures). Returns None when any field is invalid (see
    ``flickr_search_field_errors``). The URL never carries the API key.
    """
    if flickr_search_field_errors(q, sort):
        return None
    params: dict[str, str] = {"method": FLICKR_SEARCH_METHOD}
    query = q.strip()
    if query:
        params["text"] = query
    if sort:
        params["sort"] = sort
    params["per_page"] = str(FLICKR_PER_PAGE)
    url = FLICKR_SEARCH_BASE + "?" + urllib.parse.urlencode(params)
    return validate_flickr_url(url)


def _flickr_document(data: bytes) -> Any:
    """Parse a Flickr listing response, unwrapping the JSONP envelope.

    Flickr answers ``format=json`` with ``jsonFlickrApi({...})`` (a plain
    JSON document when the envelope is absent); both shapes are accepted.
    Raises ValueError when the payload is not a JSON document.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("listing is not UTF-8 text") from exc
    text = text.strip()
    if text.startswith(_FLICKR_JSONP_PREFIX) and text.endswith(")"):
        text = text[len(_FLICKR_JSONP_PREFIX) : -1]
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ValueError("listing is not a JSON document") from exc


def flickr_listing_error(data: bytes) -> str | None:
    """A friendly message when a Flickr listing is a failure, else None.

    Flickr answers most failures with HTTP 200 and a ``stat: "fail"``
    document (invalid API key, rate limit, ...). The known error codes are
    mapped to actionable text that points at the key field or the next
    refresh; unknown codes carry the API's own short message. The result
    never contains the request URL or the API key.
    """
    try:
        document = _flickr_document(data)
    except ValueError as exc:
        return f"Flickr returned a listing that is not readable ({exc})"
    if not isinstance(document, dict):
        return "Flickr returned a listing that is not an object"
    if document.get("stat") != "fail":
        return None
    code = document.get("code")
    message = document.get("message")
    message = str(message) if isinstance(message, str) else ""
    # The API emits integer codes; accept numeric strings too so a
    # hand-built or proxied fail document still maps to friendly text.
    if code is not None:
        try:
            code = int(code)
        except (TypeError, ValueError):
            pass
    if code == 100:
        return (
            "Flickr rejected the API key; check the Flickr API key "
            "on the Sources page"
        )
    if code == 101:
        return (
            "Flickr rate limit reached; the search is retried on "
            "the next refresh"
        )
    if code == 3:
        return (
            "Flickr's service is temporarily unavailable; the search is "
            "retried on the next refresh"
        )
    detail = f" code {code}" if isinstance(code, int) else ""
    if message:
        detail += f": {message[:120]}"
    return f"Flickr search failed{detail}"


def extract_flickr_image_urls(data: bytes, limit: int = FLICKR_MAX_IMAGES) -> list[str]:
    """Parse a Flickr search-listing response and return image URLs.

    For each photo in listing order, takes the best directly downloadable
    picture URL the photo offers (original size, then 1600px, 1024px, 800px),
    de-duplicated and bounded by ``limit``. A ``stat: "fail"`` document,
    malformed JSON, a non-listing document, and photos without a usable
    http(s) image URL are all skipped — extraction is fail-open and never
    raises.
    """
    try:
        document = _flickr_document(data)
    except ValueError:
        return []
    if not isinstance(document, dict) or document.get("stat") == "fail":
        return []
    photos = document.get("photos")
    if not isinstance(photos, dict):
        return []
    listing = photos.get("photo")
    if isinstance(listing, dict):
        listing = [listing]
    if not isinstance(listing, list):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for photo in listing:
        if len(urls) >= limit:
            break
        if not isinstance(photo, dict):
            continue
        # one candidate per photo: the best size it offers. The fields are
        # the same picture at different sizes — taking several would file
        # near-duplicate wallpapers into the profile
        for field in FLICKR_IMAGE_FIELDS:
            candidate = photo.get(field)
            if not isinstance(candidate, str):
                continue
            url = validate_web_url(candidate)
            if url is None:
                continue
            if url not in seen:
                seen.add(url)
                urls.append(url)
            break
    return urls


def _flickr_listing_url(search_url: str, api_key: str) -> str:
    """The stored search URL plus the profile's key and the JSON extras.

    The stored URL never carries the API key: ``api_key`` is appended to the
    listing request together with ``format=json`` and the ``extras`` the
    image-URL fields come from.
    """
    parts = urllib.parse.urlsplit(search_url)
    params = list(urllib.parse.parse_qsl(parts.query))
    params.append(("api_key", api_key))
    params.append(("format", "json"))
    params.append(("extras", ",".join(FLICKR_IMAGE_FIELDS)))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(params)))


def _refresh_flickr_entry(
    search_url: str,
    cache_dir: Path,
    *,
    dry_run: bool,
    force_refresh: bool,
    current: float,
    refresh_window: float,
    cancelled: Callable[[], bool] | None,
    fetcher: Callable[[str], bytes],
    feed_fetcher: Callable[[str], bytes] | None = None,
    api_key: str = "",
) -> WebSourceStatus:
    """Resolve one Flickr search entry to cached images. Never raises.

    The stored URL never carries the API key; the key from the profile is
    appended as an ``api_key`` query parameter on the listing request (the
    8 MiB listing budget). Without a key nothing is fetched: a previous
    cached copy is kept as ``stale-kept``, otherwise the entry is ``failed``
    with a pointer at the key field. The first ``FLICKR_MAX_IMAGES`` picture
    URLs are downloaded and pictures the listing no longer returns are
    pruned, through the same sidecar scheme as feeds. Because the key
    travels in the request URL, a fetch error's URL is rewritten to the
    stored keyless search URL before it is reported, and a ``stat: "fail"``
    document (HTTP 200) is mapped to a friendly message without the URL at
    all.
    """
    sidecar = _feed_sidecar_path(cache_dir, search_url)
    old_stems = _read_feed_sidecar(sidecar)
    cached_files = [path for path in (_find_existing(cache_dir, stem) for stem in old_stems) if path is not None]
    if dry_run:
        if cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
        return WebSourceStatus(search_url, "skipped", detail="no cached copy yet; dry runs never download")
    if old_stems and not force_refresh:
        sidecar_age = current - sidecar.stat().st_mtime if sidecar.is_file() else None
        if sidecar_age is not None and sidecar_age < refresh_window and cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
    if cancelled is not None and cancelled():
        raise WebSourceCancelled(f"cancelled before refreshing {search_url}")
    if not api_key.strip():
        detail = (
            "no Flickr API key set; enter your free key "
            "(flickr.com) on the Sources page and Save the profile"
        )
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "stale-kept", str(newest), detail=f"{detail}; cached copies kept"
            )
        return WebSourceStatus(search_url, "failed", detail=detail)
    if feed_fetcher is None:
        feed_fetcher = lambda url: _fetch_url(url, FEED_MAX_DOWNLOAD_BYTES)
    listing_url = _flickr_listing_url(search_url, api_key.strip())
    try:
        listing_bytes = feed_fetcher(listing_url)
    except Exception as exc:
        error = str(exc) or _describe_error(exc, search_url)
        if "HTTP Error 400" in error:
            error = (
                "Flickr rejected the request (HTTP 400); check the API key and "
                "search fields on the Sources page"
            )
        elif listing_url in error:
            # _fetch_url error text embeds the full request URL, which
            # carries the profile's API key. The status detail is shown
            # in CLI output and the Settings refresh dialog, so it must
            # carry only the stored keyless search URL.
            error = error.replace(listing_url, search_url)
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(search_url, "stale-kept", str(newest), detail=error)
        return WebSourceStatus(search_url, "failed", detail=error)
    api_error = flickr_listing_error(listing_bytes)
    if api_error is not None:
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(search_url, "stale-kept", str(newest), detail=api_error)
        return WebSourceStatus(search_url, "failed", detail=api_error)
    image_urls = extract_flickr_image_urls(listing_bytes)
    if not image_urls:
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "empty", str(newest), detail="search lists no image URLs; cached copies kept"
            )
        return WebSourceStatus(search_url, "empty", detail="search lists no image URLs")
    new_stems = [web_source_stem(url) for url in image_urls]
    downloaded = 0
    failures: list[str] = []
    for url, stem in zip(image_urls, new_stems):
        existing = _find_existing(cache_dir, stem)
        if existing is not None:
            continue
        if cancelled is not None and cancelled():
            raise WebSourceCancelled(f"cancelled before refreshing {url}")
        data, extension, error = _download(url, fetcher)
        if error is not None:
            failures.append(error)
            continue
        assert data is not None and extension is not None  # guaranteed by _download
        _atomic_write(cache_dir, f"{stem}{extension}", data)
        downloaded += 1
    for stem in old_stems - set(new_stems):
        _delete_stem_files(cache_dir, stem)
    _write_feed_sidecar(cache_dir, search_url, new_stems)
    kept = len(new_stems) - downloaded - len(failures)
    detail = f"{len(new_stems)} image(s) listed, {downloaded} downloaded, {kept} kept"
    if failures:
        detail += f", {len(failures)} failed: {failures[0]}"
    return WebSourceStatus(search_url, "refreshed", detail=detail)


# ---------------------------------------------------------------------------
# Immich search sources (self-hosted photo library, API v1.100+)
# ---------------------------------------------------------------------------

IMMICH_ENDPOINT = "api/search/metadata"
IMMICH_MAX_IMAGES = 10
IMMICH_LISTING_SIZE = 10
IMMICH_ORDERS = ("desc", "asc")
IMMICH_ORDER_LABELS = {"desc": "Newest first", "asc": "Oldest first"}
IMMICH_MAX_SERVER_LENGTH = 200
IMMICH_PREVIEW_SIZE = "preview"
_IMMICH_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")


def validate_immich_url(raw: Any) -> str | None:
    """Normalize/validate a stored Immich search URL.

    The stored URL is the server's search endpoint: the user's server
    address (``http://host:port``, optionally behind a reverse-proxy path
    prefix) plus the fixed ``/api/search/metadata`` path, and only the
    ``order=asc|desc`` and ``favorites=1`` query parameters MBS builds. The
    API key is never a query parameter — it is sent as an ``x-api-key``
    request header at refresh time — so a hand-edited entry carrying any
    other parameter is dropped, never fetched.
    """
    url = validate_web_url(raw)
    if url is None:
        return None
    parts = urllib.parse.urlsplit(url)
    if not parts.path.endswith("/" + IMMICH_ENDPOINT):
        return None
    params = urllib.parse.parse_qsl(parts.query)
    order = "desc"
    favorites = 0
    seen_keys: set[str] = set()
    for key, value in params:
        if key in seen_keys:
            return None  # MBS never builds a repeated key; treat it as a bad edit
        seen_keys.add(key)
        if key == "order":
            if value not in IMMICH_ORDERS:
                return None
            order = value
        elif key == "favorites":
            if value != "1" or favorites:
                return None
            favorites += 1
        else:
            return None
    base = url[: url.rindex("/" + IMMICH_ENDPOINT)]
    if order == "desc" and not favorites:
        return base + "/" + IMMICH_ENDPOINT
    suffix = ""
    if order != "desc":
        suffix = f"?order={order}"
    if favorites:
        suffix += ("&" if suffix else "?") + "favorites=1"
    return base + "/" + IMMICH_ENDPOINT + suffix


def immich_search_field_errors(server_url: str, order: str = "desc", favorites: bool = False) -> list[str]:
    """Human-readable problems with the Immich dialog fields.

    Empty list means the fields build a valid search URL. The server URL is
    required; the order and favorites flags are optional and each is checked
    independently so every problem is reported at once.
    """
    if not all(isinstance(value, str) for value in (server_url, order)) or not isinstance(favorites, bool):
        return ["search fields must be text"]
    errors: list[str] = []
    server = server_url.strip()
    if not server:
        errors.append("The Immich server URL is required (for example http://localhost:2283).")
    elif len(server) > IMMICH_MAX_SERVER_LENGTH:
        errors.append(f"The Immich server URL is at most {IMMICH_MAX_SERVER_LENGTH} characters.")
    else:
        # Reuse the shared URL rules (scheme, netloc, port, hostname) so the
        # dialog can never build a search the stored-URL validator would
        # drop; a reverse-proxy path prefix is allowed and kept.
        if validate_web_url(server) is None:
            errors.append(
                "The Immich server URL must be an http:// or https:// address "
                "(for example http://localhost:2283)."
            )
        elif urllib.parse.urlsplit(server).path.rstrip("/").endswith("/" + IMMICH_ENDPOINT):
            errors.append(
                "Do not include the /api/search/metadata endpoint; enter just "
                "the server address (a reverse-proxy path prefix is fine, "
                "for example http://localhost:2283/immich)."
            )
    if order and order not in IMMICH_ORDERS:
        errors.append("Unknown order choice.")
    return errors


def build_immich_search_url(server_url: str, order: str = "desc", favorites: bool = False) -> str | None:
    """Build the canonical Immich search URL for the given fields.

    The server URL always carries the fixed ``/api/search/metadata``
    endpoint. ``order=asc`` and ``favorites=1`` are omitted when they hold
    the defaults (newest first, all pictures), so a default search is the
    bare endpoint URL. The URL never carries the API key.
    """
    if immich_search_field_errors(server_url, order, favorites):
        return None
    server = str(server_url).strip().rstrip("/")
    suffix = ""
    if order not in ("", "desc"):
        suffix = f"?order={order}"
    if favorites:
        suffix += ("&" if suffix else "?") + "favorites=1"
    return validate_immich_url(server + "/" + IMMICH_ENDPOINT + suffix)


def _immich_listing_parts(search_url: str) -> tuple[str, str, bool]:
    """Split a stored search URL into (server base, order, favorites only).

    The server base keeps any reverse-proxy path prefix: the stored URL is
    the configured server address (prefix included) plus the fixed
    ``/api/search/metadata`` endpoint, so the rebuilt endpoint and preview
    URLs must hit that same configured address.
    """
    parts = urllib.parse.urlsplit(search_url)
    endpoint = "/" + IMMICH_ENDPOINT
    index = search_url.rfind(endpoint)
    base = search_url[:index] if index != -1 else parts._replace(path="", query="").geturl()
    order = "desc"
    favorites = False
    for key, value in urllib.parse.parse_qsl(parts.query):
        if key == "order" and value in IMMICH_ORDERS:
            order = value
        elif key == "favorites" and value == "1":
            favorites = True
    return base.rstrip("/"), order, favorites


def _immich_preview_url(base: str, asset_id: str) -> str:
    """The preview rendition of one asset (a processed JPEG, always present)."""
    return f"{base}/api/assets/{asset_id}/thumbnail?size={IMMICH_PREVIEW_SIZE}"


def _immich_listing_fetcher(api_key: str, proxy: str = "") -> Callable[[str], bytes]:
    """A listing fetcher that sends the search POST with the key as a header.

    Immich's search is a JSON POST (the shared ``_fetch_url`` is GET-only),
    and the API key travels as an ``x-api-key`` request header rather than a
    query parameter, so the key never appears in any URL (and therefore
    never in a stored entry, a log line, or a status detail).
    """
    def fetcher(search_url: str) -> bytes:
        base, order, favorites = _immich_listing_parts(search_url)
        endpoint = base + "/" + IMMICH_ENDPOINT
        # The documented SearchOrder object: direction (asc/desc) plus the
        # explicit sort field, so "newest/oldest first" is deterministic on
        # the server side.
        payload: dict[str, Any] = {
            "type": "IMAGE",
            "size": IMMICH_LISTING_SIZE,
            "page": 1,
            "orderBy": {"direction": order, "field": "fileCreatedAt"},
        }
        if favorites:
            payload["isFavorite"] = True
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={
                "User-Agent": USER_AGENT,
                "x-api-key": api_key,
                "Content-Type": "application/json",
            },
        )
        try:
            if proxy:
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler({"http": proxy, "https": proxy})
                )
                response = opener.open(request, timeout=WEB_SOURCE_TIMEOUT_SECONDS)
            else:
                response = urllib.request.urlopen(request, timeout=WEB_SOURCE_TIMEOUT_SECONDS)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise WebSourceFetchError(_describe_error(exc, endpoint)) from exc
        with response:
            data = response.read(FEED_MAX_DOWNLOAD_BYTES + 1)
        if len(data) > FEED_MAX_DOWNLOAD_BYTES:
            raise WebSourceFetchError(f"content exceeds {FEED_MAX_DOWNLOAD_BYTES // (1024 * 1024)} MiB ({endpoint})")
        return data

    return fetcher


def _immich_preview_fetcher(api_key: str, proxy: str = "") -> Callable[[str], bytes]:
    """A picture fetcher that sends the key header on every preview download."""
    def fetcher(url: str) -> bytes:
        return _fetch_url(
            url,
            WEB_SOURCE_MAX_DOWNLOAD_BYTES,
            proxy=proxy,
            extra_headers={"x-api-key": api_key},
        )

    return fetcher


def extract_immich_image_urls(data: bytes, search_url: str, limit: int = IMMICH_MAX_IMAGES) -> list[str]:
    """Parse an Immich search listing and return preview URLs.

    Accepts the current ``{"assets": {"items": [...]}}`` document as well as
    a top-level ``items`` list or a bare list (older v1.x servers vary).
    Each entry is used only when it carries a UUID ``id`` and, when a type
    is present, an IMAGE type — video and audio assets never become
    wallpapers. De-duplicated and bounded to the first ``limit`` entries in
    listing order. Extraction is fail-open and never raises.
    """
    try:
        document = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return []
    items: Any = None
    if isinstance(document, dict):
        assets = document.get("assets")
        if isinstance(assets, dict) and isinstance(assets.get("items"), list):
            items = assets["items"]
        elif isinstance(document.get("items"), list):
            items = document["items"]
    elif isinstance(document, list):
        items = document
    if not isinstance(items, list):
        return []
    base, _order, _favorites = _immich_listing_parts(search_url)
    urls: list[str] = []
    seen: set[str] = set()
    for item in items:
        if len(urls) >= limit:
            break
        if not isinstance(item, dict):
            continue
        asset_id = str(item.get("id") or "").strip()
        if not _IMMICH_UUID_RE.fullmatch(asset_id):
            continue
        asset_type = str(item.get("type") or "").strip().upper()
        if asset_type and asset_type != "IMAGE":
            continue
        if asset_id in seen:
            continue
        seen.add(asset_id)
        urls.append(_immich_preview_url(base, asset_id))
    return urls


def _refresh_immich_entry(
    search_url: str,
    cache_dir: Path,
    *,
    dry_run: bool,
    force_refresh: bool,
    current: float,
    refresh_window: float,
    cancelled: Callable[[], bool] | None,
    fetcher: Callable[[str], bytes],
    feed_fetcher: Callable[[str], bytes] | None = None,
    api_key: str = "",
) -> WebSourceStatus:
    """Resolve one Immich search entry to cached images. Never raises.

    The stored URL never carries the API key; the key from the profile is
    sent as an ``x-api-key`` header on the listing request (a JSON POST, the
    8 MiB listing budget) and on every picture download. Without a key
    nothing is fetched: a previous cached copy is kept as ``stale-kept``,
    otherwise the entry is ``failed`` with a pointer at the key field. The
    first ``IMMICH_MAX_IMAGES`` picture URLs are downloaded (the ``preview``
    rendition: a processed JPEG that is always present and decodable) and
    pictures the listing no longer returns are pruned, through the same
    sidecar scheme as feeds. Because the key travels in a header rather
    than a URL, no status detail can ever contain it.
    """
    sidecar = _feed_sidecar_path(cache_dir, search_url)
    old_stems = _read_feed_sidecar(sidecar)
    cached_files = [path for path in (_find_existing(cache_dir, stem) for stem in old_stems) if path is not None]
    if dry_run:
        if cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
        return WebSourceStatus(search_url, "skipped", detail="no cached copy yet; dry runs never download")
    if old_stems and not force_refresh:
        sidecar_age = current - sidecar.stat().st_mtime if sidecar.is_file() else None
        if sidecar_age is not None and sidecar_age < refresh_window and cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
    if cancelled is not None and cancelled():
        raise WebSourceCancelled(f"cancelled before refreshing {search_url}")
    if not api_key.strip():
        detail = (
            "no Immich API key set; store the profile's Immich API key "
            "(create one in your Immich server's user settings) on the "
            "Sources page and Save the profile"
        )
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "stale-kept", str(newest), detail=f"{detail}; cached copies kept"
            )
        return WebSourceStatus(search_url, "failed", detail=detail)
    if feed_fetcher is None:
        feed_fetcher = _immich_listing_fetcher(api_key.strip())
    try:
        listing_bytes = feed_fetcher(search_url)
    except Exception as exc:
        error = str(exc) or _describe_error(exc, search_url)
        if "HTTP Error 401" in error or "HTTP Error 403" in error:
            error = (
                "Immich rejected the API key (HTTP 401/403); check the Immich "
                "API key on the Sources page"
            )
        elif "HTTP Error 404" in error:
            error = (
                "no Immich server answered at that address (HTTP 404); "
                "check the Immich server URL on the Sources page"
            )
        elif "HTTP Error 400" in error:
            error = (
                "Immich rejected the search request (HTTP 400); check the "
                "Immich server URL on the Sources page"
            )
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(search_url, "stale-kept", str(newest), detail=error)
        return WebSourceStatus(search_url, "failed", detail=error)
    image_urls = extract_immich_image_urls(listing_bytes, search_url)
    if not image_urls:
        if listing_bytes.lstrip()[:1] == b"<":
            error = (
                "the Immich server answered with a web page instead of a "
                "search listing; check the Immich server URL on the Sources page"
            )
            if cached_files:
                newest = max(cached_files, key=lambda path: path.stat().st_mtime)
                return WebSourceStatus(search_url, "stale-kept", str(newest), detail=error)
            return WebSourceStatus(search_url, "failed", detail=error)
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "empty", str(newest), detail="search lists no image URLs; cached copies kept"
            )
        return WebSourceStatus(search_url, "empty", detail="search lists no image URLs")
    new_stems = [web_source_stem(url) for url in image_urls]
    downloaded = 0
    failures: list[str] = []
    for url, stem in zip(image_urls, new_stems):
        existing = _find_existing(cache_dir, stem)
        if existing is not None:
            continue
        if cancelled is not None and cancelled():
            raise WebSourceCancelled(f"cancelled before refreshing {url}")
        data, extension, error = _download(url, fetcher)
        if error is not None:
            failures.append(error)
            continue
        assert data is not None and extension is not None  # guaranteed by _download
        _atomic_write(cache_dir, f"{stem}{extension}", data)
        downloaded += 1
    for stem in old_stems - set(new_stems):
        _delete_stem_files(cache_dir, stem)
    _write_feed_sidecar(cache_dir, search_url, new_stems)
    kept = len(new_stems) - downloaded - len(failures)
    detail = f"{len(new_stems)} image(s) listed, {downloaded} downloaded, {kept} kept"
    if failures:
        detail += f", {len(failures)} failed: {failures[0]}"
    return WebSourceStatus(search_url, "refreshed", detail=detail)


def coerce_web_sources(value: Any) -> list[dict[str, str]]:
    """Normalize a config ``web_sources`` list: validate, de-dupe, bound count.

    Entries keep one of the seven provider types: ``url`` (direct image),
    ``feed`` (RSS/Atom), ``wallhaven`` (search-listing URL), ``pixabay``
    (search-listing URL), ``unsplash`` (search-listing URL), ``flickr``
    (search-listing URL), or ``immich`` (search-listing URL). A
    wallhaven/pixabay/unsplash/flickr/immich entry must
    point at its provider's search endpoint, otherwise it is dropped; any
    other unrecognized type is read as a direct image URL.
    """
    if not isinstance(value, list):
        return []
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value:
        if len(entries) >= MAX_WEB_SOURCES:
            break
        if not isinstance(item, dict):
            continue
        url = validate_web_url(item.get("url"))
        if url is None or url in seen:
            continue
        if item.get("type") == WEB_WALLHAVEN_TYPE:
            if validate_wallhaven_url(url) is None:
                continue
            kind = WEB_WALLHAVEN_TYPE
        elif item.get("type") == WEB_PIXABAY_TYPE:
            if validate_pixabay_url(url) is None:
                continue
            kind = WEB_PIXABAY_TYPE
        elif item.get("type") == WEB_UNSPLASH_TYPE:
            if validate_unsplash_url(url) is None:
                continue
            kind = WEB_UNSPLASH_TYPE
        elif item.get("type") == WEB_FLICKR_TYPE:
            if validate_flickr_url(url) is None:
                continue
            kind = WEB_FLICKR_TYPE
        elif item.get("type") == WEB_IMMICH_TYPE:
            if validate_immich_url(url) is None:
                continue
            kind = WEB_IMMICH_TYPE
        elif item.get("type") == WEB_FEED_TYPE:
            kind = WEB_FEED_TYPE
        else:
            kind = WEB_SOURCE_TYPE
        seen.add(url)
        entries.append({"type": kind, "url": url})
    return entries


def web_source_cache_dir(working_directory: Path | str) -> Path:
    return Path(working_directory) / WEB_SOURCE_DIRNAME


def web_source_stem(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]


def web_source_cached_count(cache_dir: Path, entry: dict[str, str]) -> int:
    """Count cache files currently held for one configured web source entry.

    A direct URL counts its own cached image; a feed or search (Wallhaven,
    Pixabay, Unsplash, Flickr, or Immich) counts the cached pictures its sidecar
    still lists.
    Fail-open: a missing or unreadable cache directory reports zero, and
    callers treat zero as "not cached yet".
    """
    try:
        url = entry["url"]
        if entry.get("type") in (WEB_FEED_TYPE, WEB_WALLHAVEN_TYPE, WEB_PIXABAY_TYPE, WEB_UNSPLASH_TYPE, WEB_FLICKR_TYPE, WEB_IMMICH_TYPE):
            stems = _read_feed_sidecar(_feed_sidecar_path(Path(cache_dir), url))
        else:
            stems = {web_source_stem(url)}
        return sum(1 for stem in stems if _find_existing(Path(cache_dir), stem) is not None)
    except Exception:
        return 0


@dataclass(frozen=True, slots=True)
class CachedPicture:
    """One image file in the shared web source cache, labeled with its source."""

    path: str
    name: str
    source_url: str | None
    source_type: str  # "url" | "feed" | "wallhaven" | "pixabay" | "unsplash" | "flickr" | "immich" | "orphan"
    mtime: float
    size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "source_url": self.source_url,
            "source_type": self.source_type,
            "cached_at": datetime.fromtimestamp(self.mtime, tz=timezone.utc).isoformat(),
            "size": self.size,
        }


def all_web_source_entries(config: "Config") -> list[dict[str, str]]:
    """Deduplicated web source entries across every profile, in profile order.

    The cache directory is shared by all profiles, so the browser labels each
    cached picture against the union of every profile's configured sources.
    """
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for profile in config.profiles.values():
        for entry in profile.web_sources:
            if entry["url"] not in seen:
                seen.add(entry["url"])
                entries.append(entry)
    return entries


def list_cached_pictures(
    cache_dir: Path | str,
    entries: list[dict[str, str]] | None = None,
    *,
    limit: int = 200,
) -> list[CachedPicture]:
    """List cached web source images, newest first, without touching the cache.

    ``entries`` is the configured web source list (``all_web_source_entries``
    across profiles, or a single profile's list) used to label each cached
    picture with the source URL it belongs to. A picture whose stem matches no
    configured source is reported as an ``orphan`` — its source was removed
    from the settings and its file has not been pruned yet. Direct URL entries
    take precedence over feed sidecars for the same stem. Missing, unreadable,
    or empty cache directories yield an empty list; a malformed sidecar simply
    leaves its pictures unlabeled. At most ``limit`` pictures are returned
    (clamped to 1–1000), sorted by newest modification time.
    """
    try:
        bounded = int(limit)
    except (TypeError, ValueError, OverflowError):
        bounded = 200
    bounded = max(1, min(bounded, 1000))
    cache = Path(cache_dir)
    try:
        candidates = [
            path
            for path in cache.iterdir()
            if path.is_file() and path.suffix.lower() in _SUPPORTED_IMAGE_EXTENSIONS
        ]
    except OSError:
        return []
    stems: dict[str, tuple[str, str]] = {}
    if entries:
        for entry in entries:
            url = entry.get("url")
            if not url:
                continue
            if entry.get("type") in (WEB_FEED_TYPE, WEB_WALLHAVEN_TYPE, WEB_PIXABAY_TYPE, WEB_UNSPLASH_TYPE, WEB_FLICKR_TYPE, WEB_IMMICH_TYPE):
                kind = entry["type"]
                try:
                    feed_stems = _read_feed_sidecar(_feed_sidecar_path(cache, url))
                except Exception:
                    feed_stems = set()
                for stem in feed_stems:
                    stems.setdefault(stem, (url, kind))
        for entry in entries:
            url = entry.get("url")
            if not url or entry.get("type") != WEB_SOURCE_TYPE:
                continue
            stems[web_source_stem(url)] = (url, WEB_SOURCE_TYPE)
    pictures: list[CachedPicture] = []
    for path in candidates:
        try:
            stat = path.stat()
        except OSError:
            continue
        stem = path.name[: len(path.name) - len(path.suffix)]
        source = stems.get(stem)
        if source is not None:
            source_url, source_type = source
        else:
            source_url, source_type = None, "orphan"
        pictures.append(
            CachedPicture(
                path=str(path),
                name=path.name,
                source_url=source_url,
                source_type=source_type,
                mtime=stat.st_mtime,
                size=stat.st_size,
            )
        )
    pictures.sort(key=lambda picture: (-picture.mtime, picture.name))
    return pictures[:bounded]


@dataclass(frozen=True, slots=True)
class CacheStats:
    """What the shared web source cache directory currently holds.

    Only the files MBS owns in the cache are counted: 20-hex cache images,
    feed sidecars, and interrupted-download temp files. Anything else that
    happens to live in the folder is not part of the cache and is never
    counted or cleared.
    """

    cache_dir: str
    picture_count: int = 0
    picture_bytes: int = 0
    sidecar_count: int = 0
    sidecar_bytes: int = 0
    temp_file_count: int = 0
    temp_file_bytes: int = 0

    @property
    def total_bytes(self) -> int:
        return self.picture_bytes + self.sidecar_bytes + self.temp_file_bytes

    def to_dict(self) -> dict[str, Any]:
        return {
            "cache_dir": self.cache_dir,
            "pictures": self.picture_count,
            "picture_bytes": self.picture_bytes,
            "feed_sidecars": self.sidecar_count,
            "sidecar_bytes": self.sidecar_bytes,
            "temp_files": self.temp_file_count,
            "temp_file_bytes": self.temp_file_bytes,
            "total_bytes": self.total_bytes,
        }


def _cache_owned_files(cache_dir: Path) -> list[tuple[Path, str, int]]:
    """List the MBS-owned files of the cache directory as ``(path, kind, size)``.

    ``kind`` is ``"picture"``, ``"sidecar"``, or ``"temp"``. A missing or
    unreadable directory yields an empty list; unreadable entries are
    skipped. Subdirectories and files that do not match the cache's own
    naming scheme are never reported.
    """
    try:
        entries = list(cache_dir.iterdir())
    except OSError:
        return []
    owned: list[tuple[Path, str, int]] = []
    for path in entries:
        try:
            if not path.is_file():
                continue
            size = path.stat().st_size
        except OSError:
            continue
        name = path.name
        if _CACHE_FILE_RE.match(name):
            owned.append((path, "picture", size))
        elif _FEED_SIDECAR_RE.match(name):
            owned.append((path, "sidecar", size))
        elif name.startswith(".") and name.endswith(".part"):
            owned.append((path, "temp", size))
    return owned


def web_source_cache_stats(cache_dir: Path | str) -> CacheStats:
    """Report what the shared web source cache currently holds.

    Fail-open: a missing or unreadable cache directory reports zero
    everywhere, the same way ``list_cached_pictures`` treats it as empty.
    """
    cache = Path(cache_dir)
    stats = CacheStats(cache_dir=str(cache))
    for _path, kind, size in _cache_owned_files(cache):
        if kind == "picture":
            stats = replace(stats, picture_count=stats.picture_count + 1, picture_bytes=stats.picture_bytes + size)
        elif kind == "sidecar":
            stats = replace(stats, sidecar_count=stats.sidecar_count + 1, sidecar_bytes=stats.sidecar_bytes + size)
        else:
            stats = replace(stats, temp_file_count=stats.temp_file_count + 1, temp_file_bytes=stats.temp_file_bytes + size)
    return stats


def clear_web_source_cache(cache_dir: Path | str) -> CacheStats:
    """Delete every MBS-owned file in the shared web source cache.

    Only the cache's own files are removed: 20-hex cache images, feed
    sidecars, and interrupted-download temp files. Unrelated files and
    subdirectories are never touched, and neither is the cache directory
    itself. A missing or empty cache is a no-op. Per-file deletion
    failures are skipped, never raised, so a clear problem can never
    break the rest of the session. Returns the stats of what was removed.
    """
    cache = Path(cache_dir)
    stats = CacheStats(cache_dir=str(cache))
    for path, kind, size in _cache_owned_files(cache):
        try:
            path.unlink()
        except OSError:
            continue
        if kind == "picture":
            stats = replace(stats, picture_count=stats.picture_count + 1, picture_bytes=stats.picture_bytes + size)
        elif kind == "sidecar":
            stats = replace(stats, sidecar_count=stats.sidecar_count + 1, sidecar_bytes=stats.sidecar_bytes + size)
        else:
            stats = replace(stats, temp_file_count=stats.temp_file_count + 1, temp_file_bytes=stats.temp_file_bytes + size)
    return stats


def _describe_error(exc: Exception, url: str) -> str:
    reason = str(exc) or exc.__class__.__name__
    return f"{reason} ({url})"


def _fetch_url(
    url: str,
    max_bytes: int = WEB_SOURCE_MAX_DOWNLOAD_BYTES,
    proxy: str = "",
    extra_headers: dict[str, str] | None = None,
) -> bytes:
    headers = {"User-Agent": USER_AGENT}
    if extra_headers:
        headers.update(extra_headers)
    request = urllib.request.Request(url, headers=headers)
    try:
        if proxy:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
            response = opener.open(request, timeout=WEB_SOURCE_TIMEOUT_SECONDS)
        else:
            response = urllib.request.urlopen(request, timeout=WEB_SOURCE_TIMEOUT_SECONDS)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise WebSourceFetchError(_describe_error(exc, url)) from exc
    chunks: list[bytes] = []
    total = 0
    with response:
        while True:
            chunk = response.read(DOWNLOAD_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise WebSourceFetchError(f"content exceeds {max_bytes // (1024 * 1024)} MiB ({url})")
            chunks.append(chunk)
    return b"".join(chunks)


def _decode_check(data: bytes) -> str | None:
    """Return a supported cache extension for decodable image bytes, else None."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            format_name = (image.format or "").lower()
    except Exception:
        return None
    extension = _FORMAT_EXTENSIONS.get(format_name)
    return extension if extension in _SUPPORTED_IMAGE_EXTENSIONS else None


def _find_existing(cache_dir: Path, stem: str) -> Path | None:
    try:
        candidates = [
            path
            for path in cache_dir.glob(f"{stem}.*")
            if path.is_file() and path.suffix.lower() in _SUPPORTED_IMAGE_EXTENSIONS
        ]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def _atomic_write(cache_dir: Path, name: str, data: bytes) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / name
    fd, tmp_name = tempfile.mkstemp(prefix=f".{name}.", suffix=".part", dir=cache_dir)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _prune_removed_source_files(cache_dir: Path, current_stems: set[str]) -> None:
    try:
        entries = list(cache_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            if entry.is_file() and _CACHE_FILE_RE.match(entry.name) and entry.name[:20] not in current_stems:
                entry.unlink()
        except OSError:
            continue


def _download(url: str, fetcher: Callable[[str], bytes]) -> tuple[bytes | None, str | None, str | None]:
    """Fetch one URL and decode-check the bytes. Returns (data, extension, error).

    A URL failure must never break rotation, so every failure path is a plain
    error string instead of an exception.
    """
    try:
        data = fetcher(url)
    except WebSourceFetchError as exc:
        return None, None, str(exc)
    except Exception as exc:
        return None, None, _describe_error(exc, url)
    extension = _decode_check(data)
    if extension is None:
        return None, None, f"download is not a decodable image of a supported type ({url})"
    return data, extension, None


def _local_tag(tag: object) -> str:
    """Element tag with any XML namespace stripped, or '' for non-elements."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _is_image_url(url: str) -> bool:
    path = urllib.parse.urlsplit(url).path
    return Path(path).suffix.lower() in _SUPPORTED_IMAGE_EXTENSIONS


def _first_img_in_text(text: str | None) -> str | None:
    if not text:
        return None
    match = _IMG_TAG_RE.search(text)
    return match.group(1) if match else None


def _item_image_url(item: ET.Element, feed_url: str) -> str | None:
    """Return the first plausible picture URL of one feed item, or None.

    Priority per item: image enclosure, then media:content, then
    media:thumbnail, then the first <img> in the item content/description
    (parsed CDATA elements or raw HTML text). Relative URLs resolve against
    the feed URL; the result must be a valid http(s) URL.
    """
    tiers: list[list[str]] = [[], [], [], []]
    for element in item.iter():
        tag = _local_tag(element.tag)
        if not tag or tag == "#comment":
            continue
        if tag == "enclosure":
            candidate = element.get("url")
            if candidate and ((element.get("type") or "").lower().startswith("image/") or _is_image_url(candidate)):
                tiers[0].append(candidate)
        elif tag in ("content", "encoded"):
            # media:content carries a url attribute; content:encoded (local tag
            # "encoded") and Atom content carry HTML (or CDATA-parsed elements)
            # whose <img> is the picture.
            candidate = element.get("url")
            if candidate and ((element.get("type") or "").lower().startswith("image/") or _is_image_url(candidate)):
                tiers[1].append(candidate)
            img = _first_img_in_text(element.text)
            if img:
                tiers[3].append(img)
        elif tag == "thumbnail":
            candidate = element.get("url")
            if candidate and _is_image_url(candidate):
                tiers[2].append(candidate)
        elif tag == "img":
            candidate = element.get("src")
            if candidate:
                tiers[3].append(candidate)
        elif tag == "description":
            img = _first_img_in_text(element.text)
            if img:
                tiers[3].append(img)
    for tier in tiers:
        if tier:
            resolved = urllib.parse.urljoin(feed_url, tier[0].strip())
            if validate_web_url(resolved) is not None:
                return resolved
    return None


def extract_feed_image_urls(
    data: bytes,
    feed_url: str,
    limit: int = RSS_MAX_IMAGES_PER_FEED,
) -> list[str]:
    """Parse RSS 2.0 / Atom XML and return picture URLs in feed order.

    One picture per ``<item>`` (RSS) or ``<entry>`` (Atom), newest first as
    feeds order their items, de-duplicated and bounded by ``limit``. Malformed
    XML and feeds without pictures yield an empty list — extraction is
    fail-open and never raises.
    """
    try:
        root = ET.fromstring(data)
    except (ET.ParseError, ValueError):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for element in root.iter():
        if _local_tag(element.tag) not in ("item", "entry"):
            continue
        if len(urls) >= limit:
            break
        url = _item_image_url(element, feed_url)
        if url is not None and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _feed_sidecar_path(cache_dir: Path, feed_url: str) -> Path:
    return cache_dir / f"{web_source_stem(feed_url)}{FEED_SIDECAR_SUFFIX}"


def _read_feed_sidecar(path: Path) -> set[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, list):
        return set()
    return {stem for stem in data if isinstance(stem, str) and _STEM_RE.match(stem)}


def _write_feed_sidecar(cache_dir: Path, feed_url: str, stems: list[str]) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = _feed_sidecar_path(cache_dir, feed_url)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".part", dir=cache_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(stems, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _delete_stem_files(cache_dir: Path, stem: str) -> None:
    try:
        candidates = [
            path
            for path in cache_dir.glob(f"{stem}.*")
            if path.is_file() and path.suffix.lower() in _SUPPORTED_IMAGE_EXTENSIONS
        ]
    except OSError:
        return
    for path in candidates:
        try:
            path.unlink()
        except OSError:
            continue


def _refresh_feed_entry(
    feed_url: str,
    cache_dir: Path,
    *,
    dry_run: bool,
    force_refresh: bool,
    current: float,
    refresh_window: float,
    cancelled: Callable[[], bool] | None,
    fetcher: Callable[[str], bytes],
    feed_fetcher: Callable[[str], bytes] | None = None,
) -> WebSourceStatus:
    """Resolve one RSS/Atom feed entry to cached images. Never raises."""
    sidecar = _feed_sidecar_path(cache_dir, feed_url)
    old_stems = _read_feed_sidecar(sidecar)
    cached_files = [path for path in (_find_existing(cache_dir, stem) for stem in old_stems) if path is not None]
    if dry_run:
        if cached_files:
            return WebSourceStatus(feed_url, "cached", detail=f"{len(cached_files)} image(s) cached")
        return WebSourceStatus(feed_url, "skipped", detail="no cached copy yet; dry runs never download")
    if old_stems and not force_refresh:
        sidecar_age = current - sidecar.stat().st_mtime if sidecar.is_file() else None
        if sidecar_age is not None and sidecar_age < refresh_window and cached_files:
            return WebSourceStatus(feed_url, "cached", detail=f"{len(cached_files)} image(s) cached")
    if cancelled is not None and cancelled():
        raise WebSourceCancelled(f"cancelled before refreshing {feed_url}")
    if feed_fetcher is None:
        feed_fetcher = lambda url: _fetch_url(url, FEED_MAX_DOWNLOAD_BYTES)
    try:
        feed_bytes = feed_fetcher(feed_url)
    except Exception as exc:
        error = str(exc) or _describe_error(exc, feed_url)
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(feed_url, "stale-kept", str(newest), detail=error)
        return WebSourceStatus(feed_url, "failed", detail=error)
    image_urls = extract_feed_image_urls(feed_bytes, feed_url)
    if not image_urls:
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                feed_url, "empty", str(newest), detail="feed lists no image URLs; cached copies kept"
            )
        return WebSourceStatus(feed_url, "empty", detail="feed lists no image URLs")
    new_stems = [web_source_stem(url) for url in image_urls]
    downloaded = 0
    failures: list[str] = []
    for url, stem in zip(image_urls, new_stems):
        existing = _find_existing(cache_dir, stem)
        if existing is not None:
            continue
        if cancelled is not None and cancelled():
            raise WebSourceCancelled(f"cancelled before refreshing {url}")
        data, extension, error = _download(url, fetcher)
        if error is not None:
            failures.append(error)
            continue
        assert data is not None and extension is not None  # guaranteed by _download
        _atomic_write(cache_dir, f"{stem}{extension}", data)
        downloaded += 1
    for stem in old_stems - set(new_stems):
        _delete_stem_files(cache_dir, stem)
    _write_feed_sidecar(cache_dir, feed_url, new_stems)
    kept = len(new_stems) - downloaded - len(failures)
    detail = f"{len(new_stems)} image(s) listed, {downloaded} downloaded, {kept} kept"
    if failures:
        detail += f", {len(failures)} failed: {failures[0]}"
    return WebSourceStatus(feed_url, "refreshed", detail=detail)


def _refresh_wallhaven_entry(
    search_url: str,
    cache_dir: Path,
    *,
    dry_run: bool,
    force_refresh: bool,
    current: float,
    refresh_window: float,
    cancelled: Callable[[], bool] | None,
    fetcher: Callable[[str], bytes],
    feed_fetcher: Callable[[str], bytes] | None = None,
) -> WebSourceStatus:
    """Resolve one Wallhaven search entry to cached images. Never raises.

    Fetches the keyless search-listing endpoint (the 8 MiB listing budget),
    extracts the first ``WALLHAVEN_MAX_IMAGES`` picture URLs, downloads the
    ones not yet cached, and prunes pictures the listing no longer returns
    through the same sidecar scheme as feeds.
    """
    sidecar = _feed_sidecar_path(cache_dir, search_url)
    old_stems = _read_feed_sidecar(sidecar)
    cached_files = [path for path in (_find_existing(cache_dir, stem) for stem in old_stems) if path is not None]
    if dry_run:
        if cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
        return WebSourceStatus(search_url, "skipped", detail="no cached copy yet; dry runs never download")
    if old_stems and not force_refresh:
        sidecar_age = current - sidecar.stat().st_mtime if sidecar.is_file() else None
        if sidecar_age is not None and sidecar_age < refresh_window and cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
    if cancelled is not None and cancelled():
        raise WebSourceCancelled(f"cancelled before refreshing {search_url}")
    if feed_fetcher is None:
        feed_fetcher = lambda url: _fetch_url(url, FEED_MAX_DOWNLOAD_BYTES)
    try:
        listing_bytes = feed_fetcher(search_url)
    except Exception as exc:
        error = str(exc) or _describe_error(exc, search_url)
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(search_url, "stale-kept", str(newest), detail=error)
        return WebSourceStatus(search_url, "failed", detail=error)
    image_urls = extract_wallhaven_image_urls(listing_bytes)
    if not image_urls:
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "empty", str(newest), detail="search lists no image URLs; cached copies kept"
            )
        return WebSourceStatus(search_url, "empty", detail="search lists no image URLs")
    new_stems = [web_source_stem(url) for url in image_urls]
    downloaded = 0
    failures: list[str] = []
    for url, stem in zip(image_urls, new_stems):
        existing = _find_existing(cache_dir, stem)
        if existing is not None:
            continue
        if cancelled is not None and cancelled():
            raise WebSourceCancelled(f"cancelled before refreshing {url}")
        data, extension, error = _download(url, fetcher)
        if error is not None:
            failures.append(error)
            continue
        assert data is not None and extension is not None  # guaranteed by _download
        _atomic_write(cache_dir, f"{stem}{extension}", data)
        downloaded += 1
    for stem in old_stems - set(new_stems):
        _delete_stem_files(cache_dir, stem)
    _write_feed_sidecar(cache_dir, search_url, new_stems)
    kept = len(new_stems) - downloaded - len(failures)
    detail = f"{len(new_stems)} image(s) listed, {downloaded} downloaded, {kept} kept"
    if failures:
        detail += f", {len(failures)} failed: {failures[0]}"
    return WebSourceStatus(search_url, "refreshed", detail=detail)


def _pixabay_listing_url(search_url: str, api_key: str) -> str:
    """The stored search URL plus the profile's API key as a query parameter."""
    parts = urllib.parse.urlsplit(search_url)
    params = list(urllib.parse.parse_qsl(parts.query))
    params.append(("key", api_key))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(params)))


def _refresh_pixabay_entry(
    search_url: str,
    cache_dir: Path,
    *,
    dry_run: bool,
    force_refresh: bool,
    current: float,
    refresh_window: float,
    cancelled: Callable[[], bool] | None,
    fetcher: Callable[[str], bytes],
    feed_fetcher: Callable[[str], bytes] | None = None,
    api_key: str = "",
) -> WebSourceStatus:
    """Resolve one Pixabay search entry to cached images. Never raises.

    The stored URL never carries the API key; the key from the profile is
    appended as a ``key`` query parameter on the listing request (the 8 MiB
    listing budget). Without a key nothing is fetched: a previous cached copy
    is kept as ``stale-kept``, otherwise the entry is ``failed`` with a
    pointer at the key field. The first ``PIXABAY_MAX_IMAGES`` picture URLs
    are downloaded and pictures the listing no longer returns are pruned,
    through the same sidecar scheme as feeds.
    """
    sidecar = _feed_sidecar_path(cache_dir, search_url)
    old_stems = _read_feed_sidecar(sidecar)
    cached_files = [path for path in (_find_existing(cache_dir, stem) for stem in old_stems) if path is not None]
    if dry_run:
        if cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
        return WebSourceStatus(search_url, "skipped", detail="no cached copy yet; dry runs never download")
    if old_stems and not force_refresh:
        sidecar_age = current - sidecar.stat().st_mtime if sidecar.is_file() else None
        if sidecar_age is not None and sidecar_age < refresh_window and cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
    if cancelled is not None and cancelled():
        raise WebSourceCancelled(f"cancelled before refreshing {search_url}")
    if not api_key.strip():
        detail = (
            "no Pixabay API key set; enter your free key "
            "(pixabay.com) on the Sources page and Save the profile"
        )
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "stale-kept", str(newest), detail=f"{detail}; cached copies kept"
            )
        return WebSourceStatus(search_url, "failed", detail=detail)
    if feed_fetcher is None:
        feed_fetcher = lambda url: _fetch_url(url, FEED_MAX_DOWNLOAD_BYTES)
    listing_url = _pixabay_listing_url(search_url, api_key.strip())
    try:
        listing_bytes = feed_fetcher(listing_url)
    except Exception as exc:
        error = str(exc) or _describe_error(exc, search_url)
        if "HTTP Error 400" in error:
            error = (
                "Pixabay rejected the request (HTTP 400); check the API key and "
                "search fields on the Sources page"
            )
        elif listing_url in error:
            # _fetch_url error text embeds the full request URL, which
            # carries the profile's API key. The status detail is shown
            # in CLI output and the Settings refresh dialog, so it must
            # carry only the stored keyless search URL.
            error = error.replace(listing_url, search_url)
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(search_url, "stale-kept", str(newest), detail=error)
        return WebSourceStatus(search_url, "failed", detail=error)
    image_urls = extract_pixabay_image_urls(listing_bytes)
    if not image_urls:
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "empty", str(newest), detail="search lists no image URLs; cached copies kept"
            )
        return WebSourceStatus(search_url, "empty", detail="search lists no image URLs")
    new_stems = [web_source_stem(url) for url in image_urls]
    downloaded = 0
    failures: list[str] = []
    for url, stem in zip(image_urls, new_stems):
        existing = _find_existing(cache_dir, stem)
        if existing is not None:
            continue
        if cancelled is not None and cancelled():
            raise WebSourceCancelled(f"cancelled before refreshing {url}")
        data, extension, error = _download(url, fetcher)
        if error is not None:
            failures.append(error)
            continue
        assert data is not None and extension is not None  # guaranteed by _download
        _atomic_write(cache_dir, f"{stem}{extension}", data)
        downloaded += 1
    for stem in old_stems - set(new_stems):
        _delete_stem_files(cache_dir, stem)
    _write_feed_sidecar(cache_dir, search_url, new_stems)
    kept = len(new_stems) - downloaded - len(failures)
    detail = f"{len(new_stems)} image(s) listed, {downloaded} downloaded, {kept} kept"
    if failures:
        detail += f", {len(failures)} failed: {failures[0]}"
    return WebSourceStatus(search_url, "refreshed", detail=detail)


def _unsplash_listing_request_url(search_url: str) -> str:
    """The URL actually fetched for one stored Unsplash search.

    The stored URL keeps the client-side ``min_width`` filter as part of the
    search's identity, but the search API accepts no width parameter — strip
    it before the request and keep every other parameter.
    """
    parts = urllib.parse.urlsplit(search_url)
    kept = [
        (key, value)
        for key, value in urllib.parse.parse_qsl(parts.query)
        if key != "min_width"
    ]
    query = urllib.parse.urlencode(kept)
    return f"{parts.scheme}://{parts.netloc}{parts.path}" + (f"?{query}" if query else "")


def _refresh_unsplash_entry(
    search_url: str,
    cache_dir: Path,
    *,
    dry_run: bool,
    force_refresh: bool,
    current: float,
    refresh_window: float,
    cancelled: Callable[[], bool] | None,
    fetcher: Callable[[str], bytes],
    feed_fetcher: Callable[[str], bytes] | None = None,
    api_key: str = "",
) -> WebSourceStatus:
    """Resolve one Unsplash search entry to cached images. Never raises.

    The stored URL never carries the API key; the key from the profile is
    sent as an ``Authorization: Client-ID *** header on the listing
    request (the 8 MiB listing budget). Without a key nothing is fetched:
    a previous cached copy is kept as ``stale-kept``, otherwise the entry is
    ``failed`` with a pointer at the key field. The stored URL's
    ``min_width`` parameter is a client-side filter — stripped before the
    listing request and applied to the results, since the search API accepts
    no width parameter. The first
    ``UNSPLASH_MAX_IMAGES`` picture URLs are downloaded and pictures the
    listing no longer returns are pruned, through the same sidecar scheme as
    feeds. Because the key travels in a header rather than the URL, no
    status detail can ever contain it.
    """
    listing_params = urllib.parse.parse_qsl(urllib.parse.urlsplit(search_url).query)
    min_width = 0
    for key, value in listing_params:
        if key == "min_width":
            try:
                min_width = max(0, int(value))
            except ValueError:
                min_width = 0
    sidecar = _feed_sidecar_path(cache_dir, search_url)
    old_stems = _read_feed_sidecar(sidecar)
    cached_files = [path for path in (_find_existing(cache_dir, stem) for stem in old_stems) if path is not None]
    if dry_run:
        if cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
        return WebSourceStatus(search_url, "skipped", detail="no cached copy yet; dry runs never download")
    if old_stems and not force_refresh:
        sidecar_age = current - sidecar.stat().st_mtime if sidecar.is_file() else None
        if sidecar_age is not None and sidecar_age < refresh_window and cached_files:
            return WebSourceStatus(search_url, "cached", detail=f"{len(cached_files)} image(s) cached")
    if cancelled is not None and cancelled():
        raise WebSourceCancelled(f"cancelled before refreshing {search_url}")
    if not api_key.strip():
        detail = (
            "no Unsplash API key set; enter your free key "
            "(unsplash.com) on the Sources page and Save the profile"
        )
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "stale-kept", str(newest), detail=f"{detail}; cached copies kept"
            )
        return WebSourceStatus(search_url, "failed", detail=detail)
    if feed_fetcher is None:
        feed_fetcher = _unsplash_listing_fetcher(api_key.strip())
    try:
        listing_bytes = feed_fetcher(_unsplash_listing_request_url(search_url))
    except Exception as exc:
        error = str(exc) or _describe_error(exc, search_url)
        if "HTTP Error 401" in error:
            error = (
                "Unsplash rejected the API key (HTTP 401); check the Unsplash API key "
                "on the Sources page"
            )
        elif "HTTP Error 429" in error:
            error = (
                "Unsplash rate limit reached (HTTP 429); the search is retried on "
                "the next refresh"
            )
        elif "HTTP Error 400" in error:
            error = (
                "Unsplash rejected the search (HTTP 400); check the search fields "
                "on the Sources page"
            )
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(search_url, "stale-kept", str(newest), detail=error)
        return WebSourceStatus(search_url, "failed", detail=error)
    image_urls = extract_unsplash_image_urls(listing_bytes, min_width=min_width)
    if not image_urls:
        if cached_files:
            newest = max(cached_files, key=lambda path: path.stat().st_mtime)
            return WebSourceStatus(
                search_url, "empty", str(newest), detail="search lists no image URLs; cached copies kept"
            )
        return WebSourceStatus(search_url, "empty", detail="search lists no image URLs")
    new_stems = [web_source_stem(url) for url in image_urls]
    downloaded = 0
    failures: list[str] = []
    for url, stem in zip(image_urls, new_stems):
        existing = _find_existing(cache_dir, stem)
        if existing is not None:
            continue
        if cancelled is not None and cancelled():
            raise WebSourceCancelled(f"cancelled before refreshing {url}")
        data, extension, error = _download(url, fetcher)
        if error is not None:
            failures.append(error)
            continue
        assert data is not None and extension is not None  # guaranteed by _download
        _atomic_write(cache_dir, f"{stem}{extension}", data)
        downloaded += 1
    for stem in old_stems - set(new_stems):
        _delete_stem_files(cache_dir, stem)
    _write_feed_sidecar(cache_dir, search_url, new_stems)
    kept = len(new_stems) - downloaded - len(failures)
    detail = f"{len(new_stems)} image(s) listed, {downloaded} downloaded, {kept} kept"
    if failures:
        detail += f", {len(failures)} failed: {failures[0]}"
    return WebSourceStatus(search_url, "refreshed", detail=detail)


def refresh_web_sources(
    profile: "Profile",
    working_directory: Path | str,
    *,
    dry_run: bool = False,
    force_refresh: bool = False,
    cancelled: Callable[[], bool] | None = None,
    fetch: Callable[[str], bytes] | None = None,
    now: float | None = None,
    proxy: str = "",
) -> list[WebSourceStatus]:
    """Resolve each configured web source to a cached local image.

    Returns one status per configured source, in profile order. Individual
    URL failures never raise: they are reported as ``stale-kept`` (a previous
    cached copy survives) or ``failed`` (nothing to show). The only exception
    is ``WebSourceCancelled`` when ``cancelled`` reports a cancel request.

    ``dry_run`` reports cache state without any network access or file
    changes. ``force_refresh`` ignores the 24-hour freshness window.
    ``proxy`` is a normalized proxy URL (see ``normalize_web_proxy``): when
    set, every download routes through it; when empty, the historic direct
    connection is used.
    """
    entries = profile.web_sources
    pixabay_key = str(getattr(profile, "pixabay_api_key", "") or "")
    unsplash_key = str(getattr(profile, "unsplash_api_key", "") or "")
    flickr_key = str(getattr(profile, "flickr_api_key", "") or "")
    immich_key = str(getattr(profile, "immich_api_key", "") or "")
    cache_dir = web_source_cache_dir(Path(working_directory))
    if fetch is not None:
        fetcher = fetch
        feed_fetcher: Callable[[str], bytes] | None = fetch
    elif proxy:
        fetcher = lambda url: _fetch_url(url, WEB_SOURCE_MAX_DOWNLOAD_BYTES, proxy=proxy)
        feed_fetcher = lambda url: _fetch_url(url, FEED_MAX_DOWNLOAD_BYTES, proxy=proxy)
    else:
        fetcher = _fetch_url
        feed_fetcher = None
    current = time.time() if now is None else now
    refresh_window = WEB_SOURCE_REFRESH_HOURS * 3600.0
    results: list[WebSourceStatus] = []
    for entry in entries:
        url = entry["url"]
        if entry["type"] in (
            WEB_FEED_TYPE,
            WEB_WALLHAVEN_TYPE,
            WEB_PIXABAY_TYPE,
            WEB_UNSPLASH_TYPE,
            WEB_FLICKR_TYPE,
            WEB_IMMICH_TYPE,
        ):
            if entry["type"] == WEB_FEED_TYPE:
                results.append(
                    _refresh_feed_entry(
                        url,
                        cache_dir,
                        dry_run=dry_run,
                        force_refresh=force_refresh,
                        current=current,
                        refresh_window=refresh_window,
                        cancelled=cancelled,
                        fetcher=fetcher,
                        feed_fetcher=feed_fetcher,
                    )
                )
            elif entry["type"] == WEB_WALLHAVEN_TYPE:
                results.append(
                    _refresh_wallhaven_entry(
                        url,
                        cache_dir,
                        dry_run=dry_run,
                        force_refresh=force_refresh,
                        current=current,
                        refresh_window=refresh_window,
                        cancelled=cancelled,
                        fetcher=fetcher,
                        feed_fetcher=feed_fetcher,
                    )
                )
            elif entry["type"] == WEB_PIXABAY_TYPE:
                results.append(
                    _refresh_pixabay_entry(
                        url,
                        cache_dir,
                        dry_run=dry_run,
                        force_refresh=force_refresh,
                        current=current,
                        refresh_window=refresh_window,
                        cancelled=cancelled,
                        fetcher=fetcher,
                        feed_fetcher=feed_fetcher,
                        api_key=pixabay_key,
                    )
                )
            elif entry["type"] == WEB_UNSPLASH_TYPE:
                results.append(
                    _refresh_unsplash_entry(
                        url,
                        cache_dir,
                        dry_run=dry_run,
                        force_refresh=force_refresh,
                        current=current,
                        refresh_window=refresh_window,
                        cancelled=cancelled,
                        fetcher=fetcher,
                        feed_fetcher=fetch
                        if fetch is not None
                        else _unsplash_listing_fetcher(unsplash_key, proxy=proxy),
                        api_key=unsplash_key,
                    )
                )
            elif entry["type"] == WEB_FLICKR_TYPE:
                results.append(
                    _refresh_flickr_entry(
                        url,
                        cache_dir,
                        dry_run=dry_run,
                        force_refresh=force_refresh,
                        current=current,
                        refresh_window=refresh_window,
                        cancelled=cancelled,
                        fetcher=fetcher,
                        feed_fetcher=feed_fetcher,
                        api_key=flickr_key,
                    )
                )
            else:  # WEB_IMMICH_TYPE
                # Unlike the other providers, Immich's picture downloads
                # (the preview endpoint) require the key header too, so the
                # injected test fetcher replaces both fetchers while the
                # real path wraps each with the profile's key.
                key_fetcher = (
                    fetch
                    if fetch is not None
                    else _immich_preview_fetcher(immich_key, proxy=proxy)
                )
                results.append(
                    _refresh_immich_entry(
                        url,
                        cache_dir,
                        dry_run=dry_run,
                        force_refresh=force_refresh,
                        current=current,
                        refresh_window=refresh_window,
                        cancelled=cancelled,
                        fetcher=key_fetcher,
                        feed_fetcher=fetch
                        if fetch is not None
                        else _immich_listing_fetcher(immich_key, proxy=proxy),
                        api_key=immich_key,
                    )
                )
            continue
        stem = web_source_stem(url)
        existing = _find_existing(cache_dir, stem)
        age = None if existing is None else current - existing.stat().st_mtime
        fresh = existing is not None and age is not None and age < refresh_window
        if dry_run:
            if existing is not None:
                results.append(WebSourceStatus(url, "cached", str(existing)))
            else:
                results.append(
                    WebSourceStatus(url, "skipped", detail="no cached copy yet; dry runs never download")
                )
            continue
        if fresh and not force_refresh:
            results.append(WebSourceStatus(url, "cached", str(existing)))
            continue
        if cancelled is not None and cancelled():
            raise WebSourceCancelled(f"cancelled before refreshing {url}")
        data, extension, error = _download(url, fetcher)
        if error is not None:
            if existing is not None:
                results.append(WebSourceStatus(url, "stale-kept", str(existing), detail=error))
            else:
                results.append(WebSourceStatus(url, "failed", detail=error))
            continue
        assert data is not None and extension is not None  # guaranteed by _download
        written = _atomic_write(cache_dir, f"{stem}{extension}", data)
        results.append(WebSourceStatus(url, "refreshed", str(written)))
    if not dry_run:
        _prune_web_source_cache(cache_dir, entries)
    return results


def _prune_web_source_cache(cache_dir: Path, entries: list[dict[str, str]]) -> None:
    """Drop cache files whose sources are no longer configured.

    Feed and search (Wallhaven/Pixabay/Unsplash/Flickr/Immich) image files are
    only pruned through
    their owning source's sidecar: a removed source loses its sidecar and
    every image it listed. Unrelated files (other extensions, temp
    artifacts) are never touched.
    """
    try:
        all_entries = list(cache_dir.iterdir())
    except OSError:
        return
    direct_stems = {web_source_stem(entry["url"]) for entry in entries}
    live_feed_stems = {
        web_source_stem(entry["url"])
        for entry in entries
        if entry["type"] in (WEB_FEED_TYPE, WEB_WALLHAVEN_TYPE, WEB_PIXABAY_TYPE, WEB_UNSPLASH_TYPE, WEB_FLICKR_TYPE, WEB_IMMICH_TYPE)
    }
    sidecar_paths = [
        path for path in all_entries if path.is_file() and _FEED_SIDECAR_RE.match(path.name)
    ]
    # pictures still owned by a live feed must survive a sibling feed's removal
    live_feed_images: set[str] = set()
    for path in sidecar_paths:
        if path.name[:20] in live_feed_stems:
            live_feed_images |= _read_feed_sidecar(path)
    for path in sidecar_paths:
        if path.name[:20] in live_feed_stems:
            continue
        # feed no longer configured: drop the sidecar and its images, but never
        # a picture that is also listed as a direct URL or by another live feed
        for stem in _read_feed_sidecar(path) - direct_stems - live_feed_images:
            _delete_stem_files(cache_dir, stem)
        try:
            path.unlink()
        except OSError:
            continue
    _prune_removed_source_files(cache_dir, direct_stems | live_feed_images)
