"""Who is calling, which tools they may use, and how often."""

import hashlib
import secrets
import time
from collections.abc import Callable
from fnmatch import fnmatchcase

from .config import AgentConfig, RateLimit

KEY_PREFIX = "mcpg_"


def new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    # Keys carry 256 bits of randomness, so a fast hash is enough: there is
    # nothing to guess. A password would need a slow hash instead.
    return "sha256:" + hashlib.sha256(key.encode()).hexdigest()


def is_allowed(agent: AgentConfig, tool: str) -> bool:
    """Default deny: a tool needs a matching allow pattern and no deny pattern."""
    if any(fnmatchcase(tool, pattern) for pattern in agent.deny):
        return False
    return any(fnmatchcase(tool, pattern) for pattern in agent.allow)


class TokenBucket:
    """Allows `burst` calls at once, refilled at `per_minute`. Held in memory."""

    def __init__(self, limit: RateLimit, clock: Callable[[], float] = time.monotonic):
        self.capacity = float(limit.burst or limit.per_minute)
        self.rate = limit.per_minute / 60
        self.clock = clock
        self.tokens = self.capacity
        self.updated = clock()

    def available(self) -> float:
        """Tokens left right now. Does not use one."""
        return min(self.capacity, self.tokens + (self.clock() - self.updated) * self.rate)

    def take(self) -> float:
        """Use one token. Returns 0 if allowed, else the seconds until the next one."""
        now = self.clock()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= 1:
            self.tokens -= 1
            return 0.0
        return (1 - self.tokens) / self.rate
