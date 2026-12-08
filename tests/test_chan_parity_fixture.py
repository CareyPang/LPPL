"""前端 holding-situation.js 的 chan() 和 Python 版用同一份夹具对照；这里保证夹具就是 Python 版的输出。"""
import json
from pathlib import Path

import numpy as np

from research.features.chan_structure import chan

FIXTURE = Path(__file__).parents[1] / "frontend/tests/fixtures/chan_parity.json"


def build() -> dict:
    rng = np.random.default_rng(20261208)
    close = 20 * np.exp(np.cumsum(rng.normal(0, 0.025, 900)))
    high = np.round(close * (1 + rng.uniform(0, 0.03, 900)), 2)
    low = np.round(close * (1 - rng.uniform(0, 0.03, 900)), 2)
    s = chan(high, low)
    clean = lambda a: [None if np.isnan(x) else float(x) for x in a]  # noqa: E731
    return {"high": high.tolist(), "low": low.tolist(), "zg": clean(s["zg"]), "zd": clean(s["zd"]),
            "direction": s["direction"].tolist(), "buy3": np.flatnonzero(s["buy3"]).tolist(),
            "sell3": np.flatnonzero(s["sell3"]).tolist(), "strokes": [list(map(float, x)) for x in s["strokes"]],
            "pending": list(map(float, s["pending"]))}


def test_fixture_is_the_python_output():
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == build()


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps(build(), separators=(",", ":")) + "\n", encoding="utf-8")
