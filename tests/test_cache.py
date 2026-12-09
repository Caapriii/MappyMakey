"""The cache Streamlit was providing, on its own.

What matters here is not the dependency — it is that a *server* needs the same three
things a Streamlit script gets for free: memoising, a TTL, and a key derived from the
arguments. Owning them is what lets the backend be served by anything (ADR 0033).
"""

from core.cache import ttl_cache


class FakeClock:
    """A clock the test moves by hand: the TTL is the whole contract here."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def test_a_hit_inside_the_ttl_does_not_call_the_function():
    clock = FakeClock()
    calls = []

    @ttl_cache(seconds=10, clock=clock)
    def work(value):
        calls.append(value)
        return value * 2

    assert [work(2), work(2)] == [4, 4]
    assert calls == [2]
    clock.advance(11)
    assert work(2) == 4
    assert calls == [2, 2]


def test_arguments_are_the_key():
    clock = FakeClock()
    calls = []

    @ttl_cache(seconds=10, clock=clock)
    def work(a, b=None):
        calls.append((a, b))
        return len(calls)

    work(1)
    work(2)
    work(1, b="x")
    assert len(calls) == 3
    work(1)
    assert len(calls) == 3


def test_an_equal_dict_in_a_different_order_is_the_same_entry():
    """Callers rebuild dicts; a rebuild must not miss a cache that should hit."""
    clock = FakeClock()
    calls = []

    @ttl_cache(seconds=10, clock=clock)
    def work(options):
        calls.append(options)
        return len(calls)

    work({"a": 1, "b": 2})
    work({"b": 2, "a": 1})
    assert len(calls) == 1


def test_the_cache_is_bounded_and_drops_the_least_recently_used():
    clock = FakeClock()
    calls = []

    @ttl_cache(seconds=100, maxsize=2, clock=clock)
    def work(value):
        calls.append(value)
        return value

    work(1)
    work(2)
    work(1)  # touch 1, so 2 is the least recent
    work(3)  # evicts 2
    work(1)  # still cached
    assert calls == [1, 2, 3]
    work(2)  # recomputed
    assert calls == [1, 2, 3, 2]


def test_clear_forgets_everything():
    """`corridor_stations` clears on a thin corridor rather than caching it for a day."""
    clock = FakeClock()
    calls = []

    @ttl_cache(seconds=100, clock=clock)
    def work(value):
        calls.append(value)
        return value

    work(1)
    work.clear()
    work(1)
    assert calls == [1, 1]


def test_the_wrapper_keeps_the_name_of_what_it_wraps():
    @ttl_cache(seconds=1)
    def cached_route():
        return "route"

    assert cached_route.__name__ == "cached_route"
