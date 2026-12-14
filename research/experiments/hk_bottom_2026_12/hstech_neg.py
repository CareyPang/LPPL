import os, sys, time
os.environ.update(LPPLS_BOX="v2", LPPLS_SIGN="neg", LPPLS_WINDOWS="lite")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
import numpy as np, pandas as pd
from multiprocessing import Pool
from research.features.lppls_scan import fit_one, COLS
D = pd.read_pickle("/tmp/idx.pkl")
NAME = sys.argv[1] if len(sys.argv) > 1 else "恒生科技"
px = D[NAME]; lp = np.log(px.c.to_numpy()); dates = list(px.index)
WINS = tuple(range(30, 121, 10)) + tuple(range(130, 505, 15))
def task(i):
    out = []
    for n in WINS:
        if i + 1 < n: continue
        try: row = fit_one(lp[i + 1 - n:i + 1])
        except Exception as e: continue
        out.append((dates[i], float(np.std(lp[i + 1 - n:i + 1])), *row))
    return out
if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[2] == "time":
        t = time.time(); r = task(len(lp) - 1); print(len(r), time.time() - t); sys.exit()
    idx = sorted(set(range(len(lp) - 1, 250, -5)))
    with Pool(8) as p: res = p.map(task, idx, chunksize=4)
    df = pd.DataFrame([r for rs in res for r in rs], columns=["date", "y_std"] + COLS[1:])
    df.to_parquet(os.path.join(os.path.dirname(__file__), f"scan_{NAME}.parquet")); print(len(df))
