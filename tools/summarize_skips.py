"""List the skipped tests of a verbose unittest log, grouped by reason.
Reads the output of `python -m unittest ... -v` (the full-suite log, for
example) and prints the number of skips, then each reason with its count and
its tests.
Usage: python tools/summarize_skips.py LOG [--names]
"""

import argparse
import ast
import re
import sys
from collections import defaultdict
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.console import echo

_SKIPPED = re.compile(r"""(?:^|\s)skipped (?P<reason>'.*'|".*")\s*$""")
_TEST = re.compile(r"^(?P<name>\S+) \((?P<where>[^)]*)\)")


def skipped_tests(lines):
    found = []
    last_test = ""
    for line in lines:
        test = _TEST.match(line)
        if test:
            last_test = f"{test.group('where')}"
            if not test.group("where").endswith(test.group("name")):
                last_test = f"{test.group('where')}.{test.group('name')}"
        skipped = _SKIPPED.search(line)
        if skipped:
            found.append((last_test, ast.literal_eval(skipped.group("reason"))))
    return found


def grouped(found):
    groups = defaultdict(list)
    for test, reason in found:
        groups[reason].append(test)
    return sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))


def report(found, names=False):
    lines = [f"{len(found)} skipped"]
    for reason, tests in grouped(found):
        lines.append(f"{len(tests):5}  {reason}")
        if names:
            lines.extend(f"         {test}" for test in sorted(tests))
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", type=Path)
    parser.add_argument("--names", action="store_true")
    args = parser.parse_args(argv)
    if not args.log.is_file():
        echo(f"Not a file: {args.log}")
        return 2
    text = args.log.read_text(encoding="utf-8", errors="replace")
    echo("\n".join(report(skipped_tests(text.splitlines()), args.names)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
