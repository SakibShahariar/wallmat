"""Pure geometry for the Radial Fan gallery.

Keep the visible fan symmetric around its focused front card. Even-sized
collections intentionally show one fewer side card so the focused card stays
centered; every wallpaper still appears when it becomes the focused card.
"""
import math

FAN_WINDOW = 7
MAX_FAN_ANGLE_DEG = 60


def fan_relative_offsets(count):
    if count <= 0:
        return []
    visible_count = min(count, FAN_WINDOW)
    if visible_count % 2 == 0:
        visible_count -= 1
    half = visible_count // 2
    offsets = list(range(-half, half + 1))
    return sorted(offsets, key=lambda offset: -abs(offset))


def fan_radius(width):
    return max(360.0, min(700.0, max(1.0, float(width)) * 0.7))


def fan_card_size(radius):
    card_width = max(130.0, min(160.0, radius * 0.25))
    return card_width, card_width * 1.34


def fan_geometry(width, height, visible_count):
    pivot_x = float(width) / 2.0
    radius = fan_radius(width)
    card_height = fan_card_size(radius)[1]
    half_arc = math.radians(MAX_FAN_ANGLE_DEG / 2.0)
    pivot_y = (
        float(height) / 2.0
        + radius * (1.0 + math.cos(half_arc)) / 2.0
        + card_height / 2.0
    )
    step = (
        math.radians(MAX_FAN_ANGLE_DEG / max(1, visible_count - 1))
        if visible_count > 1 else 0.0
    )
    return pivot_x, pivot_y, radius, step, 0.0


def fan_card_rect(pivot_x, pivot_y, radius, start_angle, step, relative_offset):
    angle = start_angle + relative_offset * step
    bottom_x = pivot_x + radius * math.sin(angle)
    bottom_y = pivot_y - radius * math.cos(angle)
    return bottom_x, bottom_y, angle
