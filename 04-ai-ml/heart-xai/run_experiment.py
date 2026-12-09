"""
run_experiment.py
==================
One-command experiment runner.

Usage
-----
    python run_experiment.py --stage data
    python run_experiment.py --stage all            # stops at freeze (G2 gate)
    python run_experiment.py --stage all --approved-freeze  # runs past freeze
    python run_experiment.py --stage evaluate       # after G2 approval

Stages: data | split | tune | freeze | evaluate | explain | report | all

Human gates (the script stops and waits):
  G0 — after data stage: review data_audit.md
  G1 — after leakage tests pass: review auditor_report.md
  G2 — after freeze: review FREEZE.json (requires --approved-freeze to continue)
  G3 — after evaluation: review model_comparison.csv
"""

import argparse
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import yaml

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("run_experiment")

ROOT = Path(__file__).resolve().parent


def load_config() -> dict:
    with open(ROOT / "config.yaml") as f:
        return yaml.safe_load(f)


def _banner(msg: str):
    log.info("=" * 60)
    log.info(msg)
    log.info("=" * 60)


# ---------------------------------------------------------------------------
# Stage: data (Agent 02)
# ---------------------------------------------------------------------------

def stage_data(cfg: dict):
    _banner("STAGE: DATA — load, clean, audit, EDA")
    sys.path.insert(0, str(ROOT))

    from src.data.loader import load_raw
    from src.data.audit import run_audit
    from src.data.eda import run_eda

    df_raw = load_raw(ROOT / "data" / "raw")

    cat_cols = cfg["data"].get("categorical", [])
    results = run_audit(
        df_raw,
        output_dir=ROOT / "results" / "metrics",
        write_outputs=True,
        categorical_cols=cat_cols,
    )

    df_clean = results["df_clean"]

    # Save clean parquet
    interim_dir = ROOT / "data" / "interim"
    interim_dir.mkdir(parents=True, exist_ok=True)
    df_clean.to_parquet(interim_dir / "clean.parquet", index=False)
    log.info("Clean data saved: %d rows", len(df_clean))

    # Save processed CSV for reference
    processed_dir = ROOT / "data" / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    df_clean.to_csv(processed_dir / "clean.csv", index=False)

    # EDA on the full dataset (split hasn't happened yet — EDA agent does train-only EDA
    # after split; this is the pre-split summary)
    run_eda(df_clean, ROOT / "results" / "figures" / "eda_presplit")

    _banner("G0: DATA AUDIT COMPLETE")
    log.info("→ Review: results/metrics/data_audit.md")
    log.info("→ Check: row counts (exp. 920), per-site prevalence, impossible zeros, duplicates.")
    log.info("→ Approve before running: python run_experiment.py --stage split")

    return df_clean, results


# ---------------------------------------------------------------------------
# Stage: split (Agent 02)
# ---------------------------------------------------------------------------

def stage_split(cfg: dict):
    _banner("STAGE: SPLIT — stratified group-aware 80/20 + CV folds")

    from src.data.loader import load_clean
    from src.data.split import (
        train_test_split_grouped, make_cv_folds, save_split
    )
    from src.data.eda import run_eda

    df = load_clean()
    seed = cfg["seed"]

    train_idx, test_idx = train_test_split_grouped(
        df,
        test_size=cfg["split"]["test_size"],
        seed=seed,
        group_col="duplicate_cluster" if "duplicate_cluster" in df.columns else "sex",
    )

    df_train = df.iloc[train_idx].reset_index(drop=True)
    folds = make_cv_folds(
        df_train, train_idx,
        n_splits=cfg["cv"]["n_splits"],
        n_repeats=cfg["cv"]["n_repeats"],
        base_seed=seed,
        group_col="duplicate_cluster" if "duplicate_cluster" in df_train.columns else "sex",
    )

    test_hash, fold_hash = save_split(train_idx, test_idx, folds, ROOT / "data" / "splits")

    # EDA on train only (canonical)
    run_eda(df_train, ROOT / "results" / "figures" / "eda_train")

    log.info("Split complete. Train=%d, Test=%d", len(train_idx), len(test_idx))
    log.info("Test SHA-256: %s", test_hash)
    log.info("Next: run leakage tests → python run_experiment.py --stage audit")


# ---------------------------------------------------------------------------
# Stage: audit (Agent 04)
# ---------------------------------------------------------------------------

def stage_audit():
    _banner("STAGE: LEAKAGE AUDIT — pytest tests/test_leakage.py")

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_leakage.py", "-v", "--tb=short"],
        cwd=ROOT,
        capture_output=False,
    )

    audit_dir = ROOT / "results" / "logs"
    audit_dir.mkdir(parents=True, exist_ok=True)

    if result.returncode != 0:
        _banner("G1: AUDIT FAILED — fix failures before proceeding")
        log.error("Leakage tests FAILED. Fix the code, never edit or skip the tests.")
        sys.exit(1)
    else:
        _banner("G1: AUDIT PASSED ✓")
        log.info("→ Review: results/logs/auditor_report.md")
        log.info("→ Next: python run_experiment.py --stage tune")


# ---------------------------------------------------------------------------
# Stage: tune + train (Agent 05)
# ---------------------------------------------------------------------------

def stage_tune(cfg: dict, models_filter: list = None):
    _banner("STAGE: TRAINING -- Optuna tuning + OOF + calibration")

    from src.data.loader import load_train
    from src.data.split import load_folds
    from src.models.train import train_model

    df_train = load_train()
    folds, _ = load_folds(ROOT / "data" / "splits")
    seed = cfg["seed"]
    n_trials = cfg["tuning"]["n_trials"]
    cv_dir = ROOT / "results" / "cv"

    all_results = {}

    # Determine which models to run
    all_models = ["dummy", "lr", "rf", "xgb", "svm", "mlp", "et", "stack"]
    if models_filter:
        # Validate: stack requires base params from base models if available
        if "stack" in models_filter:
            for base in ["rf", "xgb", "lr"]:
                bp_file = cv_dir / base / f"{base}_best_params.json"
                if not bp_file.exists() and base not in models_filter:
                    log.error(
                        "Stack requires %s best_params.json but it doesn't exist. "
                        "Run rf/xgb/lr first or include them in --models.", base
                    )
                    import sys; sys.exit(1)
        run_models = models_filter
        log.info("--models filter: running only %s", run_models)
    else:
        run_models = all_models

    def _train(model_name, **kwargs):
        if model_name not in run_models:
            # Load existing results from disk if available
            summary_f = cv_dir / model_name / "cv_summary.csv"
            bp_f = cv_dir / model_name / f"{model_name}_best_params.json"
            oof_f = cv_dir / model_name / f"{model_name}_oof_predictions.parquet"
            if summary_f.exists() and bp_f.exists():
                import json, pandas as pd
                bp = json.loads(bp_f.read_text())["params"]
                s = pd.read_csv(summary_f).iloc[0]
                oof_df = pd.read_parquet(oof_f) if oof_f.exists() else None
                log.info("Skipping %s (not in --models); loading from disk.", model_name)
                return {
                    "best_params": bp,
                    "oof_auc": float(s.get("oof_auc", float("nan"))),
                    "oof_df": oof_df,
                    "operating_threshold": float(s.get("operating_threshold", 0.5)),
                }
            else:
                log.warning("Skipping %s and no disk results found.", model_name)
                return {}
        log.info("Training: %s", model_name)
        return train_model(model_name, df_train, folds, cv_dir / model_name, seed, **kwargs)

    # Reference models
    for model_name in ["lr", "dummy"]:
        all_results[model_name] = _train(model_name, n_trials=n_trials)

    # Primary models
    for model_name in ["rf", "xgb", "et", "svm", "mlp"]:
        all_results[model_name] = _train(model_name, n_trials=n_trials)

    # Stack: reads base params from already-trained models
    import json as _json
    best_base_params = {}
    for base in ["rf", "xgb", "lr", "svm", "mlp", "et"]:
        bp_f = cv_dir / base / f"{base}_best_params.json"
        if bp_f.exists():
            best_base_params[base] = _json.loads(bp_f.read_text())["params"]
        elif base in all_results:
            best_base_params[base] = all_results[base].get("best_params", {})
    all_results["stack"] = _train("stack", best_base_params=best_base_params, n_trials=n_trials)

    # XAI model selection: highest OOF AUC among tree and high-performing models
    xai_candidates = {m: all_results[m].get("oof_auc", 0) for m in ["rf", "xgb", "et", "svm", "mlp"]
                      if m in all_results and all_results[m].get("oof_auc")}
    best_xai = max(xai_candidates, key=xai_candidates.get) if xai_candidates else "rf"
    log.info("Provisional XAI model by OOF AUC: %s (%.4f) — final selection at G3 with test CIs.",
             best_xai, xai_candidates.get(best_xai, 0))

    # Save all results summary
    _save_cv_summary(all_results, cv_dir)

    return all_results, best_xai


def _save_cv_summary(all_results, cv_dir):
    import pandas as pd
    rows = []
    for model, r in all_results.items():
        rows.append({
            "model": model,
            "oof_auc": r.get("oof_auc", float("nan")),
            "nested_cv_mean_auc": r.get("nested_cv", {}).get("mean_auc", float("nan")),
            "nested_cv_std_auc": r.get("nested_cv", {}).get("std_auc", float("nan")),
            "operating_threshold": r.get("operating_threshold", 0.5),
        })
    pd.DataFrame(rows).to_csv(cv_dir / "cv_summary.csv", index=False)
    log.info("CV summary saved.")


# ---------------------------------------------------------------------------
# Stage: freeze (Agent 00 / Orchestrator)
# ---------------------------------------------------------------------------

def _load_all_results_from_disk(cv_dir) -> tuple:
    """
    Load best_params, thresholds, and best_xai from completed training artifacts on disk.
    Used when --stage freeze or --stage evaluate is run without a prior --stage tune
    in the same process (i.e., standalone invocation or after a crash).
    """
    import json as _json
    import pandas as _pd

    best_params = {}
    thresholds = {}

    for model in ["dummy", "lr", "rf", "xgb", "stack", "svm", "mlp", "et"]:
        bp_f = cv_dir / model / f"{model}_best_params.json"
        s_f  = cv_dir / model / "cv_summary.csv"
        best_params[model] = _json.loads(bp_f.read_text())["params"] if bp_f.exists() else {}
        if s_f.exists():
            thresholds[model] = float(_pd.read_csv(s_f).iloc[0]["operating_threshold"])
        else:
            thresholds[model] = 0.5

    # XAI model: the one with highest OOF AUC
    xai_aucs = {}
    for m in ["rf", "xgb", "et", "svm", "mlp"]:
        s_f = cv_dir / m / "cv_summary.csv"
        if s_f.exists():
            xai_aucs[m] = float(_pd.read_csv(s_f).iloc[0]["oof_auc"])
    best_xai = max(xai_aucs, key=xai_aucs.get) if xai_aucs else "rf"

    all_results = {
        m: {"best_params": best_params[m], "operating_threshold": thresholds[m]}
        for m in best_params
    }
    log.info("Loaded results from disk: %d models, best_xai=%s", len(all_results), best_xai)
    return all_results, best_xai


def stage_freeze(all_results: dict = None, best_xai: str = None, approved: bool = False):
    _banner("STAGE: FREEZE")

    cv_dir = ROOT / "results" / "cv"

    # If called standalone (--stage freeze) without a prior tune in this process,
    # load everything from the completed training artifacts on disk.
    if not all_results:
        log.info("all_results not provided — loading from disk (standalone freeze invocation).")
        all_results, best_xai = _load_all_results_from_disk(cv_dir)

    if not approved:
        _banner("G2: HUMAN APPROVAL REQUIRED")
        log.info("Review results/cv/cv_summary.csv and decide:")
        log.info("  - Best params per model")
        log.info("  - Operating thresholds")
        log.info("  - Best XAI model: %s", best_xai)
        log.info("When ready: re-run with --approved-freeze flag")
        sys.exit(0)

    from src.utils.freeze import write_freeze

    best_params = {m: r.get("best_params", {}) for m, r in all_results.items()}
    thresholds = {m: r.get("operating_threshold", 0.5) for m, r in all_results.items()}

    freeze = write_freeze(
        project_root=ROOT,
        best_params=best_params,
        thresholds=thresholds,
        calibration_method="isotonic",  # D-12: isotonic is primary calibrator (lower OOF Brier)
        best_xai_model=best_xai,
        approved=approved,
    )

    # Re-run audit after freeze
    _banner("Re-running leakage audit after freeze ...")
    stage_audit()

    log.info("FREEZE complete. results/FREEZE.json written.")
    log.info("G2 PASSED ✓ — Next: python run_experiment.py --stage evaluate")


# ---------------------------------------------------------------------------
# Stage: evaluate (Agent 06)
# ---------------------------------------------------------------------------

def stage_evaluate():
    _banner("STAGE: EVALUATION — one-time test evaluation")

    from src.utils.freeze import verify_freeze
    verify_freeze(ROOT)

    from src.evaluation.evaluate import run_evaluation

    result = run_evaluation(
        freeze_path=ROOT / "results" / "FREEZE.json",
        models_dir=ROOT / "results" / "models",
        results_dir=ROOT / "results",
    )

    _banner("G3: EVALUATION COMPLETE")
    log.info("→ Review: results/model_comparison.csv")
    log.info("→ n_test=%d — expect wide CIs; most models may be statistically tied.", result["n_test"])
    log.info("→ Next: python run_experiment.py --stage explain")


# ---------------------------------------------------------------------------
# Stage: explain (Agent 08)
# ---------------------------------------------------------------------------

def stage_explain():
    _banner("STAGE: XAI -- LOHO, fairness, SHAP, LIME, agreement, stability, PDP/ICE")

    from src.utils.freeze import verify_freeze
    verify_freeze(ROOT)

    from src.preprocessing.pipeline import PRIMARY_FEATURES

    # 1. LOHO generalization
    _banner("LOHO: Leave-One-Hospital-Out generalization")
    try:
        from src.explainability.loho import run_loho
        loho_df = run_loho(
            project_root=ROOT,
            models_dir=ROOT / "results" / "models",
            feature_cols=PRIMARY_FEATURES,
        )
        log.info("LOHO complete. %d rows.", len(loho_df))
    except Exception as exc:
        log.error("LOHO failed: %s", exc, exc_info=True)

    # 2. Fairness (OOF subgroup analysis)
    _banner("Fairness: OOF subgroup analysis (sex, age bins)")
    try:
        from src.explainability.fairness import run_fairness
        fair_df = run_fairness(project_root=ROOT)
        log.info("Fairness complete. %d rows.", len(fair_df))
    except Exception as exc:
        log.error("Fairness failed: %s", exc, exc_info=True)

    # 3. XAI: SHAP, LIME, agreement, stability, PDP/ICE
    _banner("XAI: SHAP, LIME, agreement, stability, PDP/ICE")
    try:
        from src.explainability.xai import run_xai
        run_xai(ROOT)
        log.info("XAI complete. See results/xai/ and results/figures/xai/")
    except Exception as exc:
        log.error("XAI failed: %s", exc, exc_info=True)

    _banner("STAGE G COMPLETE")
    log.info("Review: results/loho/loho_summary.csv")
    log.info("Review: results/fairness/fairness_summary.csv")
    log.info("Review: results/xai/*_summary.csv")
    log.info("Next: python run_experiment.py --stage report")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Heart XAI experiment runner")
    parser.add_argument(
        "--stage",
        choices=["data", "split", "audit", "tune", "freeze", "evaluate", "explain", "report", "all"],
        required=True,
    )
    parser.add_argument(
        "--approved-freeze",
        action="store_true",
        help="Required to pass the G2 freeze gate.",
    )
    parser.add_argument(
        "--approved-g1",
        action="store_true",
        help="Required to continue past G1 (leakage audit) into training.",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        choices=["dummy", "lr", "rf", "xgb", "stack", "svm", "mlp", "et"],
        default=None,
        help=(
            "Restrict --stage tune to a subset of models. "
            "Pass e.g. --models svm mlp et to train only new Phase 2 models. "
            "Omit to train all models."
        ),
    )
    args = parser.parse_args()

    cfg = load_config()
    approved_freeze = args.approved_freeze

    if args.stage in ("data", "all"):
        stage_data(cfg)
        if args.stage == "data":
            return

    if args.stage in ("split", "all"):
        stage_split(cfg)
        if args.stage == "split":
            return

    if args.stage in ("audit", "all"):
        stage_audit()
        if args.stage == "audit":
            return
        # G1 gate: when running 'all', stop here unless --approved-g1
        if args.stage == "all" and not args.approved_g1:
            _banner("G1: HUMAN APPROVAL REQUIRED BEFORE TRAINING")
            log.info("Leakage audit passed. Review the audit output above.")
            log.info("Re-run with: python run_experiment.py --stage all --approved-g1")
            return

    if args.stage in ("tune", "all"):
        models_filter = getattr(args, "models", None)
        all_results, best_xai = stage_tune(cfg, models_filter=models_filter)
        if args.stage == "tune":
            return
    else:
        # Stage is freeze/evaluate/explain/report run standalone, or tune was skipped.
        # Load from disk — stage_freeze handles empty all_results gracefully.
        all_results = None
        best_xai = None

    if args.stage in ("freeze", "all"):
        stage_freeze(all_results, best_xai, approved=approved_freeze)
        if args.stage == "freeze" and not approved_freeze:
            return  # Stopped at G2
        if args.stage == "freeze":
            return

    if args.stage in ("evaluate", "all"):
        stage_evaluate()
        if args.stage == "evaluate":
            return

    if args.stage in ("explain", "all"):
        stage_explain()
        if args.stage == "explain":
            return

    if args.stage == "report":
        log.info("Report stage: see src/reporting/ (Phase 2)")


if __name__ == "__main__":
    main()
