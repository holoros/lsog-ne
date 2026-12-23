#!/usr/bin/env python3
"""Histogram of one band of an integer score raster (for area-matched cutoffs). Aggregate output only.
Usage: score_histogram.py RASTER OUT.npy [--band 1] [--nodata 65535] [--max 10000]"""
import argparse, numpy as np, rasterio
p = argparse.ArgumentParser(); p.add_argument("raster"); p.add_argument("out"); p.add_argument("--band", type=int, default=1)
p.add_argument("--nodata", type=int, default=65535); p.add_argument("--max", type=int, default=10000); a = p.parse_args()
h = np.zeros(a.max + 1, dtype=np.int64); nd = tot = 0
with rasterio.open(a.raster) as ds:
    for _, w in ds.block_windows(a.band):
        x = ds.read(a.band, window=w); tot += x.size; m = x != a.nodata; nd += int((~m).sum())
        h += np.bincount(np.minimum(x[m], a.max), minlength=a.max + 1)[:a.max + 1]
np.save(a.out, h); print("cells", tot, "valid", int(h.sum()), "nodata", nd)
