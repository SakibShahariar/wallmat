"""Responsive geometry tests for the cylindrical ring layout."""
import unittest

from layouts.ring_geometry import (
    MAX_SURFACE_ANGLE_RAD,
    ring_card_angle,
    ring_radius,
)


class RingGeometryTests(unittest.TestCase):
    def test_compact_widths_keep_adjacent_cards_inside_visibility_arc(self):
        for width in (1, 240, 320, 360, 420, 480, 522, 760, 1200):
            self.assertLess(
                ring_card_angle(width),
                MAX_SURFACE_ANGLE_RAD,
                f"side cards disappear at width {width}",
            )

    def test_radius_scales_up_after_minimum_neighbor_spacing_is_met(self):
        self.assertEqual(ring_radius(360), 190.0)
        self.assertEqual(ring_radius(480), 190.0)
        self.assertAlmostEqual(ring_radius(1200), 432.0)

    def test_radius_never_returns_a_negative_value(self):
        self.assertEqual(ring_radius(-10), 190.0)


if __name__ == "__main__":
    unittest.main()
