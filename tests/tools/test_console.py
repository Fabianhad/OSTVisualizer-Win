import io
import sys
import unittest
from unittest.mock import patch

from tools import console


class _FlushCounter(io.StringIO):
    def __init__(self):
        super().__init__()
        self.flushes = 0

    def flush(self):
        self.flushes += 1
        super().flush()


class EchoTests(unittest.TestCase):
    """echo writes what print writes: values joined by sep, then end."""

    def written(self, *values, **options):
        stream = io.StringIO()
        console.echo(*values, file=stream, **options)
        return stream.getvalue()

    def test_values_are_converted_with_str_and_joined_by_a_space(self):
        self.assertEqual(self.written("a", 1, None, 2.5), "a 1 None 2.5\n")

    def test_no_values_write_only_the_line_end(self):
        self.assertEqual(self.written(), "\n")

    def test_separator_and_end_are_used_as_given_and_none_means_the_default(self):
        self.assertEqual(self.written("a", "b", sep="", end=""), "ab")
        self.assertEqual(self.written("a", "b", sep=", ", end="!\n"), "a, b!\n")
        self.assertEqual(self.written("a", "b", sep=None, end=None), "a b\n")

    def test_standard_output_is_looked_up_at_call_time(self):
        stream = io.StringIO()
        with patch.object(sys, "stdout", stream):
            console.echo("line")
        self.assertEqual(stream.getvalue(), "line\n")

    def test_a_missing_standard_output_writes_nothing(self):
        with patch.object(sys, "stdout", None):
            console.echo("line")

    def test_flush_is_called_only_when_asked(self):
        stream = _FlushCounter()
        console.echo("a", file=stream)
        self.assertEqual(stream.flushes, 0)
        console.echo("b", file=stream, flush=True)
        self.assertEqual(stream.flushes, 1)
        self.assertEqual(stream.getvalue(), "a\nb\n")


if __name__ == "__main__":
    unittest.main()
