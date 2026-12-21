"""Short, explicitly bounded critical sections in the host runner."""
import signal
from contextlib import contextmanager


@contextmanager
def defer_interrupts():
    # Finish a journal write, policy submission or cleanup before honoring
    # the signal. Linux children inherit the mask. CLI calls have timeouts.
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGHUP, signal.SIGTERM})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)
