"""Responsive column-count tests for Masonry Grid keyboard navigation."""
import unittest

from layouts.masonry_geometry import column_count_for_width, next_focus_index


class MasonryGeometryTests(unittest.TestCase):
    def test_column_count_tracks_measured_cell_stride(self):
        stride = 170
        expected = {
            0: 1,
            169: 1,
            170: 1,
            339: 1,
            340: 2,
            509: 2,
            510: 3,
            1020: 6,
            2040: 6,
        }
        for width, columns in expected.items():
            with self.subTest(width=width):
                self.assertEqual(column_count_for_width(width, stride), columns)

    def test_column_count_handles_invalid_measurements_safely(self):
        self.assertEqual(column_count_for_width(800, 0), 1)
        self.assertEqual(column_count_for_width(800, 170, 0), 1)
        self.assertEqual(column_count_for_width(-1, 170), 1)

    def test_keyboard_navigation_moves_by_rows_and_clamps_at_edges(self):
        self.assertEqual(next_focus_index(None, 10, "right", 4), 0)
        self.assertEqual(next_focus_index(4, 10, "left", 4), 3)
        self.assertEqual(next_focus_index(4, 10, "right", 4), 5)
        self.assertEqual(next_focus_index(4, 10, "up", 4), 0)
        self.assertEqual(next_focus_index(4, 10, "down", 4), 8)
        self.assertEqual(next_focus_index(9, 10, "down", 4), 9)
        self.assertEqual(next_focus_index(0, 10, "left", 4), 0)
        self.assertIsNone(next_focus_index(None, 0, "left", 4))


if __name__ == "__main__":
    unittest.main()
