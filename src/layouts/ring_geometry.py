"""Pure responsive geometry for the cylindrical gallery layout."""

CARD_WIDTH = 180
CARD_GAP = 1.18
MAX_SURFACE_ANGLE_RAD = 1.15
MIN_RING_RADIUS = 190.0


def ring_radius(width):
    """Return a radius that preserves at least one visible side card.

    The previous 0.36×width-only radius made the card angle exceed the
    visibility cutoff below roughly 523px, leaving only the center card
    visible throughout the layout's 360–522px minimum-width range.
    """
    return max(MIN_RING_RADIUS, max(0.0, float(width)) * 0.36)


def ring_card_angle(width):
    """Angular separation between adjacent cards at a given width."""
    return (CARD_WIDTH * CARD_GAP) / ring_radius(width)
