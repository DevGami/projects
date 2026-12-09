"""
src/data/split.py
=================
Stratified group-aware train/test split and repeated CV fold generation.

Stratification: site x target (combined label).
Group-aware: near-duplicate clusters never straddle train/test or CV folds.
Saves: split_v1.json, folds.json, test_indices.sha256.
"""

import hashlib
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Combined stratification label
# ---------------------------------------------------------------------------

def make_strat_label(df: pd.DataFrame, site_col: str = "site", target_col: str = "target") -> pd.Series:
    """Return a combined site×target label for stratification."""
    return df[site_col].astype(str) + "_" + df[target_col].astype(str)


# ---------------------------------------------------------------------------
# Train/test split
# ---------------------------------------------------------------------------

def train_test_split_grouped(
    df: pd.DataFrame,
    test_size: float = 0.20,
    seed: int = 42,
    group_col: str = "duplicate_cluster",
    site_col: str = "site",
    target_col: str = "target",
) -> Tuple[List[int], List[int]]:
    """
    80/20 split stratified on site × target, group-aware for duplicate clusters.

    Parameters
    ----------
    df : cleaned DataFrame (after audit)
    test_size : fraction for test
    seed : random seed from config
    group_col : column with cluster IDs (0 = singleton)
    site_col / target_col : column names

    Returns
    -------
    (train_indices, test_indices) — position-based (iloc), sorted.
    """
    strat = make_strat_label(df, site_col, target_col)

    # Groups: singletons each get their own unique group ID so they can be
    # assigned freely; cluster members get the same group ID.
    groups = df[group_col].copy()
    singleton_mask = groups == 0
    # Assign unique negative IDs to singletons
    max_cluster = groups.max() + 1
    groups[singleton_mask] = range(max_cluster, max_cluster + singleton_mask.sum())

    n_splits = max(2, round(1 / test_size))  # e.g. test_size=0.2 → 5 splits
    sgkf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)

    idx_array = np.arange(len(df))

    # Take the first fold as the test set
    for train_pos, test_pos in sgkf.split(idx_array, strat, groups):
        train_indices = sorted(idx_array[train_pos].tolist())
        test_indices = sorted(idx_array[test_pos].tolist())
        break  # Use only the first split

    # Sanity checks
    assert set(train_indices).isdisjoint(set(test_indices)), "Train/test overlap!"
    assert len(train_indices) + len(test_indices) == len(df), "Indices don't cover all rows!"

    _check_strat_balance(df, train_indices, test_indices, strat)
    _check_no_cluster_straddle(df, train_indices, test_indices, group_col)
    _report_site_prevalence(df, train_indices, test_indices, site_col, target_col)

    log.info(
        "Split: train=%d, test=%d (%.1f%% test)",
        len(train_indices), len(test_indices), 100 * len(test_indices) / len(df),
    )
    return train_indices, test_indices


def _report_site_prevalence(df, train_idx, test_idx, site_col, target_col):
    """
    Report per-site prevalence in train and test to confirm the split
    did not distort site distributions. Log for G0 review.
    """
    sites = sorted(df[site_col].unique())
    train_df = df.iloc[train_idx]
    test_df = df.iloc[test_idx]
    log.info("Post-split per-site prevalence (positive rate):")
    for site in sites:
        tr = train_df[train_df[site_col] == site]
        te = test_df[test_df[site_col] == site]
        tr_prev = float(tr[target_col].mean()) if len(tr) else float("nan")
        te_prev = float(te[target_col].mean()) if len(te) else float("nan")
        log.info(
            "  %-20s  train: n=%-3d prev=%.3f  |  test: n=%-3d prev=%.3f",
            site, len(tr), tr_prev, len(te), te_prev,
        )
    log.info(
        "  %-20s  train: n=%-3d prev=%.3f  |  test: n=%-3d prev=%.3f",
        "OVERALL",
        len(train_idx), float(df.iloc[train_idx][target_col].mean()),
        len(test_idx), float(df.iloc[test_idx][target_col].mean()),
    )


def _check_strat_balance(df, train_idx, test_idx, strat):
    """Log per-stratum proportions; warn if any stratum differs by > 5%."""
    train_counts = strat.iloc[train_idx].value_counts(normalize=True)
    test_counts = strat.iloc[test_idx].value_counts(normalize=True)
    for label in set(train_counts.index) | set(test_counts.index):
        diff = abs(train_counts.get(label, 0) - test_counts.get(label, 0))
        if diff > 0.05:
            log.warning(
                "Stratification imbalance for '%s': train=%.3f, test=%.3f",
                label, train_counts.get(label, 0), test_counts.get(label, 0),
            )


def _check_no_cluster_straddle(df, train_idx, test_idx, group_col):
    """Assert no near-duplicate cluster has members on both sides."""
    train_set = set(train_idx)
    test_set = set(test_idx)
    cluster_col = df[group_col]
    for cid in cluster_col.unique():
        if cid == 0:
            continue
        members = set(df.index[cluster_col == cid].tolist())
        in_train = members & train_set
        in_test = members & test_set
        if in_train and in_test:
            raise RuntimeError(
                f"Cluster {cid} has members in BOTH train and test! "
                f"train: {in_train}, test: {in_test}"
            )


# ---------------------------------------------------------------------------
# Repeated CV folds
# ---------------------------------------------------------------------------

def make_cv_folds(
    df_train: pd.DataFrame,
    train_indices: List[int],
    n_splits: int = 5,
    n_repeats: int = 3,
    base_seed: int = 42,
    group_col: str = "duplicate_cluster",
    site_col: str = "site",
    target_col: str = "target",
) -> List[Dict]:
    """
    Generate repeated StratifiedGroupKFold folds on the TRAIN portion only.

    Returns
    -------
    List of dicts: {repeat, fold, train_positions, val_positions}
    where positions are iloc positions within df_train (not the full df).
    """
    strat = make_strat_label(df_train, site_col, target_col)

    groups = df_train[group_col].copy()
    singleton_mask = groups == 0
    max_cluster = groups.max() + 1
    groups[singleton_mask] = range(max_cluster, max_cluster + singleton_mask.sum())

    idx_array = np.arange(len(df_train))
    all_folds = []

    for repeat in range(n_repeats):
        seed = base_seed + repeat * 1000
        sgkf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=seed)
        for fold, (tr_pos, val_pos) in enumerate(sgkf.split(idx_array, strat, groups)):
            all_folds.append({
                "repeat": repeat,
                "fold": fold,
                "train_positions": tr_pos.tolist(),
                "val_positions": val_pos.tolist(),
            })

    log.info(
        "Generated %d folds (%d repeats × %d splits)",
        len(all_folds), n_repeats, n_splits,
    )
    return all_folds


# ---------------------------------------------------------------------------
# SHA-256 helpers
# ---------------------------------------------------------------------------

def sha256_indices(indices: List[int]) -> str:
    blob = json.dumps(sorted(indices), separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()


def sha256_folds(folds: List[Dict]) -> str:
    blob = json.dumps(folds, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()


# ---------------------------------------------------------------------------
# Save / load
# ---------------------------------------------------------------------------

def save_split(
    train_indices: List[int],
    test_indices: List[int],
    folds: List[Dict],
    splits_dir: Path,
) -> Tuple[str, str]:
    """
    Save split_v1.json, folds.json, test_indices.sha256.
    Returns (test_sha256, folds_sha256).
    """
    splits_dir = Path(splits_dir)
    splits_dir.mkdir(parents=True, exist_ok=True)

    split_data = {"train_indices": train_indices, "test_indices": test_indices}
    with open(splits_dir / "split_v1.json", "w") as f:
        json.dump(split_data, f)

    test_hash = sha256_indices(test_indices)
    with open(splits_dir / "test_indices.sha256", "w") as f:
        f.write(test_hash + "\n")

    folds_hash = sha256_folds(folds)
    folds_data = {"hash": folds_hash, "folds": folds}
    with open(splits_dir / "folds.json", "w") as f:
        json.dump(folds_data, f)

    log.info(
        "Saved split (train=%d, test=%d) and %d folds to %s",
        len(train_indices), len(test_indices), len(folds), splits_dir,
    )
    log.info("Test SHA-256: %s", test_hash)
    log.info("Folds SHA-256: %s", folds_hash)

    return test_hash, folds_hash


def load_folds(splits_dir: Path) -> Tuple[List[Dict], str]:
    """Load folds.json; return (folds, stored_hash)."""
    with open(Path(splits_dir) / "folds.json") as f:
        data = json.load(f)
    return data["folds"], data["hash"]
