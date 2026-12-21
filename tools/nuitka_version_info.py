"""Print the Nuitka options for an exe's Windows version information, one per line.
The version comes from APPLICATION_VERSION (the one the MSI uses), the product
and company from installer/ostvisualizer.json.
Usage: python tools/nuitka_version_info.py --target {visualizer,mcp,takeoff-mcp}
"""

import argparse
import ast
import re
import sys
from datetime import datetime
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ost_visualizer.presentation.texts import ABOUT_DIALOG_LABEL_ELASTIC_LICENSE
from tools import errors
from tools.build_msi import load_config
from tools.console import echo

REPO_ROOT = Path(__file__).resolve().parents[1]
APPLICATION_INFO = (
    REPO_ROOT / "ost_visualizer" / "application" / "dtos" / "application_info.py"
)
VERSION_NAME = "APPLICATION_VERSION"
NUMERIC_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}")
LARGEST_PART = 65535
COPYRIGHT = "(C) {year} {company} - {license}"
TARGETS = {
    "visualizer": "{product}",
    "mcp": "{product} MCP server",
    "takeoff-mcp": "{product} AI takeoff MCP server",
}


def read_application_version(path=APPLICATION_INFO) -> str:
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and [target.id for target in node.targets if isinstance(target, ast.Name)]
            == [VERSION_NAME]
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            return node.value.value
    raise errors.application_version_not_found(path)


def windows_file_version(version: str, source=APPLICATION_INFO) -> str:
    if NUMERIC_VERSION.fullmatch(version) is None or any(
        int(part) > LARGEST_PART for part in version.split(".")
    ):
        raise errors.application_version_is_not_a_windows_file_version(version, source)
    return ".".join([*version.split("."), "0", "0"][:4])


def nuitka_arguments(
    target: str,
    *,
    version: str | None = None,
    year: int,
    source=APPLICATION_INFO,
) -> list[str]:
    description = TARGETS[target]
    numbers = windows_file_version(
        read_application_version(source) if version is None else version, source
    )
    config = load_config()
    product = config["product_name"]
    company = config["manufacturer"]
    copyright_text = COPYRIGHT.format(
        year=year, company=company, license=ABOUT_DIALOG_LABEL_ELASTIC_LICENSE
    )
    return [
        f"--company-name={company}",
        f"--product-name={product}",
        f"--file-version={numbers}",
        f"--product-version={numbers}",
        f"--copyright={copyright_text}",
        f"--file-description={description.format(product=product)}",
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", required=True, choices=sorted(TARGETS))
    parser.add_argument("--application-info", default=str(APPLICATION_INFO))
    args = parser.parse_args(argv)
    try:
        arguments = nuitka_arguments(
            args.target, year=datetime.now().year, source=args.application_info
        )
    except ValueError as error:
        echo(f"ERROR: {error}", file=sys.stderr)
        return 1
    for argument in arguments:
        echo(argument)
    return 0


if __name__ == "__main__":
    sys.exit(main())
