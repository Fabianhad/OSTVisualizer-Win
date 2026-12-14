from PySide6 import QtWidgets

import tests.integration.placement.test_annotation_keyboard as qt_fixtures
from tests.helpers.annotation_geometry import ANNOTATION_POSITIONS


class _PlanFixture:
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def make_view(self, detached=False):
        fixture = qt_fixtures.AnnotationPlacementKeyboardTests()
        fixture.app = self.app
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture.make_view(detached=detached)


class AnnotationFamilyGeometry:
    POSITIONS = ANNOTATION_POSITIONS
