"""Ambient image surface behind Wallmat's gallery.

The selected wallpaper is decoded/downscaled by the shared asynchronous
ThumbnailLoader and displayed as a softly blurred, darkened backdrop. The
loader's disk cache is keyed by source path, mtime, size and thumbnail size.
Only the current selection may update the widget; stale callbacks are ignored.
"""

import os
import weakref

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Gdk, Graphene, GLib, Adw

from ambient_state import AmbientRequestState
from widgets.gsk_utils import (
    get_animations_enabled,
    lookup_named_color,
    watch_animations_enabled,
)
from widgets.thumbnail_loader import ThumbnailLoader


AMBIENT_THUMBNAIL_SIZE = 320
AMBIENT_BLUR_RADIUS = 6.0
AMBIENT_NODE_WIDTH = 320
AMBIENT_NODE_HEIGHT = 180
AMBIENT_SCRIM_ALPHA = 0.40
FADE_DURATION_US = 220_000
FADE_INTERVAL_MS = 16
LOAD_FALLBACK_TIMEOUT_MS = 2500


class AmbientBackground(Gtk.Widget):
    """Non-interactive image backdrop with bounded asynchronous loading."""

    def __init__(self):
        super().__init__()
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_can_target(False)
        self.add_css_class("wallmat-ambient-background")

        self._loader = ThumbnailLoader(
            max_concurrent=1,
            thumb_size=AMBIENT_THUMBNAIL_SIZE,
        )
        self._request_id = "wallmat-gallery-ambient"
        self._request_state = AmbientRequestState()
        self._requested_path = None
        self._pending_generation = None
        self._pending_timeout_id = None
        self._texture = None
        self._previous_texture = None
        # Keep immutable blurred render nodes for the two textures involved
        # in a transition. Opacity can animate without rebuilding the blur
        # effect on every frame.
        self._render_nodes = []
        self._fade_started_us = 0
        self._fade_source_id = None

        self._animations_enabled = get_animations_enabled()
        self._animation_settings = watch_animations_enabled(
            self._on_animations_changed
        )

        self._style_manager = Adw.StyleManager.get_default()
        self._high_contrast = self._style_manager.get_high_contrast()
        # Adw.StyleManager is a process-wide singleton. Avoid registering a
        # bound method directly, which would keep a closed window/widget
        # alive for the lifetime of the application.
        widget_ref = weakref.ref(self)

        def on_style_manager_changed(manager, pspec):
            widget = widget_ref()
            if widget is not None:
                widget._on_high_contrast_changed(manager, pspec)

        self._style_manager.connect(
            "notify::high-contrast", on_style_manager_changed
        )

        self._fallback_color = Gdk.RGBA()
        self._fallback_color.parse("#242424")
        self._scrim_color = Gdk.RGBA()
        self._scrim_color.parse("#000000")
        self._scrim_color.alpha = AMBIENT_SCRIM_ALPHA

    def set_wallpaper(self, path):
        """Request a cached/downscaled texture for the newly selected image."""
        self._requested_path = path
        generation = self._request_state.begin(path)
        self._loader.cancel(self._request_id)
        self._cancel_pending_timeout()

        if not path or not os.path.isfile(path) or self._high_contrast:
            self._clear_texture()
            return

        self._pending_generation = generation
        self._pending_timeout_id = GLib.timeout_add(
            LOAD_FALLBACK_TIMEOUT_MS,
            self._clear_if_still_pending,
            generation,
            path,
        )

        def on_ready(_item_id, texture):
            if not self._request_state.is_current(generation, path):
                return
            if self._high_contrast:
                return
            self._cancel_pending_timeout()
            self._show_texture(texture)

        self._loader.request(self._request_id, path, on_ready)

    def _cancel_pending_timeout(self):
        if self._pending_timeout_id is not None:
            GLib.source_remove(self._pending_timeout_id)
            self._pending_timeout_id = None
        self._pending_generation = None

    def _clear_if_still_pending(self, generation, path):
        self._pending_timeout_id = None
        if (self._pending_generation == generation
                and self._request_state.is_current(generation, path)):
            # ThumbnailLoader intentionally drops decode failures without
            # delivering a texture. Do not leave the previously selected
            # wallpaper visible forever if the new file is corrupt/unsupported.
            self._clear_texture()
        return GLib.SOURCE_REMOVE

    def _show_texture(self, texture):
        self._cancel_pending_timeout()
        if self._animations_enabled and self._texture is not None:
            self._previous_texture = self._texture
            self._texture = texture
            self._fade_started_us = GLib.get_monotonic_time()
            self._start_fade()
        else:
            self._stop_fade()
            self._previous_texture = None
            self._texture = texture
        self.queue_draw()

    def _clear_texture(self):
        self._cancel_pending_timeout()
        self._stop_fade()
        self._previous_texture = None
        self._texture = None
        self._render_nodes.clear()
        self.queue_draw()

    def _start_fade(self):
        self._stop_fade()
        self._fade_source_id = GLib.timeout_add(
            FADE_INTERVAL_MS, self._advance_fade
        )

    def _stop_fade(self):
        if self._fade_source_id is not None:
            GLib.source_remove(self._fade_source_id)
            self._fade_source_id = None

    def _advance_fade(self):
        elapsed = GLib.get_monotonic_time() - self._fade_started_us
        if elapsed >= FADE_DURATION_US:
            self._previous_texture = None
            self._fade_source_id = None
            self.queue_draw()
            return GLib.SOURCE_REMOVE
        self.queue_draw()
        return GLib.SOURCE_CONTINUE

    def _on_animations_changed(self, enabled):
        self._animations_enabled = bool(enabled)
        if not self._animations_enabled:
            self._stop_fade()
            self._previous_texture = None
            self.queue_draw()

    def _on_high_contrast_changed(self, _manager, _pspec):
        high_contrast = self._style_manager.get_high_contrast()
        if high_contrast == self._high_contrast:
            return
        self._high_contrast = high_contrast
        if high_contrast:
            self._request_state.begin(self._requested_path)
            self._loader.cancel(self._request_id)
            self._clear_texture()
        elif self._requested_path:
            self.set_wallpaper(self._requested_path)
        self.queue_draw()

    @staticmethod
    def _texture_bounds(texture, width, height):
        texture_width = max(1, texture.get_width())
        texture_height = max(1, texture.get_height())
        scale = max(width / texture_width, height / texture_height)
        draw_width = texture_width * scale
        draw_height = texture_height * scale
        return Graphene.Rect().init(
            (width - draw_width) / 2.0,
            (height - draw_height) / 2.0,
            draw_width,
            draw_height,
        )

    def _get_blurred_node(self, texture):
        # Build the blur at a fixed, thumbnail-scale resolution. The cached
        # node is then scaled to the window, so resizing and the opacity
        # crossfade never rebuild a full-window blur.
        for cached_texture, node in self._render_nodes:
            if cached_texture is texture:
                return node

        bounds = Graphene.Rect().init(
            0, 0, AMBIENT_NODE_WIDTH, AMBIENT_NODE_HEIGHT
        )
        target = self._texture_bounds(
            texture, AMBIENT_NODE_WIDTH, AMBIENT_NODE_HEIGHT
        )
        builder = Gtk.Snapshot.new()
        builder.push_clip(bounds)
        builder.push_blur(AMBIENT_BLUR_RADIUS)
        builder.append_texture(texture, target)
        builder.pop()
        builder.pop()
        node = builder.to_node()

        self._render_nodes.append((texture, node))
        if len(self._render_nodes) > 2:
            self._render_nodes.pop(0)
        return node

    def _append_texture(self, snapshot, texture, bounds, opacity):
        if texture is None or opacity <= 0.0:
            return
        node = self._get_blurred_node(texture)
        if node is None:
            return

        scale = max(
            bounds.size.width / AMBIENT_NODE_WIDTH,
            bounds.size.height / AMBIENT_NODE_HEIGHT,
        )
        draw_width = AMBIENT_NODE_WIDTH * scale
        draw_height = AMBIENT_NODE_HEIGHT * scale
        x = (bounds.size.width - draw_width) / 2.0
        y = (bounds.size.height - draw_height) / 2.0

        snapshot.push_clip(bounds)
        if opacity < 1.0:
            snapshot.push_opacity(opacity)
        snapshot.save()
        snapshot.translate(Graphene.Point().init(x, y))
        snapshot.scale(scale, scale)
        snapshot.append_node(node)
        snapshot.restore()
        if opacity < 1.0:
            snapshot.pop()
        snapshot.pop()

    def do_snapshot(self, snapshot):
        width = self.get_width()
        height = self.get_height()
        if width <= 0 or height <= 0:
            return

        bounds = Graphene.Rect().init(0, 0, width, height)
        background = lookup_named_color(
            self.get_style_context(), "window_bg_color", self._fallback_color
        )
        snapshot.append_color(background, bounds)

        if self._high_contrast or self._texture is None:
            return

        if self._previous_texture is not None and self._fade_started_us:
            elapsed = GLib.get_monotonic_time() - self._fade_started_us
            progress = min(1.0, max(0.0, elapsed / FADE_DURATION_US))
            self._append_texture(
                snapshot, self._previous_texture, bounds, 1.0 - progress
            )
            self._append_texture(snapshot, self._texture, bounds, progress)
        else:
            self._append_texture(snapshot, self._texture, bounds, 1.0)

        snapshot.append_color(self._scrim_color, bounds)
