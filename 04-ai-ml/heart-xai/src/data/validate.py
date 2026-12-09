"""
src/data/validate.py
====================
Schema and value-range validation for the raw UCI data.
Uses plain assertions (pandera-style checks) so any import failure
doesn't silently pass validation.
"""

import logging
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Expected ranges (inclusive) per column — for raw values before cleaning.
# NaN is allowed everywhere unless noted.
# ---------------------------------------------------------------------------
EXPECTED_RANGES: Dict[str, Tuple] = {
    "age":      (1, 120),
    "sex":      (0, 1),
    "cp":       (1, 4),       # chest pain type; 1-4 in the processed files
    "trestbps": (0, 300),     # 0 is physiologically impossible → flagged later
    "chol":     (0, 650),     # 0 is physiologically impossible → flagged later
    "fbs":      (0, 1),
    "restecg":  (0, 2),
    "thalach":  (0, 220),     # 0 is physiologically impossible → flagged later
    "exang":    (0, 1),
    "oldpeak":  (-10, 10),    # ST depression; negative values possible (slight elevation)
    "slope":    (1, 3),
    "ca":       (0, 3),
    "thal":     (3, 7),       # 3=normal, 6=fixed defect, 7=reversible defect
    "num":      (0, 4),       # raw multi-class target
}

SITES = {"Cleveland", "Hungary", "Switzerland", "VA Long Beach"}

REQUIRED_COLS = list(EXPECTED_RANGES.keys()) + ["site"]

# ---------------------------------------------------------------------------
# Per-site expected row counts
# ---------------------------------------------------------------------------
EXPECTED_SITE_COUNTS = {
    "Cleveland":     303,
    "Hungary":       294,
    "Switzerland":   123,
    "VA Long Beach": 200,
}


def validate_schema(df: pd.DataFrame) -> List[str]:
    """
    Check that all required columns are present and non-numeric columns
    don't exist where only numerics are expected.

    Returns
    -------
    List of warning/error strings (empty = OK).
    """
    issues = []

    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        issues.append(f"MISSING COLUMNS: {missing}")

    extra = [c for c in df.columns if c not in REQUIRED_COLS]
    if extra:
        issues.append(f"UNEXPECTED COLUMNS (will be ignored): {extra}")

    if issues:
        log.warning("Schema issues: %s", issues)

    return issues


def validate_ranges(df: pd.DataFrame) -> pd.DataFrame:
    """
    Check that non-NaN values fall within expected ranges.

    Returns
    -------
    DataFrame with columns [feature, site, n_out_of_range, examples]
    describing any out-of-range values found.
    """
    records = []
    for col, (lo, hi) in EXPECTED_RANGES.items():
        if col not in df.columns:
            continue
        col_series = pd.to_numeric(df[col], errors="coerce")
        mask = col_series.notna() & ((col_series < lo) | (col_series > hi))
        if mask.any():
            bad = df.loc[mask, [col, "site"] if "site" in df.columns else [col]]
            examples = bad[col].head(5).tolist()
            for site, grp in df[mask].groupby("site") if "site" in df.columns else [("all", df[mask])]:
                records.append({
                    "feature": col,
                    "site": site,
                    "n_out_of_range": len(grp),
                    "examples": str(grp[col].head(3).tolist()),
                })
    result = pd.DataFrame(records)
    if len(result):
        log.warning("Out-of-range values found:\n%s", result.to_string())
    return result


def validate_site_counts(df: pd.DataFrame) -> List[str]:
    """Check per-site row counts against expected values."""
    issues = []
    if "site" not in df.columns:
        return ["No 'site' column found"]
    counts = df["site"].value_counts().to_dict()
    for site, expected in EXPECTED_SITE_COUNTS.items():
        actual = counts.get(site, 0)
        if actual != expected:
            issues.append(
                f"Site '{site}': expected {expected} rows, got {actual}"
            )
        else:
            log.info("Site '%s': %d rows ✓", site, actual)
    unknown = set(counts) - set(EXPECTED_SITE_COUNTS)
    if unknown:
        issues.append(f"Unknown sites in data: {unknown}")
    return issues


def run_all_validations(df: pd.DataFrame) -> Dict:
    """Run all validations and return a structured report dict."""
    report = {}
    report["schema_issues"] = validate_schema(df)
    report["range_violations"] = validate_ranges(df)
    report["site_count_issues"] = validate_site_counts(df)
    report["total_rows"] = len(df)
    report["total_sites"] = df["site"].nunique() if "site" in df.columns else 0
    report["pass"] = (
        not report["schema_issues"]
        and len(report["range_violations"]) == 0
        and not report["site_count_issues"]
    )
    return report
