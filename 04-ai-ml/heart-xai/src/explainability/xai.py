"""
src/explainability/xai.py
==========================
XAI Agent (Stage G): SHAP, LIME, agreement, stability, PDP/ICE.

Entry point: run_xai(project_root)

Reads:  results/models/*_train_fit.joblib  (via explain_readonly purpose)
        data/splits/folds.json (for train rows)
Writes: results/xai/shap_*.csv, lime_*.csv, agreement_*.csv,
        stability_*.csv, pdp_*.csv, figures/xai/*.png
"""
from __future__ import annotations

import logging
import os
import warnings
from pathlib import Path
from typing import Dict, List

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import yaml

log = logging.getLogger(__name__)

DPI = 120
N_PDP_GRID = 50


# ---------------------------------------------------------------------------
# SHAP
# ---------------------------------------------------------------------------

def _run_shap(
    pipe,
    X_bg: pd.DataFrame,
    X_explain: pd.DataFrame,
    feature_cols: List[str],
    model_name: str,
    out_dir: Path,
    aggregate_onehot: bool = True,
) -> pd.DataFrame:
    """
    Compute SHAP values for X_explain using X_bg as background.
    Aggregates one-hot columns back to original feature names if requested.
    Returns a DataFrame of mean |SHAP| per feature.
    """
    import shap

    log.info("SHAP: fitting explainer for %s (bg n=%d, explain n=%d) ...", model_name, len(X_bg), len(X_explain))

    # Get the raw sklearn pipeline's preprocessed output
    preprocessor = pipe[:-1]  # all steps except final estimator
    clf = pipe[-1]

    X_bg_t = preprocessor.transform(X_bg)
    X_exp_t = preprocessor.transform(X_explain)

    # Convert to DataFrame with transformed feature names if possible
    try:
        feature_names_out = preprocessor.get_feature_names_out()
    except Exception:
        feature_names_out = [f"f{i}" for i in range(X_bg_t.shape[1])]

    X_bg_df = pd.DataFrame(X_bg_t, columns=feature_names_out)
    X_exp_df = pd.DataFrame(X_exp_t, columns=feature_names_out)

    # TreeSHAP for tree models; KernelSHAP for LR
    try:
        explainer = shap.TreeExplainer(clf, data=X_bg_df, feature_perturbation="interventional")
        shap_vals = explainer.shap_values(X_exp_df)
        # shap v0.52+ returns (n_samples, n_features, n_classes) for binary classifiers
        if isinstance(shap_vals, np.ndarray) and shap_vals.ndim == 3:
            shap_vals = shap_vals[:, :, 1]  # positive-class SHAP values
        elif isinstance(shap_vals, list):  # older shap: list of [neg_class, pos_class]
            shap_vals = shap_vals[1]
    except Exception:
        log.info("  TreeSHAP failed, falling back to KernelSHAP ...")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            explainer = shap.KernelExplainer(
                lambda x: clf.predict_proba(pd.DataFrame(x, columns=feature_names_out))[:, 1],
                shap.sample(X_bg_df, min(100, len(X_bg_df))),
            )
            np.random.seed(42)  # KernelSHAP coalition sampling uses the global RNG; seed for run-to-run determinism
            shap_vals = explainer.shap_values(X_exp_df, nsamples=200)

    # DataFrame of SHAP values per patient per transformed feature
    shap_df = pd.DataFrame(shap_vals, columns=feature_names_out)

    # Aggregate one-hot back to original feature names
    if aggregate_onehot:
        orig_cols = list(feature_cols)
        agg_dict: Dict[str, List[str]] = {}
        for col in shap_df.columns:
            mapped = col  # default: unmapped
            # 1. Exact match
            if col in orig_cols:
                mapped = col
            else:
                col_lower = col.lower()
                for orig in orig_cols:
                    # remainder__<orig>, pipeline__<orig>, etc.
                    if col == f"remainder__{orig}" or col == f"pipeline__{orig}":
                        mapped = orig; break
                    # missingindicator: cat__missingindicator_<orig>_0.0 / _1.0
                    if f"missingindicator_{orig}" in col_lower:
                        mapped = orig; break
                    # onehotencoder: cat__<orig>_<value> or onehotencoder__<orig>_<value>
                    if f"__{orig}_" in col or col.startswith(f"{orig}_"):
                        mapped = orig; break
                    # ordinalencoder or passthrough suffixes
                    if col.endswith(f"__{orig}") or col.endswith(f"_{orig}"):
                        mapped = orig; break
            agg_dict.setdefault(mapped, []).append(col)

        agg_rows = {}
        for orig_name, src_cols in agg_dict.items():
            # Sum SHAP values across one-hot columns (signed), then take |mean|
            agg_rows[orig_name] = shap_df[src_cols].sum(axis=1).values

        shap_agg = pd.DataFrame(agg_rows)
    else:
        shap_agg = shap_df

    # Per-patient SHAP
    shap_agg["patient_idx"] = X_explain.index.to_numpy() if hasattr(X_explain, "index") else np.arange(len(shap_agg))
    shap_agg["model"] = model_name
    shap_agg.to_csv(out_dir / f"shap_{model_name}_per_patient.csv", index=False)

    # Mean |SHAP| summary
    feat_cols_agg = [c for c in shap_agg.columns if c not in ("patient_idx", "model")]
    mean_abs = shap_agg[feat_cols_agg].abs().mean().sort_values(ascending=False)
    summary = pd.DataFrame({"feature": mean_abs.index, "mean_abs_shap": mean_abs.values, "model": model_name})
    summary.to_csv(out_dir / f"shap_{model_name}_summary.csv", index=False)
    log.info("  SHAP summary written for %s (top feature: %s = %.4f)", model_name, summary.iloc[0]["feature"], summary.iloc[0]["mean_abs_shap"])

    # Bar plot
    fig, ax = plt.subplots(figsize=(7, 5))
    top10 = summary.head(10)
    ax.barh(top10["feature"][::-1], top10["mean_abs_shap"][::-1], color="#4C72B0")
    ax.set_xlabel("Mean |SHAP value|")
    ax.set_title(f"SHAP Feature Importance — {model_name.upper()}")
    ax.tick_params(labelsize=9)
    fig.tight_layout()
    fig.savefig(out_dir.parent / "figures" / "xai" / f"shap_{model_name}_bar.png", dpi=DPI)
    plt.close(fig)

    return summary, shap_agg


# ---------------------------------------------------------------------------
# LIME
# ---------------------------------------------------------------------------

def _run_lime(
    pipe,
    X_train: pd.DataFrame,
    X_explain: pd.DataFrame,
    feature_cols: List[str],
    model_name: str,
    out_dir: Path,
    n_samples: int = 5000,
    seed: int = 42,
) -> pd.DataFrame:
    """
    Run LIME on X_explain rows. Returns mean |LIME coeff| per feature.
    LIME operates on raw feature space; NaN must be imputed for the background
    array (using the pipeline's fitted imputer). predict_fn still uses the full pipeline.
    """
    import lime
    import lime.lime_tabular

    log.info("LIME: fitting explainer for %s (n_explain=%d) ...", model_name, len(X_explain))

    # Impute NaN in the background for LIME's internal distance calculations.
    # Use the pipeline's fitted SimpleImputer (step name 'simpleimputer' in ColumnTransformer).
    # Fallback: median imputation on each column.
    X_train_filled = X_train.copy()
    try:
        preprocessor = pipe[:-1]
        # Find numeric imputer in the ColumnTransformer
        for name, trans, cols in preprocessor.named_steps.get('columntransformer', preprocessor).transformers_:
            if hasattr(trans, 'statistics_'):
                for j, col in enumerate(cols):
                    if col in X_train_filled.columns:
                        X_train_filled[col] = X_train_filled[col].fillna(trans.statistics_[j])
    except Exception:
        pass
    # Final fallback: fill remaining NaN with column medians
    for col in X_train_filled.columns:
        if X_train_filled[col].isna().any():
            X_train_filled[col] = X_train_filled[col].fillna(X_train_filled[col].median())

    X_explain_filled = X_explain.copy()
    for col in X_explain_filled.columns:
        if X_explain_filled[col].isna().any():
            X_explain_filled[col] = X_explain_filled[col].fillna(X_train_filled[col].median())

    # Build categorical_features index list from the pipeline's CATEGORICAL definition
    from src.preprocessing.pipeline import CATEGORICAL
    cat_idx = [i for i, f in enumerate(feature_cols) if f in CATEGORICAL]
    # LIME indexes categorical_names[col_idx] with the integer category value as the list index.
    # Build names list padded so that index = category_value (values may be 1-based e.g. cp=1,2,3,4).
    cat_names = {}
    for i in cat_idx:
        vals = sorted(int(v) for v in X_train_filled.iloc[:, i].dropna().unique())
        max_val = max(vals)
        names_list = [""] * (max_val + 1)  # pad so index == value
        for v in vals:
            names_list[v] = str(v)
        cat_names[i] = names_list
    log.info("LIME: categorical_features=%s  (features: %s)",
             cat_idx, [feature_cols[i] for i in cat_idx])

    explainer = lime.lime_tabular.LimeTabularExplainer(
        X_train_filled.values,
        feature_names=feature_cols,
        class_names=["no_disease", "disease"],
        categorical_features=cat_idx,
        categorical_names=cat_names,
        mode="classification",
        discretize_continuous=False,
        random_state=seed,
    )

    # predict_fn uses the full pipeline (handles NaN internally via fitted imputer)
    predict_fn = lambda x: pipe.predict_proba(pd.DataFrame(x, columns=feature_cols))

    lime_rows = []
    for i, (idx, row_x) in enumerate(X_explain_filled.iterrows()):
        exp = explainer.explain_instance(
            row_x.values,
            predict_fn,
            num_features=len(feature_cols),
            num_samples=n_samples,
        )
        for feat_name, coeff in exp.as_list():
            # LIME returns descriptive strings like "age > 55"; extract feature name
            base_feat = feat_name.split(" ")[0].split(">")[0].split("<")[0].split("=")[0].strip()
            # Match to original feature
            matched = next((f for f in feature_cols if f == base_feat or base_feat.startswith(f)), base_feat)
            lime_rows.append({
                "patient_idx": idx,
                "feature": matched,
                "lime_coeff": coeff,
                "model": model_name,
            })

    lime_df = pd.DataFrame(lime_rows)
    lime_df.to_csv(out_dir / f"lime_{model_name}_per_patient.csv", index=False)

    # Summary: mean |coeff| per original feature
    summary = (
        lime_df.groupby("feature")["lime_coeff"]
        .agg(mean_abs_coeff=lambda x: x.abs().mean())
        .sort_values("mean_abs_coeff", ascending=False)
        .reset_index()
    )
    summary["model"] = model_name
    summary.to_csv(out_dir / f"lime_{model_name}_summary.csv", index=False)
    log.info("  LIME summary written for %s (top: %s = %.4f)", model_name, summary.iloc[0]["feature"], summary.iloc[0]["mean_abs_coeff"])

    return summary, lime_df


# ---------------------------------------------------------------------------
# Agreement (SHAP vs LIME)
# ---------------------------------------------------------------------------

def _agreement(
    shap_summary: pd.DataFrame,
    lime_summary: pd.DataFrame,
    model_name: str,
    top_ks: List[int],
    out_dir: Path,
) -> pd.DataFrame:
    """Jaccard overlap and Kendall-tau rank correlation at top-k."""
    import scipy.stats as stats

    shap_ranked = shap_summary.set_index("feature")["mean_abs_shap"].sort_values(ascending=False)
    lime_ranked = lime_summary.set_index("feature")["mean_abs_coeff"].sort_values(ascending=False)

    # Align on common features
    common = shap_ranked.index.intersection(lime_ranked.index)
    shap_r = shap_ranked[common].rank(ascending=False)
    lime_r = lime_ranked[common].rank(ascending=False)
    tau, p = stats.kendalltau(shap_r, lime_r)

    rows = [{"model": model_name, "metric": "kendall_tau", "value": round(float(tau), 4), "p_value": round(float(p), 4), "k": "all"}]

    for k in top_ks:
        shap_top = set(shap_ranked.head(k).index)
        lime_top = set(lime_ranked.head(k).index)
        jaccard = len(shap_top & lime_top) / len(shap_top | lime_top) if shap_top | lime_top else 0.0
        rows.append({
            "model": model_name,
            "metric": f"jaccard_top{k}",
            "value": round(float(jaccard), 4),
            "p_value": float("nan"),
            "k": k,
        })

    df = pd.DataFrame(rows)
    df.to_csv(out_dir / f"agreement_{model_name}.csv", index=False)
    log.info("  Agreement %s: tau=%.3f, Jaccard@3=%.3f, @5=%.3f", model_name, tau,
             df.loc[df["metric"] == "jaccard_top3", "value"].values[0] if "jaccard_top3" in df["metric"].values else float("nan"),
             df.loc[df["metric"] == "jaccard_top5", "value"].values[0] if "jaccard_top5" in df["metric"].values else float("nan"))
    return df


# ---------------------------------------------------------------------------
# Stability (LIME reseeding)
# ---------------------------------------------------------------------------

def _run_stability(
    pipe,
    X_explain: pd.DataFrame,
    feature_cols: List[str],
    model_name: str,
    out_dir: Path,
    n_perturb: int = 30,
    noise_sd_frac: float = 0.05,
    seed: int = 42,
) -> pd.DataFrame:
    """
    Stability: for each patient in X_explain, run LIME n_perturb times
    with different seeds and measure rank variance of top-3 features.
    Also measures mean IQR of LIME coefficients across seeds.
    """
    import lime, lime.lime_tabular, scipy.stats as stats

    rng = np.random.default_rng(seed)
    log.info("Stability: %s (%d patients x %d seeds) ...", model_name, len(X_explain), n_perturb)

    predict_fn = lambda x: pipe.predict_proba(pd.DataFrame(x, columns=feature_cols))

    # Impute NaN for LIME background (same approach as _run_lime)
    X_explain_filled = X_explain.copy()
    for col in X_explain_filled.columns:
        if X_explain_filled[col].isna().any():
            X_explain_filled[col] = X_explain_filled[col].fillna(X_explain_filled[col].median())

    from src.preprocessing.pipeline import CATEGORICAL
    cat_idx = [i for i, f in enumerate(feature_cols) if f in CATEGORICAL]
    cat_names = {}
    for i in cat_idx:
        vals = sorted(int(v) for v in X_explain_filled.iloc[:, i].dropna().unique())
        max_val = max(vals)
        names_list = [""] * (max_val + 1)
        for v in vals:
            names_list[v] = str(v)
        cat_names[i] = names_list

    explainer = lime.lime_tabular.LimeTabularExplainer(
        X_explain_filled.values,
        feature_names=feature_cols,
        class_names=["no_disease", "disease"],
        categorical_features=cat_idx,
        categorical_names=cat_names,
        mode="classification",
        discretize_continuous=False,
        random_state=seed,
    )

    rows = []
    for idx, row_x in X_explain_filled.iterrows():
        coeffs_per_seed = {}
        for s in range(n_perturb):
            exp = explainer.explain_instance(
                row_x.values,
                predict_fn,
                num_features=len(feature_cols),
                num_samples=500,  # fewer samples for speed in stability loop
            )
            for feat_name, coeff in exp.as_list():
                base = feat_name.split(" ")[0].split(">")[0].split("<")[0].strip()
                matched = next((f for f in feature_cols if f == base or base.startswith(f)), base)
                coeffs_per_seed.setdefault(matched, []).append(abs(coeff))

        # Rank consistency: top-3 feature set across seeds
        seed_top3 = []
        for s in range(n_perturb):
            ranked = sorted(coeffs_per_seed.keys(), key=lambda f: coeffs_per_seed[f][s] if s < len(coeffs_per_seed[f]) else 0, reverse=True)
            seed_top3.append(frozenset(ranked[:3]))

        # Jaccard stability: mean pairwise Jaccard of top-3 sets
        jacc_scores = []
        for i in range(len(seed_top3)):
            for j in range(i+1, len(seed_top3)):
                s1, s2 = seed_top3[i], seed_top3[j]
                jacc_scores.append(len(s1 & s2) / len(s1 | s2))

        mean_iqr = np.mean([np.percentile(v, 75) - np.percentile(v, 25) for v in coeffs_per_seed.values() if len(v) >= 4])
        rows.append({
            "patient_idx": idx,
            "model": model_name,
            "top3_jaccard_stability": round(float(np.mean(jacc_scores)), 4) if jacc_scores else float("nan"),
            "mean_coeff_iqr": round(float(mean_iqr), 4),
            "n_seeds": n_perturb,
        })

    df = pd.DataFrame(rows)
    df.to_csv(out_dir / f"stability_{model_name}.csv", index=False)
    summary_jac = df["top3_jaccard_stability"].mean()
    summary_iqr = df["mean_coeff_iqr"].mean()
    log.info("  Stability %s: mean Jaccard=%.3f, mean IQR=%.4f", model_name, summary_jac, summary_iqr)
    return df


# ---------------------------------------------------------------------------
# PDP / ICE
# ---------------------------------------------------------------------------

def _run_pdp(
    pipe,
    X_train: pd.DataFrame,
    feature_cols: List[str],
    pdp_features: List[str],
    model_name: str,
    out_dir: Path,
    n_grid: int = N_PDP_GRID,
    seed: int = 42,
) -> None:
    """Compute and plot PDP/ICE curves for specified features."""
    from sklearn.inspection import partial_dependence

    fig_dir = out_dir.parent / "figures" / "xai"
    rng = np.random.default_rng(seed)
    sample = X_train.sample(min(200, len(X_train)), random_state=42)

    for feat in pdp_features:
        if feat not in feature_cols:
            log.warning("PDP: feature %s not in feature_cols — skipping", feat)
            continue

        feat_idx = list(feature_cols).index(feat)
        try:
            result = partial_dependence(pipe, sample, features=[feat_idx], kind="both", grid_resolution=n_grid)
        except Exception as e:
            log.warning("PDP failed for %s: %s", feat, e)
            continue

        grid_vals = result["grid_values"][0]
        pdp_vals = result["average"][0]
        ice_vals = result["individual"][0]  # shape (n_samples, n_grid)

        # Save PDP values
        pd.DataFrame({"feature_value": grid_vals, "pdp": pdp_vals, "feature": feat, "model": model_name}).to_csv(
            out_dir / f"pdp_{model_name}_{feat}.csv", index=False
        )

        # Plot
        fig, ax = plt.subplots(figsize=(6, 4))
        for i in range(min(50, ice_vals.shape[0])):
            ax.plot(grid_vals, ice_vals[i], alpha=0.15, color="#888888", linewidth=0.8)
        ax.plot(grid_vals, pdp_vals, color="#D62728", linewidth=2.5, label="PDP (mean)")
        ax.set_xlabel(feat)
        ax.set_ylabel("Predicted probability")
        ax.set_title(f"PDP/ICE — {model_name.upper()} — {feat}")
        ax.legend(fontsize=8)
        note = ("Note: correlated features (e.g. oldpeak, slope) mean individual ICE lines "
                "should not be interpreted causally.")
        ax.annotate(note, xy=(0, -0.18), xycoords="axes fraction", fontsize=6, color="gray")
        fig.tight_layout()
        fig.savefig(fig_dir / f"pdp_{model_name}_{feat}.png", dpi=DPI)
        plt.close(fig)
        log.info("  PDP/ICE: %s for %s written.", model_name, feat)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def run_xai(project_root: Path) -> None:
    """
    Run full XAI stage: SHAP, LIME, agreement, stability, PDP/ICE.
    Uses explain_readonly purpose — logs to test_access.log.
    """
    root = Path(project_root)
    cfg = yaml.safe_load((root / "config.yaml").read_text())
    xai_cfg = cfg.get("xai", {})
    shap_cfg = xai_cfg.get("shap", {})
    lime_cfg = xai_cfg.get("lime", {})
    stab_cfg = xai_cfg.get("stability", {})
    agree_cfg = xai_cfg.get("agreement", {})
    pdp_features = xai_cfg.get("pdp_features", ["age", "chol", "trestbps", "thalach", "oldpeak"])
    n_patients = xai_cfg.get("n_patients", 12)
    explain_models = xai_cfg.get("explain_models", ["rf", "xgb"])
    seed = lime_cfg.get("seed", 42)

    from src.utils.freeze import verify_freeze
    freeze = verify_freeze(root)
    best_xai = freeze["best_xai_model"]

    from src.preprocessing.pipeline import PRIMARY_FEATURES
    feature_cols = PRIMARY_FEATURES

    # Load training data (not test data)
    from src.data.loader import load_train
    df_train = load_train()
    X_train = df_train[feature_cols]
    y_train = df_train["target"]

    # Sample patients for SHAP/LIME individual explanations
    rng = np.random.default_rng(seed)
    explain_idx = rng.choice(len(X_train), size=min(n_patients, len(X_train)), replace=False)
    X_explain = X_train.iloc[explain_idx]
    X_bg = X_train  # full training set as background

    # Set up output directories
    out_dir = root / "results" / "xai"
    out_dir.mkdir(parents=True, exist_ok=True)
    fig_dir = root / "results" / "figures" / "xai"
    fig_dir.mkdir(parents=True, exist_ok=True)

    models_dir = root / "results" / "models"
    import joblib

    all_shap_summaries = {}
    all_lime_summaries = {}

    for model_name in explain_models:
        mp = models_dir / f"{model_name}_train_fit.joblib"
        if not mp.exists():
            log.warning("XAI: model %s not found — skipping", model_name)
            continue

        log.info("=== XAI: %s ===", model_name.upper())
        pipe = joblib.load(mp)

        # SHAP
        shap_summary, shap_per_patient = _run_shap(
            pipe, X_bg, X_explain, list(feature_cols), model_name, out_dir,
            aggregate_onehot=shap_cfg.get("aggregate_onehot_to_original", True),
        )
        all_shap_summaries[model_name] = shap_summary

        # LIME
        lime_summary, lime_per_patient = _run_lime(
            pipe, X_train, X_explain, list(feature_cols), model_name, out_dir,
            n_samples=lime_cfg.get("num_samples", 5000),
            seed=seed,
        )
        all_lime_summaries[model_name] = lime_summary

        # Agreement
        _agreement(
            shap_summary, lime_summary, model_name,
            top_ks=agree_cfg.get("top_k", [3, 5]),
            out_dir=out_dir,
        )

        # Stability
        _run_stability(
            pipe, X_explain, list(feature_cols), model_name, out_dir,
            n_perturb=stab_cfg.get("n_perturb", 30),
            noise_sd_frac=stab_cfg.get("noise_sd_frac", 0.05),
            seed=seed,
        )

        # PDP/ICE
        _run_pdp(
            pipe, X_train, list(feature_cols), pdp_features, model_name, out_dir,
        )

    # Combined SHAP comparison plot (RF vs XGB top-10 overlap)
    if len(all_shap_summaries) >= 2:
        fig, axes = plt.subplots(1, 2, figsize=(12, 5))
        for ax, (mn, summ) in zip(axes, all_shap_summaries.items()):
            top10 = summ.head(10)
            ax.barh(top10["feature"][::-1], top10["mean_abs_shap"][::-1], color="#4C72B0")
            ax.set_xlabel("Mean |SHAP value|")
            ax.set_title(f"{mn.upper()}")
            ax.tick_params(labelsize=8)
        fig.suptitle("SHAP Feature Importance Comparison", fontsize=11)
        fig.tight_layout()
        fig.savefig(fig_dir / "shap_comparison.png", dpi=DPI)
        plt.close(fig)
        log.info("shap_comparison.png written.")

    log.info("=== XAI stage complete ===")
