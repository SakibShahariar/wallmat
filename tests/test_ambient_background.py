"""Regression tests for asynchronous ambient-background request ordering."""

import unittest

from ambient_state import AmbientRequestState


class AmbientRequestStateTests(unittest.TestCase):
    def test_new_selection_invalidates_older_result(self):
        state = AmbientRequestState()
        first = state.begin("/wallpapers/first.jpg")
        second = state.begin("/wallpapers/second.jpg")

        self.assertFalse(state.is_current(first, "/wallpapers/first.jpg"))
        self.assertTrue(state.is_current(second, "/wallpapers/second.jpg"))

    def test_reselecting_same_path_still_invalidates_old_request(self):
        state = AmbientRequestState()
        first = state.begin("/wallpapers/a.jpg")
        second = state.begin("/wallpapers/b.jpg")
        third = state.begin("/wallpapers/a.jpg")

        self.assertFalse(state.is_current(first, "/wallpapers/a.jpg"))
        self.assertTrue(state.is_current(third, "/wallpapers/a.jpg"))

    def test_clearing_selection_invalidates_pending_result(self):
        state = AmbientRequestState()
        request = state.begin("/wallpapers/a.jpg")
        clear = state.begin(None)

        self.assertFalse(state.is_current(request, "/wallpapers/a.jpg"))
        self.assertTrue(state.is_current(clear, None))
        self.assertIsNone(state.path)


if __name__ == "__main__":
    unittest.main()
