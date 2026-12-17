"""Brute-force protection for the login endpoint, held in memory (the API is a single process).

Only *failed* attempts count, so successful sign-ins add nothing, however many people share one
address (mobile carriers, a school network). But once an address reaches its failure limit, every
sign-in from it waits out the window, right password or not. Failures are limited per client address
and per (address, email) pair, never per email alone: that would let anyone lock a parent out by
typing their address with a wrong password.
"""
import math
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Hashable
from dataclasses import dataclass


class TooManyAttempts(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__("Too many failed sign-in attempts")
        self.retry_after = max(1, math.ceil(retry_after))


@dataclass(frozen=True)
class Attempt:
    keys: tuple[Hashable, ...]
    at: float


class LoginLimiter:
    """A sliding window of recent failures per key.

    ``start`` records the attempt up front, so parallel guesses cannot all slip in before the
    first one fails; ``succeeded`` takes it back.
    """

    def __init__(
        self,
        max_per_account: int,
        max_per_address: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ) -> None:
        self._limits = (max_per_address, max_per_account)
        self._window = window_seconds
        self._clock = clock
        self._max_keys = max_keys
        self._failures: OrderedDict[Hashable, deque[float]] = OrderedDict()  # least recent first

    def start(self, address: str, email: str) -> Attempt:
        now = self._clock()
        keys: tuple[Hashable, ...] = (address, (address, email.strip().lower()))
        for key, limit in zip(keys, self._limits, strict=True):
            recent = self._recent(key, now)
            if len(recent) >= limit:
                raise TooManyAttempts(recent[0] + self._window - now)
        for key in keys:
            self._failures.setdefault(key, deque()).append(now)
            self._failures.move_to_end(key)
        while len(self._failures) > self._max_keys:  # bounded, whatever an attacker sends
            self._failures.popitem(last=False)
        return Attempt(keys, now)

    def succeeded(self, attempt: Attempt) -> None:
        for key in attempt.keys:
            recent = self._failures.get(key)
            if recent is not None and attempt.at in recent:
                recent.remove(attempt.at)
                if not recent:
                    del self._failures[key]

    def _recent(self, key: Hashable, now: float) -> deque[float]:
        recent = self._failures.get(key)
        if recent is None:
            return deque()
        while recent and recent[0] <= now - self._window:
            recent.popleft()
        if not recent:
            del self._failures[key]
        return recent

    def __len__(self) -> int:
        return len(self._failures)
