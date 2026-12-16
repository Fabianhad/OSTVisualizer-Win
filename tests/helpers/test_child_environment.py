import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import child_environment
from tests.helpers.child_environment import (
    PROFILE_VARIABLES,
    exposes_real_profile,
    isolated_child_environment,
    real_profile,
)
from tests.paths import REPO_ROOT

_PRINT_HOME = (
    "from pathlib import Path; "
    "from ost_visualizer.infrastructure.app_paths import get_app_data_dir; "
    "print(Path.home()); print(get_app_data_dir())"
)


class IsolatedChildEnvironmentTests(unittest.TestCase):
    # A profile that is neither the temp folder, the repository nor Python;
    # only its text matters, nothing is created there.
    fake_profile = Path("Q:/Users/someone")

    def _with_fake_real_profile(self, **variables):
        stack = mock.patch.object(
            child_environment, "real_profile", return_value=self.fake_profile
        )
        stack.start()
        self.addCleanup(stack.stop)
        environ = mock.patch.dict(os.environ, variables)
        environ.start()
        self.addCleanup(environ.stop)

    def test_every_profile_variable_points_into_the_childs_own_root(self):
        environment = isolated_child_environment(self)
        root = Path(environment["USERPROFILE"]).parent
        self.assertTrue(root.is_dir())
        for name in set(PROFILE_VARIABLES) - {"HOMEDRIVE", "HOMEPATH"}:
            with self.subTest(variable=name):
                self.assertTrue(Path(environment[name]).is_relative_to(root))
        self.assertEqual(
            environment["HOMEDRIVE"] + environment["HOMEPATH"],
            environment["USERPROFILE"],
        )
        for folder in ("APPDATA", "LOCALAPPDATA", "TEMP"):
            self.assertTrue(Path(environment[folder]).is_dir())

    def test_the_real_users_variables_are_removed(self):
        profile = str(self.fake_profile)
        interpreter = str(Path(sys.base_prefix) / "Scripts")
        self._with_fake_real_profile(
            USERPROFILE=profile,
            APPDATA=os.path.join(profile, "AppData", "Roaming"),
            ONEDRIVE=os.path.join(profile, "OneDrive"),
            GIT_ASKPASS=f'"{profile}\\tools\\askpass.exe" --stdin',
            PATH=os.pathsep.join(
                (os.path.join(profile, "bin"), interpreter, r"C:\Windows")
            ),
            OSTV_KEEP="plain value",
        )
        environment = isolated_child_environment(self)
        self.assertNotEqual(environment["USERPROFILE"], profile)
        self.assertNotIn("ONEDRIVE", environment)
        self.assertNotIn("GIT_ASKPASS", environment)
        self.assertEqual(
            environment["PATH"].split(os.pathsep), [interpreter, r"C:\Windows"]
        )
        self.assertEqual(environment["OSTV_KEEP"], "plain value")
        for name, value in environment.items():
            with self.subTest(variable=name):
                self.assertFalse(exposes_real_profile(value), value)

    def test_the_helper_never_exposes_a_path_under_the_real_profile(self):
        environment = isolated_child_environment(self, PYTHONPATH=str(REPO_ROOT))
        real = os.path.normcase(str(real_profile()))
        for name, value in environment.items():
            with self.subTest(variable=name):
                self.assertFalse(exposes_real_profile(value), value)
                self.assertNotEqual(os.path.normcase(value), real)
        self.assertNotEqual(os.path.normcase(environment["USERPROFILE"]), real)

    def test_an_override_into_the_real_profile_is_refused(self):
        self._with_fake_real_profile()
        settings = str(self.fake_profile / ".ost_visualizer")
        with self.assertRaisesRegex(ValueError, "OSTV_SETTINGS"):
            isolated_child_environment(self, OSTV_SETTINGS=settings)
        with self.assertRaisesRegex(ValueError, "profile"):
            isolated_child_environment(self, profile=self.fake_profile)

    def test_overrides_and_removals_apply_last(self):
        environment = isolated_child_environment(
            self, remove=("LOCALAPPDATA", "QT_STYLE_OVERRIDE"), QT_QPA_PLATFORM="x"
        )
        self.assertNotIn("LOCALAPPDATA", environment)
        self.assertNotIn("QT_STYLE_OVERRIDE", environment)
        self.assertEqual(environment["QT_QPA_PLATFORM"], "x")

    def test_a_given_profile_folder_is_used_as_the_home(self):
        with tempfile.TemporaryDirectory() as home:
            environment = isolated_child_environment(self, profile=home)
            self.assertEqual(environment["USERPROFILE"], home)
            self.assertEqual(environment["HOME"], home)

    def test_a_directory_owner_must_be_a_temporary_folder(self):
        with self.assertRaisesRegex(ValueError, "temporary"):
            isolated_child_environment(REPO_ROOT)
        with tempfile.TemporaryDirectory() as root:
            environment = isolated_child_environment(root)
            self.assertTrue(Path(environment["USERPROFILE"]).is_relative_to(root))

    def test_the_root_is_removed_after_the_test(self):
        case = unittest.TestCase()
        environment = isolated_child_environment(case)
        profile = Path(environment["USERPROFILE"])
        self.assertTrue(profile.is_dir())
        case.doCleanups()
        self.assertFalse(profile.parent.exists())

    def test_a_test_class_owner_removes_the_root_with_the_class(self):
        class Owner(unittest.TestCase):
            pass

        environment = isolated_child_environment(Owner)
        profile = Path(environment["USERPROFILE"])
        self.assertTrue(profile.is_dir())
        Owner.doClassCleanups()
        self.assertFalse(profile.parent.exists())

    def test_a_child_finds_its_home_and_app_data_in_the_isolated_profile(self):
        environment = isolated_child_environment(self)
        completed = subprocess.run(
            [sys.executable, "-B", "-c", _PRINT_HOME],
            cwd=REPO_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        home, app_data = completed.stdout.splitlines()
        self.assertEqual(home, environment["USERPROFILE"])
        self.assertEqual(
            app_data, str(Path(environment["USERPROFILE"]) / ".ost_visualizer")
        )


if __name__ == "__main__":
    unittest.main()
