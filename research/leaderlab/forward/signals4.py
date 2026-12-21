import math

from .decisions import classify


def finite(*values):
    return all(math.isfinite(x) for x in values)


class Signals:
    @staticmethod
    def tier(late, strong_clv=0.55, weak_clv=0.25):
        if late["event"] is None:
            return "无事件"
        # A known sufficient exit test still holds when a flat limit-down bar
        # leaves CLV undefined, or one of the other observation fields is absent.
        if (
            late["ret"] <= -0.05 + 1.0e-10
            or late["below_ma"]
            or late["limit_downs"] >= 3
            or late["clv"] < weak_clv
            or late["rival"]
            or (late["ratio"] >= 2.2 and late["diff"] < 0)
        ):
            return "转弱"
        if not late["complete"]:
            return "缺资料"
        return classify(
            *(late[x] for x in ("clv", "ret", "diff", "ratio", "below_ma", "rival", "limit_downs")),
            strong_clv=strong_clv,
            weak_clv=weak_clv,
        )
