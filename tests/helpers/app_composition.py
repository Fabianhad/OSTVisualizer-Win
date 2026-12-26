"""The whole app, composed for a test.

The app pins the computer's identity in the ProgramData folder of the machine,
which no profile variable moves. Every test that composes the real app calls
compose_isolated_application (enforced by
tests/architecture/test_app_composition_isolation.py), so the identity file, the
settings and the log all stay in the test's own folder.
"""

import importlib
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

MACHINE_FOLDER = "machine"


def compose_isolated_application(stack: ExitStack, home: Path):
    """The configured service container; stack keeps the isolation until it closes."""

    stack.enter_context(patch.object(Path, "home", return_value=home))
    stack.enter_context(
        patch(
            "ost_visualizer.infrastructure.hardware.hwid_generator."
            "get_machine_app_data_dir",
            return_value=home / MACHINE_FOLDER,
        )
    )
    composition = importlib.import_module("ost_visualizer.config.di_config")
    return composition.configure_application(log_dir=home / "logs")
