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
    # The composition canvas must not paint a full-window opaque background.
    assert "snapshot.append_color" not in source
