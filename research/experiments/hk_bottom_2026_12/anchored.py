import os, sys
os.environ.update(LPPLS_BOX="v2", LPPLS_SIGN="neg", LPPLS_WINDOWS="full")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
import numpy as np, pandas as pd
from multiprocessing import Pool
from research.features.lppls_scan import fit_one, COLS
px = pd.read_pickle("/tmp/idx.pkl")["恒生科技"]; px.index = pd.to_datetime(px.index)
lp = np.log(px.c.to_numpy()); cal = px.index
EP = {  # 名称: (高点, 实际低点或 None, 回放终点)
 "2022-03": ("2021-02-17", "2022-03-15", "2022-06-15"),
 "2022-10": ("2022-06-28", "2022-10-24", "2023-01-20"),
 "2022-10(自2021高点)": ("2021-02-17", "2022-10-24", "2023-01-20"),
 "2024-01": ("2023-01-27", "2024-01-31", "2024-04-30"),
 "当前(自2025-10高点)": ("2025-10-02", None, "2026-12-11"),
 "当前(自2026-01高点)": ("2026-01-16", None, "2026-12-11"),
}
OFFS = (0, 5, 10, 15, 20, 30, 40)
def task(a):
    ep, i0, i, off = a
    y = lp[i0 + off:i + 1]
    if len(y) < 40: return None
    try: row = fit_one(y)
    except Exception: return None
    return (ep, cal[i], off, float(np.std(y)), *row)
if __name__ == "__main__":
    tasks = []
    for ep, (hi, lo, end) in EP.items():
        i0 = cal.get_loc(hi); ie = cal.searchsorted(pd.Timestamp(end), "right") - 1
        for i in sorted(set(range(ie, i0 + 40, -5))):
            tasks += [(ep, i0, i, o) for o in OFFS]
    with Pool(8) as p: res = [r for r in p.map(task, tasks, chunksize=8) if r]
    df = pd.DataFrame(res, columns=["ep", "date", "off", "y_std"] + COLS[1:])
    df.to_parquet(os.path.join(os.path.dirname(__file__), "anchored.parquet")); print(len(df))
