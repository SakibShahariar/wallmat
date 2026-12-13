"""Pure geometry tests for Radial Fan layout bounds and symmetry."""
import unittest

from layouts.radial_fan_geometry import (
    FAN_WINDOW,
    fan_card_rect,
    fan_card_size,
    fan_geometry,
    fan_relative_offsets,
)


class RadialFanGeometryTests(unittest.TestCase):
    def test_visible_offsets_are_symmetric_and_bounded(self):
        for count in range(0, 30):
            offsets = fan_relative_offsets(count)
            self.assertLessEqual(len(offsets), FAN_WINDOW)
            self.assertEqual(offsets.count(0), 1 if count else 0)
            self.assertEqual(set(offsets), {-offset for offset in offsets})
            self.assertEqual(len(offsets), len(set(offsets)))

    def test_even_collections_keep_the_front_card_centered(self):
        self.assertEqual(set(fan_relative_offsets(2)), {0})
        self.assertEqual(set(fan_relative_offsets(4)), {-1, 0, 1})
        self.assertEqual(set(fan_relative_offsets(6)), {-2, -1, 0, 1, 2})
        self.assertEqual(set(fan_relative_offsets(8)), set(range(-3, 4)))

    def test_front_card_stays_inside_minimum_and_wide_allocations(self):
        for width, height in ((560, 380), (640, 420), (1000, 600), (1600, 900)):
            for count in (1, 2, 4, 7, 50):
                offsets = fan_relative_offsets(count)
                px, py, radius, step, start = fan_geometry(width, height, len(offsets))
                card_width, card_height = fan_card_size(radius)
                bx, by, angle = fan_card_rect(px, py, radius, start, step, 0)
                self.assertAlmostEqual(angle, 0.0)
                self.assertGreaterEqual(bx - card_width / 2, 0)
                self.assertLessEqual(bx + card_width / 2, width)
                self.assertGreaterEqual(by - card_height, 0)
                self.assertLessEqual(by, height)


if __name__ == "__main__":
    unittest.main()
