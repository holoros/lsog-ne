#!/usr/bin/env Rscript
# Four-panel summary figure from the aggregate tables written by
# lsog_ownership_eval.py: ROC and precision-recall curves with 95% bootstrap
# bands, AUC with intervals, and Youden J. Usage:
#   Rscript make_figure.R out_dir "Ownership name" figure.png
suppressPackageStartupMessages({library(data.table); library(ggplot2); library(patchwork)})
a <- commandArgs(TRUE)
od <- a[1]; own <- if (length(a) >= 2) a[2] else "ownership"
fn <- if (length(a) >= 3) a[3] else file.path(od, "lsog_evaluation_figure.png")
b  <- fread(file.path(od, "roc_pr_bands.csv"))
au <- fread(file.path(od, "auc_by_layer.csv"))
th <- fread(file.path(od, "threshold_metrics.csv"))[rule == "Youden J"]
th[, J := sens + spec - 1]
sm <- fread(file.path(od, "run_summary.csv"))
lay <- au$layer
pal <- setNames(c("#1A3D28", "#C5A55A", "#2E75B6", "#B5483A", "#6A4C93", "#2A9D8F",
                  "#E76F51", "#8AB17D")[seq_along(lay)], lay)
b[, layer := factor(layer, lay)]; au[, layer := factor(layer, lay)]; th[, layer := factor(layer, lay)]
base <- theme_classic(base_size = 13) +
  theme(legend.position = "none", axis.text = element_text(colour = "black"),
        plot.tag = element_text(face = "bold"))
pA <- ggplot(b, aes(grid, tpr, colour = layer, fill = layer)) +
  geom_abline(slope = 1, intercept = 0, colour = "grey55", linetype = 2) +
  geom_ribbon(aes(ymin = tpr_lo, ymax = tpr_hi), alpha = .22, colour = NA) + geom_line(linewidth = .9) +
  scale_colour_manual(values = pal) + scale_fill_manual(values = pal) +
  labs(x = "False positive rate", y = "True positive rate") + coord_equal() + base
pB <- ggplot(b, aes(grid, prec, colour = layer, fill = layer)) +
  geom_hline(yintercept = sm$prevalence, colour = "grey55", linetype = 2) +
  geom_ribbon(aes(ymin = prec_lo, ymax = prec_hi), alpha = .22, colour = NA) + geom_line(linewidth = .9, na.rm = TRUE) +
  scale_colour_manual(values = pal) + scale_fill_manual(values = pal) +
  labs(x = "Recall", y = "Precision") + base
pC <- ggplot(au, aes(auc, reorder(layer, auc), colour = layer)) +
  geom_errorbar(aes(xmin = auc_lo, xmax = auc_hi), orientation = "y", width = .25, linewidth = .9) + geom_point(size = 3) +
  scale_colour_manual(values = pal) + labs(x = "AUC (95% interval)", y = NULL) + base
pD <- ggplot(th, aes(J, reorder(layer, J), fill = layer)) +
  geom_col(width = .65) + scale_fill_manual(values = pal) +
  labs(x = "Youden J at its optimal threshold", y = NULL) + base
fig <- (pA | pB) / (pC | pD) + plot_annotation(tag_levels = "a") +
  plot_annotation(caption = sprintf(paste0(
    "Figure 1. Agreement of gridded layers with %s late-successional polygons. Curves show the ",
    "estimate and 95%% spatial-block bootstrap bands. Panels c and d show AUC with its interval and ",
    "Youden J. n = %s positive and %s background cells (%s positive units, %s background blocks)."),
    own, format(sm$n_positive_cells, big.mark = ","), format(sm$n_background_cells, big.mark = ","),
    sm$n_positive_units, sm$n_background_blocks),
    theme = theme(plot.caption = element_text(hjust = 0, size = 9)))
ggsave(fn, fig, width = 10.5, height = 10.5, dpi = 300, bg = "white")
cat("wrote", fn, "\n")
