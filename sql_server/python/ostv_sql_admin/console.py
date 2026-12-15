"""Console output for command-line scripts, written exactly as ``print`` would."""

import sys
from typing import TextIO


def echo(
    *values: object,
    sep: str | None = " ",
    end: str | None = "\n",
    file: TextIO | None = None,
    flush: bool = False,
) -> None:
    stream = sys.stdout if file is None else file
    if stream is None:
        return
    separator = " " if sep is None else sep
    stream.write(separator.join(str(value) for value in values))
    stream.write("\n" if end is None else end)
    if flush:
        stream.flush()
