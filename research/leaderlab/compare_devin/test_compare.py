"""Small synthetic fixtures using the original daily selector."""

import pandas as pd
import pytest

from research.data import style_picks as picks
from research.eval import short_term_styles as styles
from research.leaderlab.compare_devin.__main__ import diagnose


def sample():
    closes = [10.0] * 70 + [11, 12.1, 13, 14, 15, 14.9, 14.8, 14.7, 14.6, 14.7]
    dates = pd.bdate_range("2025-01-01", periods=len(closes)).strftime("%Y-%m-%d")
    frames, members = [], []
    for i in range(1, 6):
        code = f"{i:06d}"
        f = pd.DataFrame(
            dict(
                date=dates,
                market="sz",
                code=code,
                name=f"sample{i}",
                prev_close=[10] + closes[:-1],
                open=closes,
                high=closes,
                low=closes,
                close=closes,
                volume=1e8,
                amount=(7 - i) * 1e9,
            )
        )
        if i in (3, 4, 5):
            f.loc[f.date == dates[-2], "low"] = 13.3
        frames.append(f)
        members.append(
            dict(code=code, start=dates[-1] if i == 5 else dates[0], ind="1001", l2="sample")
        )
    return pd.concat(frames), pd.DataFrame(members), dates[-2]


def test_rank_boundary_and_future_membership():
    bars, members, day = sample()
    report = diagnose(bars, members, day)
    assert report == diagnose(bars[bars.date <= day], members, day)
    assert report["B"]["amount_and_shape_pass"] == 3
    assert report["rules"]["B"]["codes"] == ["000003"]
    assert [r["rank"] for r in report["B"]["blocked"]] == [4, None]
    assert report["comparison"] is None


def test_compare_checks_each_code_and_date():
    bars, members, day = sample()
    published = {
        "asof": day,
        "version": styles.VERSION,
        "schema": picks.SCHEMA,
        "rules": [
            {"key": k, "picks": [{"code": "000003"}] if k == "B" else []} for k in picks.RULES
        ],
    }
    assert diagnose(bars, members, day, published)["comparison"]["matched"]
    published["rules"][1]["picks"] = [{"code": "000004"}]
    diff = diagnose(bars, members, day, published)["comparison"]["diff"]
    assert diff["B"] == {"only_local": ["000003"], "only_published": ["000004"]}
    published["asof"] = "1999-01-01"
    with pytest.raises(ValueError, match="不匹配"):
        diagnose(bars, members, day, published)


def test_missing_asof_is_not_an_empty_screen():
    bars, members, day = sample()
    with pytest.raises(ValueError, match="缺少"):
        diagnose(bars[bars.date < day], members, day)
