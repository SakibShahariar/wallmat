"""Regression checks for the additional image-first gallery layouts."""
import ast
import unittest
from pathlib import Path

from layouts.composition_geometry import layout_rects


ROOT = Path(__file__).resolve().parents[1]


def _overlap(first, second):
    x, y, width, height, _ = first
    other_x, other_y, other_width, other_height, _ = second
    return (
        x < other_x + other_width
        and other_x < x + width
        and y < other_y + other_height
        and other_y < y + height
    )


class ModernCompositionTests(unittest.TestCase):
    def test_modern_layouts_are_registered_and_launch_sized(self):
        source = (ROOT / "src" / "window.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        registry = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "LAYOUT_REGISTRY"
                    for target in node.targets)
        )
        registered = {key.value for key in registry.value.keys
                      if isinstance(key, ast.Constant)}
        self.assertTrue({
            "hero_gallery", "editorial_grid", "cinematic_carousel"
        } <= registered)

        sizes = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "LAYOUT_WINDOW_SIZES"
                    for target in node.targets)
        )
        sized = {key.value for key in sizes.value.keys
                 if isinstance(key, ast.Constant)}
        self.assertTrue({
            "hero_gallery", "editorial_grid", "cinematic_carousel"
        } <= sized)

    def test_compositions_keep_focus_and_selection_separate(self):
        source = (ROOT / "src" / "layouts" / "modern_compositions.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
        self.assertTrue({
            "HeroGalleryLayout", "EditorialGridLayout", "CinematicCarouselLayout"
        } <= classes)
        self.assertIn('"wallpaper-focused"', source)
        self.assertIn('"wallpaper-selected"', source)
        self.assertIn("ThumbnailLoader", source)
        self.assertIn("draw_texture_cover", source)
        # Only a translucent per-card loading placeholder is painted before decode.
        self.assertIn("rgba(128,128,128,0.18)", source)

    def test_hero_and_editorial_geometry_stays_inside_responsive_canvas(self):
        for width, height in ((420, 300), (600, 320), (760, 400), (1200, 900)):
            for count in range(1, 13):
                for mode in ("hero", "editorial"):
                    rects = layout_rects(mode, width, height, count, count // 2)
                    self.assertTrue(rects)
                    for x, y, rect_width, rect_height, index in rects:
                        self.assertGreaterEqual(x, 0)
                        self.assertGreaterEqual(y, 0)
                        self.assertLess(x, width)
                        self.assertLess(y, height)
                        self.assertGreater(rect_width, 0)
                        self.assertGreater(rect_height, 0)
                        self.assertLessEqual(x + rect_width, width + 1e-6)
                        self.assertLessEqual(y + rect_height, height + 1e-6)
                        self.assertGreaterEqual(index, 0)
                        self.assertLess(index, count)

                    if mode == "editorial":
                        for first in range(len(rects)):
                            for second in range(first + 1, len(rects)):
                                self.assertFalse(_overlap(rects[first], rects[second]))

    def test_cinematic_geometry_keeps_focus_card_and_bounds_visible_card_count(self):
        for width, height in ((420, 300), (760, 520), (1200, 900)):
            for count in range(1, 20):
                focus = count // 2
                rects = layout_rects("cinematic", width, height, count, focus)
                self.assertLessEqual(len(rects), 5)
                self.assertTrue(any(item[4] == focus for item in rects))
                self.assertTrue(all(item[2] > 0 and item[3] > 0 for item in rects))


    def test_geometry_handles_empty_collections_and_clamps_focus(self):
        for mode in ("hero", "editorial", "cinematic"):
            self.assertEqual(layout_rects(mode, 760, 520, 0, 0), [])
            self.assertEqual(layout_rects(mode, 0, 520, 4, 0), [])
            for focus in (-10, 100):
                rects = layout_rects(mode, 760, 520, 4, focus)
                self.assertTrue(rects)
                expected = 0 if focus < 0 else 3
                self.assertTrue(any(item[4] == expected for item in rects))


    def test_geometry_stays_inside_compact_and_degenerate_allocations(self):
        # Include allocations far below normal GTK minimum sizes: a layout
        # may temporarily receive these while its window is being resized.
        for width in range(1, 401, 7):
            for height in range(1, 241, 7):
                for count in range(1, 9):
                    for mode in ("hero", "editorial"):
                        rects = layout_rects(mode, width, height, count, count // 2)
                        for x, y, rect_width, rect_height, index in rects:
                            self.assertGreaterEqual(x, 0, (mode, width, height, rects))
                            self.assertGreaterEqual(y, 0, (mode, width, height, rects))
                            self.assertGreater(rect_width, 0, (mode, width, height, rects))
                            self.assertGreater(rect_height, 0, (mode, width, height, rects))
                            self.assertLessEqual(x + rect_width, width + 1e-6,
                                                 (mode, width, height, rects))
                            self.assertLessEqual(y + rect_height, height + 1e-6,
                                                 (mode, width, height, rects))
                            self.assertGreaterEqual(index, 0)
                            self.assertLess(index, count)
                        if mode == "editorial":
                            for first in range(len(rects)):
                                for second in range(first + 1, len(rects)):
                                    self.assertFalse(
                                        _overlap(rects[first], rects[second]),
                                        (width, height, rects[first], rects[second]),
                                    )

    def test_composition_snapshot_imports_gsk_dependency(self):
        source = (ROOT / "src" / "layouts" / "modern_compositions.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "from gi.repository import Gtk, Gdk, Graphene, Gsk, GObject",
            source,
        )
        self.assertIn("composition_rects(", source)


if __name__ == "__main__":
    unittest.main()
