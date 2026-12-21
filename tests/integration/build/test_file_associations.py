from __future__ import annotations

import json
import unittest

from ost_visualizer.application.dtos.file_import_args import (
    PROJECT_IMPORT_EXTENSION_OSP,
    PROJECT_IMPORT_EXTENSION_OST,
)
from ost_visualizer.infrastructure.windows.file_associations import (
    ASSOCIATIONS,
)
from tests.helpers.startup_import import (
    OSP_PROG_ID as _startup_import_OSP_PROG_ID,
    OST_PROG_ID as _startup_import_OST_PROG_ID,
    REPO_MSI_CONFIG as _startup_import_REPO_MSI_CONFIG,
)


class InstalledFileAssociationTests(unittest.TestCase):
    def test_msi_config_contains_installed_file_associations(self):
        config = json.loads(_startup_import_REPO_MSI_CONFIG.read_text(encoding="utf-8"))
        entries = {
            (entry["root"], entry["key"], entry.get("name")): entry
            for entry in config["registry_entries"]
        }
        self.assertEqual(
            entries[
                ("HKMU", f"Software\\Classes\\{PROJECT_IMPORT_EXTENSION_OST}", None)
            ]["value"],
            _startup_import_OST_PROG_ID,
        )
        self.assertEqual(
            entries[
                ("HKMU", f"Software\\Classes\\{PROJECT_IMPORT_EXTENSION_OSP}", None)
            ]["value"],
            _startup_import_OSP_PROG_ID,
        )
        self.assertEqual(
            entries[
                (
                    "HKMU",
                    f"Software\\Classes\\{_startup_import_OST_PROG_ID}\\shell\\open\\command",
                    None,
                )
            ]["value"],
            '"[INSTALLDIR]Visualizer.exe" "%1"',
        )
        self.assertEqual(
            entries[
                (
                    "HKMU",
                    f"Software\\Classes\\{_startup_import_OSP_PROG_ID}\\shell\\open\\command",
                    None,
                )
            ]["value"],
            '"[INSTALLDIR]Visualizer.exe" "%1"',
        )
        # The installer registers the same class descriptions the runtime
        # registrar would write for each ProgID.
        for extension in (PROJECT_IMPORT_EXTENSION_OST, PROJECT_IMPORT_EXTENSION_OSP):
            prog_id, description = ASSOCIATIONS[extension]
            self.assertEqual(
                entries[("HKMU", f"Software\\Classes\\{prog_id}", None)]["value"],
                description,
            )
