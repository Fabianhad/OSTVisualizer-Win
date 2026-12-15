import inspect
import unittest

from ost_visualizer.mcp_server import errors
from tests.helpers.raised import Raised

EXPECTED = {
    "could_not_create_a_unique_mcp": (
        (),
        Raised(FileExistsError, "Could not create a unique MCP output file"),
    ),
    "missing_required_argument": (
        ("<name>",),
        Raised(TypeError, "Missing required argument: <name>"),
    ),
    "missing_required_string_parameter": (
        ("<name>",),
        Raised(TypeError, "Missing required string parameter: <name>"),
    ),
    "must_be_an_object": (("<name>",), Raised(TypeError, "<name> must be an object")),
    "unknown_prompt": (("<name>",), Raised(KeyError, "'Unknown prompt: <name>'")),
    "unknown_resource": (("<uri>",), Raised(KeyError, "'Unknown resource: <uri>'")),
    "unknown_tool": (("<name>",), Raised(KeyError, "'Unknown tool: <name>'")),
    "unsupported_method": (
        ("<method>",),
        Raised(KeyError, "'Unsupported method: <method>'"),
    ),
}


class McpServerErrorFactoryTests(unittest.TestCase):
    def test_every_factory_builds_its_pinned_error(self):
        for name, (args, expected) in EXPECTED.items():
            with self.subTest(name):
                self.assertEqual(getattr(errors, name)(*args), expected)

    def test_every_factory_is_pinned(self):
        defined = {
            name
            for name, function in inspect.getmembers(errors, inspect.isfunction)
            if function.__module__ == errors.__name__
        }
        self.assertEqual(defined, set(EXPECTED))


if __name__ == "__main__":
    unittest.main()
