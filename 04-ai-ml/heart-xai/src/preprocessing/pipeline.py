"""
src/preprocessing/pipeline.py
==============================
Pipeline factory: make_pipeline(model_name, feature_set, imbalance, seed).

All preprocessing lives inside the returned pipeline; nothing is fitted
on the full dataset or outside of a training fold.

Column order is fixed so that SHAP values can be mapped back to original
feature names consistently.
"""

import logging
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yaml
from pathlib import Path

from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier, ExtraTreesClassifier, StackingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.svm import SVC
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.impute import SimpleImputer

try:
    from imblearn.pipeline import Pipeline as ImbPipeline
    from imblearn.over_sampling import SMOTENC
    _IMBLEARN = True
except ImportError:
    _IMBLEARN = False
    ImbPipeline = Pipeline  # fallback; SMOTE will be disabled

try:
    import xgboost as xgb
    _XGB = True
except ImportError:
    _XGB = False

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Feature sets
# ---------------------------------------------------------------------------

PRIMARY_FEATURES = [
    "age", "sex", "cp", "trestbps", "chol", "fbs",
    "restecg", "thalach", "exang", "oldpeak", "slope",
]
BENCHMARK_FEATURES = PRIMARY_FEATURES + ["ca", "thal"]

CONTINUOUS = ["age", "trestbps", "chol", "thalach", "oldpeak"]
CATEGORICAL = ["sex", "cp", "fbs", "restecg", "exang", "slope", "ca", "thal"]


def _get_feature_lists(feature_set: str) -> Tuple[List[str], List[str]]:
    """Return (continuous_cols, categorical_cols) for a named feature set."""
    if feature_set == "primary":
        feats = PRIMARY_FEATURES
    elif feature_set == "benchmark":
        feats = BENCHMARK_FEATURES
    else:
        raise ValueError(f"Unknown feature_set: {feature_set!r}. Use 'primary' or 'benchmark'.")
    cont = [f for f in CONTINUOUS if f in feats]
    cat = [f for f in CATEGORICAL if f in feats]
    return cont, cat


# ---------------------------------------------------------------------------
# Preprocessor
# ---------------------------------------------------------------------------

def _make_preprocessor(cont_cols: List[str], cat_cols: List[str]) -> ColumnTransformer:
    """
    ColumnTransformer:
      continuous → median imputer (add_indicator=True) → StandardScaler
      categorical → most_frequent imputer (add_indicator=True) → OHE (ignore unknown)

    keep_empty_features=True prevents silent column-set changes in folds
    where a feature is entirely missing.
    """
    cont_pipe = Pipeline([
        ("imputer", SimpleImputer(strategy="median", add_indicator=True,
                                  keep_empty_features=True)),
        ("scaler", StandardScaler()),
    ])
    cat_pipe = Pipeline([
        ("imputer", SimpleImputer(strategy="most_frequent", add_indicator=True,
                                  keep_empty_features=True)),
        ("ohe", OneHotEncoder(handle_unknown="ignore", sparse_output=False,
                              drop=None)),
    ])
    return ColumnTransformer(
        transformers=[
            ("cont", cont_pipe, cont_cols),
            ("cat", cat_pipe, cat_cols),
        ],
        remainder="drop",
        verbose_feature_names_out=True,
    )


# ---------------------------------------------------------------------------
# Estimators
# ---------------------------------------------------------------------------

def _strip_prefix(params, prefix):
    """Strip Optuna trial param prefix (e.g. 'rf_') to get constructor param names."""
    if not params:
        return {}
    return {(k[len(prefix):] if k.startswith(prefix) else k): v
            for k, v in params.items()}


def _make_rf(params: Optional[Dict] = None, seed: int = 42) -> RandomForestClassifier:
    defaults = {
        "n_estimators": 200,
        "max_depth": 8,
        "min_samples_leaf": 2,
        "max_features": "sqrt",
        "class_weight": "balanced",
        "random_state": seed,
        "n_jobs": 1,
    }
    if params:
        defaults.update(_strip_prefix(params, "rf_"))
    return RandomForestClassifier(**defaults)


def _make_xgb(params: Optional[Dict] = None, seed: int = 42) -> "xgb.XGBClassifier":
    if not _XGB:
        raise ImportError("xgboost not installed.")
    defaults = {
        "n_estimators": 200,
        "max_depth": 4,
        "learning_rate": 0.05,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "reg_lambda": 1.0,
        "min_child_weight": 3,
        "scale_pos_weight": 1,  # updated per class ratio at tune time
        "eval_metric": "logloss",
        "random_state": seed,
        "n_jobs": 1,
    }
    if params:
        defaults.update(_strip_prefix(params, "xgb_"))
    defaults.pop("use_label_encoder", None)
    return xgb.XGBClassifier(**defaults)


def _make_lr(params: Optional[Dict] = None, seed: int = 42) -> LogisticRegression:
    defaults = {
        "C": 1.0,
        "max_iter": 1000,
        "class_weight": "balanced",
        "solver": "lbfgs",
        "random_state": seed,
    }
    if params:
        defaults.update(_strip_prefix(params, "lr_"))
    return LogisticRegression(**defaults)


def _make_svm(params: Optional[Dict] = None, seed: int = 42) -> SVC:
    defaults = {
        "C": 1.0,
        "kernel": "rbf",
        "gamma": "scale",
        "probability": True,
        "class_weight": "balanced",
        "random_state": seed,
    }
    if params:
        defaults.update(_strip_prefix(params, "svm_"))
    return SVC(**defaults)


def _make_mlp(params: Optional[Dict] = None, seed: int = 42) -> MLPClassifier:
    defaults = {
        "hidden_layer_sizes": (32,),
        "activation": "relu",
        "alpha": 0.01,
        "learning_rate_init": 0.001,
        "max_iter": 500,
        "random_state": seed,
        "early_stopping": True,
        "n_iter_no_change": 15,
    }
    if params:
        p = _strip_prefix(params, "mlp_")
        if "hidden_layer_sizes" in p and isinstance(p["hidden_layer_sizes"], str):
            try:
                p["hidden_layer_sizes"] = eval(p["hidden_layer_sizes"])
            except Exception:
                pass
        defaults.update(p)
    return MLPClassifier(**defaults)


def _make_et(params: Optional[Dict] = None, seed: int = 42) -> ExtraTreesClassifier:
    defaults = {
        "n_estimators": 200,
        "max_depth": 8,
        "min_samples_split": 2,
        "min_samples_leaf": 2,
        "max_features": "sqrt",
        "class_weight": "balanced",
        "random_state": seed,
        "n_jobs": 1,
    }
    if params:
        defaults.update(_strip_prefix(params, "et_"))
    return ExtraTreesClassifier(**defaults)


def _make_dummy(seed: int = 42) -> DummyClassifier:
    return DummyClassifier(strategy="stratified", random_state=seed)


# ---------------------------------------------------------------------------
# Public factory
# ---------------------------------------------------------------------------

def make_pipeline(
    model_name: str,
    feature_set: str = "primary",
    imbalance: str = "class_weight",
    seed: int = 42,
    model_params: Optional[Dict] = None,
    rf_params: Optional[Dict] = None,
    xgb_params: Optional[Dict] = None,
    lr_params: Optional[Dict] = None,
    svm_params: Optional[Dict] = None,
    mlp_params: Optional[Dict] = None,
    et_params: Optional[Dict] = None,
) -> Pipeline:
    """
    Build and return a complete sklearn/imblearn Pipeline.

    Parameters
    ----------
    model_name : 'rf', 'xgb', 'lr', 'dummy', 'stack', 'svm', 'mlp', 'et'
    feature_set : 'primary' (11 features) or 'benchmark' (13 features)
    imbalance : 'class_weight' (default) or 'smote' (ablation only)
    seed : random seed from config
    model_params : override default params for model_name
    rf_params / xgb_params / lr_params / svm_params / mlp_params / et_params : overrides for stack base learners

    Returns
    -------
    A fitted-on-call Pipeline (not yet fitted).
    """
    cont_cols, cat_cols = _get_feature_lists(feature_set)
    preprocessor = _make_preprocessor(cont_cols, cat_cols)

    # Choose estimator
    if model_name == "rf":
        estimator = _make_rf(model_params, seed)
    elif model_name == "xgb":
        estimator = _make_xgb(model_params, seed)
    elif model_name == "lr":
        estimator = _make_lr(model_params, seed)
    elif model_name == "dummy":
        estimator = _make_dummy(seed)
    elif model_name == "svm":
        estimator = _make_svm(model_params, seed)
    elif model_name == "mlp":
        estimator = _make_mlp(model_params, seed)
    elif model_name == "et":
        estimator = _make_et(model_params, seed)
    elif model_name == "stack":
        estimator = _make_stack(
            seed=seed,
            rf_params=rf_params,
            xgb_params=xgb_params,
            lr_params=lr_params,
            svm_params=svm_params,
            mlp_params=mlp_params,
            et_params=et_params,
        )
    else:
        raise ValueError(f"Unknown model_name: {model_name!r}")

    # Build pipeline
    steps = [("preprocessor", preprocessor)]

    if imbalance == "smote":
        if not _IMBLEARN:
            raise ImportError("imbalanced-learn not installed; cannot use SMOTE.")
        # Determine which indices are categorical after OHE expansion would need
        # the fitted transformer — so we use the original cat_col positions.
        cat_indices = list(range(len(cont_cols), len(cont_cols) + len(cat_cols)))
        steps.append(("smote", SMOTENC(categorical_features=cat_indices, random_state=seed)))
        PipeClass = ImbPipeline
    else:
        PipeClass = Pipeline

    steps.append(("estimator", estimator))
    pipeline = PipeClass(steps)

    log.info(
        "Pipeline created: model=%s, feature_set=%s, imbalance=%s",
        model_name, feature_set, imbalance,
    )
    return pipeline


def _make_stack(
    seed: int = 42,
    rf_params: Optional[Dict] = None,
    xgb_params: Optional[Dict] = None,
    lr_params: Optional[Dict] = None,
    svm_params: Optional[Dict] = None,
    mlp_params: Optional[Dict] = None,
    et_params: Optional[Dict] = None,
) -> StackingClassifier:
    """
    StackingClassifier with base learners, LR meta-learner.
    Base learners receive PREPROCESSED features (preprocessor is upstream in the pipeline).
    passthrough=False so meta-learner sees only out-of-fold probabilities.
    Base learners use n_jobs=1 to avoid thread explosion during outer Optuna CV folds.
    """
    rf_base = _make_rf(rf_params, seed)
    rf_base.set_params(n_jobs=1)
    lr_base = _make_lr(lr_params, seed)

    estimators = [
        ("rf_base", rf_base),
        ("lr_base", lr_base),
    ]
    if _XGB:
        xgb_base = _make_xgb(xgb_params, seed)
        xgb_base.set_params(n_jobs=1)
        estimators.insert(1, ("xgb_base", xgb_base))
    else:
        log.warning("XGBoost not available; Stack will use RF + LR only.")

    meta = LogisticRegression(
        C=lr_params.get("C", 1.0) if lr_params else 1.0,
        max_iter=1000,
        random_state=seed,
    )

    return StackingClassifier(
        estimators=estimators,
        final_estimator=meta,
        cv=5,
        stack_method="predict_proba",
        passthrough=False,
        n_jobs=1,
    )


# ---------------------------------------------------------------------------
# Feature-name utilities for SHAP mapping
# ---------------------------------------------------------------------------

def get_feature_map(fitted_pipeline: Pipeline) -> Dict[str, str]:
    """
    Build a dict mapping every transformed column name → original feature name.
    Used by the XAI agent to aggregate one-hot and indicator columns.

    Returns
    -------
    {transformed_col_name: original_feature_name}
    """
    preprocessor = fitted_pipeline.named_steps["preprocessor"]
    try:
        transformed_names = preprocessor.get_feature_names_out()
    except AttributeError:
        log.warning("Could not get feature names from preprocessor.")
        return {}

    mapping = {}
    for name in transformed_names:
        # ColumnTransformer prefixes: "cont__age", "cat__cp_1", etc.
        # Missing-indicator columns: "cont__missingindicator_chol"
        if "__" in name:
            _, rest = name.split("__", 1)
            # Strip OHE suffix (e.g., "cp_1" → "cp")
            original = rest.split("_")[0] if rest[0].isalpha() else rest
            # Handle missingindicator prefix
            if rest.startswith("missingindicator_"):
                original = rest.replace("missingindicator_", "")
            mapping[name] = original
        else:
            mapping[name] = name
    return mapping


def predict_proba_raw(pipeline: Pipeline, raw_df: pd.DataFrame) -> np.ndarray:
    """
    Run raw (unprocessed) rows through the full pipeline and return probabilities.
    Used by LIME, which operates on raw features.
    """
    return pipeline.predict_proba(raw_df)
