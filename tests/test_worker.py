# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import threading
import time

import pytest

from host_xvf_gui.worker import POLL, USER, Worker


@pytest.fixture
def worker():
    worker = Worker()
    yield worker
    worker.stop()


def settle(worker, timeout=2.0):
    """Drain until every submitted job has finished and been delivered."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        busy = worker.busy
        worker.drain()
        if not busy and not worker.busy:
            worker.drain()
            return
        time.sleep(0.005)
    raise AssertionError("worker did not finish")


def blocker(worker):
    """Occupy the worker until the returned event is set."""
    release = threading.Event()
    started = threading.Event()
    worker.submit(lambda _ctx: (started.set(), release.wait(2)))
    assert started.wait(2)
    return release


def test_jobs_are_queued_not_dropped(worker):
    results = []
    release = blocker(worker)
    for index in range(5):
        assert worker.submit(lambda _ctx, index=index: index, on_done=results.append)
    release.set()
    settle(worker)
    assert results == [0, 1, 2, 3, 4]


def test_user_jobs_run_before_polls(worker):
    order = []
    release = blocker(worker)
    worker.submit(lambda _ctx: "poll", on_done=order.append, priority=POLL)
    worker.submit(lambda _ctx: "user", on_done=order.append, priority=USER)
    release.set()
    settle(worker)
    assert order == ["user", "poll"]


def test_polls_with_the_same_key_coalesce(worker):
    results = []
    release = blocker(worker)
    assert worker.submit(lambda _ctx: 1, on_done=results.append, priority=POLL, key="poll")
    assert not worker.submit(lambda _ctx: 2, on_done=results.append, priority=POLL, key="poll")
    release.set()
    settle(worker)
    assert results == [1]
    assert worker.submit(lambda _ctx: 3, on_done=results.append, priority=POLL, key="poll")
    settle(worker)
    assert results == [1, 3]


def test_errors_are_delivered(worker):
    errors = []
    unhandled = []
    worker._on_unhandled_error = unhandled.append
    worker.submit(lambda _ctx: 1 / 0, on_error=errors.append)
    worker.submit(lambda _ctx: [][1])
    settle(worker)
    assert isinstance(errors[0], ZeroDivisionError)
    assert isinstance(unhandled[0], IndexError)


def test_cancel_discards_running_and_waiting_jobs(worker):
    done, discarded, ran = [], [], []
    release = threading.Event()
    started = threading.Event()
    worker.submit(lambda _ctx: (started.set(), release.wait(2), "resource")[2], on_done=done.append,
                  on_discard=discarded.append)
    assert started.wait(2)
    worker.submit(lambda _ctx: ran.append(1))
    worker.cancel_all()
    release.set()
    settle(worker)
    assert (done, discarded, ran) == ([], ["resource"], [])


def test_progress_and_cancellation_flag(worker):
    progress = []
    seen_cancel = threading.Event()
    release = threading.Event()

    def job(ctx):
        ctx.progress(1, 2)
        release.wait(2)
        if ctx.cancelled:
            seen_cancel.set()

    worker.submit(job, on_progress=lambda done, total: progress.append((done, total)))
    deadline = time.monotonic() + 2
    while not progress and time.monotonic() < deadline:
        worker.drain()
        time.sleep(0.005)
    assert progress == [(1, 2)]
    worker.cancel_all()
    release.set()
    assert seen_cancel.wait(2)


def test_stop(worker):
    worker.stop()
    assert not worker.submit(lambda _ctx: None)


def test_port_cleanup_survives_repeated_switches(worker):
    order = []
    release = blocker(worker)
    worker.close_device(lambda: order.append("close"))
    worker.cancel_all()
    worker.submit(lambda _ctx: order.append("open"))
    release.set()
    settle(worker)
    assert order == ["close", "open"]
