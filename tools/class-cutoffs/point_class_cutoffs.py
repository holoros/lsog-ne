#!/usr/bin/env python3
"""Youden J cutoffs of a score raster for ordered field classes, with a site-cluster bootstrap.
The points file (columns lon, lat, class column) may be restricted: it is read here and only aggregates are written
(cutoffs, sensitivity, specificity, AUC, bootstrap cutoff draws). Needs gdallocationinfo on PATH.
Usage: point_class_cutoffs.py POINTS.csv RASTER OUTDIR [--class-col occ_class] [--scale 10000] [--band 1]
       [--order "Not LS,Trans LS,LS,Old-growth"] [--names "T_or_better,LS_or_OG,OG"] [--link-m 2000] [--boot 2000] [--seed 20261222]"""
import argparse, os, subprocess, numpy as np, pandas as pd
from rasterio.warp import transform
from scipy.cluster.hierarchy import linkage, fcluster
p = argparse.ArgumentParser(); p.add_argument("points"); p.add_argument("raster"); p.add_argument("outdir")
p.add_argument("--class-col", default="occ_class"); p.add_argument("--scale", type=float, default=1e4); p.add_argument("--band", type=int, default=1)
p.add_argument("--nodata", type=float, default=65535); p.add_argument("--order", default="Not LS,Trans LS,LS,Old-growth")
p.add_argument("--names", default="T_or_better,LS_or_OG,OG"); p.add_argument("--metric-epsg", type=int, default=3979)
p.add_argument("--link-m", type=float, default=2000); p.add_argument("--boot", type=int, default=2000); p.add_argument("--seed", type=int, default=20261222)
a = p.parse_args(); os.makedirs(a.outdir, exist_ok=True)
d = pd.read_csv(a.points); order = a.order.split(","); names = a.names.split(","); assert len(names) == len(order) - 1
o = subprocess.run(f"gdallocationinfo -valonly -b {a.band} -wgs84 {a.raster}", shell=True, input="\n".join(f"{x} {y}" for x, y in zip(d.lon, d.lat)),
                   capture_output=True, text=True).stdout.split("\n")
v = np.array([float(x) if x.strip() else np.nan for x in o[:len(d)]]); v[v == a.nodata] = np.nan
x, y = transform("EPSG:4326", f"EPSG:{a.metric_epsg}", list(d.lon.values), list(d.lat.values))
d["site"] = fcluster(linkage(np.column_stack([x, y]), "single"), t=a.link_m, criterion="distance")
d["s"] = v / a.scale; n0 = len(d); d = d[np.isfinite(d.s)].reset_index(drop=True); d["y"] = d[a.class_col].map({k: i for i, k in enumerate(order)})
assert d.y.notna().all(), "unmapped class label"; print("points", n0, "with a raster value", len(d), d[a.class_col].value_counts().to_dict())
grid = np.linspace(0.0, 1.0, 1001)
def youden(s, pos):
    P, N = s[pos], s[~pos]
    if len(P) < 3 or len(N) < 3: return (np.nan,) * 4
    sens = (P[None, :] >= grid[:, None]).mean(1); spec = (N[None, :] < grid[:, None]).mean(1); j = sens + spec - 1
    k = np.where(j == j.max())[0]; k = k[len(k) // 2]     # middle of the tied maxima
    r = pd.Series(np.r_[P, N]).rank().values; auc = (r[:len(P)].sum() - len(P) * (len(P) + 1) / 2) / (len(P) * len(N))
    return grid[k], sens[k], spec[k], auc
sites = d.site.unique(); G = {s: d[d.site == s] for s in sites}; rng = np.random.default_rng(a.seed); rows = []; draws = {}
for thr, name in enumerate(names, start=1):
    pt = youden(d.s.values, (d.y >= thr).values); bs = []
    for _ in range(a.boot):
        bd = pd.concat([G[s] for s in rng.choice(sites, len(sites))]); r = youden(bd.s.values, (bd.y >= thr).values)
        if np.isfinite(r[0]): bs.append(r[0])
    bs = np.array(bs); draws[name] = bs
    rows.append(dict(contrast=name, n_pos=int((d.y >= thr).sum()), n_neg=int((d.y < thr).sum()), n_sites=len(sites), cutoff=pt[0], sens=pt[1], spec=pt[2], auc=pt[3],
                     boot_median=np.median(bs), lo95=np.percentile(bs, 2.5), hi95=np.percentile(bs, 97.5), n_boot=len(bs)))
A = pd.DataFrame(rows); A.to_csv(f"{a.outdir}/point_class_cutoffs_AGG.csv", index=False); np.savez(f"{a.outdir}/point_cutoff_boot_AGG.npz", **draws); print(A.round(4).to_string())
