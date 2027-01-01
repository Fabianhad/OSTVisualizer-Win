import contextlib
import copy
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from unittest.mock import patch

from ost_visualizer.application.dtos.application_info import APPLICATION_VERSION
from ost_visualizer.application.dtos.file_import_args import (
    PROJECT_IMPORT_EXTENSION_OSP,
    PROJECT_IMPORT_EXTENSION_OST,
)
from ost_visualizer.infrastructure.windows.file_associations import ASSOCIATIONS
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.helpers.msi_authoring import (
    WIX,
    enter_execute,
    evaluate,
    parse_source,
    press,
    publishes,
    refusals,
    run_set_properties,
)
from tests.paths import REPO_ROOT
from tools import build_msi
from tools.executables import powershell_executable

PROGRAM_FILES = "C:\\Program Files\\"
LOCAL_APP_DATA = "C:\\Users\\someone\\AppData\\Local\\"
MACHINE_DEFAULT = "C:\\Program Files\\OST Visualizer\\"
USER_DEFAULT = "C:\\Users\\someone\\AppData\\Local\\Programs\\OST Visualizer\\"
STAGED_FILES = (
    "Visualizer.exe",
    "ostv-mcp.exe",
    "PySide6/Qt6Core.dll",
    "ost_visualizer/resources/icon.ico",
)
GENERATOR_FILES = (
    "build-msi.ps1",
    "installer/License.rtf",
    "ost_visualizer/application/dtos/application_info.py",
    "tools/build_msi.py",
    "tools/console.py",
    "tools/errors.py",
    "tools/executables.py",
)
WIX_STAND_IN = """@echo off
echo package.wxs(1) : warning WIX1008
:next
if "%~1"=="-out" goto write
shift
goto next
:write
type nul > "%~2"
"""
RUN_BUILD_SCRIPT = (
    "$Before = [Console]::OutputEncoding.CodePage; .\\build-msi.ps1; "
    "if ([Console]::OutputEncoding.CodePage -ne $Before) { exit 9 }"
)
FEATURE_TREE_DIALOGS = ("CustomizeDlg", "FeaturesDlg", "SetupTypeDlg")


def _stage(root: Path) -> Path:
    staging = root / "staging"
    for relative in STAGED_FILES:
        path = staging / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(relative.encode("utf-8"))
    return staging


def _ui_start(**properties) -> dict:
    state = {
        "ALLUSERS": "1",
        "ProgramFiles64Folder": PROGRAM_FILES,
        "%ProgramW6432": PROGRAM_FILES.rstrip("\\"),
        "LocalAppDataFolder": LOCAL_APP_DATA,
        "WixAppFolder": "WixPerMachineFolder",
        "WIXUI_INSTALLDIR": "INSTALLDIR",
        "INSTALLDIR": MACHINE_DEFAULT,
        "LicenseAccepted": "1",
    }
    state.update(properties)
    return state


class _GeneratedPackage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        cls.staging = _stage(Path(cls.folder.name))
        cls.config = build_msi.load_config()
        cls.source, cls.localization = build_msi.generate_package(
            cls.config,
            cls.staging,
            license_file=REPO_ROOT / "installer" / cls.config["license_file"],
            version="9.8.7",
        )
        cls.root = parse_source(cls.source)
        cls.package = cls.root.find(f"{WIX}Package")

    def elements(self, tag):
        return list(self.root.iter(f"{WIX}{tag}"))

    def walk(self, properties, *steps):
        """Press each (dialog, control) in turn; return the dialogs opened."""
        opened = []
        for dialog, control in steps:
            opened.append(press(self.root, dialog, control, properties))
        return opened


class InstallerConfigTests(unittest.TestCase):
    def test_every_registry_entry_follows_the_install_scope(self):
        config = json.loads(
            (REPO_ROOT / "installer" / "ostvisualizer.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            {entry["root"] for entry in config["registry_entries"]}, {"HKMU"}
        )

    def test_a_machine_only_registry_root_is_refused(self):
        config = json.loads(build_msi.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        config["registry_entries"][0]["root"] = "HKLM"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path = Path(folder) / "ostvisualizer.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must use HKMU"):
                build_msi.load_config(path)

    def test_the_license_shown_by_the_installer_is_checked_in(self):
        config = build_msi.load_config()
        license_file = REPO_ROOT / "installer" / config["license_file"]
        self.assertTrue(license_file.read_bytes().startswith(b"{\\rtf1"))


class FeatureAndDialogTests(_GeneratedPackage):
    def test_everything_installs_as_one_feature_that_cannot_be_left_out(self):
        features = self.elements("Feature")
        self.assertEqual(len(features), 1)
        feature = features[0]
        self.assertEqual(feature.get("AllowAbsent"), "no")
        self.assertEqual(feature.get("AllowAdvertise"), "no")
        self.assertEqual(feature.get("Display"), "hidden")
        referenced = {ref.get("Id") for ref in feature.iter(f"{WIX}ComponentRef")}
        grouped = {
            ref.get("Id")
            for group in self.elements("ComponentGroup")
            for ref in group.iter(f"{WIX}ComponentRef")
        }
        components = {component.get("Id") for component in self.elements("Component")}
        self.assertEqual(components, referenced | grouped)
        self.assertEqual(
            [ref.get("Id") for ref in feature.iter(f"{WIX}ComponentGroupRef")],
            ["OstvApplicationFiles"],
        )

    def test_no_feature_tree_dialog_or_dialog_set_is_used(self):
        for name in (*FEATURE_TREE_DIALOGS, "WixUI_FeatureTree", "WixUI_Mondo"):
            self.assertNotIn(name, self.source)
        self.assertEqual(self.elements("WixUI"), [])
        self.assertEqual(
            [ref.get("Id") for ref in self.elements("UIRef")], ["WixUI_Common"]
        )

    def test_every_dialog_a_button_opens_is_part_of_the_installer(self):
        referenced = {
            element.get("Id")
            for tag in ("DialogRef", "Dialog")
            for element in self.elements(tag)
        }
        for row in publishes(self.root):
            self.assertIn(row["Dialog"], referenced, row)
            if row.get("Event") in ("NewDialog", "SpawnDialog"):
                self.assertIn(row["Value"], referenced, row)
                self.assertNotIn(row["Value"], FEATURE_TREE_DIALOGS, row)

    def test_a_fresh_install_asks_for_the_scope_then_the_folder(self):
        state = _ui_start()
        opened = self.walk(
            state,
            ("WelcomeDlg", "Next"),
            ("LicenseAgreementDlg", "Next"),
            ("OstvInstallScopeDlg", "Next"),
            ("InstallDirDlg", "Next"),
        )
        self.assertEqual(
            opened,
            [
                "LicenseAgreementDlg",
                "OstvInstallScopeDlg",
                "InstallDirDlg",
                "VerifyReadyDlg",
            ],
        )
        back = self.walk(
            state,
            ("VerifyReadyDlg", "Back"),
            ("InstallDirDlg", "Back"),
            ("OstvInstallScopeDlg", "Back"),
            ("LicenseAgreementDlg", "Back"),
        )
        self.assertEqual(
            back,
            [
                "InstallDirDlg",
                "OstvInstallScopeDlg",
                "LicenseAgreementDlg",
                "WelcomeDlg",
            ],
        )

    def test_the_license_must_be_accepted_before_going_on(self):
        state = _ui_start(LicenseAccepted="")
        self.assertIsNone(press(self.root, "LicenseAgreementDlg", "Next", state))

    def test_the_folder_page_browses_and_checks_the_install_folder(self):
        events = {
            (row["Dialog"], row["Control"], row.get("Event") or row.get("Property"))
            for row in publishes(self.root)
        }
        for event in (
            ("InstallDirDlg", "Next", "CheckTargetPath"),
            ("InstallDirDlg", "Next", "SetTargetPath"),
            ("InstallDirDlg", "ChangeFolder", "_BrowseProperty"),
            ("InstallDirDlg", "ChangeFolder", "SpawnDialog"),
            ("BrowseDlg", "OK", "SetTargetPath"),
            ("BrowseDlg", "OK", "EndDialog"),
        ):
            self.assertIn(event, events)

    def test_repair_and_remove_skip_the_install_pages(self):
        state = _ui_start(Installed="1")
        self.assertEqual(
            self.walk(
                state,
                ("MaintenanceWelcomeDlg", "Next"),
                ("MaintenanceTypeDlg", "RepairButton"),
                ("VerifyReadyDlg", "Back"),
                ("MaintenanceTypeDlg", "RemoveButton"),
            ),
            [
                "MaintenanceTypeDlg",
                "VerifyReadyDlg",
                "MaintenanceTypeDlg",
                "VerifyReadyDlg",
            ],
        )
        properties = {
            element.get("Id"): element.get("Value")
            for element in self.elements("Property")
        }
        self.assertEqual(properties["ARPNOMODIFY"], "1")


class ScopeChoiceTests(_GeneratedPackage):
    def _choose(self, **properties):
        state = _ui_start(**properties)
        self.walk(
            state,
            ("WelcomeDlg", "Next"),
            ("LicenseAgreementDlg", "Next"),
            ("OstvInstallScopeDlg", "Next"),
        )
        return state

    def test_all_users_installs_to_program_files_with_elevation(self):
        state = self._choose(WixAppFolder="WixPerMachineFolder")
        self.assertEqual(state.get("ALLUSERS"), "1")
        self.assertNotIn("MSIINSTALLPERUSER", state)
        self.assertEqual(state["INSTALLDIR"], MACHINE_DEFAULT)
        self.assertFalse(evaluate(build_msi.PER_USER_CONDITION, state))

    def test_only_for_me_installs_to_local_programs_without_elevation(self):
        state = self._choose(WixAppFolder="WixPerUserFolder")
        self.assertNotIn("ALLUSERS", state)
        self.assertEqual(state["INSTALLDIR"], USER_DEFAULT)
        self.assertTrue(evaluate(build_msi.PER_USER_CONDITION, state))

    def test_only_for_me_starts_the_install_with_the_values_that_need_no_approval(self):
        state = enter_execute(self.root, self._choose(WixAppFolder="WixPerUserFolder"))
        self.assertEqual((state["ALLUSERS"], state["MSIINSTALLPERUSER"]), ("2", "1"))
        self.assertTrue(evaluate(build_msi.PER_USER_CONDITION, state))
        self.assertEqual(refusals(self.root, run_set_properties(self.root, state)), [])
        self.assertEqual(state["INSTALLDIR"], USER_DEFAULT)

    def test_all_users_starts_the_install_for_the_computer(self):
        for before in ({}, {"MSIINSTALLPERUSER": "1", "ALLUSERS": "2"}):
            with self.subTest(before=before):
                state = enter_execute(
                    self.root,
                    self._choose(WixAppFolder="WixPerMachineFolder", **before),
                )
                self.assertEqual(state["ALLUSERS"], "1")
                self.assertNotIn("MSIINSTALLPERUSER", state)

    def test_the_choice_does_not_depend_on_the_rights_of_the_user(self):
        for privileged in ("", "1"):
            with self.subTest(privileged=privileged):
                state = self._choose(
                    Privileged=privileged, WixAppFolder="WixPerMachineFolder"
                )
                self.assertEqual(state["ALLUSERS"], "1")
                self.assertEqual(state["INSTALLDIR"], MACHINE_DEFAULT)
        self.assertNotIn("Privileged", self.source)

    def test_the_all_users_folder_is_right_when_setup_started_for_one_user(self):
        state = self._choose(
            WixAppFolder="WixPerMachineFolder",
            ProgramFiles64Folder=LOCAL_APP_DATA + "Programs\\",
        )
        self.assertEqual(state["INSTALLDIR"], MACHINE_DEFAULT)

    def test_changing_the_choice_on_the_way_back_changes_the_folder(self):
        state = self._choose(WixAppFolder="WixPerUserFolder")
        self.walk(state, ("InstallDirDlg", "Back"))
        state["WixAppFolder"] = "WixPerMachineFolder"
        self.walk(state, ("OstvInstallScopeDlg", "Next"))
        self.assertEqual(state["ALLUSERS"], "1")
        self.assertEqual(state["INSTALLDIR"], MACHINE_DEFAULT)

    def test_the_scope_page_offers_all_users_and_only_for_me(self):
        strings = {
            element.get("Id"): element.get("Value")
            for element in parse_source(self.localization)
        }
        self.assertEqual(set(strings), set(build_msi.SCOPE_STRINGS))
        self.assertIn(
            "Anyone who uses this &computer (all users)",
            strings["InstallScopeDlgPerMachine"],
        )
        self.assertIn("Only for &me (current user)", strings["InstallScopeDlgPerUser"])
        dialogs = [dialog.get("Id") for dialog in self.elements("Dialog")]
        self.assertEqual(dialogs, ["OstvInstallScopeDlg"])
        self.assertEqual(
            [
                (button.get("Value"), button.get("Text"))
                for button in self.elements("RadioButton")
            ],
            [
                ("WixPerUserFolder", "!(loc.InstallScopeDlgPerUser)"),
                ("WixPerMachineFolder", "!(loc.InstallScopeDlgPerMachine)"),
            ],
        )

    def test_the_silent_default_is_all_users(self):
        self.assertEqual(self.package.get("Scope"), "perMachine")
        properties = {element.get("Id") for element in self.elements("Property")}
        self.assertNotIn("MSIINSTALLPERUSER", properties)
        self.assertNotIn("ALLUSERS", properties)
        self.assertFalse(evaluate(build_msi.PER_USER_CONDITION, {"ALLUSERS": "1"}))

    def test_the_documented_silent_per_user_switches_install_for_one_user(self):
        for properties in (
            {"ALLUSERS": "2", "MSIINSTALLPERUSER": "1"},
            {},
        ):
            with self.subTest(properties=properties):
                self.assertTrue(evaluate(build_msi.PER_USER_CONDITION, properties))
        self.assertFalse(evaluate(build_msi.PER_USER_CONDITION, {"ALLUSERS": "2"}))


class ExistingInstallTests(_GeneratedPackage):
    def _upgrade_from_ui(self, **found):
        state = _ui_start(**found)
        opened = self.walk(
            state, ("WelcomeDlg", "Next"), ("LicenseAgreementDlg", "Next")
        )
        return state, opened

    def test_an_upgrade_of_an_all_users_install_keeps_its_scope_and_folder(self):
        state, opened = self._upgrade_from_ui(
            OSTV_MACHINE_INSTALLDIR="D:\\Apps\\OST Visualizer\\",
            OSTV_MACHINE_CLASSES='"x" "%1"',
        )
        self.assertEqual(opened, ["LicenseAgreementDlg", "VerifyReadyDlg"])
        self.assertEqual(state["ALLUSERS"], "1")
        self.assertEqual(state["INSTALLDIR"], "D:\\Apps\\OST Visualizer\\")
        self.assertEqual(
            press(self.root, "VerifyReadyDlg", "Back", state), "LicenseAgreementDlg"
        )

    def test_an_upgrade_of_a_version_before_the_scope_choice_stays_for_all_users(self):
        state, opened = self._upgrade_from_ui(OSTV_MACHINE_CLASSES='"x" "%1"')
        self.assertEqual(opened[-1], "VerifyReadyDlg")
        self.assertEqual(state["ALLUSERS"], "1")
        self.assertEqual(state["INSTALLDIR"], MACHINE_DEFAULT)

    def test_an_upgrade_of_a_per_user_install_keeps_its_scope_and_folder(self):
        folder = "E:\\Mine\\OST Visualizer\\"
        state, opened = self._upgrade_from_ui(OSTV_USER_INSTALLDIR=folder)
        self.assertEqual(opened[-1], "VerifyReadyDlg")
        self.assertNotIn("ALLUSERS", state)
        self.assertEqual(state["INSTALLDIR"], folder)
        self.assertTrue(evaluate(build_msi.PER_USER_CONDITION, state))
        enter_execute(self.root, state)
        self.assertEqual((state["ALLUSERS"], state["MSIINSTALLPERUSER"]), ("2", "1"))
        self.assertEqual(refusals(self.root, run_set_properties(self.root, state)), [])

    def test_older_versions_are_looked_for_only_once_the_scope_is_known(self):
        interface = self.root.find(f".//{WIX}InstallUISequence")
        suppressed = interface.findall(f"{WIX}FindRelatedProducts")
        self.assertEqual([entry.get("Suppress") for entry in suppressed], ["yes"])
        execute = self.root.find(f".//{WIX}InstallExecuteSequence")
        self.assertEqual(execute.findall(f"{WIX}FindRelatedProducts"), [])

    def test_both_scopes_installed_is_refused_as_soon_as_setup_starts(self):
        state = {
            "OSTV_USER_INSTALLDIR": USER_DEFAULT,
            "OSTV_MACHINE_INSTALLDIR": MACHINE_DEFAULT,
            "ALLUSERS": "1",
        }
        run_set_properties(self.root, state, sequence="ui")
        texts = self.config["texts"]
        self.assertEqual(
            refusals(self.root, state, table="InstallUISequence"),
            [texts["installed_for_both_scopes"]],
        )


class SilentInstallTests(_GeneratedPackage):
    def _execute(self, **properties):
        state = {"LocalAppDataFolder": LOCAL_APP_DATA, **properties}
        run_set_properties(self.root, state)
        return state, refusals(self.root, state)

    def test_a_silent_per_user_install_goes_to_local_programs(self):
        state, refused = self._execute(ALLUSERS="2", MSIINSTALLPERUSER="1")
        self.assertEqual(refused, [])
        self.assertEqual(state["INSTALLDIR"], USER_DEFAULT)
        self.assertEqual(state["OstvPerUser"], "1")

    def test_a_silent_all_users_install_keeps_the_program_files_default(self):
        state, refused = self._execute(ALLUSERS="1")
        self.assertEqual(refused, [])
        self.assertNotIn("INSTALLDIR", state)
        self.assertNotIn("OstvPerUser", state)

    def test_a_silent_upgrade_keeps_the_existing_folder(self):
        state, refused = self._execute(
            ALLUSERS="1", OSTV_MACHINE_INSTALLDIR="D:\\Apps\\OST Visualizer\\"
        )
        self.assertEqual(refused, [])
        self.assertEqual(state["INSTALLDIR"], "D:\\Apps\\OST Visualizer\\")
        state, refused = self._execute(
            ALLUSERS="2", MSIINSTALLPERUSER="1", OSTV_USER_INSTALLDIR="E:\\Mine\\"
        )
        self.assertEqual(refused, [])
        self.assertEqual(state["INSTALLDIR"], "E:\\Mine\\")

    def test_a_folder_given_on_the_command_line_wins(self):
        state, _refused = self._execute(
            ALLUSERS="2",
            MSIINSTALLPERUSER="1",
            INSTALLDIR="F:\\Chosen\\",
            OSTV_USER_INSTALLDIR="E:\\Mine\\",
        )
        self.assertEqual(state["INSTALLDIR"], "F:\\Chosen\\")

    def test_a_per_user_install_beside_an_all_users_install_is_refused(self):
        texts = self.config["texts"]
        for found in (
            {"OSTV_MACHINE_INSTALLDIR": MACHINE_DEFAULT},
            {"OSTV_MACHINE_CLASSES": '"x" "%1"'},
        ):
            with self.subTest(found=found):
                _state, refused = self._execute(
                    ALLUSERS="2", MSIINSTALLPERUSER="1", **found
                )
                self.assertEqual(refused, [texts["installed_for_all_users"]])

    def test_an_all_users_install_beside_a_per_user_install_is_refused(self):
        _state, refused = self._execute(ALLUSERS="1", OSTV_USER_INSTALLDIR=USER_DEFAULT)
        self.assertEqual(refused, [self.config["texts"]["installed_for_current_user"]])

    def test_repair_and_uninstall_are_never_refused(self):
        _state, refused = self._execute(
            Installed="1",
            ALLUSERS="1",
            OSTV_USER_INSTALLDIR=USER_DEFAULT,
            OSTV_MACHINE_INSTALLDIR=MACHINE_DEFAULT,
        )
        self.assertEqual(refused, [])

    def test_the_refusals_name_the_way_out(self):
        texts = self.config["texts"]
        self.assertIn(
            "ALLUSERS=2 MSIINSTALLPERUSER=1", texts["installed_for_current_user"]
        )
        for key in (
            "installed_for_both_scopes",
            "installed_for_all_users",
            "installed_for_current_user",
        ):
            self.assertIn("Settings > Apps", texts[key])


class ScopeFollowingContentTests(_GeneratedPackage):
    def test_every_registry_value_is_written_where_the_scope_says(self):
        roots = {
            value.get("Root") or parent.get("Root")
            for parent in self.root.iter()
            for value in parent
            if value.tag == f"{WIX}RegistryValue"
        }
        self.assertEqual(roots, {"HKMU"})

    def test_the_install_folder_is_remembered_for_upgrades_in_both_scopes(self):
        marker = next(
            component
            for component in self.elements("Component")
            if component.get("Id") == "OstvInstallMarker"
        )
        value = marker.find(f"{WIX}RegistryValue")
        self.assertEqual(
            (
                value.get("Root"),
                value.get("Key"),
                value.get("Name"),
                value.get("Value"),
            ),
            ("HKMU", "Software\\OST Visualizer", "InstallDir", "[INSTALLDIR]"),
        )
        searches = {
            prop.get("Id"): prop.find(f"{WIX}RegistrySearch")
            for prop in self.elements("Property")
            if prop.find(f"{WIX}RegistrySearch") is not None
        }
        self.assertEqual(searches["OSTV_MACHINE_INSTALLDIR"].get("Root"), "HKLM")
        self.assertEqual(searches["OSTV_USER_INSTALLDIR"].get("Root"), "HKCU")
        for name in ("OSTV_MACHINE_INSTALLDIR", "OSTV_USER_INSTALLDIR"):
            self.assertEqual(searches[name].get("Key"), "Software\\OST Visualizer")
            self.assertEqual(searches[name].get("Bitness"), "always64")
        self.assertEqual(
            searches["OSTV_MACHINE_CLASSES"].get("Key"),
            f"Software\\Classes\\{ASSOCIATIONS[PROJECT_IMPORT_EXTENSION_OST][0]}\\shell\\open\\command",
        )
        secure = {
            prop.get("Id")
            for prop in self.elements("Property")
            if prop.get("Secure") == "yes"
        }
        self.assertTrue(
            {
                "INSTALLDIR",
                "OSTV_MACHINE_INSTALLDIR",
                "OSTV_USER_INSTALLDIR",
                "OSTV_MACHINE_CLASSES",
            }
            <= secure
        )

    def test_the_file_associations_are_registered_for_the_chosen_scope(self):
        association = next(
            component
            for component in self.elements("Component")
            if component.get("Id") == "OstvFileAssociations"
        )
        entries = {
            (key.get("Key"), value.get("Name")): value.get("Value")
            for key in association.iter(f"{WIX}RegistryKey")
            for value in key.iter(f"{WIX}RegistryValue")
        }
        for extension in (PROJECT_IMPORT_EXTENSION_OST, PROJECT_IMPORT_EXTENSION_OSP):
            prog_id, description = ASSOCIATIONS[extension]
            self.assertEqual(
                entries[(f"Software\\Classes\\{extension}", None)], prog_id
            )
            self.assertEqual(
                entries[(f"Software\\Classes\\{prog_id}", None)], description
            )
            self.assertEqual(
                entries[(f"Software\\Classes\\{prog_id}\\shell\\open\\command", None)],
                '"[INSTALLDIR]Visualizer.exe" "%1"',
            )
            self.assertEqual(
                entries[
                    (f"Software\\Classes\\{prog_id}\\Application", "ApplicationName")
                ],
                "OST Visualizer",
            )
            self.assertEqual(
                entries[(f"Software\\Classes\\{prog_id}\\DefaultIcon", None)],
                "[INSTALLDIR]Visualizer.exe,0",
            )
        key_paths = [
            value
            for value in association.iter(f"{WIX}RegistryValue")
            if value.get("KeyPath")
        ]
        self.assertEqual(len(key_paths), 1)

    def test_the_shortcuts_land_in_the_start_menu_and_desktop_of_the_scope(self):
        shortcuts = {}
        for standard in self.elements("StandardDirectory"):
            for shortcut in standard.iter(f"{WIX}Shortcut"):
                shortcuts[standard.get("Id")] = shortcut
        self.assertEqual(set(shortcuts), {"ProgramMenuFolder", "DesktopFolder"})
        for shortcut in shortcuts.values():
            self.assertEqual(shortcut.get("Target"), "[INSTALLDIR]Visualizer.exe")
            self.assertEqual(shortcut.get("WorkingDirectory"), "INSTALLDIR")
            self.assertEqual(shortcut.get("Name"), "OST Visualizer")

    def test_the_path_entry_is_system_wide_only_for_all_users(self):
        entries = {
            component.get("Condition"): component.find(f"{WIX}Environment")
            for component in self.elements("Component")
            if component.find(f"{WIX}Environment") is not None
        }
        self.assertEqual(set(entries), {"NOT OstvPerUser", "OstvPerUser"})
        self.assertEqual(entries["NOT OstvPerUser"].get("System"), "yes")
        self.assertEqual(entries["OstvPerUser"].get("System"), "no")
        for environment in entries.values():
            self.assertEqual(
                (
                    environment.get("Name"),
                    environment.get("Part"),
                    environment.get("Value"),
                ),
                ("PATH", "last", "[INSTALLDIR]"),
            )

    def test_the_install_folder_defaults_under_program_files(self):
        program_files = next(
            standard
            for standard in self.elements("StandardDirectory")
            if standard.get("Id") == "ProgramFiles64Folder"
        )
        install_dir = program_files.find(f"{WIX}Directory")
        self.assertEqual(
            (install_dir.get("Id"), install_dir.get("Name")),
            ("INSTALLDIR", "OST Visualizer"),
        )

    def test_every_staged_file_is_installed_once_in_its_folder(self):
        sources = sorted(
            Path(element.get("Source")).relative_to(self.staging.resolve()).as_posix()
            for element in self.elements("File")
        )
        self.assertEqual(sources, sorted(STAGED_FILES))
        for component in self.elements("Component"):
            self.assertLessEqual(len(component.findall(f"{WIX}File")), 1)

    def test_upgrades_replace_older_and_same_versions_and_refuse_downgrades(self):
        upgrade = self.package.find(f"{WIX}MajorUpgrade")
        self.assertEqual(
            dict(upgrade.attrib),
            {
                "AllowSameVersionUpgrades": "yes",
                "DowngradeErrorMessage": "A newer version of OST Visualizer is already installed.",
                "Schedule": "afterInstallInitialize",
            },
        )
        self.assertEqual(self.package.get("UpgradeCode"), self.config["upgrade_guid"])
        self.assertEqual(self.package.get("Version"), "9.8.7")


class GeneratorOutputTests(unittest.TestCase):
    def test_the_generated_source_is_the_same_on_every_run(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            staging = _stage(Path(folder))
            config = build_msi.load_config()
            license_file = REPO_ROOT / "installer" / config["license_file"]
            first = build_msi.generate_package(
                config, staging, license_file=license_file
            )
            second = build_msi.generate_package(
                copy.deepcopy(config), staging, license_file=license_file
            )
        self.assertEqual(first, second)

    def test_a_staging_folder_without_the_app_is_refused(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            staging = _stage(Path(folder))
            (staging / "Visualizer.exe").unlink()
            with self.assertRaisesRegex(ValueError, "no main executable"):
                build_msi.generate_package(
                    build_msi.load_config(),
                    staging,
                    license_file=Path(folder) / "l.rtf",
                )

    def test_a_default_registry_value_has_no_name_and_a_named_one_keeps_it(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            source, _localization = build_msi.generate_package(
                build_msi.load_config(),
                _stage(Path(folder)),
                license_file=Path(folder) / "l.rtf",
            )
        root = parse_source(source)
        values = {
            key.get("Key"): key.find(f"{WIX}RegistryValue")
            for key in root.iter(f"{WIX}RegistryKey")
        }
        self.assertNotIn(
            "Name", values[f"Software\\Classes\\{PROJECT_IMPORT_EXTENSION_OST}"].attrib
        )
        prog_id = ASSOCIATIONS[PROJECT_IMPORT_EXTENSION_OST][0]
        self.assertEqual(
            values[f"Software\\Classes\\{prog_id}\\Application"].get("Name"),
            "ApplicationName",
        )

    def test_the_file_name_says_product_version_and_architecture(self):
        config = build_msi.load_config()
        self.assertEqual(
            build_msi.package_name(config),
            f"OSTVisualizer-v{config['version']}-windows-x64.msi",
        )
        for version in ("1.2", "1.2.3", "1.2.3.4"):
            for architecture in ("x64", "arm64"):
                with self.subTest(version=version, architecture=architecture):
                    name = build_msi.package_name(config, version, architecture)
                    self.assertEqual(
                        name, f"OSTVisualizer-v{version}-windows-{architecture}.msi"
                    )
                    self.assertNotIn(config["name_base"], name)

    def test_the_file_name_follows_the_product_name_without_unsafe_characters(self):
        for product, expected in (
            ("Other Product", "OtherProduct"),
            ("  Plan   Viewer\tPro ", "PlanViewerPro"),
            ('A<B>C:D"E/F\\G|H?I*J', "ABCDEFGHIJ"),
            ("Plan & Viewer (Pro)!", "PlanViewerPro"),
            ("Plan-Viewer_2.0", "Plan-Viewer_2.0"),
            ("..-Plan Viewer-..", "PlanViewer"),
            ("Pl\u00e4ne 3D", "Pl\u00e4ne3D"),
        ):
            with self.subTest(product=product):
                config = {**build_msi.load_config(), "product_name": product}
                self.assertEqual(
                    build_msi.package_name(config, "1.2.3"),
                    f"{expected}-v1.2.3-windows-x64.msi",
                )

    def test_a_product_name_or_architecture_without_a_file_name_is_refused(self):
        config = build_msi.load_config()
        for product in ("", "   ", "?*:", "-._"):
            with self.subTest(product=product), self.assertRaises(ValueError):
                build_msi.package_name({**config, "product_name": product}, "1.2.3")
        for architecture in ("", "64", "x86", "X64", "ARM64"):
            with (
                self.subTest(architecture=architecture),
                self.assertRaises(ValueError),
            ):
                build_msi.package_name(config, "1.2.3", architecture)

    def test_wix_builds_for_the_architecture_in_the_file_name(self):
        for architecture in ("x64", "arm64"):
            with (
                self.subTest(architecture=architecture),
                tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder,
                patch.object(build_msi, "TARGET_ARCHITECTURE", architecture),
                patch.object(build_msi.subprocess, "run") as run,
            ):
                output = build_msi.build(
                    _stage(Path(folder)),
                    Path(folder) / "out",
                    version="1.2.3",
                    wix="wix.exe",
                )
                arguments = run.call_args.args[0]
                self.assertEqual(arguments[arguments.index("-arch") + 1], architecture)
                self.assertEqual(arguments[arguments.index("-out") + 1], str(output))
                self.assertEqual(
                    output.name, f"OSTVisualizer-v1.2.3-windows-{architecture}.msi"
                )

    def test_the_build_script_takes_the_file_name_from_the_generator(self):
        script = (REPO_ROOT / "build-msi.ps1").read_text(encoding="utf-8-sig")
        config = build_msi.load_config()
        self.assertNotIn(config["name_base"], script)
        self.assertNotIn(".msi", script)
        self.assertIn("Tee-Object -Variable BuildOutput", script)
        self.assertIn(
            "$MSIFile = Split-Path -Leaf ($BuildOutput | Select-Object -Last 1)",
            script,
        )

    def test_wix_builds_for_x64_with_the_ui_extension_and_the_scope_texts(self):
        arguments = build_msi.wix_arguments(
            "wix.exe", source="p.wxs", localization="p.en-US.wxl", output="p.msi"
        )
        self.assertEqual(
            arguments,
            [
                "wix.exe",
                "build",
                "-ext",
                "WixToolset.UI.wixext",
                "-arch",
                "x64",
                "-culture",
                "en-US",
                "-loc",
                "p.en-US.wxl",
                "-out",
                "p.msi",
                "p.wxs",
            ],
        )

    def test_source_only_writes_the_source_and_texts_without_running_wix(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            staging = _stage(Path(folder))
            output_dir = Path(folder) / "out"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exit_code = build_msi.main(
                    [
                        "--staging",
                        str(staging),
                        "--output-dir",
                        str(output_dir),
                        "--version",
                        "9.8.7",
                        "--source-only",
                    ]
                )
            written = sorted(path.name for path in output_dir.iterdir())
        self.assertEqual(exit_code, 0)
        self.assertEqual(written, ["ost3dvisualizer.en-US.wxl", "ost3dvisualizer.wxs"])
        self.assertTrue(
            stdout.getvalue().strip().endswith("OSTVisualizer-v9.8.7-windows-x64.msi")
        )

    def test_the_license_folder_is_the_config_folder(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            installer = Path(folder) / "installer"
            installer.mkdir()
            shutil.copy(build_msi.DEFAULT_CONFIG, installer / "ostvisualizer.json")
            staging = _stage(Path(folder))
            build_msi.build(
                staging,
                Path(folder) / "out",
                config_path=installer / "ostvisualizer.json",
                source_only=True,
            )
            source = (Path(folder) / "out" / "ost3dvisualizer.wxs").read_text(
                encoding="utf-8"
            )
        root = parse_source(source)
        license_value = next(
            element.get("Value")
            for element in root.iter(f"{WIX}WixVariable")
            if element.get("Id") == "WixUILicenseRtf"
        )
        self.assertEqual(Path(license_value).name, "License.rtf")
        self.assertEqual(Path(license_value).parent.name, "installer")


class BuildCommandTests(unittest.TestCase):
    def _folder(self) -> Path:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def test_the_version_in_the_file_name_is_the_version_in_the_package(self):
        folder = self._folder()
        output = build_msi.build(
            _stage(folder), folder / "out", version="9.8.7", source_only=True
        )
        source = (folder / "out" / "ost3dvisualizer.wxs").read_text(encoding="utf-8")
        package = parse_source(source).find(f"{WIX}Package")
        self.assertEqual(package.get("Version"), "9.8.7")
        self.assertIn("-v9.8.7-", output.name)

    def test_without_a_version_the_file_and_the_package_take_the_config_version(self):
        folder = self._folder()
        version = build_msi.load_config()["version"]
        output = build_msi.build(_stage(folder), folder / "out", source_only=True)
        source = (folder / "out" / "ost3dvisualizer.wxs").read_text(encoding="utf-8")
        package = parse_source(source).find(f"{WIX}Package")
        self.assertEqual(package.get("Version"), version)
        self.assertEqual(output.name, f"OSTVisualizer-v{version}-windows-x64.msi")

    def test_the_script_runs_by_its_path_and_prints_the_package_path(self):
        folder = self._folder()
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                build_msi.__file__,
                "--staging",
                str(_stage(folder)),
                "--output-dir",
                str(folder / "out"),
                "--version",
                "1.2.3",
                "--source-only",
            ],
            check=False,
            capture_output=True,
            text=True,
            cwd=folder,
            env=isolated_child_environment(self),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [str(folder / "out" / "OSTVisualizer-v1.2.3-windows-x64.msi")],
        )

    def test_a_failed_wix_run_is_not_reported_as_a_built_package(self):
        folder = self._folder()

        def run(arguments, *, check=False, **_options):
            if check:
                raise subprocess.CalledProcessError(1, arguments)
            return subprocess.CompletedProcess(arguments, 1)

        with (
            patch.object(build_msi.subprocess, "run", run),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            build_msi.build(_stage(folder), folder / "out", wix="wix.exe")

    def test_the_command_line_runs_the_wix_on_path_and_prints_the_package_last(self):
        folder = self._folder()
        stdout = io.StringIO()
        with (
            patch.object(build_msi, "wix_executable", return_value="found-wix.exe"),
            patch.object(build_msi.subprocess, "run") as run,
            contextlib.redirect_stdout(stdout),
        ):
            for _again in range(2):
                build_msi.main(
                    [
                        "--staging",
                        str(_stage(folder)),
                        "--output-dir",
                        str(folder / "build" / "msi"),
                        "--version",
                        "1.2.3",
                    ]
                )
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args.args[0][0], "found-wix.exe")
        self.assertEqual(
            Path(stdout.getvalue().splitlines()[-1]).name,
            "OSTVisualizer-v1.2.3-windows-x64.msi",
        )

    def test_the_command_line_reads_the_given_config_with_its_own_letters(self):
        folder = self._folder()
        config = {**build_msi.load_config(), "product_name": "Pl\u00e4ne 3D"}
        path = folder / "other.json"
        path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        shutil.copy(build_msi.DEFAULT_CONFIG.parent / config["license_file"], folder)
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            build_msi.main(
                [
                    "--config",
                    str(path),
                    "--staging",
                    str(_stage(folder)),
                    "--output-dir",
                    str(folder / "out"),
                    "--version",
                    "1.2.3",
                    "--source-only",
                ]
            )
        self.assertEqual(
            Path(stdout.getvalue().strip()).name, "Pl\u00e4ne3D-v1.2.3-windows-x64.msi"
        )
        source = (folder / "out" / "ost3dvisualizer.wxs").read_bytes().decode("utf-8")
        self.assertEqual(
            parse_source(source).find(f"{WIX}Package").get("Name"), "Pl\u00e4ne 3D"
        )

    def test_a_relative_output_folder_is_the_one_of_the_caller(self):
        folder = self._folder()
        with (
            contextlib.chdir(folder),
            patch.object(build_msi.subprocess, "run") as run,
        ):
            output = build_msi.build(
                _stage(folder), Path("build") / "msi", version="1.2.3", wix="wix.exe"
            )
        arguments = run.call_args.args[0]
        started_in = folder / run.call_args.kwargs["cwd"]
        target = folder / "build" / "msi"
        self.assertEqual(
            [
                started_in / arguments[arguments.index("-out") + 1],
                started_in / arguments[arguments.index("-loc") + 1],
                started_in / arguments[-1],
            ],
            [
                target / "OSTVisualizer-v1.2.3-windows-x64.msi",
                target / "ost3dvisualizer.en-US.wxl",
                target / "ost3dvisualizer.wxs",
            ],
        )
        self.assertEqual(output, target / "OSTVisualizer-v1.2.3-windows-x64.msi")

    @skips.unless(sys.platform == "win32", skips.POWERSHELL)
    def test_the_build_script_finds_a_package_named_with_other_letters(self):
        folder = self._folder()
        for relative in GENERATOR_FILES:
            target = folder / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / relative, target)
        config = {**build_msi.load_config(), "product_name": "Pl\u00e4ne 3D"}
        (folder / "installer" / "ostvisualizer.json").write_text(
            json.dumps(config, ensure_ascii=False), encoding="utf-8"
        )
        (folder / "dist_visualizer").mkdir()
        _stage(folder).rename(folder / "dist_visualizer" / "Visualizer.dist")
        venv.create(folder / "venv")
        programs = folder / "programs"
        programs.mkdir()
        (programs / "wix.cmd").write_text(WIX_STAND_IN, encoding="ascii")
        environment = isolated_child_environment(
            self, remove=("PYTHONIOENCODING", "PYTHONUTF8")
        )
        environment["PATH"] = str(programs)
        result = subprocess.run(
            [
                powershell_executable(),
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                RUN_BUILD_SCRIPT,
            ],
            check=False,
            capture_output=True,
            input=b"\n",
            cwd=folder,
            env=environment,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        shown = (result.stdout + result.stderr).decode("utf-8", "replace")
        self.assertEqual(result.returncode, 0, shown)
        self.assertEqual(
            [path.name for path in folder.glob("*.msi")],
            [f"Pl\u00e4ne3D-v{APPLICATION_VERSION}-windows-x64.msi"],
            shown,
        )


if __name__ == "__main__":
    unittest.main()
