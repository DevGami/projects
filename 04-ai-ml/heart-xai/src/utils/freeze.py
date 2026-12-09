"""
src/utils/freeze.py
====================
Write and verify FREEZE.json.
Called by the Orchestrator after G2 approval.
"""

import hashlib
import json
import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

import yaml

log = logging.getLogger(__name__)


def _git_commit() -> str:
    """Return current git commit hash, or 'unknown' if not in a repo."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        return result.stdout.strip() if result.returncode == 0 else "unknown"
    except Exception:
        return "unknown"


def _hash_file(path: Path) -> str:
    """SHA-256 of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _hash_yaml(path: Path) -> str:
    """Canonical hash of the YAML config (dict, not raw bytes, so comments don't matter)."""
    with open(path) as f:
        cfg = yaml.safe_load(f)
    blob = json.dumps(cfg, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def write_freeze(
    project_root: Path,
    best_params: Dict[str, Dict],
    thresholds: Dict[str, float],
    calibration_method: str,
    best_xai_model: str,
    approved: bool = True,
) -> Dict:
    """
    Write results/FREEZE.json.

    Parameters
    ----------
    project_root : path to the heart-xai/ directory
    best_params : {model_name: {param: value, ...}}
    thresholds : {model_name: threshold_float}
    calibration_method : 'sigmoid' or 'isotonic'
    best_xai_model : model name chosen for primary XAI
    approved : must be True (set by Orchestrator only after G2 human approval)

    Returns
    -------
    The freeze dict that was written.
    """
    if not approved:
        raise RuntimeError(
            "write_freeze() called without human approval. "
            "Pass --approved-freeze to run_experiment.py."
        )

    root = Path(project_root)
    config_path = root / "config.yaml"
    folds_path = root / "data" / "splits" / "folds.json"
    test_hash_path = root / "data" / "splits" / "test_indices.sha256"

    freeze = {
        "frozen": True,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_commit(),
        "config_hash": _hash_yaml(config_path),
        "fold_hash": _hash_file(folds_path),
        "test_index_hash": test_hash_path.read_text().strip(),
        "best_params": best_params,
        "default_threshold": 0.5,
        "thresholds": thresholds,
        "calibration_method": calibration_method,
        "best_xai_model": best_xai_model,
        "metric_list": [
            "roc_auc", "pr_auc", "accuracy", "precision", "recall",
            "specificity", "f1", "mcc", "brier", "ece", "cal_slope", "cal_intercept",
        ],
        "note": (
            "After this freeze, models, parameters, threshold, and metrics cannot change. "
            "Evaluation refuses to run if any hash differs."
        ),
    }

    freeze_path = root / "results" / "FREEZE.json"
    freeze_path.parent.mkdir(parents=True, exist_ok=True)
    with open(freeze_path, "w") as f:
        json.dump(freeze, f, indent=2)

    log.info("FREEZE.json written to %s", freeze_path)
    log.info("Config hash: %s", freeze["config_hash"])
    log.info("Fold hash:   %s", freeze["fold_hash"])
    log.info("Test hash:   %s", freeze["test_index_hash"])
    return freeze


def verify_freeze(project_root: Path) -> Dict:
    """
    Verify that the current config, folds, and test index still match FREEZE.json.
    Raises RuntimeError if any hash differs.
    Returns the freeze dict if OK.
    """
    root = Path(project_root)
    freeze_path = root / "results" / "FREEZE.json"

    if not freeze_path.exists():
        raise FileNotFoundError(
            "results/FREEZE.json not found. Run the freeze stage first."
        )

    with open(freeze_path) as f:
        freeze = json.load(f)

    issues = []

    # Config
    config_hash = _hash_yaml(root / "config.yaml")
    if config_hash != freeze["config_hash"]:
        issues.append(
            f"config.yaml changed since freeze!\n"
            f"  Frozen hash: {freeze['config_hash']}\n"
            f"  Current hash: {config_hash}"
        )

    # Folds
    folds_path = root / "data" / "splits" / "folds.json"
    if folds_path.exists():
        fold_hash = _hash_file(folds_path)
        if fold_hash != freeze["fold_hash"]:
            issues.append(
                f"folds.json changed since freeze!\n"
                f"  Frozen hash: {freeze['fold_hash']}\n"
                f"  Current hash: {fold_hash}"
            )

    # Test index
    test_hash_path = root / "data" / "splits" / "test_indices.sha256"
    if test_hash_path.exists():
        stored = test_hash_path.read_text().strip()
        if stored != freeze["test_index_hash"]:
            issues.append(
                f"test_indices.sha256 changed since freeze!\n"
                f"  Frozen hash: {freeze['test_index_hash']}\n"
                f"  Current hash: {stored}"
            )

    if issues:
        raise RuntimeError(
            "FREEZE INTEGRITY VIOLATION:\n" + "\n".join(issues)
        )

    log.info("Freeze integrity verified ✓")
    return freeze
