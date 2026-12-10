# LIMITATIONS.md

This file logs limitations discovered during the experiment. Updated as stages complete.

## Data
- **Switzerland site**: Only 123 patients, near-all positive (very few negatives). LOHO metrics for Switzerland will be unreliable (flagged with a warning). Do not interpret Switzerland LOHO results as a generalization estimate.
- **Missingness**: `ca`, `thal`, and `slope` are heavily missing outside Cleveland. Missing-indicator features are added inside the pipeline (fitted on training data only). Any model relying heavily on these features may not generalize.
- **Test set size**: ~184 rows (20% of ~920). Bootstrap CIs will be wide. Most models are expected to be statistically indistinguishable on most metrics. This is reported, not masked.
- **Test set accessed three times (G3)**: `run_evaluation()` was invoked three times during the G3 session due to process interruptions (a missing matplotlib Agg backend caused a hang after `model_comparison.csv` was written; a spurious second `load_test()` call inside `error_analysis` was also fixed before the third run). All three runs used `bootstrap_seed=42` from `config.yaml`, the same frozen `.joblib` model files, and identical test indices. The RNG call order is deterministic, so the outputs are expected to be identical across runs, but the run-1 file was overwritten on the same path and a byte-level diff is not possible. The "one-time evaluation" design intent was violated in practice by crash recovery. This is documented in `decision_log.md` entries G3-AUD-01 and G3-AUD-02. The access log (`results/logs/test_access.log`) records all 15 entries honestly and was not modified.
- **Near-duplicate detection gap**: Gower distance is computed only on the ~299 complete-case rows (those with no NaN in any modelling feature). The remaining ~619 rows with missing values were excluded because Gower treats shared-NaN features as distance 0, inflating apparent similarity. Those 619 rows are covered by a supplementary exact-match check on their observed (non-NaN) columns (`test_no_exact_match_straddle_incomplete_rows`). However, exact-match on observed columns is weaker than Gower on all features: a row could be a near-duplicate in Gower distance without being exactly identical on observed values. This gap is accepted as a known limitation.

## Feature availability
- `ca` and `thal` are excluded from the primary feature set (11 features) due to heavy missingness at non-Cleveland sites. They are included in the Cleveland-303 benchmark run (13 features) for like-for-like comparison with P3/P6.

## Risk tiers
- Cutoffs (30%/60%) are illustrative, not clinical. UCI-920 measures current presence of disease at ~55% prevalence, not future risk. Most patients fall in Moderate/High. This is noted in every tier table.

## Fairness
- **Sex recall gap:** The model shows lower recall for female patients (RF: 0.707 vs 0.869 for male, at operating threshold=0.44). Female prevalence in the UCI-920 training set is ~25% vs ~64% for male; a threshold calibrated on the pooled OOF will be higher than the optimal female-specific threshold. The OOF AUC gap between sexes is negligible (0.871 vs 0.870), suggesting similar discrimination ability but a suboptimal operating point for females at the pooled threshold. **This is consistent with literature on sex-based underdiagnosis of CAD, but this dataset cannot establish mechanism** — it can only report the gap at this threshold. Do not report the recall gap alone without the prevalence context.
- **LOHO threshold note:** LOHO AUC is computed at the continuous probability level (no threshold needed). The recall gap is a threshold-level finding only.
- **Age gap:** Younger patients (<50) show lower recall (0.719 for RF). This is consistent with lower prevalence in younger patients rather than a model failure. Same prevalence-confound caveat applies.

## XAI
- SHAP values explain the uncalibrated log-odds output. They are methodological checks, not clinical validation.
- LIME operates on raw features; SHAP on transformed features. Jaccard/Kendall τ agreement is computed after aggregating SHAP one-hot columns back to original feature names.
- Correlated features (e.g., slope × oldpeak) mean SHAP credit assignment is ambiguous. PDP/ICE plots include a note on this.
- Do not make medical claims from XAI outputs.
- **KernelSHAP run-to-run variance**: XGB, SVM and MLP use KernelSHAP. XGB is included because interventional TreeSHAP does not support its categorical splits. The committed SHAP and agreement outputs, which the paper and report use, came from an unseeded run (`nsamples=200`, 12 patients). A re-run on 2026-12-10 kept `cp` and `exang` as the top two features for every model, but features with near-tied values swapped ranks. For example, MLP `sex` vs `chol` differed by 0.0001 mean |SHAP|. That shifted the agreement metrics: MLP Kendall τ 0.855→0.782 and Jaccard@3 1.0→0.5; SVM Jaccard@5 0.429→0.667; XGB τ 0.673→0.709. LIME, PDP/ICE, stability and all test metrics reproduced exactly. `xai.py` now seeds KernelSHAP (`np.random.seed(42)`), so future runs are deterministic but will not match the committed unseeded values bit-for-bit. Treat single-run SHAP–LIME agreement figures as approximate.

## Stack model
- **OOF AUC is optimistically biased for stack**: RF and XGB run `nested_cv_estimate()` (inner tuning on a subset, outer evaluation on held-out folds). Stack skips nested CV; its OOF AUC reuses base-model params tuned on the same folds, introducing selection bias. **Do not rank stack against RF or XGB on OOF AUC alone.** Final model comparison is on the held-out test set with bootstrap CIs, which is unbiased.
- **Inner folds in StackingClassifier are not cluster-aware**: `StackingClassifier(cv=5)` uses plain stratified 5-fold CV internally when generating out-of-fold meta-features during each outer `.fit()` call. These inner folds are unaware of near-duplicate clusters. This does not affect the test set (the outer train/test boundary is enforced by our split), but can make meta-features slightly optimistic, inflating stack OOF AUC marginally. Reported as a known limitation.

- **Stack base learners**: `config.yaml` lists six stack bases, but the frozen stack (`results/models/stack_train_fit.joblib`) uses three: RF, XGB and LR. All reported stack results come from this 3-base model. The config value was left unchanged because editing it would change the frozen `config_hash`.

## Provenance
- `FREEZE.json` records `git_commit: "unknown"` because the freeze ran from a copy of the code outside git (Oct 3, 2026). The `config_hash`, `fold_hash` and `test_index_hash` digests still verify on a clean checkout (`verify_freeze`). The frozen models in `results/models/` reproduce `model_comparison.csv` when you run `python run_experiment.py --stage evaluate`.

## Literature comparison
- P1 (Sethi et al.): 96.07% accuracy from a duplicate-augmented dataset — not comparable.
- P2 (Pratheek et al.): Kaggle-918 dataset; oversampling before split suspected — not comparable.
- P4 (Kumkum et al.): 70k-row lifestyle survey dataset — completely different task.
- P5 (Gadde & Chintala): A survey; DenseNet 99.8% is cited from another paper, not their experiment.
- P6 (Kumar et al.): Claims UCI data but mentions troponin (not in UCI); 3,612 test cases implies a dataset far larger than 920 — methodology unclear, likely a different dataset.

## Process
- **Intermediate CSV naming for long-running stages**: Starting from Stage G (LOHO, stability, XAI), any stage that re-runs a long computation must write to a versioned filename (`*_run1.csv`, `*_run2.csv`) rather than overwriting in place. This ensures that a run-N vs run-M diff is always possible and the Q2-style unverifiability problem (G3-AUD-02) cannot recur. The `run_experiment.py` evaluate stage will be patched to implement this before the reproducibility re-run (Stage H).

## Not implemented (Phase 1 scope)
- Framingham / CVD-70k datasets: disabled (`optional_datasets.enabled: false`).
- Counterfactuals: disabled (`xai.counterfactuals.enabled: false`).
- TRIPOD+AI checklist: Phase 2.
- Token-templated report: Phase 2.
- Reproducibility agent: Phase 2.
