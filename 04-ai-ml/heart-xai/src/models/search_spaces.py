"""
src/models/search_spaces.py
============================
Optuna search spaces for RF, XGB, LR, and Stack meta-LR.
Small, well-documented spaces per PROTOCOL.md §3.
"""

from typing import Any, Dict
import optuna


def rf_space(trial: optuna.Trial) -> Dict[str, Any]:
    """Random Forest hyperparameter search space."""
    return {
        "n_estimators": trial.suggest_int("rf_n_estimators", 100, 500, step=50),
        "max_depth": trial.suggest_int("rf_max_depth", 2, 12),
        "min_samples_leaf": trial.suggest_int("rf_min_samples_leaf", 1, 10),
        "max_features": trial.suggest_categorical("rf_max_features", ["sqrt", "log2", 0.5]),
    }


def xgb_space(trial: optuna.Trial) -> Dict[str, Any]:
    """XGBoost hyperparameter search space."""
    return {
        "n_estimators": trial.suggest_int("xgb_n_estimators", 100, 500, step=50),
        "max_depth": trial.suggest_int("xgb_max_depth", 2, 6),
        "learning_rate": trial.suggest_float("xgb_learning_rate", 0.01, 0.3, log=True),
        "subsample": trial.suggest_float("xgb_subsample", 0.6, 1.0),
        "colsample_bytree": trial.suggest_float("xgb_colsample_bytree", 0.6, 1.0),
        "reg_lambda": trial.suggest_float("xgb_reg_lambda", 0.5, 5.0),
        "min_child_weight": trial.suggest_int("xgb_min_child_weight", 1, 10),
    }


def lr_space(trial: optuna.Trial) -> Dict[str, Any]:
    """Logistic Regression search space."""
    return {
        "C": trial.suggest_float("lr_C", 1e-3, 1e2, log=True),
    }


def stack_meta_space(trial: optuna.Trial) -> Dict[str, Any]:
    """Stack meta-learner (LR) C only; base learners reuse their best params."""
    return {
        "C": trial.suggest_float("stack_meta_C", 1e-3, 1e2, log=True),
    }


def svm_space(trial: optuna.Trial) -> Dict[str, Any]:
    """Support Vector Machine search space."""
    return {
        "C": trial.suggest_float("svm_C", 1e-2, 1e2, log=True),
        "kernel": trial.suggest_categorical("svm_kernel", ["linear", "rbf"]),
        "gamma": trial.suggest_categorical("svm_gamma", ["scale", "auto"]),
    }


def mlp_space(trial: optuna.Trial) -> Dict[str, Any]:
    """Multi-Layer Perceptron search space."""
    hidden_arch = trial.suggest_categorical(
        "mlp_hidden_layer_sizes", ["(32,)", "(64,)", "(32, 16)", "(64, 32)"]
    )
    return {
        "hidden_layer_sizes": eval(hidden_arch),
        "activation": trial.suggest_categorical("mlp_activation", ["relu", "tanh"]),
        "alpha": trial.suggest_float("mlp_alpha", 1e-4, 1e-1, log=True),
        "learning_rate_init": trial.suggest_float("mlp_learning_rate_init", 1e-3, 1e-2, log=True),
    }


def et_space(trial: optuna.Trial) -> Dict[str, Any]:
    """Extra Trees hyperparameter search space."""
    return {
        "n_estimators": trial.suggest_int("et_n_estimators", 100, 500, step=50),
        "max_depth": trial.suggest_int("et_max_depth", 2, 12),
        "min_samples_split": trial.suggest_int("et_min_samples_split", 2, 10),
        "min_samples_leaf": trial.suggest_int("et_min_samples_leaf", 1, 10),
        "max_features": trial.suggest_categorical("et_max_features", ["sqrt", "log2", 0.5]),
    }


# Map model name → space function
SPACE_MAP = {
    "rf": rf_space,
    "xgb": xgb_space,
    "lr": lr_space,
    "stack": stack_meta_space,
    "svm": svm_space,
    "mlp": mlp_space,
    "et": et_space,
}
