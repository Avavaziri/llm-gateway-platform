from llm_gateway.resilience import CircuitBreaker, Cooldown, Limiter, RetryBudget


def test_breaker_opens_after_threshold_then_allows_one_probe(clock):
    b = CircuitBreaker(threshold=3, open_seconds=10, clock=clock)
    for _ in range(2):
        b.record_failure()
    assert b.state == "closed" and b.allow()
    b.record_failure()
    assert b.state == "open" and not b.allow()
    clock.advance(10)
    assert b.state == "half_open"
    assert b.allow() and not b.allow()  # only one probe at a time
    b.record_failure()
    assert b.state == "open"  # failed probe reopens for another full period
    clock.advance(10)
    assert b.allow()
    b.record_success()
    assert b.state == "closed" and b.failures == 0


def test_breaker_probe_can_be_released(clock):
    b = CircuitBreaker(threshold=1, open_seconds=1, clock=clock)
    b.record_failure()
    clock.advance(1)
    assert b.allow() and not b.allow()
    b.release_probe()
    assert b.allow()


def test_success_resets_consecutive_failures(clock):
    b = CircuitBreaker(threshold=2, open_seconds=1, clock=clock)
    b.record_failure()
    b.record_success()
    b.record_failure()
    assert b.state == "closed"


def test_cooldown_keeps_the_longest_wait(clock):
    c = Cooldown(clock)
    c.start(30)
    c.start(5)
    assert c.active() and c.remaining() == 30
    clock.advance(30)
    assert not c.active()


def test_limiter():
    lim = Limiter(2)
    assert lim.try_acquire() and lim.try_acquire() and not lim.try_acquire()
    lim.release()
    assert lim.try_acquire()


def test_retry_budget_limits_retries_to_a_share_of_requests():
    budget = RetryBudget(ratio=0.2, burst=2)
    assert budget.try_spend() and budget.try_spend() and not budget.try_spend()
    for _ in range(5):
        budget.on_request()
    assert budget.try_spend() and not budget.try_spend()
