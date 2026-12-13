"""Regression checks for the additional image-first gallery layouts."""
import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_modern_layouts_are_registered_and_launch_sized():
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
    assert {"hero_gallery", "editorial_grid", "cinematic_carousel"} <= registered

    sizes = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "LAYOUT_WINDOW_SIZES"
                for target in node.targets)
    )
    sized = {key.value for key in sizes.value.keys
             if isinstance(key, ast.Constant)}
    assert {"hero_gallery", "editorial_grid", "cinematic_carousel"} <= sized


def test_compositions_keep_focus_and_selection_separate():
    source = (ROOT / "src" / "layouts" / "modern_compositions.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    classes = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
    assert {
        "HeroGalleryLayout", "EditorialGridLayout", "CinematicCarouselLayout"
    } <= classes
    assert '"wallpaper-focused"' in source
    assert '"wallpaper-selected"' in source
    assert "ThumbnailLoader" in source
    assert "draw_texture_cover" in source
    # Only a translucent per-card loading placeholder is painted before decode.
    assert "rgba(128,128,128,0.18)" in source


from layouts.composition_geometry import layout_rects


def _overlap(first, second):
    x, y, width, height, _ = first
    other_x, other_y, other_width, other_height, _ = second
    return (
        x < other_x + other_width
        and other_x < x + width
        and y < other_y + other_height
        and other_y < y + height
    )


def test_hero_and_editorial_geometry_stays_inside_responsive_canvas():
    for width, height in ((420, 300), (600, 320), (760, 400), (1200, 900)):
        for count in range(1, 13):
            for mode in ("hero", "editorial"):
                rects = layout_rects(mode, width, height, count, count // 2)
                assert rects
                for x, y, rect_width, rect_height, index in rects:
                    assert 0 <= x < width
                    assert 0 <= y < height
                    assert rect_width > 0
                    assert rect_height > 0
                    assert x + rect_width <= width + 1e-6
                    assert y + rect_height <= height + 1e-6
                    assert 0 <= index < count

                if mode == "editorial":
                    for first in range(len(rects)):
                        for second in range(first + 1, len(rects)):
                            assert not _overlap(rects[first], rects[second])


def test_cinematic_geometry_keeps_focus_card_and_bounds_visible_card_count():
    for width, height in ((420, 300), (760, 520), (1200, 900)):
        for count in range(1, 20):
            focus = count // 2
            rects = layout_rects("cinematic", width, height, count, focus)
            assert len(rects) <= 5
            assert any(item[4] == focus for item in rects)
            assert all(item[2] > 0 and item[3] > 0 for item in rects)


def test_composition_snapshot_imports_gsk_dependency():
    source = (ROOT / "src" / "layouts" / "modern_compositions.py").read_text(
        encoding="utf-8"
    )
    assert "from gi.repository import Gtk, Gdk, Graphene, Gsk, GObject" in source
    assert "composition_rects(" in source
