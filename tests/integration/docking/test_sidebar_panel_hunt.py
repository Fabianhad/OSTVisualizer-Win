"""Random user sequences on the real Takeoff tab: all toolbars and the panels.

Run a larger range from the command line, one process per range:
python -B -m tests.integration.docking.test_sidebar_panel_hunt 0 1000
"""

import sys

from ost_visualizer.presentation.config import SIDEBAR_MIN_WIDTH
from tests.integration.docking.test_dock_hunt import DockWalk
from tests.integration.docking.test_sidebar_panels import SidebarPanelCase

SEEDS = 25
SEEDS_PER_WINDOW = 25
WINDOW_SIZE = (1500, 900)


class SidebarWalk(DockWalk):
    """A walk that also checks what the main window shows about the panels."""

    def __init__(self, scene, seed, toggles):
        super().__init__(scene, seed)
        self.toggles = toggles

    def apply(self, operation, item):
        if operation in ("hide", "show") and item in self.toggles:
            self.toggles[item].setChecked(operation == "show")
            return
        super().apply(operation, item)

    def problem(self):
        problems = super().problem()
        for item, toggle in self.toggles.items():
            if toggle.isChecked() != self.host.is_item_visible(item):
                problems.append(f"the toggle of {item} is out of step")
            content = self.scene.panels[item]
            docked = self.host.item_mode(item) == "docked"
            beside = self.host.item_area(item) in ("left", "right")
            roomy = self.host.width() >= self.host.minimumSizeHint().width()
            if content.isVisible() and docked and beside and roomy:
                width = content.parentWidget().width()
                if width < SIDEBAR_MIN_WIDTH:
                    problems.append(f"{item} is only {width} wide")
        return problems


def walk_seeds(case, seeds):
    """Yield (seed, problem, steps); one main window serves all the seeds."""
    with case.main_window() as window:
        case.open_takeoff(window)
        window.setMinimumSize(1, 1)
        case.scene.toolbars.update(
            {
                key: widget
                for key, widget in case.host._hosted.items()
                if key not in case.contents
            }
        )
        default = case.host.save_layout()
        for seed in seeds:
            window.resize(*WINDOW_SIZE)
            window.tab_widget.setCurrentIndex(1)
            case.app.processEvents()
            walk = SidebarWalk(case.scene, seed, case.toggles)
            problem = walk.run()
            case.host.reset_layout()
            if case.host.save_layout() != default:
                problem = [*problem, "the default changed"]
            yield seed, problem, walk.steps
        case.close(window)


class SidebarPanelHuntTests(SidebarPanelCase):
    def test_random_sequences_keep_every_panel_and_toolbar_reachable(self):
        for seed, problem, steps in walk_seeds(self, range(SEEDS)):
            self.assertEqual(problem, [], f"seed {seed}: {steps}")


def hunt(first, last):
    failures = 0
    for start in range(first, last, SEEDS_PER_WINDOW):

        class Holder(SidebarPanelCase):
            def runTest(self):
                """Only holds the set-up and clean-up of one main window."""

        holder = Holder()
        holder.setUp()
        seeds = range(start, min(start + SEEDS_PER_WINDOW, last))
        for seed, problem, steps in walk_seeds(holder, seeds):
            if problem:
                failures += 1
                sys.stdout.write(f"seed {seed}: {problem} after {steps}\n")
        holder.doCleanups()
    sys.stdout.write(f"seeds {first}..{last - 1}: {failures} failures\n")
    return failures


if __name__ == "__main__":
    sys.exit(1 if hunt(int(sys.argv[1]), int(sys.argv[2])) else 0)
