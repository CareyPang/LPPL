"""R3：两个目标合并排序 + 环境过滤。门槛全部只在调参段定。"""

import json

from research.shortlab.lab import HERE, TUNE, VAL, data, m, run, seg, show

a = run("L_bh_all", label="bh", keep=9999, note="同 L_bh，保留全池分数")
b = run("L_ret_all", label="net", model="reg", keep=9999, note="同 L_ret，保留全池分数")
r = data()
t = a.merge(b[["date", "code", "p"]].rename(columns={"p": "er"}), on=["date", "code"])
env = r.drop_duplicates("date").set_index("date")[["zb", "yzt", "yzt3"]]
t = t.join(env, on="date")


def rep(name, g, note):
    g = g.sort_values(["date", "p"], ascending=[True, False]).copy()
    g["rk"] = g.groupby("date").cumcount() + 1
    g = g[g.rk <= 5]
    res = dict(
        name=name,
        pool="L",
        label="bh+",
        model="post",
        note=note,
        sec=0,
        tune={k: m(seg(g[g.rk <= n], TUNE)) for k, n in (("top5", 5), ("top3", 3), ("top1", 1))},
        val={k: m(seg(g[g.rk <= n], VAL)) for k, n in (("top5", 5), ("top3", 3), ("top1", 1))},
    )
    for s, nm in ((TUNE, "tune"), (VAL, "val")):
        res[nm]["by_year"] = {
            y: round(x.bh.mean(), 3) for y, x in seg(g, s).groupby(seg(g, s).date.str[:4])
        }
    tu, va = seg(g, TUNE), seg(g, VAL)
    for q in (0.5, 0.8, 0.9):
        thr = tu.p.quantile(q)
        res["val"][f"thr{q}"] = m(va[va.p >= thr]) | {"all_days": seg(t, VAL).date.nunique()}
    open(HERE / "registry.jsonl", "a").write(json.dumps(res, ensure_ascii=False) + "\n")
    show(res)


tu = seg(t, TUNE)
for q in (0.3, 0.5, 0.7):
    thr = tu.er.quantile(q)
    rep(f"L_bh_er{q}", t[t.er >= thr], f"R3a：按BH分排序，预期收益低于调参段{q}分位的剔除")
for col, qs, hi in (
    ("zb", (0.5, 0.7), False),
    ("yzt", (0.3, 0.5), True),
    ("yzt3", (0.3, 0.5), True),
):
    d = tu.drop_duplicates("date")[col]
    for q in qs:
        thr = d.quantile(q)
        rep(
            f"L_bh_{col}{q}",
            t[(t[col] >= thr) if hi else (t[col] <= thr)],
            f"R3b：环境 {col} {'>=' if hi else '<='} 调参段{q}分位才出",
        )
