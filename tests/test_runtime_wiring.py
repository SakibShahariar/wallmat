"""Regression guards for wiring mistakes that unit-testing helpers in
isolation cannot catch.

The GTK layouts/widgets cannot be imported in the dependency-light CI job,
so these checks read the source as AST. They verify that names called at
runtime are actually bound at module scope — several accessibility edits
previously shipped with missing imports while all isolated tests stayed
green and the app raised NameError on the first card bind.
"""

import ast
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))


def module_level_names(path: Path) -> set[str]:
    """Return names bound at module scope by imports/defs/assignments."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


class RuntimeWiringTests(unittest.TestCase):
    def test_skewed_card_binds_accessible_name_helper(self):
        names = module_level_names(SRC / "widgets" / "skewed_card.py")
        self.assertIn("wallpaper_accessible_name", names)

    def test_parallax_gallery_binds_os_for_focus_labels(self):
        names = module_level_names(SRC / "layouts" / "parallax_gallery.py")
        self.assertIn("os", names)





    def test_layout_documentation_covers_all_eleven_registered_layouts(self):
        keyboard = (Path(__file__).resolve().parents[1]
                    / "docs" / "KEYBOARD_TESTING.md").read_text(encoding="utf-8")
        accessibility = (Path(__file__).resolve().parents[1]
                         / "docs" / "ACCESSIBILITY_TESTING.md").read_text(encoding="utf-8")
        screenshots = (Path(__file__).resolve().parents[1]
                       / "docs" / "SCREENSHOTS.md").read_text(encoding="utf-8")
        features = (Path(__file__).resolve().parents[1]
                    / "docs" / "FEATURES.md").read_text(encoding="utf-8")
        readme = (Path(__file__).resolve().parents[1]
                  / "README.md").read_text(encoding="utf-8")
        for layout_id in (
            "split_screen", "stacked_deck", "infinite_ribbon", "masonry_grid",
            "glassmorphism", "parallax_gallery", "radial_fan", "cylindrical_ring",
            "hero_gallery", "editorial_grid", "cinematic_carousel",
        ):
            self.assertIn(layout_id, keyboard)
        self.assertIn("eleven layouts", accessibility)
        for name in (
            "Split-Screen Preview", "Stacked Deck", "Infinite Ribbon",
            "Masonry Grid", "Glassmorphism", "Parallax Gallery", "Radial Fan",
            "Cylindrical Ring", "Hero Gallery", "Editorial Grid",
            "Cinematic Carousel",
        ):
            self.assertIn(name, features)
            self.assertIn(name, readme)
            self.assertIn(name, screenshots)
        self.assertIn("original eight", screenshots)
        self.assertIn("no dedicated screenshot yet", screenshots)




    def test_radial_fan_screenshot_is_not_mistaken_for_verified(self):
        screenshots = (Path(__file__).resolve().parents[1]
                       / "docs" / "SCREENSHOTS.md").read_text(encoding="utf-8")
        row = next(line for line in screenshots.splitlines() if "| Radial Fan |" in line)
        self.assertIn("still appears mostly blank/clipped", row)
        self.assertIn("live GTK session", row)

    def test_accessibility_plan_checks_uncommitted_focus_in_custom_carousels(self):
        plan = (Path(__file__).resolve().parents[1]
                / "docs" / "ACCESSIBILITY_TESTING.md").read_text(encoding="utf-8")
        self.assertIn("no selected wallpaper", plan.lower())
        self.assertIn("Left/Right changes focus only", plan)
        self.assertIn("Enter/click commits", plan)

    def test_radial_and_cylindrical_start_without_committed_selection(self):
        for name in ("radial_fan", "cylindrical_ring"):
            source = (SRC / "layouts" / f"{name}.py").read_text(encoding="utf-8")
            self.assertIn("self._selection = -1", source, name)
            self.assertIn("No wallpaper selected.", source, name)
            self.assertIn("0 <= self._selection < len(self._paths)", source, name)

    def test_modern_compositions_expose_focused_and_selected_accessibility_state(self):
        source = (SRC / "layouts" / "modern_compositions.py").read_text(encoding="utf-8")
        self.assertIn("Selected wallpaper:", source)
        self.assertIn("No wallpaper selected.", source)
        self.assertIn("def set_selected(self, index)", source)
        enter = source.split("if keyval in (Gdk.KEY_Return", 1)[1].split("return False", 1)[0]
        self.assertIn("self.set_selected(self.focus)", enter)
        select_path = source.split("def select_path", 1)[1].split("def on_activate", 1)[0]
        self.assertIn("self.canvas.set_selected(index)", select_path)

    def test_masonry_grid_uses_responsive_column_count_for_vertical_navigation(self):
        source = (SRC / "layouts" / "masonry_grid.py").read_text(encoding="utf-8")
        self.assertIn("from .masonry_geometry import column_count_for_width", source)
        self.assertIn("return column_count_for_width(width, CELL_STRIDE)", source)

    def test_masonry_grid_separates_keyboard_focus_from_committed_selection(self):
        source = (SRC / "layouts" / "masonry_grid.py").read_text(encoding="utf-8")
        self.assertIn("Gtk.NoSelection(model=self.store)", source)
        self.assertIn("self._focus = None", source)
        self.assertIn("self._selected = -1", source)
        self.assertIn("card.set_focused(", source)
        self.assertIn("card.set_selected(", source)
        self.assertIn("def _on_key_pressed", source)
        self.assertIn("def _commit_focus", source)
        self.assertIn("self.emit(\"wallpaper-selected\", item.path)", source)

    def test_stacked_deck_reloads_cards_when_restoring_focus(self):
        source = (SRC / "layouts" / "stacked_deck.py").read_text(encoding="utf-8")
        restore = source.split("def restore_position", 1)[1].split(
            "def on_activate", 1
        )[0]
        self.assertIn("self._load_all_cards()", restore)
        self.assertIn("self._print_focus()", restore)


    def test_stacked_deck_clears_stale_cards_and_invalidates_old_deals(self):
        source = (SRC / "layouts" / "stacked_deck.py").read_text(encoding="utf-8")
        load = source.split("def _load_all_cards", 1)[1].split(
            "def _request_texture", 1
        )[0]
        self.assertIn("if not self._paths", load)
        self.assertIn("self._loader.cancel(id(slot))", load)
        self.assertIn("slot.pending_path = None", load)
        self.assertIn("slot.texture = None", load)
        self.assertIn("self._animation_generation += 1", load)
        self.assertIn("generation != self._animation_generation", source)
        finish = source.split("def _finish_deal_next", 1)[1].split(
            "def _deal_previous", 1
        )[0]
        self.assertLess(finish.index("if not self._paths"), finish.index("% n"))

    def test_stacked_deck_binds_accessible_name_helper(self):
        names = module_level_names(SRC / "layouts" / "stacked_deck.py")
        self.assertIn("wallpaper_accessible_name", names)

    def test_custom_layout_focus_rings_are_gated_on_real_focus(self):
        for name in ("stacked_deck", "radial_fan", "cylindrical_ring"):
            source = (SRC / "layouts" / f"{name}.py").read_text(encoding="utf-8")
            self.assertIn("widget_has_keyboard_focus", source, name)
        gsk = (SRC / "widgets" / "gsk_utils.py").read_text(encoding="utf-8")
        self.assertIn("def widget_has_keyboard_focus", gsk)

    def test_layout_css_uses_display_wide_dedup(self):
        for name in ("wallpaper_carousel", "masonry_grid", "glassmorphism",
                     "parallax_gallery"):
            path = (
                SRC / "widgets" / f"{name}.py" if name == "wallpaper_carousel"
                else SRC / "layouts" / f"{name}.py"
            )
            source = path.read_text(encoding="utf-8")
            self.assertIn("register_css_once", source, name)
            self.assertNotIn("Gtk.StyleContext.add_provider_for_display", source, name)

    def test_horizontal_layouts_can_scroll_with_a_mouse_wheel(self):
        for name in ("wallpaper_carousel", "glassmorphism", "parallax_gallery"):
            path = (
                SRC / "widgets" / f"{name}.py" if name == "wallpaper_carousel"
                else SRC / "layouts" / f"{name}.py"
            )
            source = path.read_text(encoding="utf-8")
            self.assertIn("enable_vertical_wheel_scroll", source, name)
        gsk = (SRC / "widgets" / "gsk_utils.py").read_text(encoding="utf-8")
        self.assertIn("def enable_vertical_wheel_scroll", gsk)

    def test_thumbnail_queue_handles_a_large_visible_page(self):
        source = (SRC / "widgets" / "thumbnail_loader.py").read_text(encoding="utf-8")
        self.assertIn("MAX_QUEUED_JOBS = 512", source)
        self.assertIn("POOL_SIZE = 6", source)

    def test_split_preview_follows_focus(self):
        source = (SRC / "layouts" / "split_screen.py").read_text(encoding="utf-8")
        self.assertIn("self.preview.set_wallpaper_path(item.path)", source)
        self.assertIn('"value-changed", self._on_scroll', source)
        self.assertIn("def _on_scroll", source)

    def test_seamless_mode_wiring(self):
        schema = (Path(__file__).resolve().parents[1] / "data"
                  / "dev.sakib.Wallmat.gschema.xml").read_text(encoding="utf-8")
        self.assertIn('name="seamless-mode"', schema)
        self.assertIn('name="seamless-backdrop"', schema)
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _apply_seamless", source)
        self.assertIn("Gdk.KEY_s, Gdk.KEY_S", source)
        self.assertIn("_SEAMLESS_CSS", source)
        self.assertIn("self.add_css_class(f\"wallmat-backdrop-{backdrop}\")", source)
        self.assertIn("surface.set_opaque_region(None)", source)
        settings_src = (SRC / "settings.py").read_text(encoding="utf-8")
        self.assertIn("seamless-mode", settings_src)
        self.assertIn("seamless-backdrop", settings_src)

    def test_gallery_help_text_preference_wiring(self):
        schema = (Path(__file__).resolve().parents[1] / "data"
                  / "dev.sakib.Wallmat.gschema.xml").read_text(encoding="utf-8")
        self.assertIn('name="show-help-text"', schema)
        window = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn('SHOW_HELP_TEXT_KEY = "show-help-text"', window)
        self.assertIn("self._preference.connect_changed(SHOW_HELP_TEXT_KEY, self._apply_hint_visibility)", window)
        self.assertIn("hint.set_visible(show_help and not seamless)", window)
        settings = (SRC / "settings.py").read_text(encoding="utf-8")
        self.assertIn('help_text.set_title("Show help text")', settings)
        self.assertIn("def _on_show_help_text", settings)

    def test_layout_selector_removed_with_keyboard_shortcuts(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertNotIn("layout_selector", source)
        self.assertIn("Gdk.KEY_1, Gdk.KEY_2, Gdk.KEY_3, Gdk.KEY_4,", source)
        self.assertIn("Adw.ShortcutsDialog.new()", source)
        self.assertIn("Adw.ShortcutsSection.new", source)
        self.assertIn("Adw.ShortcutsItem.new", source)
        self.assertNotIn("shortcuts_button", source)

    def test_placement_wiring(self):
        schema = (Path(__file__).resolve().parents[1] / "data"
                  / "dev.sakib.Wallmat.gschema.xml").read_text(encoding="utf-8")
        self.assertIn('name="wallpaper-placement"', schema)
        self.assertIn('name="placement-background"', schema)
        window_src = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("apply_gnome_placement", window_src)
        settings_src = (SRC / "settings.py").read_text(encoding="utf-8")
        self.assertIn("def _on_placement", settings_src)
        self.assertTrue((SRC / "placement.py").exists())

    def test_layout_position_restore_wiring(self):
        schema = (Path(__file__).resolve().parents[1] / "data"
                  / "dev.sakib.Wallmat.gschema.xml").read_text(encoding="utf-8")
        self.assertIn('name="layout-positions"', schema)
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _save_layout_position", source)
        self.assertIn("def _restore_layout_position", source)
        base = (SRC / "layouts" / "base.py").read_text(encoding="utf-8")
        self.assertIn("def get_position", base)
        self.assertIn("def restore_position", base)
        for name in ("split_screen", "infinite_ribbon", "glassmorphism",
                     "parallax_gallery", "masonry_grid", "radial_fan",
                     "cylindrical_ring", "stacked_deck"):
            layout = (SRC / "layouts" / f"{name}.py").read_text(encoding="utf-8")
            self.assertIn("def get_position", layout, name)
            self.assertIn("def restore_position", layout, name)

    def test_file_details_are_opt_in(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn('add_toggle(\n            "show-file-details", "Show file details", self._details_toggle)', source)
        self.assertIn("def _on_details_toggled", source)
        self.assertIn("self._metadata_row.set_visible(False)", source)
        # Selection no longer forces the row visible.
        load_fn = source.split("def _load_selected_metadata")[1].split("def _on_copy_metadata")[0]
        self.assertNotIn("self._metadata_row.set_visible(True)", load_fn)

    def test_no_argument_launch_resolves_folder(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("os.path.abspath(wallpaper_dir)"), 0)
        self.assertIn("self._wallpaper_dir = os.path.abspath(initial_directory)", source)
        self.assertIn("self._scan_and_load(self._wallpaper_dir)", source)

    def test_windowless_instance_guard(self):
        source = (SRC / "main.py").read_text(encoding="utf-8")
        self.assertIn("def ensure_window", source)
        self.assertIn("if not app.get_windows()", source)
        self.assertIn("GLib.timeout_add_seconds(5, ensure_window)", source)

    def test_menu_uses_native_gio_menu(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("menu = Gio.Menu()", source)
        self.assertIn("self.more_menu_button.set_menu_model(menu)", source)
        self.assertIn("Gio.SimpleAction.new_stateful", source)
        self.assertIn('add_toggle(\n            "auto-rotate"', source)
        self.assertNotIn("more_popover = Gtk.Popover()", source)
        self.assertNotIn("append_section(", source)
        self.assertNotIn("wallmat-menu-popover", source)

    def test_gallery_layout_submenu_uses_bound_menu_variable(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        menu = source.rsplit("menu = Gio.Menu()", 1)[1].split(
            "self.more_menu_button.set_menu_model(menu)"
        )[0]
        self.assertIn("gallery_section = Gio.Menu()", menu)
        self.assertIn("gallery_section.append(", menu)
        self.assertIn(
            'menu.append_submenu("Gallery layout", gallery_section)', menu
        )
        # Renaming the submenu must update every use: an unbound
        # gallery_menu here raised NameError and prevented launch.
        self.assertNotIn("gallery_menu", source)

    def test_menu_has_no_split_button_duplicates(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        menu = source.rsplit("menu = Gio.Menu()", 1)[1].split(
            "self.more_menu_button.set_menu_model(menu)"
        )[0]
        self.assertIn("Settings…", menu)
        self.assertNotIn("secondary_heading", menu)
        self.assertNotIn("matugen_heading", menu)
        self.assertNotIn("more_actions.append(self.apply_matugen_button)", menu)
        self.assertNotIn("more_actions.append(self.favorite_button)", menu)
        self.assertNotIn("more_actions.append(self.surprise_button)", menu)
        self.assertNotIn("more_actions.append(self.preview_matugen_button)", menu)

    def test_matugen_preview_uses_adwaita(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        preview = source.split("def _show_matugen_preview")[1].split("def _on_apply_matugen")[0]
        self.assertIn("Adw.Dialog()", preview)
        self.assertIn("Adw.ToolbarView()", preview)
        self.assertIn("Adw.HeaderBar()", preview)
        self.assertIn("dialog.set_content_width(720)", preview)
        self.assertIn("Adw.PreferencesGroup()", preview)
        self.assertIn("Adw.ActionRow()", preview)
        self.assertIn("Gtk.ScrolledWindow()", preview)
        self.assertIn("Gtk.DrawingArea()", preview)
        self.assertIn("set_draw_func(", preview)
        self.assertIn("toolbar.add_bottom_bar(actions)", preview)
        self.assertIn("def _on_matugen_preview_apply", source)
        self.assertIn("def _on_matugen_preview_closed", source)
        self.assertNotIn("Gtk.Dialog(", preview)
        self.assertNotIn("set_markup", preview)

    def test_split_apply_button(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn('apply_split.add_css_class("linked")', source)
        self.assertIn("apply_menu = Gio.Menu()", source)
        self.assertIn('apply_menu.append("Apply wallpaper + Matugen", "win.apply-matugen")', source)
        self.assertIn('self._apply_dropdown.set_menu_model(apply_menu)', source)
        self.assertIn('Gio.SimpleAction.new(name, None)', source)
        self.assertIn("action.set_enabled(True)", source)
        self.assertIn("action.set_enabled(False)", source)

    def test_preview_uses_libadwaita_dialog(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        preview = source.split("def _on_open_preview")[1].split("def _detect_targets")[0]
        self.assertIn("Adw.Dialog()", preview)
        self.assertIn("Adw.ToolbarView()", preview)
        self.assertIn("Adw.HeaderBar()", preview)
        self.assertIn("set_show_end_title_buttons(True)", preview)
        self.assertNotIn("Gtk.StyleContext.add_provider_for_display", preview)
        self.assertNotIn("window.fullscreen()", preview)
        self.assertNotIn("wallmat-preview-surface", source)
        self.assertNotIn("_on_preview_scheme_toggled", source)
        self.assertIn("def _on_preview_apply", source)

    def test_embedded_settings_dialog(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _on_open_settings", source)
        self.assertIn("Adw.PreferencesDialog()", source)
        self.assertIn("from settings import WallmatSettingsApp", source)
        self.assertIn("settings.build_pages()", source)
        self.assertIn("self._settings_dialog = dialog", source)
        settings = (SRC / "settings.py").read_text(encoding="utf-8")
        self.assertIn("def build_pages(self)", settings)
        self.assertIn("preference=None, window=None", settings)
        self.assertIn("self._owns_window", settings)

    def test_apply_matugen_delegates_to_full_pipeline(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn('os.path.expanduser("~/Scripts/matugen.fish")', source)
        self.assertIn('command = ["fish", script, path]', source)
        self.assertIn("Theme applied (matugen.fish).", source)
        self.assertNotIn('command = ["matugen", "image", path, *self._matugen_args]', source)

    def test_all_custom_dialogs_use_libadwaita(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertNotIn("Gtk.Dialog(", source)
        self.assertIn("def _new_dialog(self, title", source)
        self.assertIn("Adw.Dialog()", source)
        self.assertIn("Adw.ToolbarView()", source)
        self.assertIn("dialog.present(self)", source)
        self.assertIn("dialog.close()", source)
        # The only remaining native choosers are the correct GTK4 file dialogs.
        self.assertIn("Gtk.FileDialog()", source)
        schedule = source.split("def _on_manage_schedule")[1].split("def _load_schedule")[0]
        self.assertIn("Adw.PreferencesGroup()", schedule)
        self.assertIn("Adw.EntryRow()", schedule)
        self.assertIn("Adw.ComboRow()", schedule)
        self.assertIn("Adw.SwitchRow()", schedule)
        self.assertNotIn("add_css_class(\"card\")", schedule)
        # Visible controls use Adwaita row widgets, not raw GTK ones.
        self.assertNotIn("Gtk.CheckButton(", source.replace(
            'self.auto_rotate_toggle = Gtk.CheckButton(label="Auto-rotate")', ''
        ).replace('self._details_toggle = Gtk.CheckButton(label="Show file details")', ''))
        self.assertNotIn("Gtk.DropDown.new_from_strings", source.replace(
            'self.rotation_interval = Gtk.DropDown.new_from_strings(', ''
        ))
        self.assertIn("Adw.EntryRow()", source)
        self.assertIn("Adw.SwitchRow()", source)
        self.assertIn("Adw.ComboRow()", source)

    def test_preview_in_header_single_bottom_action(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn('self.preview_button = Gtk.Button(icon_name="view-reveal-symbolic")', source)
        self.assertIn("self._header_bar.pack_end(self.preview_button)", source)
        self.assertIn("action_row.set_halign(Gtk.Align.CENTER)", source)
        self.assertIn("action_row.insert(apply_split, -1)", source)
        self.assertIn('apply_split.add_css_class("linked")', source)
        self.assertIn("self._apply_dropdown.set_menu_model(apply_menu)", source)
        self.assertNotIn(
            "for action_button in (self.preview_button, self.set_wallpaper_button)", source
        )

    def test_hig_iconography_and_header_subtitle_wiring(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _icon_button", source)
        for icon in ("preferences-desktop-wallpaper-symbolic", "view-reveal-symbolic",
                     "color-select-symbolic", "starred-symbolic",
                     "media-playlist-shuffle-symbolic", "edit-copy-symbolic"):
            self.assertIn(icon, source)
        self.assertIn("def _set_window_title(self, title: str, subtitle: str = \"\")", source)
        self.assertIn("self._favorite_button_icon.set_from_icon_name(icon)", source)
        self.assertIn("self._favorites_chip_icon.set_from_icon_name(icon)", source)

    def test_polished_action_layout_wiring(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("Gtk.ToggleButton(icon_name=\"system-search-symbolic\")", source)
        self.assertIn("def _set_search_visible", source)
        self.assertIn("self._set_search_visible(True)", source)
        self.assertIn("self._set_search_visible(False)", source)
        # Folder selection and backup live in Settings, not the hamburger menu.
        self.assertNotIn('Gtk.Button(label="Choose wallpaper folder…")', source)
        self.assertNotIn("more_actions.append(self.export_backup_button)", source)
        self.assertNotIn("more_actions.append(self.import_backup_button)", source)
        self.assertNotIn("more_actions.append(self.rotation_interval)", source)
        self.assertIn("self.set_wallpaper_button.add_css_class(\"suggested-action\")", source)
        self.assertNotIn("self.apply_matugen_button.add_css_class", source)
        self.assertNotIn("layout_row.append(self.folder_menu_button)", source)

    def test_filters_popover_wiring(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("filters_popover = Gtk.Popover()", source)
        self.assertIn("filters_scroll = Gtk.ScrolledWindow()", source)
        self.assertIn("filters_scroll.set_max_content_height(520)", source)
        self.assertIn("self.filters_button = Gtk.MenuButton()", source)
        self.assertIn("def _update_filters_badge", source)
        self.assertIn('self._filters_label.set_label(f"{count}" if count', source)
        self.assertIn("self._header_bar.pack_start(self.filters_button)", source)
        self.assertIn('self.filters_button.add_css_class("flat")', source)
        self.assertIn("self.favorites_filter = Gtk.Switch()", source)
        self.assertIn("self.sort_selector = Gtk.DropDown()", source)
        self.assertIn("self.tag_filter = Gtk.DropDown()", source)
        self.assertIn("self.color_filter = Gtk.DropDown()", source)
        self.assertIn("self.collection_selector = Gtk.DropDown()", source)
        self.assertIn("self._recent_selector = Gtk.DropDown()", source)
        filter_ui = source.split("# A compact, purpose-built GTK4 filter panel", 1)[1].split("# Empty-state message", 1)[0]
        self.assertNotIn("Adw.PreferencesGroup()", filter_ui)
        self.assertNotIn("Adw.ComboRow()", filter_ui)
        self.assertNotIn("Adw.SwitchRow()", filter_ui)
        self.assertIn("add_filter_heading(\"Sort\")", source)
        self.assertIn("add_filter_heading(\"Filters\")", source)
        self.assertIn("add_filter_heading(\"Recently used\")", source)
        self.assertIn("action_row.insert(apply_split, -1)", source)
        self.assertNotIn("self.filters_button.set_halign(Gtk.Align.CENTER)", source)
        self.assertIn('"non-starred-symbolic"', source)
        self.assertNotIn("content.append(self.filters_button)", source)

    def test_adwaita_chrome_with_transparent_backdrop(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        for name in ("Adw.WindowTitle", "Adw.HeaderBar", "Adw.ToolbarView",
                     "_set_window_title", "set_show_end_title_buttons"):
            self.assertIn(name, source)
        self.assertIn("self._toolbar_view.set_content(content)", source)
        self.assertIn("window_overlay.add_overlay(self._toolbar_view)", source)
        self.assertIn("self.set_content(window_overlay)", source)
        self.assertIn('self._header_bar.set_visible(not self._plain and not enabled)', source)
        self.assertIn("headerbar.background", source)
        self.assertIn("Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION", source)
        self.assertIn("border-radius: 12px", source)

    def test_optional_catalog_wiring(self):
        window_src = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _on_browse_catalog", window_src)
        self.assertIn("catalog_search(text, on_results)", window_src)
        self.assertIn("catalog_download(item, target_dir, on_downloaded)", window_src)
        self.assertIn("Browse online catalog", window_src)
        self.assertIn("attribution_text(item)", window_src)
        self.assertIn('results_list.connect("row-selected", on_selected_changed)', window_src)
        catalog = window_src.split("def _on_browse_catalog")[1].split("def _on_export_backup")[0]
        self.assertIn("Adw.PreferencesGroup()", catalog)
        self.assertIn('query = Adw.EntryRow()', catalog)
        self.assertIn("query.add_suffix(search_button)", catalog)
        self.assertIn("row = Adw.ActionRow()", catalog)
        self.assertIn("results_list.bind_model(store, create_result_row)", catalog)
        self.assertIn('results_list.add_css_class("boxed-list")', catalog)
        self.assertNotIn("Gtk.ListView(", catalog)
        self.assertIn("actions.append(download_button)", catalog)
        self.assertIn("actions.append(self._dialog_button", catalog)
        self.assertNotIn("search_box = Gtk.Box(", catalog)
        self.assertNotIn("label = Gtk.Label(xalign=0.0)", catalog)
        self.assertIn("fetch_preview as catalog_preview", window_src)
        self.assertIn("row.add_prefix(frame)", catalog)
        self.assertIn("Gtk.Picture()", catalog)
        self.assertIn("picture.set_content_fit(Gtk.ContentFit.COVER)", catalog)
        self.assertIn("picture.set_file(", catalog)
        self.assertIn("CATALOG_THUMB_WIDTH = 360", window_src)
        self.assertIn("CATALOG_THUMB_HEIGHT = 220", window_src)
        client_src = (SRC / "catalog_client.py").read_text(encoding="utf-8")
        self.assertIn("def fetch_preview(", client_src)
        self.assertIn("validate_download_url(url)", client_src)
        self.assertIn("PREVIEW_MIN_REQUEST_INTERVAL", client_src)
        self.assertIn("PREVIEW_CACHE_MAX_FILES", client_src)
        self.assertIn("redirect led to an unsafe preview host", client_src)
        self.assertIn('"iiurlwidth": 800', (SRC / "catalog_commons.py").read_text(encoding="utf-8"))
        self.assertIn("MIN_REQUEST_INTERVAL", client_src)
        self.assertIn("os.replace(temporary, final)", client_src)
        self.assertIn("_decode_image(temporary)", client_src)
        self.assertIn("validate_download_url(response.geturl())", client_src)

    def test_gnome_40_lock_capability_wiring(self):
        targets = (SRC / "targets.py").read_text(encoding="utf-8")
        self.assertIn("GNOME_NO_SEPARATE_LOCK_MAJOR = 40", targets)
        self.assertIn("def gnome_has_separate_lock_screen", targets)
        self.assertIn("def gnome_shell_version", targets)
        window_src = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("gnome_shell_version=gnome_shell_version()", window_src)
        self.assertIn('self._preference.set_string(WALLPAPER_TARGET_KEY, "desktop")', window_src)
        settings_src = (SRC / "settings.py").read_text(encoding="utf-8")
        self.assertIn("from targets import gnome_shell_version, supported_targets", settings_src)
        self.assertIn("not available", settings_src)
        self.assertIn("reuses the desktop wallpaper for the lock screen", settings_src)

    def test_target_routing_wiring(self):
        window_src = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _detect_targets", window_src)
        self.assertIn("def _resolve_target", window_src)
        self.assertIn("set_on=portal_set_on(target)", window_src)
        self.assertIn("def _apply_wallpaper_gsettings(self, path, target=", window_src)
        portal_src = (SRC / "portal_wallpaper.py").read_text(encoding="utf-8")
        self.assertIn("def request_wallpaper(path, callback, set_on=", portal_src)
        self.assertIn('GLib.Variant("s", set_on)', portal_src)
        settings_src = (SRC / "settings.py").read_text(encoding="utf-8")
        self.assertIn("supported_targets(*self._target_capabilities())", settings_src)
        daemon_src = (SRC / "schedule_daemon.py").read_text(encoding="utf-8")
        self.assertIn("apply_wallpaper(chosen, resolve_target(preference))", daemon_src)

    def test_backup_export_section_picker_wiring(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("Export backup sections", source)
        self.assertIn("sections=selected", source)
        self.assertIn("Select at least one section to export.", source)
        self.assertIn("if imported[\"favorites\"] is not None", source)
        self.assertIn("if imported[\"preferences\"] is not None", source)
        storage = (SRC / "backup_storage.py").read_text(encoding="utf-8")
        self.assertIn("BACKUP_SECTIONS", storage)

    def test_close_saves_current_layout_position(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="window.py")
        close_fn = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "_on_window_close_request"
        )
        calls = {
            getattr(node.func, "attr", None)
            for node in ast.walk(close_fn)
            if isinstance(node, ast.Call)
        }
        self.assertIn("_save_layout_position", calls)

    def test_daemon_scans_library_for_period_candidates(self):
        source = (SRC / "schedule_daemon.py").read_text(encoding="utf-8")
        tree = ast.parse(source, filename="schedule_daemon.py")
        calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and getattr(node.func, "id", None) == "period_candidates"
        ]
        self.assertEqual(len(calls), 1)
        # The folder-path argument must come from a real scan; an empty list
        # means every library-source schedule is silently skipped by the
        # background service while the app is closed.
        self.assertGreaterEqual(len(calls[0].args), 3)
        self.assertNotIsInstance(calls[0].args[2], ast.List)
        self.assertIn("folder_paths = scan_wallpapers", source)

    def test_placement_applies_on_portal_path(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _apply_placement_mode", source)
        # Both the GSettings fallback and the Wayland portal success path must
        # apply the chosen placement mode; previously only the fallback did.
        self.assertEqual(source.count("self._apply_placement_mode()"), 2)

    def test_base_select_path_restores_saved_focus(self):
        base = (SRC / "layouts" / "base.py").read_text(encoding="utf-8")
        self.assertIn("self._paths.index(path)", base)
        self.assertIn("self.restore_position(index)", base)

    def test_schedule_dialog_describes_independent_timers(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("independently of auto-rotation", source)
        self.assertNotIn("apply only while auto-rotation", source)

    def test_schedule_wiring(self):
        schema = (Path(__file__).resolve().parents[1] / "data"
                  / "dev.sakib.Wallmat.gschema.xml").read_text(encoding="utf-8")
        self.assertIn('name="rotation-schedule"', schema)
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def _on_manage_schedule", source)
        self.assertIn("def _schedule_candidates", source)
        self.assertIn("active_period(periods, now.hour", source)
        self.assertIn("self.manage_schedule_button", source)
        self.assertIn("def _on_schedule_tick", source)
        self.assertTrue((SRC / "schedule.py").exists())
        self.assertTrue((SRC / "schedule_daemon.py").exists())
        installer = (Path(__file__).resolve().parents[1] / "install.sh").read_text()
        self.assertIn("dev.sakib.Wallmat.Schedule.desktop", installer)

    def test_preview_uses_cached_thumbnail(self):
        source = (SRC / "widgets" / "desktop_preview.py").read_text(encoding="utf-8")
        self.assertIn("cache/wallpaper-chooser/thumbs", source)
        self.assertIn(".webp", source)
        self.assertIn("os.path.isfile(candidate)", source)
        self.assertIn("thumb = candidate", source)
        self.assertIn("full_resolution = GdkPixbuf.Pixbuf.new_from_file(path)", source)

    def test_thumbnail_fallback_never_uses_a_smaller_cached_image(self):
        source = (SRC / "widgets" / "thumbnail_loader.py").read_text(encoding="utf-8")
        self.assertIn("if candidate >= self._thumb_size", source)
        self.assertIn("for size in sorted(candidate", source)
        self.assertIn("return primary", source)

    def test_split_preview_upgrades_thumbnail_to_full_resolution(self):
        source = (SRC / "widgets" / "desktop_preview.py").read_text(encoding="utf-8")
        worker = source.split("def decode_worker():", 1)[1].split(
            "threading.Thread", 1
        )[0]
        self.assertIn("GLib.idle_add(self._deliver, my_generation, preview)", worker)
        self.assertIn("GdkPixbuf.Pixbuf.new_from_file(path)", worker)
        self.assertIn("GLib.idle_add(self._deliver, my_generation, full_resolution)", worker)
        self.assertIn("if my_generation != self._generation", worker)

    def test_palettes_precomputed_at_scan(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("self._start_palette_scan(silent=True)", source)
        self.assertIn("def _start_palette_scan(self, silent=False)", source)
        self.assertIn("self._palette_scan_silent = silent", source)
        self.assertIn("if not self._palette_scan_silent:", source)

    def test_color_filter_stable_loading(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("self._palette_scanning = True", source)
        self.assertIn("def _palette_scan_done", source)
        self.assertIn("GLib.idle_add(self._palette_scan_done, generation)", source)
        self.assertIn(
            "self._color_filter\n                if not getattr(self, \"_palette_scanning\", False) else None",
            source,
        )
        self.assertIn("cache_path=cache_path", source)
        palette = (SRC / "color_palette.py").read_text(encoding="utf-8")
        self.assertIn("def extract_families(path: str, size: int = 32, cache_path", palette)

    def test_color_filter_wiring(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("ensure_pixbuf_loaded()", source)
        self.assertIn("self.color_filter = Gtk.DropDown()", source)
        self.assertIn("def _start_palette_scan", source)
        self.assertIn("def _palettes_ready", source)
        self.assertTrue((SRC / "color_palette.py").exists())

    def test_desktop_launcher_templates_and_installer(self):
        root = Path(__file__).resolve().parents[1]
        desktop = (root / "data" / "dev.sakib.Wallmat.desktop").read_text(encoding="utf-8")
        self.assertIn("[Desktop Entry]", desktop)
        self.assertIn("Exec=@WALLMAT_EXEC@", desktop)
        # TryExec must be a bare executable; a full command with arguments
        # makes GDesktopAppInfo reject the entry and hides it from search.
        self.assertIn("TryExec=python3", desktop)
        self.assertNotIn("TryExec=@WALLMAT_EXEC@", desktop)
        self.assertIn("Icon=dev.sakib.Wallmat", desktop)
        self.assertIn("StartupWMClass=wallmat", desktop)
        # Settings is embedded in the main app now: no separate launcher.
        self.assertFalse(
            (root / "data" / "dev.sakib.Wallmat.Settings.desktop").exists()
        )
        self.assertNotIn("Actions=settings", desktop)
        self.assertNotIn("@SETTINGS_EXEC@", desktop)
        self.assertTrue((root / "data" / "dev.sakib.Wallmat.svg").exists())
        installer = (root / "install.sh").read_text(encoding="utf-8")
        self.assertIn("--uninstall", installer)
        self.assertIn("glib-compile-schemas", installer)
        self.assertIn("icons/hicolor/index.theme", installer)
        self.assertIn("gtk-update-icon-cache", installer)

    def test_settings_app_and_shared_preferences(self):
        schema = (Path(__file__).resolve().parents[1] / "data"
                  / "dev.sakib.Wallmat.gschema.xml").read_text(encoding="utf-8")
        for key in ("matugen-args", "wallpaper-target", "thumbnail-cache-limit-mb"):
            self.assertIn(f'name="{key}"', schema)
        settings_src = (SRC / "settings.py").read_text(encoding="utf-8")
        self.assertIn("Adw.PreferencesWindow", settings_src)
        self.assertIn("def _browsing_page", settings_src)
        self.assertIn("def _wallpaper_page", settings_src)
        self.assertIn("def _storage_page", settings_src)
        backup = (SRC / "backup_storage.py").read_text(encoding="utf-8")
        self.assertIn('"wallpaper-target"', backup)
        self.assertIn('"thumbnail-cache-limit-mb": (64, 4096)', backup)
        window_src = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("def connect_changed", window_src)
        self.assertIn("def _connect_setting_changes", window_src)

    def test_parallax_centres_the_focused_card_with_measured_stride(self):
        source = (SRC / "layouts" / "parallax_gallery.py").read_text(encoding="utf-8")
        self.assertIn("def _stride", source)
        self.assertIn("adjustment.get_upper() / n", source)
        self.assertIn("position * stride + stride / 2.0 + 6.0 - viewport_width / 2.0", source)

    def test_parallax_hides_the_tall_row_ring_and_keeps_the_card_ring(self):
        source = (SRC / "layouts" / "parallax_gallery.py").read_text(encoding="utf-8")
        self.assertIn(".wallmat-parallax row:focus", source)
        self.assertIn(".wallmat-parallax listitem:focus", source)
        self.assertIn(".parallax-fg.focused {\n    opacity: 1.0;\n    box-shadow: 0 0 0 3px {ring};", source)

    def test_glassmorphism_focus_ring_is_drawn_on_the_card(self):
        source = (SRC / "layouts" / "glassmorphism.py").read_text(encoding="utf-8")
        self.assertNotIn("_FocusFrame", source)
        self.assertNotIn("_focus_frame", source)
        self.assertIn(".glass-card.focused {\n    filter: none;\n    box-shadow: 0 0 0 3px {ring};", source)
        # The tall GTK row outline stays suppressed so only one ring shows.
        self.assertIn(".wallmat-glass row:focus", source)

    def test_glassmorphism_derives_scroll_stride_from_the_adjustment(self):
        source = (SRC / "layouts" / "glassmorphism.py").read_text(encoding="utf-8")
        self.assertIn("def _stride", source)
        self.assertIn("adjustment.get_upper() / n", source)
        self.assertIn("position * stride + stride / 2.0 + 6.0 - viewport_width / 2.0", source)

    def test_glassmorphism_suppresses_the_tall_listitem_focus_outline(self):
        source = (SRC / "layouts" / "glassmorphism.py").read_text(encoding="utf-8")
        self.assertIn(".wallmat-glass row:focus", source)
        self.assertIn(".wallmat-glass listitem:focus", source)
        self.assertIn(".glass-card.focused", source)

    def test_focused_glass_card_is_not_dimmed(self):
        source = (SRC / "layouts" / "glassmorphism.py").read_text(encoding="utf-8")
        self.assertIn("filter: brightness(0.55);", source)
        self.assertIn(".glass-card.focused {\n    filter: none;", source)
        self.assertNotIn("opacity: 0.5;", source)

    def test_radial_fan_uses_a_bounded_window(self):
        source = (SRC / "layouts" / "radial_fan.py").read_text(encoding="utf-8")
        geometry = (SRC / "layouts" / "radial_fan_geometry.py").read_text(encoding="utf-8")
        self.assertIn("FAN_WINDOW = 7", geometry)
        self.assertIn("def fan_relative_offsets", geometry)
        self.assertIn("fan_relative_offsets(len(paths))", source)
        self.assertIn("rels = self._rels", source)
        self.assertIn("MAX_TEXTURES =", source)
        self.assertNotIn("sorted(range(-(n // 2)", source)

    def test_ring_cards_scale_with_cosine_to_avoid_overlap(self):
        source = (SRC / "layouts" / "cylindrical_ring.py").read_text(encoding="utf-8")
        self.assertIn("def _card_scale", source)
        self.assertIn("return max(0.35, math.cos(theta))", source)
        self.assertIn("snapshot.scale(scale, scale)", source)
        self.assertNotIn(".perspective(CAMERA_DEPTH)", source)

    def test_carousel_prominence_uses_viewport_coordinates(self):
        source = (SRC / "widgets" / "wallpaper_carousel.py").read_text(encoding="utf-8")
        self.assertIn("viewport_center = viewport_width / 2.0", source)
        self.assertNotIn("scroll_x = self._hadjustment.get_value()", source)

    def test_carousel_reuses_items_across_rebuilds(self):
        source = (SRC / "widgets" / "wallpaper_carousel.py").read_text(encoding="utf-8")
        self.assertIn("self._item_cache", source)

    def test_parallax_tracks_background_widgets_separately(self):
        path = SRC / "layouts" / "parallax_gallery.py"
        source = path.read_text(encoding="utf-8")
        self.assertIn("_live_bg", source)
        self.assertIn('bg_factory.connect("unbind", self._on_bg_unbind)', source)

        tree = ast.parse(source, filename=str(path))
        functions = {
            node.name: node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        bg_bind = ast.get_source_segment(source, functions["_on_bg_bind"])
        fg_bind = ast.get_source_segment(source, functions["_on_fg_bind"])
        # Both layers register in their own map and use one shared decode
        # path; the old per-layer map mix-up must not come back.
        self.assertIn("self._live_bg[item.path] = picture", bg_bind)
        self.assertIn("self._live_fg[item.path] = picture", fg_bind)
        self.assertIn("self._ensure_thumbnail(item.path)", bg_bind)
        self.assertIn("self._ensure_thumbnail(item.path)", fg_bind)
        self.assertNotIn("bg_loader", source)
        self.assertNotIn("fg_loader", source)


    def test_carousel_bind_debounces_prominence(self):
        source = (SRC / "widgets/wallpaper_carousel.py").read_text(encoding="utf-8")
        bind = source.split("def _on_bind")[1].split("def _on_unbind")[0]
        self.assertIn("self._queue_prominence_recompute()", bind)
        self.assertNotIn("self._recompute_prominence()", bind)
        self.assertIn("def _queue_prominence_recompute", source)
        self.assertIn("GLib.idle_add(self._flush_prominence)", source)

    def test_message_dialogs_use_window_parent(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        # Adw.MessageDialog.new() requires a Gtk.Window parent. An Adw.Dialog
        # is only a Gtk.Widget and raises TypeError when used as the parent.
        self.assertFalse(
            re.search(r"Adw\.MessageDialog\.new\(\s*dialog\s*,", source),
            "MessageDialog must not use an Adw.Dialog as parent",
        )
        self.assertGreaterEqual(
            len(re.findall(r"Adw\.MessageDialog\.new\(\s*self\s*,", source)), 4
        )
        # Gtk.FileChooserNative.new() has the same Gtk.Window parent requirement.
        self.assertFalse(
            re.search(r"FileChooserNative\.new\(\s*(?:\"[^\"]*\",\s*)?dialog\s*,", source),
            "FileChooserNative must not use an Adw.Dialog as parent",
        )


    def test_ambient_background_covers_the_full_gallery_window(self):
        source = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn("content_overlay.set_child(self.stack)", source)
        self.assertIn("window_overlay.set_child(self._ambient_background)", source)
        self.assertIn("window_overlay.add_overlay(self._toolbar_view)", source)
        self.assertIn('self.add_css_class("wallmat-ambient-window")', source)
        self.assertIn("window.wallmat-ambient-window headerbar", source)
        self.assertNotIn("content_overlay.set_child(self._ambient_background)", source)

    def test_ambient_background_tracks_visual_focus_separately(self):
        base = (SRC / "layouts" / "base.py").read_text(encoding="utf-8")
        self.assertIn('"wallpaper-focused"', base)
        self.assertIn("def emit_focused_path", base)
        self.assertIn("def get_focused_path", base)

        window = (SRC / "window.py").read_text(encoding="utf-8")
        self.assertIn('layout.connect("wallpaper-focused", self._on_wallpaper_focused)', window)
        self.assertIn("def _on_wallpaper_focused", window)
        focus_handler = window.split("def _on_wallpaper_focused", 1)[1].split(
            "def _on_wallpaper_selected", 1
        )[0]
        self.assertIn("self._ambient_background.set_wallpaper(path)", focus_handler)
        self.assertNotIn("if not self._plain", focus_handler)
        selected = window.split("def _on_wallpaper_selected", 1)[1].split(
            "def _restore_applied_history", 1
        )[0]
        self.assertNotIn("self._ambient_background.set_wallpaper(path)", selected)

        focus_sources = {
            "split_screen.py": "self.emit_focused_path(item.path)",
            "infinite_ribbon.py": "self.emit_focused_path(item.path)",
            "glassmorphism.py": "self.emit_focused_path(item.path)",
            "parallax_gallery.py": "self.emit_focused_path(item.path)",
            "stacked_deck.py": "self.emit_focused_path(path)",
            "radial_fan.py": "self.fan.on_focus = self.emit_focused_path",
            "cylindrical_ring.py": "self.ring.on_focus = self.emit_focused_path",
            "masonry_grid.py": "self.emit_focused_path(item.path)",
        }
        for filename, expected in focus_sources.items():
            source = (SRC / "layouts" / filename).read_text(encoding="utf-8")
            self.assertIn(expected, source, filename)

    def test_masonry_has_no_ambient_focus_before_a_card_is_selected(self):
        source = (SRC / "layouts" / "masonry_grid.py").read_text(encoding="utf-8")
        self.assertIn("self._focus = None", source)
        self.assertIn(
            "return position if position is not None and position < self.store.get_n_items() else None",
            source,
        )


if __name__ == "__main__":
    unittest.main()
