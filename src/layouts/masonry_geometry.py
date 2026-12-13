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
