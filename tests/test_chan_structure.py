import numpy as np

from research.features.chan_structure import chan


def _bars(points, step=6):
    """把转折点连成逐日 K 线：相邻两点之间走 step 根，每根高低点各偏 0.1。"""
    mids = []
    for a, b in zip(points, points[1:], strict=False):
        mids += list(np.linspace(a, b, step, endpoint=False))
    mids.append(points[-1])
    mids = np.array(mids)
    return mids + 0.1, mids - 0.1


def test_strokes_are_confirmed_only_after_the_opposite_fractal():
    high, low = _bars([10, 20, 12, 22, 14, 24, 16])
    s = chan(high, low)
    assert [x[0] for x in s["strokes"]] == [-1, 1, -1]
    for direction, lo, hi, start, end, confirmed in s["strokes"]:
        assert start < end < confirmed
        assert hi == high[start if direction == -1 else end] and lo == low[end if direction == -1 else start]


def test_centre_is_the_overlap_of_three_strokes_and_never_moves():
    high, low = _bars([10, 20, 12, 18, 13, 19, 12.5, 19.5, 13])
    s = chan(high, low)
    first = np.flatnonzero(~np.isnan(s["zg"]))[0]
    assert s["zg"][first] == 18.1 and s["zd"][first] == 12.9
    assert set(s["zg"][first:]) == {18.1} and set(s["zd"][first:]) == {12.9}
    assert not s["buy3"].any() and not s["sell3"].any()


def test_third_buy_fires_on_the_day_the_pullback_is_confirmed():
    high, low = _bars([10, 20, 12, 18, 13, 30, 22, 34, 28])
    s = chan(high, low)
    day = int(np.flatnonzero(s["buy3"])[0])
    pullback = next(x for x in s["strokes"] if x[5] == day)
    assert pullback[0] == -1 and pullback[1] > s["zg"][day] and day > pullback[4]
    assert not s["sell3"].any()


def test_third_sell_mirrors_third_buy():
    high, low = _bars([30, 20, 28, 22, 27, 10, 16, 6, 12])
    s = chan(high, low)
    day = int(np.flatnonzero(s["sell3"])[0])
    bounce = next(x for x in s["strokes"] if x[5] == day)
    assert bounce[0] == 1 and bounce[2] < s["zd"][day]


def test_output_on_a_day_does_not_depend_on_later_bars():
    rng = np.random.default_rng(7)
    close = 10 * np.exp(np.cumsum(rng.normal(0, 0.02, 600)))
    high, low = close * (1 + rng.uniform(0, 0.02, 600)), close * (1 - rng.uniform(0, 0.02, 600))
    full = chan(high, low)
    for cut in (150, 333, 480):
        part = chan(high[:cut], low[:cut])
        for key in ("zg", "zd", "direction", "buy3", "sell3"):
            np.testing.assert_array_equal(part[key], full[key][:cut])
        assert part["strokes"] == full["strokes"][:len(part["strokes"])]


def test_contained_bars_are_merged_before_fractals():
    high = np.array([10, 11, 12, 11.8, 11.9, 11, 10, 9, 8, 9, 10, 11.0])
    low = np.array([9, 10, 11, 11.2, 11.1, 10, 9, 8, 7, 8, 9, 10.0])
    s = chan(high, low, b=2)
    assert s["pending"] == (-1, 7.0, 8)
