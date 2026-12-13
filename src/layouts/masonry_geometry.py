"""Pure layout math for the virtualized masonry wallpaper grid."""


def column_count_for_width(width, cell_stride, max_columns=6):
    """Estimate the number of complete cells that fit in the grid viewport.

    The stride includes the SkewedCard's measured skew padding and its
    horizontal margins. Keep keyboard row navigation aligned with the
    responsive number of columns the grid can lay out.
    """
    if width <= 0 or cell_stride <= 0 or max_columns < 1:
        return 1
    return max(1, min(max_columns, int(width // cell_stride)))


def next_focus_index(position, count, direction, columns):
    """Return the clamped item index reached by one grid arrow key."""
    if count <= 0:
        return None
    if position is None:
        return 0
    delta = {
        "left": -1,
        "right": 1,
        "up": -max(1, columns),
        "down": max(1, columns),
    }.get(direction, 0)
    return max(0, min(count - 1, position + delta))
