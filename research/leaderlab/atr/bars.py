"""Daily bars and 23 distinct intraday mark / execution fields."""

import numpy as np

FIELDS = (
    "open",
    "low1",
    "low2",
    "c1",
    "c2",
    "vw1",
    "vw2",
    "amt2",
    "amHigh",
    "c1420",
    "c1430",
    "c1435",
    "vw1435",
    "mult1435",
    "amt1435",
    "c1445",
    "high1445",
    "low1445",
    "vw1445",
    "amt1445",
    "fill0945",
    "fill1440",
    "fill1450",
)


def fields_from_bars(bars):
    """bars is a tuple of day x 48 arrays with gaps explicitly set to NaN."""
    opens, highs, lows, closes, volume, amount = bars
    valid = (
        (volume > 0)
        & (amount > 0)
        & (closes > 0)
        & (lows > 0)
        & (highs >= lows)
        & np.isfinite(volume)
        & np.isfinite(amount)
        & np.isfinite(closes)
        & np.isfinite(highs)
        & np.isfinite(lows)
    )
    closes = np.where(valid, closes, np.nan)
    lows = np.where(valid, lows, np.nan)
    highs = np.where(valid, highs, np.nan)
    volume = np.where(valid, volume, np.nan)
    amount = np.where(valid, amount, np.nan)
    # These are execution-only proxies, independent of their bars' other fields.
    raw_open = np.where((opens > 0) & np.isfinite(opens), opens, np.nan)

    def cumulative(end):
        turnover = np.sum(amount[:, :end], axis=1)
        vol = np.sum(volume[:, :end], axis=1)
        return turnover / vol, turnover

    vw2, amt2 = cumulative(2)
    vw1435, amt1435 = cumulative(43)
    vw1445, amt1445 = cumulative(45)
    return np.column_stack(
        [
            raw_open[:, 0],
            lows[:, 0],
            lows[:, 1],
            closes[:, 0],
            closes[:, 1],
            amount[:, 0] / volume[:, 0],
            vw2,
            amt2,
            highs[:, :24].max(axis=1),
            closes[:, 39],
            closes[:, 41],
            closes[:, 42],
            vw1435,
            amount[:, 42] / amount[:, 36:42].mean(axis=1),
            amt1435,
            closes[:, 44],
            highs[:, :45].max(axis=1),
            lows[:, :45].min(axis=1),
            vw1445,
            amt1445,
            raw_open[:, 3],
            raw_open[:, 44],
            raw_open[:, 46],
        ]
    )


def fast_mask(codes, date):
    return np.fromiter(
        (x.startswith("68") or (date >= "2020-08-24" and x.startswith("30")) for x in codes),
        dtype=bool,
        count=len(codes),
    )


def values(x, p, st, fast):
    """Original tape4, Stage 6 15m and V1 raw 5m. No future-bar checks on a fill's open."""
    a = tuple(x[:, :, j].copy() for j in range(6))
    o, h, low5, c, v, money = a
    good = (h >= low5) & (low5 > 0) & (c > 0) & (v > 0) & (money > 0)
    for z in (h, low5, c, v, money):
        good &= np.isfinite(z)
    # Quarantine a malformed completed candle only at its own endpoint, retaining the open-only proxy.
    broken = good & (
        (c > h + 1.0e-8)
        | (c < low5 - 1.0e-8)
        | ((o > 0) & ((o > h + 1.0e-8) | (o < low5 - 1.0e-8)))
    )
    good &= ~broken
    for z in (h, low5, c, v, money):
        z[~good] = np.nan
    tape = fields_from_bars(a)
    high = h.reshape(-1, 16, 3).max(2)
    low = low5.reshape(-1, 16, 3).min(2)
    close = c[:, 2::3]
    base = np.column_stack([p, close[:, :-1]])
    valid = (
        np.isfinite(high)
        & np.isfinite(low)
        & np.isfinite(close)
        & (high > low + 1.0e-5)
        & (base > 0)
        & np.isfinite(base)
    )
    ret15 = np.clip(
        np.divide(close, base, out=np.full_like(close, np.nan), where=valid) - 1.0,
        -0.05,
        0.05,
    )
    base = np.column_stack([p, c[:, :-1]])
    valid = (
        np.isfinite(c)
        & (base > 0)
        & np.isfinite(base)
        & ((st == 0) & (p > 0) & np.isfinite(p))[:, None]
    )
    raw = np.divide(c, base, out=np.full_like(c, np.nan), where=valid) - 1.0
    unsealed = valid & (
        c < (np.floor(p * np.where(fast, 120, 110) + 0.500001) / 100)[:, None] - 0.0001
    )
    return tape, ret15, raw, unsealed, int(broken.sum())
