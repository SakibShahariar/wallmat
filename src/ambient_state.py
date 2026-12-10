"""Small, dependency-free request state for asynchronous ambient images."""


class AmbientRequestState:
    """Invalidate results from older wallpaper selections.

    The GTK widget uses a monotonically increasing token in addition to the
    path. Comparing only paths is insufficient when a user selects A, then B,
    then A again while the first A decode is still running.
    """

    def __init__(self):
        self._generation = 0
        self._path = None

    @property
    def path(self):
        return self._path

    def begin(self, path):
        self._generation += 1
        self._path = path
        return self._generation

    def is_current(self, generation, path):
        return generation == self._generation and path == self._path
