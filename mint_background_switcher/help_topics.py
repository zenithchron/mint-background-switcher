"""Built-in help topics for Settings and the CLI.

Single source of truth for the in-app Help window (Settings →
Updates & About → Show Help...) and the ``help`` CLI command, so both
always present the same text. Bodies are plain text (no markup) so
they render unchanged in the Tk Text widget and on a terminal.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HelpTopic:
    """One help topic: stable key, display title, one-line summary, body."""

    key: str
    title: str
    summary: str
    body: str


TOPICS: tuple[HelpTopic, ...] = (
    HelpTopic(
        "getting-started",
        "Getting started",
        "Add picture folders, pick a layout, and apply your first rotation.",
        """\
Mint Background Switcher rotates wallpapers on a schedule from your own
picture folders, or from web sources and public collections. It is a
local-first Cinnamon app: no account, no cloud, and your picture folders
are always read-only.

Quick start:
1. Open Settings (tray icon: Open Settings, or run
   mint-background-switcher settings).
2. On the Sources page, add at least one picture folder with images in
   it (Add folder...).
3. On the Layout & Appearance page, choose how pictures are arranged.
4. Press Save & Apply Now to switch wallpapers immediately.

From then on:
- The background loop switches pictures on the interval set on the
  Rotation & Shortcuts page (10 minutes by default).
- The tray icon offers Next, Previous, Redraw Current, Shuffle
  Monitors, Pause/Resume, Black Screen, Clear Background, and Cached
  Pictures.
- After pressing Register hotkeys on Rotation & Shortcuts, the default
  hotkeys are: Ctrl+Alt+N next, Ctrl+Alt+P pause/resume, Ctrl+Alt+B
  black screen, Ctrl+Alt+Left previous, Ctrl+Alt+R redraw current.
- Updates & About: Start at login keeps the tray icon and rotation
  running after every login.

Built-in help: Settings, Updates & About, Show Help... opens a help
window covering every page; the same topics are available from the
terminal with mint-background-switcher help (list) and
mint-background-switcher help <topic> (one topic by key or title).
""",
    ),
    HelpTopic(
        "sources",
        "Picture sources",
        "Shared folders, monitor assignments, web sources, and exclusions.",
        """\
Sources page (per profile):
- Shared picture sources: the folders and single pictures every layout
  draws from. Below the list you can toggle recursive scanning, hidden
  files and folders, minimum image size, filename pattern exclusions,
  and accepted image types.
- Monitor assignments (per-monitor layouts): pin specific folders to
  specific screens. Unassigned screens fall back to the shared sources.
- Disable / Enable: take a source out of rotation without removing it,
  and put it back later.
- Excluded paths (Folder scanning): comma-separated absolute folders or
  files that are never scanned (up to 20 paths).
- Web picture sources: direct image URLs, RSS/Atom feeds, Wallhaven,
  Pixabay, Unsplash, Flickr and Immich searches (up to 20 entries). Wallhaven
  searches use the keyless public Wallhaven API — no account or API key —
  with optional search text, a minimum resolution, a color list, and a
  sort order (Wallhaven button on the Sources page; CLI: web-source
  add-wallhaven). Pixabay searches use a free API key from pixabay.com,
  stored per profile in the Pixabay/Unsplash/Flickr/Immich API key row (CLI:
  web-source pixabay-key KEY); the key is sent with each listing request
  and is never stored in the search URL. Every Pixabay filter is
  optional: search text, orientation, category, minimum width, and order
  (Pixabay button on the Sources page; CLI: web-source add-pixabay).
  Unsplash searches use a free API key from unsplash.com, stored in the
  same key row (CLI: web-source unsplash-key KEY); the key travels as a
  request header and is never stored in the search URL. Every Unsplash
  filter is optional: search text, orientation, minimum width, and order
  (Unsplash button on the Sources page; CLI: web-source add-unsplash).
  Flickr searches use a free API key from flickr.com, also stored in that
  key row (CLI: web-source flickr-key KEY); the key rides as a request
  parameter and is never stored in the search URL, and unauthenticated
  Flickr results are safe-for-work. Every Flickr filter is optional:
  search text and sort order (Flickr button on the Sources page; CLI:
  web-source add-flickr). Immich searches point at your own Immich photo
  server and use an API key from your Immich server's user settings,
  stored in the same key row (CLI: web-source immich-key KEY); the key
  travels as an x-api-key request header on the listing request and on
  every picture download and is never stored in the search URL. The
  server address is required; order (newest or oldest first) and a
  favorites-only filter are optional (Immich button on the Sources page;
  CLI: web-source add-immich --server ADDRESS). Each search caches up to
  10 preview pictures. Pictures are downloaded into the shared cache,
  refreshed at most every 24 hours, and then join the pool exactly like
  local folders. Cached Pictures... browses the cache; the Storage page
  can clear it. When a web proxy is set on the Storage page, these
  downloads (and Public Collections) route through it.

Sources are always read-only: MBS never writes into your folders. A
mounted folder that stops answering shows as Unresponsive; that profile
keeps rotating from its other sources. A source that is missing or
unreadable when a switch happens (a pulled drive, an unmounted share) is
reported in one line — the Apply dialog in Settings, the output of
"mint-background-switcher next", and the background loop log — and the
switch still runs on the remaining sources (or the safe black fallback
when none remain). When the source comes back, it joins the rotation
pool again on the next switch; the Sources page availability column and
"mint-background-switcher source list" show each source's state at a
glance.
""",
    ),
    HelpTopic(
        "layout",
        "Layouts & display",
        "The eight layouts, display fit modes, and per-picture effects.",
        """\
Layout & Appearance page (per profile). Select a layout in the Layout
workspace above to read its description:
- shared: a different image from the shared sources on each screen
- same: the same image on every screen
- montage: four images in a grid on each screen
- collage: a collage of 2-40 pictures per screen (default 5)
- postcard: randomly placed bare photos, with optional tilt and captions
- polaroid: overlapping Polaroid-style prints with size, spacing,
  overlap, tilt, captions, and a background
- per-monitor: separate picture folders for individual screens
  (Shuffle Assignments redistributes the folders across screens)
- span: one image stretched across the complete virtual desktop

Display fit mode (single-picture layouts) controls how a picture fills
its panel: fit with bars (default, never crops or distorts), center,
scale to fit, stretch, scale and crop, or scale and blur edges.
Letterbox bar color and size are configurable for the bar modes.
""",
    ),
    HelpTopic(
        "overlays",
        "Text overlays",
        "Title, photographer, date, and calendar overlays; no-draw zones.",
        """\
Overlays page (per profile; single-picture layouts only - multi-picture
layouts never draw overlays):
- Show title: the picture's EXIF title, falling back to the file name.
- Show photographer: the EXIF photographer name.
- Show date: the EXIF date, falling back to the file date.
- Calendar: a small calendar card in a corner (today highlighted). The
  view choice draws either one month (current, the default) or three months
  (previous, current, and next).
- No-draw zones: up to 8 rectangles (whole desktop or per monitor)
  where nothing is drawn, so overlays avoid your panel or widgets.

Overlays are rendered at physical panel resolution (fractional scale
aware), compose with every display fit mode, and fail open per panel:
a broken overlay never blocks the wallpaper switch.
From the terminal you can preview what an overlay would look like:
mint-background-switcher overlay-preview /path/to/picture.jpg
""",
    ),
    HelpTopic(
        "rotation",
        "Rotation & shortcuts",
        "Intervals, startup behavior, fade, night window, and hotkeys.",
        """\
Rotation & Shortcuts page (per profile):
- Rotation interval: minutes between scheduled switches
  (0.1 to 525600, about 6 seconds to a year). Out-of-range values
  clamp to the nearest bound at save time; non-numeric values are
  rejected without saving.
- Rotate at startup: apply a new wallpaper when the loop starts.
- Startup delay (minutes): postpone the first scheduled switch after
  the background loop starts (0 switches on the normal schedule).
- Fade transition (seconds, 0-10): crossfade each switch; 0 is instant.
- Nightly window: keep the desktop black between two times
  (default 22:00 to 06:00, may cross midnight, auto-resumes).
- Mirror wallpaper to the lock screen (GNOME; Cinnamon shows the
  wallpaper on its lock screen automatically).
- Post-switch command: a single-line command (no shell, 30 second
  timeout) run after each new wallpaper is applied; failures are
  reported as a note and never break the switch.
- Shortcuts: the global hotkey bindings, rebindable per profile.
  Defaults: Ctrl+Alt+N next, Ctrl+Alt+P pause/resume, Ctrl+Alt+B black
  screen, Ctrl+Alt+Left previous, Ctrl+Alt+R redraw current. Press
  Register hotkeys to install the current bindings (success and errors
  are reported on the status line).
""",
    ),
    HelpTopic(
        "conditions",
        "Run conditions",
        "Pause the scheduled loop while processes, battery, or sessions match.",
        """\
Conditions page (per profile). Conditions pause the *scheduled* loop
only - manual switches (Save & Apply Now, tray, hotkeys) always apply:
- While a named process is running (exact process name, up to 15
  characters).
- While the laptop is on battery.
- During a remote or VNC session.
- Only when the system has been idle for N seconds (default 300).
- While the screen is locked or the screensaver is active.

Reactions:
- Redraw on monitor changes: when monitors are plugged in, unplugged,
  or resized, re-apply the current wallpaper for the new layout within
  about half a minute (on by default; never picks a new picture and
  never clears a black screen).

Every condition fails open: when a state cannot be detected, rotation
continues as normal, and held conditions retry on a short cadence.
""",
    ),
    HelpTopic(
        "never-show-again",
        "Never Show Again",
        "Keep specific pictures out of the rotation pool.",
        """\
Never Show Again page (per profile):
- Never Show Again (current wallpaper): exclude every source picture of
  the wallpaper that is on screen right now (covers a single image
  inside a multi-picture layout).
- The list shows every excluded picture; use Remove Selected or
  Clear All... to change it.
- Pictures (bottom bar) lists the sources of the current
  wallpaper with an [excluded] marker and a Never Show Again button
  for selected entries.

Exclusions persist per profile (up to 1000 entries) and are skipped on
every rotation path with normal wrap-around of the remaining pool. If
the entire pool is excluded, MBS falls back to the safe black screen
instead of showing an excluded picture.
""",
    ),
    HelpTopic(
        "collections",
        "Public collections",
        "Built-in CC0/public-domain picture collections and downloads.",
        """\
Public Collections page (shared by every profile):
- Built-in collections: NASA Space, NASA Earth, and three Wikimedia
  Commons sets (public-domain sunsets, insects, and National Park
  Service Alaska scenery). Select one and press Download Collection
  to add its current pictures to the shared web source cache.
- Recommended sources: links to more public-domain galleries that have
  no stable public API.

Provenance is saved with every downloaded picture. CC0/public-domain
status covers copyright only; review other rights and suitability
before sharing anything you compose from these collections.
""",
    ),
    HelpTopic(
        "storage",
        "Storage & settings files",
        "Working folder, import/export, reset to defaults, file locations.",
        """\
Storage page (shared by every profile):
- Working folder: where generated wallpapers, the rotation database,
  and the web source cache live (default: ~/.cache/
  mint-background-switcher). Source pictures always stay in their
  original folders.
- Web proxy (optional): route web picture sources and Public
  Collections downloads through a proxy, for example
  http://127.0.0.1:8080 or host:port. Leave it empty for a direct
  connection; Apply Proxy validates and saves it for every profile.
  From the terminal: mint-background-switcher web-proxy show |
  set PROXY | clear.
- Import / Export: export every profile, folder, and per-profile
  option to a versioned JSON file; import validates the file first,
  confirms the full replacement, and applies it immediately.
  From the terminal: mint-background-switcher export [file] and
  mint-background-switcher import file --dry-run.
- Reset to Defaults: replace every profile with the factory default
  profile (the working-folder and web-proxy settings are kept; the
  rotation state is untouched).
- Save Wallpaper (bottom bar): save a copy of the currently composed
  background to a folder you choose.

File locations:
- Settings: ~/.config/mint-background-switcher/config.json
- Runtime state (pause, no-repeat pools, history): ~/.config/
  mint-background-switcher/state.json
""",
    ),
    HelpTopic(
        "updates-about",
        "Updates & about",
        "Check for updates, roll back, start at login, diagnostics, and this help.",
        """\
Updates & About page (shared by every profile):
- Check for Updates...: download and install the newest published
  release through the managed install (the launcher at
  ~/.local/bin/mint-background-switcher stays stable across updates).
- Roll Back...: restore the previous installed version when an update
  misbehaves.
- Start at login (tray icon + rotation): a machine-level switch that
  writes or removes the autostart entry immediately.
- Generate Diagnostics...: collect a read-only report about this
  installation (desktop, monitors, state, profiles, condition
  detectors, hotkeys, cache, startup log tail) and open it in a window
  with Copy Report and Save As... buttons. The report never changes
  anything; web source URLs appear masked to scheme://host, and the
  post-switch command value is never included, so it is safe to share
  in a support request. The terminal equivalent is
  mint-background-switcher diagnostics [--json] [--output FILE].
- Show Help...: open this help, starting on the topic that matches
  the page you are viewing.
- Restore background: before MBS applied its first wallpaper it
  recorded the desktop background this machine had set (image or solid
  color, on Cinnamon, GNOME, and MATE). The Restore button in the
  bottom toolbar puts it back after a confirmation; it only changes the
  desktop, rotation keeps working, and it reports a one-line error when
  nothing is recorded, the recorded file is gone, or the recorded
  desktop differs. Terminal: mint-background-switcher
 restore-background [--dry-run] [--profile NAME].

The installed version is shown in the profile bar at the top of every
Settings window and on this page. Updates are published as GitHub
releases of mint-background-switcher; the app never downloads from
anywhere else.
""",
    ),
    HelpTopic(
        "black-screen",
        "Black screen",
        "What the safe black screen is, and how to get your pictures back.",
        """\
The black screen is the safe fallback, not an error dialog:
- You pressed Black Screen (tray, hotkey, or the bottom bar) to hide
  your screens; the rotation is paused while black.
- The nightly window is active (Rotation & Shortcuts).
- No usable picture could be found (for example, the whole pool is on
  the Never Show Again list), so MBS goes black instead of failing.

Getting your pictures back:
- Press Save & Apply Now, the tray Next, or the Next hotkey; a new
  wallpaper is applied immediately.
- If a source folder is missing or not answering, check that it is
  mounted and listed on the Sources page (availability column).
- If the app itself wedges, click the Mint Background Switcher entry
  in the application menu: it safely restarts the background process
  and restores the tray icon.
""",
    ),
    HelpTopic(
        "clear-background",
        "Clear background",
        "Set a solid color behind the pictures without pausing rotation.",
        """\
Clear background paints a solid color across all monitors and then
keeps rotating normally, unlike the black screen which pauses. Use it
to blank the desktop to a chosen color (black by default) when you do
not want to stop the rotation schedule.

Ways to clear the background:
- Tray icon: Clear Background (right after Black Screen). It clears to
  black; pick another color from the Settings button below.
- Settings: on any page press the Pictures button in the bottom bar,
  then Clear Background... in the Current Pictures window. A color
  picker opens; choose a color and it is applied, or cancel to leave
  the wallpaper as it is. The window shows a short success or error
  message.
- Terminal: mint-background-switcher clear-background
  [--color NAME_OR_#RRGGBB] [--profile NAME] [--dry-run]. The color is
  a name (black, white, gray, red, green, blue, yellow, orange,
  purple, brown, pink, cyan) or a #RRGGBB value; the default is black.

Because it is not sticky, the next scheduled switch (or Next) applies a
new wallpaper as usual. Press Previous to bring back the picture that
was cleared.
""",
    ),
    HelpTopic(
        "troubleshooting",
        "Troubleshooting",
        "Dead folders, wedged apps, hotkeys, and updates.",
        """\
Common situations and their fixes:

- A folder shows Unresponsive in the source list: the mount is alive
  but not answering. Unmount/remount the share or remove the source;
  the window itself never hangs while checking.
- No pictures rotate at all: check the Sources page (at least one
  Available source), the Never Show Again list, and the Conditions
  page (a held condition pauses the scheduled loop; the status is
  visible from the tray Pause/Resume items).
- The tray icon disappeared or the app is wedged: click the Mint
  Background Switcher entry in the application menu. It stops any
  running (even hung) background process and starts a fresh one.
- MBS stopped starting at login after a failed startup: safe-start
  disables itself after a boot where it crashed before finishing the
  readiness checks; a clean readiness failure (a missing or failing
  xrandr, a display with no connected monitors) is logged and retried
  at the next boot. The reason is in the startup log (also in the
  diagnostics report). Re-enable it from Settings (Updates & About:
  Start at login) or the tray menu.
- Hotkeys do nothing: open Rotation & Shortcuts and press Register
  hotkeys; Cinnamon must be running for hotkeys to register.
- Web sources or Public Collections cannot download behind a proxy:
  check the proxy address on the Storage page (Web proxy, Apply
  Proxy); a wrong or unreachable proxy fails the download while the
  last cached pictures keep rotating. Clearing the proxy restores a
  direct connection.
- An update caused a problem: Updates & About: Roll Back..., or run
  mint-background-switcher rescue from a terminal to disable MBS and
  reset the Cinnamon wallpaper/session settings it manages.
- Anything else: generate a diagnostics report — Settings, Updates &
  About, Generate Diagnostics... (or mint-background-switcher
  diagnostics from a terminal). It reads the desktop, monitors,
  runtime state, profiles, condition detectors, hotkeys, autostart,
  cache, and startup log without changing anything; save or copy it
  and attach it to a support request.

From the terminal: mint-background-switcher status prints the active
profile, state, and detected monitors; mint-background-switcher
diagnostics prints the full read-only diagnostics report (--json for
scripts, --output FILE to save it); mint-background-switcher rescue
is the full reset.
""",
    ),
)

#: Maps Settings notebook tabs to the help topic shown when the user
#: opens Help from that tab (context help). Tabs without a mapping fall
#: back to :data:`DEFAULT_TOPIC_KEY`.
TAB_TOPICS: dict[str, str] = {
    "sources": "sources",
    "layout": "layout",
    "overlays": "overlays",
    "rotation": "rotation",
    "conditions": "conditions",
    "excluded": "never-show-again",
    "collections": "collections",
    "storage": "storage",
    "about": "updates-about",
}

DEFAULT_TOPIC_KEY = "getting-started"


def list_topics() -> tuple[HelpTopic, ...]:
    """Every help topic, in display order."""

    return TOPICS


def get_topic(key_or_title: str) -> HelpTopic | None:
    """Find a topic by its exact key or title (case-insensitive)."""

    wanted = str(key_or_title).strip().casefold()
    if not wanted:
        return None
    for topic in TOPICS:
        if topic.key.casefold() == wanted or topic.title.casefold() == wanted:
            return topic
    return None


def topic_for_tab(tab_key: str | None) -> HelpTopic:
    """The topic shown for the currently viewed Settings tab."""

    key = TAB_TOPICS.get(str(tab_key or ""), DEFAULT_TOPIC_KEY)
    topic = get_topic(key) or get_topic(DEFAULT_TOPIC_KEY)
    assert topic is not None  # TOPICS always contains the default topic
    return topic
