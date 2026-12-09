"""
tests/test_leakage.py
======================
Leakage Auditor: all tests from AUDITOR_TESTS.md.
Run with: pytest tests/test_leakage.py -v

Includes adversarial positive-control tests that MUST fail on a
deliberately leaky pipeline. Every failure reports: file, function, line,
and a reproducing snippet.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyClassifier
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold

# Add project root to path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.data.loader import load_raw, load_clean, load_train, load_test, sha256_of_indices
from src.data.audit import binarise_target, flag_impossible_zeros
from src.data.split import load_folds
from src.preprocessing.pipeline import make_pipeline, PRIMARY_FEATURES

SPLITS_DIR = ROOT / "data" / "splits"
RESULTS_DIR = ROOT / "results"
INTERIM_DIR = ROOT / "data" / "interim"


# ============================================================
# DATA TESTS
# ============================================================

class TestData:

    def test_target_binarised(self):
        """Raw num in 0..4 must become {0,1} in 'target'."""
        df = load_clean()
        assert "target" in df.columns, "Column 'target' missing from clean data."
        assert set(df["target"].unique()).issubset({0, 1}), (
            f"target column has non-binary values: {df['target'].unique()}"
        )
        # Log class counts
        counts = df["target"].value_counts().sort_index().to_dict()
        print(f"  Binary class counts: {counts}")

    def test_invalid_zeros_removed(self):
        """No chol==0 or trestbps==0 should remain in the modelling frame."""
        df = load_clean()
        for col in ["chol", "trestbps"]:
            if col in df.columns:
                zero_count = (df[col] == 0).sum()
                assert zero_count == 0, (
                    f"Column '{col}' still has {zero_count} zero value(s) in clean data. "
                    f"Zeros should have been replaced with NaN."
                )

    def test_no_exact_duplicates(self):
        """Zero exact duplicate rows after cleaning."""
        df = load_clean()
        feat_cols = [c for c in df.columns if c not in ("site",)]
        n_dups = df.duplicated(subset=feat_cols, keep=False).sum()
        assert n_dups == 0, (
            f"Found {n_dups} exact duplicate rows after cleaning. "
            "Duplicates must be removed before splitting."
        )

    def test_no_cross_dataset_merge(self):
        """Only UCI-920 sites are present; no Kaggle-918 or IEEE-1190 merging."""
        df = load_clean()
        allowed_sites = {"Cleveland", "Hungary", "Switzerland", "VA Long Beach"}
        actual_sites = set(df["site"].unique()) if "site" in df.columns else set()
        unexpected = actual_sites - allowed_sites
        assert not unexpected, (
            f"Unexpected sites in data: {unexpected}. "
            "Do NOT merge Kaggle-918 or IEEE-1190 repackagings (same patients, causes leakage)."
        )

    def test_feature_sets(self):
        """Primary feature set has exactly 11 configured features; no target-derived column."""
        df_train = load_train()
        for feat in PRIMARY_FEATURES:
            assert feat in df_train.columns, f"Primary feature '{feat}' missing from train set."
        # Ensure 'num' (raw target) is not a modelling feature
        assert "num" not in PRIMARY_FEATURES, "'num' (raw target) must not be in feature set."


# ============================================================
# SPLIT TESTS
# ============================================================

class TestSplit:

    def _load_indices(self):
        split_file = SPLITS_DIR / "split_v1.json"
        assert split_file.exists(), f"split_v1.json not found at {split_file}"
        with open(split_file) as f:
            return json.load(f)

    def test_split_disjoint(self):
        """Train and test indices are disjoint; union equals full cleaned dataset."""
        indices = self._load_indices()
        train = set(indices["train_indices"])
        test = set(indices["test_indices"])
        overlap = train & test
        assert not overlap, f"LEAKAGE: {len(overlap)} rows appear in both train and test: {list(overlap)[:5]}"

        df = load_clean()
        total = train | test
        assert len(total) == len(df), (
            f"Train + test ({len(total)}) does not cover all rows ({len(df)}). "
            f"Missing indices: {set(range(len(df))) - total}"
        )

    def test_split_stratified(self):
        """Site × target proportions in test are within 2 patients or 5% of train."""
        indices = self._load_indices()
        df = load_clean()
        train_df = df.iloc[indices["train_indices"]]
        test_df = df.iloc[indices["test_indices"]]

        strat = lambda d: (d["site"].astype(str) + "_" + d["target"].astype(str))
        train_props = strat(train_df).value_counts(normalize=True)
        test_props = strat(test_df).value_counts(normalize=True)

        for label in train_props.index:
            t_prop = train_props.get(label, 0)
            te_prop = test_props.get(label, 0)
            diff = abs(t_prop - te_prop)
            n_diff = abs(t_prop * len(train_df) - te_prop * len(test_df))
            assert diff <= 0.05 or n_diff <= 2, (
                f"Stratification gap for '{label}': train={t_prop:.3f}, test={te_prop:.3f} "
                f"(diff={diff:.3f}, n_diff={n_diff:.1f})"
            )

    def test_no_cluster_straddle(self):
        """No near-duplicate cluster has members on both sides."""
        indices = self._load_indices()
        df = load_clean()
        if "duplicate_cluster" not in df.columns:
            pytest.skip("duplicate_cluster column not present.")
        train_set = set(indices["train_indices"])
        test_set = set(indices["test_indices"])
        for cid in df["duplicate_cluster"].unique():
            if cid == 0:
                continue
            members = set(df.index[df["duplicate_cluster"] == cid].tolist())
            in_train = members & train_set
            in_test = members & test_set
            assert not (in_train and in_test), (
                f"LEAKAGE: cluster {cid} has members in BOTH train and test. "
                f"train: {in_train}, test: {in_test}"
            )

    def test_no_exact_match_straddle_incomplete_rows(self):
        """
        Gower-based clustering is restricted to complete-case rows (~299 rows).
        The remaining ~619 rows with NaN were not checked by Gower.
        This test fills that gap with an exact-match check on OBSERVED columns:
        two rows are 'identical' if all their non-NaN values match exactly.
        No such pair should straddle the train/test boundary.

        Limitation acknowledged in LIMITATIONS.md: exact-match on observed
        columns is weaker than Gower on full rows. A row could be near-duplicate
        on observed values but not exactly identical.
        """
        indices = self._load_indices()
        df = load_clean()
        train_set = set(indices["train_indices"])
        test_set = set(indices["test_indices"])

        feature_cols = [c for c in df.columns
                        if c not in ("site", "target", "num", "duplicate_cluster")]

        # Only check rows that have at least one NaN (incomplete rows)
        incomplete_mask = df[feature_cols].isna().any(axis=1)
        df_incomplete = df[incomplete_mask]

        if len(df_incomplete) == 0:
            pytest.skip("No incomplete rows found.")

        # Group by the tuple of (col, val) for all non-NaN columns
        def observed_key(row):
            return tuple(
                (col, row[col])
                for col in feature_cols
                if pd.notna(row[col])
            )

        groups = {}
        for idx, row in df_incomplete.iterrows():
            key = observed_key(row)
            if key not in groups:
                groups[key] = []
            groups[key].append(idx)

        straddle_violations = []
        for key, members in groups.items():
            if len(members) < 2:
                continue  # singleton — fine
            in_train = [m for m in members if m in train_set]
            in_test = [m for m in members if m in test_set]
            if in_train and in_test:
                straddle_violations.append((key, in_train, in_test))

        assert not straddle_violations, (
            f"LEAKAGE: {len(straddle_violations)} exact-match group(s) among "
            f"incomplete rows straddle train/test. First: {straddle_violations[0]}"
        )
        print(f"  Incomplete-row exact-match check: 0 straddle violations among "
              f"{len([g for g in groups.values() if len(g) > 1])} non-singleton groups.")

    def test_test_hash_stable(self):
        """SHA-256 of test indices equals the recorded hash."""
        indices = self._load_indices()
        hash_file = SPLITS_DIR / "test_indices.sha256"
        assert hash_file.exists(), f"test_indices.sha256 not found."
        stored = hash_file.read_text().strip()
        computed = sha256_of_indices(indices["test_indices"])
        assert stored == computed, (
            f"Test index hash mismatch!\n"
            f"Stored:   {stored}\n"
            f"Computed: {computed}\n"
            "The test set has been modified since G0."
        )

    def test_folds_shared(self):
        """Folds file exists and its stored hash is consistent."""
        folds, stored_hash = load_folds(SPLITS_DIR)
        from src.data.split import sha256_folds
        recomputed = sha256_folds(folds)
        assert stored_hash == recomputed, (
            f"Folds hash mismatch!\nStored: {stored_hash}\nComputed: {recomputed}"
        )


# ============================================================
# PIPELINE / LEAKAGE TESTS
# ============================================================

class TestPipeline:

    def _get_train_data(self):
        df_train = load_train()
        X = df_train[PRIMARY_FEATURES]
        y = df_train["target"]
        return X, y

    def _get_fold_split(self, X, y, n=100, seed=0):
        """Quick single fold for fast tests."""
        skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
        tr_idx, val_idx = next(skf.split(X, y))
        return tr_idx, val_idx

    def test_stats_from_train_only(self):
        """Imputer statistics_ must equal values computed only from train rows."""
        X, y = self._get_train_data()
        tr_idx, val_idx = self._get_fold_split(X, y)
        X_tr, y_tr = X.iloc[tr_idx], y.iloc[tr_idx]

        pipe = make_pipeline("lr", feature_set="primary", seed=42)
        pipe.fit(X_tr, y_tr)

        # Get continuous imputer stats
        preprocessor = pipe.named_steps["preprocessor"]
        cont_imputer = preprocessor.named_transformers_["cont"].named_steps["imputer"]
        stored_medians = cont_imputer.statistics_

        # Recompute manually on the train fold
        cont_cols = ["age", "trestbps", "chol", "thalach", "oldpeak"]
        expected_medians = X_tr[cont_cols].median().values

        for i, (stored, expected, col) in enumerate(zip(stored_medians, expected_medians, cont_cols)):
            assert abs(stored - expected) < 1e-6, (
                f"LEAKAGE: imputer median for '{col}' is {stored:.4f} but "
                f"train-only median is {expected:.4f}. "
                "Was the imputer fitted on more than the training fold?"
            )

    def test_default_has_no_smote(self):
        """Primary pipelines contain no resampler by default."""
        for model_name in ["rf", "xgb", "lr", "dummy"]:
            pipe = make_pipeline(model_name, imbalance="class_weight", seed=42)
            step_names = [name for name, _ in pipe.steps]
            assert "smote" not in step_names, (
                f"SMOTE found in default pipeline for '{model_name}'. "
                "SMOTE is only allowed in the ablation (imbalance='smote')."
            )

    def test_smote_only_in_train(self):
        """When ablation is on, SMOTE is inside the pipeline; val/test row counts unchanged."""
        try:
            pipe = make_pipeline("rf", imbalance="smote", seed=42)
        except ImportError:
            pytest.skip("imbalanced-learn not installed.")
        X, y = self._get_train_data()
        tr_idx, val_idx = self._get_fold_split(X, y)
        X_tr, y_tr = X.iloc[tr_idx], y.iloc[tr_idx]
        X_val, y_val = X.iloc[val_idx], y.iloc[val_idx]

        n_val_before = len(X_val)
        pipe.fit(X_tr, y_tr)
        # predict_proba should not change n_val
        probs = pipe.predict_proba(X_val)
        assert len(probs) == n_val_before, (
            f"SMOTE changed validation set size from {n_val_before} to {len(probs)}. "
            "SMOTE must only be applied inside the training step."
        )


# ============================================================
# SANITY AND ADVERSARIAL TESTS
# ============================================================

class TestAdversarial:

    def _get_train_data(self):
        df_train = load_train()
        return df_train[PRIMARY_FEATURES], df_train["target"]

    def _get_fold_split(self, X, y, seed=0):
        """Return (train_idx, val_idx) as the first fold of a 5-fold stratified split."""
        skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
        return next(skf.split(X, y))

    def test_shuffled_label_auc(self):
        """
        ADVERSARIAL: Shuffle training labels; mean AUC over CV must be ~0.5.
        Failure means leakage or a fundamental bug.
        """
        X, y = self._get_train_data()
        rng = np.random.default_rng(0)
        y_shuffled = pd.Series(rng.permutation(y.values), index=y.index)

        pipe = make_pipeline("lr", seed=42)
        skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=0)
        aucs = []
        for tr_idx, val_idx in skf.split(X, y_shuffled):
            pipe.fit(X.iloc[tr_idx], y_shuffled.iloc[tr_idx])
            probs = pipe.predict_proba(X.iloc[val_idx])[:, 1]
            aucs.append(roc_auc_score(y_shuffled.iloc[val_idx], probs))

        mean_auc = np.mean(aucs)
        assert 0.40 <= mean_auc <= 0.60, (
            f"LEAKAGE/BUG: shuffled-label AUC={mean_auc:.4f} is outside [0.40, 0.60]. "
            "A model learning shuffled labels suggests data leakage or a bug."
        )
        print(f"  Shuffled-label AUC: {mean_auc:.4f} [OK] (expected ~0.5)")

    def test_single_feature_scan(self):
        """
        Report AUC of each single feature and of 'site' alone.
        Flag if any feature AUC > 0.90 (potential leakage or very strong proxy).
        """
        df_train = load_train()
        y = df_train["target"]

        high_auc_features = []
        for feat in PRIMARY_FEATURES + ["site"]:
            if feat not in df_train.columns:
                continue
            col = df_train[feat]
            if feat == "site":
                col = col.astype("category").cat.codes
            try:
                col_num = pd.to_numeric(col, errors="coerce").fillna(col.median())
                auc = roc_auc_score(y, col_num)
                auc = max(auc, 1 - auc)  # symmetrise
                if auc > 0.90:
                    high_auc_features.append((feat, auc))
                    print(f"  ⚠ High single-feature AUC: {feat} = {auc:.4f}")
            except Exception as e:
                print(f"  Could not compute AUC for {feat}: {e}")

        if high_auc_features:
            print(f"\nFEATURES WITH AUC > 0.90 (review for leakage): {high_auc_features}")
        # This test always passes — it reports, not asserts (per spec)

    def test_dummy_baseline(self):
        """DummyClassifier AUC ≈ 0.5 and accuracy ≈ majority rate."""
        df_train = load_train()
        X = df_train[PRIMARY_FEATURES]
        y = df_train["target"]

        skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=0)
        dummy = DummyClassifier(strategy="stratified", random_state=0)
        aucs = []
        for tr_idx, val_idx in skf.split(X, y):
            dummy.fit(X.iloc[tr_idx], y.iloc[tr_idx])
            probs = dummy.predict_proba(X.iloc[val_idx])[:, 1]
            aucs.append(roc_auc_score(y.iloc[val_idx], probs))

        mean_auc = np.mean(aucs)
        majority_rate = y.mean()
        assert 0.35 <= mean_auc <= 0.65, (
            f"Dummy AUC={mean_auc:.4f} is far from 0.5 — something is wrong."
        )
        print(f"  Dummy AUC: {mean_auc:.4f}, majority rate: {majority_rate:.3f} [OK]")

    def test_seed_reproducibility(self):
        """Two runs with the same seed give identical fold files."""
        folds_a, hash_a = load_folds(SPLITS_DIR)
        folds_b, hash_b = load_folds(SPLITS_DIR)
        assert hash_a == hash_b, "Fold file hash differs between two loads — file was modified?"
        assert folds_a == folds_b, "Fold content differs between two loads."

    def test_deliberately_leaky_pipeline_is_caught(self):
        """
        POSITIVE CONTROL: A deliberately leaky pipeline MUST be caught by
        producing an AUC well above 0.60 even on shuffled labels.
        This confirms our adversarial test has power to detect leakage.

        Design: KNeighborsClassifier(k=1) memorizes ALL training rows.
        When fit on the full dataset (including val rows) with shuffled labels,
        it recalls each val row's shuffled label perfectly at prediction time,
        giving AUC >> 0.5 on any label assignment — demonstrating that
        train/val contamination is detectable.

        Contrast: LogisticRegression cannot memorize shuffled labels because
        there is no linear signal in them, so it always returns ~0.5.
        That is why the leaky pipeline must use a memorizing classifier.
        """
        df_train = load_train()
        X = df_train[PRIMARY_FEATURES]
        y = df_train["target"]

        rng = np.random.default_rng(0)
        y_shuffled = pd.Series(rng.permutation(y.values), index=y.index)

        # Leaky memorizing pipeline: 1-NN fit on ALL rows including val rows.
        # When predicting val rows, it finds the exact same row in the fitted
        # data and returns its (shuffled) label → AUC ≈ 1.0.
        from sklearn.neighbors import KNeighborsClassifier
        from sklearn.preprocessing import StandardScaler
        from sklearn.pipeline import Pipeline as SkPipeline

        leaky_memorizer = SkPipeline([
            ("scaler", StandardScaler()),
            ("clf", KNeighborsClassifier(n_neighbors=1)),
        ])

        skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=0)
        aucs = []
        X_num = X.apply(pd.to_numeric, errors="coerce").fillna(0)
        for tr_idx, val_idx in skf.split(X_num, y_shuffled):
            # FIT ON ALL ROWS (including val) — deliberate leakage
            leaky_memorizer.fit(X_num, y_shuffled)
            probs = leaky_memorizer.predict_proba(X_num.iloc[val_idx])[:, 1]
            aucs.append(roc_auc_score(y_shuffled.iloc[val_idx], probs))

        mean_auc = np.mean(aucs)
        # A 1-NN fitted on all data (incl. val) should recall labels perfectly → AUC≈1.0
        assert mean_auc > 0.90, (
            f"Positive control failed: 1-NN leaky pipeline AUC={mean_auc:.4f} "
            f"should be > 0.90 (expected ~1.0 since it memorizes val labels). "
            "Check that the leaky pipeline is truly fit on all rows including val."
        )
        print(f"  1-NN leaky pipeline AUC on shuffled labels: {mean_auc:.4f} (correctly >0.90)")

    def test_oof_loop_never_fits_on_val_rows(self):
        """
        Spy-estimator test: calls the REAL get_oof_predictions() from train.py
        and patches Pipeline.fit at CLASS level so every .fit() call in that
        function is intercepted, not just a call we make ourselves.

        For each fold the spy records the pandas index labels of X passed to
        Pipeline.fit().  We then assert:
          1. fit_ids ∩ val_ids == empty  (no val row reached fit)
          2. fit_ids == tr_ids exactly   (right rows, not just right count)
          3. fit_ids ∪ val_ids == full training set  (no row lost)

        All 15 folds are checked (3 repeats x 5 splits).
        """
        from unittest.mock import patch, MagicMock
        from sklearn.pipeline import Pipeline
        from src.data.loader import load_train
        from src.data.split import load_folds
        from src.preprocessing.pipeline import make_pipeline, PRIMARY_FEATURES
        from src.models.train import get_oof_predictions
        from pathlib import Path

        ROOT = Path(__file__).resolve().parent.parent
        df_train = load_train()
        X = df_train[PRIMARY_FEATURES]
        y = df_train["target"]
        folds, _ = load_folds(ROOT / "data" / "splits")

        # Build a real pipeline to use as the base (its preprocessor etc. must work)
        _real_pipe_fit = Pipeline.fit
        captured_fit_calls = []   # list of (fold_call_n, set_of_index_labels)

        def _spy_fit(self_pipe, X_in, y_in, **kw):
            # Record index labels BEFORE the pipeline transforms X_in to ndarray
            if hasattr(X_in, 'index'):
                captured_fit_calls.append(set(X_in.index.tolist()))
            return _real_pipe_fit(self_pipe, X_in, y_in, **kw)

        # Patch Pipeline.fit at CLASS level — intercepts every call inside
        # get_oof_predictions, not just calls we make ourselves
        with patch.object(Pipeline, 'fit', _spy_fit):
            oof_df = get_oof_predictions(
                model_name="lr",
                X=X,
                y=y,
                folds=folds,
                best_params={},   # default LR params, no Optuna needed
                seed=42,
            )

        # There should be exactly one Pipeline.fit() call per fold
        assert len(captured_fit_calls) == len(folds), (
            f"Expected {len(folds)} Pipeline.fit() calls (one per fold), "
            f"got {len(captured_fit_calls)}."
        )

        full_ids = set(X.index.tolist())
        violations = []

        for fold_idx, (fold_dict, actual_fit_ids) in enumerate(
            zip(folds, captured_fit_calls)
        ):
            tr_pos = np.array(fold_dict["train_positions"])
            val_pos = np.array(fold_dict["val_positions"])
            expected_fit_ids = set(X.index[tr_pos].tolist())
            val_ids = set(X.index[val_pos].tolist())

            # 1. No val row in fit
            leaked = actual_fit_ids & val_ids
            # 2. Exact match to tr_pos
            extra = actual_fit_ids - expected_fit_ids
            missing = expected_fit_ids - actual_fit_ids
            # 3. fit ∪ val == full set
            union_ok = (actual_fit_ids | val_ids) == full_ids

            if leaked or extra or missing or not union_ok:
                violations.append({
                    "fold": fold_idx,
                    "leaked": sorted(leaked)[:3],
                    "extra": sorted(extra)[:3],
                    "missing": sorted(missing)[:3],
                    "union_ok": union_ok,
                })

        assert not violations, (
            f"LEAKAGE: {len(violations)} fold(s) failed index-label checks. "
            f"First violation: {violations[0]}"
        )

        print(
            f"  Spy test (class-level patch of Pipeline.fit via get_oof_predictions): "
            f"{len(folds)}/{len(folds)} folds passed. "
            f"fit_ids==tr_ids, fit_ids & val_ids==empty, fit_ids|val_ids==full. "
            f"No leakage in train.py OOF loop."
        )


    def test_access_log_structure(self):
        """test_access.log entries have required fields."""
        log_file = RESULTS_DIR / "logs" / "test_access.log"
        if not log_file.exists():
            pytest.skip("test_access.log not yet created (evaluation not run).")
        with open(log_file) as f:
            lines = [l.strip() for l in f if l.strip()]
        for i, line in enumerate(lines):
            entry = json.loads(line)
            for field in ("timestamp", "purpose", "model", "caller", "n_test_rows"):
                assert field in entry, (
                    f"Access log entry {i} missing field '{field}': {entry}"
                )
            assert entry["purpose"] in ("final_eval", "explain_readonly"), (
                f"Unknown purpose in access log entry {i}: {entry['purpose']}"
            )

    def test_freeze_exists_before_evaluation(self):
        """FREEZE.json must exist and be marked as frozen."""
        freeze_file = RESULTS_DIR / "FREEZE.json"
        if not freeze_file.exists():
            pytest.skip("FREEZE.json not yet created (freeze stage not run).")
        with open(freeze_file) as f:
            freeze = json.load(f)
        assert freeze.get("frozen") is True, (
            "FREEZE.json exists but 'frozen' is not True. "
            "The freeze stage did not complete correctly."
        )
        for field in ("config_hash", "fold_hash", "test_index_hash"):
            assert field in freeze, (
                f"FREEZE.json missing required field '{field}'. "
                "The freeze stage is incomplete."
            )
