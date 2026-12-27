"""Only tests/helpers/app_composition.py composes the real app for a test.

A test that calls configure_application itself reads, and on a new computer
writes, the hardware identity file in the machine's real ProgramData folder.

The same file is reached around the composition: by main() or a run of its
module, by an HWIDGenerator without an identity path or repository, by the hwid
provider of RepositoryProvider, and by the machine folder itself. A test may use
one of them only where a patch or patch.object of the name that leads to the
real file is in force: in the body of its with statement, below its decorator,
or after enter_context or start in the same function.

Not seen: a value that comes in through a parameter or from another module, and
a name put together at run time.
"""

import ast
import unittest
from functools import cached_property

from tests.paths import TESTS_ROOT

COMPOSITION = "configure_application"
HELPER = "helpers/app_composition.py"
MAIN_MODULE = "ost_visualizer.main"
MAIN_FUNCTIONS = frozenset({f"{MAIN_MODULE}.main", "Visualizer.main"})
MAIN_PROGRAMS = (MAIN_MODULE, "ost_visualizer/main.py", "Visualizer", "Visualizer.py")
MODULE_RUNNERS = frozenset({"run_module", "run_path"})
GENERATOR = "HWIDGenerator"
REPOSITORIES = "RepositoryProvider"
MODEL_BUILDER = "ModelBuilder"
PROVIDERS = frozenset({"get_hwid_provider", "_hwid_generator"})
IDENTITY_FOLDER = "get_machine_app_data_dir"
IDENTITY_ARGUMENTS = ("identity_path", "identity_repository")
REPLACED_COMPOSITION = f"{MAIN_MODULE}.{COMPOSITION}"
REPLACED_FOLDER = (
    f"ost_visualizer.infrastructure.hardware.hwid_generator.{IDENTITY_FOLDER}"
)
REPLACED_GENERATOR = f"ost_visualizer.infrastructure.providers.{GENERATOR}"
REPLACED_KNOWN_FOLDER = "win32com.shell.shell.SHGetKnownFolderPath"
ENTERING_CALLS = frozenset({"enter_context", "enterContext"})
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def composition_uses(source, label="<source>"):
    """file:line of each place that names the app's composition function."""

    found = set()
    for node in ast.walk(ast.parse(source)):
        if (
            (
                isinstance(node, ast.ImportFrom)
                and any(alias.name == COMPOSITION for alias in node.names)
            )
            or _own_name(node) == COMPOSITION
            or (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and any(
                    isinstance(argument, ast.Constant) and argument.value == COMPOSITION
                    for argument in node.args
                )
            )
        ):
            found.add(f"{label}:{node.lineno}")
    return sorted(found)


def _last(name):
    return name.rsplit(".", 1)[-1]


def _own_name(node):
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ""


def _choices(node):
    """The parts one of which is the value of an expression, or nothing."""

    if isinstance(node, ast.IfExp):
        return [node.body, node.orelse]
    if isinstance(node, ast.NamedExpr):
        return [node.value]
    return node.values if isinstance(node, ast.BoolOp) else []


def _imported_names(nodes):
    """Local name -> the full dotted names the imports of the module give it."""

    names = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names.setdefault(alias.asname, set()).add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.setdefault(alias.asname or alias.name, set()).add(
                    f"{node.module}.{alias.name}"
                )
    return names


def _parameters(function):
    """Each parameter with its default, or with nothing."""

    arguments = function.args
    positional = arguments.posonlyargs + arguments.args
    without = [None] * (len(positional) - len(arguments.defaults))
    yield from zip(positional, without + arguments.defaults, strict=True)
    yield from zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)


class _Module:
    """The names, the values and the places of one source."""

    def __init__(self, source):
        self.tree = ast.parse(source)
        self.nodes = list(ast.walk(self.tree))
        self.imported = _imported_names(self.nodes)

    @cached_property
    def parents(self):
        return {
            child: node for node in self.nodes for child in ast.iter_child_nodes(node)
        }

    @cached_property
    def values(self):
        """(function or module, name) -> each value the name is given there."""

        found = {}
        for node in self.nodes:
            if isinstance(node, FUNCTIONS):
                for parameter, default in _parameters(node):
                    given = found.setdefault((node, parameter.arg), [])
                    given.extend([default] if default else [])
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                for target in targets:
                    if isinstance(target, ast.Name) and node.value is not None:
                        key = (self.function_of(node), target.id)
                        found.setdefault(key, []).append(node.value)
        return found

    def function_of(self, node):
        """The innermost function a node stands in, or the module."""

        node = self.parents.get(node, self.tree)
        while node is not self.tree and not isinstance(node, FUNCTIONS):
            node = self.parents[node]
        return node

    def values_of(self, name):
        function = self.function_of(name)
        while (function, name.id) not in self.values and function is not self.tree:
            function = self.function_of(function)
        return self.values.get((function, name.id), [])

    def constants(self, node, seen=frozenset()):
        """Every constant an expression can be."""

        if isinstance(node, ast.Constant):
            return {node.value}
        values = _choices(node)
        if isinstance(node, ast.Name) and node.id not in seen:
            values = self.values_of(node)
            seen = seen | {node.id}
        return {
            constant for value in values for constant in self.constants(value, seen)
        }

    def full_names(self, node, seen=frozenset()):
        """The dotted names of what an expression names, a loaded module included."""

        if isinstance(node, ast.Name):
            if node.id in self.imported:
                return self.imported[node.id]
            if node.id in seen:
                return set()
            named = {
                name
                for value in self.values_of(node)
                for name in self.full_names(value, seen | {node.id})
            }
            return named or {node.id}
        if isinstance(node, ast.Attribute):
            owners = self.full_names(node.value, seen) or {""}
            return {f"{owner}.{node.attr}" for owner in owners}
        if isinstance(node, ast.Subscript):
            if "sys.modules" in self.full_names(node.value, seen):
                return {str(name) for name in self.constants(node.slice)}
            return set()
        if isinstance(node, ast.Call):
            return self.called_names(node, seen)
        return {
            name for value in _choices(node) for name in self.full_names(value, seen)
        }

    def called_names(self, call, seen):
        called = {_last(name) for name in self.full_names(call.func, seen)}
        given = call.args + [
            keyword.value for keyword in call.keywords if keyword.arg == "name"
        ]
        if called & {"import_module", "__import__"} and given:
            return {str(name) for name in self.constants(given[0])}
        if "getattr" in called and len(call.args) > 1:
            return {
                f"{name}.{attribute}"
                for name in self.full_names(call.args[0], seen)
                for attribute in self.constants(call.args[1])
            }
        return set()

    def replaced(self, call):
        """The dotted names a patch or patch.object call replaces with a fake."""

        name = ast.unparse(call.func)
        if (
            not call.args
            or any(word.arg == "wraps" for word in call.keywords)
            or any(_own_name(node) == IDENTITY_FOLDER for node in ast.walk(call))
        ):
            return set()
        if _last(name) == "patch":
            return self.constants(call.args[0])
        if name.split(".")[-2:] == ["patch", "object"] and len(call.args) > 1:
            return {
                f"{owner}.{attribute}"
                for owner in self.full_names(call.args[0])
                for attribute in self.constants(call.args[1])
            }
        return set()

    @cached_property
    def replacements(self):
        """Each patch call with the names it replaces."""

        return [
            (node, names)
            for node in self.nodes
            if isinstance(node, ast.Call)
            for names in [self.replaced(node)]
            if names
        ]

    def in_force(self, node, names):
        """Whether a patch of one of the names is in force where node stands."""

        function = self.function_of(node)
        return any(
            names & replaced
            and self.function_of(call) is function
            and self.entered_before(call, node, function)
            for call, replaced in self.replacements
        )

    def entered_before(self, held, use, function, seen=frozenset()):
        """Whether what an expression holds is entered before use, and stays so."""

        parent = self.parents[held]
        before = held.lineno < use.lineno and not self.left_before(held, use, function)
        if isinstance(parent, FUNCTIONS):
            return held in parent.decorator_list
        if isinstance(parent, ast.withitem):
            return self.inside_with(parent, use)
        if isinstance(parent, ast.Call) and held in parent.args:
            return (
                before
                and _own_name(parent.func) in ENTERING_CALLS
                and self.is_still_open(parent.func, use, function)
            )
        if isinstance(parent, ast.Attribute):
            started = self.parents[parent]
            called = isinstance(started, ast.Call) and started.func is parent
            return before and called and parent.attr == "start"
        if isinstance(parent, (ast.Tuple, ast.List)):
            return self.entered_before(parent, use, function, seen)
        targets = []
        if isinstance(parent, ast.Assign):
            targets = parent.targets
        elif isinstance(parent, ast.For) and parent.iter is held:
            targets = [parent.target]
        names = {target.id for target in targets if isinstance(target, ast.Name)} - seen
        return any(
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id in names
            and self.function_of(node) is function
            and self.entered_before(node, use, function, seen | names)
            for node in ast.walk(function)
        )

    def left_before(self, held, use, function):
        """Whether the held patch is stopped between held and use."""

        return isinstance(held, ast.Name) and any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "stop"
            and _own_name(node.func.value) == held.id
            and held.lineno <= node.lineno <= use.lineno
            for node in ast.walk(function)
        )

    def is_still_open(self, entering, use, function):
        """Whether the stack a patch is entered on is not closed before use."""

        stack = entering.value if isinstance(entering, ast.Attribute) else None
        opened = [
            item
            for item in ast.walk(function)
            if isinstance(item, ast.withitem)
            and item.optional_vars is not None
            and _own_name(item.optional_vars) == _own_name(stack)
        ]
        return not opened or any(self.inside_with(item, use) for item in opened)

    def inside_with(self, item, use):
        """Whether use stands in the body of a with, or in a later item of it."""

        statement = self.parents[item]
        inside = statement.items[statement.items.index(item) + 1 :] + statement.body
        while use in self.parents:
            if use in inside:
                return True
            use = self.parents[use]
        return False

    def may_use_the_default_identity(self, call):
        """Whether no argument is certain to name an identity file or repository."""

        given = [
            argument
            for argument in call.args[:1]
            if not isinstance(argument, ast.Starred)
        ] + [
            keyword.value
            for keyword in call.keywords
            if keyword.arg in IDENTITY_ARGUMENTS
        ]
        return all(None in self.constants(argument) for argument in given)

    def is_called(self, node):
        parent = self.parents[node]
        return isinstance(parent, ast.Call) and parent.func is node

    def makes_the_repositories(self, node, seen=frozenset()):
        """Whether an expression is a RepositoryProvider the function makes."""

        if isinstance(node, ast.Name) and node.id not in seen:
            return any(
                self.makes_the_repositories(value, seen | {node.id})
                for value in self.values_of(node)
            )
        return isinstance(node, ast.Call) and REPOSITORIES in {
            _last(name) for name in self.full_names(node.func)
        }

    def reads_the_identity_of_a_provider(self, node):
        """Whether the provider here was made with the real generator."""

        function = self.function_of(node)
        made = [
            call
            for call in ast.walk(function)
            if isinstance(call, ast.Call) and self.makes_the_repositories(call)
        ]
        replaced = made and all(
            self.in_force(call, {REPLACED_GENERATOR}) for call in made
        )
        return not replaced and not self.in_force(node, {REPLACED_FOLDER})

    def is_only_compared(self, call):
        parent = self.parents[call]
        return isinstance(parent, ast.Expr) or (
            isinstance(parent, ast.Call)
            and call in parent.args
            and _own_name(parent.func).startswith("assert")
        )

    def reaches_the_identity(self, node):
        """Whether node leads to the real identity file, or may do so."""

        if isinstance(node, ast.ImportFrom):
            return node.module == MAIN_MODULE and node.names[0].name == "*"
        if isinstance(node, ast.Call):
            return self.call_reaches_the_identity(node)
        if not isinstance(node, (ast.Name, ast.Attribute)) or not isinstance(
            node.ctx, ast.Load
        ):
            return False
        if isinstance(node, ast.Attribute) and node.attr in PROVIDERS:
            return self.reads_the_identity_of_a_provider(node)
        names = self.full_names(node)
        if names & MAIN_FUNCTIONS:
            return not self.in_force(node, {REPLACED_COMPOSITION})
        if GENERATOR in map(_last, names) and not self.is_called(node):
            return not self.in_force(node, {REPLACED_FOLDER})
        return False

    def call_reaches_the_identity(self, call):
        names = self.full_names(call.func)
        called = {_last(name) for name in names}
        reached = self.full_names(call)
        if reached & MAIN_FUNCTIONS:
            return not self.in_force(call, {REPLACED_COMPOSITION})
        if called & MODULE_RUNNERS:
            return any(
                str(constant).replace("\\", "/").endswith(MAIN_PROGRAMS)
                for argument in ast.walk(call)
                for constant in self.constants(argument)
            )
        if IDENTITY_FOLDER in called:
            return not self.is_only_compared(call) and not self.in_force(
                call, {REPLACED_FOLDER, REPLACED_KNOWN_FOLDER}
            )
        given = call.args + [keyword.value for keyword in call.keywords]
        if (
            (GENERATOR in called and self.may_use_the_default_identity(call))
            or GENERATOR in map(_last, reached)
            or (
                MODEL_BUILDER in called
                and any(self.makes_the_repositories(argument) for argument in given)
            )
        ):
            return not self.in_force(call, {REPLACED_FOLDER})
        return False


def identity_uses(source, label="<source>"):
    """file:line of each place that reaches the real identity file unreplaced."""

    module = _Module(source)
    return sorted(
        {
            f"{label}:{node.lineno}"
            for node in module.nodes
            if module.reaches_the_identity(node)
        }
    )


_HEAD = "from ost_visualizer import main as app\n"
_COMPOSITION = 'patch.object(app, "configure_application")'
_FOLDER = (
    'patch("ost_visualizer.infrastructure.hardware.hwid_generator.'
    'get_machine_app_data_dir")'
)
_GENERATOR = 'patch("ost_visualizer.infrastructure.providers.HWIDGenerator")'


class AppCompositionIsolationTests(unittest.TestCase):
    def test_each_way_to_reach_the_composition_is_found(self):
        for source, found in (
            ("from ost_visualizer.config.di_config import configure_application\n", 1),
            ("from x.di_config import configure_application as build\n", 1),
            ("from .di_config import other, configure_application\n", 1),
            ("import x.di_config as c\nc.configure_application()\n", 1),
            ("from x.di_config import *\nconfigure_application()\n", 1),
            ('import_module("x.di_config").configure_application(log_dir=1)\n', 1),
            ('getattr(module, "configure_application")()\n', 1),
            ("from x.di_config import read_startup_theme_choice\n", 0),
            ("from x.theme import configure_application_style\n", 0),
            ('patch.object(main, "configure_application", return_value=1)\n', 0),
        ):
            with self.subTest(source=source):
                self.assertEqual(len(composition_uses(source)), found)

    def assertUses(self, found, sources):
        for source in sources:
            with self.subTest(source=source):
                self.assertEqual(len(identity_uses(source)), found)

    def test_each_way_to_run_the_app_is_found(self):
        self.assertUses(
            1,
            (
                "from ost_visualizer import main\nmain.main()\n",
                "from ost_visualizer import main as app\napp.main()\n",
                "from ost_visualizer import main as app\nrun = app\nrun.main()\n",
                "from ost_visualizer.main import main\nmain()\n",
                "from ost_visualizer.main import main as run\nThread(target=run)\n",
                "from ost_visualizer.main import *\n",
                "import ost_visualizer\nost_visualizer.main.main()\n",
                "import ost_visualizer.main as m\nm.main()\n",
                "import Visualizer\nVisualizer.main()\n",
                "from Visualizer import main\nmain()\n",
                'import_module("ost_visualizer.main").main()\n',
                'importlib.import_module(name="ost_visualizer.main").main()\n',
                '__import__("ost_visualizer.main").main()\n',
                'name = "ost_visualizer.main"\nimport_module(name).main()\n',
                'app = import_module("ost_visualizer.main")\napp.main()\n',
                'import_module("ost_visualizer.main", package).main()\n',
                'import_module(package=p, name="ost_visualizer.main").main()\n',
                "import ost_visualizer.main as m\n(m if ready else other).main()\n",
                'sys.modules["ost_visualizer.main"].main()\n',
                'from ost_visualizer import main\ngetattr(main, "main")()\n',
                'runpy.run_module("ost_visualizer.main", run_name="__main__")\n',
                'runpy.run_path("Visualizer.py")\n',
                'runpy.run_path(str(REPO_ROOT / "Visualizer.py"))\n',
                'runpy.run_path(r"ost_visualizer\\main.py")\n',
                (
                    "def f():\n    from ost_visualizer import main\n    main.main()\n"
                    "def g():\n    from ost_visualizer.mcp_server import main\n"
                ),
            ),
        )
        self.assertUses(
            0,
            (
                "from ost_visualizer.mcp_server import main\nmain.main()\n",
                "from ost_visualizer.main import _socket_payload\n",
                "unittest.main()\nmain()\nmain.main()\n",
                'runpy.run_path("tools/check_ui_texts.py")\n',
                "from other.main import *\n",
                'from ost_visualizer import main\nkeep(main, "main")\n',
                'found["ost_visualizer.main"].main()\n',
                "import_module(**named).main()\ngetattr(*given).main()\n",
                "a = b\nb = a\na.main()\n",
            ),
        )

    def test_each_way_to_read_the_identity_is_found(self):
        self.assertUses(
            1,
            (
                "RepositoryProvider(log).get_hwid_provider()()\n",
                "read = provider.get_hwid_provider\n",
                "RepositoryProvider(log)._hwid_generator.get_hwid()\n",
                "ModelBuilder(RepositoryProvider(log), log).build()\n",
                "p = RepositoryProvider(log)\nModelBuilder(repository_provider=p)\n",
                "HWIDGenerator().get_hwid()\n",
                "hwid_generator.HWIDGenerator(logger=log)\n",
                'getattr(hwid_generator, "HWIDGenerator")()\n',
                "HWIDGenerator(identity_path=None)\n",
                "HWIDGenerator(identity_path=None, identity_repository=None)\n",
                "HWIDGenerator(None, reader)\n",
                "HWIDGenerator(*given, **named)\n",
                "path = None\nHWIDGenerator(path)\n",
                "path: object = None\nHWIDGenerator(path)\n",
                "HWIDGenerator(path := None)\n",
                "HWIDGenerator(path or None)\n",
                "path = None\ndef f():\n    def g():\n        HWIDGenerator(path)\n",
                "HWIDGenerator(path if saved else None)\n",
                "def f(path=None):\n    HWIDGenerator(path)\n",
                "def f(*, path=None):\n    HWIDGenerator(identity_path=path)\n",
                "from x import HWIDGenerator as G\nG()\n",
                "G = HWIDGenerator\n",
                'G = getattr(hwid_generator, "HWIDGenerator")\n',
                "partial(HWIDGenerator)()\n",
                "class G(HWIDGenerator): ...\n",
                "folder = get_machine_app_data_dir()\n",
                "JsonMachineIdentityRepository(get_machine_app_data_dir() / name)\n",
                "app_paths.get_machine_app_data_dir().iterdir()\n",
                "open(get_machine_app_data_dir())\n",
            ),
        )
        self.assertUses(
            0,
            (
                "HWIDGenerator(path).get_hwid()\n",
                "HWIDGenerator(identity_path=path).get_hwid()\n",
                "HWIDGenerator(identity_repository=saved).get_hwid()\n",
                "HWIDGenerator(None, identity_repository=saved)\n",
                "def f(path=None): ...\ndef g(path):\n    HWIDGenerator(path)\n",
                "self.path = None\npath: object\nHWIDGenerator(path)\n",
                "a = b\nb = a\nHWIDGenerator(a)\nModelBuilder(a, self.provider)\n",
                "provider.get_hwid_provider = read\n",
                "keep(RepositoryProvider(log))\n",
                "ModelBuilder(FakeProvider(), log).build()\n",
                "RepositoryProvider(log).get_project_repository()\n",
                "SimpleNamespace(get_hwid_provider=lambda: read)\n",
                "self.assertEqual(get_machine_app_data_dir(), expected)\n",
                "get_machine_app_data_dir()\n",
            ),
        )

    def test_a_generator_is_found_when_no_name_leads_to_its_module(self):
        self.assertUses(
            1,
            (
                f"{owner}.HWIDGenerator().get_hwid()\n"
                for owner in (
                    "importlib.reload(hwid_generator)",
                    "self.module()",
                    "modules[0]",
                    "sys.modules[name]",
                    "import_module(name)",
                    'import_module(f"{ROOT}.hwid_generator")',
                )
            ),
        )

    def test_a_use_is_safe_below_a_replacement_of_what_leads_to_the_file(self):
        run = "app.main()"
        read = "HWIDGenerator().get_hwid()"
        provide = "RepositoryProvider(log).get_hwid_provider()"
        borrow = "provider.get_hwid_provider()"
        folder = "path = get_machine_app_data_dir()"
        known = 'patch("win32com.shell.shell.SHGetKnownFolderPath")'
        named = f'patch("{REPLACED_FOLDER}", {{}})'
        for replacement, use, found in (
            (_COMPOSITION, run, 0),
            ('mock.patch("ost_visualizer.main.configure_application")', run, 0),
            ('mock.patch.object(app, "configure_application")', run, 0),
            ('patch("ost_visualizer.main.configure_application", fake)', run, 0),
            ("patch()", run, 1),
            ("patch.object(app)", run, 1),
            ('patch.object(app, "SplashScreen")', run, 1),
            ('patch.object(other, "configure_application")', run, 1),
            ('patch("ost_visualizer.other.configure_application")', run, 1),
            ('holder.object(app, "configure_application")', run, 1),
            ('patch.object(app, "configure_application", wraps=real)', run, 1),
            ('print("configure_application")', run, 1),
            (_FOLDER, run, 1),
            (_FOLDER, read, 0),
            (_COMPOSITION, read, 1),
            (known, read, 1),
            ('patch("x.app_paths.get_machine_app_data_dir")', read, 1),
            (named.format("side_effect=get_machine_app_data_dir"), read, 1),
            (_GENERATOR, provide, 0),
            (_FOLDER, provide, 0),
            (_COMPOSITION, provide, 1),
            (_GENERATOR, borrow, 1),
            (_FOLDER, borrow, 0),
            (_FOLDER, "ModelBuilder(RepositoryProvider(log))", 0),
            (_FOLDER, folder, 0),
            (known, folder, 0),
            (_COMPOSITION, folder, 1),
        ):
            with self.subTest(replacement=replacement, use=use):
                source = f"{_HEAD}def f():\n    with {replacement}:\n        {use}\n"
                self.assertEqual(len(identity_uses(source)), found)

    def test_a_provider_made_with_a_replaced_generator_stays_safe(self):
        made = f"    with {_GENERATOR}:\n        a = RepositoryProvider(log)\n"
        use = "    a.get_hwid_provider()\n"
        real = "    b = RepositoryProvider(log)\n"
        self.assertUses(0, (f"{_HEAD}def f():\n{made}{use}",))
        self.assertUses(1, (f"{_HEAD}def f():\n{made}{real}{use}",))

    def test_only_a_replacement_in_force_at_the_use_makes_it_safe(self):
        run = "app.main()"
        entered = "stack.enter_context"
        given = _COMPOSITION.replace(")", f", return_value={run})")
        stack = "with ExitStack() as stack:"
        bodies = {
            0: (
                f"with {_COMPOSITION}, other:\n        {run}",
                f"with {_COMPOSITION}, held({run}):\n        pass",
                f"with other:\n        with {_COMPOSITION} as made:\n            {run}",
                f"{entered}({_COMPOSITION})\n    {run}",
                f"self.enterContext({_COMPOSITION})\n    {run}",
                f"with other() as given:\n        pass\n    {entered}({_COMPOSITION})\n    {run}",
                f"enter_context({_COMPOSITION})\n    {run}",
                f"{_COMPOSITION}.start()\n    {run}",
                f"held = {_COMPOSITION}\n    held.start()\n    other.stop()\n    {run}",
                f"held = {_COMPOSITION}\n    with held:\n        {run}",
                f"held = {_COMPOSITION}\n    held.start()\n    {run}",
                f"held = {_COMPOSITION}\n    held.start()\n    {run}\n    held.stop()",
                (
                    f"held = ({_COMPOSITION}, 1)\n    {stack}\n"
                    f"        for item in held:\n            {entered}(item)\n"
                    f"        {run}"
                ),
            ),
            1: (
                f"{_COMPOSITION}\n    {run}",
                f"held = {_COMPOSITION}\n    {run}",
                f"held = {_COMPOSITION}\n    held.start\n    {run}",
                f"held = {_COMPOSITION}\n    keep(held)\n    {run}",
                f"self.held = {_COMPOSITION}\n    {run}",
                f"a = {_COMPOSITION}\n    b = a\n    a = b\n    {run}",
                f"held = {_COMPOSITION}\n    def g():\n        held.start()\n    {run}",
                f"keep({_COMPOSITION}.start)\n    {run}",
                f"{_COMPOSITION}.reset()\n    {run}",
                f"with {given}:\n        pass",
                f"held = {_COMPOSITION}\n    held.start()\n    held.stop()\n    {run}",
                f"with {_COMPOSITION}:\n        pass\n    {run}",
                f"with held({run}), {_COMPOSITION}:\n        pass",
                f"{run}\n    {_COMPOSITION}.start()",
                f"{run}\n    {entered}({_COMPOSITION})",
                f"{stack}\n        {entered}({_COMPOSITION})\n    {run}",
                f"def g():\n        {_COMPOSITION}.start()\n    {run}",
                f"with {_COMPOSITION}:\n        def g():\n            {run}",
            ),
        }
        for found, sources in bodies.items():
            self.assertUses(
                found, (f"{_HEAD}def f():\n    {body}\n" for body in sources)
            )
        self.assertUses(
            1,
            (
                f"{_HEAD}def f():\n    {_COMPOSITION}.start()\ndef g():\n    {run}\n",
                f"{_HEAD}{_COMPOSITION}.start()\nasync def g():\n    {run}\n",
            ),
        )
        self.assertUses(0, (f"{_HEAD}@{_COMPOSITION}\ndef f(built):\n    {run}\n",))

    def test_no_test_reaches_the_real_identity_file(self):
        found = [
            use
            for path in sorted(TESTS_ROOT.rglob("*.py"))
            for use in identity_uses(
                path.read_text(encoding="utf-8"),
                path.relative_to(TESTS_ROOT).as_posix(),
            )
        ]
        self.assertEqual(found, [])

    def test_only_the_isolating_helper_composes_the_real_app(self):
        users = {}
        for path in sorted(TESTS_ROOT.rglob("*.py")):
            label = path.relative_to(TESTS_ROOT).as_posix()
            source = path.read_text(encoding="utf-8")
            found = COMPOSITION in source and composition_uses(source, label)
            if found:
                users[label] = found
        self.assertIn(HELPER, users)
        del users[HELPER]
        self.assertEqual(users, {})


if __name__ == "__main__":
    unittest.main()
