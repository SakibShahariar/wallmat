"""
Layout #8: Radial Fan-Out Selector (spec-ranked 7/8, "Hard" feasibility)

Cards fan out from a center pivot point like a hand of cards, using polar
coordinates: each card's position and rotation are a function of its
angular offset from the "front" (top, angle=0) card.

Completed prototype (previous version deferred to Rust):

- Bounded window: this is a single custom Gtk.Widget that paints at most
  FAN_WINDOW cards (a fixed window around the front card) regardless of
  library size. The angular step is decoupled from N, so a 10,000-image
  folder is as cheap to draw as an 8-image one; scrolling/keyboard wrap
  around the whole library via modulo. Thumbnails are requested only for
  the visible window and cached in a small LRU.
- Re-flows on resize: positions are recomputed every snapshot from the
  widget's live width/height, so the fan re-centers and rescales instead
  of pegging to a hardcoded point as Gtk.Fixed did.
- Back-to-front paint order via a mutable list, like stacked_deck.py's
  deck — the front (top) card always paints last so it's the readable one;
  the rest peek out behind it in a partial hand.
- Interaction: ←/→ or mouse/touchpad scroll cycles which card is "front";
  clicking a card selects and emits wallpaper-selected.

Images route through ThumbnailLoader (async, downscaled, cached).
"""

import math
from collections import OrderedDict

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
from gi.repository import Gtk, Gdk, Graphene, Gsk

from .base import WallLayout
from announce import say
from widgets.thumbnail_loader import ThumbnailLoader
from widgets.accessibility import wallpaper_accessible_name
from widgets.gsk_utils import draw_card, widget_has_keyboard_focus

CARD_WIDTH = 120
CARD_HEIGHT = 160
MAX_FAN_ANGLE_DEG = 60  # total arc span across the visible fan
PIVOT_BOTTOM_MARGIN = 44
# Only this many cards are ever drawn at once. Dividing the arc by the
# whole library made cards overlap into a single stack on large folders;
# a fixed window keeps them readable and makes per-frame work O(1).
FAN_WINDOW = 7
# Keep only a small LRU of decoded textures. Scrolling through a 10,000
# image library must not accumulate 10,000 textures in memory.
MAX_TEXTURES = 64


def _fan_rels(n: int) -> list[int]:
    """Paint offsets for a library of n cards, outermost first.

    For small libraries every card fits in the fan. Beyond FAN_WINDOW we
    draw only a fixed window around the front card; scrolling still wraps
    through the whole library via modulo indexing.
    """
    if n <= 0:
        return []
    if n <= FAN_WINDOW:
        rels = list(range(-(n // 2), n - (n // 2)))
    else:
        half = FAN_WINDOW // 2
        rels = list(range(-half, half + 1))
    return sorted(rels, key=lambda r: -abs(r))


class _FanWidget(Gtk.Widget):
    __gtype_name__ = "FanWidget"

    def __init__(self):
        super().__init__()
        self.set_overflow(Gtk.Overflow.VISIBLE)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_focusable(True)
        self.set_size_request(560, 380)

        self._paths: list[str] = []
        self._textures: OrderedDict[str, Gdk.Texture] = OrderedDict()
        # Paths with an outstanding debounce/decode. Only the handful of
        # on-screen cards are ever requested (see do_snapshot); the previous
        # eager per-path loop scheduled one GLib timeout for every wallpaper
        # in the library on every filter refresh.
        self._requested: set[str] = set()
        self._rels: list[int] = []
        self._loader = ThumbnailLoader(thumb_size=320)  # cards render at 120x160
        self._front = 0
        self._selection = 0  # path index last explicitly selected
        self._hovered = False
        self.on_focus = None
        self._update_accessible_summary()

        scroll = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.HORIZONTAL
        )
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        key = Gtk.EventControllerKey()
        key.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key)

        click = Gtk.GestureClick.new()
        click.connect("released", self._on_click)
        self.add_controller(click)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda c, x, y: self._set_hovered(True))
        motion.connect("leave", lambda c: self._set_hovered(False))
        self.add_controller(motion)

        # Click-anywhere-in-the-fan selects the nearest card — a pointer
        # cursor signals that up front, since this hand-drawn widget has
        # no other affordance telling the user the fan is clickable.
        self.set_cursor_from_name("pointer")

        self.connect("realize", lambda w: w.grab_focus())

    def _update_accessible_summary(self):
        if not self._paths:
            label = "Radial fan wallpaper browser"
            description = "No wallpapers. Use Left and Right to browse; press Enter to select."
        else:
            focused = wallpaper_accessible_name(self._paths[self._front])
            selected = wallpaper_accessible_name(self._paths[self._selection])
            label = f"Radial fan: {focused}"
            description = (
                f"Keyboard focus: {focused}. Selected wallpaper: {selected}. "
                "Use Left and Right to browse; press Enter to select."
            )
        self.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            [label, description],
        )

    def _set_hovered(self, value: bool):
        if value != self._hovered:
            self._hovered = value
            self.queue_draw()

    def set_paths(self, paths: list[str]):
        self._paths = list(paths)
        self._rels = _fan_rels(len(paths))
        self._textures.clear()
        for path in self._requested:
            self._loader.cancel(path)
        self._requested.clear()
        self._front = 0
        self._selection = 0
        self._update_accessible_summary()
        self.queue_draw()

    def _ensure_thumbnail(self, path: str):
        """Request a thumbnail only for a card that is actually on screen."""
        if path in self._textures:
            self._textures.move_to_end(path)
            return
        if path in self._requested:
            return
        self._requested.add(path)

        def on_ready(item_id, texture):
            self._requested.discard(item_id)
            self._textures[item_id] = texture
            self._textures.move_to_end(item_id)
            while len(self._textures) > MAX_TEXTURES:
                self._textures.popitem(last=False)
            self.queue_draw()

        self._loader.request(path, path, on_ready)

    def _cycle_front(self, delta: int, announce: bool = False):
        """Move which card is top-of-fan (keyboard focus). Selection is
        NOT touched — commit with _commit_selection() (Enter / click)."""
        if not self._paths:
            return
        self._front = (self._front + delta) % len(self._paths)
        self._update_accessible_summary()
        self.queue_draw()
        if self.on_focus is not None:
            self.on_focus(self._paths[self._front])
        if announce:
            say(f"Focus: {self._paths[self._front]}")

    def _commit_selection(self):
        """Commit the current front card as the selection — the only path
        that triggers wallpaper-selected (and its "Selected:" print)."""
        if not self._paths:
            return
        self._selection = self._front
        self._update_accessible_summary()
        if self.on_focus is not None:
            self.on_focus(self._paths[self._front])
        self.emit_selection()

    @staticmethod
    def _card_size_for_radius(radius: float):
        # Card size is decoupled from the (large) arc radius: the pivot now
        # sits below the widget, so the radius can be big enough to separate
        # cards without inflating them.
        card_w = max(130.0, min(160.0, radius * 0.25))
        return card_w, card_w * 1.34

    def _radius(self) -> float:
        """Arc radius chosen for card separation, not available height."""
        width = max(1, self.get_width())
        return max(360.0, min(700.0, width * 0.7))

    def _card_size(self):
        """Size cards relative to the fan radius, not the whole widget."""
        return self._card_size_for_radius(self._radius())

    def _geometry(self):
        """Returns (pivot_x, pivot_y, radius, angle_step, start_angle)."""
        width = self.get_width()
        height = self.get_height()
        pivot_x = width / 2.0
        radius = self._radius()
        # Put the arc centre below the widget so a large radius (good card
        # separation) can coexist with a vertically centred fan. Only the
        # card positions are visible; the pivot itself is not drawn.
        half_arc = math.radians(MAX_FAN_ANGLE_DEG / 2.0)
        card_h = self._card_size()[1]
        pivot_y = height / 2.0 + radius * (1.0 + math.cos(half_arc)) / 2.0 + card_h / 2.0
        # Spread the visible window across the arc. With a huge library
        # the old 60/(n-1) step collapsed every card onto the same spot.
        span_cards = min(len(self._paths), FAN_WINDOW)
        step = (math.radians(MAX_FAN_ANGLE_DEG / max(1, span_cards - 1))
                if span_cards > 1 else 0.0)

        # start_angle=0, NOT -MAX_FAN_ANGLE_DEG/2: `rel` (used everywhere
        # this return value feeds into) is a SIGNED offset from the front
        # card, already centered at 0 by construction (see the `rels`
        # computation in do_snapshot/_on_click). A -30 deg start_angle
        # here was left over from treating rel as an unsigned 0..n-1
        # index — with the signed convention actually in use, it instead
        # shifted the ENTIRE fan 30 deg off-center for every n, so the
        # front card (rel=0) rendered at angle=-30 deg rather than the
        # angle=0 "top, dead center" position this file's own docstring
        # describes and that Enter/click logic assumes. For n=2 it was
        # worse: both cards crammed into -90..-30 deg, nothing to the
        # right of center at all. start_angle=0 makes rel=0 -> angle=0
        # directly, and the fan is symmetric around the front card.
        start_angle = 0.0
        return pivot_x, pivot_y, radius, step, start_angle

    def _card_rect(self, pivot_x, pivot_y, radius, start_angle, step, rel: int):
        """Bottom-center of the card sits on the arc; card rotated about
        that point. Returns (bottom_x, bottom_y, angle_rad)."""
        angle = start_angle + rel * step
        bx = pivot_x + radius * math.sin(angle)
        by = pivot_y - radius * math.cos(angle)
        return bx, by, angle

    def _on_scroll(self, controller, dx, dy):
        delta = dy if dy != 0 else dx
        if delta != 0 and len(self._paths) > 1:
            self._cycle_front(1 if delta < 0 else -1)
        return True

    def _on_key_pressed(self, controller, keyval, keycode, state):
        n = len(self._paths)
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            if not n:
                return True
            step = 1 if keyval == Gdk.KEY_Right else -1
            self._cycle_front(step, announce=True)
            return True
        if keyval in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down):
            # Jump a whole visible window so huge libraries are navigable.
            if not n:
                return True
            step = FAN_WINDOW if keyval == Gdk.KEY_Page_Down else -FAN_WINDOW
            self._cycle_front(step, announce=True)
            return True
        if keyval in (Gdk.KEY_Home, Gdk.KEY_End):
            if not n:
                return True
            target = n - 1 if keyval == Gdk.KEY_End else 0
            self._cycle_front(target - self._front, announce=True)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._commit_selection()
            return True
        return False

    def _on_click(self, gesture, n_press, x, y):
        if not self._paths:
            return
        pivot_x, pivot_y, radius, step, start_angle = self._geometry()
        card_w, card_h = self._card_size()
        # Find the card whose fanned rect contains the click. Most cards
        # overlap; the topmost (smallest |rel|) match wins — walk the SAME
        # order do_snapshot paints in (outermost first, front/rel=0 last)
        # and remember the last hit. Iterating in plain ascending `rel`
        # order here (instead of this paint order) was a real bug: on a
        # tie in |rel| (e.g. rel=-2 and rel=+2), "last one wins" picked
        # whichever had the larger rel, not whichever was actually drawn
        # on top — so a click in an overlap zone could select a card
        # other than the one visibly under the cursor.
        hit = None
        n = len(self._paths)
        for rel in self._rels:
            idx = (self._front + rel) % n
            bx, by, angle = self._card_rect(pivot_x, pivot_y, radius, start_angle, step, rel)
            # Point in unrotated card space (card drawn at -w/2..w/2, -h..0)
            cos_a, sin_a = math.cos(-angle), math.sin(-angle)
            rx, ry = x - bx, y - by
            local_x = rx * cos_a - ry * sin_a
            local_y = rx * sin_a + ry * cos_a
            if -card_w / 2 <= local_x <= card_w / 2 and -card_h <= local_y <= 0:
                hit = idx
        if hit is not None:
            # Click = intent to select: make clicked card front + commit.
            self._front = hit
            self.queue_draw()
            self._commit_selection()

    def emit_selection(self):
        if self._paths:
            self.on_select(self._paths[self._selection])

    # -- sizing --

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 560, 900, -1, -1
        return 380, 520, -1, -1

    def do_snapshot(self, snapshot: Gtk.Snapshot):
        width = self.get_width()
        height = self.get_height()
        if width <= 0 or height <= 0 or not self._paths:
            return

        pivot_x, pivot_y, radius, step, start_angle = self._geometry()
        card_w, card_h = self._card_size()
        n = len(self._paths)

        # Paint order: angularly-outermost first, front (rel=0) last, so
        # the top card is drawn on top and stays readable. The offsets are
        # precomputed in set_paths and bounded by FAN_WINDOW.
        rels = self._rels
        visible_paths = set()
        for rel in rels:
            idx = (self._front + rel) % n
            bx, by, angle = self._card_rect(pivot_x, pivot_y, radius, start_angle, step, rel)

            # Virtualization: skip cards entirely off-screen.
            if bx < -card_w or bx > width + card_w or \
               by < -card_h or by > height + card_h:
                continue

            path = self._paths[idx]
            visible_paths.add(path)
            self._ensure_thumbnail(path)
            if path in self._textures:
                self._textures.move_to_end(path)
            selected = idx == self._selection
            focused = idx == self._front and not selected and widget_has_keyboard_focus(self)

            transform = Gsk.Transform.new()
            transform = transform.translate(Graphene.Point().init(bx, by))
            transform = transform.rotate(math.degrees(angle))

            snapshot.save()
            snapshot.transform(transform)
            draw_card(snapshot, -card_w / 2.0, -card_h, card_w, card_h,
                      self._textures.get(path), selected, focused,
                      self.get_style_context())
            # Approximate hover cue on the front card, same reasoning as
            # cylindrical_ring.py's equivalent: precise per-card hover
            # would need the same hit-test math as _on_click on every
            # mouse-move, so this brightens the one card a click would
            # actually act on instead.
            if self._hovered and idx == self._front and not selected:
                hover_rect = Graphene.Rect().init(-card_w / 2.0, -card_h, card_w, card_h)
                hover_overlay = Gdk.RGBA()
                hover_overlay.parse("rgba(255,255,255,0.10)")
                snapshot.append_color(hover_overlay, hover_rect)
            snapshot.restore()

        # Drop decodes for cards that scrolled out of view before finishing.
        for stale in self._requested - visible_paths:
            self._loader.cancel(stale)
        self._requested.intersection_update(visible_paths)


try:
    _FanWidget.set_accessible_role(Gtk.AccessibleRole.GROUP)
except (AttributeError, TypeError):
    pass


class RadialFanLayout(WallLayout):
    display_name = "Radial Fan-Out"
    performance_tier = "slow"

    def build(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.set_vexpand(True)
        outer.set_hexpand(True)

        self.fan = _FanWidget()
        self.fan.on_select = self._on_select
        self.fan.on_focus = self.emit_focused_path
        outer.append(self.fan)

        hint = Gtk.Label(label="Scroll or press ← / → to browse the fan; click a card to select")
        hint.add_css_class("dim-label")
        self.hint_label = hint
        outer.append(hint)

        return outer

    def get_position(self):
        return self.fan._front

    def restore_position(self, index):
        self.fan._front = index % max(1, len(self.fan._paths))
        self.fan.queue_draw()
        if self.fan._paths:
            self.emit_focused_path(self.fan._paths[self.fan._front])

    def on_activate(self):
        self.fan.grab_focus()

    def _apply_wallpapers(self, paths: list[str]):
        self.fan.set_paths(paths)
        if paths:
            self.emit_focused_path(paths[self.fan._front])

    def _on_select(self, path):
        self.emit("wallpaper-selected", path)