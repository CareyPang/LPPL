"""End-to-end deterministic smoke inputs. These are fictional instruments and prices."""

import csv
from datetime import date, timedelta


def write_demo(root):
    root.mkdir(exist_ok=False, parents=True)
    codes = [f"{i:06d}" for i in range(1, 23)]
    with (root / "industries.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow("date code industry".split())
        writer.writerows(("2024-12-31", k, "demo" if k != "000022" else "control") for k in codes)
        # An industry release at T is not available to T's closing features.
        writer.writerows(("2025-02-13", k, "other" if k != "000022" else "control") for k in codes)
    dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(60)]
    dates = [d.isoformat() for d in dates if d.weekday() < 5][:33]
    with (root / "daily.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow("date code p o h l c v a st".split())
        prev = [10.0] * len(codes)
        for t, d in enumerate(dates):
            bars = []
            for i, k in enumerate(codes):
                c = 10 + 0.4 * max(0, t - 20) if i == 0 else 10 + t * 0.01
                if i == 0 and t == 31:
                    c = 13.2
                p = prev[i]
                v = 1_000_000 if i == 0 else 20_000
                if i == 0 and t == 32:
                    c = 14.4
                    writer.writerow([d, k, p, 13.1, 14.45, 13.0, c, v, 13_600_000, 0])
                else:
                    writer.writerow(
                        [
                            d,
                            k,
                            p,
                            p,
                            max(p, c) * 1.04,
                            min(p, c) * 0.99,
                            c,
                            v,
                            round((p + c) / 2 * v, 2),
                            0,
                        ]
                    )
                prev[i] = c
                if 22 <= t <= 31:
                    for j, x in enumerate([*range(575, 691, 5), *range(785, 901, 5)]):
                        px = (
                            c
                            if j == 47
                            else (
                                p * 1.03
                                if ((j == 0 and i == 0) or (j == 10 and i == 1))
                                else p * 1.01
                                if (i > 0 and j == 1)
                                else p
                            )
                        )
                        bars.append(
                            [d, k, f"{x // 60:02d}:{x % 60:02d}", px + 0.01, px - 0.01, px, 100]
                        )
            if bars:
                with (root / ("bars_" + d + ".csv")).open("w", encoding="utf8", newline="") as bf:
                    out = csv.writer(bf)
                    out.writerow("date code time h l c v".split())
                    out.writerows(bars)
    return dates[31]


def generate(root, write):
    from .closing import build
    from .panels import from_tables

    day = write_demo(root)
    second = "2025-02-14"
    (root / "calendar.txt").write_text(day + "\n" + second + "\n", encoding="utf8")
    for d in (day, second):
        m = from_tables(root / "daily.csv", root / "industries.csv", d)
        write(
            root / "plans" / (d + ".json"), build(m, root, held=["000001"] if d == second else [])
        )

    def save(slot, rows):
        key = "signals" if slot in ("0940", "1445") else "samples"
        write(
            root / key / (second + "_" + slot + ".json"),
            dict(stage=slot[:2] + ":" + slot[2:], date=second, rows=rows),
        )

    save("0930", {})
    peers = {
        f"{i:06d}": dict(st=False, prev=10.31, down=9.28, c1=10.32, c2=10.33) for i in range(2, 23)
    }
    peers["000001"] = dict(
        open=13.1,
        prev=13.2,
        c1=13.3,
        c2=13.6,
        low1=13.0,
        low2=13.25,
        vw1=13.2,
        vw2=13.4,
        amt2=800000,
    )
    save("0940", peers)
    save("0945", {"000001": dict(open=13.1, proxy=13.6, prev=13.2, up=14.52, down=11.88, st=False)})
    save(
        "1445",
        {"000001": dict(px=14.35, hi=14.4, lo=13.0, prev=13.2, vw=13.55, amt=12000000, up=14.52)},
    )
    save("1450", {})
