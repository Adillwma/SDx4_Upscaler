"""Pause and cancel signals shared between a job and whoever controls it."""

from __future__ import annotations

import threading

from .errors import Cancelled


class JobControl:
    def __init__(self) -> None:
        self._cancelled = threading.Event()
        self._running = threading.Event()
        self._running.set()

    def pause(self) -> None:
        self._running.clear()

    def resume(self) -> None:
        self._running.set()

    def cancel(self) -> None:
        self._cancelled.set()
        self._running.set()

    def check(self) -> None:
        """Called between units of work: waits while paused, raises if cancelled."""
        self._running.wait()
        if self._cancelled.is_set():
            raise Cancelled
