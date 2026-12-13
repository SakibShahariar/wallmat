"""
Layout #7: Masonry Waterfall Grid (spec-ranked 4/8).

Gtk.GridView virtualizes wallpaper cells: GTK creates and binds cards for
items around the viewport instead of constructing one widget per path.
Thumbnail decoding starts on bind and is cancelled on unbind when no
texture has been produced, keeping large collections responsive.
"""
import itertools

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Gio, GObject, Gdk

from .base import WallLayout
from .masonry_geometry import column_count_for_width
from widgets.skewed_card import SkewedCard, natural_width
from widgets.thumbnail_loader import ThumbnailLoader
from widgets.gsk_utils import hide_scrollbars, register_css_once

CELL_SKEW_DEG = -6.0
CELL_STRIDE = natural_width(140, 180, CELL_SKEW_DEG) + 12
_item_id_counter = itertools.count()

_CSS = b"""
.masonry-grid > child,
.masonry-grid > child:hover,
.masonry-grid > child:selected,
.masonry-grid > child:focus,
.masonry-grid > child:active,
.masonry-grid > child.selected,
.masonry-grid listitem,
.masonry-grid listitem:hover,
.masonry-grid listitem:selected,
.masonry-grid listitem:focus,
.masonry-grid listitem:active,
.masonry-grid listitem.selected {
    background-color: transparent;
    background-image: none;
    background: none;
    box-shadow: none;
    outline: none;
    outline-offset: 0;
    border: none;
    border-radius: 0;
    padding: 0;
    margin: 0;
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


class MasonryItem(GObject.Object):
    __gtype_name__ = "MasonryItem"
    path = GObject.Property(type=str)

    def __init__(self, path: str):
        super().__init__()
        self.path = path
        self.item_id = f"{path}:{next(_item_id_counter)}"
        self.texture = None


class MasonryGridLayout(WallLayout):
    display_name = "Masonry Grid"
    performance_tier = "medium"

    def build(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        outer.set_vexpand(True)
        outer.set_hexpand(True)

        self.store = Gio.ListStore(item_type=MasonryItem)
        self.loader = ThumbnailLoader(thumb_size=360)
        self._live_widgets: dict[str, SkewedCard] = {}

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_setup)
        factory.connect("bind", self._on_bind)
        factory.connect("unbind", self._on_unbind)

        # GridView's native selection follows its keyboard cursor. Use
        # NoSelection and keep focus/committed selection as separate indices,
        # so browsing the grid never changes the wallpaper selected for use.
        self.selection = Gtk.NoSelection(model=self.store)
        self._focus = None
        self._selected = -1

        self.grid_view = Gtk.GridView(model=self.selection, factory=factory)
        self.grid_view.add_css_class("masonry-grid")
        self.grid_view.set_min_columns(1)
        self.grid_view.set_max_columns(6)
        # Gtk.GridView has no row/column spacing setters. Keep the gutters
        # on each recycled cell instead of calling Gtk.Grid-only methods.
        # The window treats activation as selecting a wallpaper; keep that
        # action consistent with the layout's single-click selection hint.
        self.grid_view.set_single_click_activate(True)
        self.grid_view.connect("activate", self._on_item_activated)
        key_controller = Gtk.EventControllerKey()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.grid_view.add_controller(key_controller)

        scroller = Gtk.ScrolledWindow()
        scroller.add_css_class("hide-scrollbar")
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_child(self.grid_view)
        scroller.connect("realize", self._register_css)
        # GridView's native arrow navigation only works once it owns focus.
        self.grid_view.connect("realize", lambda w: w.grab_focus())
        outer.append(scroller)

        hint = Gtk.Label(label="Click a wallpaper to select it")
        hint.add_css_class("dim-label")
        hint.set_margin_bottom(6)
        self.hint_label = hint
        outer.append(hint)
        return outer

    def _register_css(self, widget):
        display = widget.get_display()
        if display is not None:
            hide_scrollbars(widget)
            register_css_once(
                "masonry-grid", display, _CSS, Gtk.STYLE_PROVIDER_PRIORITY_USER
            )

    def get_position(self):
        position = self._focus
        return position if position is not None and position < self.store.get_n_items() else None

    def restore_position(self, index):
        self._set_focus(index)

    def on_activate(self):
        self.grid_view.grab_focus()

    def _apply_wallpapers(self, paths: list[str]):
        # A single model splice avoids rebuilding a widget for every path.
        items = [MasonryItem(path) for path in paths]
        self._focus = None
        self._selected = -1
        self.store.splice(0, self.store.get_n_items(), items)
        self._apply_live_state()


    def select_path(self, path: str) -> bool:
        """Restore the selected grid item when the saved path is still present."""
        try:
            position = self._paths.index(path)
        except ValueError:
            return False
        self._set_focus(position)
        self.grid_view.grab_focus()
        return True

    def _on_setup(self, factory, list_item):
        card = SkewedCard(
            skew_deg=CELL_SKEW_DEG, base_width=140, base_height=180
        )
        card.animations_enabled = False
        card.set_halign(Gtk.Align.CENTER)
        for side in ("start", "end", "top", "bottom"):
            getattr(card, f"set_margin_{side}")(6)
        list_item.set_child(card)

    def _on_bind(self, factory, list_item):
        item: MasonryItem = list_item.get_item()
        card: SkewedCard = list_item.get_child()
        if item is None or card is None:
            return

        self._live_widgets[item.item_id] = card
        card.texture = item.texture
        card.set_accessible_name(item.path)
        card.set_selected(self._selected >= 0 and
                          self.store.get_item(self._selected) is item)
        card.set_focused(self._focus is not None and self.store.get_item(self._focus) is item)

        if item.texture is None:
            def on_ready(item_id, texture, item=item, card=card):
                # GridView recycles list items; reject stale async deliveries.
                if self._live_widgets.get(item_id) is not card:
                    return
                item.texture = texture
                card.texture = texture

            self.loader.request(item.item_id, item.path, on_ready)

    def _on_unbind(self, factory, list_item):
        item = list_item.get_item()
        card = list_item.get_child()
        if item is not None:
            self.loader.cancel(item.item_id)
            if self._live_widgets.get(item.item_id) is card:
                del self._live_widgets[item.item_id]
        if card is not None:
            card.texture = None
            card.set_accessible_name("Wallpaper thumbnail")
            card.set_selected(False)
            card.set_focused(False)

    def _column_count(self):
        width = self.grid_view.get_width()
        if width <= 0:
            return 1
        return column_count_for_width(width, CELL_STRIDE)

    def _apply_live_state(self):
        count = self.store.get_n_items()
        focus_item = (self.store.get_item(self._focus)
                      if count and self._focus is not None else None)
        selected_item = (
            self.store.get_item(self._selected)
            if 0 <= self._selected < count else None
        )
        for item_id, card in self._live_widgets.items():
            card.set_focused(focus_item is not None and focus_item.item_id == item_id)
            card.set_selected(selected_item is not None and selected_item.item_id == item_id)

    def _set_focus(self, position):
        count = self.store.get_n_items()
        if not count:
            self._focus = None
            return
        self._focus = max(0, min(count - 1, position))
        self._apply_live_state()
        item = self.store.get_item(self._focus)
        self.emit_focused_path(item.path)
        try:
            self.grid_view.scroll_to(self._focus, Gtk.ListScrollFlags.FOCUS, None)
        except (AttributeError, TypeError):
            pass

    def _commit_focus(self):
        if self._focus is None and self.store.get_n_items():
            self._set_focus(0)
        item = self.store.get_item(self._focus) if self._focus is not None else None
        if item is None:
            return
        self._selected = self._focus
        self._apply_live_state()
        self.emit_focused_path(item.path)
        self.emit("wallpaper-selected", item.path)

    def _on_key_pressed(self, controller, keyval, keycode, state):
        count = self.store.get_n_items()
        if keyval in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Up, Gdk.KEY_Down):
            if count:
                if self._focus is None:
                    self._set_focus(0)
                    return True
                columns = self._column_count()
                delta = {
                    Gdk.KEY_Left: -1,
                    Gdk.KEY_Right: 1,
                    Gdk.KEY_Up: -columns,
                    Gdk.KEY_Down: columns,
                }[keyval]
                self._set_focus(self._focus + delta)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._commit_focus()
            return True
        if keyval == Gdk.KEY_Home:
            self._set_focus(0)
            return True
        if keyval == Gdk.KEY_End:
            self._set_focus(count - 1)
            return True
        return False

    def _on_item_activated(self, grid_view, position):
        self._set_focus(position)
        self._commit_focus()
