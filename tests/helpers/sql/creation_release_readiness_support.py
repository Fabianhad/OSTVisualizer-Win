"""Deterministic release-boundary checks; no live databases or timed waits."""


class _ImmediateProgress:
    def __init__(self, _name, task, **_kwargs):
        self.task = task
        self.result = None
        self.error = None

    def exec(self):
        self.result = self.task()

    def cleanup(self):
        self.task = None

    def deleteLater(self):
        pass
