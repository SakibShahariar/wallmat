"""
Three image-first gallery compositions inspired by modern wallpaper pickers.

All layouts share a lightweight snapshot widget: only visible thumbnails are
requested, decoding is delegated to ThumbnailLoader, and focus is independent
from committed selection. No opaque gallery background is painted.
"""
import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
from gi.repository import Gtk, Gdk, Graphene, GObject

from .base import WallLayout
from widgets.thumbnail_loader import ThumbnailLoader
from widgets.gsk_utils import draw_texture_cover, get_accent_rgba, widget_has_keyboard_focus


class _CompositionCanvas(Gtk.Widget):
    __gtype_name__ = "WallmatCompositionCanvas"
    __gsignals__ = {
        "wallpaper-selected": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "wallpaper-focused": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(True)
        self.set_accessible_role(Gtk.AccessibleRole.GROUP)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.paths = []
        self.focus = 0
        self.selected = -1
        self.textures = {}
        self.requested = set()
        self.loader = ThumbnailLoader(thumb_size=900 if mode == "hero" else 560,
                                      max_concurrent=2)
        self._rects = []
        click = Gtk.GestureClick()
        click.connect("released", self._on_click)
        self.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self.set_cursor_from_name("pointer")


    def set_paths(self, paths):
        for path in tuple(self.requested):
            self.loader.cancel(path)
        self.requested.clear()
        self.paths = list(paths)
        self.textures.clear()
        self.focus = min(self.focus, max(0, len(self.paths) - 1))
        self.selected = -1
        self._update_accessibility()
        self.queue_draw()

    def _update_accessibility(self):
        if not self.paths:
            label = f"{self.mode.title()} wallpaper gallery"
            description = "No wallpapers available."
        else:
            focused = os.path.basename(self.paths[self.focus])
            label = f"{self.mode.title()} gallery: {focused}"
            description = (f"Focused wallpaper {self.focus + 1} of {len(self.paths)}: "
                           f"{focused}. Use Left and Right to browse; Enter to select.")
        self.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            [label, description],
        )

    def set_focus(self, index):
        if not self.paths:
            return
        self.focus = max(0, min(len(self.paths) - 1, index))
        self._update_accessibility()
        self.queue_draw()

    def _request(self, path):
        if path in self.textures or path in self.requested:
            return
        self.requested.add(path)

        def ready(item_id, texture):
            self.requested.discard(item_id)
            if item_id in self.paths:
                self.textures[item_id] = texture
                self.queue_draw()

        self.loader.request(path, path, ready)

    def _layout_rects(self, width, height):
        n = len(self.paths)
        if not n or width < 1 or height < 1:
            return []
        gap = max(8, min(16, width * 0.012))
        rects = []
        if self.mode == "hero":
            hero_h = max(height * 0.56, height - 190)
            rects.append((gap, gap, width - 2 * gap, hero_h - gap, self.focus))
            strip_y = hero_h + gap
            candidates = [index for index in range(n) if index != self.focus]
            count = min(6, len(candidates))
            thumb_w = (width - gap * (count + 1)) / max(1, count)
            start = max(0, min(self.focus - count // 2, len(candidates) - count))
            for slot in range(count):
                idx = candidates[start + slot]
                rects.append((gap + slot * (thumb_w + gap), strip_y,
                              thumb_w, max(90, height - strip_y - gap), idx))
        elif self.mode == "editorial":
            # An editorial lead image with a deliberately uneven supporting grid.
            lead_w = width * 0.57
            lead_h = height * 0.64
            rects.append((gap, gap, lead_w - gap, lead_h - gap, self.focus))
            right_x = lead_w + gap
            right_w = width - right_x - gap
            top_h = height * 0.36
            if n > 1:
                rects.append((right_x, gap, right_w, top_h, (self.focus + 1) % n))
            lower_y = top_h + gap * 2
            lower_h = height - lower_y - gap
            left_w = (width - 3 * gap) * 0.42
            if n > 2:
                rects.append((gap, lead_h + gap, left_w, lower_h,
                              (self.focus + 2) % n))
            if n > 3:
                rects.append((left_w + gap * 2, lead_h + gap,
                              width - left_w - 3 * gap, lower_h,
                              (self.focus + 3) % n))
            if n > 4:
                # Fifth image appears as a narrow top-left accent tile.
                rects.append((lead_w + gap, top_h + gap * 2,
                              right_w * 0.48, max(1, lower_h * 0.36),
                              (self.focus + 4) % n))
        else:
            # Cinematic depth carousel. Center card is largest; neighbors recede.
            card_w = min(width * 0.54, height * 1.05)
            card_h = min(height * 0.78, card_w * 0.68)
            cx, cy = width / 2, height / 2
            for rel in (2, -2, 1, -1, 0):
                idx = self.focus + rel
                if 0 <= idx < n:
                    scale = 0.58 if abs(rel) == 2 else (0.78 if abs(rel) == 1 else 1)
                    w, h = card_w * scale, card_h * scale
                    x = cx + rel * card_w * 0.43 - w / 2
                    y = cy - h / 2 + (abs(rel) * 8)
                    rects.append((x, y, w, h, idx))
        return rects

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 420, 760, -1, -1
        return 300, 520, -1, -1

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        self._rects = self._layout_rects(width, height)
        visible = {self.paths[r[4]] for r in self._rects if r[4] < len(self.paths)}
        for path in tuple(self.requested - visible):
            self.loader.cancel(path)
            self.requested.discard(path)
        for x, y, w, h, idx in self._rects:
            if idx >= len(self.paths) or w <= 0 or h <= 0:
                continue
            path = self.paths[idx]
            self._request(path)
            rect = Graphene.Rect().init(x, y, w, h)
            rounded = Gsk.RoundedRect()
            rounded.init_from_rect(rect, 12.0)
            snapshot.push_rounded_clip(rounded)
            texture = self.textures.get(path)
            if texture is not None:
                draw_texture_cover(snapshot, texture, x, y, w, h)
            else:
                placeholder = Gdk.RGBA()
                placeholder.parse("rgba(128,128,128,0.18)")
                snapshot.append_color(placeholder, rect)
            snapshot.pop()
            if idx == self.focus:
                accent = get_accent_rgba()
                border = Gsk.RoundedRect()
                border.init_from_rect(rect, 12.0)
                widths = [3.0, 3.0, 3.0, 3.0]
                colors = [accent, accent, accent, accent]
                snapshot.append_border(border, widths, colors)
            elif idx == self.selected:
                subtle = Gdk.RGBA()
                subtle.parse("rgba(255,255,255,0.65)")
                border = Gsk.RoundedRect()
                border.init_from_rect(rect, 12.0)
                snapshot.append_border(border, [1.5] * 4, [subtle] * 4)

    def _on_click(self, gesture, presses, x, y):
        for rx, ry, rw, rh, idx in reversed(self._rects):
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                self.focus = idx
                self.selected = idx
                self._update_accessibility()
                self.queue_draw()
                self.emit("wallpaper-focused", self.paths[idx])
                self.emit("wallpaper-selected", self.paths[idx])
                return

    def _on_key(self, controller, keyval, keycode, state):
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            if self.paths:
                self.focus = max(0, min(len(self.paths) - 1,
                                        self.focus + (1 if keyval == Gdk.KEY_Right else -1)))
                self._update_accessibility()
                self.queue_draw()
                self.emit("wallpaper-focused", self.paths[self.focus])
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.paths:
                self.selected = self.focus
                self.queue_draw()
                self.emit("wallpaper-selected", self.paths[self.focus])
            return True
        return False


class _CompositionLayout(WallLayout):
    mode = "hero"
    performance_tier = "medium"
    hint = "Use ← / → to browse; Enter or click to select"

    def build(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_hexpand(True)
        outer.set_vexpand(True)
        self.canvas = _CompositionCanvas(self.mode)
        self.canvas.connect("wallpaper-selected",
                            lambda canvas, path: self.emit("wallpaper-selected", path))
        self.canvas.connect("wallpaper-focused",
                            lambda canvas, path: self.emit_focused_path(path))
        outer.append(self.canvas)
        hint = Gtk.Label(label=self.hint)
        hint.add_css_class("dim-label")
        hint.set_margin_bottom(4)
        self.hint_label = hint
        outer.append(hint)
        return outer

    def _apply_wallpapers(self, paths):
        self.canvas.set_paths(paths)
        if paths:
            self.emit_focused_path(paths[0])

    def get_position(self):
        return self.canvas.focus if self.canvas.paths else None

    def restore_position(self, index):
        self.canvas.set_focus(index)
        if self.canvas.paths:
            self.emit_focused_path(self.canvas.paths[self.canvas.focus])

    def select_path(self, path):
        try:
            index = self._paths.index(path)
        except ValueError:
            return False
        self.canvas.set_focus(index)
        self.canvas.selected = index
        self.canvas.queue_draw()
        self.emit_focused_path(path)
        return True

    def on_activate(self):
        self.canvas.grab_focus()


class HeroGalleryLayout(_CompositionLayout):
    display_name = "Hero Gallery"
    mode = "hero"
    performance_tier = "fast"
    hint = "Browse the full-size wallpaper above or choose from the thumbnail rail"


class EditorialGridLayout(_CompositionLayout):
    display_name = "Editorial Grid"
    mode = "editorial"
    performance_tier = "medium"
    hint = "Select a composition tile; use ← / → to move the focal image"


class CinematicCarouselLayout(_CompositionLayout):
    display_name = "Cinematic Carousel"
    mode = "cinematic"
    performance_tier = "medium"
    hint = "Use ← / → to move through the carousel; Enter or click to select"
