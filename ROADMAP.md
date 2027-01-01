# Mint Background Switcher Roadmap

This roadmap turns the John’s Background Switcher 6.1 parity audit into an implementation order for Mint Background Switcher. It is ordered by user value and dependency, not by raw feature count.

## Product principles

- Local-first and usable without an account or cloud service.
- Keep every foreground picture visible by default: the default display fit mode (fit with bars) never fill-crops or distorts; stretch and scale-and-crop exist only as opt-in per-profile modes chosen in `0.2.15`.
- Preserve deterministic per-monitor source assignment and database-backed no-repeat rotation.
- Treat source folders and files as read-only.
- Keep privacy mode, recovery, state writes, updates, and downloads fail-safe.
- Make ordinary workflows discoverable in Settings before adding more CLI-only controls.
- Prefer a shared provider/cache/provenance architecture over one-off integrations.

## Implementation order

### 1. Settings UI redesign — active

Before `0.2.3`, the Settings window exposed most features through navigation that reflected implementation history rather than user tasks: Profile context and Save were limited to General, while the selected layout was separate from the layout tab being viewed. Increment 1 made Profile, Layout, and Save persistent; Increment 2 replaced the eight peer layout tabs with one synchronized Layout workspace; Increment 3 grouped the remaining controls into profile tasks and application tasks.

**Status:** Increments 1–3 are complete in `0.2.3` through `0.2.5`; Increment 4 is complete in `0.2.31`; Increment 5 is complete in `0.2.32`; Increment 6 is in progress — part 1 (nonmodal status feedback) shipped in `0.2.35`, focus-independent `Ctrl+Tab` page switching with per-page Tab-traversal coverage shipped in `0.2.64`, bounded status text (long paths, file names, and profile names no longer resize the window) shipped in `0.2.65`, meaningful screen-reader labels for every Settings input shipped in `0.2.66`, and the representative-resolution and multi-monitor seam smokes shipped in `0.2.68`, with the final screenshot inspection next.

Implement the redesign in small, testable increments:

1. **Persistent editing context and clearer actions — complete in `0.2.3`** — Profile, profile management, Layout, and Save Profile now remain above the page tabs; Apply Next Now is now Save & Apply Now. Existing behavior and all 11 pages are preserved.
2. **Unified Layout workspace — complete in `0.2.4`** — the eight peer layout tabs are now one Layout page. Selecting a layout opens its plain-language description and the relevant Postcard, Polaroid, or per-monitor controls, so the visible workspace and pending selection cannot disagree.
3. **Task-based navigation — complete in `0.2.5`** — profile controls now live under Sources, Layout & Appearance, and Rotation & Shortcuts; application controls live under Public Collections, Storage, and Updates & About. Scope labels name the selected profile or shared application scope, and keyboard traversal covers all six pages.
4. **Structured source management — complete in `0.2.31`** — source lists are read-only rows showing source type, location, scope, and availability, with explicit Add, Remove, and Reveal actions.
5. **Safe edit lifecycle — complete in `0.2.32`** — an Unsaved indicator, a Revert button, and save/discard/cancel protection when switching profiles or closing; emergency Black Screen applies from the saved settings without persisting unrelated pending edits.
6. **Responsive and accessible polish — in progress** — improve labels, keyboard traversal, focus, nonmodal status feedback, screen-reader meaning, and 1024×768 behavior. Nonmodal status feedback (the persistent Settings status line) shipped in `0.2.35`; `Ctrl+Tab` / `Ctrl+Shift+Tab` page switching from any focused control, plus per-page Tab-traversal coverage that the focus cycle reaches every enabled control, shipped in `0.2.64`; bounded status text — long paths, downloaded file names, and profile names elide in place so the Settings window's requested size stays inside its pinned geometry on 1024×768 screens — shipped in `0.2.65`; meaningful widget labels — every Settings input (all nine pages, all eight layout panels, the profile strip, the footer, and the five web-source search dialogs) now has a label a screen reader announces, enforced by a widget-tree regression — shipped in `0.2.66`; representative-resolution and multi-monitor seam smokes — the live Settings window is verified on dedicated Xvfb desktops at 2560×1440, 1366×768, 1280×720, and 1024×768 (inside the screen's usable area, minimum size respected, chrome visible) and on a dual-monitor virtual desktop where it opens entirely on the pointer's monitor without crossing the seam — shipped in `0.2.68`. Remaining: final screenshot inspection.

UI work must preserve all profile/config fields, callbacks, update safety, source immutability, and wallpaper rendering behavior. Every increment requires focused Tk/Xvfb coverage and the full suite.

### 2. Reliability before feature breadth

1. Skip and transactionally discard corrupt or unreadable images in every rendering mode rather than aborting a rotation. Shipped in `0.2.59`: a source that stops decoding mid-composition (corrupt bytes, truncated file, or a Pillow decompression-bomb guard) is skipped and transactionally discarded from the rotation pool, and the switch re-draws from the remaining sources — in span, montage, same, shared, and per-monitor modes (collage, postcard, and polaroid already had it). The offending file is never modified or deleted; when every source in the pool is undecodable the switch falls back to the safe non-sticky black wallpaper, and in per-monitor mode a monitor whose pool drains keeps the whole switch on that same fallback instead of applying a partial picture.
2. Make safe-start fail when `xrandr` or monitor discovery fails instead of reporting false readiness. Shipped in `0.2.57`: the safe-start readiness check uses strict monitor detection — a missing or failing `xrandr`, or a report with zero connected monitors, keeps startup not-ready with the concrete reason logged, while dry runs, the CLI, diagnostics, and the Settings window keep the headless virtual-panel fallback.
3. Add real Linux Mint acceptance coverage for monitor hotplug, fractional scaling, Cinnamon application, tray behavior, privacy transitions, suspend/resume, and long-running schedules.

### 3. Online-source foundation

Build one provider contract for identity, configuration, authentication, paging, rate limits, retries, local caching, durable IDs, deduplication, attribution, provenance, and source navigation.

Initial provider order:

1. RSS, Media RSS, and direct-image URLs.
2. Immich.
3. Pexels, Pixabay, Unsplash, and Wallhaven.
4. Dropbox, OneDrive, and SmugMug.
5. Last.fm and Vladstudio only if their value justifies their maintenance burden.

Migrate the existing NASA and Wikimedia collection downloaders onto the shared provider/provenance foundation where practical.

### 4. Source, filtering, and scheduling controls

- Independent source-set add, edit, enable, disable, and cross-source mixing. Temporary disable/enable shipped in `0.2.43`: the shared source rows on Settings → Sources gain **Disable** / **Enable** buttons (and CLI `source disable|enable|list`), a disabled source stays in the profile's list but is skipped by every rotation path, and a monitor whose explicit assignment is entirely disabled falls back to the enabled shared sources; add/edit/cross-source mixing of independent source sets remains future work.
- Ignored folders, path exclusions, and temporary-unavailability handling. Path exclusions shipped in `0.2.40` as a per-profile **Excluded paths** field under Settings → Sources → Folder scanning (comma-separated absolute folders/files, up to 20 paths) plus CLI `exclude-path add|remove|list`: a folder entry excludes the folder and everything under it, a file entry excludes exactly that file, relative entries are rejected at save time, and an exclusion wins over an explicitly configured source. Temporary-unavailability handling shipped in `0.2.56`: a source that is missing or unreadable when a switch happens (pulled drive, unmounted share) is reported in one line — the Save & Apply Now dialog in Settings, `next` output, and the background loop log — while rotation continues on the remaining sources (or the safe black fallback when none remain); `source list` reports each source's `available` state, the diagnostics report lists per-profile unavailable sources, and the Sources help topic explains where to look. Disabled sources are intentionally offline and never reported. Orientation matching shipped in `0.2.10` as a per-profile selection preference; minimum dimensions (smallest side) shipped in `0.2.6`, hidden files/folders (dot names) in `0.2.7`, and filename pattern exclusions in `0.2.9` as per-profile Settings filters; optional folder-order rotation shipped in `0.2.8` as a per-profile rotation mode.
- Broader intervals, switch at startup, startup delay, and topology-change refresh. Broader intervals shipped in `0.2.67`: the Rotation & Shortcuts interval field accepts 0.1 to 525600 minutes (about 6 seconds to a year) — long multi-day and yearly schedules rotate on the background loop like any normal interval; out-of-range values clamp to the nearest bound at save time, non-numeric input (including `nan`/`inf`) fails the save with a one-line error without touching the saved profile, and the config loader applies the same bounds to every saved value. Switch-at-startup shipped in `0.2.12` as a per-profile Rotate-at-startup toggle under Rotation & Shortcuts. Startup delay shipped in `0.2.36` as a per-profile **Startup delay (minutes)** field under Rotation & Shortcuts → Rotation: it postpones the first scheduled wallpaper change after the background loop starts by a user-set number of minutes (0 = switch on the normal schedule), composing with the safe-start readiness guard and the rotation interval. Topology-change refresh shipped in `0.2.37` as a per-profile toggle under Settings → Conditions → Reactions (on by default): when the connected monitor layout changes, the background loop re-applies the current wallpaper — from its own source pictures — for the new layout within about half a minute, without picking a new picture or clearing a black screen.
- Optional suppression while locked, on battery, not idle, or while selected applications are running. Rich run-conditions shipped in `0.2.17` as five per-profile toggles on the Settings → Conditions page (named process, battery, remote/VNC session, idle-only, locked/screensaver), pausing scheduled switching only and failing open when a condition cannot be detected.
- Optional post-switch command hook. Shipped in 0.2.29 as a per-profile single-line command (split with `shlex.split`, no shell, 30 second timeout) under Settings → Rotation & Shortcuts → Rotation; failures surface as a `post_switch` note and never break the switch.

### 5. History and current-wallpaper actions

- Never Show Again exclusions, including one image in a composite. Shipped in `0.2.18`: whole-current-wallpaper one-click exclusion plus the **Never Show Again** button on the Current Pictures dialog for selected entries (multi-select), which also covers excluding a single image inside a multi-picture layout.
- Previous and redraw-current actions. Previous shipped in `0.2.27` as a per-profile 10-step history with tray, CLI, and hotkey access; redraw-current shipped in `0.2.28` as a re-apply-the-active-wallpaper action with tray, CLI, and hotkey access.
- Shuffle current monitor assignments. Shipped in `0.2.33` as the **Shuffle Assignments** button on the Layout & Appearance per-monitor section (a pending edit kept with Save Profile / Save & Apply Now), the tray **Shuffle Monitors** item, and `shuffle-monitor [--dry-run]`: per-monitor folders are redistributed across the assigned screens (each keeps its folder count), and a live action persists the new assignment and applies a new wallpaper immediately. Clear background remains future work (the emergency Black screen is the current closest equivalent).
- Browse recent cached pictures and navigate to their original sources. Shipped in `0.2.38` as the **Cached Pictures…** button on the Settings → Sources web picture source row, the tray **Cached Pictures** item, and `cached-pictures [--json] [--limit N]`: a read-only browser over `<working folder>/web_sources` that lists every cached picture newest first with file name, source (direct URL, `[feed] <feed URL>`, or orphan when the source was removed from the settings), date, and size, and can open a picture or its containing folder; it never deletes or prunes cache files.
- Configurable global shortcuts and manual Next while automatic switching is paused.

### 6. Presentation depth

- Configurable collage image count. Shipped in `0.2.34` as the **Pictures per collage** spinbox (2–6, default 5) on the Layout & Appearance collage section, saved per profile; the default 5 keeps the classic asymmetric mosaic exactly while 2, 3, 4, and 6 use deterministic grids that tile the whole panel. Extended in `0.2.42` (JBS 6.2 "photo collages with up to 40 photos" parity): the range is now 2–40, and every count above 6 uses a deterministic full-row grid (full-width rows of equal cells, remainder cells on the last row) that still tiles the whole panel exactly.
- Richer pile size, spacing, overlap, rotation, and backdrop controls. Pile size (Polaroid prints 1–100 per screen, 0–200% size) shipped with the Polaroid layout; random rotation shipped with it as the **Randomly tilt prints** toggle; backdrop controls shipped in `0.2.47` as the **Background** menu on the Layout & Appearance Polaroid section (the same twelve Postcard backgrounds, dark by default); explicit **Minimum spacing** and **Maximum overlap** controls shipped in `0.2.49` on the same section (per-profile, both per-screen and span layouts, fail-open placement when no spot fits both limits).
- Optional title, photographer, and date overlays.
- No-draw zones, one- and three-month calendar choices, and fade transitions. No-draw zones shipped in `0.2.23` (per-profile rectangles the overlay panel never draws inside). One- and three-month calendar choices shipped in `0.2.58`: the calendar overlay gains a **View** choice (One month — current month, the default — or Three months — previous, current, and next, like JBS's one-/three-month calendar) beside the existing Position choice on Settings → Overlays → Picture information; the three-month block lays out as a row of cards (a column in narrow panels) with today highlighted in the current month only, and `overlay-preview` honors the choice per profile. Fade transitions shipped in `0.2.39` as a per-profile **Fade transition (seconds)** field (0–10, default 0 = instant) under Settings → Rotation & Shortcuts → Rotation: each switch crossfades the new wallpaper over the previous one using switcher-rendered blend frames on Cinnamon/GNOME/MATE, falling back to an instant apply whenever a fade is impossible — a black screen is never a fade source.
- Selected-monitor-only rendering, monitor assignment shuffle, and orientation matching.

### 7. Administration and optional parity

- Settings import/export shipped in `0.2.20` as **Settings → Storage → Import / Export** (export every profile, folder, and per-profile option to a versioned JSON file; import validates first and applies after a confirmation). Reset to defaults shipped in `0.2.30` as **Reset to Defaults...** on the same page (plus `reset-defaults [--dry-run]` CLI): every profile is replaced by the factory default profile with every option at its default value, while the working-folder setting is kept and the rotation state is untouched.
- First-run guidance, integrated help, and diagnostics. Cache controls shipped in `0.2.41`: the cached picture browser shows the cache's total on-disk size and a **Clear Cache…** button (confirmation dialog, background-thread clear) that removes only cache-owned files — the 20-hex cache images, `.images.json` feed records, and `.part` interrupted-download temp files — while keeping the cache folder, subdirectories, and foreign files untouched; `cache info` and `cache clear [--dry-run]` give scripts machine-readable statistics and the same ownership-safe clear. Integrated help and first-run guidance shipped in `0.2.51`: **Settings → Updates & About → Show Help...** opens a help window with twelve topics (context-sensitive to the viewed page), the same text is available as `mint-background-switcher help [topic]`, and machines without a saved config get a one-time welcome hint in the Settings status line plus a tray **First time? Open Settings...** item that disappears after the first Settings session. Diagnostics shipped in `0.2.52`: **Settings → Updates & About → Generate Diagnostics...** (or `mint-background-switcher diagnostics [--json] [--output FILE]`) produces a read-only, fail-open report about the installation — desktop, live monitors, installation files, working directory and free space, runtime state, per-profile summaries, tool availability, current condition-detector values, registered hotkeys, autostart state, web source cache statistics, and the startup log tail — that never mutates anything and masks web source URLs to `scheme://host` so it is safe to share in a support request.
- Proxy support, localization, and optional Cinnamon lock-screen integration. Proxy support shipped in `0.2.53`: **Settings → Storage → Web proxy (optional)** (or `mint-background-switcher web-proxy show | set PROXY | clear`) routes web picture sources and Public Collections downloads through an HTTP(S) proxy given as `host:port` or `http(s)://host:port`, saved for every profile; an empty address keeps the direct connection.
- Provider-specific or sharing conveniences only when they have clear current value.

## Capabilities intentionally not copied

- JBS features removed from its current release are not parity targets.
- Generic website scraping is not supported; providers require a stable public or self-hosted API.
- Fill-crop and aspect-distorting stretch modes are no longer non-goals: the user-approved feature backlog (2026-10-30) requested them, and `0.2.15` shipped them as opt-in per-profile display fit modes. The default remains whole-picture fit with bars.
- Cloud accounts must never be required for the core local-library experience.
- Mint’s no-repeat pools and per-monitor source binding remain advantages even though JBS does not guarantee them.

## Release discipline

Each increment should be independently useful, tested, documented, committed, tagged, and installable. Avoid adding more wallpaper effects until the active UI work, reliability defects, and provider foundation are addressed.
