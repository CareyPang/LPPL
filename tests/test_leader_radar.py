"""Point-in-time tests for intraday leadership. No network or repository data."""

import pytest

from research.data import leader_radar as radar

DAY = "2026-12-18"
A, B, C, D, E, F, G = (f"60000{i}" for i in range(1, 8))


@pytest.fixture
def universe(monkeypatch):
    def groups(day):
        assert day == DAY
        return {("theme", "芯片"): {A, B, C, D, E}, ("industry", "电子"): {B, E}}, "2026-12-15"

    monkeypatch.setattr(radar, "_universe", groups)


def stock(code, level=1, amount=100, at="09:35:00"):
    return dict(
        code=code, name="股" + code, amount=amount, streak=level, first_seal=at, break_times=0
    )


def day(n, date="2026-12-17", made="2026-12-17T08:00:00+00:00"):
    rows = [stock(c) for c in [A, B, C, D, E][:n]]
    return dict(
        asof=date,
        generated_at=made,
        limit_pools=dict(date=date.replace("-", ""), zt_rows=rows, zt=n),
    )


def frame(up, time="09:50:00", *, down=(), broken=(), **kwargs):
    data = dict(
        asof=DAY,
        captured_at=f"{DAY}T{time}+08:00",
        pools=dict(
            date="20261218",
            zt_rows=up,
            zt=len(up),
            dt_rows=list(down),
            zb_rows=list(broken),
            dt=len(down),
            zb=len(broken),
        ),
        themes={},
        flows={},
        history=[],
        frames=[],
        source="feed",
        warnings=[],
    )
    return radar.build_frame(**{**data, **kwargs})


def group(snapshot, kind="theme", name="芯片"):
    return next(g for g in snapshot["groups"] if g["kind"] == kind and g["name"] == name)


@pytest.mark.parametrize(
    "bad",
    [
        {"asof": "2026-12-17"},
        {"captured_at": "2026-12-18T09:45:00"},
        {"captured_at": "2026-12-18T09:45:00+00:00"},
        {"pools": {"date": "20261217"}},
        {"down": [stock(A)]},
        {"broken": [stock(A)]},
    ],
)
def test_reject_misdated_and_overlapping_pools(bad):
    with pytest.raises(ValueError):
        frame([stock(A)], **bad)


def test_constituents_available_on_date_only(monkeypatch):
    raw = {
        "concept_members.csv": [
            dict(code=A, concept="旧", snapshot="2026-12-15"),
            dict(code=B, concept="新", snapshot="2026-12-19"),
        ],
        "sw_industry_codes.csv": [dict(ind="1", l1="甲"), dict(ind="2", l1="乙")],
        "sw_industry_history.csv": [
            dict(code=A, ind="2", start="2026-12-19"),
            dict(code=A, ind="1", start="2026-12-15"),
        ],
    }
    monkeypatch.setattr(radar, "_read", raw.__getitem__)
    groups, version = radar._universe(DAY)
    assert version == "2026-12-15"
    assert groups == {("theme", "旧"): {A}, ("industry", "甲"): {A}}
    assert radar._universe("2026-12-14") == ({}, None)


def test_latest_visible_revision_per_day_and_no_future_prior(universe):
    history = [
        day(1, made="2026-12-18T01:48:00+00:00"),
        day(4),
        day(3, made="2026-12-18T01:51:00+00:00"),  # one minute late
        day(3, date=DAY),
        day(3, date="2026-12-14", made="2026-12-14T08:00:00+00:00"),  # before membership
        day(4, date="2026-12-16", made="not a timestamp"),
        {**day(2), "asof": "2026-12-16"},  # wrong source date
    ]
    head = group(frame([stock(A), stock(B)], history=history))
    assert head["prior"] == [["2026-12-17", 1]]
    assert head["stage"] == "初期"


def test_stage_uses_only_the_most_recent_earlier_observation(universe):
    names = [stock(A, 3), stock(B, 2), stock(C), stock(D), stock(E)]
    first = frame(names, time="09:42:00", history=[day(3)])
    g = group(first)
    assert g["stage"] == "主升" and dict(g["ladder"]) == {1: 3, 2: 1, 3: 1}
    older = frame(names[:2], "09:40:00")
    future = frame(names[:1], "10:00:00")
    current = frame(
        names[:2],
        frames=[future, first, first, {**future, "asof": "2026-12-17"}, older],
    )
    assert current["previous"] == first["captured_at"]
    assert group(current)["up_delta"] == -3
    assert group(current)["stage"] == "退潮"
    assert group(frame(names[2:3], history=[day(4)]))["stage"] != "退潮"
    assert group(frame(names[2:3], time="14:40:00", history=[day(4)]))["stage"] == "退潮"


def test_partial_flows_are_not_estimated_from_turnover(universe):
    up = [stock(A), stock(B)]
    flows = {
        A: dict(amount=100, net=10, inflow=20, outflow=10),
        B: dict(amount=200, net=None),
        F: dict(amount=700, net=-15),
        "510012": dict(amount=500, net=300),  # non-equity
    }
    themes = {"harden_rows": [dict(code=A, reason="芯片+芯片+设备"), dict(code=B, reason="设备")]}
    saved = frame(up, down=[stock(C)], broken=[stock(D)], flows=flows, themes=themes)
    head = group(saved)
    assert (head["up"], head["down"], head["broken"]) == (2, 1, 1)
    assert head["share"] == 30
    assert head["flow"]["net"] == 10 and head["flow"]["covered"] == 1
    assert head["flow"]["priced"] == 2 and head["flow"]["members"] == 5
    assert group(saved, "industry", "电子")["flow"]["net"] is None
    assert saved["market"]["net"] == -5
    assert saved["market"]["down"]["net"] is None
    assert saved["stocks"][B]["net"] is None
    tag = group(saved, "reason")
    assert tag["up"] == 1 and tag["share"] is None and tag["flow"]["net"] is None
    assert group(saved, "reason", "设备")["up"] == 2
    assert saved["market"]["up"]["count"] == 2


def test_share_delta_requires_same_source_and_same_priced_constituents(universe):
    before = frame([stock(A)], flows={A: dict(amount=10), F: dict(amount=90)})
    kwargs = dict(up=[stock(A)], time="10:30:00", frames=[before])
    later = {A: dict(amount=50), F: dict(amount=150)}
    assert group(frame(flows=later, **kwargs))["delta"] == 15
    assert group(frame(flows=later, **kwargs, source="other"))["delta"] is None
    # Same counts but changed constituents, either inside or outside this group.
    for other in [
        {B: dict(amount=50), F: dict(amount=150)},
        {A: dict(amount=50), G: dict(amount=150)},
    ]:
        assert group(frame(flows=other, **kwargs))["delta"] is None


def test_roles_and_ties_are_explainable():
    names = [
        stock(A, 4, 200, "09:31:00"),
        stock(B, 2, 600, "09:32:00"),
        stock(C, 2, 500, "09:33:00"),
        stock(D, 1, 100, "09:34:00"),
        stock(E, 2, 50, "09:35:00"),
    ]
    badges, heights, core = radar._roles({s["code"]: s for s in names})
    assert heights == [A] and core == B
    assert {r["code"]: r["roles"] for r in badges} == {
        A: ["高度龙"],
        B: ["容量龙"],
        C: ["中军"],
        D: ["补涨"],
        E: ["跟风"],
    }
    ties = [stock(A, 2), stock(B, 2), stock(C)]
    badges, heights, core = radar._roles({s["code"]: s for s in ties})
    assert heights == [A, B] and core is None
    assert all(r["roles"] == ["并列高度"] for r in badges[:2])


def test_challenge_needs_break_amount_and_two_distinct_observations(universe):
    old = stock(A, 3, 1000, "09:33:00")
    new = stock(B, 2, 1200, "09:34:00")
    others = [stock(C), stock(D)]
    first = frame([old, *others], "09:38:00")
    assert group(first)["incumbent"] == A
    flows = {A: dict(amount=1000), B: dict(amount=1200)}
    args = dict(up=[new, *others], frames=[first], flows=flows)
    assert group(frame(**args))["change"] is None  # absence alone cannot prove a break
    args["broken"] = [old]
    for weak in [{}, {A: dict(amount=1300), B: dict(amount=1200)}]:
        assert group(frame(**{**args, "flows": weak}))["change"] is None
    candidate = frame(**args)
    assert group(candidate)["change"]["state"] == "挑战"
    assert group(candidate)["incumbent"] == A
    args["frames"] = [first, candidate]
    assert group(frame(**args, time="09:50:15"))["change"]["state"] == "挑战"
    next_group = group(frame(**args, time="10:01:00"))
    assert next_group["change"]["state"] == "换位"
    assert next_group["change"]["since"] == candidate["captured_at"]
    assert next_group["incumbent"] == B
    assert group(frame(**args, time="10:05:00", source="fallback"))["change"] is None
    interrupted = frame(**{**args, "time": "09:55:00", "flows": {}})
    args["frames"].append(interrupted)
    assert group(frame(**args, time="10:02:00"))["change"]["state"] == "挑战"


@pytest.mark.parametrize("field", ["first_seal", "last_seal"])
def test_no_backdating_later_seals(universe, field):
    with pytest.raises(ValueError):
        frame([{**stock(A), field: "09:50:01"}], time="09:50:00")


def test_no_leaders_from_unclassified_pool(universe):
    rows = [stock(A, 3, 600, "09:31:00"), stock(B, 2), stock(C)]
    missing = group(frame(rows, history=[day(3)]), "reason", "未归类")
    assert missing["capacity"] is None and not missing["heights"]
    assert missing["change"] is None
    assert all(r["roles"] == ["待辨"] for r in missing["roles"])


@pytest.mark.parametrize(
    "prior,high,open_boards,stage",
    [
        ([2], 2, 0, "发酵"),
        ([4, 2], 2, 0, "修复"),
        ([2], 2, 3, "分歧"),
        ([], 3, 0, "待观察"),
    ],
)
def test_stage_labels_require_observed_evidence(prior, high, open_boards, stage):
    state, reason = radar._stage(3, high, open_boards, prior, None, "09:50")
    assert state == stage and reason


def test_unknown_amount_does_not_imply_first_rank_and_equal_amount_is_not_unique():
    rows = {A: stock(A, 1, 1000, "09:30:00"), B: stock(B, 1, 1000), C: stock(C)}
    assert radar._roles(rows)[2] is None
    rows[B]["amount"] = None
    badges, _, capacity = radar._roles(rows)
    assert not capacity
    assert all(r["rank"] is None for r in badges)


@pytest.mark.parametrize("partial", [False, True])
def test_missing_or_partial_reasons_do_not_create_a_retreat(universe, partial):
    yesterday = day(5)
    for row in yesterday["limit_pools"]["zt_rows"]:
        row["reason"] = "芯片"
    reasons = [{"code": A, "reason": "芯片"}] if partial else []
    snapshot = frame(
        [stock(A), stock(B)],
        time="14:45:00",
        history=[yesterday],
        themes={"harden_rows": reasons},
    )
    assert snapshot["market"]["tagged"] == len(reasons)
    assert group(snapshot)["stage"] == "退潮"  # independently observed theme members
    observed = [g for g in snapshot["groups"] if g["kind"] == "reason"]
    assert all(g["stage"] == "待观察" for g in observed)
    if partial:
        assert group(snapshot, "reason")["up"] == 1
    else:
        assert {g["name"] for g in observed} == {"未归类"}


def test_interval_net_retains_only_same_names_and_source(universe):
    up = [stock(A, amount=100), stock(B, amount=300)]
    old = frame(
        up, time="09:41:00", flows={A: dict(amount=100, net=-34), B: dict(amount=300, net=14)}
    )
    saved = frame(
        up, frames=[old], flows={A: dict(amount=120, net=-10), B: dict(amount=310, net=10)}
    )
    assert group(saved)["net_change"] == 20 and group(saved)["flow"]["net"] == 0
    missing = frame(
        up, frames=[old], flows={A: dict(amount=120, net=-10), B: dict(amount=310, net=None)}
    )
    assert group(missing)["net_change"] is None
    assert group(frame(up, frames=[old], flows={}))["sealed_share"] == 100


def test_strong_ladder_does_not_override_outflow(universe):
    names = [stock(A, 3), stock(B, 2), stock(C), stock(D), stock(E)]
    head = group(frame(names, history=[day(3)], flows={A: dict(amount=10, net=-3)}))
    assert head["stage"] == "主升"
    assert "净流出" in head["tension"]
    assert group(frame(names, history=[day(3)]))["tension"] is None


def test_overnight_backfill_frame_validates_bounds_and_uses_close_stage(universe):
    snap = frame(
        [stock(A, 1, at="14:55:00")],
        captured_at="2026-12-19T01:45:00+08:00",
        history=[day(4)],
        backfill=True,
    )
    assert snap["backfill"] is True
    assert snap["asof"] == DAY
    assert snap["captured_at"] == "2026-12-19T01:45:00+08:00"
    # 次日补采按收盘口径（15:00）判定尾盘退潮，不误按凌晨 01:45 早盘口径跳过
    assert group(snap)["stage"] == "退潮"
    # 未声明 backfill 或超过次日 09:15 或未跨日仍须拒绝
    with pytest.raises(ValueError):
        frame([stock(A)], captured_at="2026-12-19T01:45:00+08:00")
    with pytest.raises(ValueError):
        frame([stock(A)], captured_at="2026-12-19T09:15:00+08:00", backfill=True)
    with pytest.raises(ValueError):
        frame([stock(A)], captured_at="2026-12-18T01:45:00+08:00", backfill=True)
