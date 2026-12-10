"""
Layout #6: Horizontal Parallax Gallery (spec-ranked 6/8)

Two independently-scrollable Gtk.ScrolledWindow instances stacked in an
Overlay: a background layer of large, blurred/dimmed images that scrolls
at 0.3x, and a foreground layer of sharp thumbnails that scrolls at 1.0x
(driven by the user's actual scroll input). The foreground's Gtk.Adjustment
is the "driver" — its value-changed signal repositions the background
adjustment proportionally, which is the standard way to fake a parallax
effect in GTK4 since there's no native multi-speed-scroll primitive.

Both layers route through ThumbnailLoader (async, background-thread
decode, downscaled, cached) — an earlier version called
Gtk.Picture.set_filename() directly, which does a SYNCHRONOUS,
main-thread-blocking, full-resolution decode with no caching. With two
separate layers eagerly binding multiple large wallpapers each on
launch, that was causing multi-second (reported: ~40s) launch freezes.
"""

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Gdk, GdkPixbuf, Gio, GObject, GLib

from .base import WallLayout
from announce import say
from widgets.thumbnail_loader import ThumbnailLoader
from widgets.accessibility import wallpaper_accessible_name
from widgets.gsk_utils import (
    hide_scrollbars, register_css_once, enable_vertical_wheel_scroll,
)

PARALLAX_RATIO = 0.3
FG_ITEM_WIDTH = 180
FG_ITEM_MARGIN = 12  # 6px each side
FG_STRIDE = FG_ITEM_WIDTH + FG_ITEM_MARGIN  # per-item scroll increment, an estimate

_CSS_TEMPLATE = b"""
/* The theme draws a focus outline on the focused ListView row itself.
   Rows fill the scroller height, so that outline shows up as a tall
   rectangle around the whole row. Suppress it so the only focus ring is
   the one drawn on the wallpaper card (same approach as Glassmorphism).
   GTK 4.24 calls this node "row"; older releases used "listitem". */
/* Belt-and-braces: GTK/themes have used several node names for the row
   focus outline, and it is always an "outline", never our box-shadow
   ring. Kill every outline under this layout. */
.wallmat-parallax * {
    outline: none;
}

.wallmat-parallax row,
.wallmat-parallax row:focus,
.wallmat-parallax row:hover,
.wallmat-parallax row:selected,
.wallmat-parallax row:active,
.wallmat-parallax listitem,
.wallmat-parallax listitem:focus,
.wallmat-parallax listitem:hover,
.wallmat-parallax listitem:selected,
.wallmat-parallax listitem:active {
    outline: none;
    box-shadow: none;
    background: none;
    background-image: none;
    border: none;
}

.parallax-bg {
    /* Dim by darkening pixels, not via widget opacity, which would make
       the wallpaper see-through with a transparent window backdrop. */
    filter: brightness(0.45);
}
.parallax-fg {
    border-radius: 12px;
}
.parallax-fg.focused {
    opacity: 1.0;
    box-shadow: 0 0 0 3px {ring};
}
.parallax-fg.hovered {
    box-shadow: 0 0 0 2px rgba(255,255,255,0.35);
}

.hide-scrollbar scrollbar,
.hide-scrollbar scrollbar hover,
.hide-scrollbar scrollbar:disabled,
.hide-scrollbar scrollbar trough,
.hide-scrollbar scrollbar trough:backdrop,
.hide-scrollbar scrollbar slider,
.hide-scrollbar scrollbar slider:hover,
.hide-scrollbar scrollbar slider:disabled {
    min-width: 0;
    min-height: 0;
    margin: 0;
    padding: 0;
    background: none;
    background-image: none;
    border: none;
    box-shadow: none;
    outline: none;
}
"""


class _ParallaxItem(GObject.Object):
    path = GObject.Property(type=str)

    def __init__(self, path):
        super().__init__()
        self.path = path


class ParallaxGalleryLayout(WallLayout):
    display_name = "Parallax Gallery"
    performance_tier = "medium"

    def __init__(self):
        super().__init__()
        # Keyboard navigation moves focus only; selection (and the
        # wallpaper-selected emission that prints "Selected:") happens
        # exclusively on Enter or a click.
        self._focus = None
        self._live_fg: dict[str, Gtk.Picture] = {}  # path -> currently-bound fg picture
        self._live_bg: dict[str, Gtk.Picture] = {}  # path -> currently-bound bg picture
        # A single decode per path is shared by both layers. The two layers
        # previously used separate 640px/480px loaders, decoding every
        # wallpaper twice from the full-resolution source with no texture
        # sharing. 360px covers the 180x240 foreground card at 2x and is
        # already the size Masonry Grid caches, improving cross-layout reuse.
        self._textures: dict[str, object] = {}
        self._requested: set[str] = set()
        self._item_cache: dict[str, _ParallaxItem] = {}

    def build(self) -> Gtk.Widget:
        self.loader = ThumbnailLoader(thumb_size=360)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        outer.set_vexpand(True)
        outer.set_hexpand(True)
        outer.add_css_class("wallmat-parallax")

        overlay = Gtk.Overlay()
        overlay.set_vexpand(True)
        overlay.set_hexpand(True)

        # Background layer: larger, dimmed images
        self.bg_store = Gio.ListStore(item_type=_ParallaxItem)
        bg_factory = Gtk.SignalListItemFactory()
        bg_factory.connect("setup", self._on_bg_setup)
        bg_factory.connect("bind", self._on_bg_bind)
        bg_factory.connect("unbind", self._on_bg_unbind)
        self.bg_view = Gtk.ListView(
            model=Gtk.NoSelection(model=self.bg_store), factory=bg_factory
        )
        self.bg_view.set_orientation(Gtk.Orientation.HORIZONTAL)
        self.bg_view.set_can_target(False)  # background never receives input directly
        self.bg_scroller = Gtk.ScrolledWindow()
        # The ScrolledWindow itself owns/processes scroll-wheel input
        # independently of its child — marking only bg_view non-
        # targetable wasn't enough, since bg_scroller could still
        # directly capture your scroll gestures instead of letting them
        # pass through to fg_scroller on top. This is what was causing
        # navigation to drive the background layer instead of the
        # foreground.
        self.bg_scroller.set_can_target(False)
        self.bg_scroller.set_vexpand(True)
        self.bg_scroller.set_hexpand(True)
        self.bg_scroller.set_valign(Gtk.Align.FILL)
        self.bg_scroller.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self.bg_scroller.set_child(self.bg_view)
        self.bg_scroller.add_css_class("parallax-background")
        overlay.set_child(self.bg_scroller)

        # Foreground layer: sharp thumbnails, this is what the user scrolls
        self.fg_store = Gio.ListStore(item_type=_ParallaxItem)
        fg_factory = Gtk.SignalListItemFactory()
        fg_factory.connect("setup", self._on_fg_setup)
        fg_factory.connect("bind", self._on_fg_bind)
        fg_factory.connect("unbind", self._on_fg_unbind)
        self.selection = Gtk.SingleSelection(model=self.fg_store)
        self.selection.set_autoselect(False)
        self.selection.connect("selection-changed", self._on_selected)
        self.fg_view = Gtk.ListView(model=self.selection, factory=fg_factory)
        self.fg_view.set_orientation(Gtk.Orientation.HORIZONTAL)
        self.fg_scroller = Gtk.ScrolledWindow()
        self.fg_scroller.add_css_class("hide-scrollbar")
        self.fg_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        # Force both scrollers to actually overlap over the same full
        # area, rather than each sizing to its own content's natural
        # height — without this, bg's taller (400px) items vs fg's
        # shorter (240px) items could size each scroller differently,
        # rendering as two separate stacked rows instead of a true
        # layered parallax effect.
        self.fg_scroller.set_vexpand(True)
        self.fg_scroller.set_hexpand(True)
        self.fg_scroller.set_valign(Gtk.Align.FILL)
        self.fg_scroller.set_child(self.fg_view)
        overlay.add_overlay(self.fg_scroller)

        fg_adjustment = self.fg_scroller.get_hadjustment()
        fg_adjustment.connect("value-changed", self._on_fg_scroll)

        # Explicit keyboard navigation, not GtkListView's built-in arrow
        # handling — trusting that default behavior on a different layout
        # (Infinite Ribbon) previously caused a full blank-window crash,
        # so it's not something to rely on here without verifying it
        # first, which isn't possible without a live GTK4 environment.
        key_controller = Gtk.EventControllerKey()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.fg_view.add_controller(key_controller)
        self.fg_view.connect("realize", lambda w: w.grab_focus())

        def register_css(widget):
            display = widget.get_display()
            if display is None:
                return
            hide_scrollbars(self.fg_scroller)
            base = Gdk.RGBA()
            base.parse("#78aaff")
            result = widget.get_style_context().lookup_color("theme_selected_bg_color")
            if result[0]:
                base = result[1]
            ring = base.copy()
            ring.alpha = 0.55
            css = _CSS_TEMPLATE.replace(b"{ring}", ring.to_string().encode())
            register_css_once(
                "parallax-gallery", display, css,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

        self.fg_scroller.connect("realize", register_css)
        enable_vertical_wheel_scroll(self.fg_scroller)
        outer.append(overlay)

        hint = Gtk.Label(label="← / → to browse, Enter or click to select")
        hint.add_css_class("dim-label")
        hint.set_margin_bottom(6)
        self.hint_label = hint
        outer.append(hint)

        return outer

    def get_position(self):
        return self._focus

    def restore_position(self, index):
        self._set_focus(index, announce=False)

    def on_activate(self):
        self.fg_view.grab_focus()

    def _paint_path(self, path: str, texture):
        bg = self._live_bg.get(path)
        if bg is not None and bg.get_paintable() is not texture:
            bg.set_paintable(texture)
        fg = self._live_fg.get(path)
        if fg is not None and fg.get_paintable() is not texture:
            fg.set_paintable(texture)

    def _ensure_thumbnail(self, path: str):
        """One decode per path, shared by the foreground and background layers."""
        texture = self._textures.get(path)
        if texture is not None:
            self._paint_path(path, texture)
            return
        if path in self._requested:
            return
        self._requested.add(path)

        def on_ready(item_id, decoded):
            self._requested.discard(item_id)
            self._textures[item_id] = decoded
            self._paint_path(item_id, decoded)

        self.loader.request(path, path, on_ready)

    def _release_path_if_unused(self, path: str):
        if path in self._live_bg or path in self._live_fg:
            return
        if path in self._requested:
            self.loader.cancel(path)
            self._requested.discard(path)
        self._textures.pop(path, None)

    def _apply_wallpapers(self, paths: list[str]):
        # Share the same item objects between both layers — no 2N allocation
        # on every filter change — and drop state for paths no longer shown.
        items = []
        live = set()
        for path in paths:
            item = self._item_cache.get(path)
            if item is None:
                item = _ParallaxItem(path)
                self._item_cache[path] = item
            items.append(item)
            live.add(path)
        self.bg_store.splice(0, self.bg_store.get_n_items(), items)
        self.fg_store.splice(0, self.fg_store.get_n_items(), items)
        self._item_cache = {p: i for p, i in self._item_cache.items() if p in live}
        for path in list(self._requested):
            if path not in live:
                self.loader.cancel(path)
                self._requested.discard(path)
        for path in list(self._textures):
            if path not in live:
                self._textures.pop(path, None)
        self._n_items = len(paths)

        if paths:
            def focus_first(attempt=[0]):
                adjustment = self.fg_scroller.get_hadjustment()
                attempt[0] += 1
                if adjustment.get_upper() < FG_STRIDE and attempt[0] < 60:
                    return GLib.SOURCE_CONTINUE  # not measured enough yet — retry
                self._set_focus(0, announce=False)
                self.fg_view.grab_focus()
                return GLib.SOURCE_REMOVE

            GLib.idle_add(focus_first)

    def _on_bg_setup(self, factory, list_item):
        picture = Gtk.Picture()
        picture.set_content_fit(Gtk.ContentFit.COVER)
        picture.set_size_request(320, 400)
        # Dimming comes from .parallax-bg's brightness filter, so the
        # picture stays fully opaque (no see-through wallpaper).
        picture.add_css_class("parallax-bg")
        picture.set_halign(Gtk.Align.CENTER)
        picture.set_valign(Gtk.Align.CENTER)
        picture.set_hexpand(False)
        picture.set_vexpand(False)
        list_item.set_child(picture)

    def _on_bg_bind(self, factory, list_item):
        item: _ParallaxItem = list_item.get_item()
        picture: Gtk.Picture = list_item.get_child()
        picture.set_paintable(None)  # clear stale content while loading
        self._live_bg[item.path] = picture
        texture = self._textures.get(item.path)
        if texture is not None:
            picture.set_paintable(texture)
        self._ensure_thumbnail(item.path)

    def _on_bg_unbind(self, factory, list_item):
        item: _ParallaxItem = list_item.get_item()
        if item is not None:
            self._live_bg.pop(item.path, None)
            self._release_path_if_unused(item.path)
        picture: Gtk.Picture = list_item.get_child()
        picture.set_paintable(None)

    def _on_fg_setup(self, factory, list_item):
        picture = Gtk.Picture()
        picture.set_content_fit(Gtk.ContentFit.COVER)
        picture.set_size_request(180, 240)
        picture.set_halign(Gtk.Align.CENTER)
        picture.set_valign(Gtk.Align.CENTER)
        picture.set_hexpand(False)
        picture.set_vexpand(False)
        picture.set_margin_start(6)
        picture.set_margin_end(6)
        picture.add_css_class("parallax-fg")
        picture.set_cursor_from_name("pointer")
        # Hover feedback — the foreground row's own default GTK hover
        # highlight isn't suppressed here the way the carousel's is, but
        # ListView rows over a Picture leaf don't reliably show it either;
        # this makes it explicit and visible.
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda c, x, y, p=picture: p.add_css_class("hovered"))
        motion.connect("leave", lambda c, p=picture: p.remove_css_class("hovered"))
        picture.add_controller(motion)
        list_item.set_child(picture)

    def _on_fg_bind(self, factory, list_item):
        item: _ParallaxItem = list_item.get_item()
        picture: Gtk.Picture = list_item.get_child()
        self._live_fg[item.path] = picture
        picture.set_paintable(None)

        # A recycled row must carry the same focus-ring state the row it
        # replaced had, or the ring flickers to the wrong card.
        focus_item = None
        if self._focus is not None:
            focus_item = self.fg_store.get_item(self._focus)
        is_focused = focus_item is not None and item.path == focus_item.path
        selected_item = self.selection.get_selected_item()
        is_selected = selected_item is item
        description = "Selected" if is_selected else "Wallpaper thumbnail"
        if is_focused:
            description += "; keyboard focus"
        picture.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            [wallpaper_accessible_name(item.path), description],
        )
        if is_focused:
            picture.add_css_class("focused")
        else:
            picture.remove_css_class("focused")

        texture = self._textures.get(item.path)
        if texture is not None:
            picture.set_paintable(texture)
        self._ensure_thumbnail(item.path)

    def _on_fg_unbind(self, factory, list_item):
        item: _ParallaxItem = list_item.get_item()
        if item is not None:
            self._live_fg.pop(item.path, None)
            self._release_path_if_unused(item.path)
        picture: Gtk.Picture = list_item.get_child()
        picture.set_paintable(None)
        picture.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            ["Wallpaper thumbnail", "Recycled wallpaper image"],
        )
        picture.remove_css_class("focused")
        picture.remove_css_class("hovered")

    def _on_fg_scroll(self, adjustment):
        bg_adjustment = self.bg_scroller.get_hadjustment()
        bg_adjustment.set_value(adjustment.get_value() * PARALLAX_RATIO)

    def _on_selected(self, selection, position, n_items):
        item = self.selection.get_selected_item()
        for path, picture in self._live_fg.items():
            is_selected = item is not None and item.path == path
            is_focused = False
            if self._focus is not None:
                focus_item = self.fg_store.get_item(self._focus)
                is_focused = focus_item is not None and focus_item.path == path
            description = "Selected" if is_selected else "Wallpaper thumbnail"
            if is_focused:
                description += "; keyboard focus"
            picture.update_property(
                [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                [wallpaper_accessible_name(path), description],
            )
        if item is not None:
            self.emit_focused_path(item.path)
            self.emit("wallpaper-selected", item.path)

    def _on_key_pressed(self, controller, keyval, keycode, state):
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            if not getattr(self, "_n_items", 0):
                return True  # consume the key even if not ready yet
            if self._focus is None:
                self._focus = 0
            step = 1 if keyval == Gdk.KEY_Right else -1
            new_position = max(0, min(self._n_items - 1, self._focus + step))
            self._set_focus(new_position)
            return True  # fully consume — do not let GtkListView's own handling run too
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self._focus is not None:
                # Only Enter (or a click) commits the selection, which is
                # what triggers the wallpaper-selected emission.
                self.selection.set_selected(self._focus)
            return True
        return False

    def _stride(self) -> float:
        """Real per-row width from GtkListView's own measurement.

        The FG_STRIDE estimate (180px card + 12px margins) is wrong; GTK
        allocates ~204px per row, so the focused card drifted away from
        the viewport centre more the deeper you scrolled.
        """
        n = self.fg_store.get_n_items()
        if n < 1:
            return FG_STRIDE
        adjustment = self.fg_scroller.get_hadjustment()
        if adjustment.get_upper() > 0:
            return adjustment.get_upper() / n
        return FG_STRIDE

    def _scroll_to_index(self, position: int):
        """Centre an item WITHOUT changing selection.

        GtkListView.scroll_to() only guarantees visibility, not centring,
        so set the adjustment directly using GTK's measured row width.
        The background layer follows via _on_fg_scroll.
        """
        adjustment = self.fg_scroller.get_hadjustment()
        stride = self._stride()
        viewport_width = self.fg_scroller.get_width()
        target = position * stride + stride / 2.0 + 6.0 - viewport_width / 2.0
        adjustment.set_value(max(0.0, target))

    def _apply_focus_to_live(self):
        focus_path = None
        if self._focus is not None:
            item = self.fg_store.get_item(self._focus)
            if item is not None:
                focus_path = item.path
        selected_item = self.selection.get_selected_item()
        for path, picture in self._live_fg.items():
            is_focused = path == focus_path
            is_selected = selected_item is not None and selected_item.path == path
            description = "Selected" if is_selected else "Wallpaper thumbnail"
            if is_focused:
                description += "; keyboard focus"
            picture.update_property(
                [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                [os.path.basename(path), description],
            )
            if is_focused:
                picture.add_css_class("focused")
            else:
                picture.remove_css_class("focused")

    def _set_focus(self, position: int, announce: bool = True):
        if not getattr(self, "_n_items", 0):
            return
        position = max(0, min(self._n_items - 1, position))
        self._focus = position
        self._scroll_to_index(position)
        self._apply_focus_to_live()
        item = self.fg_store.get_item(position)
        self.emit_focused_path(item.path)
        if announce:
            say(f"Focus: {item.path}")
