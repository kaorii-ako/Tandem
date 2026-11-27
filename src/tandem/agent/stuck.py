"""Stuck-loop detection from what the agent does, not what it says."""
from __future__ import annotations

import json
from collections import deque


class StuckDetector:
    """Flags a run that keeps making the same tool call.

    - the same call `repeat` times in a row (a model retrying blindly), or
    - the same call `max_same` times within the last `window` calls (A-B-A-B oscillation).
    """

    def __init__(self, repeat: int = 3, window: int = 12, max_same: int = 4):
        self.repeat, self.max_same = repeat, max_same
        self.history: deque[str] = deque(maxlen=window)

    def observe(self, name: str, args: dict) -> bool:
        key = name + json.dumps(args, sort_keys=True)
        self.history.append(key)
        recent = list(self.history)[-self.repeat:]
        if len(recent) == self.repeat and len(set(recent)) == 1:
            return True
        return list(self.history).count(key) >= self.max_same


if __name__ == "__main__":
    d = StuckDetector()
    assert not d.observe("a", {"x": 1}) and not d.observe("a", {"x": 2})
    assert not d.observe("a", {"x": 1}) and not d.observe("a", {"x": 1})
    assert d.observe("a", {"x": 1})  # third identical in a row
    d = StuckDetector()
    assert not any(d.observe(n, {}) for n in "ababab")
    assert d.observe("a", {})  # fourth 'a' in the window: oscillation
    print("ok")
