"""What a request to end does to omsys: it stops its engines and writes its records (ADR 0097)."""

from __future__ import annotations

import os
import signal
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType

from omsys.pipeline.internal.runner import STOP_GRACE, interrupt_steps

END_GRACE = STOP_GRACE + 5.0
"""Seconds the commands of an MCP server have to stop their engines and write their records."""


def interrupt(number: int, frame: FrameType | None) -> None:
    """Stop the command as Ctrl-C would, so it stops its engines and writes its record."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # once: nothing interrupts the clean-up
    raise KeyboardInterrupt


@contextmanager
def terminated_as_interrupted() -> Iterator[None]:
    """Have SIGTERM stop the command inside as Ctrl-C would.

    Signals reach the main thread only, so elsewhere this changes nothing.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = signal.signal(signal.SIGTERM, interrupt)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


class Commands:
    """The commands an MCP server is running, each in a thread of its own."""

    def __init__(self) -> None:
        """Start with none."""
        self._lock = threading.Lock()
        self._running = 0

    @contextmanager
    def one(self) -> Iterator[None]:
        """Count the command inside as running."""
        with self._lock:
            self._running += 1
        try:
            yield
        finally:
            with self._lock:
                self._running -= 1

    def stop(self) -> None:
        """Interrupt every command; wait for their records, at most ``END_GRACE`` seconds."""
        interrupt_steps()
        end = time.monotonic() + END_GRACE
        while self._running and time.monotonic() < end:
            time.sleep(0.05)

    def end(self, number: int, frame: FrameType | None) -> None:
        """Stop them and end the process, whatever its event loop waits for."""
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        self.stop()
        os._exit(128 + number)
