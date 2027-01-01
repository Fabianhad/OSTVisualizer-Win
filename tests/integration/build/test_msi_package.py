"""Build a small OST Visualizer package with WiX into a temp folder and read it.

Nothing is installed: the built .msi is opened read-only and its tables are
checked (dialogs, the one feature, the scope properties, registry roots,
shortcuts, PATH, upgrade rules and the refusals).
"""

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment, real_profile
from tests.helpers.msi_authoring import evaluate, read_table, word_count
from tests.paths import REPO_ROOT
from tools import build_msi

HKMU = "-1"
LUA_NOT_REQUIRED = 8
MACHINE_ROOTS = ("0", "2", "3")
SCOPE_DIALOG = "OstvInstallScopeDlg"
STAGED = ("Visualizer.exe", "ostv-mcp.exe", "PySide6/Qt6Core.dll")


def _ui_extension() -> Path | None:
    found = sorted(
        (real_profile() / ".wix" / "extensions" / build_msi.UI_EXTENSION).glob(
            f"*/wixext*/{build_msi.UI_EXTENSION}.dll"
        )
    )
    return found[-1] if found else None


def _toolset_available() -> bool:
    return (
        shutil.which("wix") is not None
        and _ui_extension() is not None
        and importlib.util.find_spec("msilib") is not None
    )


@skips.unless(_toolset_available, skips.WIX_TOOLSET)
class BuiltPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name)
        staging = root / "staging"
        for relative in STAGED:
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode("utf-8"))
        icon = staging / "ost_visualizer" / "resources" / "icon.ico"
        icon.parent.mkdir(parents=True)
        shutil.copy(REPO_ROOT / "ost_visualizer" / "resources" / "icon.ico", icon)
        cls.config = build_msi.load_config()
        cls.package = build_msi.build(
            staging,
            root / "out",
            version="9.8.7",
            wix=shutil.which("wix"),
            ui_extension=str(_ui_extension()),
            env=isolated_child_environment(cls),
        )

    def rows(self, query):
        return read_table(self.package, query)

    def test_the_package_was_built_under_its_versioned_name(self):
        self.assertEqual(self.package.name, "OSTVisualizer-v9.8.7-windows-x64.msi")
        self.assertTrue(self.package.is_file())

    def test_the_files_travel_inside_the_package(self):
        cabinets = [row[0] for row in self.rows("SELECT `Cabinet` FROM `Media`")]
        self.assertEqual([name[:1] for name in cabinets], ["#"])

    def test_the_custom_setup_page_is_gone_and_the_scope_page_is_in(self):
        dialogs = {row[0] for row in self.rows("SELECT `Dialog` FROM `Dialog`")}
        self.assertNotIn("CustomizeDlg", dialogs)
        self.assertNotIn("FeaturesDlg", dialogs)
        self.assertTrue(
            {"WelcomeDlg", "LicenseAgreementDlg", SCOPE_DIALOG, "InstallDirDlg"}
            <= dialogs
        )
        opened = {
            row[0]
            for row in self.rows(
                "SELECT `Argument` FROM `ControlEvent` WHERE `Event` = 'NewDialog' "
                "OR `Event` = 'SpawnDialog'"
            )
        }
        self.assertLessEqual(opened, dialogs)
        self.assertIn(SCOPE_DIALOG, opened)
        self.assertNotIn("InstallScopeDlg", dialogs)

    def test_the_scope_page_shows_the_two_choices(self):
        buttons = dict(
            self.rows(
                "SELECT `Value`, `Text` FROM `RadioButton` "
                "WHERE `Property` = 'WixAppFolder'"
            )
        )
        self.assertIn(
            "Anyone who uses this &computer (all users)", buttons["WixPerMachineFolder"]
        )
        self.assertIn("Only for &me (current user)", buttons["WixPerUserFolder"])

    def test_everything_is_one_feature_that_cannot_be_left_out(self):
        features = self.rows("SELECT `Feature`, `Display`, `Attributes` FROM `Feature`")
        self.assertEqual(len(features), 1)
        attributes = int(features[0][2])
        disallow_absent, disallow_advertise = 16, 8
        self.assertTrue(attributes & disallow_absent)
        self.assertTrue(attributes & disallow_advertise)
        self.assertEqual(features[0][1], "0")

    def test_only_for_me_reaches_the_install_step_as_a_per_user_install(self):
        interface = {
            row[0]: (int(row[1]), row[2])
            for row in self.rows(
                "SELECT `Action`, `Sequence`, `Condition` FROM `InstallUISequence`"
            )
        }
        dialogs = [
            interface[name][0]
            for name in ("WelcomeDlg", "MaintenanceWelcomeDlg", "ResumeDlg")
        ]
        only_me, per_user = (
            interface["OstvInstallOnlyForMe"],
            interface["OstvInstallPerUser"],
        )
        self.assertLess(max(dialogs), only_me[0])
        self.assertLess(only_me[0], per_user[0])
        self.assertLess(per_user[0], interface["ExecuteAction"][0])
        self.assertEqual({only_me[1], per_user[1]}, {"NOT ALLUSERS"})
        actions = {
            row[0]: row[1:]
            for row in self.rows(
                "SELECT `Action`, `Type`, `Source`, `Target` FROM `CustomAction`"
            )
        }
        self.assertEqual(
            actions["OstvInstallOnlyForMe"], ("51", "MSIINSTALLPERUSER", "1")
        )
        self.assertEqual(actions["OstvInstallPerUser"], ("51", "ALLUSERS", "2"))
        self.assertEqual({row[0] for row in actions.values()}, {"19", "51"})

    def test_nobody_is_kept_from_choosing_all_users(self):
        conditions = self.rows("SELECT `Dialog_`, `Condition` FROM `ControlCondition`")
        events = self.rows("SELECT `Dialog_`, `Condition` FROM `ControlEvent`")
        self.assertEqual(
            [row for row in conditions + events if "Privileged" in row[1]], []
        )
        self.assertNotIn(SCOPE_DIALOG, {row[0] for row in conditions})

    def test_older_versions_are_looked_for_in_the_install_step_only(self):
        interface = self.rows("SELECT `Action` FROM `InstallUISequence`")
        execute = self.rows("SELECT `Action` FROM `InstallExecuteSequence`")
        self.assertNotIn(("FindRelatedProducts",), interface)
        self.assertIn(("FindRelatedProducts",), execute)
        self.assertIn(("RemoveExistingProducts",), execute)

    def test_nothing_is_written_to_the_computer_in_a_per_user_install(self):
        roots = {row[0] for row in self.rows("SELECT `Root` FROM `Registry`")}
        self.assertTrue(roots.isdisjoint(MACHINE_ROOTS))
        machine_wide = {
            row[1]
            for row in self.rows("SELECT `Name`, `Component_` FROM `Environment`")
            if "*" in row[0]
        }
        conditions = dict(self.rows("SELECT `Component`, `Condition` FROM `Component`"))
        self.assertEqual(
            {name: conditions[name] for name in machine_wide},
            {"OstvPathForAllUsers": "NOT OstvPerUser"},
        )
        parents = dict(
            self.rows("SELECT `Directory`, `Directory_Parent` FROM `Directory`")
        )
        tops = set()
        for name in parents:
            top = name
            while parents.get(top) not in (None, "", "TARGETDIR"):
                top = parents[top]
            tops.add(top)
        self.assertEqual(
            tops - {"TARGETDIR"},
            {"ProgramFiles64Folder", "ProgramMenuFolder", "DesktopFolder"},
        )
        self.assertEqual(parents["INSTALLDIR"], "ProgramFiles64Folder")

    def test_the_silent_default_is_all_users_and_per_user_needs_no_elevation(self):
        properties = dict(self.rows("SELECT `Property`, `Value` FROM `Property`"))
        self.assertEqual(properties["ALLUSERS"], "1")
        self.assertNotIn("MSIINSTALLPERUSER", properties)
        self.assertEqual(properties["ARPNOMODIFY"], "1")
        self.assertEqual(properties["WixAppFolder"], "WixPerMachineFolder")
        self.assertIn("INSTALLDIR", properties["SecureCustomProperties"].split(";"))
        self.assertFalse(word_count(self.package) & LUA_NOT_REQUIRED)
        launch = self.rows("SELECT `Condition` FROM `LaunchCondition`")
        self.assertEqual(launch, [("NOT WIX_DOWNGRADE_DETECTED",)])

    def test_registry_values_follow_the_scope(self):
        roots = {row[0] for row in self.rows("SELECT `Root` FROM `Registry`")}
        self.assertEqual(roots, {HKMU})
        searches = {
            row[0]: row[1]
            for row in self.rows("SELECT `Signature_`, `Root` FROM `RegLocator`")
        }
        self.assertEqual(sorted(searches.values()), ["1", "2", "2"])

    def test_shortcuts_go_to_the_start_menu_and_desktop_of_the_scope(self):
        directories = sorted(
            row[0] for row in self.rows("SELECT `Directory_` FROM `Shortcut`")
        )
        self.assertEqual(directories, ["DesktopFolder", "ProgramMenuFolder"])

    def test_the_path_entry_is_machine_wide_only_for_all_users(self):
        names = {
            row[0]: row[1]
            for row in self.rows("SELECT `Name`, `Component_` FROM `Environment`")
        }
        self.assertEqual(
            names,
            {"=-*PATH": "OstvPathForAllUsers", "=-PATH": "OstvPathForCurrentUser"},
        )
        conditions = dict(
            self.rows(
                "SELECT `Component`, `Condition` FROM `Component` "
                "WHERE `Component` = 'OstvPathForAllUsers' "
                "OR `Component` = 'OstvPathForCurrentUser'"
            )
        )
        self.assertEqual(
            conditions,
            {
                "OstvPathForAllUsers": "NOT OstvPerUser",
                "OstvPathForCurrentUser": "OstvPerUser",
            },
        )

    def test_upgrades_and_cross_scope_refusals_are_in_the_execute_sequence(self):
        upgrade = self.rows("SELECT `ActionProperty` FROM `Upgrade`")
        self.assertEqual(
            sorted(row[0] for row in upgrade),
            ["WIX_DOWNGRADE_DETECTED", "WIX_UPGRADE_DETECTED"],
        )
        errors = dict(
            self.rows("SELECT `Action`, `Target` FROM `CustomAction` WHERE `Type` = 19")
        )
        texts = self.config["texts"]
        self.assertEqual(
            errors,
            {
                "OstvRefuseBothScopes": texts["installed_for_both_scopes"],
                "OstvRefusePerUserBesideMachine": texts["installed_for_all_users"],
                "OstvRefusePerMachineBesideUser": texts["installed_for_current_user"],
            },
        )
        execute = {
            row[0]: int(row[1])
            for row in self.rows(
                "SELECT `Action`, `Sequence` FROM `InstallExecuteSequence`"
            )
        }
        for action in errors:
            self.assertLess(execute["AppSearch"], execute[action])
            self.assertLess(execute[action], execute["CostFinalize"])
        self.assertLess(execute["OstvMarkPerUser"], execute["OstvDefaultUserFolder"])
        interface = {
            row[0] for row in self.rows("SELECT `Action` FROM `InstallUISequence`")
        }
        self.assertIn("OstvRefuseBothScopes", interface)
        self.assertNotIn("OstvRefusePerUserBesideMachine", interface)
        self.assertNotIn("OstvDefaultUserFolder", interface)

    def test_the_package_keeps_its_name_version_maker_and_upgrade_code(self):
        properties = dict(self.rows("SELECT `Property`, `Value` FROM `Property`"))
        self.assertEqual(
            {
                name: properties.get(name)
                for name in (
                    "ProductName",
                    "ProductVersion",
                    "Manufacturer",
                    "ProductLanguage",
                    "UpgradeCode",
                    "ARPPRODUCTICON",
                    "DefaultUIFont",
                )
            },
            {
                "ProductName": "OST Visualizer",
                "ProductVersion": "9.8.7",
                "Manufacturer": "Fabian J",
                "ProductLanguage": "1033",
                "UpgradeCode": "{8434E789-7060-45BA-B9F5-3981CF97EA0A}",
                "ARPPRODUCTICON": "addremoveicon.ico",
                "DefaultUIFont": "WixUI_Font_Normal",
            },
        )
        self.assertEqual(
            self.rows("SELECT `Name` FROM `Icon`"), [("addremoveicon.ico",)]
        )

    def test_the_scope_page_has_its_texts_and_its_three_buttons(self):
        texts = self.config["texts"]
        controls = {
            row[0]: row[1:]
            for row in self.rows(
                "SELECT `Control`, `Type`, `Property`, `Text` FROM `Control` "
                "WHERE `Dialog_` = 'OstvInstallScopeDlg'"
            )
        }
        self.assertEqual(
            controls,
            {
                "BothScopes": ("RadioButtonGroup", "WixAppFolder", ""),
                "Back": ("PushButton", "", "&Back"),
                "Next": ("PushButton", "", "&Next"),
                "Cancel": ("PushButton", "", "Cancel"),
                "BannerBitmap": ("Bitmap", "", "WixUI_Bmp_Banner"),
                "BannerLine": ("Line", "", ""),
                "BottomLine": ("Line", "", ""),
                "Title": ("Text", "", "{\\WixUI_Font_Title}Installation Scope"),
                "Description": (
                    "Text",
                    "",
                    "Choose the installation scope and folder",
                ),
                "PerUserDescription": ("Text", "", texts["per_user_description"]),
                "PerMachineDescription": (
                    "Text",
                    "",
                    texts["per_machine_description"],
                ),
            },
        )
        self.assertEqual(
            self.rows(
                "SELECT `Width`, `Height`, `Attributes`, `Title`, `Control_First`, "
                "`Control_Default`, `Control_Cancel` FROM `Dialog` "
                "WHERE `Dialog` = 'OstvInstallScopeDlg'"
            ),
            [
                (
                    "370",
                    "270",
                    "23",
                    "[ProductName] Setup",
                    "BothScopes",
                    "Next",
                    "Cancel",
                )
            ],
        )

    def test_every_page_font_is_in_the_package(self):
        self.assertEqual(
            sorted(
                self.rows(
                    "SELECT `TextStyle`, `FaceName`, `Size`, `StyleBits` FROM `TextStyle`"
                )
            ),
            [
                ("WixUI_Font_Bigger", "Tahoma", "12", ""),
                ("WixUI_Font_Emphasized", "Tahoma", "8", "1"),
                ("WixUI_Font_Normal", "Tahoma", "8", ""),
                ("WixUI_Font_Title", "Tahoma", "9", "1"),
            ],
        )

    def test_the_buttons_do_their_steps_in_order(self):
        steps = {}
        for dialog, control, event, argument, condition, order in self.rows(
            "SELECT `Dialog_`, `Control_`, `Event`, `Argument`, `Condition`, "
            "`Ordering` FROM `ControlEvent`"
        ):
            steps.setdefault((dialog, control), []).append(
                (int(order), event, argument, condition)
            )
        folder = "[WIXUI_INSTALLDIR]"
        for button, expected in (
            (("ExitDialog", "Finish"), [(999, "EndDialog", "Return", "1")]),
            ((SCOPE_DIALOG, "Cancel"), [(1, "SpawnDialog", "CancelDlg", "1")]),
            (
                ("InstallDirDlg", "Next"),
                [
                    (1, "CheckTargetPath", folder, "1"),
                    (3, "SetTargetPath", folder, "1"),
                    (4, "NewDialog", "VerifyReadyDlg", "1"),
                ],
            ),
            (
                ("InstallDirDlg", "ChangeFolder"),
                [
                    (1, "[_BrowseProperty]", folder, "1"),
                    (2, "SpawnDialog", "BrowseDlg", "1"),
                ],
            ),
            (
                ("BrowseDlg", "OK"),
                [
                    (1, "CheckTargetPath", folder, "1"),
                    (3, "SetTargetPath", "[_BrowseProperty]", "1"),
                    (4, "EndDialog", "Return", "1"),
                ],
            ),
        ):
            with self.subTest(button=button):
                self.assertEqual(sorted(steps[button]), expected)
        self.assertEqual(
            [step[0] for step in sorted(steps[(SCOPE_DIALOG, "Next")])],
            [1, 2, 3, 4, 5, 6],
        )
        after_license = [
            step
            for step in sorted(steps[("LicenseAgreementDlg", "Next")])
            if step[1] != "SpawnWaitDialog"
        ]
        self.assertEqual([step[0] for step in after_license], list(range(1, 10)))
        self.assertEqual(after_license[6][1:3], ("SetTargetPath", folder))
        patching = "Installed AND PATCH"
        self.assertIn(
            (1, "NewDialog", "VerifyReadyDlg", patching), steps[("WelcomeDlg", "Next")]
        )
        self.assertIn(
            (2, "NewDialog", "WelcomeDlg", patching), steps[("VerifyReadyDlg", "Back")]
        )

    def test_the_refusals_leave_an_installed_copy_alone(self):
        conditions = dict(
            self.rows("SELECT `Action`, `Condition` FROM `InstallExecuteSequence`")
        )
        machine_folder = {"OSTV_MACHINE_INSTALLDIR": "M"}
        machine_classes = {"OSTV_MACHINE_CLASSES": "C"}
        user = {"OSTV_USER_INSTALLDIR": "U"}
        per_user = {"OstvPerUser": "1"}
        for action, applies, others in (
            (
                "OstvRefuseBothScopes",
                (user | machine_folder, user | machine_classes),
                (user, machine_folder, machine_classes),
            ),
            (
                "OstvRefusePerUserBesideMachine",
                (per_user | machine_folder, per_user | machine_classes),
                (per_user, per_user | user, machine_folder, machine_classes),
            ),
            (
                "OstvRefusePerMachineBesideUser",
                (user,),
                (user | per_user, machine_folder, {}),
            ),
            (
                "OstvKeepMachineFolder",
                (machine_folder,),
                (machine_folder | per_user, machine_folder | {"INSTALLDIR": "D"}, {}),
            ),
        ):
            for state in applies:
                with self.subTest(action=action, applies=state):
                    self.assertTrue(evaluate(conditions[action], state))
                    self.assertFalse(
                        evaluate(conditions[action], state | {"Installed": "1"})
                    )
            for state in others:
                with self.subTest(action=action, does_not_apply=state):
                    self.assertFalse(evaluate(conditions[action], state))

    def test_an_upgrade_looks_for_the_remembered_folder(self):
        self.assertEqual(
            sorted(self.rows("SELECT `Root`, `Key`, `Name` FROM `RegLocator`")),
            [
                ("1", "Software\\OST Visualizer", "InstallDir"),
                (
                    "2",
                    "Software\\Classes\\OSTVisualizer.ost\\shell\\open\\command",
                    "",
                ),
                ("2", "Software\\OST Visualizer", "InstallDir"),
            ],
        )

    def test_every_file_lands_in_the_subfolder_it_was_staged_in(self):
        folders = {
            row[0]: row[1:]
            for row in self.rows(
                "SELECT `Directory`, `Directory_Parent`, `DefaultDir` FROM `Directory`"
            )
        }
        homes = dict(self.rows("SELECT `Component`, `Directory_` FROM `Component`"))
        placed = set()
        for name, component in self.rows("SELECT `FileName`, `Component_` FROM `File`"):
            parts, folder = [name.split("|")[-1]], homes[component]
            while folder != "INSTALLDIR":
                folder, own = folders[folder]
                parts.insert(0, own.split("|")[-1])
            placed.add("/".join(parts))
        self.assertEqual(placed, {*STAGED, "ost_visualizer/resources/icon.ico"})

    def test_back_from_the_last_page_of_a_repair_never_opens_the_license(self):
        [condition] = [
            row[1]
            for row in self.rows(
                "SELECT `Argument`, `Condition` FROM `ControlEvent` "
                "WHERE `Dialog_` = 'VerifyReadyDlg' AND `Control_` = 'Back'"
            )
            if row[0] == "LicenseAgreementDlg"
        ]
        for found in (
            "OSTV_MACHINE_INSTALLDIR",
            "OSTV_MACHINE_CLASSES",
            "OSTV_USER_INSTALLDIR",
        ):
            with self.subTest(found=found):
                self.assertTrue(evaluate(condition, {found: "X"}))
                self.assertFalse(evaluate(condition, {found: "X", "Installed": "1"}))

    def test_the_pages_windows_installer_opens_by_itself_are_in_the_package(self):
        dialogs = {row[0] for row in self.rows("SELECT `Dialog` FROM `Dialog`")}
        self.assertLessEqual(
            {
                "ErrorDlg",
                "FatalError",
                "FilesInUse",
                "MsiRMFilesInUse",
                "PrepareDlg",
                "ProgressDlg",
                "ResumeDlg",
                "UserExit",
                "ExitDialog",
                "MaintenanceWelcomeDlg",
            },
            dialogs,
        )


if __name__ == "__main__":
    unittest.main()
