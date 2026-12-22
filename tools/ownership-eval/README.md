# lsog-ownership-eval

Evaluates gridded late-successional and old-growth (LSOG) layers against an ownership's own mapped stands. It reports the area under the ROC curve (AUC), ROC and precision-recall curves with 95% bands, and threshold metrics (sensitivity, specificity, precision, F1, MCC, kappa, Youden J) with bootstrap intervals. The bootstrap resamples whole stands and spatial blocks, so intervals reflect spatial autocorrelation rather than treating every cell as independent.

Everything runs locally on your own files. The code makes no network calls, and the only outputs are aggregate tables and one figure. No stand, polygon, or cell level values are written, so the results can usually be shared without sharing the underlying stand data.

Author: Aaron R. Weiskittel, University of Maine, Center for Research on Sustainable Forests.

## What you need

One or more score rasters on any common grid (for example the 30 m LSOG probability layers). They may differ in CRS and resolution, and each is resampled onto the first layer's grid (bilinear for float rasters, nearest for integer rasters, or set `resampling` on a score). You also need the ownership's late-successional stands as polygons (GeoJSON, or a shapefile or GeoPackage if geopandas is installed) or as a raster of integer stand ids. The domain defaults to every cell within a buffer (5 km unless set) of the stands, measured as exact distance. You can instead supply a boundary polygon or a mask raster.

Positives are cells inside the stands. Background cells are all other valid cells in the domain. Only cells valid in every layer are used when `common_mask` is true, so layers are compared on identical cells.

Choose the domain with care. Background cells near the stands but not in them are usually unmapped or younger forest, so AUC depends on how much unlike-stand area the domain includes. Report the domain with the result.

## Install and run

```bash
cd lsog-ownership-eval
pip install -r requirements.txt
python lsog_ownership_eval.py examples/config_example.json --dry-run   # sample sizes only
python lsog_ownership_eval.py examples/config_example.json
Rscript make_figure.R out "Name of ownership" out/lsog_evaluation_figure.png
```

Copy `examples/config_example.json` and edit it. Each score needs a `min` and `max` that bracket its values (for example 0 and 100, or 0 and 1), which set the binning. Set `higher_is_positive` to false for a layer where low values mean late-successional. `nodata` adds a value to treat as missing, beyond the raster's own nodata. With the default bootstrap sizes, two layers on a 10,000 by 10,000 cell grid (100 million cells) took 4 minutes and 1.4 GB of memory. Output tables list thresholds in each layer's own units with a `direction` column (`>=` flags a cell as late-successional, `<=` for layers with `higher_is_positive` false).

Set `block_px` so a block spans a few kilometers (192 pixels is 5.8 km at 30 m). Shapefile and GeoPackage input need geopandas. By default the bootstrap resamples whole stands (`positive_unit` polygon); `block` resamples grid blocks instead and suits the case where stands are not delineated.

A synthetic test case is included: `python tests/make_synthetic.py /tmp/syn`, then run either config written there.

## Outputs (in `output_dir`)

`run_summary.csv` gives the sample sizes and settings. `auc_by_layer.csv` gives AUC with a 95% interval and the difference from the first layer with its interval. `roc_pr_bands.csv` holds the curves and bands on a 0 to 1 grid. `threshold_metrics.csv` holds six threshold rules per layer (Youden J, maximum F1, maximum MCC, maximum kappa, prevalence matched, fixed false positive rate), with intervals for the Youden J rule. `threshold_crossfit.csv` holds the in-sample and held-out Youden J across random split halves, which shows how much a threshold tuned on your stands overstates performance.

## Method notes

Scores are binned into `bins` levels and positive and background histograms are accumulated per stand and per `block_px` pixel block. AUC is computed from the histograms by the rank formula, with ties counted as half. The bootstrap draws stands (or blocks, if `positive_unit` is `block`) and background blocks with replacement and reports percentile intervals. The bootstrap treats stands as independent, so closely adjacent stands will make the intervals somewhat optimistic. Interpret thresholds cautiously: they depend on prevalence in the chosen domain, and precision is not comparable across domains.
