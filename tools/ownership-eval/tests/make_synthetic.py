"""Writes a small synthetic test case (random data, no real ownership or plot
information): two score rasters, late-successional polygons as GeoJSON and as a
raster, in a projected CRS."""
import json, os, sys
import numpy as np, rasterio
from rasterio.transform import from_origin
from rasterio.features import rasterize

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
rng = np.random.default_rng(42)
H, W, res = 480, 560, 30.0
tr = from_origin(500000, 5000000, res, res)
yy, xx = np.mgrid[0:H, 0:W]
polys, ids = [], np.zeros((H, W), np.int32)
for i in range(1, 41):
    r0, c0 = rng.integers(10, H - 40), rng.integers(10, W - 40)
    h, w = rng.integers(6, 25), rng.integers(6, 25)
    x0, y0 = 500000 + c0 * res, 5000000 - r0 * res
    ring = [[x0, y0], [x0 + w * res, y0], [x0 + w * res, y0 - h * res], [x0, y0 - h * res], [x0, y0]]
    polys.append({"type": "Feature", "properties": {"stand": "S%d" % i},
                  "geometry": {"type": "Polygon", "coordinates": [ring]}})
ids = rasterize([(p["geometry"], i + 1) for i, p in enumerate(polys)], out_shape=(H, W),
                transform=tr, fill=0, dtype="int32")
truth = ids > 0
base = rng.normal(0, 1, (H, W))
good = np.clip(50 + 30 * truth + 12 * base, 0, 100).astype("float32")
weak = np.clip(50 + 8 * truth + 20 * base, 0, 100).astype("float32")
good[:5, :5] = -9999
kw = dict(driver="GTiff", height=H, width=W, count=1, crs="EPSG:32619", transform=tr)
with rasterio.open(os.path.join(out, "score_good.tif"), "w", dtype="float32", nodata=-9999, **kw) as d:
    d.write(good, 1)
with rasterio.open(os.path.join(out, "score_weak.tif"), "w", dtype="float32", nodata=-9999, **kw) as d:
    d.write(weak, 1)
with rasterio.open(os.path.join(out, "stands_raster.tif"), "w", dtype="int32", **kw) as d:
    d.write(ids, 1)
json.dump({"type": "FeatureCollection", "features": polys,
           "crs": {"type": "name", "properties": {"name": "EPSG:32619"}}},
          open(os.path.join(out, "stands.geojson"), "w"))
for name, pos in (("config_vector.json", {"path": "stands.geojson", "id_field": "stand", "crs": "EPSG:32619"}),
                  ("config_raster.json", {"path": "stands_raster.tif"})):
    cfg = {"scores": [{"name": "good", "path": "score_good.tif", "min": 0, "max": 100},
                      {"name": "weak", "path": "score_weak.tif", "min": 0, "max": 100}],
           "positives": pos, "domain": {"mode": "buffer", "buffer_km": 1.0},
           "block_px": 32, "bins": 201, "output_dir": "out_" + name[7:-5],
           "bootstrap": {"draws_auc": 200, "draws_curves": 60, "draws_threshold": 40, "seed": 3,
                         "positive_unit": "polygon"}}
    json.dump(cfg, open(os.path.join(out, name), "w"), indent=1)
print("wrote", out)
