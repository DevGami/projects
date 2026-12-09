# HEART-XAI: SYSTEM IMPLEMENTATION ARCHITECTURE

This document describes the complete implementation architecture of the **Heart-XAI** project as of Phase 2. It is based on direct inspection of the codebase, active pipelines, configuration files, and executed artifacts under `04-ai-ml/heart-xai/`.

---

## 1. System Overview

**Explainable AI for Heart Disease Prediction (Heart-XAI)** is a scientifically controlled, leakage-free machine learning framework for binary heart disease classification using multi-site tabular clinical data.

The core objective is to deliver high predictive accuracy and reliable risk calibration while providing model transparency through local, global, and subgroup Explainable AI (XAI) techniques.

### High-Level System Data Flow

```mermaid
flowchart TD
    RawData["Raw Data Ingestion\n(4 UCI Site Files)"] --> AuditClean["Data Audit & Cleaning\n(Binarise Target, Remove 0s, Deduplicate)"]
    AuditClean --> Split["Group-Aware Stratified 80/20 Split\n(Locked test_indices.sha256 & folds.json)"]
    Split --> Preproc["Leakage-Safe Preprocessing Pipeline\n(SimpleImputer + StandardScaler + OneHotEncoder)"]
    
    Preproc --> TrainOptuna["Model Training & Tuning\n(Optuna TPE 40 Trials over Shared 5x3 CV)"]
    TrainOptuna --> OOFCalib["OOF Predictions & Calibration\n(Sigmoid / Isotonic & Target Recall Threshold)"]
    OOFCalib --> Freeze["G2 Freeze Gate\n(Cryptographic Lock in FREEZE.json)"]
    
    Freeze --> Refit["Final Model Refit\n(Full 734-sample Training Set)"]
    Refit --> Eval["Locked Test Evaluation (G3)\n(184-sample Test Set, 2000 Bootstrap CIs)"]
    
    Eval --> XAI["XAI Suite\n(SHAP, LIME, Agreement, Stability, PDP/ICE)"]
    Eval --> Fairness["Subgroup Fairness\n(Sex & Age Bins on OOF)"]
    Eval --> LOHO["Leave-One-Hospital-Out (LOHO)\n(Cross-Site Generalization)"]
    
    XAI --> Artifacts["Final Results & Artifacts\n(model_comparison.csv, FREEZE.json, plots)"]
    Fairness --> Artifacts
    LOHO --> Artifacts
```

---

## 2. Repository & Folder Architecture

```text
heart-xai\
├── config.yaml                     # Central YAML configuration file
├── run_experiment.py                # Main experiment runner & CLI orchestrator
├── requirements.txt                # Python package dependency specifications
├── pytest.ini                      # Pytest suite configuration
├── LIMITATIONS.md                  # Methodological & data limitation documentation
├── decision_log.md                 # Architectural decision log
├── src/
│   ├── data/
│   │   ├── loader.py               # Data loading routines & test access guards
│   │   ├── audit.py                # Data audit, zero replacement, deduplication, site AUC
│   │   ├── split.py                # Stratified group-aware 80/20 split & CV fold generator
│   │   ├── validate.py             # Data schema and range validation assertions
│   │   └── eda.py                  # Exploratory Data Analysis plot generators
│   ├── preprocessing/
│   │   └── pipeline.py             # Preprocessor ColumnTransformer & Pipeline factory
│   ├── models/
│   │   ├── train.py                # Model training, Optuna tuning, nested CV, OOF engine
│   │   └── search_spaces.py        # Optuna search space definitions for all 7 models
│   ├── evaluation/
│   │   └── evaluate.py             # Test set evaluator, 2000 bootstrap CIs, paired tests
│   ├── explainability/
│   │   ├── xai.py                  # SHAP, LIME, rank agreement, stability, PDP/ICE suite
│   │   ├── fairness.py             # Subgroup fairness analysis (sex, age bins)
│   │   └── loho.py                 # Leave-One-Hospital-Out cross-site validation
│   ├── reporting/                  # Reporting utilities
│   └── utils/
│       └── freeze.py               # FREEZE.json generation and verification helper
├── data/
│   ├── raw/                        # Raw UCI site datasets (.data files)
│   ├── interim/                    # Interim cleaned parquet files (clean.parquet)
│   ├── processed/                  # Processed CSV files (clean.csv)
│   └── splits/                     # Locked split files (split_v1.json, folds.json, test_indices.sha256)
├── results/
│   ├── FREEZE.json                 # Locked experiment parameters and hashes
│   ├── model_comparison.csv        # Final test evaluation metrics with 95% CIs
│   ├── models/                     # Refitted serialized model pipelines (.joblib)
│   ├── cv/                         # Optuna databases, best params, OOF parquet files
│   ├── metrics/                    # Paired differences, tier tables, error analysis CSVs
│   ├── xai/                        # SHAP, LIME, agreement, stability, PDP CSVs
│   ├── fairness/                   # Subgroup fairness CSV summary
│   ├── loho/                       # LOHO cross-site summary CSV
│   └── figures/                    # ROC, PR, calibration, confusion matrix & XAI plots
└── tests/
    └── test_leakage.py             # 22-test automated leakage and integrity audit suite
```

### Module Responsibility Map

| File | Module / Responsibility | Key Functions / Classes |
| :--- | :--- | :--- |
| `run_experiment.py` | Experiment Orchestrator & CLI | `main()`, `stage_data()`, `stage_split()`, `stage_audit()`, `stage_tune()`, `stage_freeze()`, `stage_evaluate()`, `stage_explain()` |
| `config.yaml` | Central Configuration | YAML dict containing data, split, cv, tuning, models, decision, calibration, metrics, fairness, loho, xai rules |
| `src/data/loader.py` | Data Loading & Test Protection | `load_raw()`, `load_clean()`, `load_train()`, `load_test()` (with `ALLOW_TEST=1` and `FREEZE.json` checks) |
| `src/data/audit.py` | Data Cleaning & Audit | `binarise_target()`, `flag_impossible_zeros()`, `find_exact_duplicates()`, `assign_near_duplicate_clusters()`, `site_auc()` |
| `src/data/split.py` | Partitioning & CV Generator | `train_test_split_grouped()`, `make_cv_folds()`, `save_split()`, `load_folds()` |
| `src/preprocessing/pipeline.py` | Preprocessing & Model Factory | `make_pipeline()`, `_make_preprocessor()`, `_make_rf()`, `_make_xgb()`, `_make_lr()`, `_make_svm()`, `_make_mlp()`, `_make_et()`, `_make_stack()` |
| `src/models/search_spaces.py` | Optuna Search Spaces | `rf_space()`, `xgb_space()`, `lr_space()`, `svm_space()`, `mlp_space()`, `et_space()`, `stack_meta_space()`, `SPACE_MAP` |
| `src/models/train.py` | Training & Tuning Engine | `train_model()`, `nested_cv_estimate()`, `get_oof_predictions()`, `select_operating_threshold()`, `fit_calibrators()` |
| `src/evaluation/evaluate.py` | Test Set Evaluator | `run_evaluation()`, `bootstrap_metrics()`, `paired_bootstrap_difference()`, `compute_risk_tiers()`, `error_analysis()` |
| `src/explainability/xai.py` | XAI Suite | `run_xai()`, `_run_shap()`, `_run_lime()`, `_agreement()`, `_run_stability()`, `_run_pdp()` |
| `src/explainability/fairness.py` | Subgroup Fairness | `run_fairness()`, `_metric_row()` |
| `src/explainability/loho.py` | Cross-Site Validation | `run_loho()`, `_fit_and_score()` |
| `src/utils/freeze.py` | Freeze Verification | `write_freeze()`, `verify_freeze()`, `_hash_file()`, `_hash_yaml()` |
| `tests/test_leakage.py` | Leakage Audit Suite | `TestData`, `TestSplit`, `TestPipeline`, `TestAdversarial` (22 pytest test cases) |

---

## 3. Core Execution Architecture

The experiment is orchestrated via `run_experiment.py` using CLI stage switches.

### CLI Command Options

```bash
python run_experiment.py --stage <stage_name> [--approved-g1] [--approved-freeze] [--models <model1> <model2>...]
```

### Supported Execution Stages

1. **`data` (`stage_data`):** Loads the 4 raw UCI site files, binarises target (`num > 0`), replaces impossible zero values in `chol` and `trestbps` with `NaN`, drops exact duplicates, runs Gower near-duplicate clustering, writes `data_audit.md`, and saves `data/interim/clean.parquet`.
2. **`split` (`stage_split`):** Performs 80/20 group-aware stratified train/test split (734 train, 184 test) and 5-fold x 3-repeat CV fold generation. Writes `split_v1.json`, `folds.json`, and `test_indices.sha256`.
3. **`audit` (`stage_audit`):** Executes `pytest tests/test_leakage.py` to verify data isolation, split stability, fold boundaries, and absence of target/feature leakage.
4. **`tune` (`stage_tune`):** Runs Optuna TPE tuning (40 trials) over shared CV folds, nested CV estimation (15 outer folds x 3 inner folds x 25 trials), out-of-fold prediction generation, calibration, threshold selection, and model refitting. Can be filtered using `--models`.
5. **`freeze` (`stage_freeze`):** Validates tuning results and writes `results/FREEZE.json` containing configuration hashes, fold hashes, test index hashes, best parameters, and chosen thresholds (requires `--approved-freeze`). Re-runs leakage audit.
6. **`evaluate` (`stage_evaluate`):** Evaluates all refitted models on the locked 184-sample test set ONCE. Computes 12 metrics, 2,000 percentile bootstrap CIs, paired differences, confusion matrices, ROC/PR curves, risk tiers, and error analysis. Requires `ALLOW_TEST=1` and valid `FREEZE.json`.
7. **`explain` (`stage_explain`):** Executes LOHO cross-site validation, subgroup fairness evaluation (sex, age), SHAP (TreeSHAP / KernelSHAP with one-hot aggregation), LIME, agreement metrics, stability perturbations, and PDP/ICE curves.
8. **`all`:** Sequentially executes `data` $\rightarrow$ `split` $\rightarrow$ `audit` $\rightarrow$ `tune` $\rightarrow$ `freeze` $\rightarrow$ `evaluate` $\rightarrow$ `explain`.

---

## 4. Configuration Architecture

Centralized configuration is specified in `config.yaml`:

* **`seed`:** Global seed (`42`).
* **`data`:** Target binarization rules (`num > 0`), drop duplicates toggle, impossible zero replacement features (`chol`, `trestbps`), 11 primary features, 13 benchmark features.
* **`split`:** `test_size: 0.20`, `stratify_on: [site, target]`, `group_col: duplicate_cluster`.
* **`cv`:** `n_splits: 5`, `n_repeats: 3`, `splitter: StratifiedGroupKFold`.
* **`tuning`:** `library: optuna`, `sampler: TPE`, `n_trials: 40`, `objective: roc_auc`, `nested_cv_estimate: true`.
* **`models`:**
  * `primary: [rf, xgb, stack, svm, mlp, et]`
  * `reference: [lr, dummy]`
  * `stack: {base: [rf, xgb, lr, svm, mlp, et], meta: lr, inner_cv: 5, passthrough: false, stack_method: predict_proba}`
  * `imbalance: {default: class_weight, smote_ablation: true, smote_variant: SMOTENC}`
* **`decision`:** `target_recall: 0.85`, `fitted_on: train_oof_only`.
* **`calibration`:** `methods: [none, sigmoid, isotonic]`, `default: sigmoid`, `cv: 5`, `fit_on: train_only`.
* **`metrics`:** `[roc_auc, pr_auc, accuracy, precision, recall, specificity, f1, mcc, brier, ece, cal_slope, cal_intercept]`.
* **`bootstrap`:** `n: 2000`, `ci: 0.95`, `paired_model_differences: true`.
* **`fairness`:** `attributes: {sex: [0, 1], age_bins: [0, 50, 60, 200]}`, `source: pooled_oof`, `min_n: 30`, `min_per_class: 10`.
* **`loho`:** `enabled: true`, `retune_inside_fold: true`, `n_trials: 20`, `sites_flag_unreliable_below_negatives: 20`.
* **`xai`:** `explain_models: [rf, xgb, et, svm, mlp]`, `shap: {aggregate_onehot_to_original: true}`, `lime: {num_samples: 5000, seed: 42}`, `agreement: {top_k: [3, 5]}`, `stability: {n_perturb: 30}`, `n_patients: 12`, `pdp_features: [age, chol, trestbps, thalach, oldpeak]`.

---

## 5. Data Architecture

### Dataset Properties
* **Source:** Multi-site UCI Heart Disease dataset (Cleveland, Hungary, Switzerland, VA Long Beach).
* **Total Cleaned Records:** **918 records** (dropped 2 exact duplicate rows from 920 raw records).
* **Primary Feature Set (11 features):**
  * *Continuous (5):* `age`, `trestbps`, `chol`, `thalach`, `oldpeak`
  * *Categorical (6):* `sex`, `cp`, `fbs`, `restecg`, `exang`, `slope`
* **Benchmark Feature Set (13 features):** Primary features + `ca`, `thal`.
* **Target Variable:** `target` (0 = no disease, 1 = presence of disease).
* **Class Balance:** Positive = 508 (55.34%), Negative = 410 (44.66%).

### Cleaning & Missing Value Handling (`src/data/audit.py`)
1. Raw `?` and `-9` strings converted to `np.nan` upon loading.
2. Zeros in `chol` (172) and `trestbps` (1) flagged as physiologically impossible and replaced with `np.nan`.
3. Exact duplicate rows identified and dropped (920 $\rightarrow$ 918 rows).
4. Gower distance matrix computed on complete-case rows (threshold 0.05) to assign `duplicate_cluster` IDs (singletons = 0).

---

## 6. Split & Cross-Validation Architecture

### Train/Test Split (`src/data/split.py`)
* **Ratio:** 80% Train (734 rows) / 20% Test (184 rows).
* **Stratification:** Combined `site_target` label.
* **Group Awareness:** `duplicate_cluster` ensures near-duplicate rows never straddle the train/test split boundary.
* **Integrity Guard:** Test indices stored in `data/splits/split_v1.json` and cryptographically locked via SHA-256 digest in `data/splits/test_indices.sha256`.

### Cross-Validation Scheme (`src/data/split.py`)
* **Strategy:** 5-fold $\times$ 3-repeat cross-validation (15 total folds) generated on training data (734 rows) using `StratifiedGroupKFold`.
* **Storage:** Folds stored in `data/splits/folds.json` with SHA-256 hash. Shared across all models.

---

## 7. Preprocessing Architecture

All feature preprocessing is encapsulated inside `ColumnTransformer` objects produced by `src/preprocessing/pipeline.py`:

```python
# Continuous Pipeline
SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True)
StandardScaler()

# Categorical Pipeline
SimpleImputer(strategy="most_frequent", add_indicator=True, keep_empty_features=True)
OneHotEncoder(handle_unknown="ignore", sparse_output=False, drop=None)
```

### Leakage Prevention Mechanism
By embedding the `ColumnTransformer` directly into an `sklearn.pipeline.Pipeline`, all imputation medians, missingness indicator masks, scalers, and one-hot encoders are fitted **strictly on training fold rows** during CV and on full training rows during final model refitting. Test rows are transformed using training-fitted statistics only.

---

## 8. Model Architecture

The experiment supports 7 primary model approaches plus 1 reference dummy model:

| Model | Module / Factory | Algorithm Class | Key Hyperparameters Tuned | Optuna Space Function |
| :--- | :--- | :--- | :--- | :--- |
| **Logistic Regression (`lr`)** | `src/preprocessing/pipeline.py` (`_make_lr`) | `sklearn.linear_model.LogisticRegression` | `lr_C` ($10^{-3}$ to $10^2$ log) | `lr_space` |
| **Random Forest (`rf`)** | `src/preprocessing/pipeline.py` (`_make_rf`) | `sklearn.ensemble.RandomForestClassifier` | `n_estimators`, `max_depth`, `min_samples_leaf`, `max_features` | `rf_space` |
| **XGBoost (`xgb`)** | `src/preprocessing/pipeline.py` (`_make_xgb`) | `xgboost.XGBClassifier` | `n_estimators`, `max_depth`, `learning_rate`, `subsample`, `colsample_bytree`, `reg_lambda`, `min_child_weight` | `xgb_space` |
| **Stacked Ensemble (`stack`)** | `src/preprocessing/pipeline.py` (`_make_stack`) | `sklearn.ensemble.StackingClassifier` | `stack_meta_C` ($10^{-3}$ to $10^2$ log) | `stack_meta_space` |
| **SVM (`svm`)** | `src/preprocessing/pipeline.py` (`_make_svm`) | `sklearn.svm.SVC` (`probability=True`) | `svm_C` ($10^{-2}$ to $10^2$ log), `svm_kernel` (`linear`, `rbf`), `svm_gamma` (`scale`, `auto`) | `svm_space` |
| **MLP (`mlp`)** | `src/preprocessing/pipeline.py` (`_make_mlp`) | `sklearn.neural_network.MLPClassifier` | `hidden_layer_sizes`, `activation`, `alpha`, `learning_rate_init` | `mlp_space` |
| **Extra Trees (`et`)** | `src/preprocessing/pipeline.py` (`_make_et`) | `sklearn.ensemble.ExtraTreesClassifier` | `n_estimators`, `max_depth`, `min_samples_split`, `min_samples_leaf`, `max_features` | `et_space` |
| **Dummy (`dummy`)** | `src/preprocessing/pipeline.py` (`_make_dummy`) | `sklearn.dummy.DummyClassifier` | None (stratified prior) | None |

---

## 9. Stacking Architecture

`StackingClassifier` combines out-of-fold probability predictions generated by tuned base estimators:

```text
               ┌── Logistic Regression ──┐
               ├── Random Forest ────────┤
               ├── XGBoost ──────────────┤
Input ──► Preprocessor ┼── Support Vector Machine ┼──► Meta-Learner (LogisticRegression) ──► Final Probability
               ├── Multi-Layer Perceptron│
               └── Extra Trees ──────────┘
```

### Parallelism & Memory Safety
To prevent joblib thread multiplication and memory crashes on Windows during 5-fold inner CV within 15 outer Optuna folds, base estimators passed to `StackingClassifier` are instantiated with `n_jobs=1` and `StackingClassifier` itself executes with `n_jobs=1`.

---

## 10. Hyperparameter Optimization Architecture

* **Framework:** Optuna (`TPESampler`, seed `42`).
* **Storage:** SQLite databases under `results/cv/<model_name>/<model_name>_optuna.db`.
* **Trials:** 40 trials per model.
* **Objective Metric:** Mean ROC-AUC over the 15 shared repeated CV folds.
* **Nested CV (`nested_cv_estimate`):** 15 outer shared folds x 3 inner folds x 25 trials for honest generalization estimation.
* **Search Spaces:** Defined in `src/models/search_spaces.py` and mapped in `SPACE_MAP`.

---

## 11. Calibration & Threshold Architecture

* **Out-of-Fold (OOF) Predictions:** Generated across all 15 folds with frozen optimal hyperparameters.
* **Threshold Selection (`select_operating_threshold`):** Highest threshold where OOF recall $\ge 0.85$ (evaluated on training OOF predictions only).
* **Calibration (`fit_calibrators`):** `CalibratedClassifierCV(cv=5)` fitted on training data for `sigmoid` and `isotonic` calibration. Primary calibrator specified in `FREEZE.json` (`isotonic`).

---

## 12. Evaluation Architecture

`src/evaluation/evaluate.py` evaluates refitted models on the locked 184-sample test set ONCE:

* **12 Calculated Metrics:** `roc_auc`, `pr_auc`, `accuracy`, `precision`, `recall`, `specificity`, `f1`, `mcc`, `brier`, `ece`, `cal_slope`, `cal_intercept`.
* **Bootstrap CIs:** 2,000 percentile resamples with 95% confidence bounds.
* **Paired Model Comparisons (`paired_bootstrap_difference`):** Evaluates paired differences ($A - B$) for all primary model pairs using identical resample index draws.

---

## 13. XAI Architecture

Implemented in `src/explainability/xai.py`:

* **SHAP:** `shap.TreeExplainer` for tree models (`rf`, `xgb`, `et`); `shap.KernelExplainer` fallback for `lr`, `svm`, `mlp`. One-hot encoded and missing-indicator features are aggregated back to original 11 clinical feature names by summing signed SHAP values per patient.
* **LIME:** `lime.lime_tabular.LimeTabularExplainer` operating on raw features via full pipeline `predict_proba` wrapper.
* **SHAP vs LIME Agreement:** Kendall-tau rank correlation and Jaccard overlap at top-3 and top-5 features.
* **LIME Stability:** Rank consistency and coefficient IQR measured across 30 seed perturbations per patient.
* **PDP / ICE:** Partial dependence and individual conditional expectation curves generated for continuous features (`age`, `chol`, `trestbps`, `thalach`, `oldpeak`).

---

## 14. Fairness Architecture

Implemented in `src/explainability/fairness.py`:

* **Source Data:** Pooled training out-of-fold (OOF) predictions (test set is excluded).
* **Subgroups Evaluated:** `sex` (`female`, `male`) and `age_bin` (`<50`, `50-60`, `>60`).
* **Suppression Rule:** Metrics suppressed if subgroup size $n < 30$ or positive/negative class counts $< 10$.
* **Metrics Reported:** `roc_auc`, `recall`, `precision`, `f1`.

---

## 15. Leave-One-Hospital-Out (LOHO) Architecture

Implemented in `src/explainability/loho.py`:

* **Procedure:** Iteratively holds out one clinical site (`Cleveland`, `Hungary`, `Switzerland`, `VA Long Beach`), trains pipeline on the remaining 3 sites' training rows, and evaluates on the held-out site.
* **Reliability Flag:** Sites with $< 20$ negative samples in held-out data are flagged as `unreliable` (`Switzerland` flagged due to $n_{neg}=6$).

---

## 16. Artifact Architecture

```text
results/
├── FREEZE.json                                 # Locked experiment parameters & hashes
├── model_comparison.csv                        # Final test evaluation metrics with 95% CIs
├── models/
│   ├── dummy_train_fit.joblib                  # Refitted final models
│   ├── lr_train_fit.joblib
│   ├── rf_train_fit.joblib
│   ├── xgb_train_fit.joblib
│   ├── stack_train_fit.joblib
│   ├── svm_train_fit.joblib
│   ├── mlp_train_fit.joblib
│   └── et_train_fit.joblib
├── cv/                                         # CV & Optuna outputs per model
│   ├── cv_summary.csv
│   └── <model>/
│       ├── <model>_best_params.json
│       ├── <model>_oof_predictions.parquet
│       ├── <model>_optuna_trials.csv
│       ├── <model>_nested_cv.csv
│       └── <model>_optuna.db
├── metrics/
│   ├── data_audit.md
│   ├── paired_differences.csv
│   ├── tier_table.csv
│   └── error_analysis.csv
├── xai/
│   ├── shap_<model>_summary.csv
│   ├── lime_<model>_summary.csv
│   ├── agreement_<model>.csv
│   ├── stability_<model>.csv
│   └── pdp_<model>_<feature>.csv
├── fairness/
│   └── fairness_summary.csv
├── loho/
│   └── loho_summary.csv
└── figures/                                    # Generated plots (ROC, PR, calibration, XAI)
```

---

## 17. Tests & Verification Architecture

Implemented in `tests/test_leakage.py` (22 automated pytest cases):

* **Data Integrity:** `test_target_binarised`, `test_invalid_zeros_removed`, `test_no_exact_duplicates`, `test_no_cross_dataset_merge`, `test_feature_sets`.
* **Split & Group Security:** `test_split_disjoint`, `test_split_stratified`, `test_no_cluster_straddle`, `test_no_exact_match_straddle_incomplete_rows`, `test_test_hash_stable`, `test_folds_shared`.
* **Pipeline Leakage Guards:** `test_stats_from_train_only`, `test_default_has_no_smote`, `test_smote_only_in_train`.
* **Sanity & Adversarial Controls:** `test_shuffled_label_auc`, `test_single_feature_scan`, `test_dummy_baseline`, `test_seed_reproducibility`, `test_deliberately_leaky_pipeline_is_caught`, `test_oof_loop_never_fits_on_val_rows`.
* **Governance & Freeze:** `test_access_log_structure`, `test_freeze_exists_before_evaluation`.

---

## 18. Resource & Parallelism Architecture

* **Controlled Threading:** `n_jobs=1` configured for `RandomForestClassifier`, `XGBClassifier`, `ExtraTreesClassifier`, and `StackingClassifier` inside CV loops to eliminate joblib process explosion and RAM overflow on Windows.
* **Sequential Stage Execution:** Tuning stages for complex models execute sequentially (`et` $\rightarrow$ `svm` $\rightarrow$ `mlp` $\rightarrow$ `stack`).

---

## 19. Changes From Previous Architecture

1. **Expanded Model Set:** Added Support Vector Machine (`svm`), Multi-Layer Perceptron (`mlp`), and Extra Trees (`et`), expanding system from 4 models to 7 models.
2. **Updated Model Factory & Pipelines:** `src/preprocessing/pipeline.py` updated with constructor functions `_make_svm`, `_make_mlp`, `_make_et`.
3. **Updated Optuna Search Spaces:** `src/models/search_spaces.py` updated with search space functions for `svm`, `mlp`, `et`.
4. **Parallelism Control:** Capped inner estimator threads (`n_jobs=1`) inside Stacking and CV to resolve Windows memory exhaustion.
5. **Updated CLI & Orchestration:** `run_experiment.py` and `src/evaluation/evaluate.py` updated to tune, freeze, evaluate, and explain all 7 models.

---

## 20. File-Level Implementation Map

| Component | File Path | Key Functions / Classes | Purpose |
| :--- | :--- | :--- | :--- |
| **Orchestration** | `run_experiment.py` | `main()`, `stage_tune()`, `stage_freeze()`, `stage_evaluate()`, `stage_explain()` | Execution CLI and stage coordinator |
| **Config** | `config.yaml` | — | Central parameter dictionary |
| **Data Ingestion** | `src/data/loader.py` | `load_raw()`, `load_clean()`, `load_train()`, `load_test()` | Data loading & locked test set access control |
| **Data Audit** | `src/data/audit.py` | `run_audit()`, `binarise_target()`, `flag_impossible_zeros()`, `assign_near_duplicate_clusters()` | Cleaning, deduplication, audit markdown generation |
| **Data Split** | `src/data/split.py` | `train_test_split_grouped()`, `make_cv_folds()`, `save_split()` | 80/20 train/test split & 5x3 CV fold generator |
| **Pipelines** | `src/preprocessing/pipeline.py` | `make_pipeline()`, `_make_svm()`, `_make_mlp()`, `_make_et()`, `_make_stack()` | Preprocessing & model pipeline construction |
| **Search Spaces** | `src/models/search_spaces.py` | `svm_space()`, `mlp_space()`, `et_space()`, `SPACE_MAP` | Optuna hyperparameter space definitions |
| **Training Engine** | `src/models/train.py` | `train_model()`, `nested_cv_estimate()`, `get_oof_predictions()`, `select_operating_threshold()` | Model tuning, OOF generation, refitting |
| **Test Evaluator** | `src/evaluation/evaluate.py` | `run_evaluation()`, `bootstrap_metrics()`, `paired_bootstrap_difference()` | Test set evaluation & 2000 bootstrap CIs |
| **XAI Suite** | `src/explainability/xai.py` | `run_xai()`, `_run_shap()`, `_run_lime()`, `_agreement()`, `_run_stability()`, `_run_pdp()` | SHAP, LIME, agreement, stability, PDP/ICE |
| **Subgroup Fairness** | `src/explainability/fairness.py` | `run_fairness()`, `_metric_row()` | Subgroup fairness on OOF predictions |
| **LOHO Validation** | `src/explainability/loho.py` | `run_loho()`, `_fit_and_score()` | Cross-site generalization evaluation |
| **Freeze Utilities** | `src/utils/freeze.py` | `write_freeze()`, `verify_freeze()` | Cryptographic hash verification & lock |
| **Leakage Audit** | `tests/test_leakage.py` | `TestData`, `TestSplit`, `TestPipeline`, `TestAdversarial` | 22 pytest validation cases |

---

## 21. Dependency Architecture

* **`python` (>= 3.10):** Runtime environment.
* **`pandas` / `numpy` / `scipy`:** Core tabular data manipulation and statistics.
* **`scikit-learn` (>= 1.7.0):** ColumnTransformer, Pipelines, estimators (LR, RF, ET, SVM, MLP, Stacking), metrics, and calibration.
* **`xgboost` (>= 2.0.0):** Gradient boosted decision tree implementation.
* **`optuna` (>= 3.5.0):** Tree-structured Parzen Estimator (TPE) hyperparameter optimization framework.
* **`shap` (>= 0.45.0):** TreeSHAP and KernelSHAP explainability algorithms.
* **`lime` (>= 0.2.0):** Local Interpretable Model-agnostic Explanations.
* **`imbalanced-learn` (>= 0.12.0):** SMOTENC pipeline integration for ablation studies.
* **`gower` (>= 0.1.2):** Gower distance matrix computation for near-duplicate clustering.
* **`joblib` / `pyarrow`:** Model serialization and Parquet file I/O.
* **`matplotlib` / `seaborn`:** Non-interactive plotting engine (`matplotlib.use("Agg")`).

---

## 22. End-to-End Architecture Diagram

```mermaid
flowchart TD
    subgraph Data Layer
        A1[UCI Raw Files] --> A2[Loader & Audit]
        A2 --> A3[Clean Parquet/CSV]
        A3 --> A4[Group-Aware Stratified Split]
        A4 --> A5[Train Set: 734 rows]
        A4 --> A6[Locked Test Set: 184 rows]
    end

    subgraph Training & Tuning Layer
        A5 --> B1[Shared 5x3 CV Folds]
        B1 --> B2[Optuna TPE Tuning - 40 Trials]
        B2 --> B3[Models: LR, RF, XGB, Stack, SVM, MLP, ET]
        B3 --> B4[OOF Predictions & Target Recall Threshold]
        B4 --> B5[Sigmoid / Isotonic Calibration]
    end

    subgraph Freeze & Evaluation Layer
        B5 --> C1[G2 Freeze: FREEZE.json]
        C1 --> C2[Final Model Refit on 734 rows]
        C2 --> C3[G3 Test Evaluation on 184 rows]
        A6 --> C3
        C3 --> C4[12 Metrics + 2000 Bootstrap CIs]
        C3 --> C5[Paired Model Differences]
    end

    subgraph Explainability & Robustness Layer
        C2 --> D1[SHAP: TreeSHAP / KernelSHAP]
        C2 --> D2[LIME Raw Explanations]
        D1 & D2 --> D3[Rank & Top-K Agreement]
        D2 --> D4[Seed Stability Perturbations]
        C2 --> D5[PDP / ICE Curves]
        B4 --> D6[Subgroup Fairness: Sex & Age Bins]
        A5 --> D7[Leave-One-Hospital-Out Validation]
    end

    subgraph Artifact Storage
        C4 & C5 & D3 & D4 & D5 & D6 & D7 --> E1[Results Directory / CSVs / PNGs]
    end
```

---

## 23. Verification Status & Implementation Integrity

* **Dataset Integrity:** `VERIFIED` (918 rows, 11 features, 0 exact duplicates, test set isolated).
* **Preprocessing Pipeline:** `VERIFIED` (ColumnTransformer embedded in Pipeline, fitted training-only).
* **Model System:** `VERIFIED` (All 7 primary models + 1 reference dummy trained, tuned, and refitted).
* **Evaluation Framework:** `VERIFIED` (Evaluated on locked test set, 2000 bootstrap CIs, paired diffs).
* **XAI Suite:** `VERIFIED` (SHAP, LIME, agreement, stability, PDP/ICE generated across models).
* **Subgroup Fairness:** `VERIFIED` (Sex and age_bin subgroup metrics computed on OOF predictions).
* **LOHO Validation:** `VERIFIED` (Leave-One-Hospital-Out executed across all 4 sites).
* **Leakage Security:** `VERIFIED` (22/22 pytest leakage audit cases passed).
