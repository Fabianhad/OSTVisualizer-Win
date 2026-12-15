"""Compare two packaged output folders file by file.
Prints the files only in the old folder, only in the new folder and those whose
size changed, then the file counts and total sizes, and the biggest files of
the new folder.
Usage: python tools/compare_dist.py OLD_DIST NEW_DIST [--top N]
"""

import argparse
import sys
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.console import echo


def inventory(folder):
    folder = Path(folder)
    return {
        path.relative_to(folder).as_posix(): path.stat().st_size
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def compare(old, new):
    removed = {name: size for name, size in old.items() if name not in new}
    added = {name: size for name, size in new.items() if name not in old}
    changed = {
        name: (old[name], new[name])
        for name in old
        if name in new and old[name] != new[name]
    }
    return removed, added, changed


def report(old, new, top=30):
    removed, added, changed = compare(old, new)
    lines = []
    for title, items in (("Removed", removed), ("Added", added)):
        lines.append(f"{title}: {len(items)} files, {sum(items.values()):,} bytes")
        lines.extend(f"  {size:>14,}  {name}" for name, size in sorted(items.items()))
    lines.append(f"Changed size: {len(changed)} files")
    lines.extend(
        f"  {before:>14,} -> {after:,} ({after - before:+,})  {name}"
        for name, (before, after) in sorted(changed.items())
    )
    old_total, new_total = sum(old.values()), sum(new.values())
    lines.append(
        f"Total: {len(old)} files, {old_total:,} bytes -> {len(new)} files, "
        f"{new_total:,} bytes ({new_total - old_total:+,})"
    )
    lines.append(f"Biggest {top} files of the new folder:")
    biggest = sorted(new.items(), key=lambda item: (-item[1], item[0]))[:top]
    lines.extend(f"  {size:>14,}  {name}" for name, size in biggest)
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--top", type=int, default=30)
    args = parser.parse_args(argv)
    for folder in (args.old, args.new):
        if not Path(folder).is_dir():
            echo(f"Not a folder: {folder}")
            return 2
    echo("\n".join(report(inventory(args.old), inventory(args.new), args.top)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
