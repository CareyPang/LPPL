import json
import sys
from pathlib import Path

rows = [json.loads(x) for x in open(Path(__file__).parent / "registry.jsonl")]
last = {r["name"]: r for r in rows if not r.get("invalid")}
print(
    f"{'name':16s} {'tuneBH5':>7s} {'valBH5':>7s} {'valBH3':>7s} {'valBH1':>7s} {'net5':>7s} {'win5':>5s} | thr.8: n days BH net | thr.9: n days BH net | 23/24"
)
for r in last.values():
    if len(sys.argv) > 1 and not any(r["name"].startswith(a) for a in sys.argv[1:]):
        continue
    v = r["val"]
    if "top5" not in v:  # 买入规则 / 不定只数的轮次：名单口径和买入口径各一组
        print(f"{r['name']:16s} {json.dumps(v, ensure_ascii=False)}  {r['note']}")
        continue

    def f(d, k):
        return (
            "   -  " if d.get(k) is None else f"{d[k]:.3f}" if k != "net" else f"{d[k] * 100:+.2f}"
        )

    a, b = v["thr0.8"], v["thr0.9"]
    print(
        f"{r['name']:16s} {r['tune']['top5']['BH']:7.3f} {v['top5']['BH']:7.3f} {v['top3']['BH']:7.3f} {v['top1']['BH']:7.3f} {f(v['top5'], 'net'):>7s} {f(v['top5'], 'win'):>5s} | {a.get('n', 0):4d} {a.get('days', 0):3d} {f(a, 'BH')} {f(a, 'net')} | {b.get('n', 0):4d} {b.get('days', 0):3d} {f(b, 'BH')} {f(b, 'net')} | {v['by_year']}  {r['note']}"
    )
