"""
src/data/loader.py
==================
The ONLY module allowed to read test rows (rules 1-3).

Usage
-----
    from src.data.loader import load_raw, load_clean, load_train, load_test

load_test() requires:
  - env var ALLOW_TEST=1
  - a valid results/FREEZE.json
  - a purpose string in {'final_eval', 'explain_readonly'}
It appends an entry to results/logs/test_access.log on every call.
"""

import hashlib
import json
import logging
import os
import time
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Column schema
# ---------------------------------------------------------------------------
RAW_COLS = [
    "age", "sex", "cp", "trestbps", "chol", "fbs", "restecg",
    "thalach", "exang", "oldpeak", "slope", "ca", "thal", "num",
]


def _project_root() -> Path:
    """Return the heart-xai project root (two levels above this file)."""
    return Path(__file__).resolve().parent.parent.parent


# ---------------------------------------------------------------------------
# Raw loader  (Agent 02 uses this)
# ---------------------------------------------------------------------------

def load_raw(data_dir: str | Path | None = None) -> pd.DataFrame:
    """
    Load the four processed UCI site files and return a merged DataFrame.

    Parameters
    ----------
    data_dir : path to data/raw/; defaults to <project_root>/data/raw/

    Returns
    -------
    DataFrame with columns: age, sex, cp, trestbps, chol, fbs, restecg,
    thalach, exang, oldpeak, slope, ca, thal, num, site.
    Missing values encoded as '?' in the files are read as NaN.
    '-9' values (used in the Hungarian file) are also set to NaN.
    """
    root = _project_root()
    raw_dir = Path(data_dir) if data_dir else root / "data" / "raw"

    site_files = {
        "Cleveland":     "processed.cleveland.data",
        "Hungary":       "processed.hungarian.data",
        "Switzerland":   "processed.switzerland.data",
        "VA Long Beach": "processed.va.data",
    }

    frames = []
    for site, fname in site_files.items():
        fpath = raw_dir / fname
        if not fpath.exists():
            raise FileNotFoundError(
                f"Raw data file not found: {fpath}\n"
                f"Put the UCI processed files in {raw_dir}"
            )
        df = pd.read_csv(
            fpath,
            header=None,
            names=RAW_COLS,
            na_values=["?", "-9"],
        )
        df["site"] = site
        frames.append(df)
        log.info("Loaded %s: %d rows", site, len(df))

    merged = pd.concat(frames, ignore_index=True)
    log.info("Total rows loaded: %d", len(merged))
    return merged


# ---------------------------------------------------------------------------
# Parquet loaders for processed data
# ---------------------------------------------------------------------------

def load_clean(data_dir: str | Path | None = None) -> pd.DataFrame:
    """Load data/interim/clean.parquet (full cleaned dataset, pre-split)."""
    root = _project_root()
    path = (Path(data_dir) if data_dir else root / "data" / "interim") / "clean.parquet"
    if not path.exists():
        raise FileNotFoundError(f"Cleaned data not found: {path}. Run the Data Agent first.")
    return pd.read_parquet(path)


def _load_split_indices(splits_dir: Path) -> dict:
    split_file = splits_dir / "split_v1.json"
    if not split_file.exists():
        raise FileNotFoundError(f"Split file not found: {split_file}. Run the Data Agent first.")
    with open(split_file) as f:
        return json.load(f)


def load_train(data_dir: str | Path | None = None) -> pd.DataFrame:
    """Load the training portion only (safe to call any time)."""
    root = _project_root()
    clean = load_clean(data_dir)
    splits_dir = root / "data" / "splits"
    indices = _load_split_indices(splits_dir)
    train_idx = indices["train_indices"]
    return clean.iloc[train_idx].reset_index(drop=True)


def load_test(
    purpose: str,
    model: str = "",
    data_dir: str | Path | None = None,
) -> pd.DataFrame:
    """
    Load the locked test portion.  Enforces all three guards.

    Parameters
    ----------
    purpose : 'final_eval' or 'explain_readonly'
    model   : model name string (for the access log)
    """
    allowed_purposes = {"final_eval", "explain_readonly"}
    if purpose not in allowed_purposes:
        raise ValueError(
            f"load_test() called with unknown purpose '{purpose}'. "
            f"Allowed: {allowed_purposes}"
        )

    # Guard 1: environment variable
    if os.environ.get("ALLOW_TEST", "0") != "1":
        raise PermissionError(
            "load_test() called without ALLOW_TEST=1. "
            "Only the Evaluation and XAI Agents may set this."
        )

    root = _project_root()

    # Guard 2: valid FREEZE.json must exist
    freeze_file = root / "results" / "FREEZE.json"
    if not freeze_file.exists():
        raise FileNotFoundError(
            "results/FREEZE.json not found. The protocol requires a freeze "
            "before evaluating the test set."
        )

    # Load and verify the freeze (basic presence check; full integrity checked by Auditor)
    with open(freeze_file) as f:
        freeze = json.load(f)
    if not freeze.get("frozen", False):
        raise RuntimeError(
            "FREEZE.json exists but 'frozen' is not True. "
            "Complete the freeze stage (G2) before evaluation."
        )

    # Load clean data and split indices
    clean = load_clean(data_dir)
    splits_dir = root / "data" / "splits"
    indices = _load_split_indices(splits_dir)
    test_idx = indices["test_indices"]

    # Guard 3: append to access log
    log_dir = root / "results" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    access_log = log_dir / "test_access.log"
    entry = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "purpose": purpose,
        "model": model,
        "caller": _caller_info(),
        "n_test_rows": len(test_idx),
    }
    with open(access_log, "a") as f:
        f.write(json.dumps(entry) + "\n")

    log.info(
        "Test set accessed: purpose=%s, model=%s, n=%d", purpose, model, len(test_idx)
    )
    return clean.iloc[test_idx].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _caller_info() -> str:
    """Return a short string identifying the calling module/function."""
    import traceback
    stack = traceback.extract_stack()
    # Walk up until we leave this file
    for frame in reversed(stack[:-1]):
        if "loader.py" not in frame.filename:
            return f"{frame.filename}:{frame.lineno}:{frame.name}"
    return "unknown"


def sha256_of_indices(indices: list[int]) -> str:
    """Compute a stable SHA-256 of a sorted list of integer indices."""
    blob = json.dumps(sorted(indices), separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()
