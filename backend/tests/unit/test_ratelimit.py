from nexus.infrastructure.ratelimit import RateLimiter


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_burst_then_refusal_then_refill():
    c = Clock()
    rl = RateLimiter(60, 3, clock=c)  # 1 token/second, burst 3
    assert [rl.check("u") for _ in range(3)] == [0, 0, 0]
    wait = rl.check("u")
    assert wait >= 1  # refused with a Retry-After
    c.t += 1.0
    assert rl.check("u") == 0 and rl.check("u") >= 1  # exactly one token came back
    c.t += 100
    assert [rl.check("u") for _ in range(3)] == [0, 0, 0] and rl.check("u") >= 1  # refill is capped at the burst


def test_keys_are_independent_and_zero_disables():
    rl = RateLimiter(60, 1, clock=Clock())
    assert rl.check("a") == 0 and rl.check("a") >= 1 and rl.check("b") == 0
    off = RateLimiter(0, 1, clock=Clock())
    assert all(off.check("a") == 0 for _ in range(1000))


def test_retry_after_is_honest():
    c = Clock()
    rl = RateLimiter(6, 1, clock=c)  # one token every 10 s
    assert rl.check("u") == 0
    wait = rl.check("u")
    assert 10 <= wait <= 11
    c.t += wait
    assert rl.check("u") == 0  # waiting the advertised time is enough


def test_memory_is_bounded():
    c = Clock()
    rl = RateLimiter(60, 2, clock=c, max_keys=100)
    for i in range(1000):
        rl.check(f"k{i}")
        c.t += 0.01
    assert len(rl._b) <= 100


def test_full_buckets_are_swept_first_and_a_drained_one_survives():
    c = Clock()
    rl = RateLimiter(60, 1, clock=c, max_keys=10)
    for i in range(9):
        rl.check(f"idle{i}")
    c.t += 5  # every idle bucket has refilled completely
    assert rl.check("hot") == 0 and rl.check("hot") >= 1  # drained
    assert len(rl._b) == 10
    rl.check("new")  # table full -> sweep removes ALL refilled buckets, not half
    assert len(rl._b) == 2 and rl.check("hot") >= 1  # only `hot` (drained) and `new` remain
