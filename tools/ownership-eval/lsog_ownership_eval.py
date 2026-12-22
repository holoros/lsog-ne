#!/usr/bin/env python3
"""Evaluate gridded late-successional and old-growth (LSOG) layers against an
ownership's own mapped stands.

Everything runs locally. Only aggregate tables are written: AUC with spatial
block bootstrap intervals, ROC and precision-recall bands, and threshold
metrics. No per-cell, per-stand, or per-polygon values are ever written.

Usage:
    python lsog_ownership_eval.py config.json [--dry-run]
"""
import argparse, json, os, sys, time, warnings
import numpy as np
import pandas as pd
import rasterio
import rasterio.transform
from rasterio.features import rasterize
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_geom
from rasterio.windows import Window, transform as win_transform
from rasterio.enums import Resampling

__version__ = "0.1.0"


# ----------------------------------------------------------------- config
def load_config(path):
    with open(path) as f:
        txt = f.read()
    if path.lower().endswith((".yml", ".yaml")):
        import yaml  # optional dependency
        return yaml.safe_load(txt)
    return json.loads(txt)


def cfg_defaults(c):
    c.setdefault("bins", 1001)
    c.setdefault("block_px", 192)
    c.setdefault("common_mask", True)
    c.setdefault("output_dir", "out")
    b = c.setdefault("bootstrap", {})
    b.setdefault("draws_auc", 1000)
    b.setdefault("draws_curves", 300)
    b.setdefault("draws_threshold", 200)
    b.setdefault("seed", 1)
    b.setdefault("positive_unit", "polygon")  # "polygon" or "block"
    t = c.setdefault("thresholds", {})
    t.setdefault("fpr_target", 0.05)
    c.setdefault("domain", {"mode": "buffer", "buffer_km": 5.0})
    for s in c["scores"]:
        s.setdefault("band", 1)
        s.setdefault("higher_is_positive", True)
        s.setdefault("nodata", None)
    if "min" not in c["scores"][0] or "max" not in c["scores"][0]:
        pass
    return c


# ------------------------------------------------------------- raster I/O
class Grid:
    """Reference grid: the first score layer unless config says otherwise."""

    def __init__(self, path):
        self.src = rasterio.open(path)
        self.crs = self.src.crs
        self.transform = self.src.transform
        self.height, self.width = self.src.shape
        self.res = abs(self.transform.a)

    def same(self, src):
        return (src.crs == self.crs and src.transform == self.transform
                and src.shape == (self.height, self.width))

    def open_aligned(self, path, resampling=None):
        src = rasterio.open(path)
        if self.same(src):
            return src
        if resampling is None:
            integer = all(np.issubdtype(np.dtype(d), np.integer) for d in src.dtypes)
            resampling = Resampling.nearest if integer else Resampling.bilinear
        elif isinstance(resampling, str):
            resampling = getattr(Resampling, resampling)
        return WarpedVRT(src, crs=self.crs, transform=self.transform,
                         width=self.width, height=self.height,
                         resampling=resampling)


def read_geojson(path, crs):
    with open(path) as f:
        gj = json.load(f)
    feats = gj["features"] if gj.get("type") == "FeatureCollection" else [gj]
    return [(ft["geometry"], ft.get("properties", {})) for ft in feats if ft.get("geometry")]


def read_vector(path, layer=None, crs=None):
    """Return list of (geometry-dict, properties, crs). GeoJSON needs no extra
    packages; shapefiles and GeoPackages need geopandas."""
    if path.lower().endswith((".geojson", ".json")):
        return read_geojson(path, crs), (crs or "EPSG:4326")
    try:
        import geopandas as gpd
    except ImportError:
        sys.exit("Reading %s needs geopandas (pip install geopandas), or save "
                 "the polygons as GeoJSON, or supply a raster instead." % path)
    g = gpd.read_file(path, layer=layer) if layer else gpd.read_file(path)
    props = g.drop(columns="geometry").to_dict("records")
    geoms = [m.__geo_interface__ for m in g.geometry]
    return list(zip(geoms, props)), g.crs.to_string()


class PolygonSource:
    """Rasterise vector polygons row-band by row-band, or read a raster of ids.
    Returns int32 ids per window, 0 where no polygon."""

    def __init__(self, spec, grid):
        self.grid = grid
        self.raster = None
        self.shapes = None
        path = spec["path"]
        if path.lower().endswith((".tif", ".tiff", ".vrt", ".img")):
            self.raster = grid.open_aligned(path)
            self.band = spec.get("band", 1)
            return
        feats, vcrs = read_vector(path, spec.get("layer"), spec.get("crs"))
        idf = spec.get("id_field")
        keymap, self.shapes, self.bounds = {}, [], []
        for geom, props in feats:
            if str(vcrs) != str(grid.crs):
                try:
                    geom = transform_geom(vcrs, grid.crs, geom)
                except Exception as e:
                    sys.exit("Could not reproject the polygons from %s to %s (%s). "
                             "Check positives.crs." % (vcrs, grid.crs, e))
            key = props.get(idf) if idf else len(self.shapes)
            pid = keymap.setdefault(key, len(keymap) + 1)
            self.shapes.append((geom, pid))
            xs, ys = _coords(geom)
            self.bounds.append((min(xs), min(ys), max(xs), max(ys)))
        self.bounds = np.array(self.bounds)
        self.n_ids = len(keymap)
        gb = rasterio.transform.array_bounds(grid.height, grid.width, grid.transform)
        if (self.bounds[:, 2].max() < gb[0] or self.bounds[:, 0].min() > gb[2]
                or self.bounds[:, 3].max() < gb[1] or self.bounds[:, 1].min() > gb[3]):
            sys.exit("The stand polygons do not overlap the raster grid. Set "
                     "positives.crs to the polygons' CRS (the grid is %s)." % grid.crs)

    uid = None

    def read(self, win):
        if self.raster is not None:
            a = self.raster.read(self.band, window=win).astype(np.int64)
            a[a < 0] = 0
            if self.uid is not None:
                m = a > 0
                a[m] = np.searchsorted(self.uid, a[m]) + 1
            return a.astype(np.int32)
        tr = win_transform(win, self.grid.transform)
        h, w = int(win.height), int(win.width)
        x0, y0 = tr * (0, h)
        x1, y1 = tr * (w, 0)
        b = self.bounds
        hit = np.where((b[:, 2] >= x0) & (b[:, 0] <= x1) & (b[:, 3] >= y0) & (b[:, 1] <= y1))[0]
        if len(hit) == 0:
            return np.zeros((h, w), np.int32)
        return rasterize([self.shapes[i] for i in hit], out_shape=(h, w), transform=tr,
                         fill=0, dtype="int32")


def _coords(geom):
    xs, ys = [], []

    def walk(c):
        if isinstance(c[0], (int, float)):
            xs.append(c[0]); ys.append(c[1])
        else:
            for k in c:
                walk(k)
    walk(geom["coordinates"] if "coordinates" in geom else
         [g["coordinates"] for g in geom["geometries"]])
    return xs, ys


def count_ids(ps, grid, bs):
    """Number of distinct polygon ids. For an id raster this is one pass, and
    ids are remapped to 1..n so sparse or large ids cost no memory."""
    if ps.raster is None:
        return ps.n_ids
    u = np.zeros(0, np.int32)
    for r0 in range(0, grid.height, bs):
        win = Window(0, r0, grid.width, min(bs, grid.height - r0))
        v = ps.read(win)
        u = np.union1d(u, np.unique(v[v > 0]))
    ps.uid = u
    return len(u)


# ------------------------------------------------------------ domain mask
def build_domain(cfg, grid, ps):
    """Boolean full-grid callable via windows: returns function(win)->bool array."""
    d = cfg["domain"]
    mode = d.get("mode", "buffer")
    if mode == "boundary":
        src = PolygonSource({"path": d["path"], "layer": d.get("layer"), "crs": d.get("crs")}, grid)
        return lambda win: src.read(win) > 0
    if mode == "raster":
        src = grid.open_aligned(d["path"])
        val = d.get("value", 1)
        return lambda win: src.read(d.get("band", 1), window=win) == val
    if mode == "buffer":
        return _buffer_domain(d["buffer_km"] * 1000.0, grid, ps, cfg["block_px"])
    sys.exit("domain.mode must be boundary, raster, or buffer")


def _buffer_domain(buf_m, grid, ps, bs):
    """Cells whose centre lies within buf_m of any positive cell centre. Exact
    Euclidean distance, computed one row band at a time with a padding of
    buf_m, so memory stays small on large grids."""
    from scipy.ndimage import distance_transform_edt
    geo = bool(grid.crs and grid.crs.is_geographic)
    if geo:
        py, px0 = abs(grid.transform.e) * 110574.0, None
    else:
        fac = grid.crs.linear_units_factor[1] if grid.crs else 1.0
        px0, py = abs(grid.transform.a) * fac, abs(grid.transform.e) * fac
    pad = int(np.ceil(buf_m / py)) + 1

    def fn(win):
        r0, h = int(win.row_off), int(win.height)
        px = px0
        if geo:
            lat = grid.transform.f + grid.transform.e * (r0 + h / 2.0)
            px = abs(grid.transform.a) * 111320.0 * np.cos(np.deg2rad(lat))
        p0, p1 = max(0, r0 - pad), min(grid.height, r0 + h + pad)
        p = ps.read(Window(0, p0, grid.width, p1 - p0)) > 0
        if not p.any():
            return np.zeros((h, grid.width), bool)
        d = distance_transform_edt(~p, sampling=(py, px))
        return (d <= buf_m)[r0 - p0:r0 - p0 + h]
    return fn


def _lat_mid(grid):
    return grid.transform.f + grid.transform.e * grid.height / 2.0


# ------------------------------------------------------------- histograms
def to_bin(a, lo, hi, K, higher):
    x = np.clip(np.nan_to_num(a.astype(np.float64), nan=lo), lo, hi)
    b = np.floor((x - lo) / (hi - lo) * (K - 1) + 0.5).astype(np.int64)
    return b if higher else (K - 1 - b)


def build_hists(cfg, grid, srcs, ps, domain, log):
    K, bs = cfg["bins"], cfg["block_px"]
    L = len(cfg["scores"])
    ncb, nrb = -(-grid.width // bs), -(-grid.height // bs)
    unit = cfg["bootstrap"]["positive_unit"]
    n_ids = count_ids(ps, grid, bs) if unit == "polygon" else 0
    nP = nrb * ncb if unit == "block" else n_ids
    P = np.zeros((L, nP, K), np.int32)
    N = np.zeros((L, nrb * ncb, K), np.int32)
    colblk = np.arange(grid.width) // bs
    for rb in range(nrb):
        r0 = rb * bs
        win = Window(0, r0, grid.width, min(bs, grid.height - r0))
        ids = ps.read(win)
        pos = ids > 0
        dm = domain(win)
        if not (dm.any() or pos.any()):
            continue
        val = np.ones(ids.shape, bool)
        arrs = []
        for s, src in zip(cfg["scores"], srcs):
            a = src.read(s["band"], window=win)
            v = np.ones(a.shape, bool)
            if src.nodata is not None:
                v &= a != src.nodata
            if s["nodata"] is not None:
                v &= a != s["nodata"]
            v &= np.isfinite(a)
            arrs.append((a, v))
            if cfg["common_mask"]:
                val &= v
        for k, (s, (a, v)) in enumerate(zip(cfg["scores"], arrs)):
            vk = val if cfg["common_mask"] else v
            pm = pos & vk
            nm = dm & ~pos & vk
            b = to_bin(a, s["min"], s["max"], K, s["higher_is_positive"])
            cb = np.broadcast_to(colblk[None, :], ids.shape)
            if pm.any():
                if unit == "block":
                    P[k, rb * ncb:(rb + 1) * ncb] += np.bincount(
                        cb[pm] * K + b[pm], minlength=ncb * K).reshape(ncb, K).astype(np.int32)
                else:
                    P[k] += np.bincount((ids[pm] - 1).astype(np.int64) * K + b[pm],
                                        minlength=n_ids * K).reshape(n_ids, K).astype(np.int32)
            if nm.any():
                N[k, rb * ncb:(rb + 1) * ncb] += np.bincount(
                    cb[nm] * K + b[nm], minlength=ncb * K).reshape(ncb, K).astype(np.int32)
        if (rb + 1) % 10 == 0 or rb + 1 == nrb:
            log("row band %d / %d" % (rb + 1, nrb))
    keepN = N[0].sum(1) > 0 if cfg["common_mask"] else (N.sum((0, 2)) > 0)
    keepP = (P[0].sum(1) > 0) if cfg["common_mask"] else (P.sum((0, 2)) > 0)
    if unit == "block":
        keep = keepN | keepP
        P, N = P[:, keep], N[:, keep]
    else:
        P, N = P[:, keepP], N[:, keepN]
    return P, N


# ------------------------------------------------------------ statistics
def auc_hist(Ph, Nh):
    cn = np.cumsum(Nh) - Nh
    return float((Ph * (cn + 0.5 * Nh)).sum() / (Ph.sum() * Nh.sum()))


def curves(Ph, Nh):
    """Classify score >= t, t = 0..K."""
    TP = np.append(np.cumsum(Ph[::-1])[::-1], 0.0)
    FP = np.append(np.cumsum(Nh[::-1])[::-1], 0.0)
    nP, nN = Ph.sum(), Nh.sum()
    FN, TN = nP - TP, nN - FP
    sens, spec = TP / nP, TN / nN
    ppv = np.where(TP + FP > 0, TP / np.maximum(TP + FP, 1), np.nan)
    f1 = 2 * TP / np.maximum(2 * TP + FP + FN, 1)
    den = np.sqrt((TP + FP) * (TP + FN) * (TN + FP) * (TN + FN))
    mcc = np.where(den > 0, (TP * TN - FP * FN) / np.where(den > 0, den, 1), 0)
    n = nP + nN
    po = (TP + TN) / n
    pe = ((TP + FP) * (TP + FN) + (FN + TN) * (FP + TN)) / n ** 2
    return dict(TP=TP, FP=FP, FN=FN, TN=TN, sens=sens, spec=spec, ppv=ppv, f1=f1,
                J=sens + spec - 1, mcc=mcc, kappa=(po - pe) / (1 - pe),
                flag=(TP + FP) / n)


def valid_t(Ph, Nh):
    m = np.append((Ph + Nh) > 0, False)
    m[0] = False
    return m


def argbest(c, key, m):
    return int(np.argmax(np.where(m, c[key], -np.inf)))


def draws_weights(rng, nP, nN, n, paired):
    out = []
    for _ in range(n):
        wp = np.bincount(rng.integers(0, nP, nP), minlength=nP).astype(np.float64)
        wn = wp if paired else np.bincount(rng.integers(0, nN, nN), minlength=nN).astype(np.float64)
        out.append((wp, wn))
    return out


def auc_table(cfg, names, P, N, log):
    rng = np.random.default_rng(cfg["bootstrap"]["seed"])
    paired = cfg["bootstrap"]["positive_unit"] == "block"
    nD = cfg["bootstrap"]["draws_auc"]
    L = len(names)
    A = np.zeros((nD, L))
    for i, (wp, wn) in enumerate(draws_weights(rng, P.shape[1], N.shape[1], nD, paired)):
        for k in range(L):
            A[i, k] = auc_hist(wp @ P[k], wn @ N[k])
    est = [auc_hist(P[k].sum(0).astype(float), N[k].sum(0).astype(float)) for k in range(L)]
    rows = []
    for k, nm in enumerate(names):
        d = A[:, k] - A[:, 0]
        rows.append(dict(layer=nm, auc=est[k], auc_lo=np.percentile(A[:, k], 2.5),
                         auc_hi=np.percentile(A[:, k], 97.5),
                         diff_vs_first=est[k] - est[0], diff_lo=np.percentile(d, 2.5),
                         diff_hi=np.percentile(d, 97.5)))
    return pd.DataFrame(rows)


def band_table(cfg, names, P, N, log):
    G = np.linspace(0, 1, 101)
    rng = np.random.default_rng(cfg["bootstrap"]["seed"] + 1)
    paired = cfg["bootstrap"]["positive_unit"] == "block"
    nD = cfg["bootstrap"]["draws_curves"]
    dr = draws_weights(rng, P.shape[1], N.shape[1], nD, paired)

    def prep(c):
        fpr = 1 - c["spec"]
        o = np.argsort(fpr, kind="stable")
        roc = np.interp(G, fpr[o], c["sens"][o])
        rec, ppv = c["sens"][:-1], c["ppv"][:-1]
        o2 = np.argsort(rec, kind="stable")
        pr = np.interp(G, rec[o2], ppv[o2], left=np.nan)
        return roc, pr
    rows = []
    for k, nm in enumerate(names):
        Pk, Nk = P[k].astype(np.float32), N[k].astype(np.float32)
        roc0, pr0 = prep(curves(Pk.sum(0, dtype=np.float64), Nk.sum(0, dtype=np.float64)))
        R, Q = [], []
        for wp, wn in dr:
            a, b = prep(curves((wp.astype(np.float32) @ Pk).astype(np.float64),
                               (wn.astype(np.float32) @ Nk).astype(np.float64)))
            R.append(a); Q.append(b)
        R, Q = np.array(R), np.array(Q)
        with np.errstate(all="ignore"):
            for i, g in enumerate(G):
                rows.append(dict(layer=nm, grid=g, tpr=roc0[i],
                                 tpr_lo=np.percentile(R[:, i], 2.5), tpr_hi=np.percentile(R[:, i], 97.5),
                                 prec=pr0[i], prec_lo=np.nanpercentile(Q[:, i], 2.5),
                                 prec_hi=np.nanpercentile(Q[:, i], 97.5)))
        log("bands: " + nm)
    return pd.DataFrame(rows)


def threshold_table(cfg, names, P, N, log):
    K = cfg["bins"]
    rng = np.random.default_rng(cfg["bootstrap"]["seed"] + 2)
    paired = cfg["bootstrap"]["positive_unit"] == "block"
    nD = cfg["bootstrap"]["draws_threshold"]
    dr = draws_weights(rng, P.shape[1], N.shape[1], nD, paired)
    halves = [(rng.random(P.shape[1]) < 0.5, rng.random(N.shape[1]) < 0.5) for _ in range(nD)]
    if paired:
        halves = [(h, h) for h, _ in halves]
    fpr_t = cfg["thresholds"]["fpr_target"]
    rows, cross = [], []
    for k, nm in enumerate(names):
        s = cfg["scores"][k]
        to_score = lambda t: s["min"] + (t / (K - 1)) * (s["max"] - s["min"]) if s["higher_is_positive"] \
            else s["max"] - (t / (K - 1)) * (s["max"] - s["min"])
        Pk, Nk = P[k].astype(np.float64), N[k].astype(np.float64)
        Ph, Nh = Pk.sum(0), Nk.sum(0)
        c = curves(Ph, Nh)
        m = valid_t(Ph, Nh)
        prev = Ph.sum() / (Ph.sum() + Nh.sum())
        rules = {"Youden J": argbest(c, "J", m), "max F1": argbest(c, "f1", m),
                 "max MCC": argbest(c, "mcc", m), "max kappa": argbest(c, "kappa", m),
                 "prevalence-matched": int(np.argmin(np.where(m, np.abs(c["flag"] - prev), np.inf))),
                 "%g%% false-positive rate" % (100 * fpr_t):
                     int(np.argmin(np.where(m, np.abs((1 - c["spec"]) - fpr_t), np.inf)))}
        t0 = rules["Youden J"]
        tb, met = [], {q: [] for q in ("sens", "spec", "ppv", "f1")}
        for wp, wn in dr:
            cb = curves(wp @ Pk, wn @ Nk)
            tb.append(argbest(cb, "J", valid_t(wp @ Pk, wn @ Nk)))
            for q in met:
                met[q].append(cb[q][t0])
        for rn, t in rules.items():
            r = dict(layer=nm, rule=rn, t_bin=t, threshold=to_score(t), sens=c["sens"][t],
                     spec=c["spec"][t], ppv=c["ppv"][t], f1=c["f1"][t], mcc=c["mcc"][t],
                     kappa=c["kappa"][t], direction=(">=" if s["higher_is_positive"] else "<="),
                     balanced_accuracy=(c["sens"][t] + c["spec"][t]) / 2,
                     flagged_fraction=c["flag"][t], prevalence=prev)
            if rn == "Youden J":
                lo_, hi_ = to_score(np.percentile(tb, 2.5)), to_score(np.percentile(tb, 97.5))
                r["threshold_lo"], r["threshold_hi"] = min(lo_, hi_), max(lo_, hi_)
                for q in met:
                    r[q + "_lo"], r[q + "_hi"] = np.percentile(met[q], [2.5, 97.5])
            rows.append(r)
        ji, jo = [], []
        for hp, hn in halves:
            a = curves(Pk[hp].sum(0), Nk[hn].sum(0))
            b = curves(Pk[~hp].sum(0), Nk[~hn].sum(0))
            ta = argbest(a, "J", valid_t(Pk[hp].sum(0), Nk[hn].sum(0)))
            ji.append(a["J"][ta]); jo.append(b["J"][ta])
        cross.append(dict(layer=nm, J_in_sample=np.mean(ji), J_held_out=np.mean(jo),
                          J_held_out_sd=np.std(jo)))
        log("thresholds: " + nm)
    return pd.DataFrame(rows), pd.DataFrame(cross)


# -------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--dry-run", action="store_true",
                    help="build histograms and print sample sizes only")
    a = ap.parse_args(argv)
    warnings.filterwarnings("ignore", message="All-NaN slice")
    cfg = cfg_defaults(load_config(a.config))
    t0 = time.time()
    log = lambda m: print("[%6.0fs] %s" % (time.time() - t0, m), flush=True)
    names = [s["name"] for s in cfg["scores"]]
    for s in cfg["scores"]:
        for k in ("path", "min", "max", "name"):
            if k not in s:
                sys.exit("each score needs '%s'" % k)
    grid = Grid(cfg.get("reference_grid", cfg["scores"][0]["path"]))
    srcs = [grid.open_aligned(s["path"], s.get("resampling")) for s in cfg["scores"]]
    ps = PolygonSource(cfg["positives"], grid)
    domain = build_domain(cfg, grid, ps)
    log("grid %d x %d, crs %s" % (grid.height, grid.width, grid.crs))
    P, N = build_hists(cfg, grid, srcs, ps, domain, log)
    nPos, nNeg = int(P[0].sum()), int(N[0].sum())
    nPu, nNu = int((P[0].sum(1) > 0).sum()), int((N[0].sum(1) > 0).sum())
    log("positive cells %d, background cells %d, positive units %d, background blocks %d"
        % (nPos, nNeg, nPu, nNu))
    if nPos == 0 or nNeg == 0:
        sys.exit("No positive or no background cells after masking. Check CRS, "
                 "overlap of layers with polygons, and score nodata values.")
    if nPu < 10:
        print("WARNING: fewer than 10 positive units; bootstrap intervals will be unreliable.")
    elif nPu < 30:
        print("NOTE: fewer than 30 positive units; percentile bootstrap intervals are approximate.")
    if a.dry_run:
        return
    out = cfg["output_dir"]
    os.makedirs(out, exist_ok=True)
    pd.DataFrame([dict(
        n_positive_cells=nPos, n_background_cells=nNeg, n_positive_units=nPu,
        n_background_blocks=nNu, positive_unit=cfg["bootstrap"]["positive_unit"],
        block_px=cfg["block_px"], bins=cfg["bins"],
        draws_auc=cfg["bootstrap"]["draws_auc"], draws_curves=cfg["bootstrap"]["draws_curves"],
        draws_threshold=cfg["bootstrap"]["draws_threshold"], prevalence=nPos / (nPos + nNeg),
        version=__version__)]).to_csv(os.path.join(out, "run_summary.csv"), index=False)
    at = auc_table(cfg, names, P, N, log)
    at.round(4).to_csv(os.path.join(out, "auc_by_layer.csv"), index=False)
    print(at.round(3).to_string(index=False))
    band_table(cfg, names, P, N, log).round(5).to_csv(os.path.join(out, "roc_pr_bands.csv"), index=False)
    tt, cf = threshold_table(cfg, names, P, N, log)
    tt.round(4).to_csv(os.path.join(out, "threshold_metrics.csv"), index=False)
    cf.round(4).to_csv(os.path.join(out, "threshold_crossfit.csv"), index=False)
    log("done; aggregate tables in " + out)


if __name__ == "__main__":
    main()
