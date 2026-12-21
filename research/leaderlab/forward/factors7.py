"""HYBRID15 peers and historical lead-minus-lag pulses."""

from collections import defaultdict

import numpy as np

MODES = ["IND15", "HYBRID15"]


def correlations(a):
    finite = np.isfinite(a)
    x = np.where(finite, a, 0.0)
    x -= finite * x.sum(0) / finite.sum(0).clip(1)
    m = finite.astype(float)
    n = m @ m.T
    s = x @ m.T
    v = (x * x) @ m.T - s * s / n.clip(1)
    den = np.sqrt(v.clip(0) * v.T.clip(0))
    rho = np.where(
        (n >= 60) & (den > 1.0e-13),
        (x @ x.T - s * s.T / n.clip(1)) / den.clip(1.0e-13) * n / (n + 30),
        -1.0,
    )
    np.fill_diagonal(rho, -1.0)
    return rho


class Factory:
    def lists(self, t, targets):
        m = self.m
        g = m.group(t)
        amount = self.amt[t - 4 : t + 1].sum(0)
        ids = np.flatnonzero(self.ok[t])
        ids = ids[np.lexsort((self.idx[ids], -amount[ids]))]
        hot = ids[:300]
        allp = defaultdict(list)
        for j in ids:
            if g[j] >= 0 and len(allp[g[j]]) < 16:
                allp[g[j]].append(int(j))
        full = t >= m.first + 9
        rho = None
        if full:
            x = self.bars[t - 9 : t + 1, hot].transpose(1, 0, 2).reshape(len(hot), -1)
            rho = correlations(x)
        for k in targets:
            ind = [j for j in allp[g[k]] if j != k][:15]
            extra = []
            if full and k in hot and g[k] >= 0:
                u = np.where(hot == k)[0][0]
                pos = np.flatnonzero((rho[u] >= 0.30) & (g[hot] != g[k]) & (g[hot] >= 0))
                pos = pos[np.lexsort((self.idx[hot[pos]], -rho[u, pos]))]
                extra = hot[pos[:7]].tolist()
            hybrid = (ind[:8] + extra + ind[8:])[:15]
            for mode, peers in zip(MODES, [ind, hybrid], strict=False):
                assert k not in peers and len(set(peers)) == len(peers) <= 15
                yield k, mode, [k] + peers, bool(k in hot), len(extra) if mode == "HYBRID15" else 0

    def pulses(self, t, ids):
        if t < self.m.first + 9:
            return [], []
        x = self.ex[t - 9 : t + 1, ids, :]
        hits = self.imp[t - 9 : t + 1, ids, :46]
        y = x[:, :, 1:47] + x[:, :, 2:48]
        events = []
        for d, j, bar in zip(*np.nonzero(hits), strict=False):
            if j == 0:
                mask = np.isfinite(y[d, 1:, bar])
                if mask.sum() < 5:
                    continue
                val = y[d, 1:, bar][mask].mean()
                n = int(mask.sum())
            else:
                val = y[d, 0, bar]
                n = 1
                if not np.isfinite(val):
                    continue
            events.append([int(d), int(j), int(bar), float(val), n])
        return [a for a in events if a[1] == 0], [a for a in events if a[1] != 0]
