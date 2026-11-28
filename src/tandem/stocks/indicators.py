"""Indicators on daily bars. Pure functions over lists; bars are dicts with day, open, high, low, close, volume."""
from __future__ import annotations


def sma(values: list[float], n: int) -> float | None:
    return sum(values[-n:]) / n if len(values) >= n else None


def ema_series(values: list[float], n: int) -> list[float]:
    """EMA seeded with the SMA of the first n values; same length as values minus n-1."""
    if len(values) < n:
        return []
    k = 2 / (n + 1)
    out = [sum(values[:n]) / n]
    for v in values[n:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def ema(values: list[float], n: int) -> float | None:
    s = ema_series(values, n)
    return s[-1] if s else None


def adr_pct(bars: list[dict], n: int = 20) -> float | None:
    """Average daily range in percent: mean of high/low - 1 over n days."""
    if len(bars) < n:
        return None
    return 100 * (sum(b["high"] / b["low"] for b in bars[-n:]) / n - 1)


def ret(values: list[float], days: int) -> float | None:
    """Return over `days` trading days, in percent."""
    if len(values) <= days or values[-days - 1] <= 0:
        return None
    return 100 * (values[-1] / values[-days - 1] - 1)


def avwap(bars: list[dict], start: int) -> float | None:
    """Volume-weighted average of the typical price from bars[start] to the latest bar."""
    seg = bars[start:]
    vol = sum(b["volume"] for b in seg)
    if not seg or vol <= 0:
        return None
    return sum((b["high"] + b["low"] + b["close"]) / 3 * b["volume"] for b in seg) / vol


def swing_low_index(bars: list[dict], lookback: int = 60) -> int:
    """Index of the lowest low in the last `lookback` bars: the anchor for AVWAP."""
    lo = max(0, len(bars) - lookback)
    return min(range(lo, len(bars)), key=lambda i: bars[i]["low"])


def rs_score(closes: list[float]) -> float | None:
    """Relative-strength raw score: the mean of the 3-month (63d) and 6-month (126d) returns."""
    r3, r6 = ret(closes, 63), ret(closes, 126)
    if r3 is None or r6 is None:
        return None
    return (r3 + r6) / 2


def percentile_ranks(scores: dict[str, float]) -> dict[str, int]:
    """Rank 1-99 within the group (99 = strongest). One symbol alone gets 50."""
    items = sorted(scores.items(), key=lambda kv: kv[1])
    n = len(items)
    if n == 1:
        return {items[0][0]: 50}
    return {s: 1 + round(98 * i / (n - 1)) for i, (s, _) in enumerate(items)}
