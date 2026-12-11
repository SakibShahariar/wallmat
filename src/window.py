"""
WallpaperChooserWindow: hosts a Gtk.Stack of lazily-built layouts. Layouts
can be switched in-app with the compact selector below the wallpaper view,
or selected at launch with --layout. The active layout is persisted through
GSettings when the schema is installed; otherwise an in-memory fallback is
used for the current run.

NOTE on the GSettings schema: this uses a schema id
(dev.sakib.Wallmat) that is NOT installed on the
system by default. GSettings requires a compiled schema file to exist
under a glib schema directory before Gio.Settings.new() will succeed — if
you see a GLib.Error about an unknown schema when running this, that's why.
The repository includes data/dev.sakib.Wallmat.gschema.xml and README install
instructions. If the schema is not installed, _LayoutPreference falls back
to an in-memory value, so the app still runs but the preference is not
persisted across restarts.
"""

import os
import sys
import json
import hashlib
from datetime import datetime
import shlex
import shutil
import subprocess
import threading
import random

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Adw, Gio, GLib, Gdk, GdkPixbuf, GObject

from layouts.split_screen import SplitScreenLayout
from layouts.stacked_deck import StackedDeckLayout
from layouts.cylindrical_ring import CylindricalRingLayout
from layouts.glassmorphism import GlassmorphismLayout
from layouts.infinite_ribbon import InfiniteRibbonLayout
from layouts.parallax_gallery import ParallaxGalleryLayout
from layouts.masonry_grid import MasonryGridLayout
from layouts.radial_fan import RadialFanLayout
from layouts.modern_compositions import (
    HeroGalleryLayout, EditorialGridLayout, CinematicCarouselLayout,
)

from widgets.gsk_utils import register_focus_colors, register_css_once
from widgets.ambient_background import AmbientBackground
from announce import say, set_quiet
from random_selection import (
    MAX_RANDOM_HISTORY,
    choose_next,
    shuffle_with_recent_last,
)
from cache_utils import set_cache_limit_mb
from color_palette import (
    PaletteCache, ensure_pixbuf_loaded, extract_families, FAMILIES,
)
from filtering import apply_filters
from placement import apply_gnome_placement, supported_modes, MODES
from schedule import (
    parse_schedule, active_period, SchedulePeriod, serialize_schedule,
    parse_clock, format_clock, MAX_PERIODS, period_candidates,
)
from targets import (
    gnome_shell_version, portal_set_on, resolve_target,
    screensaver_keys_for_target, supported_targets,
)
from catalog_commons import attribution_text
from catalog_client import (
    search as catalog_search, download as catalog_download,
    fetch_preview as catalog_preview,
)
from wallpaper_scan import (
    MAX_SCAN_DEPTH, ScanCancelled, scan_wallpapers, scan_wallpaper_metadata,
)
from wallpaper_sort import sort_by_resolution
from wallpaper_history import (
    MAX_APPLIED_HISTORY,
    append_applied,
    for_collection,
)
from favorites_storage import decode_favorites, encode_favorites
from backup_storage import BACKUP_SECTIONS, encode_backup, decode_backup
from matugen_preview import build_preview_command, parse_preview_output
from tags_storage import decode_tags, encode_tags, normalize_tags
from collections_storage import decode_collections, encode_collections, normalize_collection_name
from portal_wallpaper import request_wallpaper
from plain_mode import SUCCESS, CANCELLED, SCAN_FAILED

SCHEMA_ID = "dev.sakib.Wallmat"
SETTINGS_KEY = "selected-layout"
FILTER_KEY = "last-filter"
SORT_KEY = "sort-mode"
FAVORITES_ONLY_KEY = "favorites-only"
SELECTED_PATH_KEY = "selected-wallpaper"
RECENT_PATHS_KEY = "recent-wallpapers"
AUTO_ROTATE_INTERVAL_KEY = "auto-rotate-interval"
RECENT_RANDOM_PATHS_KEY = "recent-random-wallpapers"
RANDOM_HISTORY_LIMIT_KEY = "random-history-limit"
ROTATION_INTERVALS = (60, 300, 600, 1800)
DEFAULT_ROTATION_INTERVAL = 300
DEFAULT_RANDOM_HISTORY_LIMIT = 5
SCAN_DEPTH_KEY = "scan-depth"
DEFAULT_SCAN_DEPTH = 0
APPLIED_HISTORY_KEY = "applied-wallpaper-history"
LAST_FOLDER_KEY = "last-wallpaper-folder"
MATUGEN_ARGS_KEY = "matugen-args"
WALLPAPER_TARGET_KEY = "wallpaper-target"
CACHE_LIMIT_KEY = "thumbnail-cache-limit-mb"
SEAMLESS_KEY = "seamless-mode"
SHOW_HELP_TEXT_KEY = "show-help-text"
SEAMLESS_BACKDROP_KEY = "seamless-backdrop"
ROTATION_SCHEDULE_KEY = "rotation-schedule"
LAYOUT_POSITIONS_KEY = "layout-positions"
PLACEMENT_KEY = "wallpaper-placement"
PLACEMENT_BACKGROUND_KEY = "placement-background"


class _CatalogItem(GObject.Object):
    """GObject wrapper so Gio.ListStore can hold catalog item dicts."""

    def __init__(self, data):
        super().__init__()
        self.data = data


# Catalog result thumbnail size; Commons previews are requested at 800 px.
CATALOG_THUMB_WIDTH = 360
CATALOG_THUMB_HEIGHT = 220


# Seamless mode: only the wallpaper stack is visible, with a see-through
# or blurred window background. GTK4's CSS parser accepts backdrop-filter;
# compositors without support simply show the transparent background.
_SEAMLESS_CSS = b"""
/* Keep the native GTK4/Libadwaita CSD look (rounded corners and drop
   shadow), changing only the background so the wallpaper shows through.
   Do not reset border/box-shadow on the toplevel: that removes the CSD
   outline and makes the window look like an undecorated GTK3 window. */
window.wallmat-backdrop-transparent,
window.wallmat-backdrop-blurred {
    border-radius: 12px;
}
window.wallmat-backdrop-transparent > *,
window.wallmat-backdrop-blurred > *,
window.wallmat-backdrop-transparent toolbarview,
window.wallmat-backdrop-blurred toolbarview,
window.wallmat-backdrop-transparent stack,
window.wallmat-backdrop-blurred stack,
window.wallmat-backdrop-transparent headerbar,
window.wallmat-backdrop-blurred headerbar,
window.wallmat-backdrop-transparent headerbar.background,
window.wallmat-backdrop-blurred headerbar.background {
    background-color: transparent;
    background-image: none;
}
window.wallmat-backdrop-blurred {
    backdrop-filter: blur(18px);
}
window.wallmat-backdrop-transparent {
    backdrop-filter: none;
}
"""

def _icon_button(label: str, icon_name: str) -> Gtk.Button:
    """Build a labelled button with a leading symbolic icon."""
    button = Gtk.Button()
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    box.set_halign(Gtk.Align.CENTER)
    box.append(Gtk.Image.new_from_icon_name(icon_name))
    box.append(Gtk.Label(label=label))
    button.set_child(box)
    return button


DEFAULT_WALLPAPER_DIR = "/usr/share/backgrounds"

# Keep the layout widgets transparent so the selected-wallpaper ambient
# surface remains visible behind the cards. Card-specific surfaces still
# own their own styling.
_GALLERY_SURFACE_CSS = b"""
/* The wallpaper backdrop is a window-sized layer. Keep the normal gallery
   chrome transparent so it can be seen behind the header and controls too. */
window.wallmat-ambient-window,
window.wallmat-ambient-window .wallmat-ambient-chrome,
window.wallmat-ambient-window .wallmat-ambient-chrome.background,
window.wallmat-ambient-window headerbar,
window.wallmat-ambient-window headerbar.background,
.wallmat-gallery-stack,
.wallmat-gallery-stack > *,
.wallmat-gallery-stack scrolledwindow,
.wallmat-gallery-stack viewport {
    background-color: transparent;
    background-image: none;
}
"""
MAX_RECENT_WALLPAPERS = 8
DEFAULT_LAYOUT_ID = "split_screen"

# Keep very large wallpaper collections from monopolizing startup. The scan
# stops after this many supported images and reports that the result is capped.
MAX_WALLPAPERS = 10_000

# Filtering re-sorts and rebuilds the active layout's model, so typing in the
# search box is debounced instead of doing that work on every keystroke.
SEARCH_DEBOUNCE_MS = 180

LAYOUT_REGISTRY = {
    "split_screen": SplitScreenLayout,
    "stacked_deck": StackedDeckLayout,
    "infinite_ribbon": InfiniteRibbonLayout,
    "masonry_grid": MasonryGridLayout,
    "glassmorphism": GlassmorphismLayout,
    "parallax_gallery": ParallaxGalleryLayout,
    "radial_fan": RadialFanLayout,
    "cylindrical_ring": CylindricalRingLayout,
    "hero_gallery": HeroGalleryLayout,
    "editorial_grid": EditorialGridLayout,
    "cinematic_carousel": CinematicCarouselLayout,
}

# Preferred window size per layout, used when launching directly into a
# layout via `python3 main.py <dir> --layout <id>`. Compact/short layouts
# (single carousel row) don't need as much vertical room as grid/split
# layouts — this only takes effect at window construction (before first
# show), since GTK/Wayland generally won't let an app resize itself after
# that without user interaction.
LAYOUT_WINDOW_SIZES = {
    "split_screen": (1000, 600),
    # Deck widget is 560x340 + 40px margins (600x380), plus a hint label
    # and button below it — natural content is roughly 600x480. Was
    # previously (1000, 600), leaving a large empty margin around a
    # small centered deck since the deck's root Box doesn't expand to
    # fill leftover space (it's deliberately centered, not stretched).
    "stacked_deck": (680, 540),
    "infinite_ribbon": (1000, 420),
    "masonry_grid": (1000, 700),
    "glassmorphism": (1000, 500),
    "parallax_gallery": (1000, 500),
    "radial_fan": (1000, 600),
    "cylindrical_ring": (1000, 500),
    "hero_gallery": (1000, 620),
    "editorial_grid": (1000, 700),
    "cinematic_carousel": (1000, 460),
}
DEFAULT_WINDOW_SIZE = (1000, 600)


class _LayoutPreference:
    """Wraps Gio.Settings, falling back to an in-memory value if the
    GSettings schema isn't installed (see module docstring)."""

    def __init__(self):
        self._settings = None
        self._memory_callbacks = {}
        self._memory_values = {
            SETTINGS_KEY: DEFAULT_LAYOUT_ID,
            FILTER_KEY: "",
            SORT_KEY: "name",
            FAVORITES_ONLY_KEY: False,
            SELECTED_PATH_KEY: "",
            RECENT_PATHS_KEY: [],
            AUTO_ROTATE_INTERVAL_KEY: DEFAULT_ROTATION_INTERVAL,
            RECENT_RANDOM_PATHS_KEY: [],
            RANDOM_HISTORY_LIMIT_KEY: DEFAULT_RANDOM_HISTORY_LIMIT,
            SCAN_DEPTH_KEY: DEFAULT_SCAN_DEPTH,
            APPLIED_HISTORY_KEY: [],
            LAST_FOLDER_KEY: "",
            MATUGEN_ARGS_KEY: "--type scheme-smart --mode dark",
            WALLPAPER_TARGET_KEY: "desktop",
            CACHE_LIMIT_KEY: 512,
            SEAMLESS_KEY: False,
            SHOW_HELP_TEXT_KEY: True,
            SEAMLESS_BACKDROP_KEY: "blurred",
            ROTATION_SCHEDULE_KEY: "[]",
            LAYOUT_POSITIONS_KEY: "{}",
            PLACEMENT_KEY: "fill",
            PLACEMENT_BACKGROUND_KEY: "#000000",
        }
        try:
            schema_source = Gio.SettingsSchemaSource.get_default()
            if schema_source and schema_source.lookup(SCHEMA_ID, True):
                self._settings = Gio.Settings.new(SCHEMA_ID)
        except GLib.Error:
            self._settings = None

    def _has_key(self, key: str) -> bool:
        if self._settings is None:
            return False
        # Gio.Settings has no get_settings_schema() binding in PyGObject;
        # use the properties form (or list_keys as a fallback).
        try:
            schema = self._settings.get_property("settings-schema")
            if schema is not None:
                return schema.has_key(key)
        except (AttributeError, TypeError, GLib.Error):
            pass
        return key in self._settings.list_keys()

    def get_string(self, key: str, default: str) -> str:
        if self._has_key(key):
            return self._settings.get_string(key)
        return self._memory_values.get(key, default)

    def set_string(self, key: str, value: str):
        if self._has_key(key):
            self._settings.set_string(key, value)
        else:
            self._memory_values[key] = value
            self._notify_memory(key)

    def get_strv(self, key: str) -> list[str]:
        if self._has_key(key):
            return list(self._settings.get_strv(key))
        value = self._memory_values.get(key, [])
        return list(value) if isinstance(value, list) else []

    def set_strv(self, key: str, value: list[str]):
        if self._has_key(key):
            self._settings.set_strv(key, value)
        else:
            self._memory_values[key] = list(value)
            self._notify_memory(key)

    def connect_changed(self, key: str, callback):
        """Notify `callback` when `key` changes, in either backend.

        The standalone settings app may be a separate process, so GSettings
        changes arrive through the normal signal. The in-memory fallback is
        for running the two scripts without an installed schema.
        """
        if self._has_key(key):
            return self._settings.connect(f"changed::{key}", lambda *_: callback())
        self._memory_callbacks.setdefault(key, []).append(callback)
        return None

    def _notify_memory(self, key: str):
        for callback in list(self._memory_callbacks.get(key, [])):
            callback()

    def get_boolean(self, key: str, default: bool = False) -> bool:
        if self._has_key(key):
            return self._settings.get_boolean(key)
        return self._memory_values.get(key, default)

    def set_boolean(self, key: str, value: bool):
        if self._has_key(key):
            self._settings.set_boolean(key, value)
        else:
            self._memory_values[key] = value
            self._notify_memory(key)

    def get_int(self, key: str, default: int = 0) -> int:
        if self._has_key(key):
            return self._settings.get_int(key)
        return self._memory_values.get(key, default)

    def set_int(self, key: str, value: int):
        if self._has_key(key):
            self._settings.set_int(key, value)
        else:
            self._memory_values[key] = value
            self._notify_memory(key)

    def get(self) -> str:
        return self.get_string(SETTINGS_KEY, DEFAULT_LAYOUT_ID)

    @property
    def persistent(self) -> bool:
        return self._settings is not None

    def set(self, layout_id: str):
        self.set_string(SETTINGS_KEY, layout_id)

    def export_values(self) -> dict:
        """Return the supported persisted settings in JSON-compatible form."""
        return {
            SETTINGS_KEY: self.get_string(SETTINGS_KEY, DEFAULT_LAYOUT_ID),
            FILTER_KEY: self.get_string(FILTER_KEY, ""),
            SORT_KEY: self.get_string(SORT_KEY, "name"),
            FAVORITES_ONLY_KEY: self.get_boolean(FAVORITES_ONLY_KEY),
            AUTO_ROTATE_INTERVAL_KEY: self.get_int(
                AUTO_ROTATE_INTERVAL_KEY, DEFAULT_ROTATION_INTERVAL
            ),
            RECENT_RANDOM_PATHS_KEY: self.get_strv(RECENT_RANDOM_PATHS_KEY),
            RANDOM_HISTORY_LIMIT_KEY: self.get_int(
                RANDOM_HISTORY_LIMIT_KEY, DEFAULT_RANDOM_HISTORY_LIMIT
            ),
            SCAN_DEPTH_KEY: self.get_int(SCAN_DEPTH_KEY, DEFAULT_SCAN_DEPTH),
            APPLIED_HISTORY_KEY: self.get_strv(APPLIED_HISTORY_KEY),
            LAST_FOLDER_KEY: self.get_string(LAST_FOLDER_KEY, ""),
            SELECTED_PATH_KEY: self.get_string(SELECTED_PATH_KEY, ""),
            RECENT_PATHS_KEY: self.get_strv(RECENT_PATHS_KEY),
            MATUGEN_ARGS_KEY: self.get_string(MATUGEN_ARGS_KEY,
                                              "--type scheme-smart --mode dark"),
            WALLPAPER_TARGET_KEY: self.get_string(WALLPAPER_TARGET_KEY, "desktop"),
            CACHE_LIMIT_KEY: self.get_int(CACHE_LIMIT_KEY, 512),
            SEAMLESS_KEY: self.get_boolean(SEAMLESS_KEY, False),
            SHOW_HELP_TEXT_KEY: self.get_boolean(SHOW_HELP_TEXT_KEY, True),
            SEAMLESS_BACKDROP_KEY: self.get_string(SEAMLESS_BACKDROP_KEY, "blurred"),
            ROTATION_SCHEDULE_KEY: self.get_string(ROTATION_SCHEDULE_KEY, "[]"),
            LAYOUT_POSITIONS_KEY: self.get_string(LAYOUT_POSITIONS_KEY, "{}"),
            PLACEMENT_KEY: self.get_string(PLACEMENT_KEY, "fill"),
            PLACEMENT_BACKGROUND_KEY: self.get_string(PLACEMENT_BACKGROUND_KEY, "#000000"),
        }

    def import_values(self, values: dict):
        """Apply already-validated settings using their declared GSettings types."""
        for key, value in values.items():
            if key in {
                SETTINGS_KEY, FILTER_KEY, SORT_KEY, LAST_FOLDER_KEY,
                SELECTED_PATH_KEY, MATUGEN_ARGS_KEY, WALLPAPER_TARGET_KEY,
                SEAMLESS_BACKDROP_KEY, ROTATION_SCHEDULE_KEY,
                LAYOUT_POSITIONS_KEY, PLACEMENT_KEY, PLACEMENT_BACKGROUND_KEY,
            }:
                self.set_string(key, value)
            elif key in (FAVORITES_ONLY_KEY, SEAMLESS_KEY, SHOW_HELP_TEXT_KEY):
                self.set_boolean(key, value)
            elif key in {
                AUTO_ROTATE_INTERVAL_KEY, RANDOM_HISTORY_LIMIT_KEY, SCAN_DEPTH_KEY,
                CACHE_LIMIT_KEY,
            }:
                self.set_int(key, value)
            elif key in {
                RECENT_RANDOM_PATHS_KEY, APPLIED_HISTORY_KEY, RECENT_PATHS_KEY,
            }:
                self.set_strv(key, value)


class WallpaperChooserWindow(Adw.ApplicationWindow):
    def __init__(self, app, wallpaper_dir: str | None, initial_layout_id: str | None = None,
                 plain: bool = False, matugen_args: list[str] | None = None):
        super().__init__(application=app, title="Wallmat")
        self._plain = plain
        self._portal_request_pending = False
        if plain:
            self.get_application().plain_exit_code = CANCELLED
        self._matugen_args = list(
            matugen_args or ["--type", "scheme-smart", "--mode", "dark"]
        )
        self._matugen_args_explicit = bool(matugen_args) and self._matugen_args != [
            "--type", "scheme-smart", "--mode", "dark"
        ]
        self._preference = _LayoutPreference()
        initial_directory = wallpaper_dir
        if initial_directory is None:
            saved_directory = self._preference.get_string(LAST_FOLDER_KEY, "")
            initial_directory = (
                saved_directory if not plain and saved_directory
                else DEFAULT_WALLPAPER_DIR
            )
        self._wallpaper_dir = os.path.abspath(initial_directory)
        self._selected_path: str | None = None
        self._rotation_source_id: int | None = None
        self._target_capabilities = self._detect_targets()
        self._settings_dialog = None
        self._rotation_history: list[str] = []
        self._rotation_history_index = -1
        self._history_navigation = False
        self._rotation_interval_seconds = 300
        self.connect("close-request", self._on_window_close_request)
        config_dir = os.path.expanduser("~/.config/wallmat")
        self._favorites_file = os.path.join(config_dir, "favorites.json")
        self._favorites_export_file = os.path.join(config_dir, "favorites.txt")
        self._favorites: set[str] = set()
        self._favorites_load_warning: str | None = None
        self._favorites_write_blocked = False
        try:
            with open(self._favorites_file, "r", encoding="utf-8") as handle:
                saved_favorites = json.load(handle)
            self._favorites = decode_favorites(
                saved_favorites, self._wallpaper_dir
            )
        except FileNotFoundError:
            # A first launch has no favorites file yet; this is not an error.
            pass
        except (OSError, json.JSONDecodeError, ValueError) as error:
            try:
                backup_path = self._backup_corrupt_favorites()
                self._favorites_load_warning = (
                    f"Wallmat could not load favorites ({error}). The original "
                    f"file was preserved at:\n{backup_path}\n\n"
                    "Wallmat will continue with an empty favorites list. The "
                    "backup will remain available if you need to recover it."
                )
            except OSError as backup_error:
                self._favorites_write_blocked = True
                self._favorites_load_warning = (
                    f"Wallmat could not load favorites ({error}) and could not "
                    f"create a recovery backup ({backup_error}). The original "
                    "file has not been replaced, and saving favorites is "
                    "disabled for this session to protect it. Make a manual "
                    "copy or fix the file permissions before trying again."
                )
        self._tags_file = os.path.join(config_dir, "tags.json")
        self._tags: dict[str, set[str]] = {}
        self._tags_write_blocked = False
        self._tags_load_warning: str | None = None
        try:
            with open(self._tags_file, "r", encoding="utf-8") as handle:
                self._tags = decode_tags(json.load(handle), self._wallpaper_dir)
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError, ValueError) as error:
            try:
                backup_path = self._backup_corrupt_tags()
                self._tags_load_warning = (
                    f"Wallmat could not load wallpaper tags ({error}). The original "
                    f"file was preserved at:\\n{backup_path}"
                )
            except OSError as backup_error:
                self._tags_write_blocked = True
                self._tags_load_warning = (
                    f"Wallmat could not load wallpaper tags ({error}) and could not "
                    f"create a recovery backup ({backup_error}). Tag saving is "
                    "disabled for this session to protect the original file."
                )

        self._collections_file = os.path.join(config_dir, "collections.json")
        self._collections: dict[str, list[str]] = {}
        self._collections_write_blocked = False
        self._collections_load_warning: str | None = None
        try:
            with open(self._collections_file, "r", encoding="utf-8") as handle:
                self._collections = decode_collections(json.load(handle))
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError, ValueError) as error:
            try:
                backup_path = self._backup_corrupt_collections()
                self._collections_load_warning = (
                    f"Wallmat could not load wallpaper collections ({error}). "
                    f"The original file was preserved at:\\n{backup_path}"
                )
            except OSError as backup_error:
                self._collections_write_blocked = True
                self._collections_load_warning = (
                    f"Wallmat could not load wallpaper collections ({error}) and "
                    f"could not create a recovery backup ({backup_error}). "
                    "Collection saving is disabled for this session to protect "
                    "the original file."
                )
        self._active_collection: str | None = None
        self._folder_paths: list[str] = []

        if plain:
            # stdout must carry ONLY the final selected path (the
            # matugen.fish pipeline captures it via fish command
            # substitution). Silence all announce() feedback lines.
            set_quiet(True)

        # If a layout was explicitly requested via --layout, size the
        # window for that layout up front; otherwise use the generic
        # default. Only affects the window's INITIAL size (see note
        # above on LAYOUT_WINDOW_SIZES about why this can't reliably
        # change later).
        if initial_layout_id in LAYOUT_WINDOW_SIZES:
            self.set_default_size(*LAYOUT_WINDOW_SIZES[initial_layout_id])
        else:
            self.set_default_size(*DEFAULT_WINDOW_SIZE)

        # Escape closes the window.
        escape_controller = Gtk.EventControllerKey()
        escape_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(escape_controller)

        # Named colors (wc-focus-ring etc.) need a Gdk.Display before
        # they can be registered — do it once the window is realized.
        # User gtk.css overrides these at USER priority.
        self.connect("realize", self._register_focus_colors)
        self._register_display_css(Gdk.Display.get_default())

        saved_rotation_interval = self._preference.get_int(
            AUTO_ROTATE_INTERVAL_KEY, DEFAULT_ROTATION_INTERVAL
        )
        if saved_rotation_interval not in ROTATION_INTERVALS:
            saved_rotation_interval = DEFAULT_ROTATION_INTERVAL
        self._rotation_interval_seconds = saved_rotation_interval
        self._paths: list[str] = []
        self._all_paths: list[str] = []
        self._random_order: list[str] = []
        self._scan_generation = 0
        self._scan_cancel_event = None
        self._scan_thread = None
        self._scan_errors: list[str] = []
        self._layouts: dict[str, object] = {}
        self._stale_layouts: set[str] = set()
        self._current_layout_id: str | None = None

        # Adwaita chrome with a transparent backdrop: a real header bar gives
        # the window its title, window controls and menu, while our CSS keeps
        # both it and the toolbar view see-through so wallpapers show behind.
        self._window_title = Adw.WindowTitle(
            title="Wallmat", subtitle="Choose and apply wallpapers"
        )
        self._header_bar = Adw.HeaderBar()
        self._header_bar.set_title_widget(self._window_title)
        self._header_bar.set_show_end_title_buttons(True)
        self._header_bar.set_visible(not plain)

        self._search_toggle = Gtk.ToggleButton(icon_name="system-search-symbolic")
        self._search_toggle.set_tooltip_text("Filter wallpapers (Ctrl+F)")
        self._search_toggle.set_visible(not plain)
        self._search_toggle.connect("toggled", self._on_search_toggle)
        self._header_bar.pack_start(self._search_toggle)

        self._header_menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic")
        self._header_menu_button.set_tooltip_text("Main menu")
        self._header_menu_button.set_visible(not plain)
        self._header_bar.pack_end(self._header_menu_button)

        self._toolbar_view = Adw.ToolbarView()
        self._toolbar_view.add_css_class("wallmat-ambient-chrome")
        self._toolbar_view.add_top_bar(self._header_bar)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)

        # Ctrl+F reveals a lightweight filename filter without permanently
        # taking space away from the wallpaper layouts.
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Filter wallpapers by filename or folder…")
        self.search_entry.set_hexpand(True)
        self.search_entry.set_visible(False)
        self.search_entry.connect("search-changed", self._on_search_changed)

        # Restore the user's browsing filters when GSettings is available.
        self._favorites_only = (
            self._preference.get_boolean(FAVORITES_ONLY_KEY)
            if not plain else False
        )
        saved_sort_mode = (
            self._preference.get_string(SORT_KEY, "name")
            if not plain else "name"
        )
        if saved_sort_mode not in (
            "name", "newest", "oldest", "resolution", "random", "folder"
        ):
            saved_sort_mode = "name"
        self._sort_mode = saved_sort_mode
        self._schedule_source_id = None
        self._last_schedule_period = None
        self._color_filter: str | None = None
        self._palette_cache = PaletteCache()
        self._palette_generation = 0
        self._palette_scanning = False
        self._random_order: list[str] = []
        self._layouts_populated = False
        self._search_timeout_id = None
        # File metadata is collected once per scan in the worker thread so
        # sorting/filtering never issues one stat() per wallpaper on the GTK
        # thread. Keyed by path; replaced wholesale on each completed scan.
        self._mtime_index: dict[str, tuple[int, int]] = {}
        self._resolution_cache: dict[str, tuple[tuple[int, int], tuple[int, int] | None]] = {}
        # A compact, purpose-built GTK4 filter panel. Preferences rows are
        # intended for settings pages; the popover uses native GTK controls
        # with consistent labels and a bounded scroll area instead.
        filters_popover = Gtk.Popover()
        filters_content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=12
        )
        filters_content.set_margin_top(16)
        filters_content.set_margin_bottom(16)
        filters_content.set_margin_start(16)
        filters_content.set_margin_end(16)
        filters_content.set_size_request(340, -1)
        filters_scroll = Gtk.ScrolledWindow()
        filters_scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC
        )
        filters_scroll.set_max_content_height(520)
        filters_scroll.set_propagate_natural_height(True)
        filters_scroll.set_child(filters_content)
        filters_popover.set_child(filters_scroll)
        self._filters_popover = filters_popover
        self._filters_box = filters_content

        filters_child = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        filters_child.append(Gtk.Image.new_from_icon_name("tune-symbolic"))
        self._filters_label = Gtk.Label(label="")
        self._filters_label.set_visible(False)
        filters_child.append(self._filters_label)
        self.filters_button = Gtk.MenuButton()
        self.filters_button.set_child(filters_child)
        self.filters_button.set_popover(filters_popover)
        self.filters_button.set_tooltip_text("Sort and filter wallpapers")
        self.filters_button.set_visible(not plain)
        self.filters_button.add_css_class("flat")
        self._header_bar.pack_start(self.filters_button)

        def add_filter_heading(title):
            heading = Gtk.Label(label=title)
            heading.set_xalign(0.0)
            heading.add_css_class("heading")
            filters_content.append(heading)

        def add_filter_row(title, selector):
            row = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL, spacing=12
            )
            label = Gtk.Label(label=title)
            label.set_xalign(0.0)
            label.set_hexpand(True)
            label.set_mnemonic_widget(selector)
            selector.set_hexpand(False)
            selector.set_size_request(176, -1)
            row.append(label)
            row.append(selector)
            filters_content.append(row)

        add_filter_heading("Sort")
        self.sort_selector = Gtk.DropDown()
        self.sort_selector.set_model(Gtk.StringList.new([
            "Name (A–Z)", "Newest first", "Oldest first",
            "Resolution (largest first)", "Random order", "Folder groups"
        ]))
        self.sort_selector.set_selected(
            ("name", "newest", "oldest", "resolution", "random", "folder").index(
                self._sort_mode
            )
        )
        self.sort_selector.connect("notify::selected", self._on_sort_selected)
        add_filter_row("Sort by", self.sort_selector)

        add_filter_heading("Filters")
        favorites_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=12
        )
        self._favorites_chip_icon = Gtk.Image.new_from_icon_name(
            "non-starred-symbolic"
        )
        favorites_row.append(self._favorites_chip_icon)
        favorites_label = Gtk.Label(label="Favorites only")
        favorites_label.set_xalign(0.0)
        favorites_label.set_hexpand(True)
        self.favorites_filter = Gtk.Switch()
        self.favorites_filter.set_valign(Gtk.Align.CENTER)
        self.favorites_filter.set_active(self._favorites_only)
        self.favorites_filter.set_tooltip_text(
            "Show only favorite wallpapers"
        )
        favorites_label.set_mnemonic_widget(self.favorites_filter)
        self.favorites_filter.connect(
            "notify::active", self._on_favorites_filter_toggled
        )
        favorites_row.append(favorites_label)
        favorites_row.append(self.favorites_filter)
        filters_content.append(favorites_row)

        self._tag_filter_values = [None]
        self._updating_tag_filter = False
        self.tag_filter = Gtk.DropDown()
        self.tag_filter.set_model(Gtk.StringList.new(["All tags"]))
        self.tag_filter.connect("notify::selected", self._on_tag_filter_changed)
        add_filter_row("Tag", self.tag_filter)

        self._color_families = [None, *FAMILIES]
        self.color_filter = Gtk.DropDown()
        self.color_filter.set_model(Gtk.StringList.new(
            ["All colors", *[name.title() for name in FAMILIES]]
        ))
        self.color_filter.connect("notify::selected", self._on_color_filter_changed)
        add_filter_row("Color", self.color_filter)

        self._collection_selector_values = [None]
        self._updating_collection_selector = False
        self.collection_selector = Gtk.DropDown()
        self.collection_selector.set_model(
            Gtk.StringList.new(["Current folder"])
        )
        self.collection_selector.connect(
            "notify::selected", self._on_collection_selected
        )
        add_filter_row("Collection", self.collection_selector)

        self._recent_paths: list[str] = []
        self._recent_selector = Gtk.DropDown()
        self._recent_selector.set_model(
            Gtk.StringList.new(["No recent wallpapers"])
        )
        self._recent_selector.set_sensitive(False)
        self._recent_selector.set_tooltip_text(
            "Reopen a recently selected wallpaper"
        )
        self._recent_selector.connect(
            "notify::selected", self._on_recent_selected
        )
        add_filter_heading("Recently used")
        add_filter_row("Wallpaper", self._recent_selector)

        # Empty-state message covers both an empty directory and a filter
        # with no matching filenames.
        content_overlay = Gtk.Overlay()
        content_overlay.set_hexpand(True)
        content_overlay.set_vexpand(True)
        self._ambient_background = AmbientBackground()
        # The ambient surface belongs to the window, not just the gallery
        # viewport. Put it behind the complete ToolbarView so it remains
        # continuous under the header, notices, search and bottom actions.
        self.stack.add_css_class("wallmat-gallery-stack")
        content_overlay.set_child(self.stack)
        self._empty_state = Adw.StatusPage()
        self._empty_state.set_icon_name("folder-open-symbolic")
        self._empty_state.set_title("No wallpapers found")
        self._empty_state.set_description(
            "This folder has no supported wallpaper images."
        )
        self._empty_state.set_visible(False)
        content_overlay.add_overlay(self._empty_state)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        content.append(self.search_entry)

        self._recent_paths: list[str] = []
        self._recent_selector = Adw.ComboRow()
        self._recent_selector.set_title("Recent")
        self._recent_selector.set_model(Gtk.StringList.new(["No recent wallpapers"]))
        self._recent_selector.set_sensitive(False)
        self._recent_selector.set_tooltip_text("Reopen a recently selected wallpaper")
        self._recent_selector.connect("notify::selected", self._on_recent_selected)
        filters_group.add(self._recent_selector)

        self._metadata_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=8
        )
        self._metadata_row.set_margin_start(16)
        self._metadata_row.set_margin_end(16)
        self._metadata_row.set_margin_bottom(8)
        self._metadata_label = Gtk.Label()
        self._metadata_label.set_wrap(True)
        self._metadata_label.set_xalign(0.0)
        self._metadata_label.set_hexpand(True)
        self._metadata_label.add_css_class("dim-label")
        self._metadata_label.set_selectable(True)
        self._metadata_row.append(self._metadata_label)
        copy_metadata_button = _icon_button("Copy details", "edit-copy-symbolic")
        copy_metadata_button.add_css_class("flat")
        copy_metadata_button.set_tooltip_text("Copy wallpaper metadata and path")
        copy_metadata_button.connect("clicked", self._on_copy_metadata)
        self._metadata_row.append(copy_metadata_button)
        hide_metadata_button = _icon_button("Hide", "window-close-symbolic")
        hide_metadata_button.add_css_class("flat")
        hide_metadata_button.set_tooltip_text("Hide wallpaper details")
        hide_metadata_button.connect("clicked", self._on_hide_metadata)
        self._metadata_row.append(hide_metadata_button)
        self._metadata_row.set_visible(False)
        content.append(self._metadata_row)

        self._settings_notice = Gtk.Label(
            label=(
                "Wallmat preferences will not persist because its GSettings "
                "schema is unavailable. See schema installation instructions "
                "in README.md."
            )
        )
        self._settings_notice.set_wrap(True)
        self._settings_notice.set_xalign(0.5)
        self._settings_notice.set_margin_start(16)
        self._settings_notice.set_margin_end(16)
        self._settings_notice.set_margin_bottom(8)
        self._settings_notice.add_css_class("dim-label")
        self._settings_notice.set_visible(not self._preference.persistent and not plain)
        content.append(self._settings_notice)

        self._scan_limit_notice = Gtk.Label(
            label=(
                f"Showing the first {MAX_WALLPAPERS:,} wallpapers. "
                "Some images were omitted; choose a narrower folder to browse them."
            )
        )
        self._scan_limit_notice.set_wrap(True)
        self._scan_limit_notice.set_xalign(0.5)
        self._scan_limit_notice.set_margin_start(16)
        self._scan_limit_notice.set_margin_end(16)
        self._scan_limit_notice.set_margin_bottom(8)
        self._scan_limit_notice.add_css_class("info")
        self._scan_limit_notice.set_visible(False)
        content.append(self._scan_limit_notice)

        self._scan_error_notice = Gtk.Label()
        self._scan_error_notice.set_wrap(True)
        self._scan_error_notice.set_xalign(0.0)
        self._scan_error_notice.set_margin_start(16)
        self._scan_error_notice.set_margin_end(16)
        self._scan_error_notice.set_margin_bottom(8)
        self._scan_error_notice.add_css_class("warning")
        self._scan_error_notice.set_visible(False)
        content.append(self._scan_error_notice)

        self._scan_progress_row = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=8
        )
        self._scan_progress_row.set_halign(Gtk.Align.CENTER)
        self._scan_progress_row.set_margin_start(16)
        self._scan_progress_row.set_margin_end(16)
        self._scan_progress_row.set_margin_bottom(8)
        self._scan_spinner = Gtk.Spinner()
        self._scan_progress_row.append(self._scan_spinner)
        self._scan_progress_label = Gtk.Label(
            label="Scanning wallpaper folder… 0 images found"
        )
        self._scan_progress_label.set_xalign(0.0)
        self._scan_progress_label.set_hexpand(True)
        self._scan_progress_row.append(self._scan_progress_label)
        self._cancel_scan_button = Gtk.Button(label="Cancel scan")
        self._cancel_scan_button.set_tooltip_text(
            "Cancel this scan and keep the current wallpaper collection"
        )
        self._cancel_scan_button.connect(
            "clicked", self._on_cancel_scan_clicked
        )
        self._scan_progress_row.append(self._cancel_scan_button)
        self._scan_progress_row.set_visible(False)
        content.append(self._scan_progress_row)
        content.append(content_overlay)

        # FlowBox wraps the action controls when the window is narrow or
        # text scaling increases, instead of clipping a fixed horizontal row.
        action_row = Gtk.FlowBox()
        action_row.set_selection_mode(Gtk.SelectionMode.NONE)
        action_row.set_homogeneous(False)
        action_row.set_max_children_per_line(4)
        action_row.set_min_children_per_line(1)
        action_row.set_row_spacing(8)
        action_row.set_column_spacing(8)
        action_row.set_hexpand(True)
        action_row.set_halign(Gtk.Align.CENTER)
        action_row.set_margin_top(4)
        action_row.set_margin_bottom(8)

        # The first eight layouts retain Ctrl+1..Ctrl+8 shortcuts; all layouts
        # are also available from the header menu gallery-layout submenu.
        self._layout_ids = list(LAYOUT_REGISTRY)
        self._layout_labels = [LAYOUT_REGISTRY[key].display_name
                               for key in self._layout_ids]
        # The secondary actions live in the header bar's menu button.
        self.more_menu_button = self._header_menu_button
        # Shortcut help stays available via '?' only; no button needed.

        self.set_wallpaper_button = _icon_button(
            "Set as wallpaper", "preferences-desktop-wallpaper-symbolic"
        )
        self.set_wallpaper_button.add_css_class("suggested-action")
        self.set_wallpaper_button.set_sensitive(False)
        self.set_wallpaper_button.connect("clicked", self._on_apply_wallpaper)
        self.preview_button = Gtk.Button(icon_name="view-reveal-symbolic")
        self.preview_button.add_css_class("flat")
        self.preview_button.set_tooltip_text(
            "Open a large preview; use the zoom control and scroll to inspect details"
        )
        self.preview_button.set_sensitive(False)
        self.preview_button.connect("clicked", self._on_open_preview)
        self._header_bar.pack_end(self.preview_button)
        self.apply_matugen_button = _icon_button(
            "Apply + Matugen", "color-select-symbolic"
        )
        self.apply_matugen_button.set_sensitive(False)
        self.apply_matugen_button.connect("clicked", self._on_apply_matugen)
        self._apply_actions = []
        self.preview_matugen_button = Gtk.Button(label="Preview Matugen colors…")
        self.preview_matugen_button.set_sensitive(False)
        self.preview_matugen_button.connect("clicked", self._on_preview_matugen)
        self.favorite_button = _icon_button(
            "Add to favorites", "non-starred-symbolic"
        )
        self._favorite_button_icon = self.favorite_button.get_child().get_first_child()
        self._favorite_button_label = self.favorite_button.get_child().get_last_child()
        self.favorite_button.set_sensitive(False)
        self.favorite_button.connect("clicked", self._on_toggle_favorite)
        self.surprise_button = _icon_button(
            "Surprise me", "media-playlist-shuffle-symbolic"
        )
        self.surprise_button.set_tooltip_text(
            "Choose and immediately apply a random wallpaper from the current filtered results"
        )
        self.surprise_button.connect("clicked", self._on_surprise_me)
        # A split action: the primary Set-as-wallpaper button plus a dropdown
        # for the related apply variants. Keep the existing button object as
        # the main half so all sensitivity handling stays unchanged.
        apply_split = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        apply_split.add_css_class("linked")
        apply_split.append(self.set_wallpaper_button)

        apply_menu = Gio.Menu()
        apply_menu.append("Apply wallpaper + Matugen", "win.apply-matugen")
        apply_menu.append("Preview Matugen colors", "win.preview-matugen")
        apply_menu.append("Add to favorites", "win.toggle-favorite")
        apply_menu.append("Surprise me", "win.surprise-me")
        self._apply_dropdown = Gtk.MenuButton(icon_name="pan-down-symbolic")
        self._apply_dropdown.set_tooltip_text("More wallpaper actions")
        self._apply_dropdown.set_menu_model(apply_menu)
        apply_split.append(self._apply_dropdown)

        for name, handler in (
            ("apply-matugen", lambda *_a: self._on_apply_matugen(None)),
            ("preview-matugen", lambda *_a: self._on_preview_matugen(None)),
            ("toggle-favorite", lambda *_a: self._on_toggle_favorite(None)),
            ("surprise-me", lambda *_a: self._on_surprise_me(None)),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
        self._apply_actions = [
            self.lookup_action(name) for name in
            ("apply-matugen", "preview-matugen", "toggle-favorite", "surprise-me")
        ]

        action_row.insert(apply_split, -1)

        # Plain mode is a path picker for shell pipelines, not a desktop
        # wallpaper manager; keep unrelated apply/favorites actions hidden.
        action_row.set_visible(not self._plain)
        content.append(action_row)

        self.auto_rotate_toggle = Gtk.CheckButton(label="Auto-rotate")
        self.auto_rotate_toggle.set_tooltip_text(
            "Apply a random wallpaper from the current filtered results at an interval"
        )
        self.auto_rotate_toggle.connect("toggled", self._on_auto_rotate_toggled)
        self.rotation_interval = Gtk.DropDown.new_from_strings(
            ["1 minute", "5 minutes", "10 minutes", "30 minutes"]
        )
        self.rotation_interval.set_selected(
            ROTATION_INTERVALS.index(self._rotation_interval_seconds)
        )
        self.rotation_interval.set_tooltip_text("Auto-rotation interval")
        self.rotation_interval.connect(
            "notify::selected", self._on_rotation_interval_changed
        )
        self.rotation_previous_button = Gtk.Button(label="Previous")
        self.rotation_previous_button.set_tooltip_text(
            "Reapply the previous wallpaper from saved applied history"
        )
        self.rotation_previous_button.connect(
            "clicked", self._on_rotation_previous
        )
        self.clear_history_button = Gtk.Button(label="Clear history")
        self.clear_history_button.set_tooltip_text(
            "Clear the saved history of applied wallpapers"
        )
        self.clear_history_button.connect(
            "clicked", self._on_clear_applied_history
        )
        self.rotation_next_button = Gtk.Button(label="Next")
        self.rotation_next_button.set_tooltip_text(
            "Apply another random wallpaper from the current filtered results"
        )
        self.rotation_next_button.connect("clicked", self._on_rotation_next)

        self.export_favorites_button = Gtk.Button(label="Export favorites")
        self.export_favorites_button.connect("clicked", self._on_export_favorites)
        self.export_backup_button = Gtk.Button(label="Export backup…")
        self.export_backup_button.connect("clicked", self._on_export_backup)
        self.import_backup_button = Gtk.Button(label="Restore backup…")
        self.import_backup_button.connect("clicked", self._on_import_backup)
        self.manage_tags_button = Gtk.Button(label="Manage tags…")
        self.manage_tags_button.set_sensitive(False)
        self.manage_tags_button.connect("clicked", self._on_manage_tags)
        self.manage_collections_button = Gtk.Button(label="Manage collections…")
        self.manage_collections_button.connect("clicked", self._on_manage_collections)
        self.batch_select_button = Gtk.Button(label="Select multiple…")
        self.batch_select_button.connect("clicked", self._on_batch_select)
        self.manage_schedule_button = Gtk.Button(label="Manage schedules…")
        self.manage_schedule_button.set_tooltip_text(
            "Choose wallpaper sets for times of day"
        )
        self.manage_schedule_button.connect("clicked", self._on_manage_schedule)
        self.browse_catalog_button = Gtk.Button(label="Browse online catalog…")
        self.browse_catalog_button.set_tooltip_text(
            "Opt-in import from Wikimedia Commons"
        )
        self.browse_catalog_button.connect("clicked", self._on_browse_catalog)
        self.remove_missing_favorites_button = Gtk.Button(
            label="Remove missing favorites"
        )
        self.remove_missing_favorites_button.connect(
            "clicked", self._on_remove_missing_favorites
        )

        # Native Adwaita menu: a Gio.Menu model renders proper modelbutton
        # rows with sections, keyboard navigation and theming. Command items
        # are SimpleActions on this window; the two live toggles are stateful
        # actions kept in sync with the existing toggle widgets.
        def add_command(name, label, handler):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
            return (label, f"win.{name}")

        def add_toggle(name, label, widget):
            action = Gio.SimpleAction.new_stateful(
                name, None, GLib.Variant("b", widget.get_active())
            )

            def on_change(_action, value):
                action.set_state(value)
                widget.set_active(value.get_boolean())

            action.connect("change-state", on_change)
            self.add_action(action)
            widget.connect("toggled", lambda w: action.set_state(
                GLib.Variant("b", w.get_active())
            ))
            return (label, f"win.{name}")

        # Keep the toggle widgets alive: existing handlers still drive them
        # (hide-details, seamless mode, rotation lifecycle). They are not in
        # a visible container; the Gio actions proxy their state to the menu.
        self._details_toggle = Gtk.CheckButton(label="Show file details")
        self._details_toggle.connect("toggled", self._on_details_toggled)

        menu = Gio.Menu()
        menu.append(*add_command("open-settings", "Settings…",
                                 lambda *_a: self._on_open_settings(None)))
        gallery_section = Gio.Menu()
        for layout_id, layout_class in LAYOUT_REGISTRY.items():
            action_name = f"layout-{layout_id.replace('_', '-')}"
            layout_action = Gio.SimpleAction.new(action_name, None)
            layout_action.connect(
                "activate",
                lambda *_args, selected_id=layout_id: self._switch_to(selected_id),
            )
            self.add_action(layout_action)
            gallery_section.append(
                layout_class.display_name, f"win.{action_name}"
            )
        menu.append_submenu("Gallery layout", gallery_section)
        menu.append_item(Gio.MenuItem.new(*add_toggle(
            "auto-rotate", "Auto-rotate", self.auto_rotate_toggle)))
        menu.append(*add_command("rotation-previous", "Previous",
                                 lambda *_a: self._on_rotation_previous(None)))
        menu.append(*add_command("rotation-next", "Next",
                                 lambda *_a: self._on_rotation_next(None)))
        menu.append(*add_command("clear-history", "Clear history",
                                 lambda *_a: self._on_clear_history(None)))
        menu.append(*add_command("manage-schedule", "Manage schedules…",
                                 lambda *_a: self._on_manage_schedule(None)))
        menu.append(*add_command("browse-catalog", "Browse online catalog…",
                                 lambda *_a: self._on_browse_catalog(None)))
        menu.append(*add_command("export-favorites", "Export favorites",
                                 lambda *_a: self._on_export_favorites(None)))
        menu.append(*add_command("remove-missing-favorites", "Remove missing favorites",
                                 lambda *_a: self._on_remove_missing_favorites(None)))
        menu.append(*add_command("manage-tags", "Manage tags…",
                                 lambda *_a: self._on_manage_tags(None)))
        menu.append(*add_command("manage-collections", "Manage collections…",
                                 lambda *_a: self._on_manage_collections(None)))
        menu.append(*add_command("batch-select", "Select multiple…",
                                 lambda *_a: self._on_batch_select(None)))
        menu.append_item(Gio.MenuItem.new(*add_toggle(
            "show-file-details", "Show file details", self._details_toggle)))
        self.more_menu_button.set_menu_model(menu)
        self._update_missing_favorites_action()
        # Remember which chrome was visible so seamless mode can restore it.
        self._wallpaper_overlay = content_overlay
        self._chrome_visibility = {
            child: child.get_visible()
            for child in list(content)
            if child is not content_overlay
        }

        self._toolbar_view.set_content(content)
        self._toolbar_view.set_hexpand(True)
        self._toolbar_view.set_vexpand(True)

        window_overlay = Gtk.Overlay()
        window_overlay.set_hexpand(True)
        window_overlay.set_vexpand(True)
        window_overlay.set_child(self._ambient_background)
        window_overlay.add_overlay(self._toolbar_view)
        self.add_css_class("wallmat-ambient-window")
        self.set_content(window_overlay)
        if self._favorites_load_warning and not self._plain:
            GLib.idle_add(self._show_favorites_load_warning)
        if self._tags_load_warning and not self._plain:
            GLib.idle_add(say, self._tags_load_warning)
        if self._collections_load_warning and not self._plain:
            GLib.idle_add(say, self._collections_load_warning)
        self._refresh_tag_filter()
        self._refresh_collection_selector()

        # GTK 4.6+ exposes local file drags through Gdk.FileList. Guard the
        # optional type so older GTK 4 builds can still launch Wallmat.
        if hasattr(Gdk, "FileList"):
            folder_drop = Gtk.DropTarget.new(
                Gdk.FileList.__gtype__, Gdk.DragAction.COPY
            )
            folder_drop.connect("drop", self._on_folder_drop)
            self.add_controller(folder_drop)

        self._connect_setting_changes()

        # self._wallpaper_dir was already resolved from the saved folder or
        # DEFAULT_WALLPAPER_DIR earlier in __init__. Using the raw parameter
        # here crashed on a no-argument launch (GNOME launcher / matugen.fish
        # fallback), leaving a windowless process that owned the app ID.
        self._scan_and_load(self._wallpaper_dir)
        self._refresh_tag_filter()
        self._refresh_collection_selector()
        if not self._plain:
            saved_filter = self._preference.get_string(FILTER_KEY, "")
            if saved_filter:
                self.search_entry.set_text(saved_filter)
                self.search_entry.set_visible(True)

        # An explicit --layout argument always wins over the stored
        # preference — that's the whole point of being able to specify it.
        if initial_layout_id in LAYOUT_REGISTRY:
            initial_id = initial_layout_id
        else:
            initial_id = self._preference.get()
            if initial_id not in LAYOUT_REGISTRY:
                initial_id = DEFAULT_LAYOUT_ID
        self._switch_to(initial_id)

        # Restore selection only when the saved file still exists and is
        # visible under the restored folder and filters. Never let stale
        # settings select a missing or currently filtered-out wallpaper.
        if not self._plain:
            self._refresh_recent_selector()
            saved_path = self._preference.get_string(SELECTED_PATH_KEY, "")
            if saved_path and saved_path in self._paths and os.path.isfile(saved_path):
                active_layout = self._layouts.get(self._current_layout_id)
                if active_layout is not None:
                    active_layout.select_path(saved_path)
                self._on_wallpaper_selected(None, saved_path)

    def _on_open_settings(self, _button):
        """Open the shared preferences pages inside this app as a dialog."""
        from settings import WallmatSettingsApp

        if self._settings_dialog is not None:
            self._settings_dialog.present(self)
            return
        dialog = Adw.PreferencesDialog()
        dialog.set_title("Wallmat Settings")
        settings = WallmatSettingsApp(
            preference=self._preference, window=self
        )
        for page in settings.build_pages():
            dialog.add(page)
        self._settings_dialog = dialog
        dialog.connect("closed", self._on_settings_closed)
        dialog.present(self)

    def _on_settings_closed(self, _dialog):
        self._settings_dialog = None

    def _on_choose_folder(self, _button):
        """Open the platform folder picker without blocking the GTK thread."""
        if hasattr(Gtk, "FileDialog"):
            dialog = Gtk.FileDialog()
            dialog.set_title("Choose wallpaper folder")
            if os.path.isdir(self._wallpaper_dir):
                dialog.set_initial_folder(
                    Gio.File.new_for_path(self._wallpaper_dir)
                )
            dialog.select_folder(
                self, None, self._on_folder_dialog_response
            )
            return

        # Compatibility fallback for GTK versions before Gtk.FileDialog.
        dialog = Gtk.FileChooserNative.new(
            "Choose wallpaper folder",
            self,
            Gtk.FileChooserAction.SELECT_FOLDER,
            "Choose",
            "Cancel",
        )
        if os.path.isdir(self._wallpaper_dir):
            dialog.set_current_folder(
                Gio.File.new_for_path(self._wallpaper_dir)
            )
        dialog.connect("response", self._on_legacy_folder_dialog_response)
        dialog.show()

    def _on_folder_dialog_response(self, dialog, result):
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error as error:
            if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                return
            say(f"Could not choose wallpaper folder: {error}")
            return
        path = folder.get_path() if folder is not None else None
        if not path or not os.path.isdir(path):
            say("Choose a local folder to switch wallpaper directories.")
            return
        self._confirm_folder_switch(path)

    def _on_legacy_folder_dialog_response(self, dialog, response):
        try:
            if response == Gtk.ResponseType.ACCEPT:
                folder = dialog.get_file()
                path = folder.get_path() if folder is not None else None
                if path and os.path.isdir(path):
                    self._confirm_folder_switch(path)
                else:
                    say("Choose a local folder to switch wallpaper directories.")
        finally:
            dialog.destroy()

    def _confirm_folder_switch(self, path):
        path = os.path.abspath(path)
        if path == self._wallpaper_dir:
            say("That wallpaper folder is already open.")
            return
        dialog = Adw.MessageDialog.new(
            self,
            "Switch wallpaper folder?",
            f"Rescan this folder and replace the current wallpaper list?\n\n{path}",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("switch", "Switch folder")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance(
            "switch", Adw.ResponseAppearance.SUGGESTED
        )
        dialog.connect("response", self._on_folder_drop_response, path)
        dialog.present()

    def _on_folder_drop(self, _target, value, _x, _y):
        """Ask before replacing the active wallpaper directory via a file drop."""
        try:
            files = value.get_files()
        except (AttributeError, TypeError):
            say("Drop one wallpaper folder to switch directories.")
            return False

        if len(files) != 1:
            say("Drop exactly one folder to switch wallpaper directories.")
            return False

        path = files[0].get_path()
        if not path or not os.path.isdir(path):
            say("That drop is not a local folder. The wallpaper directory is unchanged.")
            return False

        self._confirm_folder_switch(path)
        return True

    def _on_folder_drop_response(self, dialog, response, path):
        if response != "switch":
            return

        # Keep the current collection visible until the replacement scan
        # succeeds. Starting another scan also cancels any older request.
        self._scan_and_load(os.path.abspath(path))

    def _scan_and_load(self, directory: str):
        """Scan a folder in a worker; apply its result only on the GTK thread."""
        if self._scan_cancel_event is not None:
            self._scan_cancel_event.set()

        self._scan_generation += 1
        generation = self._scan_generation
        cancellation_event = threading.Event()
        self._scan_cancel_event = cancellation_event
        directory = os.path.abspath(directory)

        # GTK/GdkPixbuf loader discovery and settings access stay on the
        # main thread. The worker receives only plain Python values.
        safe_extensions = {".png", ".jpg", ".jpeg", ".webp"}
        supported_exts = {
            f".{extension.lower()}"
            for image_format in GdkPixbuf.Pixbuf.get_formats()
            if not image_format.is_disabled()
            for extension in image_format.get_extensions()
            if f".{extension.lower()}" in safe_extensions
        }
        self._supported_exts = supported_exts
        scan_depth = self._preference.get_int(
            SCAN_DEPTH_KEY, DEFAULT_SCAN_DEPTH
        )
        if not 0 <= scan_depth <= MAX_SCAN_DEPTH:
            scan_depth = DEFAULT_SCAN_DEPTH

        def run_scan():
            try:
                result = scan_wallpapers(
                    directory,
                    supported_exts,
                    max_wallpapers=MAX_WALLPAPERS,
                    max_depth=scan_depth,
                    cancellation_event=cancellation_event,
                    progress_callback=lambda count: GLib.idle_add(
                        self._update_scan_progress, generation, count
                    ),
                )
            except ScanCancelled:
                return
            except Exception as error:
                GLib.idle_add(
                    self._on_scan_complete, generation, directory,
                    None, [], False, error,
                )
                return
            if not cancellation_event.is_set():
                # One extra metadata pass in the worker replaces thousands of
                # main-thread stat() calls during later sorts/filtering.
                mtimes = scan_wallpaper_metadata(result[0])
                GLib.idle_add(
                    self._on_scan_complete, generation, directory,
                    result[0], result[1], result[2], None, mtimes,
                )

        self._scan_progress_label.set_text(
            "Scanning wallpaper folder… 0 images found"
        )
        self._scan_spinner.start()
        self._scan_progress_row.set_visible(True)
        self._scan_thread = threading.Thread(
            target=run_scan,
            name=f"wallmat-scan-{generation}",
            daemon=True,
        )
        self._scan_thread.start()

    def _update_scan_progress(self, generation, count):
        if generation != self._scan_generation:
            return False
        self._scan_progress_label.set_text(
            f"Scanning wallpaper folder… {count:,} images found"
        )
        return False

    def _on_cancel_scan_clicked(self, _button):
        if self._scan_cancel_event is None:
            return
        self._scan_cancel_event.set()
        self._scan_generation += 1
        self._scan_cancel_event = None
        self._scan_thread = None
        self._scan_spinner.stop()
        self._scan_progress_row.set_visible(False)
        if self._plain:
            self.get_application().plain_exit_code = CANCELLED
            self.get_application().quit()
        else:
            say("Wallpaper scan canceled; the current collection was kept.")

    def _set_window_title(self, title: str, subtitle: str = ""):
        """Keep the WM title and the header title/subtitle in sync."""
        self.set_title(title if not subtitle else f"{title} — {subtitle}")
        self._window_title.set_title(title)
        self._window_title.set_subtitle(subtitle)

    def _on_scan_complete(
        self, generation, directory, paths, scan_errors, truncated, error,
        mtimes=None,
    ):
        """Commit a completed scan to the UI if it is still the newest one."""
        if generation != self._scan_generation:
            return False
        self._scan_thread = None
        self._scan_cancel_event = None
        self._scan_spinner.stop()
        self._scan_progress_row.set_visible(False)

        switching_folder = directory != self._wallpaper_dir
        if error is not None:
            message = f"Could not scan wallpaper folder {directory}: {error}"
            if self._plain:
                print(message, file=sys.stderr)
                self.get_application().plain_exit_code = SCAN_FAILED
                self.get_application().quit()
            else:
                say(message)
            return False

        # A failed replacement must not discard the currently displayed
        # collection. An empty, successfully scanned directory is valid.
        if switching_folder and not paths and scan_errors:
            say(
                "Could not read the selected wallpaper folder; "
                "the current collection was kept."
            )
            for scan_error in scan_errors:
                print(f"Wallpaper scan warning: {scan_error}", file=sys.stderr)
            return False

        if switching_folder:
            self._active_collection = None
            self._wallpaper_dir = directory
            if not self._plain:
                self._preference.set_string(LAST_FOLDER_KEY, directory)
            self._favorites = set()
            try:
                with open(self._favorites_file, "r", encoding="utf-8") as handle:
                    self._favorites = decode_favorites(
                        json.load(handle), self._wallpaper_dir
                    )
            except FileNotFoundError:
                pass
            except (OSError, json.JSONDecodeError, ValueError) as favorite_error:
                say(f"Could not reload favorites for this folder: {favorite_error}")
            self._tags = {}
            try:
                with open(self._tags_file, "r", encoding="utf-8") as handle:
                    self._tags = decode_tags(json.load(handle), self._wallpaper_dir)
            except FileNotFoundError:
                pass
            except (OSError, json.JSONDecodeError, ValueError) as tag_error:
                say(f"Could not reload wallpaper tags for this folder: {tag_error}")
            self._refresh_tag_filter()
            self.search_entry.set_text("")
            self.favorites_filter.set_active(False)

        self._scan_errors = list(scan_errors)
        self._folder_paths = list(paths)
        self._all_paths = list(paths)
        self._mtime_index = mtimes if mtimes is not None else {}
        # Image dimensions are fingerprinted by (mtime, size); a new scan can
        # replace files with matching fingerprints, so drop stale entries.
        self._resolution_cache.clear()
        self._refresh_tag_filter()
        self._refresh_collection_selector()
        self._random_order = self._make_random_order(self._all_paths)
        self._paths = list(self._all_paths)
        self._restore_applied_history()
        # Precompute color palettes in the background so choosing a color
        # family later applies instantly instead of leaving an empty grid
        # while hundreds of thumbnails are decoded on demand.
        self._start_palette_scan(silent=True)

        folder_label = os.path.basename(directory.rstrip(os.sep)) or directory
        count_label = str(len(self._all_paths))
        cap_label = f" — showing first {MAX_WALLPAPERS}" if truncated else ""
        self._set_window_title(
            "Wallmat",
            f"{folder_label} · {count_label} wallpapers{cap_label}",
        )
        self._scan_limit_notice.set_visible(truncated)
        if truncated:
            print(
                f"Wallpaper scan limit reached ({MAX_WALLPAPERS}); "
                "additional supported images may have been omitted.",
                file=sys.stderr,
            )

        self._scan_error_notice.set_visible(bool(scan_errors) and not self._plain)
        if scan_errors:
            visible_errors = scan_errors[:3]
            details = "\n".join(visible_errors)
            if len(scan_errors) > len(visible_errors):
                details += (
                    f"\n…and {len(scan_errors) - len(visible_errors)} "
                    "more folder error(s)"
                )
            self._scan_error_notice.set_text(
                f"Some wallpaper folders could not be scanned:\n{details}"
            )
            for scan_error in scan_errors:
                print(f"Wallpaper scan warning: {scan_error}", file=sys.stderr)

        if self._color_filter:
            self._start_palette_scan()
        self._refresh_filtered_paths()
        if not self._plain:
            self._refresh_recent_selector()
            saved_path = self._preference.get_string(SELECTED_PATH_KEY, "")
            if (
                saved_path
                and saved_path in self._paths
                and os.path.isfile(saved_path)
            ):
                active_layout = self._layouts.get(self._current_layout_id)
                if active_layout is not None:
                    active_layout.select_path(saved_path)
                self._on_wallpaper_selected(None, saved_path)
        elif not self._all_paths:
            print(
                f"No wallpapers found under {directory}; pass a readable "
                "directory containing supported images.",
                file=sys.stderr,
            )
            self.get_application().plain_exit_code = SCAN_FAILED
            self.get_application().quit()

        if switching_folder:
            say(f"Wallpaper folder changed: {directory}")
        return False

    def _modified_timestamp(self, path: str) -> float:
        fingerprint = self._mtime_index.get(path)
        if fingerprint is not None:
            return fingerprint[0] / 1_000_000_000.0
        # Collection paths and files replaced after the scan are not in the
        # index; fall back to a single direct stat for those.
        try:
            return os.path.getmtime(path)
        except OSError:
            # A file can disappear between scanning and sorting.
            return 0.0

    def _image_dimensions(self, path: str) -> tuple[int, int] | None:
        """Read image dimensions from its header and cache by file fingerprint."""
        try:
            stat = os.stat(path)
        except OSError:
            return None
        fingerprint = (stat.st_mtime_ns, stat.st_size)
        cached = self._resolution_cache.get(path)
        if cached and cached[0] == fingerprint:
            return cached[1]
        dimensions = None
        try:
            info = GdkPixbuf.Pixbuf.get_file_info(path)
            if info and info[1] > 0 and info[2] > 0:
                dimensions = (info[1], info[2])
        except (GLib.Error, OSError, TypeError):
            pass
        self._resolution_cache[path] = (fingerprint, dimensions)
        return dimensions

    def _on_sort_selected(self, dropdown, _pspec):
        modes = ("name", "newest", "oldest", "resolution", "random", "folder")
        selected = dropdown.get_selected()
        if selected >= len(modes):
            return
        new_mode = modes[selected]
        if new_mode == "random" and self._sort_mode != "random":
            self._random_order = self._make_random_order(self._all_paths)
        self._sort_mode = new_mode
        if not self._plain:
            self._preference.set_string(SORT_KEY, new_mode)
        self._refresh_filtered_paths()

    def _connect_setting_changes(self):
        """Apply settings changed by the standalone settings app live."""
        self._preference.connect_changed(SORT_KEY, self._external_sort_changed)
        self._preference.connect_changed(
            FAVORITES_ONLY_KEY, self._external_favorites_changed
        )
        self._preference.connect_changed(SCAN_DEPTH_KEY, self._external_scan_depth_changed)
        self._preference.connect_changed(
            AUTO_ROTATE_INTERVAL_KEY, self._external_interval_changed
        )
        self._preference.connect_changed(
            MATUGEN_ARGS_KEY, self._external_matugen_changed
        )
        self._preference.connect_changed(
            ROTATION_SCHEDULE_KEY, lambda: self._on_schedule_changed()
        )
        self._preference.connect_changed(CACHE_LIMIT_KEY, self._external_cache_limit)
        self._preference.connect_changed(SEAMLESS_KEY, self._external_seamless_changed)
        self._preference.connect_changed(SHOW_HELP_TEXT_KEY, self._apply_hint_visibility)
        self._preference.connect_changed(
            SEAMLESS_BACKDROP_KEY, self._external_backdrop_changed
        )
        self._external_cache_limit()
        self._apply_seamless()
        self._on_schedule_changed()
        if not self._matugen_args_explicit:
            self._external_matugen_changed()

    def _external_sort_changed(self):
        mode = self._preference.get_string(SORT_KEY, "name")
        modes = ("name", "newest", "oldest", "resolution", "random", "folder")
        if mode not in modes:
            return
        self._sort_mode = mode
        self.sort_selector.set_selected(modes.index(mode))
        self._refresh_filtered_paths()

    def _external_favorites_changed(self):
        active = self._preference.get_boolean(FAVORITES_ONLY_KEY, False)
        self._favorites_only = active
        self.favorites_filter.set_active(active)
        self._refresh_filtered_paths()

    def _external_scan_depth_changed(self):
        # The depth is read at scan time; rescan the current folder.
        self._scan_and_load(self._wallpaper_dir)

    def _external_interval_changed(self):
        seconds = self._preference.get_int(
            AUTO_ROTATE_INTERVAL_KEY, DEFAULT_ROTATION_INTERVAL
        )
        if seconds in ROTATION_INTERVALS:
            self.rotation_interval.set_selected(ROTATION_INTERVALS.index(seconds))

    def _external_matugen_changed(self):
        if self._matugen_args_explicit:
            return  # --matugen-args on the command line wins
        self._matugen_args = shlex.split(
            self._preference.get_string(MATUGEN_ARGS_KEY,
                                        "--type scheme-smart --mode dark")
        )

    def _external_cache_limit(self):
        set_cache_limit_mb(self._preference.get_int(CACHE_LIMIT_KEY, 512))

    def _external_seamless_changed(self):
        self._apply_seamless()
        say("Seamless mode "
            + ("enabled" if self._preference.get_boolean(SEAMLESS_KEY, False)
               else "disabled"))

    def _external_backdrop_changed(self):
        self._apply_seamless()
        say("Backdrop: " + self._preference.get_string(
            SEAMLESS_BACKDROP_KEY, "blurred"
        ))

    def _apply_seamless(self):
        enabled = self._preference.get_boolean(SEAMLESS_KEY, False)
        backdrop = self._preference.get_string(SEAMLESS_BACKDROP_KEY, "blurred")
        if backdrop not in ("transparent", "blurred"):
            backdrop = "blurred"
        for css_class in ("wallmat-seamless", "wallmat-backdrop-blurred",
                          "wallmat-backdrop-transparent"):
            if css_class in self.get_css_classes():
                self.remove_css_class(css_class)
        # The backdrop is always see-through/frosted — the solid window
        # background is never used. The mode only decides whether controls
        # stay visible.
        self.add_css_class(f"wallmat-backdrop-{backdrop}")
        if enabled:
            self.add_css_class("wallmat-seamless")
        for widget, was_visible in self._chrome_visibility.items():
            widget.set_visible(was_visible and not enabled)
        self._header_bar.set_visible(not self._plain and not enabled)
        self._apply_hint_visibility()
        if enabled:
            # Keep keyboard focus inside the wallpaper view.
            self.stack.grab_focus()

    def _apply_hint_visibility(self):
        seamless = self._preference.get_boolean(SEAMLESS_KEY, False)
        show_help = self._preference.get_boolean(SHOW_HELP_TEXT_KEY, True)
        for layout in self._layouts.values():
            hint = getattr(layout, "hint_label", None)
            if hint is not None:
                hint.set_visible(show_help and not seamless)

    def _set_search_visible(self, visible: bool):
        """Show/hide the search chip and keep the header toggle in sync."""
        self.search_entry.set_visible(visible)
        if self._search_toggle.get_active() != visible:
            self._search_toggle.set_active(visible)
        if visible:
            self.search_entry.grab_focus()
        else:
            self.search_entry.set_text("")
            self.stack.grab_focus()

    def _on_search_toggle(self, button):
        self._set_search_visible(button.get_active())

    def _on_search_changed(self, entry):
        if not self._plain:
            self._preference.set_string(FILTER_KEY, entry.get_text())
        # Debounce the expensive re-sort + model rebuild. Persisting the text
        # above is cheap; recomputing the whole filtered list per keystroke is
        # not, especially with date/resolution sorts over a large folder.
        if self._search_timeout_id is not None:
            GLib.source_remove(self._search_timeout_id)
        self._search_timeout_id = GLib.timeout_add(
            SEARCH_DEBOUNCE_MS, self._debounced_search_refresh
        )

    def _debounced_search_refresh(self):
        self._search_timeout_id = None
        self._refresh_filtered_paths()
        return GLib.SOURCE_REMOVE

    def _on_favorites_filter_toggled(self, button, _pspec=None):
        self._favorites_only = button.get_active()
        if not self._plain:
            self._preference.set_boolean(
                FAVORITES_ONLY_KEY, self._favorites_only
            )
        self._refresh_filtered_paths()

    def _on_collection_selected(self, dropdown, _pspec):
        if self._updating_collection_selector:
            return
        selected_index = dropdown.get_selected()
        collection = (
            self._collection_selector_values[selected_index]
            if selected_index < len(self._collection_selector_values) else None
        )
        if collection != self._active_collection:
            self._activate_collection(collection)

    def _activate_collection(self, collection):
        self._active_collection = collection
        if collection is None:
            self._all_paths = list(self._folder_paths)
            folder_label = os.path.basename(self._wallpaper_dir.rstrip(os.sep)) or self._wallpaper_dir
            self._set_window_title(
                "Wallmat",
                f"{folder_label} · {len(self._all_paths)} wallpapers",
            )
        else:
            saved_paths = self._collections.get(collection, [])
            self._all_paths = [path for path in saved_paths if os.path.isfile(path)]
            missing = len(saved_paths) - len(self._all_paths)
            self._set_window_title(
                "Wallmat",
                f"{collection} · {len(self._all_paths)} wallpapers",
            )
            if missing:
                say(f"{missing} missing wallpaper(s) in collection {collection!r} were skipped.")
        self._random_order = self._make_random_order(self._all_paths)
        self._selected_path = None
        self._ambient_background.set_wallpaper(None)
        for button in (
            self.manage_tags_button, self.favorite_button,
            self.export_favorites_button, self.preview_button,
            self.set_wallpaper_button, self.apply_matugen_button,
            self.preview_matugen_button,
        ):
            button.set_sensitive(False)
        self._restore_applied_history()
        self._refresh_tag_filter()
        self._refresh_filtered_paths()
        say(f"Showing {collection or 'current folder'}: {len(self._all_paths)} wallpaper(s).")

    def _refresh_collection_selector(self):
        if not hasattr(self, "collection_selector"):
            return
        names = sorted(self._collections, key=str.casefold)
        if self._active_collection not in names:
            self._active_collection = None
        self._collection_selector_values = [None, *names]
        self._updating_collection_selector = True
        try:
            self.collection_selector.set_model(
                Gtk.StringList.new(["Current folder", *names])
            )
            selected = (
                self._collection_selector_values.index(self._active_collection)
                if self._active_collection in self._collection_selector_values else 0
            )
            self.collection_selector.set_selected(selected)
        finally:
            self._updating_collection_selector = False

    def _on_tag_filter_changed(self, dropdown, _pspec):
        if not self._updating_tag_filter:
            self._refresh_filtered_paths()

    def _on_color_filter_changed(self, dropdown, _pspec):
        selected = dropdown.get_selected()
        self._color_filter = (
            self._color_families[selected]
            if selected < len(self._color_families) else None
        )
        if self._color_filter:
            self._start_palette_scan()
        self._refresh_filtered_paths()

    def _start_palette_scan(self, silent=False):
        """Compute palettes for uncached files in a worker thread."""
        self._palette_scan_silent = silent
        stats = {}
        # Reuse the same cached thumbnails the layouts already generate.
        # Decoding those WebPs is far cheaper than full-size photos.
        thumb_dir = os.path.expanduser("~/.cache/wallpaper-chooser/thumbs")
        for path in self._all_paths:
            try:
                stat = os.stat(path)
            except OSError:
                continue
            fingerprint = (stat.st_mtime_ns, stat.st_size)
            if self._palette_cache.get(path, fingerprint) is None:
                key = f"{path}:{fingerprint[0]}:{fingerprint[1]}:480"
                digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
                stats[path] = (fingerprint, os.path.join(thumb_dir, digest + ".webp"))
        if not stats:
            return
        # Load GdkPixbuf on the main thread so the worker only uses the
        # already-cached module instead of importing GI concurrently.
        try:
            ensure_pixbuf_loaded()
        except Exception as error:
            say(f"Image decoding is unavailable for color filtering: {error}")
            return
        self._palette_generation += 1
        generation = self._palette_generation
        self._palette_scanning = True
        if not silent:
            self._scan_progress_label.set_text("Analyzing wallpaper colors…")
            self._scan_spinner.start()
            self._scan_progress_row.set_visible(True)

        def work():
            batch = []
            try:
                for path, (fingerprint, cache_path) in stats.items():
                    if generation != self._palette_generation:
                        break
                    try:
                        families = extract_families(path, cache_path=cache_path)
                    except Exception as error:
                        # A single unreadable or unsupported image must not
                        # abort the whole palette scan.
                        print(f"Wallmat palette: skipped {path}: {error}",
                              file=sys.stderr)
                        families = frozenset()
                    batch.append((path, fingerprint, families))
                    if len(batch) >= 10:
                        GLib.idle_add(self._palettes_ready, generation, batch)
                        batch = []
                if batch:
                    GLib.idle_add(self._palettes_ready, generation, batch)
                GLib.idle_add(self._palette_scan_done, generation)
            except Exception as error:
                print(f"Wallmat palette worker failed: {error}", file=sys.stderr)
                GLib.idle_add(self._palette_scan_done, generation)

        threading.Thread(
            target=work, daemon=True, name=f"wallmat-palette-{generation}"
        ).start()

    def _palettes_ready(self, generation, batch):
        if generation != self._palette_generation:
            return GLib.SOURCE_REMOVE
        for path, fingerprint, families in batch:
            self._palette_cache.put(path, fingerprint, families)
        if not self._palette_scan_silent:
            self._scan_progress_label.set_text(
                f"Analyzing wallpaper colors… {len(self._palette_cache)} images"
            )
        # Cache silently; the view is rebuilt once when the scan completes.
        return GLib.SOURCE_REMOVE

    def _palette_scan_done(self, generation):
        if generation != self._palette_generation:
            return GLib.SOURCE_REMOVE
        self._palette_scanning = False
        self._scan_spinner.stop()
        self._scan_progress_row.set_visible(False)
        if not self._palette_scan_silent:
            self._refresh_filtered_paths()
        return GLib.SOURCE_REMOVE

    def _refresh_tag_filter(self):
        if not hasattr(self, "tag_filter"):
            return
        selected_index = self.tag_filter.get_selected()
        selected_tag = (
            self._tag_filter_values[selected_index]
            if selected_index < len(self._tag_filter_values) else None
        )
        available_paths = set(getattr(self, "_all_paths", []))
        tags = sorted(
            {
                tag
                for path, assigned in self._tags.items()
                if path in available_paths
                for tag in assigned
            },
            key=str.casefold,
        )
        self._tag_filter_values = [None, *tags]
        self._updating_tag_filter = True
        try:
            self.tag_filter.set_model(Gtk.StringList.new(["All tags", *tags]))
            selected = next(
                (i for i, tag in enumerate(self._tag_filter_values)
                 if tag is not None and selected_tag is not None
                 and tag.casefold() == selected_tag.casefold()),
                0,
            )
            self.tag_filter.set_selected(selected)
        finally:
            self._updating_tag_filter = False

    def _update_filters_badge(self):
        """Show how many filters are active on the Filters button."""
        count = 0
        if self._favorites_only:
            count += 1
        if self.tag_filter.get_selected() > 0:
            count += 1
        if self._color_filter:
            count += 1
        if self._active_collection:
            count += 1
        if self.sort_selector.get_selected() != 0:
            count += 1
        if self.search_entry.get_text().strip():
            count += 1
        self._filters_label.set_label(f"{count}" if count else "")
        self._filters_label.set_visible(bool(count))
        self.filters_button.set_tooltip_text(
            f"Sort and filter wallpapers ({count} active)" if count
            else "Sort and filter wallpapers"
        )

    def _refresh_filtered_paths(self):
        self._update_filters_badge()
        query = self.search_entry.get_text().strip().casefold()
        if self._sort_mode == "newest":
            paths = sorted(
                self._all_paths,
                key=lambda path: (self._modified_timestamp(path), path.casefold()),
                reverse=True,
            )
        elif self._sort_mode == "oldest":
            paths = sorted(
                self._all_paths,
                key=lambda path: (self._modified_timestamp(path), path.casefold()),
            )
        elif self._sort_mode == "resolution":
            paths = sort_by_resolution(self._all_paths, self._image_dimensions)
        elif self._sort_mode == "random":
            paths = self._random_order
        elif self._sort_mode == "folder":
            def folder_key(path):
                relative = os.path.relpath(path, self._wallpaper_dir)
                parts = relative.split(os.sep)
                folder = parts[0] if len(parts) > 1 else ""
                return (folder.casefold(), path.casefold())
            paths = sorted(self._all_paths, key=folder_key)
        else:
            paths = sorted(self._all_paths, key=lambda path: path.casefold())
        selected_tag_index = self.tag_filter.get_selected()
        selected_tag = (
            self._tag_filter_values[selected_tag_index]
            if selected_tag_index < len(self._tag_filter_values) else None
        )

        def palette_for(path):
            fingerprint = self._mtime_index.get(path)
            if fingerprint is None:
                return None
            return self._palette_cache.get(path, fingerprint)

        paths = apply_filters(
            paths,
            favorites=self._favorites if self._favorites_only else (),
            tags=self._tags,
            tag=selected_tag,
            color_family=(
                self._color_filter
                if not getattr(self, "_palette_scanning", False) else None
            ),
            palette_for=palette_for,
            query=query,
            root=self._wallpaper_dir,
        )
        new_paths = list(paths)
        paths_changed = not getattr(self, "_layouts_populated", False) or new_paths != self._paths
        self._paths = new_paths

        if paths_changed:
            self._layouts_populated = True
            for layout_id, layout in self._layouts.items():
                if layout_id == self._current_layout_id:
                    layout.load_wallpapers(self._paths)
                else:
                    # Refresh inactive layouts only when the user switches to
                    # them, keeping rapid search edits from doing hidden work.
                    self._stale_layouts.add(layout_id)

        self._empty_state.set_visible(not self._paths)
        has_query = bool(query)
        if not self._all_paths and self._scan_errors:
            self._empty_state.set_title("Could not read wallpaper folder")
            self._empty_state.set_description(
                "Check that the selected folder exists and that you have "
                "permission to read it. See the warning above for details."
            )
        else:
            no_results_title = (
                "No matching wallpapers" if has_query
                else "No favorite wallpapers" if self._favorites_only
                else "No wallpapers found"
            )
            self._empty_state.set_title(no_results_title)
            if self._favorites_only and not self._paths:
                self._empty_state.set_description(
                    "Try adding favorites or turn off the Favorites only filter."
                )
            else:
                self._empty_state.set_description(
                    "Try a different filename or folder filter."
                    if has_query else "This folder has no supported wallpaper images."
                )

    def _load_layout_positions(self) -> dict:
        try:
            data = json.loads(
                self._preference.get_string(LAYOUT_POSITIONS_KEY, "{}")
            )
        except (ValueError, TypeError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {
            name: index for name, index in data.items()
            if isinstance(name, str) and type(index) is int and index >= 0
        }

    def _save_layout_position(self, layout_id: str, index: int):
        positions = self._load_layout_positions()
        positions[layout_id] = index
        self._preference.set_string(
            LAYOUT_POSITIONS_KEY,
            json.dumps(positions, sort_keys=True),
        )

    def _restore_layout_position(self, layout, index):
        count = len(getattr(layout, "_paths", []))
        if count and index < count:
            layout.restore_position(index)

    def _switch_to(self, layout_id: str):
        if layout_id == self._current_layout_id:
            return
        if layout_id not in LAYOUT_REGISTRY:
            return
        # The first switch happens before the saved wallpaper path is
        # restored; let that take priority on startup.
        restoring_initial = self._current_layout_id is None

        if self._current_layout_id is not None:
            old_layout = self._layouts.get(self._current_layout_id)
            if old_layout is not None:
                old_position = old_layout.get_position()
                if old_position is not None:
                    self._save_layout_position(self._current_layout_id, old_position)
                old_layout.on_deactivate()

        if layout_id not in self._layouts:
            layout = LAYOUT_REGISTRY[layout_id]()
            layout.connect("wallpaper-selected", self._on_wallpaper_selected)
            layout.connect("wallpaper-focused", self._on_wallpaper_focused)
            widget = layout.get_widget()  # build() happens here, lazily
            layout.load_wallpapers(self._paths)
            self.stack.add_named(widget, layout_id)
            self._layouts[layout_id] = layout
        else:
            layout = self._layouts[layout_id]
            if layout_id in self._stale_layouts:
                layout.load_wallpapers(self._paths)
                self._stale_layouts.discard(layout_id)

        self.stack.set_visible_child_name(layout_id)
        layout.on_activate()
        focused_path = layout.get_focused_path()
        if focused_path:
            self._on_wallpaper_focused(layout, focused_path)
        self._apply_hint_visibility()
        saved_index = None if restoring_initial else self._load_layout_positions().get(layout_id)
        if saved_index is not None:
            GLib.idle_add(self._restore_layout_position, layout, saved_index)
        self._current_layout_id = layout_id
        if not self._plain:
            self._preference.set(layout_id)

    def _register_display_css(self, display):
        if display is None:
            return
        register_focus_colors(display)
        # APPLICATION priority outranks the user's global gtk.css, so a
        # custom theme with an opaque window background cannot override
        # Wallmat's transparent backdrop.
        register_css_once("wallmat-seamless", display, _SEAMLESS_CSS,
                          Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        register_css_once(
            "wallmat-gallery-surface", display, _GALLERY_SURFACE_CSS,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _register_focus_colors(self, window):
        display = self.get_display()
        self._register_display_css(display)
        # GTK may mark the toplevel as fully opaque, which makes the
        # compositor ignore our transparent CSS background. Clearing the
        # opaque region lets the desktop show through.
        for delay in (0, 100, 500, 1500):
            GLib.timeout_add(delay, self._clear_opaque_region)

    def _clear_opaque_region(self):
        surface = self.get_surface()
        if surface is not None:
            try:
                surface.set_opaque_region(None)
            except (AttributeError, TypeError, GLib.Error):
                pass
        return GLib.SOURCE_REMOVE

    def _on_wallpaper_focused(self, layout, path):
        # Plain mode uses the same focused-wallpaper backdrop as gallery mode.
        self._ambient_background.set_wallpaper(path)

    def _on_wallpaper_selected(self, layout, path):
        if self._plain:
            set_quiet(True)  # re-assert; guards against any late prints
            print(path, flush=True)
            self.get_application().plain_exit_code = SUCCESS
            self.close()
            return
        self._selected_path = path
        self._preference.set_string(SELECTED_PATH_KEY, path)
        self.manage_tags_button.set_sensitive(os.path.isfile(path))
        self._load_selected_metadata(path)
        self.preview_button.set_sensitive(os.path.isfile(path))
        self.set_wallpaper_button.set_sensitive(not self._portal_request_pending)
        self.apply_matugen_button.set_sensitive(True)
        self.preview_matugen_button.set_sensitive(os.path.isfile(path))
        self.favorite_button.set_sensitive(True)
        for action in self._apply_actions:
            action.set_enabled(True)
        self.export_favorites_button.set_sensitive(True)
        self._update_favorite_button()
        say(f"Selected: {path}")

    def _restore_applied_history(self):
        saved = self._preference.get_strv(APPLIED_HISTORY_KEY)
        self._rotation_history = for_collection(
            saved, self._all_paths, MAX_APPLIED_HISTORY
        )
        self._rotation_history_index = len(self._rotation_history) - 1
        self._update_clear_history_button()

    def _record_applied_history(self, path: str):
        if self._history_navigation:
            try:
                self._rotation_history_index = self._rotation_history.index(path)
            except ValueError:
                pass
            return
        saved = self._preference.get_strv(APPLIED_HISTORY_KEY)
        updated = append_applied(saved, path, MAX_APPLIED_HISTORY)
        self._preference.set_strv(APPLIED_HISTORY_KEY, updated)
        self._rotation_history = for_collection(
            updated, self._all_paths, MAX_APPLIED_HISTORY
        )
        self._rotation_history_index = len(self._rotation_history) - 1
        self._update_clear_history_button()

    def _update_clear_history_button(self):
        if hasattr(self, "clear_history_button"):
            has_history = bool(
                self._preference.get_strv(APPLIED_HISTORY_KEY)
                or self._preference.get_strv(RECENT_PATHS_KEY)
            )
            self.clear_history_button.set_sensitive(has_history)
            self.rotation_previous_button.set_sensitive(
                self._rotation_history_index > 0
            )

    def _on_clear_applied_history(self, _button):
        self._preference.set_strv(APPLIED_HISTORY_KEY, [])
        self._preference.set_strv(RECENT_PATHS_KEY, [])
        self._rotation_history = []
        self._rotation_history_index = -1
        self._refresh_recent_selector()
        self._update_clear_history_button()
        say("Applied wallpaper history cleared.")

    def _refresh_recent_selector(self):
        """Show existing recent wallpapers available in the scanned folder."""
        saved = self._preference.get_strv(RECENT_PATHS_KEY)
        self._recent_paths = [
            path for path in saved
            if isinstance(path, str) and os.path.isfile(path)
            and path in self._all_paths
        ][:MAX_RECENT_WALLPAPERS]
        labels = []
        for path in self._recent_paths:
            parent = os.path.basename(os.path.dirname(path))
            name = os.path.basename(path)
            labels.append(f"{name} — {parent}" if parent else name)
        self._recent_selector.set_model(
            Gtk.StringList.new(labels or ["No recent wallpapers"])
        )
        self._recent_selector.set_selected(Gtk.INVALID_LIST_POSITION)
        self._recent_selector.set_sensitive(bool(labels))

    def _remember_recent_path(self, path: str):
        if not os.path.isfile(path):
            return
        saved = self._preference.get_strv(RECENT_PATHS_KEY)
        recent = [path] + [item for item in saved if item != path and isinstance(item, str)]
        recent = [item for item in recent if os.path.isfile(item)][:MAX_RECENT_WALLPAPERS]
        self._preference.set_strv(RECENT_PATHS_KEY, recent)
        self._refresh_recent_selector()

    def _on_recent_selected(self, dropdown, _pspec):
        if self._plain:
            return
        position = dropdown.get_selected()
        if position == Gtk.INVALID_LIST_POSITION or position >= len(self._recent_paths):
            return
        path = self._recent_paths[position]
        if not os.path.isfile(path):
            self._refresh_recent_selector()
            say("That recent wallpaper is no longer available.")
            return
        if path not in self._all_paths:
            say("That wallpaper is outside the currently opened folder.")
            return
        if path not in self._paths:
            # A recent item may be hidden by the current text or favorites
            # filter. Clear both filters so the selected item becomes visible.
            self.search_entry.set_text("")
            self.favorites_filter.set_active(False)
            self._refresh_filtered_paths()
        layout = self._layouts.get(self._current_layout_id)
        if layout is not None:
            layout.select_path(path)
        self._on_wallpaper_selected(layout, path)

    def _load_selected_metadata(self, path: str):
        """Read image metadata off the GTK thread and ignore stale results."""
        if self._plain:
            return
        # The details stay in the label but the row is opt-in from the menu.
        self._metadata_label.set_text("Loading wallpaper details…")

        def inspect_file():
            try:
                stat = os.stat(path)
                image_format, width, height = GdkPixbuf.Pixbuf.get_file_info(path)
                if width <= 0 or height <= 0:
                    raise OSError("Image dimensions are unavailable")
                size = stat.st_size
                if size < 1024 * 1024:
                    size_text = f"{size / 1024:.1f} KiB"
                else:
                    size_text = f"{size / (1024 * 1024):.2f} MiB"
                modified = __import__("datetime").datetime.fromtimestamp(
                    stat.st_mtime
                ).astimezone().strftime("%Y-%m-%d %H:%M")
                ratio = width / height
                format_name = (
                    image_format.get_name() if image_format else "Unknown format"
                )
                details = (
                    f"{width} × {height} px · {format_name} · "
                    f"{ratio:.3f}:1 · {size_text} · Modified {modified}\n{path}"
                )
            except (GLib.Error, OSError, TypeError, ValueError) as error:
                details = f"Could not read wallpaper metadata: {error}\n{path}"

            def update_label():
                if self._selected_path == path:
                    self._metadata_label.set_text(details)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(update_label)

        threading.Thread(target=inspect_file, daemon=True).start()

    def _on_copy_metadata(self, _button):
        display = Gdk.Display.get_default()
        if display is None:
            say("Clipboard is unavailable.")
            return
        display.get_clipboard().set(self._metadata_label.get_text())
        say("Wallpaper details copied.")

    def _on_details_toggled(self, button):
        self._metadata_row.set_visible(
            button.get_active() and bool(self._selected_path)
        )

    def _on_hide_metadata(self, _button):
        self._metadata_row.set_visible(False)
        if self._details_toggle.get_active():
            self._details_toggle.set_active(False)

    def _update_favorite_button(self):
        is_favorite = self._selected_path in self._favorites
        icon = "starred-symbolic" if is_favorite else "non-starred-symbolic"
        self._favorite_button_label.set_label(
            "Remove favorite" if is_favorite else "Add to favorites"
        )
        self._favorite_button_icon.set_from_icon_name(icon)
        self._favorites_chip_icon.set_from_icon_name(icon)

    def _update_missing_favorites_action(self):
        missing_count = sum(
            not os.path.isfile(path) for path in self._favorites
        )
        self.remove_missing_favorites_button.set_label(
            f"Remove {missing_count} missing favorite(s)"
        )
        self.remove_missing_favorites_button.set_visible(
            bool(missing_count) and not self._plain
        )

    def _on_remove_missing_favorites(self, button):
        original_favorites = self._favorites.copy()
        existing_favorites = {
            path for path in self._favorites if os.path.isfile(path)
        }
        removed_count = len(self._favorites) - len(existing_favorites)
        if not removed_count:
            self._update_missing_favorites_action()
            say("No missing favorites to remove.")
            return

        self._favorites = existing_favorites
        try:
            self._save_favorites()
        except OSError as error:
            self._favorites = original_favorites
            self._update_missing_favorites_action()
            say(f"Could not save cleaned favorites: {error}")
            return

        self._update_missing_favorites_action()
        self._update_favorite_button()
        say(f"Removed {removed_count} missing favorite(s).")

    def _backup_corrupt_collections(self) -> str:
        """Preserve an unreadable collections file without overwriting backups."""
        backup_path = self._collections_file + ".corrupt"
        suffix = 1
        while os.path.exists(backup_path):
            backup_path = f"{self._collections_file}.corrupt.{suffix}"
            suffix += 1
        shutil.copy2(self._collections_file, backup_path)
        return backup_path

    def _backup_corrupt_tags(self) -> str:
        """Preserve an unreadable tags file without overwriting older backups."""
        backup_path = self._tags_file + ".corrupt"
        suffix = 1
        while os.path.exists(backup_path):
            backup_path = f"{self._tags_file}.corrupt.{suffix}"
            suffix += 1
        shutil.copy2(self._tags_file, backup_path)
        return backup_path

    def _backup_corrupt_favorites(self) -> str:
        """Preserve an unreadable favorites file without overwriting older backups."""
        backup_path = self._favorites_file + ".corrupt"
        suffix = 1
        while os.path.exists(backup_path):
            backup_path = f"{self._favorites_file}.corrupt.{suffix}"
            suffix += 1
        shutil.copy2(self._favorites_file, backup_path)
        return backup_path

    def _show_favorites_load_warning(self):
        dialog = Adw.MessageDialog.new(
            self, "Favorites could not be loaded", self._favorites_load_warning
        )
        dialog.add_response("ok", "OK")
        dialog.set_close_response("ok")
        dialog.set_default_response("ok")
        dialog.present()
        return GLib.SOURCE_REMOVE

    def _save_tags(self):
        if self._tags_write_blocked:
            raise PermissionError(
                "wallpaper tags are protected because their recovery backup failed"
            )
        directory = os.path.dirname(self._tags_file)
        os.makedirs(directory, exist_ok=True)
        temporary_path = self._tags_file + ".tmp"
        try:
            with open(temporary_path, "w", encoding="utf-8") as handle:
                json.dump(encode_tags(self._tags, self._wallpaper_dir), handle, indent=2)
                handle.write("\n")
            os.replace(temporary_path, self._tags_file)
        except OSError:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
            raise

    def _save_collections(self):
        if self._collections_write_blocked:
            raise PermissionError(
                "collections are protected because their recovery backup failed"
            )
        directory = os.path.dirname(self._collections_file)
        os.makedirs(directory, exist_ok=True)
        temporary_path = self._collections_file + ".tmp"
        try:
            with open(temporary_path, "w", encoding="utf-8") as handle:
                json.dump(encode_collections(self._collections), handle, indent=2)
                handle.write("\n")
            os.replace(temporary_path, self._collections_file)
        except OSError:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
            raise

    def _save_favorites(self):
        if self._favorites_write_blocked:
            raise PermissionError(
                "favorites are protected because their recovery backup failed"
            )
        directory = os.path.dirname(self._favorites_file)
        os.makedirs(directory, exist_ok=True)
        temporary_path = self._favorites_file + ".tmp"
        try:
            with open(temporary_path, "w", encoding="utf-8") as handle:
                json.dump(
                    encode_favorites(self._favorites, self._wallpaper_dir),
                    handle,
                    indent=2,
                )
                handle.write("\n")
            os.replace(temporary_path, self._favorites_file)
        except OSError:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
            raise

    def _on_toggle_favorite(self, button):
        path = self._selected_path
        if not path:
            return
        original_favorites = self._favorites.copy()
        if path in self._favorites:
            self._favorites.remove(path)
        else:
            self._favorites.add(path)
        try:
            self._save_favorites()
        except OSError as error:
            # Keep the in-memory state and visible filter consistent with
            # disk when saving fails; the next action must not assume success.
            self._favorites = original_favorites
            self._update_favorite_button()
            self._update_missing_favorites_action()
            if self._favorites_only:
                self._refresh_filtered_paths()
            say(f"Could not save favorites: {error}")
            return

        self._update_favorite_button()
        self._update_missing_favorites_action()
        if self._favorites_only:
            self._refresh_filtered_paths()
        say(f"Favorites saved: {len(self._favorites)}")

    def _on_export_favorites(self, button):
        try:
            directory = os.path.dirname(self._favorites_export_file)
            os.makedirs(directory, exist_ok=True)
            existing = sorted(path for path in self._favorites if os.path.isfile(path))
            missing_count = len(self._favorites) - len(existing)
            with open(self._favorites_export_file, "w", encoding="utf-8") as handle:
                for path in existing:
                    handle.write(path + "\n")
            message = (
                f"Exported {len(existing)} existing favorites to "
                f"{self._favorites_export_file}"
            )
            if missing_count:
                message += f"; omitted {missing_count} missing file(s)"
            say(message)
        except OSError as error:
            say(f"Could not export favorites: {error}")

    def _on_batch_select(self, _button):
        paths = list(self._paths)
        if not paths:
            say("There are no visible wallpapers to select.")
            return

        dialog, content, actions = self._new_dialog(
            "Select multiple wallpapers", 620, 520
        )

        description = Gtk.Label(
            label=(
                "Select several visible wallpapers in this list. GTK's multi-selection "
                "supports modifier-key and range selection independently of the active layout."
            )
        )
        description.set_wrap(True)
        description.set_xalign(0.0)
        description.add_css_class("dim-label")
        content.append(description)

        store = Gio.ListStore.new(Gtk.StringObject)
        for path in paths:
            store.append(Gtk.StringObject.new(path))
        selection = Gtk.MultiSelection(model=store)
        factory = Gtk.SignalListItemFactory()

        def on_setup(_factory, list_item):
            label = Gtk.Label(xalign=0.0)
            label.set_margin_start(8)
            label.set_margin_end(8)
            label.set_margin_top(5)
            label.set_margin_bottom(5)
            list_item.set_child(label)

        def on_bind(_factory, list_item):
            path = list_item.get_item().get_string()
            label = list_item.get_child()
            label.set_text(os.path.basename(path))
            label.set_tooltip_text(path)

        factory.connect("setup", on_setup)
        factory.connect("bind", on_bind)
        list_view = Gtk.ListView(model=selection, factory=factory)
        list_view.set_vexpand(True)
        list_view.set_hexpand(True)
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_child(list_view)
        content.append(scroller)

        collection_names = sorted(self._collections, key=str.casefold)
        collection_dropdown = Adw.ComboRow()
        collection_dropdown.set_title("Collection")
        collection_dropdown.set_model(Gtk.StringList.new(
            collection_names or ["No collections"]
        ))
        collection_dropdown.set_tooltip_text("Choose a collection for the selected wallpapers")
        content.append(collection_dropdown)

        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        favorite_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        collection_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        favorite_button = Gtk.Button(label="Favorite selected")
        unfavorite_button = Gtk.Button(label="Remove selected from favorites")
        add_collection_button = Gtk.Button(label="Add to collection")
        export_button = Gtk.Button(label="Export selected paths…")
        favorite_actions.append(favorite_button)
        favorite_actions.append(unfavorite_button)
        collection_actions.append(add_collection_button)
        collection_actions.append(export_button)
        actions.append(favorite_actions)
        actions.append(collection_actions)
        content.append(actions)
        add_collection_button.set_sensitive(bool(collection_names))

        def selected_paths():
            return [
                store.get_item(index).get_string()
                for index in range(store.get_n_items())
                if selection.is_selected(index)
            ]

        def update_favorites(add):
            chosen = selected_paths()
            if not chosen:
                say("Select at least one wallpaper first.")
                return
            previous = self._favorites.copy()
            if add:
                self._favorites.update(chosen)
            else:
                self._favorites.difference_update(chosen)
            try:
                self._save_favorites()
            except (OSError, ValueError) as error:
                self._favorites = previous
                say(f"Could not update favorites: {error}")
                return
            self._update_missing_favorites_action()
            self._update_favorite_button()
            if self._favorites_only:
                self._refresh_filtered_paths()
            say(
                f"{'Added' if add else 'Removed'} {len(chosen)} wallpaper(s) "
                f"{'to' if add else 'from'} favorites."
            )

        def on_add_to_collection(_button):
            index = collection_dropdown.get_selected()
            name = collection_names[index] if index < len(collection_names) else None
            chosen = selected_paths()
            if not name or not chosen:
                say("Select a collection and at least one wallpaper.")
                return
            previous = {key: list(values) for key, values in self._collections.items()}
            existing = set(self._collections[name])
            additions = [path for path in chosen if path not in existing]
            if not additions:
                say("All selected wallpapers are already in that collection.")
                return
            self._collections[name].extend(additions)
            try:
                self._save_collections()
            except (OSError, ValueError) as error:
                self._collections = previous
                say(f"Could not update collection: {error}")
                return
            if self._active_collection == name:
                self._activate_collection(name)
                self._refresh_collection_selector()
            say(f"Added {len(additions)} wallpaper(s) to {name!r}.")

        def on_export_selected(_button):
            chosen = selected_paths()
            if not chosen:
                say("Select at least one wallpaper first.")
                return
            chooser = Gtk.FileChooserNative.new(
                "Export selected wallpaper paths",
                self,
                Gtk.FileChooserAction.SAVE,
                "Export",
                "Cancel",
            )
            chooser.set_current_name("wallmat-selected-wallpapers.txt")

            def on_export_response(current, response):
                try:
                    if response != Gtk.ResponseType.ACCEPT:
                        return
                    target = current.get_file()
                    target_path = target.get_path() if target is not None else None
                    if not target_path:
                        say("Choose a local file path for the export.")
                        return
                    with open(target_path, "w", encoding="utf-8") as handle:
                        for path in chosen:
                            handle.write(path + "\n")
                    say(f"Exported {len(chosen)} wallpaper path(s) to {target_path}.")
                except OSError as error:
                    say(f"Could not export selected wallpaper paths: {error}")
                finally:
                    current.destroy()

            chooser.connect("response", on_export_response)
            chooser.show()

        favorite_button.connect("clicked", lambda _button: update_favorites(True))
        unfavorite_button.connect("clicked", lambda _button: update_favorites(False))
        add_collection_button.connect("clicked", on_add_to_collection)
        export_button.connect("clicked", on_export_selected)
        actions.append(self._dialog_button("Done", lambda *_: dialog.close()))
        dialog.present(self)

    def _on_manage_collections(self, _button):
        dialog, content, actions = self._new_dialog(
            "Manage wallpaper collections", 480, 400
        )

        description = Gtk.Label(
            label=(
                "Collections are named lists of wallpaper files. Add the selected "
                "wallpaper or every wallpaper in the current folder."
            )
        )
        description.set_wrap(True)
        description.set_xalign(0.0)
        description.add_css_class("dim-label")
        content.append(description)

        name_entry = Adw.EntryRow()
        name_entry.set_title("New collection name")
        content.append(name_entry)
        create_button = Gtk.Button(label="Create collection")
        create_button.add_css_class("suggested-action")
        create_button.set_halign(Gtk.Align.END)
        content.append(create_button)

        collection_names = []
        collection_dropdown = Adw.ComboRow()
        collection_dropdown.set_title("Collection to edit")
        collection_dropdown.set_model(Gtk.StringList.new(["No collections"]))
        collection_dropdown.set_tooltip_text("Choose a collection to edit")
        content.append(collection_dropdown)
        collection_actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_selected_button = Gtk.Button(label="Add selected wallpaper")
        add_folder_button = Gtk.Button(label="Add current folder")
        remove_selected_button = Gtk.Button(label="Remove selected wallpaper")
        delete_collection_button = Gtk.Button(label="Delete collection…")
        delete_collection_button.add_css_class("destructive-action")
        for b in (add_selected_button, add_folder_button,
                  remove_selected_button, delete_collection_button):
            collection_actions.append(b)
        content.append(collection_actions)

        def refresh_choices(preferred=None):
            collection_names[:] = sorted(self._collections, key=str.casefold)
            collection_dropdown.set_model(
                Gtk.StringList.new(collection_names or ["No collections"])
            )
            collection_dropdown.set_selected(
                collection_names.index(preferred) if preferred in collection_names else 0
            )
            has_collection = bool(collection_names)
            add_selected_button.set_sensitive(has_collection and bool(self._selected_path))
            add_folder_button.set_sensitive(has_collection and bool(self._folder_paths))
            remove_selected_button.set_sensitive(has_collection and bool(self._selected_path))
            delete_collection_button.set_sensitive(has_collection)

        def selected_collection():
            index = collection_dropdown.get_selected()
            return collection_names[index] if index < len(collection_names) else None

        def save_changes(previous, preferred):
            try:
                self._save_collections()
            except (OSError, ValueError) as error:
                self._collections = previous
                refresh_choices(preferred)
                say(f"Could not save wallpaper collections: {error}")
                return False
            self._refresh_collection_selector()
            refresh_choices(preferred)
            if self._active_collection:
                self._activate_collection(self._active_collection)
            refresh_choices(preferred)
            return True

        def on_create(_button):
            try:
                name = normalize_collection_name(name_entry.get_text())
            except ValueError as error:
                say(f"Invalid collection name: {error}")
                return
            if any(existing.casefold() == name.casefold() for existing in self._collections):
                say(f"A collection named {name!r} already exists.")
                return
            previous = {key: list(paths) for key, paths in self._collections.items()}
            self._collections[name] = (
                [self._selected_path]
                if self._selected_path and os.path.isfile(self._selected_path) else []
            )
            if save_changes(previous, name):
                self._active_collection = None
                self._refresh_collection_selector()
                self._activate_collection(name)
                self._refresh_collection_selector()
                refresh_choices(name)
                name_entry.set_text("")
                say(f"Created collection {name!r}.")

        def on_add_selected(_button):
            name = selected_collection()
            path = self._selected_path
            if not name or not path or not os.path.isfile(path):
                say("Select a collection and an existing wallpaper first.")
                return
            if path in self._collections[name]:
                say("That wallpaper is already in the collection.")
                return
            previous = {key: list(paths) for key, paths in self._collections.items()}
            self._collections[name].append(path)
            if save_changes(previous, name):
                say(f"Added wallpaper to {name!r}.")

        def on_add_folder(_button):
            name = selected_collection()
            if not name:
                say("Create or select a collection first.")
                return
            existing = set(self._collections[name])
            additions = [path for path in self._folder_paths if path not in existing]
            if not additions:
                say("The current folder has no new wallpapers to add.")
                return
            previous = {key: list(paths) for key, paths in self._collections.items()}
            self._collections[name].extend(additions)
            if save_changes(previous, name):
                say(f"Added {len(additions)} wallpaper(s) from the current folder to {name!r}.")

        def on_remove_selected(_button):
            name = selected_collection()
            path = self._selected_path
            if not name or not path or path not in self._collections[name]:
                say("The selected wallpaper is not in that collection.")
                return
            previous = {key: list(paths) for key, paths in self._collections.items()}
            self._collections[name].remove(path)
            if save_changes(previous, name):
                say(f"Removed wallpaper from {name!r}.")

        def on_delete_collection(_button):
            name = selected_collection()
            if not name:
                return
            confirmation = Adw.MessageDialog.new(
                self,
                "Delete collection?",
                f"Delete {name!r}? This removes the saved collection only; "
                "the wallpaper files themselves will not be deleted.",
            )
            confirmation.add_response("cancel", "Cancel")
            confirmation.add_response("delete", "Delete")
            confirmation.set_close_response("cancel")
            confirmation.set_default_response("cancel")

            def on_delete_response(confirm_dialog, choice):
                try:
                    if choice != "delete":
                        return
                    previous = {
                        key: list(paths) for key, paths in self._collections.items()
                    }
                    was_active = self._active_collection == name
                    self._collections.pop(name, None)
                    if save_changes(previous, None):
                        if was_active:
                            self._activate_collection(None)
                            self._refresh_collection_selector()
                        say(f"Deleted collection {name!r}.")
                finally:
                    confirm_dialog.destroy()

            confirmation.connect("response", on_delete_response)
            confirmation.present()

        create_button.connect("clicked", on_create)
        delete_collection_button.connect("clicked", on_delete_collection)
        add_selected_button.connect("clicked", on_add_selected)
        add_folder_button.connect("clicked", on_add_folder)
        remove_selected_button.connect("clicked", on_remove_selected)
        refresh_choices(self._active_collection)
        actions.append(self._dialog_button("Done", lambda *_: dialog.close()))
        dialog.present(self)

    def _on_manage_tags(self, _button):
        path = self._selected_path
        if not path:
            return
        dialog, content, actions = self._new_dialog(
            "Manage wallpaper tags", 480, 360
        )
        description = Gtk.Label(
            label="Enter comma-separated tags for this wallpaper. Tags are saved locally."
        )
        description.set_wrap(True)
        description.set_xalign(0.0)
        description.add_css_class("dim-label")
        content.append(description)
        entry = Adw.EntryRow()
        entry.set_title("Tags (comma-separated)")
        entry.set_text(", ".join(sorted(self._tags.get(path, set()), key=str.casefold)))
        content.append(entry)

        def on_save(_button):
            raw_tags = [part.strip() for part in entry.get_text().split(",") if part.strip()]
            try:
                new_tags = set(normalize_tags(raw_tags))
            except ValueError as error:
                say(f"Invalid wallpaper tags: {error}")
                return
            old_tags = set(self._tags.get(path, set()))
            if new_tags:
                self._tags[path] = new_tags
            else:
                self._tags.pop(path, None)
            try:
                self._save_tags()
            except (OSError, ValueError) as error:
                if old_tags:
                    self._tags[path] = old_tags
                else:
                    self._tags.pop(path, None)
                say(f"Could not save wallpaper tags: {error}")
                return
            self._refresh_tag_filter()
            self._refresh_filtered_paths()
            say(f"Saved {len(new_tags)} tag(s) for this wallpaper.")
            dialog.close()

        actions.append(self._dialog_button("Cancel", lambda *_: dialog.close()))
        actions.append(self._dialog_button("Save", on_save, suggested=True))
        dialog.present(self)

    def _new_dialog(self, title, width=560, height=520):
        """Build a standard Adw.Dialog with a header, content area and actions.

        Returns (dialog, content, actions). Add buttons to ``actions`` and
        call ``dialog.present(self)``; use ``dialog.close()`` to dismiss.
        """
        dialog = Adw.Dialog()
        dialog.set_title(title)
        dialog.set_content_width(width)
        dialog.set_content_height(height)
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(True)
        toolbar.add_top_bar(header)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(16)
        content.set_margin_end(16)
        toolbar.set_content(content)
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        actions.set_margin_top(6)
        toolbar.add_bottom_bar(actions)
        dialog.set_child(toolbar)
        return dialog, content, actions

    def _dialog_button(self, label, callback, suggested=False):
        button = Gtk.Button(label=label)
        if suggested:
            button.add_css_class("suggested-action")
        button.connect("clicked", callback)
        return button

    def _on_browse_catalog(self, _button):
        """Opt-in Wikimedia Commons search, preview and explicit import."""
        dialog, content, actions = self._new_dialog(
            "Online wallpaper catalog", 760, 560
        )

        description = Gtk.Label(label=(
            "Optional import from Wikimedia Commons. Search uses the public API "
            "with no account or tracking. Downloads happen only after you "
            "confirm a result, are size-limited and are saved to a folder you "
            "choose. Respect each image's license and attribution terms."
        ))
        description.set_wrap(True)
        description.set_xalign(0.0)
        description.add_css_class("dim-label")
        content.append(description)

        search_group = Adw.PreferencesGroup()
        query = Adw.EntryRow()
        query.set_title("Search Commons images")
        search_button = Gtk.Button(label="Search")
        search_button.add_css_class("suggested-action")
        search_button.set_valign(Gtk.Align.CENTER)
        query.add_suffix(search_button)
        search_group.add(query)
        content.append(search_group)

        status = Gtk.Label(label="Search to see results.")
        status.set_wrap(True)
        status.set_xalign(0.0)
        status.add_css_class("dim-label")
        content.append(status)

        store = Gio.ListStore.new(_CatalogItem)
        results_list = Gtk.ListBox()
        results_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        results_list.add_css_class("boxed-list")

        def set_preview(row, picture, path, error, retried=False):
            if path is None:
                return
            # bind_model may not have attached the row yet for a cached preview.
            if row.get_parent() is None:
                if not retried:
                    GLib.idle_add(set_preview, row, picture, path, error, True)
                return
            try:
                picture.set_file(Gio.File.new_for_path(path))
            except Exception:
                pass

        def create_result_row(item, *_args):
            data = item.data if item else {}
            row = Adw.ActionRow()
            row.set_title(data.get("title", ""))
            row.set_subtitle(f"{data.get('artist', '')} — {data.get('license', '')}")
            frame = Gtk.Overlay()
            frame.set_size_request(CATALOG_THUMB_WIDTH, CATALOG_THUMB_HEIGHT)
            placeholder = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
            placeholder.set_pixel_size(96)
            placeholder.add_css_class("dim-label")
            frame.set_child(placeholder)
            picture = Gtk.Picture()
            picture.set_content_fit(Gtk.ContentFit.COVER)
            frame.add_overlay(picture)
            row.add_prefix(frame)
            url = data.get("preview_url")
            if url:
                catalog_preview(
                    url,
                    lambda path, error, row=row, picture=picture: set_preview(
                        row, picture, path, error
                    ),
                )
            return row

        results_list.bind_model(store, create_result_row)
        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        scroller.set_child(results_list)
        content.append(scroller)

        download_button = Gtk.Button(label="Download selected…")
        download_button.add_css_class("suggested-action")
        download_button.set_sensitive(False)
        use_folder_button = Gtk.Button(label="Use downloaded folder")
        use_folder_button.set_sensitive(False)
        actions.append(download_button)
        actions.append(use_folder_button)

        items = []
        downloaded_folder = [None]

        def selected_index():
            row = results_list.get_selected_row()
            return row.get_index() if row is not None else -1

        def on_selected_changed(*_args):
            index = selected_index()
            download_button.set_sensitive(0 <= index < len(items))

        results_list.connect("row-selected", on_selected_changed)

        def on_results(results, error):
            search_button.set_sensitive(True)
            if error:
                status.set_label(f"Search failed: {error}")
                return
            items[:] = results
            store.remove_all()
            for result in results:
                store.append(_CatalogItem(result))
            status.set_label(
                f"{len(results)} result(s). Select one, then confirm and choose a folder."
            )
            on_selected_changed()

        def on_search(_button):
            text = query.get_text().strip()
            if not text:
                status.set_label("Enter a search term.")
                return
            search_button.set_sensitive(False)
            status.set_label("Searching Commons…")
            catalog_search(text, on_results)

        def on_download(_button):
            index = selected_index()
            if index < 0 or index >= len(items):
                return
            item = items[index]
            confirm = Adw.MessageDialog.new(
                self,
                "Download this image?",
                f"{item['title']}\n\n{attribution_text(item)}\n\n"
                "The image is saved to a folder you choose. Nothing is applied "
                "to the desktop automatically.",
            )
            confirm.add_response("cancel", "Cancel")
            confirm.add_response("download", "Download")
            confirm.set_close_response("cancel")
            confirm.set_default_response("cancel")

            def on_confirm(_dialog, choice):
                if choice != "download":
                    return
                chooser = Gtk.FileChooserNative.new(
                    "Choose download folder", self,
                    Gtk.FileChooserAction.SELECT_FOLDER, "Select", "Cancel",
                )

                def on_folder(current, response):
                    if response != Gtk.ResponseType.ACCEPT:
                        return
                    selected = current.get_file()
                    target_dir = selected.get_path() if selected else None
                    if not target_dir:
                        return
                    download_button.set_sensitive(False)
                    status.set_label("Downloading…")

                    def on_downloaded(path, error):
                        download_button.set_sensitive(True)
                        if error:
                            status.set_label(f"Download failed: {error}")
                            return
                        downloaded_folder[0] = target_dir
                        use_folder_button.set_sensitive(True)
                        status.set_label(f"Saved to {path}")

                    catalog_download(item, target_dir, on_downloaded)

                chooser.connect("response", on_folder)
                chooser.show()

            confirm.connect("response", on_confirm)
            confirm.present()

        def on_use_folder(_button):
            folder = downloaded_folder[0]
            if folder:
                dialog.close()
                self._confirm_folder_switch(folder)

        search_button.connect("clicked", on_search)
        download_button.connect("clicked", on_download)
        use_folder_button.connect("clicked", on_use_folder)
        actions.append(self._dialog_button("Close", lambda *_: dialog.close()))
        dialog.present(self)

    def _on_export_backup(self, _button):
        picker, content, picker_actions = self._new_dialog(
            "Export backup sections", 480, 400
        )
        description = Gtk.Label(
            label="Choose which data to include. Unselected sections are left "
                  "untouched if this backup is restored later."
        )
        description.set_wrap(True)
        description.set_xalign(0.0)
        description.add_css_class("dim-label")
        content.append(description)
        checks = {}
        for section in BACKUP_SECTIONS:
            check = Adw.SwitchRow()
            check.set_title({
                "favorites": "Favorites",
                "tags": "Wallpaper tags",
                "collections": "Collections",
                "preferences": "Preferences and settings",
            }[section])
            check.set_active(True)
            content.append(check)
            checks[section] = check

        def on_choose(_button):
            selected = [
                section for section in BACKUP_SECTIONS
                if checks[section].get_active()
            ]
            if not selected:
                say("Select at least one section to export.")
                return
            chooser = Gtk.FileChooserNative.new(
                "Export Wallmat backup", self, Gtk.FileChooserAction.SAVE,
                "Export", "Cancel",
            )
            chooser.set_current_name("wallmat-backup.json")
            chooser.connect(
                "response",
                lambda _dialog, result: self._on_backup_export_response(
                    _dialog, result, sections=selected
                ),
            )
            chooser.show()

        picker_actions.append(self._dialog_button("Cancel", lambda *_: picker.close()))
        picker_actions.append(self._dialog_button("Choose file…", on_choose, suggested=True))
        picker.present(self)

    def _on_backup_export_response(self, dialog, response, sections=None):
        try:
            if response != Gtk.ResponseType.ACCEPT:
                return
            selected = dialog.get_file()
            path = selected.get_path() if selected is not None else None
            if not path:
                say("Choose a local file to export the backup.")
                return
            backup = encode_backup(
                self._favorites, self._wallpaper_dir,
                self._preference.export_values(), self._tags, self._collections,
                sections=sections,
            )
            temporary_path = path + ".tmp"
            try:
                with open(temporary_path, "w", encoding="utf-8") as handle:
                    json.dump(backup, handle, indent=2)
                    handle.write("\n")
                os.replace(temporary_path, path)
            except OSError:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass
                raise
            say(f"Wallmat backup exported to {path}")
        except (OSError, ValueError, TypeError) as error:
            say(f"Could not export Wallmat backup: {error}")
        finally:
            dialog.destroy()

    def _on_import_backup(self, _button):
        dialog = Gtk.FileChooserNative.new(
            "Restore Wallmat backup", self, Gtk.FileChooserAction.OPEN,
            "Continue", "Cancel",
        )
        dialog.connect("response", self._on_backup_import_response)
        dialog.show()

    def _on_backup_import_response(self, dialog, response):
        try:
            if response != Gtk.ResponseType.ACCEPT:
                return
            selected = dialog.get_file()
            path = selected.get_path() if selected is not None else None
            if not path:
                say("Choose a local backup file.")
                return
            with open(path, "r", encoding="utf-8") as handle:
                imported = decode_backup(json.load(handle), self._wallpaper_dir)
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as error:
            say(f"Could not read Wallmat backup: {error}")
            return
        finally:
            dialog.destroy()

        restore_sections = []
        if imported["favorites"] is not None:
            restore_sections.append("favorites")
        if imported["tags"] is not None:
            restore_sections.append("wallpaper tags")
        if imported["collections"] is not None:
            restore_sections.append("collections")
        if imported["preferences"] is not None:
            restore_sections.append("preferences")
        if not restore_sections:
            say("The backup contains no data to restore.")
            return
        confirmation = Adw.MessageDialog.new(
            self,
            "Restore Wallmat backup?",
            "This will replace " + ", ".join(restore_sections)
            + " from the selected backup. Wallmat validates the complete file "
            "before changing anything. Export a backup of the current state "
            "first if you may want to undo this restore.",
        )
        confirmation.add_response("cancel", "Cancel")
        confirmation.add_response("restore", "Restore")
        confirmation.set_close_response("cancel")
        confirmation.set_default_response("cancel")

        def on_confirmation_response(dialog, choice):
            try:
                if choice != "restore":
                    return
                old_favorites = self._favorites.copy()
                old_tags = {path: set(tags) for path, tags in self._tags.items()}
                old_collections = {
                    name: list(paths) for name, paths in self._collections.items()
                }
                old_preferences = self._preference.export_values()
                if imported["tags"] is not None and self._tags_write_blocked:
                    say("Tags cannot be restored because their recovery backup failed.")
                    return
                if imported["collections"] is not None and self._collections_write_blocked:
                    say("Collections cannot be restored because their recovery backup failed.")
                    return
                if imported["favorites"] is not None:
                    self._favorites = set(imported["favorites"])
                if imported["tags"] is not None:
                    self._tags = {
                        path: set(tags) for path, tags in imported["tags"].items()
                    }
                if imported["collections"] is not None:
                    self._collections = {
                        name: list(paths)
                        for name, paths in imported["collections"].items()
                    }
                try:
                    self._save_favorites()
                    if imported["tags"] is not None:
                        self._save_tags()
                    if imported["collections"] is not None:
                        self._save_collections()
                    if imported["preferences"] is not None:
                        self._preference.import_values(imported["preferences"])
                except (OSError, ValueError, TypeError) as error:
                    if imported["favorites"] is not None:
                        self._favorites = old_favorites
                    self._tags = old_tags
                    self._collections = old_collections
                    try:
                        self._save_favorites()
                        if imported["tags"] is not None:
                            self._save_tags()
                        if imported["collections"] is not None:
                            self._save_collections()
                        if imported["preferences"] is not None:
                            self._preference.import_values(old_preferences)
                    except (OSError, ValueError, TypeError):
                        pass
                    say(f"Could not restore Wallmat backup: {error}")
                    return
                self._update_favorite_button()
                self._update_missing_favorites_action()
                self._active_collection = None
                self._refresh_collection_selector()
                self._all_paths = list(self._folder_paths)
                self._random_order = self._make_random_order(self._all_paths)
                self._refresh_tag_filter()
                self._refresh_filtered_paths()
                if self._preference.persistent:
                    say("Backup restored. Restart Wallmat to apply restored preferences.")
                else:
                    say(
                        "Backup data restored. Preferences cannot persist until the "
                        "Wallmat GSettings schema is installed."
                    )
            finally:
                dialog.destroy()

        confirmation.connect("response", on_confirmation_response)
        confirmation.present()

    def _on_window_close_request(self, *_args):
        """Cancel background work and stop session-only rotation."""
        # Switching layouts saves the outgoing position; a direct close must
        # do the same or the last position is lost on restart.
        current = self._layouts.get(self._current_layout_id)
        if current is not None:
            position = current.get_position()
            if position is not None:
                self._save_layout_position(self._current_layout_id, position)
        if self._scan_cancel_event is not None:
            self._scan_cancel_event.set()
        self._scan_generation += 1
        self._scan_spinner.stop()
        self._scan_progress_row.set_visible(False)
        if (
            self._plain
            and getattr(self.get_application(), "plain_exit_code", CANCELLED)
            not in (SUCCESS, SCAN_FAILED)
        ):
            self.get_application().plain_exit_code = CANCELLED
        if self._rotation_source_id is not None:
            GLib.source_remove(self._rotation_source_id)
            self._rotation_source_id = None
        if self._search_timeout_id is not None:
            GLib.source_remove(self._search_timeout_id)
            self._search_timeout_id = None
        if self._schedule_source_id is not None:
            GLib.source_remove(self._schedule_source_id)
            self._schedule_source_id = None
        return False

    def _on_auto_rotate_toggled(self, button):
        if button.get_active():
            if self._rotation_source_id is None:
                self._rotation_source_id = GLib.timeout_add_seconds(
                    self._rotation_interval_seconds,
                    self._on_auto_rotate_tick,
                )
            say("Auto-rotation enabled for this session.")
        else:
            if self._rotation_source_id is not None:
                GLib.source_remove(self._rotation_source_id)
                self._rotation_source_id = None
            say("Auto-rotation disabled.")

    def _on_rotation_interval_changed(self, dropdown, _pspec):
        selected = dropdown.get_selected()
        if selected >= len(ROTATION_INTERVALS):
            return
        self._rotation_interval_seconds = ROTATION_INTERVALS[selected]
        self._preference.set_int(
            AUTO_ROTATE_INTERVAL_KEY, self._rotation_interval_seconds
        )
        if self.auto_rotate_toggle.get_active():
            if self._rotation_source_id is not None:
                GLib.source_remove(self._rotation_source_id)
            self._rotation_source_id = GLib.timeout_add_seconds(
                self._rotation_interval_seconds,
                self._on_auto_rotate_tick,
            )

    def _on_manage_schedule(self, _button):
        periods = self._load_schedule()
        dialog, content, actions = self._new_dialog(
            "Wallpaper schedules", 560, 520
        )

        description = Gtk.Label(
            label=(
                "Each period picks wallpapers from a source during its local "
                "time window. Overnight periods cross midnight; when periods "
                "overlap, the one running longest wins. Schedules run "
                "independently of auto-rotation."
            )
        )
        description.set_wrap(True)
        description.set_xalign(0.0)
        description.add_css_class("dim-label")
        content.append(description)

        rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.append(rows_box)
        rows = []

        def add_row(period=None):
            group = Adw.PreferencesGroup()
            group.set_title(period.name if period else "New period")

            name = Adw.EntryRow()
            name.set_title("Period name")
            name.set_text(period.name if period else "")
            group.add(name)

            window_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            start = Gtk.Entry()
            start.set_width_chars(5)
            start.set_text(format_clock(period.start) if period else "08:00")
            end = Gtk.Entry()
            end.set_width_chars(5)
            end.set_text(format_clock(period.end) if period else "17:00")
            window_box.append(Gtk.Label(label="From"))
            window_box.append(start)
            window_box.append(Gtk.Label(label="to"))
            window_box.append(end)
            window_row = Adw.ActionRow()
            window_row.set_title("Local time window")
            window_row.add_suffix(window_box)
            group.add(window_row)

            source = Adw.ComboRow()
            source.set_title("Source")
            source.set_model(Gtk.StringList.new(
                ["Current library", "Folder", "Collection"]
            ))
            source.set_selected(
                ("library", "folder", "collection").index(period.source_type)
                if period else 0
            )
            group.add(source)

            value = Adw.EntryRow()
            value.set_title("Folder path or collection name")
            value.set_text(period.source_value if period else "")
            group.add(value)

            enabled = Adw.SwitchRow()
            enabled.set_title("Enabled")
            enabled.set_active(period.enabled if period else True)
            group.add(enabled)

            rows_box.append(group)
            entry = {
                "row": group, "name": name, "start": start, "end": end,
                "source": source, "value": value, "enabled": enabled,
            }
            rows.append(entry)

            def on_remove_row(_button):
                rows_box.remove(group)
                if entry in rows:
                    rows.remove(entry)

            remove_row = Adw.ActionRow()
            remove_row.set_title("Remove period")
            remove = Gtk.Button(label="Remove")
            remove.add_css_class("destructive-action")
            remove.connect("clicked", on_remove_row)
            remove_row.add_suffix(remove)
            group.add(remove_row)

        for existing in periods:
            add_row(existing)
        if not rows:
            add_row()

        add_button = Gtk.Button(label="Add period")
        add_button.connect("clicked", lambda _b: add_row() if len(rows) < MAX_PERIODS else None)
        content.append(add_button)

        def on_save(_button):
            built = []
            for entry in rows:
                try:
                    built.append(SchedulePeriod(
                        name=entry["name"].get_text(),
                        start=parse_clock(entry["start"].get_text()),
                        end=parse_clock(entry["end"].get_text()),
                        source_type=(
                            "library", "folder", "collection"
                        )[entry["source"].get_selected()],
                        source_value=entry["value"].get_text(),
                        enabled=entry["enabled"].get_active(),
                    ))
                except ValueError as error:
                    say(f"Invalid schedule: {error}")
                    return
            self._preference.set_string(
                ROTATION_SCHEDULE_KEY, serialize_schedule(built)
            )
            say(f"Saved {len(built)} schedule period(s).")
            dialog.close()

        actions.append(self._dialog_button("Cancel", lambda *_: dialog.close()))
        actions.append(self._dialog_button("Save", on_save, suggested=True))
        dialog.present(self)

    def _load_schedule(self):
        try:
            return parse_schedule(
                self._preference.get_string(ROTATION_SCHEDULE_KEY, "[]")
            )
        except ValueError:
            return []

    def _schedule_candidates(self, period):
        return period_candidates(
            period, self._collections, self._paths,
            self._wallpaper_dir, getattr(self, "_supported_exts", set()),
            self._preference.get_int(SCAN_DEPTH_KEY, DEFAULT_SCAN_DEPTH),
        )

    def _on_auto_rotate_tick(self):
        if not self.auto_rotate_toggle.get_active():
            self._rotation_source_id = None
            return GLib.SOURCE_REMOVE
        self._on_rotation_next(None)
        return GLib.SOURCE_CONTINUE

    def _on_schedule_changed(self):
        """Start or stop the independent schedule timer."""
        periods = self._load_schedule()
        if periods and self._schedule_source_id is None:
            self._schedule_source_id = GLib.timeout_add_seconds(
                60, self._on_schedule_tick
            )
            self._on_schedule_tick()
        elif not periods and self._schedule_source_id is not None:
            GLib.source_remove(self._schedule_source_id)
            self._schedule_source_id = None

    def _on_schedule_tick(self):
        """Apply the active period once per change; independent of rotation."""
        periods = self._load_schedule()
        if not periods:
            self._schedule_source_id = None
            return GLib.SOURCE_REMOVE
        now = datetime.now().astimezone()
        active = active_period(periods, now.hour * 60 + now.minute)
        if active is None or active.name == self._last_schedule_period:
            return GLib.SOURCE_CONTINUE
        candidates = self._schedule_candidates(active)
        if not candidates:
            say(f"Schedule {active.name!r} has no available wallpapers; "
                "the wallpaper was left unchanged.")
            return GLib.SOURCE_CONTINUE
        path = self._choose_random_wallpaper(candidates)
        if path is not None:
            self._last_schedule_period = active.name
            self._on_wallpaper_selected(None, path)
            self._on_apply_wallpaper(None)
        return GLib.SOURCE_CONTINUE

    def _make_random_order(self, paths: list[str]) -> list[str]:
        """Shuffle all paths while deferring recently chosen wallpapers."""
        recent = self._preference.get_strv(RECENT_RANDOM_PATHS_KEY)
        return shuffle_with_recent_last(paths, recent)

    def _choose_random_wallpaper(self, candidates: list[str]) -> str | None:
        """Choose outside the recent history, resetting when the pool is exhausted."""
        history_limit = self._preference.get_int(
            RANDOM_HISTORY_LIMIT_KEY, DEFAULT_RANDOM_HISTORY_LIMIT
        )
        if not 0 <= history_limit <= MAX_RANDOM_HISTORY:
            history_limit = DEFAULT_RANDOM_HISTORY_LIMIT
        selected, updated_history = choose_next(
            candidates,
            self._preference.get_strv(RECENT_RANDOM_PATHS_KEY),
            history_limit,
        )
        self._preference.set_strv(
            RECENT_RANDOM_PATHS_KEY, updated_history
        )
        return selected

    def _on_rotation_next(self, _button):
        if self._plain:
            return
        candidates = [
            path for path in self._paths
            if os.path.isfile(path)
        ]
        if not candidates:
            say("No available wallpapers match the current filters.")
            return
        path = self._choose_random_wallpaper(candidates)
        if path is None:
            return
        self._on_wallpaper_selected(None, path)
        self._on_apply_wallpaper(None)

    def _on_rotation_previous(self, _button):
        if self._plain:
            return
        for index in range(self._rotation_history_index - 1, -1, -1):
            path = self._rotation_history[index]
            if os.path.isfile(path):
                self._history_navigation = True
                try:
                    self._on_wallpaper_selected(None, path)
                    self._on_apply_wallpaper(None)
                finally:
                    self._history_navigation = False
                return
        say("There is no previous wallpaper in the saved history.")

    def _on_surprise_me(self, button):
        """Choose and apply a random wallpaper from the currently filtered set."""
        if self._plain:
            return

        candidates = [path for path in self._paths if os.path.isfile(path)]
        if not candidates:
            say("No available wallpapers match the current filters.")
            return

        path = self._choose_random_wallpaper(candidates)
        if path is None:
            return
        self._on_wallpaper_selected(None, path)
        self._on_apply_wallpaper(button)

    def _on_open_preview(self, _button):
        """Show the selected image in a fullscreen, pannable preview."""
        path = self._selected_path
        if self._plain or not path:
            return
        if not os.path.isfile(path):
            say("That wallpaper is no longer available.")
            self.preview_button.set_sensitive(False)
            return

        dialog = Adw.Dialog()
        dialog.set_title(os.path.basename(path))
        dialog.set_content_width(1100)
        dialog.set_content_height(750)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(True)
        toolbar.add_top_bar(header)
        dialog.set_child(toolbar)

        # The image area keeps a neutral backdrop independent of the app's
        # light/dark setting, but uses Adwaita widgets for all controls.
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.set_margin_top(12)
        outer.set_margin_bottom(12)
        outer.set_margin_start(12)
        outer.set_margin_end(12)
        toolbar.set_content(outer)

        scroller = Gtk.ScrolledWindow()
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        picture = Gtk.Picture()
        picture.set_can_shrink(True)
        picture.set_halign(Gtk.Align.START)
        picture.set_valign(Gtk.Align.START)
        scroller.set_child(picture)

        status = Gtk.Label(label="Loading full-resolution image…")
        status.add_css_class("dim-label")
        status.set_wrap(True)
        outer.append(status)
        outer.append(scroller)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        controls.set_halign(Gtk.Align.CENTER)
        zoom_label = Gtk.Label(label="Zoom")
        zoom = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0.25, 2.0, 0.25
        )
        zoom.set_value(0.5)
        zoom.set_digits(2)
        zoom.set_draw_value(True)
        zoom.set_size_request(240, -1)
        zoom.set_sensitive(False)
        controls.append(zoom_label)
        controls.append(zoom)

        apply_button = Gtk.Button(label="Set as wallpaper")
        apply_button.add_css_class("suggested-action")
        apply_button.connect("clicked", self._on_preview_apply, path, dialog)
        controls.append(apply_button)
        outer.append(controls)

        image_state = {"pixbuf": None}

        def update_zoom(scale):
            pixbuf = image_state["pixbuf"]
            if pixbuf is None:
                return
            factor = scale.get_value()
            picture.set_size_request(
                max(1, round(pixbuf.get_width() * factor)),
                max(1, round(pixbuf.get_height() * factor)),
            )

        zoom.connect("value-changed", update_zoom)

        def load_image():
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
                error_message = None
            except (GLib.Error, OSError) as error:
                pixbuf = None
                error_message = str(error)

            def show_image():
                if pixbuf is None:
                    status.set_text(f"Could not load preview: {error_message}")
                    apply_button.set_sensitive(False)
                    return GLib.SOURCE_REMOVE
                image_state["pixbuf"] = pixbuf
                picture.set_pixbuf(pixbuf)
                update_zoom(zoom)
                zoom.set_sensitive(True)
                status.set_text(
                    f"{pixbuf.get_width()} × {pixbuf.get_height()} px · "
                    "Scroll to pan at higher zoom"
                )
                return GLib.SOURCE_REMOVE

            GLib.idle_add(show_image)

        threading.Thread(target=load_image, daemon=True).start()
        dialog.present(self)

    def _on_preview_apply(self, _button, path, dialog):
        self._on_apply_wallpaper(None)
        dialog.close()

    def _detect_targets(self) -> set[str]:
        """Observe which wallpaper targets this desktop can actually apply."""
        background_keys = ()
        screensaver_keys = ()
        try:
            background_keys = Gio.Settings.new(
                "org.gnome.desktop.background"
            ).list_keys()
        except GLib.Error:
            pass
        try:
            screensaver_keys = Gio.Settings.new(
                "org.gnome.desktop.screensaver"
            ).list_keys()
        except GLib.Error:
            pass
        # The Wallpaper portal defines set-on in version 1, but on GNOME 40+
        # the lock screen reuses the desktop wallpaper and the option is
        # ignored, so gate it on the running shell version.
        return supported_targets(
            background_keys, screensaver_keys, portal_set_on_support=True,
            gnome_shell_version=gnome_shell_version(),
        )

    def _resolve_target(self) -> str:
        """Return the safe target for the saved preference on this desktop."""
        requested = self._preference.get_string(WALLPAPER_TARGET_KEY, "desktop")
        target = resolve_target(requested, self._target_capabilities)
        if target is None:
            say(f"Wallpaper target {requested!r} is not supported here; "
                "falling back to the desktop background.")
            if not self._plain:
                self._preference.set_string(WALLPAPER_TARGET_KEY, "desktop")
            return "desktop"
        return target

    def _on_apply_wallpaper(self, button):
        path = self._selected_path
        if not path:
            return False
        if self._portal_request_pending:
            say("A wallpaper change is already waiting for the desktop portal.")
            return False
        target = self._resolve_target()
        if (
            os.environ.get("WAYLAND_DISPLAY")
            or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        ):
            self._portal_request_pending = True
            self.set_wallpaper_button.set_sensitive(False)
            for action in self._apply_actions:
                action.set_enabled(False)
            request_wallpaper(
                path,
                lambda result, message: self._on_portal_wallpaper_result(
                    path, result, message, target
                ),
                set_on=portal_set_on(target) or "background",
            )
            return True
        return self._apply_wallpaper_gsettings(path, target)

    def _on_portal_wallpaper_result(self, path, result, message, target="desktop"):
        self._portal_request_pending = False
        self.set_wallpaper_button.set_sensitive(bool(self._selected_path))
        for action in self._apply_actions:
            action.set_enabled(bool(self._selected_path))
        if result is None:
            say("Wallpaper portal unavailable; using the existing GNOME settings method.")
            self._apply_wallpaper_gsettings(path)
            return
        if not result:
            say(message or "The desktop portal did not apply the wallpaper.")
            return
        if target in ("desktop", "both"):
            self._apply_placement_mode()
        self._record_applied_history(path)
        self._remember_recent_path(path)
        say(f"Wallpaper applied through the desktop portal: {path}")

    def _apply_placement_mode(self):
        """Apply the saved placement mode through the desktop's settings.

        Shared by the X11/GSettings and Wayland portal paths so choosing a
        mode has an effect regardless of how the wallpaper itself was set.
        """
        mode = self._preference.get_string(PLACEMENT_KEY, "fill")
        if mode not in MODES:
            mode = "fill"
        try:
            settings = Gio.Settings.new("org.gnome.desktop.background")
        except GLib.Error:
            say("Could not read desktop background settings for image placement.")
            return
        if not apply_gnome_placement(
            settings, mode,
            self._preference.get_string(PLACEMENT_BACKGROUND_KEY, "#000000"),
        ):
            say(f"Image placement {mode!r} is not supported by this desktop; "
                "the wallpaper was still applied.")

    def _apply_wallpaper_gsettings(self, path, target="desktop"):
        try:
            uri = GLib.filename_to_uri(path)
            settings = None
            if target in ("desktop", "both"):
                settings = Gio.Settings.new("org.gnome.desktop.background")
            keys = settings.list_keys() if settings is not None else ()
            updated = False
            if target in ("desktop", "both"):
                if "picture-uri" in keys:
                    settings.set_string("picture-uri", uri)
                    updated = True
                if "picture-uri-dark" in keys:
                    settings.set_string("picture-uri-dark", uri)
                    updated = True
            if target in ("lock", "both"):
                try:
                    lock_settings = Gio.Settings.new(
                        "org.gnome.desktop.screensaver"
                    )
                except GLib.Error:
                    lock_settings = None
                if lock_settings is not None:
                    lock_keys = lock_settings.list_keys()
                    for key in screensaver_keys_for_target(target):
                        if key in lock_keys:
                            lock_settings.set_string(key, uri)
                            updated = True
            if not updated:
                say("GNOME exposes no supported wallpaper URI setting.")
                return False
            if target in ("desktop", "both"):
                self._apply_placement_mode()
            self._record_applied_history(path)
            self._remember_recent_path(path)
            say(f"Wallpaper applied: {path}")
            return True
        except (GLib.Error, OSError, TypeError) as error:
            say(f"Could not set GNOME wallpaper: {error}")
            return False

    def _on_preview_matugen(self, _button):
        path = self._selected_path
        if not path or not os.path.isfile(path):
            say("Select an existing wallpaper before previewing Matugen colors.")
            return

        command = build_preview_command(path, self._matugen_args)
        self.preview_matugen_button.set_sensitive(False)

        def run_preview():
            try:
                result = subprocess.run(
                    command, capture_output=True, text=True, check=False,
                    timeout=120,
                )
                if result.returncode != 0:
                    detail = (result.stderr or result.stdout).strip()
                    if not detail:
                        detail = f"exit status {result.returncode}"
                    raise RuntimeError(detail.splitlines()[-1][:240])
                colors = parse_preview_output(result.stdout)
                GLib.idle_add(self._show_matugen_preview, path, colors)
            except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as error:
                GLib.idle_add(self._matugen_preview_failed, str(error))

        threading.Thread(target=run_preview, daemon=True).start()

    def _matugen_preview_failed(self, detail):
        self.preview_matugen_button.set_sensitive(bool(self._selected_path))
        say(f"Could not preview Matugen colors: {detail}")
        return GLib.SOURCE_REMOVE

    def _show_matugen_preview(self, path, colors):
        if self._selected_path != path:
            self.preview_matugen_button.set_sensitive(bool(self._selected_path))
            say("Wallpaper selection changed while the Matugen preview was running. Preview again.")
            return GLib.SOURCE_REMOVE

        self.preview_matugen_button.set_sensitive(True)
        dialog = Adw.Dialog()
        dialog.set_title("Matugen color preview")
        dialog.set_content_width(720)
        dialog.set_content_height(620)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(True)
        toolbar.add_top_bar(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)
        toolbar.set_content(content)

        note = Gtk.Label(
            label="Generated with your configured Matugen arguments. "
                  "No wallpaper, templates or system theme were changed."
        )
        note.set_wrap(True)
        note.set_xalign(0.0)
        note.add_css_class("dim-label")
        content.append(note)

        # Scroll the palettes: a small window must still reach every color.
        scroller = Gtk.ScrolledWindow()
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        content.append(scroller)

        palettes = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        palettes.set_halign(Gtk.Align.FILL)
        palettes.set_hexpand(True)
        palettes.set_valign(Gtk.Align.START)
        scroller.set_child(palettes)
        for mode in ("dark", "light"):
            entries = colors.get(mode)
            if not entries:
                continue
            group = Adw.PreferencesGroup()
            group.set_title(mode.title())
            group.set_hexpand(True)
            group.set_valign(Gtk.Align.START)
            for name, color in entries:
                row = Adw.ActionRow()
                row.set_title(name.replace("_", " ").title())
                display_color = color[:7] if len(color) == 9 else color
                rgba = Gdk.RGBA()
                if rgba.parse(display_color):
                    # A real swatch, drawn in the palette color, next to the
                    # hex value so the two can be compared at a glance.
                    swatch = Gtk.DrawingArea()
                    swatch.set_content_width(56)
                    swatch.set_content_height(24)
                    swatch.set_tooltip_text(display_color)
                    swatch.set_draw_func(
                        lambda _area, cr, w, h,
                        r=rgba.red, g=rgba.green, b=rgba.blue, a=rgba.alpha:
                        (cr.set_source_rgba(r, g, b, a),
                         cr.rectangle(0, 0, w, h), cr.fill())
                    )
                    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    box.append(swatch)
                    value = Gtk.Label(label=display_color)
                    value.add_css_class("monospace")
                    box.append(value)
                    row.add_suffix(box)
                else:
                    value = Gtk.Label(label=display_color)
                    value.add_css_class("monospace")
                    row.add_suffix(value)
                group.add(row)
            palettes.append(group)

        # Keep the actions visible while the palette area scrolls.
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        actions.set_margin_top(6)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: dialog.close())
        apply = Gtk.Button(label="Apply wallpaper + Matugen")
        apply.add_css_class("suggested-action")
        apply.connect("clicked", self._on_matugen_preview_apply, path, dialog)
        actions.append(cancel)
        actions.append(apply)
        toolbar.add_bottom_bar(actions)

        dialog.set_child(toolbar)
        dialog.connect("closed", self._on_matugen_preview_closed)
        dialog.present(self)
        return GLib.SOURCE_REMOVE

    def _on_matugen_preview_closed(self, _dialog):
        self.preview_matugen_button.set_sensitive(bool(self._selected_path))

    def _on_matugen_preview_apply(self, _button, path, dialog):
        if self._selected_path == path:
            self._on_apply_matugen(None)
        else:
            say("Wallpaper selection changed. Preview the new selection before applying Matugen.")
        dialog.close()

    def _on_apply_matugen(self, button):
        path = self._selected_path
        if not path:
            return

        # Delegate to the full theme pipeline so this button produces exactly
        # the same result as matugen.fish: wallpaper, Matugen colors, app
        # reloads, folder/cursor icons, GNOME settings and the layout hook.
        # The script accepts an already-selected wallpaper path, so it skips
        # its interactive picker.
        script = os.path.expanduser("~/Scripts/matugen.fish")
        if not os.path.isfile(script):
            say("matugen.fish is not installed; applying wallpaper only.")
            self._on_apply_wallpaper(button)
            return
        command = ["fish", script, path]

        def run_pipeline():
            try:
                result = subprocess.run(
                    command, capture_output=True, text=True, check=False
                )
                if result.returncode == 0:
                    message = "Theme applied (matugen.fish)."
                else:
                    detail = (result.stderr or result.stdout).strip()
                    if not detail:
                        detail = f"exit status {result.returncode}"
                    detail = detail.splitlines()[-1][:240]
                    message = f"Theme pipeline failed: {detail}"
            except OSError as error:
                message = f"Could not run the theme pipeline: {error}"
            GLib.idle_add(say, message)

        # Run off the GTK thread so the pipeline's hooks never freeze the UI.
        threading.Thread(target=run_pipeline, daemon=True).start()

    def _show_shortcuts(self, *_args):
        if not hasattr(Adw, "ShortcutsDialog"):
            # Older libadwaita: fall back to the plain text dialog.
            body = (
                "Ctrl+F filter, Ctrl+O folder, Ctrl+1…8 layout, ? help, "
                "Escape clear filter/close, Enter select, Left/Right browse."
            )
            dialog = Adw.MessageDialog.new(self, "Keyboard shortcuts", body)
            dialog.add_response("close", "Close")
            dialog.set_close_response("close")
            dialog.set_default_response("close")
            dialog.present()
            return

        dialog = Adw.ShortcutsDialog.new()

        general = Adw.ShortcutsSection.new("General")
        for title, accelerator in (
            ("Show wallpaper filter", "<Control>F"),
            ("Choose wallpaper folder", "<Control>O"),
            ("Show keyboard help", "question"),
            ("Toggle seamless wallpaper view", "<Control><Shift>s"),
            ("Exit seamless mode / clear filter / close", "Escape"),
        ):
            general.add(Adw.ShortcutsItem.new(title, accelerator))
        dialog.add(general)

        layouts = Adw.ShortcutsSection.new("Switch layout")
        for index, layout_id in enumerate(self._layout_ids[:8], start=1):
            layouts.add(Adw.ShortcutsItem.new(
                f"{LAYOUT_REGISTRY[layout_id].display_name}",
                f"<Control>{index}",
            ))
        dialog.add(layouts)

        browsing = Adw.ShortcutsSection.new("Browsing")
        for title, accelerator in (
            ("Move focus", "Left"),
            ("Move focus", "Right"),
            ("Select focused wallpaper", "Return"),
        ):
            browsing.add(Adw.ShortcutsItem.new(title, accelerator))
        dialog.add(browsing)

        dialog.present(self)

    def _on_key_pressed(self, controller, keyval, keycode, state):
        if (state & Gdk.ModifierType.CONTROL_MASK
                and state & Gdk.ModifierType.SHIFT_MASK
                and keyval in (Gdk.KEY_s, Gdk.KEY_S)):
            enabled = not self._preference.get_boolean(SEAMLESS_KEY, False)
            self._preference.set_boolean(SEAMLESS_KEY, enabled)
            if not self._preference.persistent:
                self._apply_seamless()  # fallback backend has no change signal
            return True
        if state & Gdk.ModifierType.CONTROL_MASK:
            layout_keys = (
                Gdk.KEY_1, Gdk.KEY_2, Gdk.KEY_3, Gdk.KEY_4,
                Gdk.KEY_5, Gdk.KEY_6, Gdk.KEY_7, Gdk.KEY_8,
            )
            if keyval in layout_keys:
                index = layout_keys.index(keyval)
                if index < len(self._layout_ids):
                    self._switch_to(self._layout_ids[index])
                    return True
        if keyval == Gdk.KEY_question:
            self._show_shortcuts()
            return True
        if keyval == Gdk.KEY_f and state & Gdk.ModifierType.CONTROL_MASK:
            self._set_search_visible(True)
            return True
        if keyval == Gdk.KEY_o and state & Gdk.ModifierType.CONTROL_MASK:
            self._on_choose_folder(None)
            return True
        if keyval == Gdk.KEY_Escape:
            if self._preference.get_boolean(SEAMLESS_KEY, False):
                self._preference.set_boolean(SEAMLESS_KEY, False)
                if not self._preference.persistent:
                    self._apply_seamless()
            elif self.search_entry.get_visible():
                self._set_search_visible(False)
            else:
                self.close()
            return True
        return False
