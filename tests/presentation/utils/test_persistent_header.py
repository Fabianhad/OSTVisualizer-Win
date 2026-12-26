import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets

from ost_visualizer.domain.aggregates.workspace_state_aggregate import (
    WorkspaceStateAggregate,
)
from ost_visualizer.domain.entities.workspace_state import (
    HeaderLayoutState,
    WorkspaceState,
)
from ost_visualizer.infrastructure.persistence.repositories.json_workspace_state_repository import (
    JsonWorkspaceStateRepository,
)
from ost_visualizer.presentation.utils.persistent_header import (
    PersistentHeaderController,
)
from tests.presentation.utils.header_support import (
    _app as _header_support__app,
    _CountingWorkspaceStateRepository as _header_support__CountingWorkspaceStateRepository,
)

KEYS = ("number", "name", "quantity")
DESCENDING = QtCore.Qt.SortOrder.DescendingOrder


class PersistentHeaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _header_support__app()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_path = Path(self.temp_dir.name) / "workspace_state.json"
        self.model = WorkspaceStateAggregate(
            JsonWorkspaceStateRepository(self.state_path)
        )

    def tearDown(self):
        self.app.processEvents()
        self.temp_dir.cleanup()

    @staticmethod
    def _tree():
        tree = QtWidgets.QTreeWidget()
        tree.setColumnCount(3)
        tree.setHeaderLabels(["Number", "Name", "Quantity"])
        tree.header().setStretchLastSection(False)
        for logical, width in enumerate((80, 180, 120)):
            tree.header().setSectionResizeMode(
                logical, QtWidgets.QHeaderView.ResizeMode.Interactive
            )
            tree.header().resizeSection(logical, width)
        tree.addTopLevelItems(
            [
                QtWidgets.QTreeWidgetItem(["2", "Beta", "4"]),
                QtWidgets.QTreeWidgetItem(["1", "Alpha", "3"]),
            ]
        )
        return tree

    def test_schema_changes_reconcile_known_order_and_ignore_removed_columns(self):
        state = WorkspaceState()
        state.header_layouts["ordinary_table"] = HeaderLayoutState(
            widths={"name": 240, "removed": 400},
            order=["removed", "quantity", "number", "name"],
            sort_column="removed",
            sort_descending=True,
        )
        self.model.update_state(state)
        tree = QtWidgets.QTreeWidget()
        tree.setColumnCount(4)
        tree.setHeaderLabels(["Number", "Added", "Name", "Quantity"])
        for logical, width in enumerate((80, 90, 180, 120)):
            tree.header().setSectionResizeMode(
                logical, QtWidgets.QHeaderView.ResizeMode.Interactive
            )
            tree.header().resizeSection(logical, width)
        controller = PersistentHeaderController(
            tree,
            "ordinary_table",
            ("number", "added", "name", "quantity"),
            self.model,
            sorting=True,
            movable=True,
            default_sort_column="number",
        )
        header = tree.header()
        self.assertEqual(
            [header.logicalIndex(i) for i in range(4)],
            [3, 0, 1, 2],
        )
        self.assertEqual(
            [header.sectionSize(logical) for logical in range(4)],
            [80, 90, 240, 120],
        )
        self.assertEqual(header.sortIndicatorSection(), 0)
        self.assertEqual(
            header.sortIndicatorOrder(), QtCore.Qt.SortOrder.AscendingOrder
        )
        self.assertEqual(
            self.model.state.header_layouts["ordinary_table"],
            HeaderLayoutState(
                widths={"name": 240, "removed": 400},
                order=["removed", "quantity", "number", "name"],
                sort_column="removed",
                sort_descending=True,
            ),
        )
        header.resizeSection(0, 100)
        self.assertEqual(
            self.model.state.header_layouts["ordinary_table"],
            HeaderLayoutState(
                widths={"number": 100, "added": 90, "name": 240, "quantity": 120},
                order=["quantity", "number", "added", "name"],
                sort_column="number",
                sort_descending=False,
            ),
        )
        del controller
        tree.deleteLater()

    def test_new_leading_column_is_placed_before_next_known_neighbor(self):
        state = WorkspaceState()
        state.header_layouts["ordinary_table"] = HeaderLayoutState(
            order=["quantity", "number"]
        )
        self.model.update_state(state)
        tree = self._tree()
        controller = PersistentHeaderController(
            tree,
            "ordinary_table",
            ("first", "number", "quantity"),
            self.model,
            sorting=False,
            movable=True,
        )
        header = tree.header()
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [2, 0, 1])
        del controller
        tree.deleteLater()

    def test_user_changes_persist_once_and_restore_does_not_write_back(self):
        repository = _header_support__CountingWorkspaceStateRepository(WorkspaceState())
        model = WorkspaceStateAggregate(repository)
        tree = self._tree()
        controller = PersistentHeaderController(
            tree,
            "ordinary_table",
            ("number", "name", "quantity"),
            model,
            sorting=True,
            movable=True,
            default_sort_column="number",
        )
        header = tree.header()
        self.assertEqual(repository.saves, 0)
        header.resizeSection(1, 245)
        self.assertEqual(repository.saves, 1)
        controller.restore()
        self.assertEqual(repository.saves, 1)
        tree.sortByColumn(1, QtCore.Qt.SortOrder.DescendingOrder)
        self.assertEqual(repository.saves, 2)
        tree.sortByColumn(1, QtCore.Qt.SortOrder.DescendingOrder)
        self.assertEqual(repository.saves, 2)
        header.moveSection(header.visualIndex(2), 0)
        self.assertEqual(repository.saves, 3)
        controller.restore()
        self.assertEqual(repository.saves, 3)
        self.assertEqual(
            model.state.header_layouts["ordinary_table"],
            HeaderLayoutState(
                widths={"number": 80, "name": 245, "quantity": 120},
                order=["quantity", "number", "name"],
                sort_column="name",
                sort_descending=True,
            ),
        )
        self.assertEqual(repository.load().header_layouts, model.state.header_layouts)
        del controller
        tree.deleteLater()

    def test_explicit_restore_applies_changed_stored_layout_without_persisting(self):
        repository = _header_support__CountingWorkspaceStateRepository(WorkspaceState())
        model = WorkspaceStateAggregate(repository)
        tree = self._tree()
        controller = PersistentHeaderController(
            tree,
            "ordinary_table",
            ("number", "name", "quantity"),
            model,
            sorting=True,
            movable=True,
            default_sort_column="number",
        )
        header = tree.header()
        # A user width that the stored layout cannot restore must fall back to
        # the construction-time default, not stay at the current value.
        header.resizeSection(2, 200)
        self.assertEqual(repository.saves, 1)
        state = model.state
        state.header_layouts["ordinary_table"] = HeaderLayoutState(
            widths={"name": 300, "quantity": 5000},
            order=["name", "quantity", "number"],
            sort_column="quantity",
            sort_descending=True,
        )
        model.update_state(state)
        self.assertEqual(repository.saves, 2)
        controller.restore()
        self.assertEqual(repository.saves, 2)
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [1, 2, 0])
        self.assertEqual(header.sectionSize(1), 300)
        self.assertEqual(header.sectionSize(2), 120)
        self.assertEqual(header.sortIndicatorSection(), 2)
        self.assertEqual(
            header.sortIndicatorOrder(), QtCore.Qt.SortOrder.DescendingOrder
        )
        del controller
        tree.deleteLater()

    def test_failed_workspace_save_is_ignored_for_user_changes(self):
        repository = _header_support__CountingWorkspaceStateRepository(WorkspaceState())
        model = WorkspaceStateAggregate(repository)
        tree = self._tree()
        controller = PersistentHeaderController(
            tree,
            "ordinary_table",
            ("number", "name", "quantity"),
            model,
            sorting=True,
            movable=True,
            default_sort_column="number",
        )
        header = tree.header()
        try:
            # Slots invoked by Qt signals swallow exceptions, so change the
            # header silently and call the save slot directly to observe them.
            header.blockSignals(True)
            header.resizeSection(1, 245)
            header.blockSignals(False)
            with mock.patch.object(
                WorkspaceStateAggregate, "update_state", side_effect=OSError("disk")
            ) as update_state:
                controller._save()
            update_state.assert_called_once()
            self.assertEqual(header.sectionSize(1), 245)
            self.assertEqual(repository.saves, 0)
        finally:
            del controller
            tree.deleteLater()

    def test_invalid_semantic_columns_are_rejected(self):
        tree = self._tree()
        try:
            for keys in (
                ("number", "name"),
                ("number", "name", "name"),
                ("number", "", "quantity"),
            ):
                with (
                    self.subTest(keys=keys),
                    self.assertRaises(ValueError),
                ):
                    PersistentHeaderController(
                        tree,
                        "ordinary_table",
                        keys,
                        self.model,
                        sorting=True,
                        movable=True,
                    )
            with self.assertRaises(ValueError):
                PersistentHeaderController(
                    tree,
                    "ordinary_table",
                    ("number", "name", "quantity"),
                    self.model,
                    sorting=True,
                    movable=True,
                    default_sort_column="missing",
                )
            with self.assertRaises(ValueError):
                PersistentHeaderController(
                    tree,
                    "",
                    ("number", "name", "quantity"),
                    self.model,
                    sorting=True,
                    movable=True,
                )
            with self.assertRaises(ValueError):
                PersistentHeaderController(
                    tree,
                    "ordinary_table",
                    ("number", "name", "quantity"),
                    self.model,
                    sorting=True,
                    movable=True,
                    persisted_width_keys=("number", "missing"),
                )
        finally:
            tree.deleteLater()

    def test_restore_and_model_reset_reapply_state_without_persisting(self):
        state = WorkspaceState()
        state.header_layouts["ordinary_table"] = HeaderLayoutState(
            widths={"name": 245},
            order=["quantity", "number", "name"],
            sort_column="name",
            sort_descending=True,
        )
        repository = _header_support__CountingWorkspaceStateRepository(state)
        model = WorkspaceStateAggregate(repository)
        tree = self._tree()
        controller = PersistentHeaderController(
            tree,
            "ordinary_table",
            ("number", "name", "quantity"),
            model,
            sorting=True,
            movable=True,
            default_sort_column="number",
        )
        header = tree.header()
        self.assertEqual(repository.saves, 0)
        controller.restore()
        self.assertEqual(repository.saves, 0)

        def disturb_header_during_reset():
            header.resizeSection(1, 100)
            header.moveSection(header.visualIndex(0), 0)
            tree.sortByColumn(0, QtCore.Qt.SortOrder.AscendingOrder)

        tree.model().modelAboutToBeReset.connect(disturb_header_during_reset)
        tree.clear()
        tree.model().modelAboutToBeReset.disconnect(disturb_header_during_reset)
        self.assertEqual(header.sectionSize(1), 245)
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [2, 0, 1])
        self.assertEqual(header.sortIndicatorSection(), 1)
        self.assertEqual(
            header.sortIndicatorOrder(), QtCore.Qt.SortOrder.DescendingOrder
        )
        self.assertEqual(repository.saves, 0)
        del controller
        tree.deleteLater()

    def test_visual_column_movement_does_not_change_row_order(self):
        tree = self._tree()
        controller = PersistentHeaderController(
            tree,
            "visual_order_only",
            ("number", "name", "quantity"),
            self.model,
            sorting=False,
            movable=True,
        )
        row_order = [tree.topLevelItem(i).text(0) for i in range(2)]
        tree.header().moveSection(tree.header().visualIndex(2), 0)
        self.assertEqual([tree.header().logicalIndex(i) for i in range(3)], [2, 0, 1])
        self.assertEqual([tree.topLevelItem(i).text(0) for i in range(2)], row_order)
        self.assertEqual(row_order, ["2", "1"])
        self.assertFalse(tree.isSortingEnabled())
        self.assertFalse(tree.header().isSortIndicatorShown())
        layout = self.model.state.header_layouts["visual_order_only"]
        self.assertEqual(layout.order, ["quantity", "number", "name"])
        self.assertIsNone(layout.sort_column)
        del controller
        tree.deleteLater()

    def _controller(self, layout=None, **options):
        state = WorkspaceState()
        if layout is not None:
            state.header_layouts["table"] = layout
        self.repository = _header_support__CountingWorkspaceStateRepository(state)
        self.memory_model = WorkspaceStateAggregate(self.repository)
        self.tree = self._tree()
        self.addCleanup(self.tree.deleteLater)
        options = {"sorting": True, "movable": True, **options}
        return PersistentHeaderController(
            self.tree, "table", KEYS, self.memory_model, **options
        )

    def _layout(self):
        return self.memory_model.state.header_layouts["table"]

    def _widths(self):
        header = self.tree.header()
        return [header.sectionSize(index) for index in range(header.count())]

    def _order(self):
        header = self.tree.header()
        return [header.logicalIndex(index) for index in range(header.count())]

    def _show_columns(self, controller, keys):
        controller.begin_columns_update(keys)
        self.tree.setColumnCount(len(keys))
        self.tree.setHeaderLabels(list(keys))
        controller.end_columns_update()

    def test_stored_widths_are_used_from_30_to_2000_pixels(self):
        for width, expected in ((29, 80), (30, 30), (2000, 2000), (2001, 80)):
            with self.subTest(width=width):
                self._controller(HeaderLayoutState(widths={"number": width}))
                self.assertEqual(self._widths()[0], expected)

    def test_saving_drops_unusable_stored_widths_of_hidden_columns(self):
        for width, kept in ((29, False), (30, True), (2000, True), (2001, False)):
            with self.subTest(width=width):
                controller = self._controller(
                    HeaderLayoutState(widths={"quantity": width})
                )
                self._show_columns(controller, ("number", "name"))
                self.tree.header().resizeSection(0, 95)
                self.assertEqual(self._layout().widths.get("quantity") == width, kept)

    def test_only_the_named_width_columns_are_restored_and_saved(self):
        self._controller(
            HeaderLayoutState(widths={"number": 95, "name": 300}),
            persisted_width_keys=("name",),
        )
        self.assertEqual(self._widths(), [80, 300, 120])
        self.tree.header().resizeSection(1, 310)
        self.assertEqual(self._layout().widths, {"name": 310})

    def test_fixed_columns_ignore_and_do_not_store_an_order(self):
        self._controller(
            HeaderLayoutState(order=["quantity", "name", "number"]), movable=False
        )
        self.assertEqual(self._order(), [0, 1, 2])
        self.assertFalse(self.tree.header().sectionsMovable())
        self.tree.header().resizeSection(0, 95)
        self.assertEqual(self._layout().order, [])

    def test_sorting_flag_controls_clicks_and_the_first_sort(self):
        self._controller(sorting=False)
        self.assertFalse(self.tree.header().sectionsClickable())
        self._controller(default_sort_column="name", default_sort_order=DESCENDING)
        header = self.tree.header()
        self.assertTrue(header.sectionsClickable())
        self.assertTrue(header.sectionsMovable())
        self.assertTrue(header.isSortIndicatorShown())
        self.assertEqual(header.sortIndicatorSection(), 1)
        self.assertEqual(header.sortIndicatorOrder(), DESCENDING)

    def test_hidden_column_keeps_its_place_and_width_until_it_is_shown_again(self):
        controller = self._controller(
            HeaderLayoutState(
                widths={"name": 300}, order=["quantity", "name", "number"]
            )
        )
        self._show_columns(controller, ("number", "quantity"))
        self.assertEqual(self.repository.saves, 0)
        self.assertEqual(self._order(), [1, 0])
        self.assertTrue(self.tree.isSortingEnabled())
        self.tree.header().moveSection(0, 1)
        self.assertEqual(self._layout().order, ["number", "name", "quantity"])
        self.assertEqual(self._layout().widths["name"], 300)
        self._show_columns(controller, KEYS)
        self.assertEqual(self._order(), [0, 1, 2])
        self.assertEqual(self._widths()[1], 300)

    def test_column_updates_reject_unknown_repeated_and_nested_columns(self):
        controller = self._controller()
        for keys in (("number", "other"), ("name", "name"), ("number", "")):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                controller.begin_columns_update(keys)
        controller.begin_columns_update(("number",))
        with self.assertRaises(RuntimeError):
            controller.begin_columns_update(("name",))

    def test_wrong_column_count_ends_the_update_with_an_error(self):
        controller = self._controller()
        controller.begin_columns_update(("number",))
        with self.assertRaises(ValueError):
            controller.end_columns_update()
        self._show_columns(controller, KEYS)
        self.tree.header().resizeSection(0, 95)
        self.assertEqual(self._layout().widths["number"], 95)

    def test_reset_during_a_column_update_does_not_restore_too_early(self):
        controller = self._controller()
        controller.begin_columns_update(("number", "name"))
        self.tree.setColumnCount(2)
        self.tree.header().resizeSection(0, 90)
        self.assertEqual(self.repository.saves, 0)
        self.tree.clear()
        self.tree.header().resizeSection(0, 95)
        self.assertEqual(self.repository.saves, 0)
        controller.end_columns_update()
        self.assertEqual(self._widths(), [80, 180])

    def test_reset_with_another_column_count_keeps_later_changes_saved(self):
        self._controller()
        self.tree.setColumnCount(2)
        self.tree.clear()
        self.tree.setColumnCount(3)
        saves = self.repository.saves
        self.tree.header().resizeSection(0, 95)
        self.assertEqual(self.repository.saves, saves + 1)
        self.assertEqual(self._layout().widths["number"], 95)

    def test_stored_ascending_sort_wins_over_a_descending_default(self):
        self._controller(
            HeaderLayoutState(sort_column="name", sort_descending=False),
            default_sort_column="number",
            default_sort_order=DESCENDING,
        )
        header = self.tree.header()
        self.assertEqual(header.sortIndicatorSection(), 1)
        self.assertEqual(
            header.sortIndicatorOrder(), QtCore.Qt.SortOrder.AscendingOrder
        )

    def test_new_columns_go_after_their_left_or_before_their_right_neighbor(self):
        for order, expected in (
            (["quantity", "number"], [2, 0, 1]),
            (["quantity"], [0, 1, 2]),
        ):
            with self.subTest(order=order):
                self._controller(HeaderLayoutState(order=order))
                self.assertEqual(self._order(), expected)

    def test_every_later_new_column_is_saved_after_the_stored_one(self):
        self._controller(HeaderLayoutState(order=["number"]))
        self.tree.header().resizeSection(0, 95)
        self.assertEqual(self._layout().order, ["number", "name", "quantity"])
