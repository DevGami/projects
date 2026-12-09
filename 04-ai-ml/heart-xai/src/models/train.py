"""
src/models/train.py
====================
Training Agent logic:
  - Optuna TPE tuning (40 trials, objective = mean ROC-AUC over shared repeated folds)
  - Nested CV for honest generalization estimate
  - OOF predictions with frozen best params
  - Calibration (sigmoid, isotonic)
  - Operating threshold selection from OOF
  - Final model fit on full training set
  - Save all artifacts

Usage
-----
    from src.models.train import train_model
    results = train_model("rf", df_train, folds, output_dir, seed=42)
"""

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
import optuna
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import roc_auc_score, recall_score
from sklearn.model_selection import cross_val_predict

from src.preprocessing.pipeline import make_pipeline, PRIMARY_FEATURES
from src.models.search_spaces import SPACE_MAP


def _git_sha() -> str:
    """Short SHA of the current HEAD commit, or 'nogit' if not in a repo."""
    try:
        import subprocess as _sp
        r = _sp.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True,
        )
        return r.stdout.strip() if r.returncode == 0 else "nogit"
    except Exception:
        return "nogit"


def _source_hash() -> str:
    """
    8-char hash of the search-space and pipeline source files.
    Any edit to search_spaces.py or pipeline.py changes this value,
    causing Optuna to start a fresh study rather than extending a stale one.
    """
    import inspect
    from src.models import search_spaces
    from src.preprocessing import pipeline as pp
    combined = inspect.getsource(search_spaces) + inspect.getsource(pp)
    return hashlib.sha256(combined.encode()).hexdigest()[:8]


def _fold_hash(folds: list) -> str:
    """8-char hash of fold structure (train/val positions)."""
    fold_repr = str([(f["train_positions"][:3], f["val_positions"][:3]) for f in folds[:3]])
    return hashlib.sha256(fold_repr.encode()).hexdigest()[:8]


def _study_name(model_name: str, n_trials: int, seed: int, fold_hash: str) -> str:
    """
    Build a study name that encodes the full tuning configuration.
    Components:
      t<n>   - number of trials
      s<n>   - random seed
      f<h>   - fold structure hash (changes if folds are regenerated)
      p<h>   - pipeline+search-space source hash (changes if code changes)
      g<sha> - git HEAD SHA (changes on every commit)

    Any change to n_trials, seed, fold file, search_spaces.py, pipeline.py,
    or a new commit will produce a DIFFERENT study name and start fresh.
    load_if_exists=True is safe because stale studies are unreachable by name.
    """
    src_h = _source_hash()
    git_h = _git_sha()
    return f"{model_name}_t{n_trials}_s{seed}_f{fold_hash}_p{src_h}_g{git_h}"


optuna.logging.set_verbosity(optuna.logging.WARNING)
log = logging.getLogger(__name__)

TARGET_COL = "target"
FEATURE_SET = "primary"
N_TRIALS = 40
N_TRIALS_NESTED = 25
INNER_CV_SPLITS = 3


# ---------------------------------------------------------------------------
# Fold helpers
# ---------------------------------------------------------------------------

def _folds_to_sklearn(folds: List[Dict], n_total: int):
    """Convert folds.json list to sklearn-style (train_idx, val_idx) tuples."""
    for fold in folds:
        yield (
            np.array(fold["train_positions"]),
            np.array(fold["val_positions"]),
        )


def _cv_score(pipeline, X, y, folds, metric="roc_auc") -> float:
    """Mean metric over the shared folds."""
    scores = []
    for tr_idx, val_idx in _folds_to_sklearn(folds, len(X)):
        X_tr, X_val = X.iloc[tr_idx], X.iloc[val_idx]
        y_tr, y_val = y.iloc[tr_idx], y.iloc[val_idx]
        try:
            pipeline.fit(X_tr, y_tr)
            probs = pipeline.predict_proba(X_val)[:, 1]
            scores.append(roc_auc_score(y_val, probs))
        except Exception as e:
            log.warning("Fold failed: %s", e)
            scores.append(0.5)
    return float(np.mean(scores))


# ---------------------------------------------------------------------------
# Optuna objective
# ---------------------------------------------------------------------------

def _make_objective(model_name, X, y, folds, seed, best_base_params=None):
    """Return an Optuna objective function for the given model."""
    space_fn = SPACE_MAP[model_name]

    def objective(trial):
        params = space_fn(trial)
        # For stack, we need base params pre-provided
        if model_name == "stack":
            pipeline = make_pipeline(
                "stack",
                feature_set=FEATURE_SET,
                imbalance="class_weight",
                seed=seed,
                rf_params=best_base_params.get("rf"),
                xgb_params=best_base_params.get("xgb"),
                lr_params={**best_base_params.get("lr", {}), "C": params["C"]},
            )
        else:
            pipeline = make_pipeline(
                model_name,
                feature_set=FEATURE_SET,
                imbalance="class_weight",
                seed=seed,
                model_params=params,
            )
        return _cv_score(pipeline, X, y, folds)

    return objective


# ---------------------------------------------------------------------------
# Nested CV (honest generalization estimate)
# ---------------------------------------------------------------------------

def nested_cv_estimate(
    model_name: str,
    X: pd.DataFrame,
    y: pd.Series,
    outer_folds: List[Dict],
    seed: int = 42,
    n_trials: int = N_TRIALS_NESTED,
) -> Dict:
    """
    Outer = shared folds; inner = 3-fold with N_TRIALS_NESTED trials.
    Returns dict with per-outer-fold AUC and summary stats.
    """
    log.info("Nested CV for %s ...", model_name)
    fold_aucs = []

    for i, (outer_tr, outer_val) in enumerate(_folds_to_sklearn(outer_folds, len(X))):
        X_tr, X_val = X.iloc[outer_tr], X.iloc[outer_val]
        y_tr, y_val = y.iloc[outer_tr], y.iloc[outer_val]

        # Inner tuning (simple CV, no group-awareness for speed)
        from sklearn.model_selection import StratifiedKFold
        inner_cv = StratifiedKFold(n_splits=INNER_CV_SPLITS, shuffle=True, random_state=seed + i)
        inner_folds_dicts = [
            {"train_positions": tr.tolist(), "val_positions": val.tolist()}
            for tr, val in inner_cv.split(X_tr, y_tr)
        ]

        space_fn = SPACE_MAP[model_name]

        def inner_obj(trial):
            params = space_fn(trial)
            pipe = make_pipeline(model_name, feature_set=FEATURE_SET, seed=seed,
                                 model_params=params)
            return _cv_score(pipe, X_tr, y_tr, inner_folds_dicts)

        study = optuna.create_study(direction="maximize",
                                    sampler=optuna.samplers.TPESampler(seed=seed + i))
        study.optimize(inner_obj, n_trials=n_trials, show_progress_bar=False)
        best = study.best_params

        # Refit on outer train, evaluate on outer val
        pipe = make_pipeline(model_name, feature_set=FEATURE_SET, seed=seed, model_params=best)
        pipe.fit(X_tr, y_tr)
        probs = pipe.predict_proba(X_val)[:, 1]
        auc = roc_auc_score(y_val, probs)
        fold_aucs.append(auc)
        log.info("Nested fold %d: AUC=%.4f", i, auc)

    result = {
        "model": model_name,
        "nested_cv_aucs": fold_aucs,
        "mean_auc": float(np.mean(fold_aucs)),
        "std_auc": float(np.std(fold_aucs)),
        "note": "Honest nested CV estimate; outer=shared folds, inner=3-fold, 25 trials.",
    }
    log.info("Nested CV %s: mean=%.4f ± %.4f", model_name, result["mean_auc"], result["std_auc"])
    return result


# ---------------------------------------------------------------------------
# OOF predictions
# ---------------------------------------------------------------------------

def get_oof_predictions(
    model_name: str,
    X: pd.DataFrame,
    y: pd.Series,
    folds: List[Dict],
    best_params: Dict,
    seed: int = 42,
) -> pd.DataFrame:
    """
    Produce out-of-fold probability predictions using frozen best params.
    Returns DataFrame with columns [row_idx, repeat, fold, y_true, p_oof].
    """
    records = []
    for fold_dict in folds:
        tr_pos = np.array(fold_dict["train_positions"])
        val_pos = np.array(fold_dict["val_positions"])
        repeat = fold_dict.get("repeat", 0)
        fold = fold_dict.get("fold", 0)

        X_tr, X_val = X.iloc[tr_pos], X.iloc[val_pos]
        y_tr, y_val = y.iloc[tr_pos], y.iloc[val_pos]

        pipe = make_pipeline(model_name, feature_set=FEATURE_SET, seed=seed,
                             model_params=best_params)
        pipe.fit(X_tr, y_tr)
        probs = pipe.predict_proba(X_val)[:, 1]

        for i, (pos, prob) in enumerate(zip(val_pos, probs)):
            records.append({
                "row_idx": int(pos),
                "repeat": int(repeat),
                "fold": int(fold),
                "y_true": int(y_val.iloc[i]),
                "p_oof": float(prob),
            })

    return pd.DataFrame(records)


# ---------------------------------------------------------------------------
# Threshold selection from OOF
# ---------------------------------------------------------------------------

def select_operating_threshold(
    oof_df: pd.DataFrame,
    target_recall: float = 0.85,
) -> float:
    """
    Highest threshold where OOF recall >= target_recall.
    Falls back to 0.5 if no threshold meets the criterion.
    """
    thresholds = np.linspace(0.1, 0.9, 81)
    best_threshold = 0.5
    for t in thresholds[::-1]:  # start from highest
        preds = (oof_df["p_oof"] >= t).astype(int)
        try:
            rec = recall_score(oof_df["y_true"], preds, zero_division=0)
            if rec >= target_recall:
                best_threshold = float(t)
                break
        except Exception:
            pass
    log.info(
        "Operating threshold (OOF, target_recall>=%.2f): %.3f",
        target_recall, best_threshold,
    )
    return best_threshold


# ---------------------------------------------------------------------------
# Calibration
# ---------------------------------------------------------------------------

def fit_calibrators(
    base_pipeline,
    X_train: pd.DataFrame,
    y_train: pd.Series,
    seed: int = 42,
) -> Dict[str, CalibratedClassifierCV]:
    """
    Fit sigmoid and isotonic calibrators on training data only (cv=5).
    Returns dict: {'sigmoid': pipe, 'isotonic': pipe}.
    """
    calibrators = {}
    for method in ["sigmoid", "isotonic"]:
        cal = CalibratedClassifierCV(base_pipeline, method=method, cv=5)
        cal.fit(X_train, y_train)
        calibrators[method] = cal
        log.info("Calibrator (%s) fitted.", method)
    return calibrators


# ---------------------------------------------------------------------------
# Main training function
# ---------------------------------------------------------------------------

def train_model(
    model_name: str,
    df_train: pd.DataFrame,
    folds: List[Dict],
    output_dir: Path,
    seed: int = 42,
    best_base_params: Optional[Dict] = None,  # for stack
    n_trials: int = N_TRIALS,
    target_recall: float = 0.85,
    models_dir: Optional[Path] = None,
) -> Dict:
    """
    Full training workflow for one model.

    Parameters
    ----------
    model_name : 'rf', 'xgb', 'lr', 'dummy', 'stack'
    df_train : training DataFrame (features + 'target')
    folds : list of fold dicts from folds.json
    output_dir : results/cv/ directory for this model
    seed : from config
    best_base_params : for stack, provide {'rf': {...}, 'xgb': {...}, 'lr': {...}}
    n_trials : Optuna trials (40 default, 20 for LOHO)
    target_recall : OOF recall target for threshold selection

    Returns
    -------
    Dict with: best_params, nested_cv, oof_df, threshold, calibrators, trained_pipeline, timings
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    X = df_train[PRIMARY_FEATURES]
    y = df_train[TARGET_COL]

    t0 = time.time()
    results = {"model": model_name}

    # ------ Step 1: Optuna tuning ------
    if model_name == "dummy":
        best_params = {}
    else:
        log.info("Optuna tuning: %s, %d trials ...", model_name, n_trials)
        # Study name encodes config: a code/fold/seed change produces a NEW study
        # rather than silently extending an old one.
        _fhash = _fold_hash(folds)
        _sname = _study_name(model_name, n_trials, seed, _fhash)
        study = optuna.create_study(
            direction="maximize",
            sampler=optuna.samplers.TPESampler(seed=seed),
            storage=f"sqlite:///{output_dir}/{model_name}_optuna.db",
            study_name=_sname,
            load_if_exists=True,
        )
        objective = _make_objective(model_name, X, y, folds, seed, best_base_params or {})
        # n_trials means TOTAL trials, not additional.
        # If n_trials=40 and 15 trials already exist, only 25 more will run.
        already_done = len(study.trials)
        remaining = max(0, n_trials - already_done)
        if already_done > 0:
            log.info(
                "Study '%s' has %d existing trials; running %d more to reach %d total.",
                _sname, already_done, remaining, n_trials,
            )
        study.optimize(objective, n_trials=remaining, show_progress_bar=True)

        best_params = study.best_params
        best_trial_auc = study.best_value
        log.info(
            "Best params for %s: %s (AUC=%.4f)", model_name, best_params, best_trial_auc
        )

        # Save Optuna results
        trials_df = study.trials_dataframe()
        trials_df.to_csv(output_dir / f"{model_name}_optuna_trials.csv", index=False)
        results["tuning_auc_optimistic"] = best_trial_auc

    results["best_params"] = best_params
    with open(output_dir / f"{model_name}_best_params.json", "w") as f:
        json.dump({"model": model_name, "params": best_params, "seed": seed}, f, indent=2)

    # ------ Step 2: Nested CV ------
    if model_name not in ("dummy", "stack"):
        nested = nested_cv_estimate(model_name, X, y, folds, seed)
        results["nested_cv"] = nested
        nested_df = pd.DataFrame([nested])
        nested_df.to_csv(output_dir / f"{model_name}_nested_cv.csv", index=False)

    # ------ Step 3: OOF predictions ------
    log.info("Computing OOF predictions for %s ...", model_name)
    oof_df = get_oof_predictions(model_name, X, y, folds, best_params, seed)
    oof_df.to_parquet(output_dir / f"{model_name}_oof_predictions.parquet", index=False)
    results["oof_df"] = oof_df

    # OOF AUC summary — repeat-averaged (primary) and pooled (logged for reference)
    #
    # With 3x5-fold CV each patient appears 3 times in the OOF parquet.
    # Pooling all 2202 rows into one roc_auc_score() treats those 3 predictions
    # as independent, understating variance and potentially biasing the estimate.
    #
    # Primary metric: compute AUC per repeat (5-fold OOF), then average the repeats.
    # This mirrors how nested_cv_mean_auc is produced.
    repeat_aucs = []
    for rep, grp in oof_df.groupby("repeat"):
        if len(grp["y_true"].unique()) >= 2:
            repeat_aucs.append(roc_auc_score(grp["y_true"], grp["p_oof"]))
    if repeat_aucs:
        oof_auc_repeat_avg = float(np.mean(repeat_aucs))
    else:
        # Fallback: only one repeat (smoke / 1-repeat run), use pooled
        oof_auc_repeat_avg = roc_auc_score(oof_df["y_true"], oof_df["p_oof"])
    oof_auc_pooled = roc_auc_score(oof_df["y_true"], oof_df["p_oof"])
    log.info(
        "OOF AUC for %s: repeat-avg=%.4f (n_repeats=%d), pooled=%.4f",
        model_name, oof_auc_repeat_avg, len(repeat_aucs), oof_auc_pooled,
    )
    results["oof_auc"] = oof_auc_repeat_avg          # primary — reported in cv_summary
    results["oof_auc_pooled"] = oof_auc_pooled        # kept for audit
    results["oof_auc_per_repeat"] = repeat_aucs       # per-repeat list

    # ------ Step 4: Threshold from OOF ------
    threshold = select_operating_threshold(oof_df, target_recall)
    results["operating_threshold"] = threshold

    # ------ Step 5: Calibrators ------
    if model_name == "stack" and best_base_params:
        final_pipe = make_pipeline(
            "stack", feature_set=FEATURE_SET, seed=seed,
            rf_params=best_base_params.get("rf"),
            xgb_params=best_base_params.get("xgb"),
            lr_params=best_base_params.get("lr"),
        )
    else:
        final_pipe = make_pipeline(model_name, feature_set=FEATURE_SET, seed=seed,
                                   model_params=best_params)
    calibrators = fit_calibrators(final_pipe, X, y, seed)
    results["calibrators"] = calibrators

    # ------ Step 6: Final model fit on full train ------
    log.info("Fitting final model on full training set: %s ...", model_name)
    t_fit = time.time()
    if model_name == "stack" and best_base_params:
        final_pipe_fitted = make_pipeline(
            "stack", feature_set=FEATURE_SET, seed=seed,
            rf_params=best_base_params.get("rf"),
            xgb_params=best_base_params.get("xgb"),
            lr_params=best_base_params.get("lr"),
        )
    else:
        final_pipe_fitted = make_pipeline(model_name, feature_set=FEATURE_SET, seed=seed,
                                          model_params=best_params)
    final_pipe_fitted.fit(X, y)
    fit_time = time.time() - t_fit

    target_models_dir = Path(models_dir) if models_dir is not None else output_dir.parent.parent / "models"
    model_path = target_models_dir / f"{model_name}_train_fit.joblib"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(final_pipe_fitted, model_path)
    results["trained_pipeline"] = final_pipe_fitted
    results["fit_time_s"] = fit_time
    results["total_time_s"] = time.time() - t0

    log.info(
        "Training complete for %s in %.1fs (fit=%.1fs)",
        model_name, results["total_time_s"], fit_time,
    )

    # ------ Write CV summary row ------
    _write_cv_summary_row(model_name, oof_df, results, output_dir)

    return results


def _write_cv_summary_row(model_name, oof_df, results, output_dir):
    """Append a summary row to results/cv/cv_summary.csv."""
    row = {
        "model": model_name,
        "oof_auc": results.get("oof_auc", float("nan")),
        "tuning_auc_optimistic": results.get("tuning_auc_optimistic", float("nan")),
        "nested_cv_mean_auc": results.get("nested_cv", {}).get("mean_auc", float("nan")),
        "nested_cv_std_auc": results.get("nested_cv", {}).get("std_auc", float("nan")),
        "operating_threshold": results.get("operating_threshold", 0.5),
        "note": "OOF AUC uses all 15 folds; repeats are not independent.",
    }
    summary_path = output_dir / "cv_summary.csv"
    row_df = pd.DataFrame([row])
    if summary_path.exists():
        existing = pd.read_csv(summary_path)
        existing = existing[existing["model"] != model_name]  # replace if exists
        row_df = pd.concat([existing, row_df], ignore_index=True)
    row_df.to_csv(summary_path, index=False)
