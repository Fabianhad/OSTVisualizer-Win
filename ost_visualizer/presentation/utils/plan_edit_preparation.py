import logging
import traceback
from collections.abc import Callable, Iterable


def run_every_step(logger: logging.Logger, steps: Iterable[Callable[[], object]]):
    for step in steps:
        try:
            step()
        except Exception as error:
            _log(logger, "Failed to release plan state after a plan edit error", error)


def _log(logger: logging.Logger, text: str, error: Exception) -> None:
    logger.error(
        "%s (%s)\n%s",
        text,
        type(error).__name__,
        "".join(traceback.format_tb(error.__traceback__)),
    )


class PlanEditPreparation:
    def __init__(
        self,
        logger: logging.Logger,
        tell_not_saved: Callable[[], None] | None = None,
        restore: Callable[[], None] | None = None,
    ) -> None:
        self.failed = False
        self._logger = logger
        self._tell_not_saved = tell_not_saved
        self._releases: list[Callable[[], None]] = [] if restore is None else [restore]

    def on_failure(self, release: Callable[[], None]) -> None:
        self._releases.append(release)

    def begin_forward_mutation(self, undo_svc, bid_ref):
        if undo_svc is None:
            return None
        token = undo_svc.begin_forward_mutation(bid_ref)
        self.on_failure(lambda: undo_svc.finish_forward_mutation(token))
        return token

    def release(self) -> None:
        run_every_step(self._logger, reversed(self._releases))

    def __enter__(self) -> "PlanEditPreparation":
        return self

    def __exit__(self, _error_type, error, _traceback) -> bool:
        if not isinstance(error, Exception):
            return False
        self.failed = True
        self.release()
        if self._tell_not_saved is None:
            return False
        _log(self._logger, "A plan edit could not be prepared", error)
        run_every_step(self._logger, (self._tell_not_saved,))
        return True
