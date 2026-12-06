"""The bounded fan-out: order, failures-as-values, and the deadline.

Every caller in the plan pipeline depends on these three properties, so they are
pinned here rather than three times over in the callers' tests.
"""

import time

import pytest

from core import parallel


def test_results_come_back_in_the_order_they_went_in():
    """Callers merge by position (`zip`), so completion order must not leak out."""
    durations = {3: 0.05, 1: 0.02, 2: 0.01, 0: 0.0}

    def work(item):
        time.sleep(durations[item])
        return item * 10

    assert parallel.pmap(work, [0, 1, 2, 3]) == [0, 10, 20, 30]


def test_a_failure_comes_back_as_a_value_not_an_exception():
    """One dead corridor chunk must cost that chunk, not the plan."""

    def work(item):
        if item == "boom":
            raise ValueError("provider said no")
        return item.upper()

    results = parallel.pmap(work, ["a", "boom", "c"])

    assert results[0] == "A"
    assert isinstance(results[1], ValueError)
    assert results[2] == "C"
    assert parallel.failures(results) == [results[1]]


def test_one_item_is_run_inline():
    """No pool for a single call: the thread is the only thing that would change."""
    calls = []

    def work(item):
        calls.append(item)
        return item

    assert parallel.pmap(work, ["only"]) == ["only"]
    assert calls == ["only"]


def test_an_empty_fan_out_is_empty():
    assert parallel.pmap(lambda item: item, []) == []


def test_the_deadline_stops_work_from_starting():
    """A fan-out that has taken too long refuses further work, it does not hang."""
    started = time.monotonic()

    def slow(item):
        time.sleep(0.05)
        return item

    results = parallel.pmap(slow, range(12), workers=2, deadline_s=0.06)

    assert any(isinstance(result, parallel.Deadline) for result in results)
    assert time.monotonic() - started < 5


def test_failures_is_empty_when_nothing_failed():
    assert parallel.failures(parallel.pmap(lambda item: item, [1, 2, 3])) == []


def test_the_pool_is_small_enough_to_look_like_a_browser():
    """Guards the rate-limit trade: a burst is how a fast plan becomes a 429."""
    assert 1 < parallel.MAX_WORKERS <= 8
