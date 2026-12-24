"""Read OpenShell's bounded log buffer often enough that no line of a window is lost.

The 0.1.12 gateway keeps only its last 2000 log lines across all sources
(*Run* 17 Dec). Gateway lines share that buffer, and OpenClaw's exec polling
fills it within seconds. One read after a window can therefore miss its
first decisions, which turns a correct allow into a false BYPASS. This
module rereads the same CLI view during the window and joins the reads on
their overlap. A read without overlap means lines were dropped in between.

Lines also arrive late. 24 decisions became readable 0.06 to 0.53 seconds
after their own timestamp (*Run* 23 Dec), so a read right after the window
can miss its last decisions. The final read therefore waits first.
"""
import threading
import time

from .runtime import FenceError

INTERVAL = 1.0
SETTLE = 2.0


def merge(seen: list[str], snapshot: list[str]) -> list[str]:
    """Append the lines of a newer read that follow its overlap with earlier reads."""
    if not seen:
        return list(snapshot)
    # Lines carry millisecond timestamps and process IDs, so a repeated block
    # is not expected. The longest overlap is the one where the reads align.
    last = seen[-1]
    for k in range(min(len(seen), len(snapshot)), 0, -1):
        if snapshot[k - 1] == last and seen[-k:] == snapshot[:k]:
            return seen + snapshot[k:]
    raise FenceError("OpenShell log buffer overran between reads")


class Tail:
    """Collect one complete log for a window. Any failed read fails the window."""

    def __init__(self, fetch, interval=INTERVAL, settle=SETTLE):
        self.fetch = fetch
        self.interval = interval
        self.settle = settle
        self.lines: list[str] = []
        self.error: FenceError | None = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def poll(self):
        try:
            snapshot = self.fetch().splitlines()
            with self.lock:
                self.lines = merge(self.lines, snapshot)
        except FenceError:
            raise
        except Exception as exc:
            # CLI and journal handlers report only the outer FenceError.
            raise FenceError("OpenShell log read failed") from exc

    def _run(self):
        while not self.stop.wait(self.interval):
            try:
                self.poll()
            except FenceError as exc:
                self.error = exc
                return

    def __enter__(self):
        self.poll()
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
        return False

    def read(self) -> str:
        """Call after the window has closed and the context has exited."""
        if self.thread.is_alive():
            raise FenceError("log tail still running")
        if self.error is not None:
            raise self.error from None
        self.poll()
        time.sleep(self.settle)
        self.poll()
        return "\n".join(self.lines)
