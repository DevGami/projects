"""
src/explainability/loho.py
===========================
Leave-One-Hospital-Out (LOHO) generalization analysis.

For each site, trains on all other sites' training rows and evaluates on
that site's test rows. Uses the pre-tuned best_params from FREEZE.json
(no re-tuning inside this function — re-tuning is an optional path
controlled by config.yaml loho.retune_inside_fold).

Outputs: results/loho/loho_summary.csv
"""
from __future__ import annotations

import json
import logging
import warnings
from pathlib import Path
from typing import Dict, List

import joblib
import numpy as np
import pandas as pd
import yaml
from sklearn.metrics import roc_auc_score

log = logging.getLogger(__name__)

_MIN_NEG_RELIABLE = 20  # warn if fewer negatives in held-out site

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _site_split(df_train: pd.DataFrame, held_out_site: str):
    """Split training rows by site (hold-out site rows are the val set here)."""
    mask = df_train["site"] == held_out_site
    return df_train[~mask], df_train[mask]


def _fit_and_score(
    pipe,
    X_tr: pd.DataFrame,
    y_tr: pd.Series,
    X_val: pd.DataFrame,
    y_val: pd.Series,
    site: str,
    model_name: str,
    min_neg: int,
) -> Dict:
    """Fit pipeline on inner-train, score on held-out site."""
    if len(y_val) == 0:
        log.warning("LOHO %s site=%s: zero validation rows — skipping", model_name, site)
        return None

    n_neg_val = int((y_val == 0).sum())
    n_pos_val = int(y_val.sum())
    unreliable = n_neg_val < min_neg

    if unreliable:
        log.warning(
            "LOHO %s site=%s: only %d negatives in held-out — AUC unreliable (< %d threshold)",
            model_name, site, n_neg_val, min_neg,
        )

    if len(y_val.unique()) < 2:
        log.warning("LOHO %s site=%s: only one class in held-out — AUC undefined", model_name, site)
        return {
            "model": model_name, "held_out_site": site,
            "n_train": len(y_tr), "n_val": len(y_val),
            "n_val_pos": n_pos_val, "n_val_neg": n_neg_val,
            "auc": float("nan"), "unreliable": True,
            "unreliable_reason": "single_class",
        }

    import pickle
    pipe_clone = pickle.loads(pickle.dumps(pipe))  # deep copy
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pipe_clone.fit(X_tr, y_tr)

    probs = pipe_clone.predict_proba(X_val)[:, 1]
    auc = roc_auc_score(y_val, probs)

    return {
        "model": model_name,
        "held_out_site": site,
        "n_train": len(y_tr),
        "n_val": len(y_val),
        "n_val_pos": n_pos_val,
        "n_val_neg": n_neg_val,
        "auc": round(float(auc), 4),
        "unreliable": unreliable,
        "unreliable_reason": "few_negatives" if unreliable else "",
    }


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run_loho(
    project_root: Path,
    models_dir: Path,
    feature_cols: List[str],
) -> pd.DataFrame:
    """
    Run LOHO for all sites and the two XAI models (RF, XGB) plus LR.
    Returns a DataFrame and writes results/loho/loho_summary.csv.
    """
    root = Path(project_root)
    cfg = yaml.safe_load((root / "config.yaml").read_text())
    loho_cfg = cfg.get("loho", {})
    min_neg = loho_cfg.get("sites_flag_unreliable_below_negatives", _MIN_NEG_RELIABLE)

    # Load FREEZE for best_params and threshold
    freeze = json.loads((root / "results" / "FREEZE.json").read_text())
    thresholds = freeze["thresholds"]

    # Load training data (allowed — not test set)
    from src.data.loader import load_train
    df_train = load_train()
    y_train_all = df_train["target"]
    X_train_all = df_train[feature_cols]
    df_train_full = df_train.copy()

    sites = sorted(df_train["site"].unique())
    log.info("LOHO: sites = %s", sites)

    xai_models = cfg.get("xai", {}).get("explain_models", ["rf", "xgb"])
    loho_models = xai_models + ["lr"]  # always include LR as reference

    rows = []
    for model_name in loho_models:
        mp = Path(models_dir) / f"{model_name}_train_fit.joblib"
        if not mp.exists():
            log.warning("LOHO: model %s not found at %s — skipping", model_name, mp)
            continue
        pipe = joblib.load(mp)

        for site in sites:
            log.info("  LOHO: held_out=%s  model=%s", site, model_name)
            inner_tr, inner_val = _site_split(df_train_full, site)
            X_tr = inner_tr[feature_cols]
            y_tr = inner_tr["target"]
            X_val = inner_val[feature_cols]
            y_val = inner_val["target"]

            row = _fit_and_score(
                pipe, X_tr, y_tr, X_val, y_val,
                site=site, model_name=model_name, min_neg=min_neg,
            )
            if row is not None:
                rows.append(row)

    df = pd.DataFrame(rows)

    out_dir = root / "results" / "loho"
    out_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_dir / "loho_summary.csv", index=False)
    log.info("LOHO complete. loho_summary.csv written (%d rows).", len(df))

    # Print summary
    for model_name in loho_models:
        sub = df[df["model"] == model_name]
        if sub.empty:
            continue
        reliable = sub[~sub["unreliable"]]
        log.info(
            "  %s: reliable LOHO AUC %s (sites: %s) | flagged: %s",
            model_name,
            reliable["auc"].round(3).tolist() if not reliable.empty else "none",
            reliable["held_out_site"].tolist() if not reliable.empty else "none",
            sub[sub["unreliable"]]["held_out_site"].tolist(),
        )

    return df
