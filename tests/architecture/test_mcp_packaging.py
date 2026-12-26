import json
import subprocess
import sys
import unittest

from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT

_MCP_SERVER_MODULES = {
    "bridge_client.py",
    "internal_server.py",
    "main.py",
    "output_artifacts.py",
    "registry.py",
    "serializers.py",
    "server.py",
}


class McpProductionHardeningTests(unittest.TestCase):
    def setUp(self):
        self.root = REPO_ROOT

    def _mcp_server_sources(self):
        files = sorted((self.root / "ost_visualizer" / "mcp_server").glob("*.py"))
        # Positive control: the glob must reach the real MCP modules, otherwise
        # every token scan would pass over an empty file list.
        self.assertTrue(
            {path.name for path in files} >= _MCP_SERVER_MODULES,
            sorted(path.name for path in files),
        )
        return files

    def test_helper_entrypoint_routes_to_canonical_main(self):
        text = (self.root / "McpServer.py").read_text(encoding="utf-8")
        self.assertIn("from ost_visualizer.mcp_server.main import main", text)
        self.assertIn("raise SystemExit(main())", text)

    def test_helper_path_does_not_import_qt_or_presentation(self):
        files = [self.root / "McpServer.py"]
        files.extend(self._mcp_server_sources())
        forbidden = (
            "PySide6",
            "ost_visualizer.presentation",
            "from ..presentation",
            "from ...presentation",
            "ost_visualizer.config.di_config",
        )
        for path in files:
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, text, f"{token} should not appear in {path}")

    def test_a_fresh_interpreter_loads_no_qt_presentation_or_app_graph(self):
        probe = (
            "import json, sys\n"
            "import ost_visualizer.mcp_server.main\n"
            "print(json.dumps(sorted(sys.modules)))\n"
        )
        completed = subprocess.run(
            [sys.executable, "-B", "-c", probe],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
            env=isolated_child_environment(self),
        )
        modules = json.loads(completed.stdout)
        self.assertIn("ost_visualizer.mcp_server.main", modules)
        forbidden = (
            "PySide6",
            "shiboken6",
            "ost_visualizer.presentation",
            "ost_visualizer.config.di_config",
        )
        self.assertEqual(
            [
                name
                for name in modules
                if any(
                    name == root or name.startswith(root + ".") for root in forbidden
                )
            ],
            [],
        )

    def test_build_script_copies_helper_next_to_desktop_exe(self):
        text = (self.root / "scripts" / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("'--output-filename=ostv-mcp.exe'", text)
        self.assertNotIn("'--onefile'", text)
        self.assertIn("$McpBuildDir = Join-Path $McpOutDir 'McpServer.dist'", text)
        self.assertIn("$McpHelperExe = Join-Path $McpBuildDir 'ostv-mcp.exe'", text)
        self.assertIn("$DesktopBuildDir = Join-Path $OutDir 'Visualizer.dist'", text)
        self.assertIn(
            "Copy-Item (Join-Path $McpBuildDir '*') -Destination $DesktopBuildDir", text
        )

    def test_component_build_scripts_keep_outputs_independent(self):
        visualizer_text = (self.root / "scripts" / "build-visualizer.ps1").read_text(
            encoding="utf-8"
        )
        mcp_text = (self.root / "scripts" / "build-mcp.ps1").read_text(encoding="utf-8")
        self.assertIn(
            "$MainScript = Join-Path $ProjectRoot 'Visualizer.py'", visualizer_text
        )
        self.assertIn(
            "$OutDir = Join-Path $ProjectRoot 'dist_visualizer'", visualizer_text
        )
        self.assertNotIn("McpServer.py", visualizer_text)
        self.assertNotIn("dist_mcp", visualizer_text)
        self.assertIn("$McpScript = Join-Path $ProjectRoot 'McpServer.py'", mcp_text)
        self.assertIn("$McpOutDir = Join-Path $ProjectRoot 'dist_mcp'", mcp_text)
        self.assertIn("'--output-filename=ostv-mcp.exe'", mcp_text)
        self.assertNotIn("Visualizer.py", mcp_text)
        self.assertNotIn("dist_visualizer", mcp_text)
        self.assertNotIn("Copy-Item", mcp_text)

    def test_obsolete_mcp_dependency_files_are_removed(self):
        requirements_name = "requirements-mcp.txt"
        setup_name = "setup-mcp.ps1"
        # Positive control: the probed directories are the real repository
        # root and scripts folder (their sibling MCP build files exist).
        self.assertTrue((self.root / "McpServer.py").is_file())
        self.assertTrue((self.root / "scripts" / "build-mcp.ps1").is_file())
        self.assertFalse((self.root / requirements_name).exists())
        self.assertFalse((self.root / "scripts" / setup_name).exists())

    def test_no_fastmcp_or_sdk_imports_remain_in_helper_path(self):
        paths = [
            self.root / "McpServer.py",
            self.root / "scripts" / "build.ps1",
            self.root / "scripts" / "build-mcp.ps1",
        ]
        paths.extend(self._mcp_server_sources())
        forbidden = (
            "Fast" + "MCP",
            "mcp" + "[cli]",
            "from " + "mcp",
            "import " + "mcp.server",
        )
        for path in paths:
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, text, f"{token} should not appear in {path}")


if __name__ == "__main__":
    unittest.main()
