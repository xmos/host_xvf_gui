# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""A single background thread that owns all device I/O.

The GUI submits jobs and periodically calls :meth:`Worker.drain` from its own
thread to run the completion callbacks, so no GUI object is ever touched from
the worker thread. Jobs are never dropped because another is running: they
queue. User-initiated jobs run ahead of background polls, and polls sharing a
``key`` coalesce so a slow device cannot build an unbounded backlog.
"""

from __future__ import annotations

import heapq
import itertools
import queue
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

USER = 0  # things the user asked for
POLL = 1  # background refreshes


@dataclass(order=True)
class _Job:
    priority: int
    sequence: int
    function: Callable[["JobContext"], Any] = field(compare=False)
    on_done: Callable[[Any], None] | None = field(compare=False, default=None)
    on_error: Callable[[Exception], None] | None = field(compare=False, default=None)
    on_discard: Callable[[Any], None] | None = field(compare=False, default=None)
    on_progress: Callable[..., None] | None = field(compare=False, default=None)
    key: str | None = field(compare=False, default=None)
    generation: int | None = field(compare=False, default=0)


class JobContext:
    """Passed to each job so that long jobs can report progress and stop early."""

    def __init__(self, worker: "Worker", job: _Job):
        self._worker = worker
        self._job = job

    @property
    def cancelled(self) -> bool:
        """True once the job's result is no longer wanted."""
        generation = self._job.generation
        return generation is not None and (
            self._worker._stopping or generation != self._worker._generation
        )

    def progress(self, *args: Any) -> None:
        """Report progress; ``on_progress`` runs later on the draining thread."""
        if self._job.on_progress is not None:
            self._worker._results.put((self._job, "progress", args))


class Worker:
    def __init__(self, name: str = "xvf-io", on_unhandled_error: Callable[[Exception], None] | None = None):
        self._on_unhandled_error = on_unhandled_error
        self._heap: list[_Job] = []
        self._condition = threading.Condition()
        self._sequence = itertools.count()
        self._pending_keys: set[str] = set()
        self._results: queue.SimpleQueue = queue.SimpleQueue()
        self._generation = 0
        self._stopping = False
        self._running = False
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    @property
    def busy(self) -> bool:
        """True while a job is running or waiting."""
        with self._condition:
            return self._running or bool(self._heap)

    def submit(
        self,
        function: Callable[[JobContext], Any],
        *,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_discard: Callable[[Any], None] | None = None,
        on_progress: Callable[..., None] | None = None,
        priority: int = USER,
        key: str | None = None,
    ) -> bool:
        """Queue ``function`` to run on the worker thread.

        Returns False only when ``key`` is given and a job with that key is
        already waiting, in which case the new job is redundant.

        ``on_discard`` receives the result of a job that finished after
        :meth:`cancel_all`, so that it can release anything the job acquired.
        """
        with self._condition:
            if self._stopping:
                return False
            if key is not None:
                if key in self._pending_keys:
                    return False
                self._pending_keys.add(key)
            job = _Job(priority, next(self._sequence), function, on_done, on_error, on_discard, on_progress, key,
                       self._generation)
            heapq.heappush(self._heap, job)
            self._condition.notify()
            return True

    def cancel_all(self) -> None:
        """Forget waiting jobs and discard the result of the running one."""
        with self._condition:
            self._generation += 1
            self._heap[:] = [job for job in self._heap if job.generation is None]
            heapq.heapify(self._heap)
            self._pending_keys.clear()

    def close_device(self, close: Callable[[], None]) -> None:
        """Close a connection after in-flight I/O, even if another switch intervenes."""
        with self._condition:
            heapq.heappush(self._heap, _Job(-1, next(self._sequence), lambda _ctx: close(), generation=None))
            self._condition.notify()

    def drain(self) -> int:
        """Run callbacks for finished jobs. Call from the thread that owns the GUI."""
        handled = 0
        while True:
            try:
                job, kind, args = self._results.get_nowait()
            except queue.Empty:
                return handled
            handled += 1
            stale = job.generation is not None and job.generation != self._generation
            if kind == "done":
                callback = job.on_discard if stale else job.on_done
            elif stale:
                callback = None
            elif kind == "error":
                callback = job.on_error or self._on_unhandled_error
            else:
                callback = job.on_progress
            if callback is not None:
                callback(*args)

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the thread after the running job. Waiting jobs are abandoned."""
        with self._condition:
            self._stopping = True
            self.cancel_all()
            self._condition.notify()
        self._thread.join(timeout)
        self.drain()

    def _run(self) -> None:
        while True:
            with self._condition:
                self._running = False
                while not self._heap and not self._stopping:
                    self._condition.wait()
                if not self._heap:
                    return
                job = heapq.heappop(self._heap)
                if job.key is not None:
                    self._pending_keys.discard(job.key)
                self._running = True
            try:
                result = job.function(JobContext(self, job))
            except Exception as error:  # delivered to the GUI, never swallowed here
                if not self._stopping:
                    self._results.put((job, "error", (error,)))
            else:
                with self._condition:
                    stale = job.generation is not None and job.generation != self._generation
                    if not stale and not self._stopping:
                        self._results.put((job, "done", (result,)))
                if stale and job.on_discard is not None:
                    job.on_discard(result)
