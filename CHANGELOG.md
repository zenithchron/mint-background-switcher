# Changelog

All notable changes to Mint Background Switcher will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses semantic versioning for public releases.

## [0.2.69] - 2027-01-02

### Added

- **Clear background** (JBS Clear Background parity; roadmap section 5 "Clear background", completing the last remaining item of that section — the emergency Black screen is the separate sticky pause). This paints a solid color across all monitors and then *keeps rotating normally*, unlike the black screen which pauses. Three ways to reach it:
  - **Tray → Clear Background** (right after Black Screen): clears to black.
  - **Settings → Current Pictures → Clear Background…**: press the **Pictures** button in the bottom toolbar, then **Clear Background…** in the Current Pictures window. A color picker opens — choose a color and it is applied, or cancel to leave the wallpaper as it is. The window shows a short success or error message, and the apply runs off the GUI thread so the window stays responsive.
  - **CLI**: `mint-background-switcher clear-background [--color NAME_OR_#RRGGBB] [--profile NAME] [--dry-run]`. The color is a name (`black`, `white`, `gray`/`grey`, `red`, `green`, `blue`, `yellow`, `orange`, `purple`, `brown`, `pink`, `cyan`) or a `#RRGGBB` value (the leading `#` is optional, case-insensitive); the default is `black`. An unknown color is rejected with a one-line error (CLI exits 1) so a malformed saved or typed value can never paint a bogus wallpaper.
  - Because the action is non-sticky, it clears a pause and the sticky black-screen state and lets the next scheduled switch (or **Next**) apply a new wallpaper as usual; the picture that was cleared is recorded in the per-profile previous-history so **Previous** restores it. Dry runs are side-effect free (no state, no live wallpaper file). A new **Clear background** help topic (the help window now has thirteen topics) and updated README/roadmap document the feature and its Settings path. Bumped the package version to `0.2.69`.

## [0.2.68] - 2027-01-01

### Added

- **Settings window verified at representative resolutions and across a monitor seam** (roadmap 1.6, step 4 — the last automated half of the 1024×768 polish). This release ships the verification itself rather than a new user-facing control, so the "Settings path" is the Settings window you already open — nothing changed how it looks or behaves. The suite now opens the real Settings window on a dedicated Xvfb desktop at exactly 2560×1440, 1366×768, 1280×720, and 1024×768 and checks the placement contract against live Tk/X values: the window never leaves the screen, never exceeds the screen's usable area, opens at least the target size (clamped to the usable area), is centered horizontally and one third from the top, floors at the pinned minimum size (or the usable area on smaller screens), and the persistent chrome — profile strip, both tab rows, the status line, and the Save & Apply Now footer — stays mapped and fully inside the window even at the 620 px-tall 720p window where the page content is the part that clips. A dual-monitor seam smoke (two 1920×1080 monitors tiling a 3840×1080 virtual desktop, pointer simulated on the primary, exactly on the seam boundary, and inside the secondary) asserts the window opens entirely on the pointer's monitor and never crosses the seam. Bumped the package version to `0.2.68`.

## [0.2.67] - 2026-12-31

### Added

- **Broader rotation intervals** (roadmap section 4 "broader intervals", completing the JBS rotation-parity item): the **Interval minutes** field on **Settings → Rotation & Shortcuts → Rotation** now officially supports 0.1 to 525600 minutes — about 6 seconds to a year — so long multi-day and yearly schedules rotate on the background loop exactly like the default 10-minute schedule (the loop already sliced long sleeps for the topology-change refresh, pause retries, and night-window handling, so no loop change was needed). The field is now validated at save time like the other Rotation numeric fields: out-of-range values clamp to the nearest bound (0 saves as 0.1, an enormous number as 525600), and non-numeric input — including `nan` and `inf`, which previously could be saved and would leave the loop effectively frozen — fails the save with a one-line "Interval must be a number of minutes between 0.1 and 525600." error without touching the saved profile. The config loader applies the same bounds to every saved value (hand-edited config files and imported exports included), and the rotation help topic and README document the range. Bumped the package version to `0.2.67`.

## [0.2.66] - 2026-12-30

### Fixed

- **Meaningful labels for every Settings input** (roadmap 1.6, screen-reader polish). Tk has no explicit label association — a screen reader (Orca via AT-SPI) announces the text near a field in reading order, so a field with no text beside it is announced as a bare "text" with no idea what it is for. Two fields were bare: the web URL entry on **Settings → Sources → Web picture sources** (the field between **Add URL** and the source list, used with the **Add URL** / **Add feed** buttons) had no label at all, and the night-window start time on **Settings → Rotation & Shortcuts → Night schedule** had none, so the two times were announced with only "to" between them. The URL entry now has its own **URL:** label, and the night window reads "from HH:MM to HH:MM". Every other input in the Settings window — all nine pages, all eight layout panels, the persistent profile strip and footer, and the five web-source search dialogs (Wallhaven, Pixabay, Unsplash, Flickr, Immich) — was audited and already had a label beside it. A new forced Xvfb regression walks the full widget tree of every page, layout panel, the profile strip, and all five web-source dialogs and fails the suite if any input (entry, combobox, spinbox, slider, or dropdown) has no label in its own or parent container — a plain label with text, or a condition toggle whose text ends in a colon — and pins the two fixed fields' labels by name, so these two bare fields cannot return and a removed field label is caught immediately. To keep the web URL row inside the pinned 944×668 geometry under CI font metrics, the "Remove Selected" buttons on the Sources page (shared and web rows) are now **Remove**, matching the per-monitor row's existing button and its status messages; no functionality changed. Bumped the package version to `0.2.66`.

## [0.2.65] - 2026-12-29

### Fixed

- Long user data no longer resizes the Settings window (roadmap 1.6, 1024×768 polish). A long path — a deep export directory or a working folder on a long-named mount — a long public-collection file name, or a long profile name could inflate the window's requested size well past its pinned geometry: with one very long downloaded file name the Collections page alone requested a window ~300 px wider than the target on a 1024×768 screen, pushing the window off usable space. Every Settings status line now elides over-long values in place with a trailing ellipsis at a per-context limit — collection download progress, no-draw-zone and exclusion messages, and proxy status keep 120 characters, the update status line keeps 80 (it shares its row with the update buttons), and path-bearing lines such as export/import results keep 200. The profile name shown in the scope labels on each page elides at 60 characters while the profile selector and saved settings keep the full name, and the Collections download status label now wraps in a smaller fixed box so that action row stays inside the window width without shrinking its buttons. Values that fit are displayed byte-identically to before, and a fresh full profile name, path, or file name can no longer change the window size on any of the nine pages. Added Xvfb coverage for every cap plus a nine-page requested-geometry invariant under realistic long values, including the 944×668 minimum window. Bumped the package version to `0.2.65`.

## [0.2.64] - 2026-12-28

### Fixed

- `Ctrl+Tab` / `Ctrl+Shift+Tab` Settings page switching now works no matter which control has the keyboard focus. The bindings lived only on the tab bar widgets, so while focus sat inside a page — a field being typed in, or the control a user just clicked — the keys did nothing, and the README's documented page-switching behavior was only true from the tab bar itself. The keys now advance to the next page (and return with Shift, including X11's physical Shift+Tab) from any page control, either tab row, the tab bar frame, or the window itself, with exactly one page change per keypress (roadmap 1.6 keyboard polish). Added forced 944×668 Xvfb coverage for the switch from each focus location and a per-page Tab-traversal check that the focus cycle closes and reaches every currently enabled control on each of the nine pages, so a future focus trap or unreachable control fails the suite instead of shipping. Bumped the package version to `0.2.64`.

## [0.2.63] - 2026-12-27

### Added

- **Immich search sources** (roadmap group 3, the second provider in the initial online-source order — your own self-hosted Immich photo server): **Settings → Sources → Web picture sources** gains an **Immich** button on the shared API key row, which now holds all four keyed providers side by side (four label-and-field groups, each labeled with the bare provider name — **Pixabay**, **Unsplash**, **Flickr**, **Immich** — measured under both ttk themes to keep the row inside the pinned 944×668 Settings geometry). The field stores an API key from your Immich server's user settings per profile (at most 128 characters, no whitespace); the key is sent as the `x-api-key` request header of each listing request and is never stored in the search URL, printed by the CLI, or included in the diagnostics report (only "set" / "not set" is reported), including in refresh failure messages (which show the stored keyless search URL instead of the request URL). The **Immich** button opens a dialog with the server address (required, for example `http://localhost:2283` — reverse-proxy path prefixes are supported) plus two optional filters — order (newest first, the default / oldest first) and a **Favorites only** checkbox — and adds the search to the same per-profile list as an `<server>/api/search/metadata` URL (20-entry cap, shared with image URLs, feeds, and the other searches). With no key stored the button points at the key field instead of adding a source that could never refresh; a source whose key is later removed keeps its cached copies (`stale-kept`) and reports the missing key for that source only, a rejected key (HTTP 401), a wrong server address (HTTP 400/404, including a web page answering instead of the API), or a failed listing is reported for that source only, and an empty library is reported for that source only. Each search lists up to 10 image entries (the documented SearchOrder object sorts the listing server-side) and caches them — one per asset, using the processed `preview` rendition which is always present and decodable — into `<working folder>/web_sources`, refreshed at most every 24 hours and pruned per search. Rows show Type **Immich**, the Cached Pictures browser labels their pictures `[immich] <search URL>`, and the diagnostics report counts Immich searches in the per-profile web source summary. CLI: `mint-background-switcher web-source add-immich --server SERVER [--order desc|asc] [--favorites]` (server required; no other arguments is the bare newest-first-all-pictures search) and `web-source immich-key [KEY] [--clear]` to show, set, or clear the profile's key (the key value is never printed).
- Bumped the package version to `0.2.63`.

## [0.2.62] - 2026-12-24

### Added

- **Flickr search sources** (roadmap group 3, the provider after Unsplash): **Settings → Sources → Web picture sources** gains a **Flickr** button on the shared API key row, which now holds all three keyed providers side by side (a **Pixabay key**, **Unsplash key**, and **Flickr key** field — the row's labels were shortened from "... API key" to "... key" so the three groups keep the row inside the pinned 944×668 Settings geometry). The field stores a free API key from flickr.com per profile (at most 128 characters, no whitespace); the key rides as the `api_key` request parameter of each listing request and is never stored in the search URL, printed by the CLI, or included in the diagnostics report (only "set" / "not set" is reported), including in refresh failure messages (which show the stored keyless search URL instead of the request URL). The **Flickr** button opens a dialog with two optional filters — search text (up to 100 characters) and sort order (recently posted / relevance / most interesting) — and adds the search to the same per-profile list as an `https://api.flickr.com/services/rest/` URL (20-entry cap, shared with image URLs, feeds, and the other searches). With no key stored the button points at the key field instead of adding a source that could never refresh; a source whose key is later removed keeps its cached copies (`stale-kept`) and reports the missing key for that source only, a rejected request (HTTP 400) or a failed listing (Flickr's `stat: fail` documents: invalid key, rate limit, service unavailable) is reported for that source only, and unauthenticated results are safe-for-work. Each search caches up to 10 pictures — one per photo, preferring the largest picture URL the API offers (original, then 1600 px, then 1024 px, then 800 px) — into `<working folder>/web_sources`, refreshed at most every 24 hours and pruned per search. Rows show Type **Flickr**, the Cached Pictures browser labels their pictures `[flickr] <search URL>`, and the diagnostics report counts Flickr searches in the per-profile web source summary. CLI: `mint-background-switcher web-source add-flickr [--q QUERY] [--sort relevance|date-posted-desc|interestingness-desc]` (all filters optional; no arguments is the bare most-recently-posted search) and `web-source flickr-key [KEY] [--clear]` to show, set, or clear the profile's key (the key value is never printed).
- Bumped the package version to `0.2.62`.

## [0.2.61] - 2026-12-22

### Added

- **Unsplash search sources** (roadmap group 3, the provider after Pixabay): **Settings → Sources → Web picture sources** gains an **Unsplash** button on the existing API key row, which now holds both keyed providers side by side (a **Pixabay API key** field and an **Unsplash API key** field) so the Settings window keeps its pinned 944×668 geometry. The field stores a free API key from unsplash.com per profile (at most 128 characters, no whitespace); the key is sent as the `Authorization: Client-ID <key>` header of each listing request and is never stored in the search URL, printed by the CLI, or included in the diagnostics report (only "set" / "not set" is reported). The **Unsplash** button opens a dialog with four optional filters — search text (up to 100 characters), orientation (all / landscape / portrait), minimum width in pixels, and order (relevance / latest) — and adds the search to the same per-profile list as a `https://api.unsplash.com/search/photos` URL (20-entry cap, shared with image URLs, feeds, and the other searches). With no key stored the button points at the key field instead of adding a source that could never refresh; a source whose key is later removed keeps its cached copies (`stale-kept`) and reports the missing key for that source only, and a key Unsplash rejects (HTTP 401) reports the rejection without breaking rotation. Each search caches up to 10 pictures, preferring the largest picture URL the API offers (full-size `raw`, then `full`, then `regular`), into `<working folder>/web_sources`, refreshed at most every 24 hours and pruned per search. Rows show Type **Unsplash**, and the Cached Pictures browser labels their pictures `[unsplash] <search URL>`. CLI: `mint-background-switcher web-source add-unsplash [--q QUERY] [--orientation landscape|portrait] [--min-width PX] [--order relevant|latest]` (all filters optional; no arguments is the most-relevant-all-pictures search) and `web-source unsplash-key [KEY] [--clear]` to show, set, or clear the profile's key (the key value is never printed).
- Bumped the package version to `0.2.61`.

## [0.2.60] - 2026-12-21

### Added

- **Pixabay search sources** (roadmap "next provider after Wallhaven"; Pexels was considered first but its API terms of use exclude wallpaper apps, while Pixabay's license permits wallpaper use): **Settings → Sources → Web picture sources** gains a **Pixabay** button and a **Pixabay API key** row. The key row stores a free API key from pixabay.com per profile (at most 128 characters, no whitespace); the key is sent as the `key` query parameter of each listing request and is never stored in the search URL, printed by the CLI, or included in the diagnostics report (only "set" / "not set" is reported). The **Pixabay** button opens a dialog with five optional filters — search text (up to 100 characters), orientation (all / horizontal / vertical), category (Pixabay's 19 categories, including `backgrounds`), minimum width in pixels, and order (most popular / latest) — and adds the search to the same per-profile list as a `https://pixabay.com/api/` URL (20-entry cap, shared with image URLs, feeds, and Wallhaven searches). With no key stored the button points at the key row instead of adding a source that could never refresh; a source whose key is later removed keeps its cached copies (`stale-kept`) and reports the missing key for that source only, and a key Pixabay rejects reports the rejection without breaking rotation. Each search caches up to 10 pictures, preferring the highest-resolution URL the key can access (full-size `imageURL` for activated accounts, then `fullHDURL`, then `largeImageURL`, which every free key can use), into `<working folder>/web_sources`, refreshed at most every 24 hours (Pixabay's required cache period) and pruned per search. Rows show Type **Pixabay**, and the Cached Pictures browser labels their pictures `[pixabay] <search URL>`. CLI: `mint-background-switcher web-source add-pixabay [--q QUERY] [--orientation all|horizontal|vertical] [--category NAME] [--min-width PX] [--order popular|latest]` (all filters optional; no arguments is the most-popular-all-pictures search) and `web-source pixabay-key [KEY] [--clear]` to show, set, or clear the profile's key (the key value is never printed).
- Bumped the package version to `0.2.60`.

## [0.2.59] - 2026-12-20

### Changed

- **Corrupt or unreadable pictures no longer abort a wallpaper rotation** (roadmap section 2, "skip and transactionally discard corrupt or unreadable images in every rendering mode"). Previously, a source file that failed to decode while its wallpaper was being composed (corrupt bytes, a truncated download, or a picture that trips Pillow's decompression-bomb guard) crashed the whole switch in span, montage, same, shared, and per-monitor layouts — the collage, postcard, and polaroid layouts already skipped such pictures. Now the failing source is skipped and transactionally discarded from the rotation pool, and the switch re-draws from the remaining sources and applies a normal wallpaper. The source file itself is always left untouched (treated as read-only input), and the discard participates in the switch's transaction: if the switch later fails, the discard is rolled back with it. If every source in the pool ends up undecodable, the switch falls back to the existing safe non-sticky black wallpaper (rotation resumes automatically when usable sources return); in per-monitor mode a monitor whose own pool drains sends the whole switch to that same fallback rather than applying a picture to only some monitors. This is intentionally a background-only reliability fix: it changes what the rotation engine does when a source fails, adds no new Settings control, and the behavior is covered by the automated test suite (dry-run and live paths, every layout, and the black-fallback edge).
- Bumped the package version to `0.2.59`.

## [0.2.58] - 2026-12-19

### Added

- **One-month / three-month calendar view** (JBS 6.1 "one month" / "three month" calendar effect; roadmap section 6, "one- and three-month calendar choices"): the calendar overlay on **Settings → Overlays → Picture information** gains a **View** choice beside the existing **Position** choice — **One month** (current month, the default, and the pre-0.2.58 behavior) or **Three months** (previous, current, and next month as a row of cards, a column when the corner panel is narrow). In the three-month view today is highlighted in the current month only, and all three cards share one title height so the block keeps an even shape across month and year boundaries. The choice is per profile (saved and reloaded like every other profile field), and `mint-background-switcher overlay-preview <image> [--profile NAME]` renders the saved view so a preview of the Settings window matches what the wallpaper will show.
- Bumped the package version to `0.2.58`.

## [0.2.57] - 2026-12-18

### Changed

- **Safe login startup no longer reports a false ready state when monitor detection fails** (roadmap section 2, "make safe-start fail when xrandr or monitor discovery fails"). Previously, when `xrandr` was missing, exited non-zero, or reported no connected monitors, the readiness guard silently fell back to a virtual 1920×1080 panel and started the rotation loop anyway — risking a wrong-sized wallpaper on a desktop that was still settling. The safe-start readiness check now uses strict monitor detection that returns the concrete failure reason (`xrandr is not available`, `xrandr failed with exit code N`, or `xrandr reported no connected monitors`), and startup stays not-ready until detection succeeds or the readiness timeout expires — the same failure behavior the guard already had for Cinnamon/gsettings problems: the failure is recorded in the startup log with the concrete reason, safe-start exits without touching the wallpaper, and the next boot retries (autostart is only disabled when a previous startup crashed before completing readiness, the pre-existing crash-protection behavior). Headless use is unchanged: dry runs, the CLI, diagnostics, and the Settings window keep the virtual-panel fallback. This is intentionally a background-only reliability fix: the safe-start guard is an autostart mechanism with no user-facing UI, and its progress — including the new failure reasons — remains visible in the startup log and the diagnostics report.
- Bumped the package version to `0.2.57`.

## [0.2.56] - 2026-12-17

### Added

- **Source availability reporting** (roadmap section 4, "handling temporary unavailability"): a source folder that is missing or unreadable when a switch happens (a pulled drive, an unmounted share) is now reported in one line instead of failing silently. The switch keeps running on the remaining sources — or applies the existing safe black fallback when none remain — and the note names every down source: `1 of 2 sources unavailable: /media/drive; rotation continued with the remaining sources` or `All 2 sources unavailable: …; no usable sources remain`. It appears in the **Save & Apply Now** success dialog (**Settings**, including the safe-black-fallback dialog), the `mint-background-switcher next` output (`sources=…` line), and the background loop log at both switch points (scheduled tick and night-schedule resume). Disabled sources are intentionally offline and never reported, and the probe never raises, so an availability report can never break a switch.

### Changed

- `source list` (CLI and `service.list_shared_sources`) now includes `available` for each source, so `mint-background-switcher source list` shows at a glance which enabled sources are currently reachable — the same probe the Settings **Sources** page availability column uses, extended to single-picture sources and to the moment a switch actually runs.
- The diagnostics report (Settings **Generate Diagnostics…** and `mint-background-switcher diagnostics`) now lists per profile the enabled local sources that are missing or unreadable right now (`unavailable_sources` in the JSON, an "Unavailable sources" block in the text report); profiles with nothing down are unchanged.
- **Settings → Updates & About → Show Help… → Sources** explains the one-line report and where to see each source's state; `mint-background-switcher help sources` shows the same text.
- Bumped the package version to `0.2.56`.

## [0.2.55] - 2026-12-16

### Added

- **Restore background** (JBS "clear the background" parity): before MBS applies its first wallpaper on a machine (a rotation tick, **Save & Apply Now**, `next`, **Black screen**, `resume`, or `shuffle-monitor`) it records the desktop background that is set at that moment — image or solid color, via gsettings on Cinnamon, GNOME, and MATE (GNOME also records its dark picture-URI variant) — and keeps the snapshot in the runtime state. Restore it any time from the **Restore** button in the settings window's bottom toolbar (with a confirmation dialog and success/error feedback), the tray **Restore Background** item, or `mint-background-switcher restore-background [--dry-run] [--profile NAME]`. A restore writes only the desktop backend: it touches no rotation state, profile, history, or pause/black flags, and MBS keeps working afterwards. With nothing recorded (unsupported desktop or a cleared record), a recorded file that is no longer present, or a session desktop that differs from the recorded one, every path reports a one-line error (CLI exits 1), and `--dry-run` previews the target without writing anything.

### Changed

- The settings window version label moved from the footer's right end to the profile-context bar, and the fixed 944×668 minimum layout stays verified under both ttk themes with the new **Restore** toolbar button: every control remains inside the window.
- Profile bar: the profile selector is a little narrower and the **Delete** button reads **Del**, so the bar (with the Unsaved indicator visible) fits the 944×668 minimum under CI fonts.
- Bottom toolbar: the footer labels are shorter so the whole row, including the new **Restore** button and the version label in the profile bar above it, fits the minimum window width under CI fonts: **Black Screen** reads **Black**, **View Pictures** reads **Pictures**, and **Restore...** reads **Restore**. The redundant **About** footer button is gone — the **Updates & About** notebook tab stays.
- Bumped the package version to `0.2.55`.

## [0.2.54] - 2026-12-14

### Added

- **Wallhaven search sources** (roadmap "next provider after RSS/Atom"): **Settings → Sources → Web picture sources** gains a **Wallhaven** button (next to **Add URL** / **Add feed**) that opens a dialog with four optional filters — search text (fuzzy tags/keywords, up to 200 characters), a minimum resolution as `WIDTHxHEIGHT` (100–999999 px per side), a comma-separated color list from Wallhaven's 28-color palette, and a sort order (Date added, Relevance, Views, Favorites, Toplist, Random). The search is saved to the same per-profile web source list as its `https://wallhaven.cc/api/v1/search` URL (shared 20-entry cap). No account and no API key — the keyless public Wallhaven search API is used directly. Each search caches up to 10 wallpapers in `<working folder>/web_sources` on the same 24-hour refresh window as feeds, prunes only its own pictures (per-search sidecar), and joins rotation exactly like local pictures; an unreachable, oversized, or empty search is reported for that source only and never blocks rotation, and cached pictures keep rotating while the site is down. Rows show Type **Wallhaven**; the Cached Pictures browser labels their pictures `[wallhaven] <search URL>`; the diagnostics report counts Wallhaven searches per profile. CLI: `mint-background-switcher web-source add-wallhaven [--q QUERY] [--atleast WxH] [--colors HEX,...] [--sort date_added|relevance|views|favorites|toplist|random]` (all filters optional).

### Changed

- Bumped the package version to `0.2.54`.

## [0.2.53] - 2026-12-11

### Added

- **Web proxy for web picture sources and Public Collections** (roadmap section 7 "proxy support", JBS parity): **Settings → Storage** gains a **Web proxy (optional)** section with a **Proxy address** field, an **Apply Proxy** button, and a status line that shows whether a proxy is active. The address is `host:port` or `http(s)://host:port` (a bare `host:port` uses `http`); it is validated, normalized, and saved once for every profile (application scope). While a proxy is set, web picture source downloads (images and RSS/Atom feeds) and Public Collections downloads (metadata searches and every image, with the provider host allowlist still checked on each redirect) route through it. An empty address keeps the direct connection exactly as before, including any `http_proxy`/`https_proxy` environment variables. Credentials, paths, and IPv6 literals are rejected with an explanation; a hand-edited invalid value in the config file falls back to a direct connection. The terminal equivalent is `mint-background-switcher web-proxy show | set PROXY | clear` (JSON output).
- **Reset to Defaults** keeps the proxy (like the working folder); **Import Settings** applies the proxy stored in the export (an export from an older version has none, so importing it clears the proxy). The diagnostics report lists the proxy in its web source cache section, and the built-in help covers it on the Storage and Troubleshooting topics.

### Changed

- Bumped the package version to `0.2.53`.

## [0.2.52] - 2026-12-06

### Added

- **Diagnostics report** (roadmap section 7 "diagnostics"): **Settings → Updates & About** gains a **Diagnostics** section with a **Generate Diagnostics...** button that collects a read-only report about the installation and opens it in a window with **Copy Report** and **Save As...** buttons. The same report is available from the terminal: `mint-background-switcher diagnostics` (plain text), `--json` for scripts, and `--output FILE` to save it directly. The report covers the detected desktop, live monitors, installation files (config, state, startup log, autostart entry, application menu entry), the working directory with its free disk space, the runtime state (active profile, pause/black screen, last wallpaper, previous-wallpaper history), per-profile summaries (layout, interval, fit mode, shared and per-monitor sources, web sources, enabled conditions, and whether a post-switch command is set), tool availability (xrandr, gsettings, xprintidle, gdbus), current condition-detector values (power, remote session, idle time, lock state, watched process), registered hotkeys and their bindings, the autostart state, the web source cache statistics, and the startup log tail (last 20 lines). Collection is fail-open per section and never mutates any settings or state. Sharing-safe: web source URLs appear masked to `scheme://host` (no path, query, or credentials) and the post-switch command value is never included — only whether one is set.
- The fixed 944×668 minimum settings layout is verified under both ttk themes: the new Diagnostics section fits the Updates & About page without pushing any control outside the window.

### Changed

- Bumped the package version to `0.2.52`.

## [0.2.51] - 2026-12-04

### Added

- **Built-in help in Settings** (roadmap section 7 "integrated help"): **Settings → Updates & About** gains a **Help** section with a **Show Help...** button. It opens a dedicated help window with twelve topics — Getting started, Picture sources, Layouts & display, Text overlays, Rotation & shortcuts, Run conditions, Never Show Again, Public collections, Storage & settings files, Updates & about, Black screen, and Troubleshooting — starting on the topic that matches the page you are viewing (context help), with the topic switchable in a dropdown. The same text is available from the terminal: `mint-background-switcher help` lists the topics and `mint-background-switcher help <topic>` prints one (by key or title).
- **First-run guidance** (roadmap section 7 "first-run guidance"): on a machine without a saved settings file, the Settings status line shows a one-time welcome hint ("First time? Add a picture folder on the Sources page, pick a layout, then press Save & Apply Now."), and the tray menu gains a top-of-menu **First time? Open Settings...** item. Both disappear automatically after the first Settings session (recorded in the runtime state, so they stay hidden even if the config is later deleted); upgrades on existing machines never see them.

### Changed

- Bumped the package version to `0.2.51`.

## [0.2.50] - 2026-12-03

### Added

- **The application menu entry is now a self-healing "start or restart with tray icon".** The Cinnamon menu entry (and `mint-background-switcher tray --restart`) stops any running MBS background process — the safe-start rotation loop or an existing tray, including a hung process that no longer responds (SIGTERM, then SIGKILL after 5 seconds) — clears the stale startup guard, and then launches a fresh tray. Clicking the entry can no longer leave two rotators running, and a wedged app recovers with one click.
- **Settings → Application updates & about gains a "Start at login" toggle.** The toggle is a machine-level switch (applied immediately, not profile-scoped): enabling it writes the autostart entry that launches the tray (icon + rotation) after login, disabling removes it. The previous failure mode — autostart silently disabled after a failed startup with no GUI way back — is closed: the toggle reflects the state on disk and re-enables at any time.

### Changed

- `safe-start` now refuses to start when any MBS background process (tray or safe-start) is already running, not only when the guard records a live loop — a manual `safe-start` can no longer double-rotate beside a running tray.
- The tray menu's "Enable Safe Start at Login" item is now "Enable Start at Login" and enables the same tray-mode entry as the Settings toggle.
- Bumped the package version to `0.2.50`.

## [0.2.49] - 2026-12-03

### Added

- **Polaroid spacing and overlap controls** (JBS "backdrop controls" parity — the last remaining Polaroid fine-tuning gap):
  - **Settings → Layout & Appearance → Polaroid** gains two new options: **Minimum spacing** (0–100, "% of the smaller screen side") keeps non-overlapping prints at least that far apart, and **Maximum overlap** (0–100, "% of a print") caps how much of one print another print may cover (100% = no limit).
  - The limits apply to both the per-screen and span-across-screens Polaroid layouts. Placement retries up to 40 random positions per print before falling back — if no spot satisfies both limits, a print is still placed (the wallpaper is always composed, same fail-open behavior as the rest of the rotation pipeline).
  - The defaults preserve the historic behavior exactly: **0% spacing** (prints may touch) and **100% overlap** (no limit) produce the same random layouts as before this release, so existing profiles are unaffected.
  - Both values are stored per profile with the rest of the Polaroid options (pending until **Save Profile** / **Save & Apply Now**) and survive profile switching and restarts.
  - The fixed 944×668 minimum settings layout is verified under both ttk themes: the new option row fits the Polaroid section without pushing any control outside the window.

### Changed

- Bumped the package version to `0.2.49`.

## [0.2.48] - 2026-12-02

### Added

- **Application menu entry ("Mint Background Switcher").** MBS was previously tray + autostart only, so once the safe-start guard disabled autostart after a failed startup the app had no GUI entry point at all. A managed install now writes (and refreshes) `~/.local/share/applications/mint-background-switcher.desktop`, so the app appears in the Cinnamon application menu. Clicking it runs the same guarded safe-start command as autostart — the safe "start or restart MBS" action.
- **safe-start is now idempotent.** Re-running `safe-start` (for example, clicking the new menu entry while MBS is already running) detects the live background loop of the current boot — via the guard's phase, pid, and boot id, so a recycled pid after a reboot can't fool it — and exits without starting a second rotation loop.

### Changed

- Bumped the package version to `0.2.48`.

## [0.2.47] - 2026-12-02

### Added

- **Polaroid background selection** (JBS backdrop-controls parity, completing the pile's remaining "backdrop controls" item in the roadmap):
  - **Settings → Layout & Appearance → Polaroid** gains a **Background** menu next to the existing Polaroid options, offering the same twelve backgrounds Postcard has had since `0.1.33`: **dark** (the previous fixed look, still the default) plus the locally generated textured surfaces **corkboard, felt, linen, kraft paper, watercolor paper, slate, plaster, concrete, brushed metal, sandstone, and terrazzo**. Textured backgrounds are generated procedurally at render time — no photographic texture, no download — and each switch renders a fresh texture for the current monitor layout.
  - The choice is stored per profile with the rest of the Polaroid options (pending until **Save Profile** / **Save & Apply Now**, shown in the profile's Unsaved marker), survives profile switching and restarts, and is used by every Polaroid path: scheduled switching, manual Next, topology-change redraws, and dry-run previews. Legacy profiles without the field keep the classic dark background.
  - The fixed 944×668 minimum settings layout is verified under both ttk themes: the new menu and its one-line note fit the Polaroid section without pushing any control outside the window.

### Changed

- Bumped the package version to `0.2.47`.

## [0.2.46] - 2026-12-01

### Fixed

- **Unresponsive app when the picture folder's drive is dead.** Two holes made a dead or half-dead picture collection wedge Mint Background Switcher even with the availability check in place:
  - The pre-switch probe only touched each collection folder's *root*. A network mount whose root still answers but whose subdirectories block (a share that dies mid-scan, a stale SMB/CIFS mount) passed the probe and then hung the in-process rotation scan forever, freezing the tray rotation queue. The probe now walks the collection's full directory tree — the same `os.walk` the scan uses — inside its bounded child process, so a mount that dies mid-scan is rejected with the usual typed failure (previous profile keeps operating) within the deadline.
  - The Settings window asked each source row's reachability with a direct `Path.exists()` on the UI thread. On a dead mount that call blocks in the kernel indefinitely, so the whole settings window froze (unclickable, "not responding"). The source tables now start each enabled row as **Checking…** and fill in **Available / Missing / Unresponsive** from the same bounded probe running on background threads — the window stays fully interactive the whole time, and a dead share simply reads "Unresponsive" instead of hanging.

## [0.2.45] - 2026-11-30

### Fixed

- **Settings: source table rows squished vertically.** The rows of the **Shared picture sources**, **Web picture sources** and **Monitor assignments** tables used Tk's fixed 20 px row height regardless of display scaling. On a 150% (or other HiDPI) session the default font needs about 22 px, so the row text sat on the row borders and the whole list read as a dense, cramped block. Rows now fit the session's actual font linespace plus a little padding (about 28 px at 150% scale), giving every folder line breathing room; at standard DPI the rows stay at the classic 20 px, so nothing changes for standard-resolution displays.

## [0.2.44] - 2026-11-30

### Fixed

- **Settings → Sources: long folder paths squished and clipped.** In wide windows the **Location** column of the **Shared picture sources** and **Monitor assignments** tables stayed at its fixed 560 px width, cutting long paths (for example `/media/…/SST Express/AD/BI/Wallpapers/Curated/Pano`) mid-text while the leftover window width sat empty past the last column. The Location column now takes the window's spare width (the Type/Scope/Availability — and Screen/Availability — columns keep their sizes), so the full path is visible, and it re-fits live when you resize the settings window. The fixed 944×668 layout is unchanged: nothing overflows at the minimum window size under any ttk theme.

## [0.2.43] - 2026-11-30

### Added

- **Temporarily disable or re-enable a picture source** (JBS source enable/disable parity; roadmap section 4 "Independent source-set add, edit, enable, disable"):
  - **Settings → Sources → Shared picture sources** gains **Disable** and **Enable** buttons on the source list row. Selecting a source row and choosing Disable takes that folder or picture out of rotation without removing it: the row stays in the list, its Availability column switches from **Available**/**Missing** to **Disabled**, and the status line confirms the change. Enable puts it straight back. Disabling an already-disabled row (or enabling an enabled one) reports the current state instead of changing anything, and the profile shows the usual **Unsaved** marker until you choose **Save Profile** — so a disabled source survives profile switches and restarts, and removing a disabled row while it is disabled prunes the saved state automatically.
  - Disabled sources are skipped on every rotation path — dry-run previews and live switching, in every layout mode — exactly like a folder you had not configured at all. A monitor whose explicit per-monitor assignment is entirely disabled falls back to the enabled shared sources, exactly like an unassigned monitor. Disabling one source never affects the other sources in the profile.
  - The state is stored per profile as a small list of source paths (bounded at 200 entries; paths are normalized to absolute form on save and load, so a trailing slash or `~` spelling cannot hide the state).
  - CLI: `mint-background-switcher source disable <path> | enable <path> | list [--profile NAME]` (JSON output; `list` reports every shared source with its enabled state, disabling a path that is not a listed source — or a relative path — is rejected without mutating the profile, and disabling is idempotent).

### Changed

- Bumped the package version to `0.2.43`.

## [0.2.42] - 2026-11-29

### Added

- **Collages with up to 40 pictures** (JBS 6.2 "photo collages with up to 40 photos" parity; roadmap section 6 "Configurable collage image count" extension):
  - The **Pictures per collage** spinbox on **Settings → Layout & Appearance → Collage** now accepts 2–40 (it was 2–6), saved with the profile as before. The default 5 keeps the classic asymmetric mosaic exactly, and 2 (side-by-side), 3 (top banner plus two bottom cells), 4 (2×2), and 6 (2×3) keep their hand-tuned layouts byte-for-byte.
  - Every count from 7 up uses a new deterministic full-row grid: the panel is split into equal-height rows of equal-width cells, the last row holds the remainder cells, and the last cell of each row plus the last row absorb the pixel remainders — so the collage still tiles the whole panel exactly, every picture stays visible and uncropped, and the layout for a given screen size and count never changes between rotations. The grid favors near-square cells on wide panels (for example a 7-picture collage on a 16:9 screen is one row of 4 plus a row of 3).
  - Legacy profiles are unchanged (default 5); saved values outside 2–40 are clamped on load, an out-of-range spinbox value is clamped on save, and non-numeric input fails the save with the one-line message naming the new 2–40 range.
  - Monitors with fewer pictures than the count leave the remaining cells as the panel background, exactly as before.
- Bumped the package version to `0.2.42`.

## [0.2.41] - 2026-11-28

### Added

- **Web cache management** (JBS cache-controls parity; roadmap section 7 "Administration and optional parity"):
  - The cached picture browser (**Settings → Sources → Web picture sources → Cached Pictures…**, the tray **Cached Pictures** item, and `cached-pictures`) now shows the cache's total on-disk size in its header (for example "12 cached web source pictures in /path/to/web_sources — 3.2 MB used"), recomputed on every refresh.
  - The browser gains a **Clear Cache…** button: a confirmation dialog shows exactly what will be removed — cached pictures, `.images.json` feed records, and `.part` interrupted-download temp files, each with its count, plus the total size — and names the cache folder. On confirmation the clear runs in a background thread (the window never freezes), shows a busy status line, then reports what it removed and refreshes the listing. An empty cache reports "already empty" with no dialog, and a clear failure leaves every file in place with a one-line error status.
  - Ownership-safe deletion: only files the cache itself creates are ever removed — the 20-hex cache images, `.images.json` feed records, and `.part` temp files. The cache folder itself, subdirectories, and any unrelated files are never touched, and the clear skips symlinked directories entirely.
  - CLI: `mint-background-switcher cache info` prints JSON statistics for the cache (`cache_dir`, `pictures`, `picture_bytes`, `feed_sidecars`, `sidecar_bytes`, `temp_files`, `temp_file_bytes`, `total_bytes`), and `mint-background-switcher cache clear [--dry-run]` performs the same ownership-safe clear for scripts with JSON output reporting deleted and remaining counts plus byte totals; `--dry-run` reports what would be deleted without changing anything.

### Changed

- Bumped the package version to `0.2.41`.

## [0.2.40] - 2026-11-27

### Added

- **Excluded source paths** (JBS ignore-folder / path-exclusions parity; roadmap section 4 "ignored folders, path exclusions"):
  - **Settings → Sources → Folder scanning** gains an **Excluded paths** field: comma-separated absolute folder or file paths (up to 20 paths, each at most 4096 characters), saved with the profile. A folder entry excludes the folder and everything under it; a file entry excludes exactly that file. Relative paths are rejected at save time with a one-line error, duplicates and trailing slashes are normalized, and malformed saved entries are dropped rather than truncated.
  - Exclusions apply on every rotation path (dry-run previews and live switching) and win over explicitly configured sources: a picture inside an excluded folder — or an explicitly added individual picture that is itself excluded — is never chosen. Excluded folders are pruned during the library scan so they cost nothing at selection time, and the image-library index invalidates exactly once when the exclusion list changes.
  - Symlinks pointing into an excluded folder are excluded as well (both the literal and the resolved path are checked).
  - CLI: `mint-background-switcher exclude-path add <path> | remove <path>... | list [--profile NAME]` (JSON output; adding a duplicate is a no-op, removing a path that is not excluded is a no-op, and relative paths are rejected without mutating the profile).
- Bumped the package version to `0.2.40`.

## [0.2.39] - 2026-11-26

### Added

- **Fade transition** (JBS fade-transition parity; roadmap section 6 "fade transitions"):
  - **Settings → Rotation & Shortcuts → Rotation** gains a **Fade transition (seconds)** field (0–10, default 0 = switch instantly, the historic behavior), saved with the profile.
  - When a value above 0 is saved, each wallpaper switch **crossfades the new picture over the previous one**: the switcher renders a short sequence of blended frames (12 intermediate steps plus the real file), applies them one by one across the configured duration, then applies the real new wallpaper file so the desktop ends with exactly the recorded picture's bytes.
  - The fade source is the previously applied wallpaper. A black screen (night window or manual) is a solid color, not a picture, so a switch that clears a black screen applies instantly, as does the very first switch.
  - The fade runs only on backends that re-read the background on every change (Cinnamon, GNOME, MATE). On Cinnamon the compositor's own background transition is disabled for the duration of the fade so only one crossfade is visible. On any other desktop, in a dry run, or whenever the fade cannot be rendered (the previous file is gone, a frame fails, an unsupported backend), the switch falls back to a plain instant apply — a fade problem can never break the switch, and the recorded wallpaper is always the real new file, never a blend frame.
  - A size mismatch between the old and new wallpaper (for example a monitor layout change between switches) resizes the old picture to the new one's canvas before blending.
  - Values are clamped to 0–10 seconds, and non-numeric input fails the save with a one-line message without touching the saved profile.
- Bumped the package version to `0.2.39`.

## [0.2.38] - 2026-11-25

### Added

- **Cached Picture Browser** (JBS parity; roadmap section 5 "browse recent cached pictures"):
  - The shared web source cache (`<working folder>/web_sources`) can now be browsed read-only. **Settings → Sources → Web picture sources** gains a **Cached Pictures…** button (next to **Reveal**) that opens the browser; the tray menu gains a **Cached Pictures** item, and the CLI gains `cached-pictures [--json] [--limit N]`.
  - The window lists every cached picture newest first with four columns of inline detail: file name, source (the direct image URL, `[feed] <feed URL>` for feed pictures, or "source removed from settings" for orphans left behind when a source was removed from the profile), the file's date, and its size. A header line reports the picture count and the cache folder.
  - Selecting a row enables **Open Picture** (launches the file in the default image application) and **Open Containing Folder** (opens the cache folder in the file manager); **Refresh** re-scans the cache, keeping the selection when the picture survives, and **Close** dismisses the window. Opening is re-validated against disk at launch time, so a picture pruned by a refresh since the list was drawn is reported with a one-line error instead of crashing the window.
  - The browser is read-only: it lists, opens, and reveals cache files but never deletes or prunes them — pruning remains the refresh path's job. Listing is fail-open: a missing, unreadable, or empty cache directory shows a "no cached pictures yet" hint with instructions, and a malformed feed sidecar simply leaves its pictures unlabeled as orphans.
  - `cached-pictures --json` prints the listing as deterministic JSON (`cache_dir`, `count`, `pictures`) without opening a display, so the same data is scriptable headless; `--limit` bounds the listing (clamped to 1–1000, default 200) in every entry point.
  - Pictures whose file name stem matches no configured source across any profile are listed as orphans (their source was removed from the settings and the file has not been pruned yet); direct URL entries take precedence over feed sidecars for the same stem.
- Bumped the package version to `0.2.38`.

## [0.2.37] - 2026-11-24

### Added

- **Topology-change refresh** (JBS monitor-change parity; roadmap section 4 "topology-change refresh"):
  - **Settings → Conditions → Reactions** gains a **Re-apply the current wallpaper when the monitor configuration changes** toggle (on by default), saved with the profile.
  - When a monitor is plugged in, unplugged, moved, or resized, the background loop notices within about half a minute and re-draws the *current* wallpaper for the new layout — using the current wallpaper's own source pictures, so no new picture is ever picked. Monitors that appeared after the current wallpaper was applied reuse the last recorded picture (or picture chunk) so no screen is left empty.
  - The redraw runs the same pipeline as a normal switch (compose, effect, overlays, lock-screen mirror) into the alternating active wallpaper files; it is not a scheduled switch, does not consume the rotate-at-startup skip, and never clears a black screen (a layout change while the desktop is black is only recorded and picked up by the next real switch).
  - If a recorded source picture is no longer on disk (for example a pruned web-source cache file), the already-composed wallpaper file is re-applied instead of failing.
  - Detection failure (for example xrandr unavailable) fails open: the loop keeps running and the last known layout stays recorded.
  - The feature is a per-profile setting, so one profile can stay quiet while another keeps the desktop correct; legacy profiles get the on-by-default behavior.
- Bumped the package version to `0.2.37`.

## [0.2.36] - 2026-11-23

### Added

- **Startup delay** (JBS start-delay parity; roadmap section 4 "startup delay"):
  - **Settings → Rotation & Shortcuts → Rotation** gains a **Startup delay (minutes)** field, saved with the profile.
  - After the background loop starts, the first scheduled wallpaper change is postponed by the configured minutes; subsequent changes keep the normal rotation interval from the first change. A value of 0 (the default, and the behavior of every legacy profile) switches on the normal schedule immediately, exactly as before.
  - The delay composes with the safe-start readiness guard: when the loop is started at login, the first change is still never earlier than one full rotation interval.
  - Values are clamped to 0–720 minutes on load and save; non-numeric input fails the save with a one-line message ("Startup delay must be a number of minutes between 0 and 720.") and does not touch the saved profile.
  - The background loop prints a one-line note naming the delay when it applies.
- Bumped the package version to `0.2.36`.

## [0.2.35] - 2026-11-22

### Changed

- **Non-modal status feedback in Settings** (Settings UI redesign Increment 6, part 1): the Settings window now has a persistent status line above the action footer. Routine outcomes — saving a profile, adding/removing/revealing shared or web sources, per-monitor folder and shuffle outcomes, exporting/importing/resetting settings, working-folder changes, saving the current wallpaper, and update-check results ("up to date", no update installed, no rollback available) — are reported there instead of as pop-up dialogs, so the window stays the active context while you work.
  - Status text is flattened to one line and truncated to 120 characters with an ellipsis.
  - Detail-heavy operation reports (collection results, refresh summaries, hotkey registration reports), the About dialog, close-blocking warnings, and prompts inside the Current Pictures window remain modal dialogs.
  - The Settings window keeps its pinned 944×668 geometry; the status line fits inside the existing layout.
- Bumped the package version to `0.2.35`.

## [0.2.34] - 2026-11-21

### Added

- **Configurable collage image count** (JBS collage-count parity; roadmap section 2):
  - **Settings → Layout & Appearance → Collage** gains a **Pictures per collage** spinbox (2–6, default 5): each screen gets its own collage of that many pictures, saved with the profile.
  - The default 5 keeps the classic asymmetric mosaic exactly; 2 (side-by-side), 3 (top banner plus two bottom cells), 4 (2×2), and 6 (2×3) use deterministic grid layouts that tile the whole panel, so every picture stays visible and uncropped.
  - Legacy configs keep the default of 5; out-of-range saved values are clamped into 2–6 on load; and an invalid spinbox value fails the save with a one-line message instead of a Tcl error.
- Bumped the package version to `0.2.34`.

## [0.2.33] - 2026-11-20

### Added

- **Shuffle monitor assignments** (JBS shuffle-monitor-assignments; the remaining per-monitor control from roadmap section 5):
  - **Settings → Layout & Appearance → Per-monitor folders** gains a **Shuffle Assignments** button: the pending per-monitor folders are redistributed across the assigned screens, each screen keeping its folder count, as a normal pending edit (the **Unsaved** indicator applies; keep the change with **Save Profile** or **Save & Apply Now**).
  - Tray **Shuffle Monitors** item and CLI `mint-background-switcher shuffle-monitor [--dry-run] [--profile NAME]`: the saved profile's per-monitor folders are shuffled, persisted, and a new wallpaper is applied immediately (like a manual switch) so the shuffle is visible; the old → new mapping is reported as a `shuffle` note.
  - A shuffle that lands on the same mapping is reported as unchanged and applies nothing; fewer than two assigned monitors, or a profile that is not in the Per-monitor layout, is rejected with a one-line error (CLI exits 1). Screens without an explicit assignment keep falling back to the profile's shared folders.
- Bumped the package version to `0.2.33`.

## [0.2.32] - 2026-11-19

### Added

- **Safe edit lifecycle** (Settings UI redesign Increment 5) — pending profile edits are now visible and protected until explicitly saved:
  - An **Unsaved** indicator appears on the persistent Profile strip whenever a profile field (interval, mode/layout, source options, overlays, hotkeys, conditions, post-switch command, per-monitor folders, web sources, or no-draw zones) differs from the loaded profile; values that fail validation also count as unsaved.
  - A new **Revert** button in the action footer (next to **Save & Apply Now**) restores the last loaded/saved values for the current profile without writing to disk; it is enabled only while the profile is dirty (and never while a background operation runs).
  - Switching profiles with unsaved changes prompts **Save / Discard / Cancel**: saving writes the pending edits under the profile being left, discarding switches without writing anything, and cancel returns to the current profile while keeping the edits.
  - Closing Settings with unsaved changes prompts the same three options; a failed save keeps Settings open.
  - The emergency **Black Screen** action no longer persists pending edits: it applies the black screen from the saved settings and the unsaved edits remain pending afterwards. **Save & Apply Now** (an explicit save action) and **Register Hotkeys** keep their existing save behavior.
  - **Never Show Again** exclusions are excluded from the dirty state because they are persisted immediately by their own path.
- Bumped the package version to `0.2.32`.

## [0.2.31] - 2026-11-18

### Added

- **Structured source management** (Settings UI redesign Increment 4) — the editable free-text source lists are now read-only row views showing source type, location, scope, and availability, with explicit add, remove, and reveal actions:
  - **Settings → Sources → Shared picture sources**: one row per folder or individual picture with **Type** (Folder / Picture), **Location**, **Scope** (the selected profile), and **Availability** (Available / Missing) columns. **Add folder...**, **Add picture...**, and **Browse hard drives...** add rows, **Remove Selected** deletes the selected row, and **Reveal** opens the source (or its containing folder) in the desktop file manager.
  - **Settings → Sources → Web picture sources**: the URL list is now a read-only row list with **Type** (Image URL / Feed), **Location** (the URL), **Scope**, and **Availability** (N cached / Not cached yet) columns, managed with **Add URL**, **Add feed**, **Remove Selected**, **Refresh Now**, and a new **Reveal** that opens the selected URL in the default web browser. The `[feed] ` line prefix is gone — feeds are kept and displayed by type — while the 20-entry cap, per-URL validation, and refresh behavior are unchanged.
  - **Settings → Layout & Appearance → Per-monitor folders**: the `MONITOR=/path;/path` text box is now a read-only row list with **Screen**, **Folder**, and **Availability** columns (one row per screen-folder assignment), managed with **Add per-monitor folder...**, **Remove per-monitor folder...**, and **Reveal**.
  - Rows render in-memory profile state: the on-disk config schema is unchanged (folders and `MONITOR=path;path` lines save exactly as before), and saving with an empty display list cannot silently wipe a saved source list. Availability checks fail open (missing cache directory reports 0 cached; a missing path reports Missing) and never block editing or saving.
- Bumped the package version to `0.2.31`.

## [0.2.30] - 2026-11-17

### Added

- **Reset to defaults** (the remaining settings-management control from the roadmap, completing JBS's config save/restore/reset trio) — a new **Reset to Defaults...** button under **Settings → Storage → Import / Export / Reset** alongside **Export Settings...** and **Import Settings...**:
  - After a confirmation that names the full replacement, every custom profile is removed and all options go back to their built-in default values as a single new **Default** profile — exactly the profile a fresh `init` creates.
  - The working-folder setting is kept: it points at generated wallpapers and the image-library index, and moving it remains a deliberate Storage operation with its own confirmation. The rotation state file is not touched.
  - The editor refreshes immediately (profile list, active profile, and every field show the factory values), the background loop picks up the reset settings on its next rotation, and a failed reset is reported without touching the settings.
  - CLI: `mint-background-switcher reset-defaults [--dry-run]` — the dry run reports the current profiles and the result without changing anything.
- Bumped the package version to `0.2.30`.

## [0.2.29] - 2026-11-16

### Added

- **Post-switch command** (the remaining scheduling control from the roadmap, inspired by John's Background Switcher's command-after-switch) — a per-profile **Post-switch command** field under **Settings → Rotation & Shortcuts → Rotation**:
  - Enter any single-line command (for example a script that reacts to the new wallpaper). After each new wallpaper is applied — via `next`, **Save & Apply Now**, or the background loop — it runs once, split with `shlex.split` and executed without a shell, with a 30 second timeout.
  - Fail-safe by design: the command can never break the switch. A non-zero exit, a missing executable, a wedged command, or an invalid command line is reported as a `post_switch` note by **Save & Apply Now**, `mint-background-switcher next`, and the background loop; a successful run is silent, and an empty field disables the hook.
  - Never triggered by dry runs, the safe black fallback (no picture applied), Black screen, Previous, or Redraw Current; resuming behaves like a normal switch.
  - Saved values are validated by **Save Profile** (at most 300 characters, one line, balanced quotes), and a malformed saved value is dropped on load so a broken config can never launch an unintended command.
- Bumped the package version to `0.2.29`.

## [0.2.28] - 2026-11-14

### Added

- **Redraw Current** (the remaining "History and current-wallpaper actions" roadmap item) — re-apply the currently active wallpaper without changing anything, from the tray (**Redraw Current** menu item), the CLI (`mint-background-switcher redraw-current [--dry-run] [--profile NAME]`), or a new fifth rebindable Cinnamon hotkey (**Redraw Current**, default `<Primary><Alt>r`, editable under **Settings → Rotation & Shortcuts → Shortcuts** alongside the other hotkeys):
  - Restores a wallpaper the desktop lost or reset: the last applied composed file is activated again on the profile's desktops, and the lock-screen mirror is re-applied when enabled. While a black screen is active, the black screen is re-applied instead (solid-black on supporting desktops, the composed black file elsewhere).
  - It never picks a new picture, never advances the no-repeat rotation or pool position, never touches the per-profile history stack, and never clears a pause or black screen — the only visible effect is that the active wallpaper (or black screen) is on the desktop again.
  - `redraw-current --dry-run` reports the file that would be applied without touching state or desktops (the state file is not rewritten). With no applicable wallpaper (fresh state) or a missing current file, every path reports a one-line error and the CLI exits 1.
  - `register-hotkey --all` now registers all five hotkeys.
- Bumped the package version to `0.2.28`.

## [0.2.27] - 2026-11-13

### Added

- **Previous wallpaper** (one-step-back action from the roadmap's "History and current-wallpaper actions" section) — restore the previously applied wallpaper of the active profile from the tray (**Previous** menu item), the CLI (`mint-background-switcher previous [--dry-run] [--profile NAME]`), or a new fourth rebindable Cinnamon hotkey (**Previous**, default `<Primary><Alt>Left`, editable under **Settings → Rotation & Shortcuts → Shortcuts** alongside the other hotkeys):
  - Every applied switch — and every black screen — copies the composed wallpaper it displaces into a per-profile history of stable snapshots (newest first, capped at 10; the oldest snapshot and its file are dropped when the cap is exceeded). Entries are kept contiguous, so one step back always restores exactly the wallpaper that was applied, effects and overlays included.
  - `previous` walks back one step: the snapshot is materialized into the alternating active slot and applied, the consumed entry leaves the stack, and the remaining snapshots shift down to stay contiguous. Restoring clears a black screen or pause, like a manual switch, and re-applies the lock-screen mirror when enabled.
  - `previous --dry-run` reports the snapshot that would be restored without touching state or snapshot files. With no recorded history (fresh state, or a predecessor with no restorable source images such as a black screen) every path reports a one-line error and the CLI exits 1.
  - Moving the working folder remaps the recorded history (and `last_wallpaper`) to the new location, and `register-hotkey --all` now registers all four hotkeys.
- Bumped the package version to `0.2.27`.

## [0.2.26] - 2026-11-12

### Added

- **RSS/Atom picture feeds** (second keyless provider of the web-sources extension point from v0.2.22, JBS SRC-03..14) — a profile can now point at RSS/Atom feeds whose items carry pictures, alongside direct image URLs:
  - **Settings → Sources → Web picture sources**: new **Add feed** button next to **Add URL**. Feed entries are shown in the same list with a `[feed] ` prefix, count against the same 20-entry cap as direct URLs, and use the same Remove Selected / Refresh now flow with visible success/error feedback.
  - One picture per feed item, in feed order, up to 10 per feed: an image `enclosure` first, then `media:content`, then `media:thumbnail`, then the first `<img>` in the item's content/description (including RSS `content:encoded`). Relative URLs resolve against the feed URL; non-http(s) candidates are dropped.
  - A feed is re-fetched within the same 24-hour refresh window as direct URLs (`Refresh now` forces it): pictures still listed are kept, new ones are downloaded, and pictures the feed no longer lists are pruned through a per-feed sidecar, so removing a feed only ever removes its own pictures.
  - Fail-open as with direct URLs: an unreachable feed, an unparseable document, or a feed with no pictures is reported for that source only and never blocks rotation; previously cached feed pictures keep rotating while the feed is offline.
  - CLI: `mint-background-switcher web-source add <url> --feed` (the existing `remove | list | refresh [--dry-run]` commands work on feed entries by URL).
- Bumped the package version to `0.2.26`.

## [0.2.25] - 2026-11-11

### Added

- **Calendar overlay** (JBS OVR-06, the desktop-overlays backlog sub-item that remained future work after v0.2.23) — a small monthly calendar card drawn on top of the composed wallpaper with today's date highlighted in blue:
  - **Settings → Overlays → Picture information**: new **Show calendar (current month, today highlighted)** checkbox plus a **Position** choice (Bottom right — default —, Bottom left, Top right, Top left). The calendar composes independently of the title / photographer / date lines and honors the same per-profile no-draw zones: if the requested corner is obstructed the card moves to the next clear corner, and a panel fully covered by zones is skipped without breaking rotation.
  - Works with the Shared, Same, Per-monitor, and Span layouts (multi-picture layouts never draw overlays, as before), renders at physical panel resolution so the card stays sharp and proportionally sized on fractional-scale displays, and is reported by **Save & Apply Now**, the background loop, and the CLI via the same `overlays` note (e.g. `calendar drawn on 1 panel`).
  - CLI: `mint-background-switcher overlay-preview <image>` now includes the calendar when the profile has it enabled (and always includes it in the no-overlay fallback mode); `--profile` selects which profile's overlay settings apply.
- Bumped the package version to `0.2.25`.

## [0.2.24] - 2026-11-10

### Changed

- **Two-row Settings tab bar** (backlog #9): the nine settings pages now open from two tab rows instead of one cramped row — top row: **Sources, Layout & Appearance, Overlays, Rotation & Shortcuts**; bottom row: **Conditions, Never Show Again, Public Collections, Storage, Updates & About**. Selecting a tab in either row shows its page and highlights that row while the other row dims; Ctrl+Tab / Ctrl+Shift+Tab cycles pages across both rows. Every tab's behavior, underlined accelerator letters, and the Save & Apply Now flow are unchanged. The fixed 944×668 minimum geometry is preserved: page spacing was compacted (shared-sources and current-wallpaper lists, section padding) so every page fits unclipped at the minimum size under both the default and clam themes.
- Bumped the package version to `0.2.24`.

## [0.2.23] - 2026-11-09

### Added

- **Desktop picture overlays** (JBS OVR-01..OVR-05) — optional picture information drawn on top of the composed wallpaper:
  - **Settings → Overlays** (new page, between Layout & Appearance and Rotation & Shortcuts): per-profile toggles for **Show picture title** (EXIF title, falling back to the file name), **Show photographer** (EXIF artist), and **Show picture date** (EXIF date, falling back to the file date), plus a **No-draw zones** editor (up to 8 zones per profile; whole-desktop or per-monitor; coordinates in pixels with Add zone / Remove selected and visible validation feedback).
  - Overlays compose with every single-picture layout — Shared, Same, Per-monitor, and Span — on top of whatever the selected display fit mode produced; multi-picture layouts (Montage, Collage, Postcard, Polaroid) never draw overlays. Panels are rendered at physical panel resolution, so text stays sharp and proportionally sized on fractional-scale (e.g. 125%) displays.
  - **Fail-open by design**: a zone, missing metadata, or any drawing error skips the affected panel only — rotation always succeeds, and the outcome is reported by **Save & Apply Now**, the background loop, and the CLI (`overlays=` line).
  - CLI for automation: `mint-background-switcher overlay-info <image>` (print title/photographer/date as JSON) and `mint-background-switcher overlay-preview <image> [--out FILE] [--width N] [--height N] [--profile NAME]` (render a standalone preview image of the overlay).

### Changed

- The Settings window now has nine task-based pages (Overlays added); the fixed 944×668 minimum geometry is unchanged.
- Bumped the package version to `0.2.23`.

## [0.2.22] - 2026-11-08

### Added

- **Web picture sources** (JBS SRC-03) — the first non-local picture source and the source-plugin architecture it is built on:
  - **Settings → Sources → Web picture sources**: a per-profile list of direct image URLs (`http`/`https`, one image file per URL, up to 20 per profile) with **Add URL**, **Remove Selected**, and **Refresh now** buttons. Every action gives visible success/error feedback, and the list persists with the profile like every other source setting.
  - Configured URLs are downloaded into `<working folder>/web_sources/` (atomic writes, SHA-256-named files, 64 MiB download cap, 30 s timeout, an identifiable user agent) and then join the rotation pool exactly like local folders — every display mode, per-monitor assignment, effects, and the Never Show Again list all work on them.
  - **Fail-open by design**: an unreachable, oversized, or non-image URL is reported for that source only and never blocks rotation; a previously downloaded copy keeps rotating while the URL is offline. Each URL is re-downloaded at most once every 24 hours; **Refresh now** re-downloads immediately. Cache files for removed URLs are pruned so removed sources stop rotating.
  - CLI for automation: `mint-background-switcher web-source add <url> [--profile NAME]`, `web-source remove <url> [--profile NAME]`, `web-source list [--profile NAME]`, and `web-source refresh [--profile NAME] [--dry-run]` (dry runs report cache state without touching the network). `next` and `Save & Apply Now` now include a `web_sources` status section showing each URL's outcome (`refreshed`, `cached`, `stale-kept`, or `failed`).
  - The source interface (per-profile entry list + shared cache directory) is stable, so later releases can add keyless providers (for example public image search) without touching the rotation pipeline, which only ever sees local folders.

### Changed

- Compacted the Sources settings page spacing (shared-sources list now 3 lines instead of 5) to fit the new Web picture sources section inside the fixed 944×668 settings window.
- Bumped the package version to `0.2.22`.

## [0.2.21] - 2026-11-07

### Fixed

- **Profile switch to an unavailable drive no longer freezes the app.** When a profile's picture collection lives on a drive that is not currently available (a dead network mount, a disconnected share), filesystem calls on that path block in the kernel indefinitely with no error, so the first scan after switching to such a profile froze the settings window and the background loop. Every switch now starts with a bounded reachability probe of the profile's collection folders (5 second deadline, run in a short-lived child process that is abandoned — never waited on — if the mount is wedged):
  - **Settings "Save & Apply Now"** — a switch to a profile with an unresponsive collection is rejected with a warning dialog; the activation is rolled back (in memory and on disk) and the previous profile remains active, so MBS keeps operating exactly as before.
  - **Background loop** — a scheduled switch whose collection is unresponsive is skipped with a log line ("keeping the current wallpaper and retrying on the next tick"); the loop keeps running and picks the switch up automatically once the drive is reachable again.
  - **CLI `next` / `resume`** — report a one-line error and a non-zero exit code instead of hanging.
  - A folder that is merely *missing* (a plain local path that was removed) is intentionally **not** rejected: the established black-fallback / per-monitor fallback behavior is unchanged.

### Changed

- Bumped the package version to `0.2.21`.

## [0.2.20] - 2026-11-07

### Added

- **Settings import / export** (JBS CFG-01), inspired by John's Background Switcher's config save/restore:
  - **Settings → Storage → Import / Export** gains **Export Settings...** and **Import Settings...** buttons with an on-page status line and success/error dialogs.
  - Export writes the complete settings — every profile, shared and per-monitor folders, and all per-profile options — as a versioned JSON document. Exporting onto the live `config.json` is refused, and a config file that was overwritten with an export document by mistake is recovered instead of reset to the defaults.
  - Import restores a previous export (or a saved copy of `config.json`) in one step. The file is fully validated before anything is applied, and a confirmation dialog makes explicit that every profile and setting in this installation will be replaced. Cancelling either dialog leaves the current settings untouched.
  - Imported values apply immediately: the settings editor shows the imported profiles right away, and the background loop picks the imported settings up on its next rotation.
- CLI for automation: `mint-background-switcher export [DESTINATION]` writes the export to a file (or prints the document to stdout when no destination is given), and `mint-background-switcher import SOURCE [--dry-run]` validates a file and — without `--dry-run` — replaces the settings. An invalid file fails with a clear message and leaves the settings byte-for-byte unchanged.

### Changed

- Bumped the package version to `0.2.20`.

## [0.2.19] - 2026-11-06

### Added

- **Rebindable global hotkeys** (JBS CTL-15), inspired by John's Background Switcher's customizable shortcuts: the single fixed black-screen hotkey becomes three per-profile Cinnamon custom hotkeys:
  - **Next** (default `<Primary><Alt>n`) — advance to the next picture immediately, from anywhere.
  - **Pause/Resume** (default `<Primary><Alt>p`) — flips the rotation pause state without switching pictures; on resume the loop applies the next rotation on its normal schedule.
  - **Black screen** (default `<Primary><Alt>b`, the historic fixed binding).
- **Settings → Rotation & Shortcuts → Shortcuts** shows all three bindings as editable fields plus a **Register hotkeys** button that registers (or re-registers) all three Cinnamon custom keybindings in one step, with a success dialog listing the active bindings and an error dialog on failure.
- CLI: `register-hotkey` now accepts `--action next|pause-resume|black-screen` (default stays `black-screen`, the historic behavior) and `--all` to register every hotkey from the saved profile bindings at once; both support `--dry-run`, which prints the exact `gsettings` commands without applying them.
- New `pause-toggle` command flips the pause state (and reports the resulting runtime state) for use from a terminal or a registered hotkey.

### Changed

- Existing profiles without the new fields fall back to the default bindings, and saved bindings are validated (non-empty, at most 64 characters, no control characters) with invalid values replaced by the defaults.
- The managed updater now rebinds every registered hotkey — not only the black-screen hotkey — to the stable launcher after an update.
- Bumped the package version to `0.2.19`.

## [0.2.18] - 2026-11-05

### Added

- Per-profile **Never Show Again (exclusion list)** on a new **Settings → Never Show Again** page, inspired by John's Background Switcher's "do not show again" control (JBS CTL-06):
  - **Never Show Again (current wallpaper)** excludes every source picture of the currently applied wallpaper in one click — multi-picture layouts exclude all of their sources at once — using the sources recorded at the last rotation.
  - The page lists the excluded pictures with a live count; entries are removed individually (**Remove Selected**, multi-select) or all at once (**Clear All...**, with confirmation).
  - The **Current Pictures** dialog gains a **Never Show Again** button for selected entries (multi-select) and marks already-excluded sources with an `[excluded]` suffix.
- Exclusions persist per profile in the config file (bounded to 1000 entries of at most 4096 characters each, de-duplicated) and survive saving or renaming a profile.
- Excluded pictures are skipped on every rotation path (dry-run preview, cached library draws, and per-slot orientation matching); the remaining pool rotates as usual and wraps around without ever resurrecting an excluded picture. If every picture of a profile is excluded, the existing safe black fallback applies instead of an empty wallpaper.
- Added unit coverage for config coercion/round-trip and bounds, add/remove/clear persistence, library draw exclusion with cycle wrap, service-level never-rotates / all-excluded black fallback / recorded-source exclusion, and 944×668 Xvfb Settings visibility, exclude, remove, clear, and save-preservation tests for the new page and dialog.

### Changed

- The Settings window now has eight task-based pages (Never Show Again sits between Conditions and Public Collections); the fixed 944×668 minimum geometry is unchanged and every page still fits it under the default and `clam` themes.
- Bumped the package version to `0.2.18`.

## [0.2.17] - 2026-11-03

### Added

- Per-profile **run conditions** on a new **Settings → Conditions** page, inspired by John's Background Switcher's switching conditions (SW-07..SW-11): each of the five conditions is an independent toggle that pauses *scheduled* background switching while it holds:
  - **Pause scheduled switching while a named process is running** — watch for a process by exact name (Linux process names are limited to 15 characters; longer names are rejected on save).
  - **Pause scheduled switching while running on battery** — laptops only; desktops without a battery are unaffected.
  - **Pause scheduled switching while a remote (VNC) session is active** — detects common VNC/remote-desktop server processes (`x11vnc`, `vncserver`, TigerVNC, TurboVNC, KasmVNC, ...).
  - **Only switch when the session has been idle** — require N seconds of idle time (via `xprintidle`) before a due switch.
  - **Pause scheduled switching while the session is locked or the screensaver is active** — probed through the desktop's screensaver/locker D-Bus service (Cinnamon, GNOME, LightDM).
- Conditions pause the background loop only: **Save & Apply Now**, `mint-background-switcher next`, and resuming from a black screen always apply, and the dry-run preview ignores conditions. While a condition holds the loop retries on a short cadence (at most 60 s), so a clearing condition resumes the schedule without waiting a full interval; the rotate-at-startup skip is not consumed while suppressed, matching the existing pause/black-screen handling. A night-window resume is deferred the same way.
- Every probe fails open: a condition that cannot be detected (no battery, no `xprintidle`, no reachable locker service) never blocks switching.
- The Settings window validates the new controls on save (empty process name while the toggle is on, more than 15 characters, non-numeric or out-of-range idle seconds are rejected with a message box), and the value fields are greyed out while their toggle is off.
- Added unit coverage for every probe and the fail-open rules, config round-trip and coercion, `run_loop` suppression/resume/skip-first/dry-run/night-exit behavior, and 944×668 Xvfb Settings visibility, save, reject, and reload tests for the new Conditions page.

### Changed

- The Settings window now has seven task-based pages (Conditions sits between Rotation & Shortcuts and Public Collections); the fixed 944×668 minimum geometry is unchanged and every page still fits it under the default and `clam` themes.
- Bumped the package version to `0.2.17`.

## [0.2.16] - 2026-11-02

### Added

- Per-profile **Mirror wallpaper to the lock screen** toggle under **Settings → Rotation & Shortcuts → Desktop integration**, inspired by John's Background Switcher's lock/logon-screen overlay: when enabled, the generated wallpaper is also written to the session lock screen on every rotation.
- **GNOME** exposes a per-user lock-screen image (`org.gnome.desktop.screensaver`), so the same generated wallpaper is written there explicitly on each rotation, including the black screen, so the lock screen never shows a stale picture. **Cinnamon** shows the desktop wallpaper on its lock screen by itself, so enabling the toggle there needs no extra write and reports that the lock screen already matches. Other desktops (Mate, XFCE, ...) do not expose a per-user lock-screen image setting; the toggle reports that the lock screen keeps its own image.
- A failed lock-screen write never breaks the desktop wallpaper path: the rotation still completes, and the result carries a short note that **Save & Apply Now**, `mint-background-switcher next`, and the background loop report.
- Added unit coverage for the per-desktop mirror behavior (GNOME schema writes, Cinnamon no-op, unsupported desktops, dry runs, and failure reporting), service-level propagation for rotations, black-screen, and empty-folder fallbacks, config round-trip and coercion, and 944×668 Xvfb Settings visibility plus save/reload tests for the new control.

## [0.2.15] - 2026-11-01

### Added

- Per-profile **Display fit mode** under **Settings → Layout & Appearance → Appearance**, inspired by John's Background Switcher's display modes: choose **Fit with bars**, **Center (border color)**, **Scale to fit**, **Stretch**, **Scale and crop (overscale)**, or **Scale and blur edges**. The mode applies to every fitted panel in Shared, Same, Per-monitor, and Span layouts and to each cell of Montage and Collage layouts.
- **Fit with bars** (the default) keeps the historical behavior exactly: the picture is scaled down only, the whole picture stays visible, and unused space uses the chosen letterbox bar style. **Center** places the unscaled picture on the bar-color background and shows the central region of oversized pictures. **Scale to fit** enlarges small pictures so one edge touches the panel, unlike the bar modes that keep them at native size. **Stretch** fills the panel exactly, distorting the aspect ratio when necessary. **Scale and crop (overscale)** scales to fully cover the panel and center-crops the overflow with no bars and no distortion. **Scale and blur edges** fills unused space with a heavily blurred copy of the picture, like the existing blurred letterbox bar as a first-class mode.
- The **Letterbox bars** control (black, auto, blurred) still chooses the bar style for the bar-based modes; Stretch and Scale and crop ignore it because they leave no unused space.
- Added unit coverage for all six fit modes (pixel-level geometry, distortion checks, bar-style interaction, one-pixel edge cases, and historical byte-identity of the default), config round-trip and coercion, service-level mode propagation to every composer, and 944×668 Xvfb Settings visibility plus save/reload tests for the new control.

### Changed

- Bumped the package version to `0.2.15`.

## [0.2.14] - 2026-10-31

### Added

- Per-profile **Image types** filter under **Settings → Sources → Folder scanning**, inspired by John's Background Switcher's file-type selection: enter comma-separated image types (for example `jpg, png, webp`; a leading dot is accepted and case is ignored) to keep rotation limited to those picture formats. The option is empty by default, which keeps every supported type in rotation, so existing profiles behave exactly as before.
- The filter is part of the scan signature, so changing it refreshes the library index exactly once; it applies to shared, per-monitor, and individually selected pictures, to recursive and flat scans, and to dry-run previews as well as live rotations.
- Settings validates the list on save: unknown types (anything outside `jpg, jpeg, png, webp, bmp, gif, tif, tiff`) are rejected with a message box that names the supported types, and duplicate entries collapse to one.
- Added unit coverage for type normalization and scan filtering (recursive, flat, and explicit-picture roots), config round-trip and coercion, scan-signature stability, and 944×668 Xvfb Settings visibility plus save/reject tests for the new control.

### Changed

- Bumped the package version to `0.2.14`.

## [0.2.13] - 2026-10-30

### Added

- Per-profile **night schedule** under **Settings → Rotation & Shortcuts → Rotation**, inspired by John's Background Switcher's time-of-day switching: enable "Keep the desktop black during a nightly window", pick a start and end time (zero-padded `HH:MM`, for example `22:00` to `06:00`), and the background loop turns every monitor black when the window opens and restores rotation by itself when it ends. Windows may cross midnight, the start minute is included, and the end minute is not.
- Scheduled black screens are tracked separately from the manual black screen: when the night window ends the app resumes on its own, while a manually triggered black screen stays sticky until you resume it (hotkey, `mint-background-switcher resume`, or **Save & Apply Now**).
- The Settings window validates night-window times on save (zero-padded `HH:MM` only, start and end must differ) and reports errors with a message box; the time fields are greyed out while the schedule is off and default to `22:00`–`06:00` for new profiles.
- Dry runs never trigger the scheduled black screen or its automatic resume.
- Added unit coverage for the window math, config round-trip and coercion, the per-tick schedule decision, the `run_loop` enter/hold/resume cycle, manual-black-screen immunity, and 944×668 Xvfb Settings visibility and save/reject tests for the new controls.

### Changed

- Bumped the package version to `0.2.13`.

## [0.2.12] - 2026-10-29

### Added

- Per-profile **Rotate at startup** option under **Settings → Rotation & Shortcuts → Rotation**, inspired by John's Background Switcher's switch-at-startup option: when unchecked, the safe login start-up keeps the current background instead of rotating right after Cinnamon becomes ready, and the normal interval takes over from there. The option is on by default, so existing profiles behave exactly as before.
- Black-screen and pause cycles never consume the skipped first rotation: resuming from privacy mode or an earlier pause still switches on the next cycle, and manual commands (`next`, `resume`, `Save & Apply Now`) are unaffected by the option.
- Added config round-trip, loop-skip, safe-start wiring, and 944×668 Xvfb Settings coverage for the new control.

### Changed

- Bumped the package version to `0.2.12`.

## [0.2.11] - 2026-10-28

### Added

- Per-profile **Show photo captions** options for the Postcard and Polaroid layouts, inspired by John's Background Switcher's captions-on-postcards feature: Postcard photos display their file name (without extension) inside the bottom of the picture, and Polaroid prints display their file name on the bottom border of the frame. Both options default to off, so existing layouts are unchanged.
- Caption text scales to the photo width, very long file names are shortened with an ellipsis, and the text is drawn with a soft outline for readability over any picture. Captions never change placement, stacking, tilt, or the random rotation sequence.
- Exposed both options as checkbuttons under **Settings → Layout & Appearance** next to the existing Postcard and Polaroid tilt controls, with the existing Save Profile success/error feedback.

### Changed

- Bumped the package version to `0.2.11`.

## [0.2.10] - 2026-10-27

### Added

- Per-profile **Match monitor orientation** option inspired by John’s Background Switcher’s monitor-orientation matching: when enabled, single-picture layouts prefer landscape pictures on landscape monitors and portrait pictures on portrait monitors, with the option off by default.
- Exposed it under **Settings → Sources → Folder scanning** next to the other scanning filters, with the existing Save Profile success/error feedback.
- Orientation preferences apply to the Shared, Same, Span, and Per-monitor layouts, to dry-run previews, and to live rotations; multi-picture layouts (Montage, Collage, Postcard, Polaroid) are intentionally left unfiltered. Square pictures fit any monitor, unreadable headers never block rotation, and a monitor whose pool holds no matching picture falls back to whatever remains so rotation never blocks on shape alone.
- Orientation results are cached in the image-library index with file-change invalidation, so warm rotations resolve them from one small table lookup.

### Changed

- Bumped the package version to `0.2.10`.

## [0.2.9] - 2026-10-26

### Added

- Per-profile **Ignore name patterns** filter inspired by John's Background Switcher's wildcard picture ignoring: comma-separated wildcard patterns (for example `thumb*.jpg, banner*.png`) that skip matching picture file names when the library is scanned, with the option empty by default.
- Exposed it under **Settings → Sources → Folder scanning**, with Save Profile error feedback when a pattern is longer than 120 characters or more than 20 patterns are entered.
- Patterns are case-insensitive globs matched against picture file names only; explicitly configured individual pictures stay in rotation even when they match, and editing the patterns refreshes the library index exactly once.

### Changed

- Bumped the package version to `0.2.9`.

## [0.2.8] - 2026-10-25

### Added

- Per-profile **folder-order rotation** inspired by John’s Background Switcher’s in-order playback: when enabled, pictures cycle in folder order and restart from the beginning after the last picture, instead of the random no-repeat order, with the option off by default.
- Exposed it under **Settings → Rotation & Shortcuts → Rotation** next to the interval, with the existing Save Profile success/error feedback.
- Folder order applies to every layout mode, to dry-run previews, and to live rotations; each picture still appears exactly once per cycle.

### Changed

- Bumped the package version to `0.2.8`.

## [0.2.7] - 2026-10-24

### Added

- Per-profile **Ignore hidden files and folders** filter inspired by John’s Background Switcher’s hidden-file handling: pictures and folders whose names start with a dot are excluded from rotation when enabled, with the option off by default.
- Exposed under **Settings → Sources → Folder scanning** next to the recursive and minimum-image-size options.
- Hidden filtering is part of the scan signature, so toggling the option refreshes the library index exactly once. Explicitly configured folders and individual pictures stay in rotation even when their own names start with a dot.

### Changed

- Bumped the package version to `0.2.7`.

## [0.2.6] - 2026-10-23

### Added

- Per-profile **Minimum image size** filter inspired by John’s Background Switcher’s minimum-picture-size option: pictures whose smallest side is smaller than the limit are excluded from rotation, with no limit by default.
- Exposed it under **Settings → Sources → Folder scanning**, with Save Profile error feedback for non-numeric values.
- Header-only dimension checks that read only image headers during library scans, a filter-aware scan signature so changing the limit refreshes the index exactly once, and scan-completeness semantics that treat a filter-emptied folder as scanned instead of rescanning it forever.

### Changed

- Bumped the package version to `0.2.6`.

## [0.2.5] - 2026-10-22

### Added

- Task-based Settings navigation inspired by John’s Background Switcher’s simplified workflow: profile **Sources**, **Layout & Appearance**, and **Rotation & Shortcuts**, followed by application-wide **Public Collections**, **Storage**, and **Updates & About**.
- Explicit profile/application scope labels, selected-profile collection targeting with profile switching locked during active operations, and keyboard traversal across the six pages.
- A forced 944×668 Xvfb check for page order, keyboard navigation, scope labels, moved-control presence, all eight layouts, built-in theme geometry, and complete context/footer visibility.

### Changed

- Moved existing controls into their task pages without changing profile persistence, rendering, collection, storage, update, or apply behavior.
- Bumped the package version to `0.2.5`.

### Fixed

- Storage page working-files row: shortened the row label to "Working directory:" and narrowed the path entry so the whole row fits the minimum 944×668 Settings window under wider font metrics.
- Profile and layout strip: narrowed the profile entry, renamed Rename to Edit, and tightened padding so the strip fits the minimum window width under the clam theme as well.
- Footer action row: shortened "Save Current Wallpaper..." to "Save Wallpaper..." and "View Current Pictures..." to "View Pictures..." so the full row, including the version label, fits the minimum window width under the clam theme.

## [0.2.4] - 2026-10-21

### Added

- One unified **Layout** workspace, inspired by John’s Background Switcher’s single picture-mode workflow, with a plain-language description and only the contextual controls for the pending layout.
- Xvfb-backed 1024×768 coverage for all eight layout selections, profile-driven synchronization, contextual Postcard, Polaroid, and per-monitor controls, and non-mutating page navigation.

### Changed

- Replaced the eight peer layout tabs with one **Layout** page; choosing a layout from the persistent strip opens the synchronized workspace without saving or applying pending edits.
- Bumped the package version to `0.2.4`.

## [0.2.3] - 2026-10-18

### Added

- A persistent Settings context strip above the top-level notebook, keeping Profile, New, Rename, Delete, Layout, and Save Profile visible on all 11 existing pages.
- Xvfb-backed 1024×768 coverage that visits every page, checks the context and footer controls stay mapped and inside the window, verifies all eight Layout values, and proves page navigation does not change the pending layout.

### Changed

- Renamed **Save** to **Save Profile** and **Apply Next Now** to **Save & Apply Now** without changing either callback or action semantics.
- Reflowed the remaining General common settings after moving Layout and bounded the active working-folder path shown in status so long paths cannot hide the footer or make a typed candidate look active.
- Bumped the package version to `0.2.3`.

## [0.2.2] - 2026-08-19

### Added

- An optional per-profile Darken effect, inspired by John’s Background Switcher’s post-processing effects, that applies a fixed 0.85× brightness factor to the completed wallpaper.
- **darken** under **Settings → General → Settings applying to all modes → Effect**, with Save and **Apply Next Now** success/error feedback.
- Exact-pixel, config, source/state safety, black-screen non-regression, and 1024×768 Xvfb-backed Settings coverage for the new effect.

### Changed

- Expanded the per-rotation **random** effect pool from ten to eleven concrete effects by including Darken.
- Bumped the package version to `0.2.2`.

## [0.2.1] - 2026-08-13

### Added

- An optional per-profile Brighten effect, inspired by John’s Background Switcher’s post-processing effects, that applies a fixed 1.15× brightness enhancement to the completed wallpaper.
- **brighten** under **Settings → General → Settings applying to all modes → Effect**, with Save and **Apply Next Now** success/error feedback.
- Exact-pixel, config, source/state safety, black-screen non-regression, and 1024×768 Xvfb-backed Settings coverage for the new effect.

### Changed

- Expanded the per-rotation **random** effect pool from nine to ten concrete effects by including Brighten.
- Bumped the package version to `0.2.1`.

## [0.2.0] - 2026-08-12

### Added

- An optional per-profile Contrast effect, inspired by John’s Background Switcher’s post-processing effects, that applies a fixed 1.25× contrast enhancement to the completed wallpaper.
- **contrast** under **Settings → General → Settings applying to all modes → Effect**, with Save and **Apply Next Now** success/error feedback.
- Exact-pixel, config, source/state safety, black-screen non-regression, and 1024×768 Xvfb-backed Settings coverage for the new effect.

### Changed

- Expanded the per-rotation **random** effect pool from eight to nine concrete effects by including Contrast.
- Bumped the package version to `0.2.0`.

## [0.1.33] - 2026-08-07

### Added

- Ten deterministic, asset-free procedural Postcard surfaces: felt, linen, kraft paper, watercolor paper, slate, plaster, concrete, brushed metal, sandstone, and terrazzo.
- Shared bounded high-DPI noise and material-detail primitives, stable per-style seeds, per-monitor variation, and continuous spanning textures.
- Config round-trip, Settings/Apply, service forwarding, material determinism, distinctness, photo-geometry/RNG isolation, visual, and performance coverage for the complete surface set.

### Changed

- Expanded **Settings → Postcard → Background** from dark and corkboard to twelve choices without changing the accepted corkboard generator, solid dark default, source photos, or bare-photo composition behavior.
- Documented that v0.1.32 and older display the ten new profile values as Dark and replace the new selection with Dark if that profile is saved from an older release.
- Bumped the package version to `0.1.33`.

## [0.1.32] - 2026-08-07

### Added

- A deterministic, procedurally generated cork surface with multi-scale grain plus sparse pores and fibers for the Postcard `corkboard` background.
- Texture and monitor-variation tests, solid-dark non-regression coverage, visual comparison, and high-resolution performance verification.

### Changed

- Replaced the flat corkboard-colored fill without adding a downloaded or bundled photographic texture, while keeping dark backgrounds and bare-photo layout behavior unchanged.
- Bumped the package version to `0.1.32`.

## [0.1.31] - 2026-08-06

### Added

- A per-profile **Background** selector under **Settings → Postcard**, with the existing dark background and a new warm corkboard option behind bare photos.
- Backward-compatible config, exact background-color composition coverage for per-screen and spanning layouts, service wiring, Apply/Save validation, and 1024×768 Xvfb-backed Settings coverage.

### Changed

- Kept `dark` as the default for existing profiles while allowing `corkboard` to be saved and applied independently for each profile.
- Bumped the package version to `0.1.31`.

## [0.1.30] - 2026-08-04

### Added

- An optional per-profile straight-photo setting for Postcard layouts, inspired by John’s Background Switcher, that keeps random placement and stacking while rendering every bare photo without rotation.
- **Randomly tilt photos** under **Settings → Postcard**, enabled by default for backward compatibility; clear it, then choose Save or **Apply Next Now** for visible success/error feedback.
- Backward-compatible config, per-screen and spanning composition, service wiring, and 1024×768 Xvfb-backed Settings coverage for the new option.

### Changed

- Bumped the package version to `0.1.30`.

## [0.1.29] - 2026-08-03

### Added

- A **Collections** Settings tab with user-triggered downloads for NASA Space, NASA Earth from Space, Wikimedia Commons sunsets and insects, and the official NPS Alaska Region import.
- Exact CC0/public-domain Wikimedia filtering, conservative NASA copyright-metadata filtering, trusted HTTPS host allowlists, bounded streaming, image verification, atomic no-overwrite installation, cancellation rollback, duplicate avoidance, and per-file provenance manifests.
- An option to add the downloaded collection folder to the current profile and save, plus links to USDA ARS, Smithsonian Open Access, and National Park Service sources requiring manual access or personal API keys.
- Fixture-backed downloader safety tests, live-provider verification, cancellable non-daemon Settings worker coverage, and 1024×768 Xvfb layout checks.

### Changed

- Bumped the package version to `0.1.29`.

## [0.1.28] - 2026-08-02

### Added

- A local blurred-edge letterbox fill, inspired by John’s Background Switcher, that places a scaled, softened copy behind the complete uncropped picture instead of using solid bars.
- **blurred** under **Settings → General → Settings applying to all modes → Letterbox bars**, with an explanatory label plus Save and **Apply Next Now** success/error feedback.
- Deterministic composition, source/state safety, black-screen non-regression, config, service, and 1024×768 Xvfb-backed Settings coverage for the new fill.

### Changed

- Bumped the package version to `0.1.28`.

## [0.1.27] - 2026-08-01

### Added

- An optional per-profile straight-print option for Polaroid layouts, inspired by John’s Background Switcher, that keeps random placement and stacking while rendering every print without rotation.
- **Randomly tilt prints** under **Settings → Polaroid**, enabled by default for backward compatibility; clear it, then choose Save or **Apply Next Now** for visible success/error feedback.
- Backward-compatible config, per-screen and spanning composition, service wiring, and 1024×768 Xvfb-backed Settings coverage for the new option.

### Changed

- Bumped the package version to `0.1.27`.

## [0.1.26] - 2026-07-31

### Added

- Individual local picture sources, inspired by John’s Background Switcher, alongside existing recursive source folders.
- **Add picture...** under **Settings → General → Shared picture sources**, with supported-file validation plus visible added, duplicate, and error feedback before Save and **Apply Next Now**.
- Individual-file discovery/index coverage and Xvfb-backed Settings visibility and persistence coverage.

### Changed

- Bumped the package version to `0.1.26`.

## [0.1.25] - 2026-07-30

### Added

- A per-profile Random effect, inspired by John’s Background Switcher, that independently chooses one existing concrete wallpaper effect for each successful rotation.
- **random** under **Settings → General → Settings applying to all modes → Effect**, with Save and **Apply Next Now** success/error feedback.
- Deterministic effect-selection, source-safety, dry-run/state-safety, and Xvfb-backed Settings coverage for the new option.

### Changed

- Bumped the package version to `0.1.25`.

## [0.1.24] - 2026-07-29

### Added

- An optional per-profile Saturate effect, inspired by John’s Background Switcher, that boosts the complete generated wallpaper to 1.5× color intensity while preserving neutral tones.
- **saturate** under **Settings → General → Settings applying to all modes → Effect**, with Save and **Apply Next Now** success/error feedback.
- Exact-pixel, source-safety, dry-run/state-safety, black-screen, and Xvfb-backed Settings coverage for the new effect.

### Changed

- Bumped the package version to `0.1.24`.

## [0.1.23] - 2026-07-28

### Added

- Per-profile Postcard controls for 1–100 photos, Small-to-Large size, and optional spanning across all screens, matching Polaroid count and placement behavior.

### Changed

- Postcard mode now displays bare native-aspect photos in randomized positions, tilt, overlap, and stacking order on the Polaroid dark background, with no generated white frames or pins.
- Postcard Span uses one combined virtual-desktop layout so photos may cross monitor seams or be clipped by the outer desktop edge.
- Bumped the package version to `0.1.23`.

## [0.1.22] - 2026-07-28

### Added

- A per-profile **Span across all screens** Polaroid option that composes one virtual-desktop layout, allowing prints to cross monitor boundaries and be clipped by the outer desktop edge.

### Changed

- Increased the Polaroid photo-count maximum from 20 to 100. The count remains per screen normally and becomes the total across the combined desktop when Span is enabled.
- Enlarged the Polaroid size-slider handle for easier grabbing.
- Bumped the package version to `0.1.22`.

## [0.1.21] - 2026-07-28

### Added

- **Open Containing Folder** under **Settings → View Current Pictures...**, inspired by John’s Background Switcher, for opening the selected current source's resolved parent in the desktop file manager.
- Responsive background launching plus visible success, missing-source, unavailable-opener, and nonzero launch-error feedback in the Current Pictures window.
- Fixed-argument opener tests and Xvfb-backed Settings coverage for button visibility, selected-source behavior, success, and errors.

### Changed

- Bumped the package version to `0.1.21`.

### Security

- Settings revalidates the selected source as an existing regular file immediately before opening its folder and invokes `xdg-open` with a fixed argument vector and no shell.

## [0.1.20] - 2026-07-27

### Added

- A tabbed Settings layout with General, one tab for every wallpaper mode, and About & Updates; the active mode remains an explicit General setting.
- Per-profile Polaroid controls for 1–20 photos per screen and a continuous Small-to-Large size slider, with existing profiles defaulting to four medium prints.

### Changed

- Polaroid prints now preserve each source image's native aspect ratio without inserted letterbox bars, fit the white frame snugly to the photo, and randomize fully visible coordinates, tilt, overlap, and stacking order for every render.
- Shared image-source folders now live under General, per-monitor assignments live under Per-monitor, and update/rollback controls live under About & Updates.
- Bumped the package version to `0.1.20`.

## [0.1.19] - 2026-07-27

### Fixed

- Managed updates now restart active tray, safe-start, or background-loop processes through the newly activated launcher so scheduled rotations immediately recognize newly added wallpaper modes.

### Changed

- Bumped the package version to `0.1.19`.

## [0.1.18] - 2026-07-27

### Added

- A local `collage` mode inspired by John’s Background Switcher, arranging five uncropped photos per monitor in a deterministic asymmetric mosaic.
- **collage** under **Settings → Profile settings → Mode**, with Save, **Apply Next Now** success/error, and explicit safe-black-fallback feedback.
- Deterministic composition, source-edge preservation, bounded malformed/oversized-image fallback, dry-run/source/state safety, no-repeat selection, black-screen non-regression, and Xvfb-backed Settings/About coverage.

### Changed

- Bumped the package version to `0.1.18`.

## [0.1.17] - 2026-07-26

### Added

- A local `polaroid` mode inspired by John’s Background Switcher, arranging four uncropped photos per monitor as individually tilted, bottom-heavy white prints on a dark background.
- **polaroid** under **Settings → Profile settings → Mode**, with Save, **Apply Next Now** success/error, and explicit safe-black-fallback feedback.
- Deterministic composition, source-edge preservation, malformed-image fallback, dry-run/source/state safety, no-repeat selection, black-screen non-regression, and Xvfb-backed Settings/About coverage.

### Changed

- Bumped the package version to `0.1.17`.

## [0.1.16] - 2026-07-25

### Added

- **View Current Pictures...** in Settings, inspired by John’s Background Switcher, for listing every unique original image used in the current wallpaper and opening a selected source in the default desktop application.
- Clear no-picture, successful-launch, missing-file, unavailable-opener, and nonzero launch-error feedback without changing the wallpaper, rotation state, or source files; an open dialog refreshes when revisited and revalidates the current sources before launching one.
- Read-only source-list service coverage plus an Xvfb-backed Settings test for button, dialog, refresh, list, version, asynchronous open-success, and open-error visibility.

### Changed

- Bumped the package version to `0.1.16`.

### Security

- Selected sources must still be regular files, and Settings launches `xdg-open` with a fixed argument vector and no shell.

## [0.1.15] - 2026-07-24

### Added

- An optional half-color desaturation effect inspired by John’s Background Switcher, applied to the complete generated wallpaper in every layout mode.
- **desaturate** under **Settings → Profile settings → Effect**, with Save and **Apply Next Now** success/error feedback.
- Exact-pixel, dry-run/source-safety, black-screen, and Xvfb-backed Settings coverage for the new effect.

### Changed

- Bumped the package version to `0.1.15`.

## [0.1.14] - 2026-07-23

### Added

- An optional inverted-colors effect inspired by John’s Background Switcher, applied to the complete generated wallpaper in every layout mode.
- **invert** under **Settings → Profile settings → Effect**, with Save and **Apply Next Now** success/error feedback.
- Exact-pixel, dry-run/source-safety, black-screen/fallback, and Xvfb-backed Settings coverage for the new effect.

### Changed

- Bumped the package version to `0.1.14`.

## [0.1.13] - 2026-07-22

### Added

- A persistent SQLite image-library index and database-backed no-repeat pools for responsive rotation with tens of thousands of local images.
- **Working files** controls in Settings to browse for, explicitly create, validate, and activate a dedicated folder for generated wallpapers and the image-library index.
- Verified, cancellable working-folder migration that serializes with rotations, revalidates concurrent profile changes, stages managed files, rejects collisions, updates the active wallpaper path, switches configuration only after successful copy, and retains the previous files for recovery.
- Ownership markers and actionable validation for foreign/nonempty folders, source-folder overlap, nested working folders, symbolic-link hazards, unavailable volumes, permissions, and file collisions.

### Changed

- Bumped the package version to `0.1.13`.
- Tray rotations and Settings **Apply Next Now** / **Black Screen** actions now run in non-daemon background workers; repeated tray **Next** requests coalesce and Settings opens in its own process instead of sharing GTK's event loop.
- Image discovery is cached for five minutes between refreshes, expensive scans are transactional and cancellable, no-repeat pools refill near-linearly once per cycle and use bounded draws between refills, and postcard/montage choices are drawn in one batch.
- Pillow validation uses lightweight `verify()` before the single composition decode instead of loading selected postcard images twice.
- Legacy path-heavy no-repeat lists are removed from `state.json`; profiles, runtime state, startup logs, updater installations, autostart entries, hotkeys, and source folders remain in their established locations.
- Rescue now recognizes and backs up a marker-validated custom working folder without touching source-image folders.

### Security

- A configured custom working folder never silently falls back to the default cache when unavailable.
- Working-folder migration copies only recognized generated PNGs and image-index files, verifies SHA-256 content before activation, never overwrites destination files, and never deletes the old files.
- Source-image directories remain read-only inputs; MBS creates no persistent source thumbnails or resized source copies.

## [0.1.12] - 2026-07-21

### Added

- **Check for Updates...** in Settings for user-triggered stable-release checks, current/new version confirmation, first-time managed-install setup, responsive background work, and clear failure feedback.
- **Roll Back...** in Settings when a previous valid managed release exists.
- Explicit Settings status for an active managed version, a managed version awaiting restart, or an unmanaged copy.
- Versioned per-user installations under `~/.local/share/mint-background-switcher/versions/`, an atomic `current` link, and a stable `~/.local/bin/mint-background-switcher` launcher.
- Install receipts containing the release version, commit, timestamp, and downloaded archive SHA-256 digest.

### Changed

- Bumped the package version to `0.1.12`.
- Added `tomli` on Python 3.10 so release metadata validation remains compatible with every supported Python version.
- Managed updates preserve safe-start/tray autostart mode and delay, rebind an existing black-screen hotkey to the stable launcher, and leave profiles, state, cache, source checkouts, and system-package-managed files untouched.
- Settings now warns that restarting into an activated version discards unsaved profile edits and explains that an already-running tray changes version only after restart or next login.
- Settings keeps update workers alive and blocks Close/window-manager shutdown until active check, install, or rollback work finishes.

### Security

- Release checks accept only stable semantic-version tags from the public repository, peel annotated tags to commits, pin archive downloads to the resolved commit, reject rewrites against any retained installation of the same version, and recheck the tag after download and immediately before activation.
- Source downloads require trusted GitHub/codeload HTTPS hosts and bounded response sizes; raw and canonical tar paths, duplicate extraction destinations, member types, expanded size, package name, metadata version, and runtime version are validated before installation. The confirmed pip phase may use the configured Python package index for declared build/runtime dependencies.
- Managed installs use a nonblocking update lock, build directly at an unreferenced permanent version path so venv shebangs remain valid, probe the staged command and runtime, and atomically activate only the `current` link.
- Failed installs and activation failures preserve or restore the working active version, stable launcher, and autostart files. Normal installation rejects downgrades and same-version tag rewrites; intentional downgrades use the explicit rollback path.

## [0.1.11] - 2026-07-21

### Added

- A local postcard mode inspired by John’s Background Switcher, arranging four uncropped photos in angled white frames with pushpins on a corkboard-colored background for each monitor.
- **postcard** under **Settings → Profile settings → Mode**, with Save and **Apply Next Now** success/error feedback.
- An Xvfb-backed Settings test that verifies the postcard control is present, visible, saveable, and immediately applicable in a real Tk window.

### Changed

- Bumped the package version to `0.1.11`.

## [0.1.10] - 2026-07-20

### Added

- A local 2x2 montage mode inspired by John’s Background Switcher, using four fitted, uncropped images per monitor from the profile's shared folders.
- **montage** under **Settings → Profile settings → Mode**, with Save and **Apply Next Now** success/error feedback.
- An Xvfb-backed Settings test that verifies the montage control is present, visible, saveable, and immediately applicable in a real Tk window.

### Changed

- Bumped the package version to `0.1.10`.

## [0.1.9] - 2026-07-19

### Added

- An optional three-month calendar overlay showing the previous, current, and next months with today highlighted, inspired by John’s Background Switcher and available under **Settings → Profile settings → Effect → calendar** with Save and **Apply Next Now** success/error feedback.
- An Xvfb-backed Settings test that verifies the calendar control is present, visible, and saveable in a real Tk window.

### Changed

- Bumped the package version to `0.1.9`.

## [0.1.8] - 2026-07-18

### Added

- An optional vignette effect that gently darkens the edges of the complete generated wallpaper, available under **Settings → Profile settings → Effect → vignette** with Save and **Apply Next Now** success/error feedback.
- An Xvfb-backed Settings test that verifies the vignette control is present and visible in a real Tk window.

### Changed

- Bumped the package version to `0.1.8`.
- Raised the minimum Pillow version to 9.1 to match the image-resampling API used by wallpaper composition and effects.

## [0.1.7] - 2026-07-15

### Added

- An optional soft-focus blur effect for the complete generated wallpaper, available under **Settings → Profile settings → Effect → blur** with the existing Save and **Apply Next Now** feedback.
- An Xvfb-backed Settings test that verifies the blur control is present and visible in a real Tk window.

### Changed

- Bumped the package version to `0.1.7`.

## [0.1.6] - 2026-07-14

### Added

- **Save Current Wallpaper...** in Settings, backed by the same atomic snapshot service as the `save-current` CLI command and explicit confirmation before replacing an existing file.
- A visible installed-version label and versioned Settings window title.
- An **About** dialog with the installed version, project description, MIT license, and repository URL.

### Changed

- Bumped the package version to `0.1.6`.

## [0.1.5] - 2026-07-13

### Added

- Optional automatic letterbox-bar colors derived from each source image's average color, configurable per profile in the settings editor.

### Changed

- Bumped the package version to `0.1.5`.

## [0.1.4] - 2026-07-12

### Added

- Optional sepia post-processing for every wallpaper mode, configurable per profile in the settings editor.

### Changed

- Bumped the package version to `0.1.4`.

## [0.1.3] - 2026-07-11

### Added

- Optional grayscale post-processing for every wallpaper mode, configurable per profile in the settings editor.

### Changed

- Bumped the package version to `0.1.3`.

## [0.1.2] - 2026-07-10

### Added

- `save-current` command for copying the current generated multi-monitor background to a PNG file without advancing the rotation.

### Changed

- Bumped the package version to `0.1.2`.
- `save-current` now requires an explicit `.png` file path, stages a stable snapshot under the shared wallpaper-state lock, installs it atomically without following destination symbolic links, preserves existing file permissions while new files honor the caller's umask, and does not delay the immediate solid-black privacy action.

## [0.1.1] - 2026-07-09

### Added

- `same` wallpaper mode, which picks one shared image and fits it independently on every monitor.
- `mint-background-switcher --version` for reporting the installed package version.

### Changed

- Bumped the package version to `0.1.1`.
- Enlarged and centered the settings window so the profile/settings panels are visible without manual resizing on normal desktop resolutions.
- Added monitor-aware centering so the settings window does not open split across a multi-monitor seam.
- Added a minimum settings-window size that adapts down for 1024x768-class screens instead of opening with clipped controls.

## [0.1.0] - 2026-07-06

### Added

- Local-folder wallpaper rotation for Linux Mint/Cinnamon.
- Shared, per-monitor, and spanned wallpaper modes.
- Fit-with-black-bars composition that preserves the whole source image.
- No-repeat random pools persisted across rotations.
- Fractional-scale-aware monitor detection for common Cinnamon scale factors.
- Tk settings editor with named profiles, profile rename, shared folders, and per-monitor folder assignment/removal.
- Optional AppIndicator tray menu with theme-friendly symbolic icon selection.
- Safe login startup mode with readiness checks, deferred first rotation, startup logging, and stuck-start guard.
- Built-in rescue command for disabling startup and resetting Cinnamon wallpaper/session settings from a TTY.
- Black-screen/privacy mode and optional Cinnamon hotkey registration.
- Automated test suite and GitHub Actions CI.
