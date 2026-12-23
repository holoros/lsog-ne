#!/usr/bin/env python3
"""Combine class cutoffs from independent sources: field-point Youden cutoffs (point_class_cutoffs.py), area-matched cutoffs
(score histogram plus a design-based share and its standard error), and optional fixed extra estimates. The combined value
is the median across sources, with an interval from the median taken within each bootstrap draw.
Usage: combine_cutoffs.py OUTDIR HIST.npy --share NAME=EST_PCT,SE_PCT [...] [--extra NAME=SOURCE:CUTOFF ...] [--scale 10000] [--boot 2000]"""
import argparse, numpy as np, pandas as pd
p = argparse.ArgumentParser(); p.add_argument("outdir"); p.add_argument("hist"); p.add_argument("--share", action="append", required=True)
p.add_argument("--extra", action="append", default=[]); p.add_argument("--scale", type=float, default=1e4); p.add_argument("--boot", type=int, default=2000)
p.add_argument("--seed", type=int, default=20261222); a = p.parse_args()
h = np.load(a.hist).astype(float); up = np.cumsum(h[::-1])[::-1] / h.sum() * 100     # % of valid cells with value >= k
cut_for = lambda sh: min(int(np.searchsorted(-up, -sh)), len(h) - 1) / a.scale        # smallest cutoff whose share above is <= sh
share_at = lambda c: up[int(round(c * a.scale))]
occ = np.load(f"{a.outdir}/point_cutoff_boot_AGG.npz"); O = pd.read_csv(f"{a.outdir}/point_class_cutoffs_AGG.csv").set_index("contrast")
fia = {s.split("=")[0]: tuple(float(v) for v in s.split("=")[1].split(",")) for s in a.share}
ext = {}
for s in a.extra: n, r = s.split("="); src, c = r.split(":"); ext.setdefault(n, {})[src] = float(c)
rng = np.random.default_rng(a.seed); B = a.boot; rows = []
for c in fia:
    est, se = fia[c]; fb = np.array([cut_for(s) for s in np.clip(rng.normal(est, se, B), 0.01, None)]); ob = rng.choice(occ[c], B)
    pts = {"points_youden": O.loc[c, "cutoff"], "area_match": cut_for(est), **ext.get(c, {})}
    mb = np.median(np.vstack([ob, fb] + [np.full(B, v) for v in ext.get(c, {}).values()]), axis=0); med = float(np.median(list(pts.values())))
    rows.append(dict(contrast=c, n_sources=len(pts), median_cutoff=med, lo95=float(np.percentile(mb, 2.5)), hi95=float(np.percentile(mb, 97.5)),
                     share_valid_cells_at_median_pct=share_at(med), **pts, points_lo95=O.loc[c, "lo95"], points_hi95=O.loc[c, "hi95"],
                     area_lo95=float(np.percentile(fb, 2.5)), area_hi95=float(np.percentile(fb, 97.5)),
                     share_at_points_cutoff_pct=share_at(pts["points_youden"]), share_at_area_cutoff_pct=share_at(pts["area_match"])))
A = pd.DataFrame(rows); A.to_csv(f"{a.outdir}/class_cutoffs_combined_AGG.csv", index=False); print(A.round(4).T.to_string())
