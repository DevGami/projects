"""
src/explainability/fairness.py
================================
OOF-based fairness analysis.
Groups: sex (0/1) and age bins (<50, 50-60, 60+).
Source: pooled OOF predictions (training data only, no test access).

Outputs: results/fairness/fairness_summary.csv
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd
import yaml
from sklearn.metrics import roc_auc_score, f1_score, recall_score, precision_score

log = logging.getLogger(__name__)


def _metric_row(y_true: np.ndarray, y_prob: np.ndarray, group_name: str, group_val, n: int, cfg: dict,
               threshold: float = 0.5) -> Dict:
    """Compute fairness metrics for one subgroup using the specified operating threshold."""
    y_pred = (y_prob >= threshold).astype(int)
    n_pos = int(y_true.sum())
    n_neg = n - n_pos

    min_n = cfg.get("min_n", 30)
    min_per_class = cfg.get("min_per_class", 10)
    too_small = n < min_n or n_pos < min_per_class or n_neg < min_per_class
    has_both_classes = len(np.unique(y_true)) > 1

    row = {
        "group": group_name,
        "group_value": str(group_val),
        "n": n,
        "n_pos": n_pos,
        "n_neg": n_neg,
        "too_small": too_small,
    }

    if not has_both_classes or too_small:
        reason = "single_class" if not has_both_classes else "too_small"
        log.warning("Fairness %s=%s: %s (%d rows) — metrics suppressed", group_name, group_val, reason, n)
        for m in ["roc_auc", "recall", "precision", "f1"]:
            row[m] = float("nan")
        row["suppressed_reason"] = reason
    else:
        row["roc_auc"] = round(float(roc_auc_score(y_true, y_prob)), 4)
        row["recall"] = round(float(recall_score(y_true, y_pred, zero_division=0)), 4)
        row["precision"] = round(float(precision_score(y_true, y_pred, zero_division=0)), 4)
        row["f1"] = round(float(f1_score(y_true, y_pred, zero_division=0)), 4)
        row["suppressed_reason"] = ""

    return row


def run_fairness(project_root: Path) -> pd.DataFrame:
    """
    Compute OOF fairness metrics for sex and age_bins subgroups.
    Reads OOF prediction parquets (no test-set access).
    Writes results/fairness/fairness_summary.csv.
    """
    root = Path(project_root)
    cfg = yaml.safe_load((root / "config.yaml").read_text())
    fairness_cfg = cfg.get("fairness", {})
    attrs = fairness_cfg.get("attributes", {"sex": [0, 1], "age_bins": [0, 50, 60, 200]})
    min_n = fairness_cfg.get("min_n", 30)
    min_per_class = fairness_cfg.get("min_per_class", 10)
    check_cfg = {"min_n": min_n, "min_per_class": min_per_class}

    # Load OOF predictions for best XAI models
    from src.utils.freeze import verify_freeze
    freeze = verify_freeze(root)
    thresholds = freeze.get("thresholds", {})  # per-model operating thresholds from FREEZE.json
    xai_models = cfg.get("xai", {}).get("explain_models", ["rf", "xgb"])

    # Load training data for group labels
    from src.data.loader import load_train
    df_train = load_train()

    age_bins = attrs.get("age_bins", [0, 50, 60, 200])
    age_labels = [f"<{age_bins[1]}", f"{age_bins[1]}-{age_bins[2]}", f">{age_bins[2]}"]
    df_train["age_bin"] = pd.cut(
        df_train["age"], bins=age_bins, labels=age_labels, right=False, include_lowest=True
    )

    all_rows = []
    for model_name in xai_models:
        oof_f = root / "results" / "cv" / model_name / f"{model_name}_oof_predictions.parquet"
        if not oof_f.exists():
            log.warning("Fairness: OOF parquet missing for %s — skipping", model_name)
            continue

        oof = pd.read_parquet(oof_f)
        # OOF parquet row order matches df_train row order within each repeat/fold
        # Pool all repeats: use the mean probability across repeats per patient
        oof_pooled = (
            oof.groupby("row_idx")[["y_true", "p_oof"]].agg({"y_true": "first", "p_oof": "mean"})
        )
        # Align with df_train
        merged = df_train.join(oof_pooled[["p_oof"]], how="left")

        valid = merged["p_oof"].notna()
        if valid.sum() < len(merged) * 0.9:
            log.warning("Fairness %s: only %d/%d rows have OOF predictions", model_name, valid.sum(), len(merged))

        df_m = merged[valid].copy()
        y_true = df_m["target"].values
        y_prob = df_m["p_oof"].values

        # Overall
        # Use the model's frozen operating threshold, not 0.5
        model_threshold = thresholds.get(model_name, 0.5)
        log.info("Fairness %s: using operating threshold=%.2f (from FREEZE.json)", model_name, model_threshold)

        all_rows.append({
            **_metric_row(y_true, y_prob, "overall", "all", len(df_m), check_cfg, threshold=model_threshold),
            "model": model_name,
            "threshold": model_threshold,
        })

        # Sex
        for sex_val in sorted(df_m["sex"].unique()):
            mask = df_m["sex"] == sex_val
            label = "female" if sex_val == 0 else "male"
            row = _metric_row(df_m.loc[mask, "target"].values, df_m.loc[mask, "p_oof"].values,
                              "sex", label, mask.sum(), check_cfg, threshold=model_threshold)
            all_rows.append({**row, "model": model_name, "threshold": model_threshold})

        # Age bins
        for age_label in age_labels:
            mask = df_m["age_bin"] == age_label
            row = _metric_row(df_m.loc[mask, "target"].values, df_m.loc[mask, "p_oof"].values,
                              "age_bin", age_label, mask.sum(), check_cfg, threshold=model_threshold)
            all_rows.append({**row, "model": model_name, "threshold": model_threshold})

    df_out = pd.DataFrame(all_rows)
    out_dir = root / "results" / "fairness"
    out_dir.mkdir(parents=True, exist_ok=True)
    df_out.to_csv(out_dir / "fairness_summary.csv", index=False)
    log.info("Fairness analysis complete. fairness_summary.csv written (%d rows).", len(df_out))
    return df_out
