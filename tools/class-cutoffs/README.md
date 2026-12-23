# Class cutoffs for a continuous LSOG score raster

A probability raster has no single correct cutoff. These scripts estimate a cutoff for each ordered class (transitioning or better, late-successional or old growth, old growth) from independent sources and report each with a bootstrap interval.

1. `score_histogram.py` builds the histogram of one raster band.
2. `point_class_cutoffs.py` finds the cutoff that maximizes sensitivity plus specificity (Youden J) at classified field points, with a bootstrap of site clusters (single linkage, 2 km by default).
3. `combine_cutoffs.py` adds the area-matched cutoff (the cutoff at which the share of valid cells equals a design-based share of forest land, with draws from its standard error), accepts optional fixed estimates from other sources, and reports the median across sources.

```bash
python3 score_histogram.py v10.tif hist.npy --band 1
python3 point_class_cutoffs.py points.csv v10.tif out --class-col occ_class
python3 combine_cutoffs.py out hist.npy --share T_or_better=11.84,0.59 --share LS_or_OG=1.26,0.20 --share OG=0.10,0.06
```

Requires numpy, pandas, scipy, rasterio and the GDAL command-line tools.

## Result for the Maine v10 ensemble, band 1 (22 December 2026)

`v10_band1_class_cutoffs_AGG.csv` holds the cutoffs on the 0 to 1 scale with 95 percent intervals.

| Class | Field points (Youden J) | US Forest Service FIA area match |
|---|---|---|
| Transitioning or better | 0.042 (0.023 to 0.056) | 0.064 (0.060 to 0.069) |
| Late-successional or old growth | 0.064 (0.045 to 0.092) | 0.18 (0.17 to 0.20) |
| Old growth | 0.082 (0.081 to 0.17) | 0.30 (0.27 to 0.37) |

The field-point cutoffs flag 19.7, 11.8 and 8.1 percent of valid cells against FIA shares of 11.84, 1.26 and 0.10 percent. The field points were chosen to include the classes, and one ensemble member comes from a model series fitted with the same points, so those cutoffs are likely optimistic. Use the area match for area statements. The old-growth row rests on 3 FIA plots and 24 field points.

## Data handling

Field points and inventory plot coordinates are not in this repository. `point_class_cutoffs.py` reads a points file where it is stored and writes aggregates only. No per-plot or per-parcel values are written by any script here.

The committed scripts take paths as arguments. On 23 December 2026 they reproduced both the area-matched and the field-point cutoffs of the 22 December run exactly.

## Held-out check at ecoreserve plots (23 December 2026)

A check registered before any value was read: v10 band 1 at 739 Maine Natural Areas Program ecoreserve plots, against two structural labels from current tree lists (basal area in trees of 40 cm dbh or more at least 12.535 m2 ha-1, 176 plots; basal area in trees of 51 cm or more at least 9.18 m2 ha-1, 64 plots). AUC was 0.72 (95% interval 0.68 to 0.76) and 0.75 (0.70 to 0.80), well below the in-sample field-point values. The best-separating cutoffs were 0.067 and 0.059, so the 0.064 field-point cutoff transfers in location (Youden J 0.32 against a best of 0.33), with sensitivity 0.70 and specificity 0.62 for the first label. At the FIA area-match cutoff of 0.18 sensitivity falls to 0.22 with specificity 0.94. The plots are a purposive sample on conserved land and the labels are structural proxies.
