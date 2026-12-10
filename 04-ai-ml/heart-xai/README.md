# Heart-XAI: Leakage-Safe, Multi-Model Framework for Explainable Heart Disease Prediction

A reproducible, leakage-free machine learning and Explainable AI (XAI) framework for binary **Coronary Artery Disease (CAD)** risk prediction (`num > 0`) on the merged four-site **UCI Heart Disease** cohort (**920 raw records → 918 deduplicated records across 11 interoperable clinical features**).

**[Live interactive demo](https://heart-xai.streamlit.app)**: score a patient with any frozen model and see the SHAP explanation.

**At a glance:** on a SHA-256-locked holdout of 184 patients, the best model (MLP) reaches **ROC-AUC 0.884 [0.830, 0.931]** and **80.4% accuracy**. All seven model families fall within overlapping confidence intervals (ROC-AUC 0.866–0.884). That is well below the 95–97% accuracy often reported for this dataset, because duplicate leakage and pre-split resampling are removed here. Chest pain type, exercise angina, sex and ST depression drive predictions across SHAP and LIME.

**Contents:** [Highlights](#key-highlights) · [Cohort](#multi-site-cohort-audit--exploratory-analysis) · [Results](#locked-holdout-test-results-n--184-2000-bootstrap-95-cis) · [Explainability](#explainability-shap-lime-agreement--30-seed-stability) · [Fairness & LOHO](#subgroup-fairness--leave-one-hospital-out-loho-audits) · [Quick start](#quick-start--reproduction) · [Layout](#repository-layout)

![Heart-XAI End-to-End System Architecture](docs/fig1_system_architecture.png)

---

## Key Highlights

- **Multi-Site Governance & Leakage Prevention:** Removes exact duplicates (`2` rows) and physiologically impossible zero artifacts (`172` zero cholesterol + `1` zero resting BP entries → `NaN`), clusters near-identical profiles via Gower distance (`d < 0.05`, `35` clusters covering `104` rows), and partitions data via `StratifiedGroupKFold` (`site × target`) into **Train (`N = 734`)** and a **SHA-256 Locked Test Vault (`N = 184`)**.
- **22 Automated Leakage & Adversarial Audit Tests:** Verified in [`tests/test_leakage.py`](tests/test_leakage.py), including synthetic positive-control traps (1-NN memorizing leaky baseline) and a `Pipeline.fit` OOF spy assertion proving validation rows never leak into fold preprocessing or model training.
- **7 Model Families + Stratified Dummy Baseline:** Benchmarks Logistic Regression (`lr`), Linear SVM with Platt scaling (`svm`), Random Forest (`rf`), Extra Trees (`et`), XGBoost (`xgb`), Multilayer Perceptron (`mlp`), and a 3-base Stacking Ensemble (`stack`) tuned over 15 shared CV folds (`5-fold × 3-repeat StratifiedGroupKFold`) with 40 Optuna TPE trials and verified via Nested CV (`15 × 3 × 25`).
- **Clinical Sensitivity Thresholding (`Recall >= 0.85`):** Decision thresholds `t*` are frozen exclusively on out-of-fold probabilities (`t* ∈ [0.41, 0.48]`) to guard against missed CAD cases rather than defaulting to `0.50`.
- **Cryptographic Protocol Freeze (`FREEZE.json`):** Locks SHA-256 digests (`config_hash`, `fold_hash`, `test_index_hash`), hyperparameters, thresholds, calibration method, and the list of 12 reported metrics before the holdout test set is ever scored. Evaluation refuses to run if any hash has changed.
- **Dual XAI, Subgroup Fairness & Cross-Site Generalization:** Combines TreeSHAP/KernelSHAP (aggregated back from one-hot dummies to the 11 parent predictors), LIME (`5,000` samples), Kendall `τ` agreement, 30-seed LIME stability, PDP/ICE profiles, OOF Sex/Age fairness audits, and Leave-One-Hospital-Out (LOHO) external validation.

![Fold-Isolated Preprocessing Pipeline and OOF Flow](docs/fig2_pipeline_oof_flow.png)

---

## Multi-Site Cohort Audit & Exploratory Analysis

*Full audited cohort (N = 918) before the train/test split. The figures below use the training split only (N = 734).*

| Clinical Site | Raw N | Audited N | CAD Positive / Negative (Prevalence) | Impossible Zeros Fixed (`-> NaN`) |
|---|---:|---:|---|---|
| **Cleveland** | 303 | 303 | 139 / 164 (45.9%) | 0 |
| **Hungary** | 294 | 293 | 106 / 187 (36.2%) | 0 |
| **Switzerland** | 123 | 123 | 115 / 8 (93.5%) | 123 (`chol`) |
| **VA Long Beach** | 200 | 199 | 148 / 51 (74.4%) | 49 (`chol`), 1 (`trestbps`) |
| **Total Audited** | **920** | **918** | **508 / 410 (55.3%)** | **173 total zeros fixed** |

*Note: Fluoroscopy (`ca`, 95.9–99.0% missing outside Cleveland) and thallium scan (`thal`, 42.3–90.5% missing outside Cleveland) are excluded from predictive training so models learn physiological risk rather than site missingness artifacts.*

| Class Distribution by Site (Train) | Missingness Heatmap Across Sites | Spearman Correlation Matrix (Train) |
|:---:|:---:|:---:|
| ![Class Distribution](results/figures/eda_train/class_distribution.png) | ![Missingness Heatmap](results/figures/eda_train/missingness_heatmap.png) | ![Correlation Heatmap](results/figures/eda_train/correlation_heatmap.png) |

---

## Locked Holdout Test Results (`N = 184`, 2,000-Bootstrap 95% CIs)

### Out-of-Fold CV & Locked Test Discrimination / Calibration

| Model | OOF AUC (`N=734`) | Nested CV AUC (`mean ± SD`) | Frozen `t*` | Test ROC-AUC `[95% CI]` | Test PR-AUC | Accuracy | Recall | Spec. | F1 | MCC | Brier | ECE |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **MLP** | 0.887 | `0.886 ± 0.024` | 0.48 | **0.884** `[0.830, 0.931]` | 0.888 | **0.804** | 0.843 | **0.756** | **0.827** | **0.603** | **0.136** | **0.024** |
| **Stack** | 0.892 | `—` *(OOF meta)* | 0.44 | 0.878 `[0.825, 0.924]` | 0.890 | 0.799 | **0.863** | 0.720 | 0.826 | 0.592 | 0.141 | 0.058 |
| **LR** | **0.893** | **`0.894 ± 0.020`** | 0.42 | 0.879 `[0.825, 0.924]` | 0.891 | 0.772 | 0.833 | 0.695 | 0.802 | 0.536 | 0.141 | 0.049 |
| **SVM** | 0.892 | `0.893 ± 0.021` | 0.46 | 0.878 `[0.824, 0.924]` | **0.893** | 0.772 | 0.833 | 0.695 | 0.802 | 0.536 | 0.140 | 0.034 |
| **RF** | 0.888 | `0.888 ± 0.024` | 0.44 | 0.872 `[0.817, 0.920]` | 0.875 | 0.793 | 0.853 | 0.720 | 0.821 | 0.580 | 0.146 | 0.071 |
| **ET** | 0.885 | `0.885 ± 0.026` | 0.41 | 0.873 `[0.818, 0.921]` | 0.873 | 0.772 | 0.833 | 0.695 | 0.802 | 0.536 | 0.148 | 0.073 |
| **XGB** | 0.888 | `0.886 ± 0.020` | 0.47 | 0.866 `[0.811, 0.914]` | 0.881 | 0.766 | 0.824 | 0.695 | 0.796 | 0.525 | 0.148 | 0.038 |
| **Dummy** | 0.511 | `—` *(baseline)* | 0.50 | 0.511 `[0.438, 0.583]` | 0.560 | 0.522 | 0.608 | 0.415 | 0.585 | 0.023 | 0.478 | 0.478 |

- **Statistical Equivalence Band ([`paired_differences.csv`](results/metrics/paired_differences.csv)):** Across 45 paired 2,000-bootstrap model comparisons (`ROC-AUC`, `Recall`, `Brier`), only 3 pairs exclude zero (`XGB` vs `MLP` ROC-AUC `-0.018 [-0.036, -0.002]`, `XGB` vs `Stack` ROC-AUC `-0.012 [-0.024, -0.001]`, `XGB` vs `MLP` Brier `+0.012 [0.001, 0.022]`), showing all top models sit in an overlapping band once leakage is removed. These CIs are not adjusted for multiple comparisons, so even these 3 differences are weak evidence.
- **Clinical Risk Tiers ([`tier_table.csv`](results/metrics/tier_table.csv), RF):** Low Risk (`<30%`): `54` patients, `6` positive (`11.1%`); Moderate Risk (`30–60%`): `45` patients, `24` positive (`53.3%`); High Risk (`>60%`): `85` patients, `72` positive (`84.7%`).

| ROC Curves (`N = 184`) | Precision-Recall Curves (`N = 184`) | Calibration Curves (`N = 184`) |
|:---:|:---:|:---:|
| ![ROC Curves](results/figures/roc_curves.png) | ![PR Curves](results/figures/pr_curves.png) | ![Calibration Curves](results/figures/calibration_curves.png) |

### Confusion Matrices at Frozen Operating Thresholds (`N = 184`)

![Locked Test Confusion Matrices](docs/fig9_confusion_matrices_grid.png)

*(Raw pipeline strip figure also archived at [`results/figures/confusion_matrices_frozen.png`](results/figures/confusion_matrices_frozen.png).)*

---

## Explainability (SHAP, LIME, Agreement & 30-Seed Stability)

*KernelSHAP models (MLP, SVM, XGB) show some run-to-run variance in the agreement columns; see [`LIMITATIONS.md`](LIMITATIONS.md).*

| Model | Top-5 SHAP Features | Top-5 LIME Features | Kendall `τ` (`p`-val) | Jaccard `@3` / `@5` | 30-Seed LIME Stability (Mean IQR) |
|---|---|---|---:|---:|---:|
| **MLP** | `cp`, `exang`, `sex`, `chol`, `oldpeak` | `cp`, `exang`, `sex`, `oldpeak`, `thalach` | **0.8545** (`0.0000`) | **1.000** / 0.667 | **1.000** (`0.0104`) |
| **ET** | `cp`, `exang`, `sex`, `slope`, `chol` | `exang`, `cp`, `sex`, `slope`, `fbs` | 0.7455 (`0.0008`) | **1.000** / 0.667 | **1.000** (`0.0084`) |
| **RF** | `cp`, `exang`, `sex`, `chol`, `oldpeak` | `exang`, `cp`, `sex`, `thalach`, `oldpeak` | 0.7091 (`0.0016`) | **1.000** / 0.667 | **1.000** (`0.0079`) |
| **XGB** | `cp`, `exang`, `sex`, `chol`, `oldpeak` | `cp`, `sex`, `exang`, `oldpeak`, `thalach` | 0.6727 (`0.0031`) | **1.000** / 0.667 | 0.997 (`0.0111`) |
| **SVM** | `cp`, `exang`, `chol`, `sex`, `oldpeak` | `cp`, `exang`, `sex`, `slope`, `fbs` | 0.6727 (`0.0031`) | 0.500 / 0.429 | 0.923 (`0.0094`) |

| KernelSHAP — MLP | KernelSHAP — Linear SVM | SHAP Comparison (RF TreeSHAP vs. XGB KernelSHAP) | PDP / ICE — ST Depression (`oldpeak`, MLP) |
|:---:|:---:|:---:|:---:|
| ![SHAP MLP](results/figures/xai/shap_mlp_bar.png) | ![SHAP SVM](results/figures/xai/shap_svm_bar.png) | ![SHAP Comparison](results/figures/xai/shap_comparison.png) | ![PDP MLP Oldpeak](results/figures/xai/pdp_mlp_oldpeak.png) |

---

## Subgroup Fairness & Leave-One-Hospital-Out (LOHO) Audits

### Out-of-Fold Subgroup Fairness (`N = 734`, evaluated at frozen `t*`)

| Subgroup | `n` (`Pos / Neg`) | RF AUC / Rec | MLP AUC / Rec | SVM AUC / Rec | XGB AUC / Rec | ET AUC / Rec |
|---|---|---:|---:|---:|---:|---:|
| **Overall** | 734 (`406 / 328`) | 0.889 / 0.852 | 0.891 / 0.852 | 0.893 / 0.852 | 0.889 / 0.860 | 0.886 / 0.850 |
| **Sex: Female** | 161 (`41 / 120`) | 0.871 / 0.707 | 0.885 / 0.707 | 0.885 / 0.756 | 0.862 / 0.683 | 0.869 / 0.707 |
| **Sex: Male** | 573 (`365 / 208`) | 0.870 / 0.869 | 0.871 / 0.869 | 0.874 / 0.863 | 0.871 / 0.880 | 0.865 / 0.866 |
| **Age: `< 50` yrs** | 233 (`89 / 144`) | 0.904 / 0.719 | 0.908 / 0.708 | 0.905 / 0.764 | 0.910 / 0.742 | 0.900 / 0.775 |
| **Age: `50 – 60` yrs** | 301 (`175 / 126`) | 0.884 / 0.874 | 0.889 / 0.863 | 0.892 / 0.851 | 0.883 / 0.891 | 0.883 / 0.863 |
| **Age: `> 60` yrs** | 200 (`142 / 58`) | 0.811 / 0.909 | 0.819 / 0.930 | 0.822 / 0.909 | 0.815 / 0.894 | 0.812 / 0.880 |

### Cross-Site LOHO Generalization (`ROC-AUC`)

| Held-Out Hospital | Train / Val `N` (`Pos / Neg`) | LR | SVM | XGB | RF | ET | MLP |
|---|---|---:|---:|---:|---:|---:|---:|
| **Cleveland** | 491 / 243 (`111 / 132`) | **0.8703** | 0.8633 | 0.8698 | 0.8625 | 0.8356 | 0.7403 |
| **Hungary** | 500 / 234 (`85 / 149`) | **0.8871** | 0.8830 | 0.8822 | 0.8786 | 0.8812 | 0.8760 |
| **VA Long Beach** | 575 / 159 (`118 / 41`) | 0.7445 | 0.7583 | 0.7619 | **0.7716** | **0.7716** | 0.5670 |
| **Switzerland** *(Flagged: `<20` neg)* | 636 / 98 (`92 / 6*`) | 0.8261* | 0.8351* | 0.8351* | 0.8370* | 0.8370* | 0.7518* |

---

## Conclusions & Key Takeaways

1. **Data Hygiene Over Inflated Headline Scores:** With duplicate-cluster isolation, zero removal and fold-isolated preprocessing, test accuracy is `~80%` (`ROC-AUC = 0.884`). Prior work on this data reports `~95–97%`, which is likely inflated by duplicated records or by oversampling before the split (see [`LIMITATIONS.md`](LIMITATIONS.md#literature-comparison)).
2. **Thresholding Protects Screening Sensitivity:** Shifting cutoffs via OOF (`t* ∈ [0.41, 0.48]`) boosts Stacking Recall to `0.863` and RF Recall to `0.853` on the locked test vault without ever leaking test samples.
3. **Consistent, Stable Explanations:** SHAP and LIME consistently highlight chest pain type (`cp`), exercise-induced angina (`exang`), `sex`, and ST depression (`oldpeak`) with `1.000` 30-seed Top-3 LIME stability across RF, ET, and MLP.
4. **Deployment Guardrails Required:** With a single global threshold, out-of-fold recall is 8–18 percentage points lower for female and `<50` patients than overall despite near-identical subgroup ROC-AUC, and cross-site transfer degrades on VA Long Beach (`MLP 0.5670`), motivating subgroup-stratified thresholding and local recalibration before clinical deployment.

---

## Quick Start & Reproduction

### 1. Install Dependencies
```bash
cd 04-ai-ml/heart-xai
python -m venv .venv
# Windows: .venv\Scripts\activate | Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt   # exact pinned versions (Python 3.13)
```

### 2. Run Leakage Audit & Verification Checks
```bash
# Run all 22 leakage & governance audit tests
python -m pytest

# Verify cryptographic SHA-256 protocol freeze
python -c "from pathlib import Path; from src.utils.freeze import verify_freeze; verify_freeze(Path('.'))"

# Fast 2-trial tuning sanity test across models (outputs to results/smoke/)
python scripts/smoke_test_tune.py
```

### 3. Re-Run Pipeline Stages via `run_experiment.py`
```bash
# Re-run locked evaluation or XAI/Fairness/LOHO from frozen models
python run_experiment.py --stage evaluate
python run_experiment.py --stage explain

# Or full end-to-end reproduction from raw UCI data (with human gate approvals)
python run_experiment.py --stage all --approved-g1 --approved-freeze
```

### 4. Interactive Demo (Streamlit)
**Live demo:** https://heart-xai.streamlit.app

```bash
streamlit run app.py
```
Enter a patient's 11 clinical features, choose a frozen model, and see the CAD probability, the decision at the frozen threshold `t*`, the risk tier, and a per-patient KernelSHAP explanation. Research demo only, not a medical device.

---

## Repository Layout

| Path | Contents |
|---|---|
| `src/` | Data loading/audit/split, preprocessing pipeline, training, evaluation, XAI, fairness, LOHO, freeze |
| `run_experiment.py` | Stage orchestrator (`data → split → tune → freeze → evaluate → explain`) |
| `config.yaml` | Protocol configuration (hashed into `FREEZE.json`) |
| `data/` | Raw UCI files, cleaned cohort, locked split and fold indices |
| `results/` | `FREEZE.json`, frozen models, CV studies, metrics, fairness, LOHO, XAI outputs, figures |
| `docs/` | Architecture and summary figures used in this README |
| `tests/` | 22 leakage and governance tests |
| `app.py` | Streamlit demo |
| `LIMITATIONS.md`, `decision_log.md`, `ARCHITECTURE.md` | Known limitations, protocol decisions, design notes |

---

## Data, License & Disclaimer

- **Data:** [UCI Heart Disease dataset](https://archive.ics.uci.edu/dataset/45/heart+disease) (Janosi, Steinbrunn, Pfisterer & Detrano, 1988). Only the four `processed.*.data` files are used; provenance and SHA-256 checksums are in [`data/raw/SOURCE.md`](data/raw/SOURCE.md). The dataset is licensed CC BY 4.0.
- **Disclaimer:** this is a research and educational project. It is not a medical device and must not be used for clinical decisions.

---

## Contributors

- **Dev Gami** — [@DevGami](https://github.com/DevGami)
- **Manas Jha** — [@mjha616](https://github.com/mjha616)
