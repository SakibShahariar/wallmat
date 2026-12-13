"""Responsive column-count tests for Masonry Grid keyboard navigation."""
import unittest

from layouts.masonry_geometry import column_count_for_width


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


if __name__ == "__main__":
    unittest.main()
