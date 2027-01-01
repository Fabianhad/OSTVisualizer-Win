import msvcrt
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ost_visualizer.application.services.export_service import (
    export_write_failure_message,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.presentation.visualization.core.mesh_generator import MeshData
from ost_visualizer.presentation.visualization.exporters import ost_dxf
from ost_visualizer.presentation.visualization.exporters.dxf_exporter import DXFExporter
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from ost_visualizer.shared.texts import (
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
    FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED,
    FILE_ERROR_REASONS_MESSAGE_THE_DESTINATION_FOLDER_WAS_NOT_FOUND,
)
from tests.helpers.denied_folder import no_new_files
from tests.presentation.visualization.exporters.boolean_rule_support import (
    POSITIVE_SPAN,
    SAME_TYPE_CUT_SPAN,
    SURVIVOR_SPAN,
    consumed_positive_takeoffs,
    dxf_x_span,
    export_dxf,
    negative_only_takeoffs,
    other_type_negative_takeoffs,
    same_type_negative_takeoffs,
)


class DXFExporterTests(unittest.TestCase):
    def test_writer_is_reset_and_receives_only_positive_feature_edges(self):
        module = "ost_visualizer.presentation.visualization.exporters.dxf_exporter"
        with patch(module + ".ost_dxf.DXFWriter") as factory:
            exporter = DXFExporter(Mock(), Mock(), Mock())
        self.addCleanup(exporter.cleanup)
        writer = factory.return_value
        writer.save.return_value = True
        condition = Condition("c")
        positive = Takeoff("p", "c")
        negative = Takeoff("n", "c", is_negative=True)
        mesh = MeshData([(0, 0, 0)] * 3, [(0, 1, 2)])
        exporter.processed_mesh_cache.update(
            {"p": mesh, "n": MeshData([(9, 9, 9)] * 3, [(0, 1, 2)])}
        )
        with patch.object(
            exporter,
            "_generate_mesh_for_takeoff",
            side_effect=AssertionError("writers must not rebuild meshes"),
        ) as generate:
            with (
                tempfile.TemporaryDirectory() as directory,
                patch(
                    module + ".ost_geometry.extract_feature_edges",
                    return_value={
                        "vertices": [(1, 2, 3), (4, 5, 6)],
                        "edges": [(0, 1)],
                    },
                ) as extract,
            ):
                result = exporter._write_output(
                    str(Path(directory) / "unused.dxf"),
                    {
                        "missing": [(positive, condition)],
                        "c": [(negative, condition), (positive, condition)],
                    },
                    {"c": ("red", "Condition", "#ff0000")},
                    {"c": condition},
                    "solid",
                )
            generate.assert_not_called()
            extract.assert_called_once_with(mesh, 0.1)
        writer.clear.assert_called_once_with()
        writer.add_layer.assert_called_once_with("red", "#ff0000")
        writer.add_line.assert_called_once_with((1, 2, 3), (4, 5, 6), "red")
        writer.save.assert_called_once()
        self.assertTrue(result)


class DXFExporterBooleanRuleTests(unittest.TestCase):
    def test_negative_of_another_condition_type_does_not_cut_the_positive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.dxf"
            self.assertTrue(export_dxf(other_type_negative_takeoffs(), path))
            self.assertEqual(dxf_x_span(path), POSITIVE_SPAN)

    def test_negative_cuts_the_positive_of_the_same_condition_type(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.dxf"
            self.assertTrue(export_dxf(same_type_negative_takeoffs(), path))
            self.assertEqual(dxf_x_span(path), SAME_TYPE_CUT_SPAN)

    def test_fully_consumed_positive_is_dropped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.dxf"
            self.assertTrue(export_dxf(consumed_positive_takeoffs(), path))
            self.assertEqual(dxf_x_span(path), SURVIVOR_SPAN)

    def test_negative_only_export_fails_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.dxf"
            self.assertFalse(export_dxf(negative_only_takeoffs(), path))
            self.assertEqual(sorted(Path(directory).iterdir()), [])


class DXFExporterWriteFailureMessageTests(unittest.TestCase):
    """A failed DXF save is a write failure, not an empty export: it reaches the
    person as the write-failure sentence (with the known cause where there is
    one), while an export with nothing to draw keeps the nothing-to-export
    sentence."""

    def _message(self, error):

        return export_write_failure_message(error)

    def test_a_save_into_a_missing_folder_names_the_missing_folder(self):

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing" / "model.dxf"
            with self.assertRaises(OSError) as raised:
                export_dxf(other_type_negative_takeoffs(), path)
        self.assertEqual(
            self._message(raised.exception),
            EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON.format(
                reason=FILE_ERROR_REASONS_MESSAGE_THE_DESTINATION_FOLDER_WAS_NOT_FOUND
            ),
        )

    def test_a_save_failure_without_a_known_cause_shows_the_write_sentence(self):

        module = "ost_visualizer.presentation.visualization.exporters.dxf_exporter"
        with patch(module + ".ost_dxf.DXFWriter") as factory:
            exporter = DXFExporter(Mock(), Mock(), Mock())
        self.addCleanup(exporter.cleanup)
        factory.return_value.save.return_value = False
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.dxf"
            with self.assertRaises(OSError) as raised:
                exporter._write_output(str(path), {}, {}, {}, "solid")
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(
            self._message(raised.exception),
            EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
        )

    def test_nothing_to_export_still_returns_false_without_raising(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing" / "model.dxf"
            self.assertFalse(export_dxf([], path))


class DXFExporterReadOnlyTargetTests(unittest.TestCase):
    def test_a_read_only_target_names_the_denied_access(self):

        module = "ost_visualizer.presentation.visualization.exporters.dxf_exporter"
        with patch(module + ".ost_dxf.DXFWriter") as factory:
            exporter = DXFExporter(Mock(), Mock(), Mock())
        self.addCleanup(exporter.cleanup)
        factory.return_value.save.return_value = True
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.dxf"
            path.write_bytes(b"old")
            os.chmod(path, stat.S_IREAD)
            try:
                with self.assertRaises(PermissionError) as raised:
                    exporter._write_output(str(path), {}, {}, {}, "solid")
            finally:
                os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
            self.assertEqual(path.read_bytes(), b"old")
            self.assertEqual(list(Path(directory).iterdir()), [path])
        self.assertEqual(
            export_write_failure_message(raised.exception),
            EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON.format(
                reason=FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED
            ),
        )


class DXFExporterLayerNameTests(unittest.TestCase):
    def _layer_names(self, *conditions):
        exporter = DXFExporter(
            OSTCoordinateSystem(), ColorService(), TakeoffDomainService()
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.dxf"
            self.assertTrue(
                exporter.export(
                    {condition.uid: condition for condition in conditions},
                    [
                        Takeoff(condition.uid, condition.uid, position=[0.0, 0.0])
                        for condition in conditions
                    ],
                    str(path),
                    inactive_object_color="#123456",
                )
            )
            lines = path.read_text(encoding="utf-8").splitlines()
        pairs = list(zip(lines[::2], lines[1::2], strict=True))
        tables = pairs.index(("  2", "LAYER"))
        table_end = pairs.index(("  0", "ENDTAB"), tables)
        entities = pairs.index(("  2", "ENTITIES"))
        listed = [
            value for code, value in pairs[tables + 1 : table_end] if code == "  2"
        ]
        used = [value for code, value in pairs[entities:] if code == "  8"]
        self.assertEqual(listed[0], "0")
        self.assertEqual(listed[1:], list(dict.fromkeys(used)))
        return listed[1:]

    @staticmethod
    def _condition(uid, name, cdn_type="Walls"):
        return Condition(
            uid=uid,
            name=name,
            cdn_type_name=cdn_type,
            condition_type=Condition.TYPE_COUNT,
            width=2.0,
            depth=2.0,
            height=10.0,
        )

    def test_every_character_autocad_refuses_becomes_an_underscore(self):
        for mark in '<>/\\":;?*|,=`':
            with self.subTest(mark=mark):
                self.assertEqual(
                    self._layer_names(
                        self._condition("7", f"A{mark}B", f"T{mark}{mark}")
                    ),
                    ["T___A_B_7"],
                )

    def test_a_name_over_255_characters_is_shortened_before_its_id(self):
        for length, expected in (
            (247, "Walls_" + "W" * 247 + "_7"),
            (248, "Walls_" + "W" * 247 + "_7"),
            (300, "Walls_" + "W" * 247 + "_7"),
        ):
            with self.subTest(length=length):
                self.assertEqual(
                    self._layer_names(self._condition("7", "W" * length)), [expected]
                )

    def test_long_names_stay_different_by_their_whole_id(self):
        start = "Walls_" + "W" * 240
        self.assertEqual(
            self._layer_names(
                *(self._condition(uid, "W" * 300) for uid in ("12345678", "12345679"))
            ),
            [f"{start}_12345678", f"{start}_12345679"],
        )

    def test_names_that_become_equal_are_numbered(self):
        start = "Walls_" + "W" * 240 + "_12345678"
        for names, expected in (
            (
                ("H=1", "H`1", "h_1"),
                [
                    "Walls_H_1_12345678",
                    "Walls_H_1_12345678_2",
                    "Walls_h_1_12345678_3",
                ],
            ),
            (("W" * 300, "W" * 301), [start, start[:253] + "_2"]),
        ):
            with self.subTest(names=names):
                conditions = [
                    self._condition(f"12345678{number}", name)
                    for number, name in enumerate(names)
                ]
                self.assertEqual(self._layer_names(*conditions), expected)


class DXFExporterPathTests(unittest.TestCase):
    def test_the_file_gets_the_chosen_name_in_the_chosen_folder(self):
        for folder, name in (
            ("plain", "model.dxf"),
            ("plain", "\u00c1rea.dxf"),
            ("Jos\u00e9", "model.dxf"),
            ("\u56fe\u7eb8", "Slab \u2265 6.dxf"),
        ):
            with (
                self.subTest(folder=folder, name=name),
                tempfile.TemporaryDirectory() as directory,
            ):
                path = Path(directory) / folder / name
                path.parent.mkdir()
                self.assertTrue(export_dxf(same_type_negative_takeoffs(), path))
                self.assertEqual(list(path.parent.iterdir()), [path])
                self.assertEqual(dxf_x_span(path), SAME_TYPE_CUT_SPAN)


_DXFWriter = ost_dxf.DXFWriter


class _HalfWriter:
    """The native writer, with a part of the file it writes locked."""

    def __init__(self):
        self._writer = _DXFWriter()

    def __getattr__(self, name):
        return getattr(self._writer, name)

    def save(self, path):
        with open(path, "a+b") as holder:
            holder.seek(2048)
            msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1024)
            try:
                return self._writer.save(path)
            finally:
                holder.seek(2048)
                msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1024)


class DXFExporterSaveFailureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(
            self.enterContext(tempfile.TemporaryDirectory()), "Jos\u00e9"
        )
        self.folder.mkdir()

    def _assert_old_file_kept(self, export):
        for name in ("model.dxf", "\u00c1rea \u2265 6.dxf"):
            path = self.folder / name
            path.write_bytes(b"old\r\n")
            with self.subTest(name=name):
                export(path)
                self.assertEqual(path.read_bytes(), b"old\r\n")
                self.assertEqual(list(self.folder.iterdir()), [path])
            path.unlink()

    def _half_writer(self):
        return patch(
            "ost_visualizer.presentation.visualization.exporters.dxf_exporter."
            "ost_dxf.DXFWriter",
            _HalfWriter,
        )

    def _assert_write_failure(self, path, reason=None):
        with self.assertRaises(OSError) as raised:
            export_dxf(same_type_negative_takeoffs(), path)
        self.assertEqual(
            export_write_failure_message(raised.exception),
            EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON.format(
                reason=reason
            )
            if reason
            else EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
        )

    def test_a_write_that_stops_half_way_keeps_the_old_file(self):
        def export(path):
            with self._half_writer():
                self._assert_write_failure(path)

        self._assert_old_file_kept(export)

    def test_a_write_that_stops_half_way_leaves_no_new_file(self):
        with self._half_writer():
            self._assert_write_failure(self.folder / "model.dxf")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_an_exception_in_the_middle_keeps_the_old_file(self):
        def save(_writer, path):
            Path(path).write_bytes(b"half")
            raise MemoryError

        def export(path):
            with (
                patch.object(_HalfWriter, "save", save),
                self._half_writer(),
                self.assertRaises(MemoryError),
            ):
                export_dxf(same_type_negative_takeoffs(), path)

        self._assert_old_file_kept(export)

    def test_a_folder_that_refuses_new_files_keeps_the_old_file(self):
        def export(path):
            with no_new_files(self, self.folder):
                self._assert_write_failure(
                    path, FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED
                )

        self._assert_old_file_kept(export)

    def test_a_chosen_file_that_another_program_holds_is_kept(self):
        def export(path):
            with open(path, "rb"):
                self._assert_write_failure(
                    path, FILE_ERROR_REASONS_MESSAGE_ACCESS_TO_THE_FILE_WAS_DENIED
                )

        self._assert_old_file_kept(export)

    def test_a_finished_export_replaces_the_old_file(self):
        path = self.folder / "\u00c1rea.dxf"
        path.write_bytes(b"old")
        self.assertTrue(export_dxf(same_type_negative_takeoffs(), path))
        self.assertEqual(dxf_x_span(path), SAME_TYPE_CUT_SPAN)
        self.assertEqual(list(self.folder.iterdir()), [path])
