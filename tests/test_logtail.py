"""The bounded OpenShell log buffer must not silently drop a window's first decisions."""
import threading
import unittest
from unittest.mock import patch

from fence.logtail import SETTLE, Tail, merge
from fence.runtime import FenceError


class Buffer:
    """Model the 0.1.12 gateway: only the newest `size` lines are kept."""

    def __init__(self, size):
        self.size = size
        self.lines: list[str] = []
        self.reads = 0

    def write(self, count):
        start = len(self.lines)
        self.lines += [f"[{1797540000 + n}.000] [sandbox] line {n}" for n in range(start, start + count)]

    def fetch(self):
        self.reads += 1
        return "\n".join(self.lines[-self.size:])


class MergeTests(unittest.TestCase):
    def test_reads_join_on_their_overlap(self):
        self.assertEqual(merge([], ["a", "b"]), ["a", "b"])
        self.assertEqual(merge(["a", "b", "c"], ["b", "c", "d"]), ["a", "b", "c", "d"])
        self.assertEqual(merge(["a", "b"], ["a", "b"]), ["a", "b"])
        self.assertEqual(merge(["a", "b", "c"], ["c"]), ["a", "b", "c"])

    def test_a_gap_between_reads_fails(self):
        for snapshot in (["d", "e"], [], ["a", "x"]):
            with self.subTest(snapshot=snapshot), self.assertRaisesRegex(FenceError, "overran"):
                merge(["a", "b", "c"], snapshot)


class TailTests(unittest.TestCase):
    def test_frequent_reads_keep_lines_a_single_late_read_loses(self):
        buffer = Buffer(size=5)
        buffer.write(3)
        tail = Tail(buffer.fetch, interval=3600, settle=0)
        with tail:
            for _ in range(4):
                buffer.write(4)
                tail.poll()
        complete = tail.read().splitlines()
        self.assertEqual(complete, buffer.lines)
        self.assertNotIn(buffer.lines[3], buffer.fetch())

    def test_too_slow_reads_fail_instead_of_dropping_lines(self):
        buffer = Buffer(size=5)
        buffer.write(3)
        with Tail(buffer.fetch, interval=3600, settle=0) as tail:
            buffer.write(6)
        with self.assertRaisesRegex(FenceError, "overran"):
            tail.read()

    def test_background_failure_is_reported(self):
        failed = threading.Event()
        calls = []

        def fetch():
            calls.append(1)
            if len(calls) > 1:
                failed.set()
                raise FenceError("openshell logs failed (exit 1)")
            return "[1.000] first"

        with Tail(fetch, interval=0.01, settle=0) as tail:
            self.assertTrue(failed.wait(5))
        with self.assertRaisesRegex(FenceError, "openshell logs failed"):
            tail.read()

    def test_unexpected_errors_do_not_leak_details(self):
        calls = []

        def fetch():
            calls.append(1)
            if len(calls) > 1:
                raise OSError("/home/someone/private")
            return ""

        with Tail(fetch, interval=0.01, settle=0) as tail:
            while len(calls) < 2:
                threading.Event().wait(0.01)
        with self.assertRaisesRegex(FenceError, "^OpenShell log read failed$"):
            tail.read()

    def test_unexpected_error_is_redacted_at_both_synchronous_boundaries(self):
        for first in (True, False):
            with self.subTest(first=first):
                def fail():
                    raise RuntimeError("private diagnostic")

                tail = Tail(fail if first else lambda: "[1.000] first", interval=3600, settle=0)
                with self.assertRaisesRegex(FenceError, "^OpenShell log read failed$"):
                    with tail:
                        tail.fetch = fail
                    tail.read()
                self.assertFalse(tail.thread.is_alive())

    def test_lines_delivered_after_the_window_are_kept(self):
        lines = ["[1.000] first"]
        with Tail(lambda: "\n".join(lines), interval=3600) as tail:
            pass
        with patch("fence.logtail.time.sleep", side_effect=lambda _: lines.append("[1.300] late")) as wait:
            self.assertEqual(tail.read().splitlines(), ["[1.000] first", "[1.300] late"])
        wait.assert_called_once_with(SETTLE)

    def test_read_requires_a_closed_window(self):
        tail = Tail(lambda: "", interval=3600, settle=0)
        with tail, self.assertRaisesRegex(FenceError, "still running"):
            tail.read()


if __name__ == "__main__":
    unittest.main()
