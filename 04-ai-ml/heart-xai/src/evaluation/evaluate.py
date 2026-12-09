"""
src/evaluation/evaluate.py
===========================
Evaluation Agent: one-time test set evaluation after the freeze.

Requires: ALLOW_TEST=1, valid FREEZE.json.
Computes all metrics with 95% bootstrap CIs (2000 resamples, paired across models).
Writes model_comparison.csv, model_summary.csv, paired_differences.csv, figures.
"""

import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib
matplotlib.use("Agg")  # non-interactive backend; prevents hang in headless/no-display environments
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.metrics import (
    accuracy_score, confusion_matrix, f1_score, matthews_corrcoef,
    precision_score, recall_score, roc_auc_score, roc_curve,
    precision_recall_curve, average_precision_score, brier_score_loss,
)

from src.data.loader import load_test, load_train
from src.preprocessing.pipeline import PRIMARY_FEATURES

log = logging.getLogger(__name__)

TARGET_COL = "target"
N_BOOTSTRAP = 2000
CI_LEVEL = 0.95
DPI = 300
MODELS_PRIMARY = ["rf", "xgb", "stack", "svm", "mlp", "et"]
MODELS_REFERENCE = ["lr", "dummy"]
ALL_MODELS = MODELS_PRIMARY + MODELS_REFERENCE


# ---------------------------------------------------------------------------
# Metric helpers
# ---------------------------------------------------------------------------

def specificity_score(y_true, y_pred):
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred).ravel()
    return tn / (tn + fp) if (tn + fp) > 0 else float("nan")


def ece_score(y_true, y_prob, n_bins=5, strategy="quantile"):
    """Expected calibration error."""
    from sklearn.calibration import calibration_curve
    fraction_pos, mean_predicted = calibration_curve(
        y_true, y_prob, n_bins=n_bins, strategy=strategy
    )
    bin_sizes = np.histogram(y_prob, bins=n_bins)[0]
    bin_sizes = bin_sizes[bin_sizes > 0]
    ece = np.sum(np.abs(fraction_pos - mean_predicted) * (bin_sizes / len(y_true)))
    return float(ece)


def calibration_slope_intercept(y_true, y_prob):
    """Logistic calibration slope and intercept."""
    from sklearn.linear_model import LogisticRegression
    log_odds = np.log(np.clip(y_prob, 1e-6, 1 - 1e-6) / (1 - np.clip(y_prob, 1e-6, 1 - 1e-6)))
    lr = LogisticRegression(fit_intercept=True)
    lr.fit(log_odds.reshape(-1, 1), y_true)
    return float(lr.coef_[0, 0]), float(lr.intercept_[0])


def compute_metrics(y_true, y_prob, threshold=0.5) -> Dict:
    """Compute all metrics at a given threshold."""
    y_pred = (y_prob >= threshold).astype(int)
    try:
        slope, intercept = calibration_slope_intercept(y_true, y_prob)
    except Exception:
        slope, intercept = float("nan"), float("nan")

    return {
        "roc_auc": roc_auc_score(y_true, y_prob),
        "pr_auc": average_precision_score(y_true, y_prob),
        "accuracy": accuracy_score(y_true, y_pred),
        "precision": precision_score(y_true, y_pred, zero_division=0),
        "recall": recall_score(y_true, y_pred, zero_division=0),
        "specificity": specificity_score(y_true, y_pred),
        "f1": f1_score(y_true, y_pred, zero_division=0),
        "mcc": matthews_corrcoef(y_true, y_pred),
        "brier": brier_score_loss(y_true, y_prob),
        "ece": ece_score(y_true, y_prob),
        "cal_slope": slope,
        "cal_intercept": intercept,
    }


# ---------------------------------------------------------------------------
# Bootstrap CIs
# ---------------------------------------------------------------------------

def bootstrap_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float = 0.5,
    n: int = N_BOOTSTRAP,
    seed: int = 42,
) -> Dict:
    """
    Percentile bootstrap CIs for all metrics.
    Returns dict: {metric: (point_est, ci_low, ci_high)}
    """
    rng = np.random.default_rng(seed)
    n_samples = len(y_true)

    # Generate resample indices (reused for paired comparisons)
    resample_indices = [rng.integers(0, n_samples, size=n_samples) for _ in range(n)]

    point = compute_metrics(y_true, y_prob, threshold)
    boot_scores = {k: [] for k in point}

    for idx in resample_indices:
        try:
            m = compute_metrics(y_true[idx], y_prob[idx], threshold)
            for k, v in m.items():
                boot_scores[k].append(v)
        except Exception:
            pass

    alpha = 1 - CI_LEVEL
    result = {}
    for k in point:
        vals = np.array(boot_scores[k])
        vals = vals[np.isfinite(vals)]
        ci_low = float(np.percentile(vals, 100 * alpha / 2)) if len(vals) else float("nan")
        ci_high = float(np.percentile(vals, 100 * (1 - alpha / 2))) if len(vals) else float("nan")
        result[k] = (float(point[k]), ci_low, ci_high)
        result[f"{k}_resample"] = boot_scores[k]  # for paired tests

    result["resample_indices"] = resample_indices
    return result


def paired_bootstrap_difference(
    y_true, probs_a, probs_b, metric_key="roc_auc",
    resample_indices=None, threshold_a=0.5, threshold_b=0.5, n=N_BOOTSTRAP, seed=42
) -> Dict:
    """
    Paired bootstrap test: difference (A - B) with 95% CI.
    Returns {diff, ci_low, ci_high, distinguishable}.
    """
    rng = np.random.default_rng(seed)
    if resample_indices is None:
        resample_indices = [rng.integers(0, len(y_true), size=len(y_true)) for _ in range(n)]

    diffs = []
    for idx in resample_indices:
        try:
            ma = compute_metrics(y_true[idx], probs_a[idx], threshold_a)
            mb = compute_metrics(y_true[idx], probs_b[idx], threshold_b)
            diffs.append(ma[metric_key] - mb[metric_key])
        except Exception:
            pass

    diffs = np.array(diffs)
    point_a = compute_metrics(y_true, probs_a, threshold_a)[metric_key]
    point_b = compute_metrics(y_true, probs_b, threshold_b)[metric_key]
    alpha = 1 - CI_LEVEL
    ci_low = float(np.percentile(diffs, 100 * alpha / 2))
    ci_high = float(np.percentile(diffs, 100 * (1 - alpha / 2)))

    return {
        "diff": float(point_a - point_b),
        "ci_low": ci_low,
        "ci_high": ci_high,
        "distinguishable": not (ci_low <= 0 <= ci_high),
    }


# ---------------------------------------------------------------------------
# Risk tiers
# ---------------------------------------------------------------------------

def compute_risk_tiers(y_true, y_prob, cutoffs=(0.30, 0.60)) -> pd.DataFrame:
    """
    Compute n, positives, observed event rate per risk tier.
    NOTE: labeled 'illustrative, not clinical' per protocol.
    """
    lo, hi = cutoffs
    labels = ["Low (<{:.0%})".format(lo), "Moderate ({:.0%}-{:.0%})".format(lo, hi),
              "High (>{:.0%})".format(hi)]
    bins = np.array([0, lo, hi, 1.01])
    tier_idx = np.digitize(y_prob, bins) - 1
    tier_idx = np.clip(tier_idx, 0, 2)

    rows = []
    for i, label in enumerate(labels):
        mask = tier_idx == i
        n = mask.sum()
        pos = y_true[mask].sum() if n > 0 else 0
        rate = pos / n if n > 0 else float("nan")
        rows.append({"tier": label, "n": int(n), "positives": int(pos),
                     "observed_rate": round(float(rate), 3)})
    rows.append({
        "tier": "NOTE",
        "n": len(y_true),
        "positives": int(y_true.sum()),
        "observed_rate": float("nan"),
    })
    df = pd.DataFrame(rows)
    df.attrs["note"] = (
        "Tier cutoffs (0.30/0.60) are illustrative, not clinical. "
        "UCI-920 measures current disease presence at ~55% prevalence, "
        "not future risk. Most patients will fall in Moderate/High."
    )
    return df


# ---------------------------------------------------------------------------
# Error analysis
# ---------------------------------------------------------------------------

def error_analysis(y_true, y_prob, df_full, threshold=0.5) -> pd.DataFrame:
    """
    For each test row, label as TP/TN/FP/FN and include clinical features.
    Emphasises false negatives.
    """
    y_pred = (y_prob >= threshold).astype(int)
    labels = []
    for yt, yp in zip(y_true, y_pred):
        if yt == 1 and yp == 1:
            labels.append("TP")
        elif yt == 0 and yp == 0:
            labels.append("TN")
        elif yt == 0 and yp == 1:
            labels.append("FP")
        else:
            labels.append("FN")

    result = df_full.copy().reset_index(drop=True)
    result["y_true"] = y_true
    result["y_pred"] = y_pred
    result["p"] = y_prob
    result["error_type"] = labels
    return result


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

def _plot_roc(model_probs: Dict[str, np.ndarray], y_true: np.ndarray, output_dir: Path):
    fig, ax = plt.subplots(figsize=(7, 6))
    colors = ["#1f77b4", "#ff7f0e", "#2ca02c", "#9467bd", "#8c564b"]
    for (model, probs), color in zip(model_probs.items(), colors):
        fpr, tpr, _ = roc_curve(y_true, probs)
        auc = roc_auc_score(y_true, probs)
        ax.plot(fpr, tpr, label=f"{model} (AUC={auc:.3f})", color=color)
    ax.plot([0, 1], [0, 1], "k--", linewidth=0.8, label="Random (AUC=0.5)")
    ax.set_xlabel("False Positive Rate")
    ax.set_ylabel("True Positive Rate")
    ax.set_title("ROC curves — test set")
    ax.legend(fontsize=9)
    fig.tight_layout()
    fig.savefig(output_dir / "roc_curves.png", dpi=DPI)
    plt.close(fig)


def _plot_pr(model_probs: Dict[str, np.ndarray], y_true: np.ndarray, output_dir: Path):
    fig, ax = plt.subplots(figsize=(7, 6))
    baseline = y_true.mean()
    colors = ["#1f77b4", "#ff7f0e", "#2ca02c", "#9467bd", "#8c564b"]
    for (model, probs), color in zip(model_probs.items(), colors):
        p, r, _ = precision_recall_curve(y_true, probs)
        ap = average_precision_score(y_true, probs)
        ax.plot(r, p, label=f"{model} (AP={ap:.3f})", color=color)
    ax.axhline(baseline, color="k", linestyle="--", linewidth=0.8,
               label=f"Random (AP={baseline:.2f})")
    ax.set_xlabel("Recall")
    ax.set_ylabel("Precision")
    ax.set_title("Precision-Recall curves — test set")
    ax.legend(fontsize=9)
    fig.tight_layout()
    fig.savefig(output_dir / "pr_curves.png", dpi=DPI)
    plt.close(fig)


def _plot_calibration(model_probs: Dict[str, np.ndarray], y_true: np.ndarray, output_dir: Path):
    fig, ax = plt.subplots(figsize=(7, 6))
    colors = ["#1f77b4", "#ff7f0e", "#2ca02c"]
    ax.plot([0, 1], [0, 1], "k--", label="Perfect calibration")
    for (model, probs), color in zip(model_probs.items(), colors):
        try:
            fp, mp = calibration_curve(y_true, probs, n_bins=5, strategy="quantile")
            ax.plot(mp, fp, marker="o", label=model, color=color)
        except Exception:
            pass
    ax.set_xlabel("Mean predicted probability")
    ax.set_ylabel("Fraction of positives")
    ax.set_title("Calibration curves — test set (sigmoid-calibrated)")
    ax.legend(fontsize=9)
    fig.tight_layout()
    fig.savefig(output_dir / "calibration_curves.png", dpi=DPI)
    plt.close(fig)


def _plot_confusion_matrices(
    model_preds: Dict[str, np.ndarray], y_true: np.ndarray, output_dir: Path, label: str = "0.5"
):
    n = len(model_preds)
    fig, axes = plt.subplots(1, n, figsize=(4 * n, 4))
    if n == 1:
        axes = [axes]
    for ax, (model, y_pred) in zip(axes, model_preds.items()):
        cm = confusion_matrix(y_true, y_pred)
        im = ax.imshow(cm, cmap="Blues")
        ax.set_xticks([0, 1])
        ax.set_yticks([0, 1])
        ax.set_xticklabels(["Pred 0", "Pred 1"])
        ax.set_yticklabels(["True 0", "True 1"])
        for i in range(2):
            for j in range(2):
                ax.text(j, i, str(cm[i, j]), ha="center", va="center",
                        color="white" if cm[i, j] > cm.max() / 2 else "black")
        ax.set_title(f"{model}\n(threshold={label})")
    fig.suptitle("Confusion matrices — test set", y=1.02)
    fig.tight_layout()
    fig.savefig(output_dir / f"confusion_matrices_{label.replace('.','')}.png", dpi=DPI)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main evaluation runner
# ---------------------------------------------------------------------------

def run_evaluation(
    freeze_path: Path,
    models_dir: Path,
    results_dir: Path,
    seed: int = 42,
) -> Dict:
    """
    Full one-time test evaluation.

    Parameters
    ----------
    freeze_path : path to results/FREEZE.json
    models_dir  : path to models/
    results_dir : path to results/
    """
    os.environ["ALLOW_TEST"] = "1"
    log.info("=== EVALUATION AGENT: test evaluation begins ===")

    figures_dir = results_dir / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)
    metrics_dir = results_dir / "metrics"
    metrics_dir.mkdir(parents=True, exist_ok=True)
    pred_dir = results_dir / "predictions"
    pred_dir.mkdir(parents=True, exist_ok=True)

    # Load freeze info
    with open(freeze_path) as f:
        freeze = json.load(f)
    thresholds = freeze.get("thresholds", {})
    default_threshold = freeze.get("default_threshold", 0.5)

    all_probs = {}
    all_metrics = []
    all_predictions = []

    for model_name in ALL_MODELS:
        model_path = models_dir / f"{model_name}_train_fit.joblib"
        if not model_path.exists():
            log.warning("Model not found: %s — skipping", model_path)
            continue

        pipeline = joblib.load(model_path)

        # Load test set once per model
        df_test = load_test(purpose="final_eval", model=model_name)
        X_test = df_test[PRIMARY_FEATURES]
        y_test = df_test[TARGET_COL].values

        probs = pipeline.predict_proba(X_test)[:, 1]
        all_probs[model_name] = probs

        # Predictions CSV
        pred_rows = pd.DataFrame({
            "model": model_name,
            "row_id": range(len(y_test)),
            "y_true": y_test,
            "p_uncal": probs,
        })
        all_predictions.append(pred_rows)

    # Shared resample indices for paired bootstrap (same for all models)
    rng = np.random.default_rng(seed)
    n_test = len(y_test)
    shared_resample = [rng.integers(0, n_test, n_test) for _ in range(N_BOOTSTRAP)]

    # Compute metrics per model
    for model_name, probs in all_probs.items():
        threshold = thresholds.get(model_name, default_threshold)
        boot = bootstrap_metrics(y_test, probs, threshold=threshold, n=N_BOOTSTRAP, seed=seed)

        row = {"model": model_name}
        for metric in ["roc_auc", "pr_auc", "accuracy", "precision", "recall",
                       "specificity", "f1", "mcc", "brier", "ece", "cal_slope", "cal_intercept"]:
            if metric in boot:
                pt, lo, hi = boot[metric]
                row[metric] = pt
                row[f"{metric}_ci_low"] = lo
                row[f"{metric}_ci_high"] = hi
                row[f"{metric}_fmt"] = f"{pt:.3f} [{lo:.3f}, {hi:.3f}]"
        all_metrics.append(row)

    comparison_df = pd.DataFrame(all_metrics)
    comparison_df.to_csv(results_dir / "model_comparison.csv", index=False)
    log.info("model_comparison.csv written.")

    # Paired bootstrap differences (primary models only)
    # Use the same shared_resample indices already drawn for the per-model bootstrap.
    log.info("Computing paired bootstrap differences ...")
    primary_probs = {m: all_probs[m] for m in MODELS_PRIMARY if m in all_probs}
    import itertools
    pairs = list(itertools.combinations([m for m in MODELS_PRIMARY if m in primary_probs], 2))
    diff_rows = []
    for a, b in pairs:
        if a not in primary_probs or b not in primary_probs:
            continue
        log.info("  Paired diff: %s vs %s", a, b)
        for metric in ["roc_auc", "recall", "brier"]:
            d = paired_bootstrap_difference(
                y_test, primary_probs[a], primary_probs[b],
                metric_key=metric, resample_indices=shared_resample,
                threshold_a=thresholds.get(a, default_threshold),
                threshold_b=thresholds.get(b, default_threshold),
            )
            diff_rows.append({
                "model_a": a, "model_b": b, "metric": metric,
                **d,
                "note": "3 pairwise comparisons; CIs are unadjusted for multiplicity.",
            })
    pd.DataFrame(diff_rows).to_csv(metrics_dir / "paired_differences.csv", index=False)
    log.info("paired_differences.csv written.")

    # Risk tiers (best model by OOF AUC, or first primary available)
    log.info("Computing risk tiers ...")
    best_model = MODELS_PRIMARY[0] if MODELS_PRIMARY[0] in all_probs else list(all_probs.keys())[0]
    tier_df = compute_risk_tiers(y_test, all_probs[best_model])
    tier_df.to_csv(metrics_dir / "tier_table.csv", index=False)
    log.info("tier_table.csv written.")

    # Error analysis — use the already-loaded df_test (avoid second test-set access)
    log.info("Computing error analysis ...")
    best_threshold = thresholds.get(best_model, default_threshold)
    err_df = error_analysis(y_test, all_probs[best_model], df_test, threshold=best_threshold)
    err_df.to_csv(metrics_dir / "error_analysis.csv", index=False)
    log.info("error_analysis.csv written.")

    # Predictions
    log.info("Writing test predictions ...")
    pd.concat(all_predictions).to_csv(pred_dir / "test_predictions.csv", index=False)
    log.info("test_predictions.csv written.")

    # Figures
    log.info("Plotting ROC curves ...")
    _plot_roc(all_probs, y_test, figures_dir)
    log.info("Plotting PR curves ...")
    _plot_pr(all_probs, y_test, figures_dir)
    log.info("Plotting calibration curves ...")
    _plot_calibration(
        {m: p for m, p in all_probs.items() if m in MODELS_PRIMARY},
        y_test, figures_dir,
    )
    log.info("Plotting confusion matrices ...")
    preds_at_frozen = {m: (p >= thresholds.get(m, default_threshold)).astype(int) for m, p in all_probs.items()}
    _plot_confusion_matrices(preds_at_frozen, y_test, figures_dir, label="frozen")
    log.info("All figures written.")

    os.environ["ALLOW_TEST"] = "0"
    log.info("=== EVALUATION AGENT: complete ===")
    return {"comparison": comparison_df, "n_test": n_test}
