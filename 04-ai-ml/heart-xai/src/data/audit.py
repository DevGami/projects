"""
src/data/audit.py
=================
Data audit: binarise target, flag impossible zeros, report missingness,
find exact and near-duplicate rows, compute site AUC, produce data_audit.md.

All operations are pure: they return DataFrames/dicts and write no files
unless write_outputs=True is passed to run_audit().
"""

import hashlib
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
IMPOSSIBLE_ZERO_FEATURES = ["chol", "trestbps", "thalach"]  # per PROTOCOL.md §1
CONTINUOUS_FEATURES = ["age", "trestbps", "chol", "thalach", "oldpeak"]


# ---------------------------------------------------------------------------
# Target binarisation
# ---------------------------------------------------------------------------

def binarise_target(df: pd.DataFrame, raw_col: str = "num") -> pd.DataFrame:
    """
    Convert raw multi-class target (0..4) → binary (0/1).
    Logs class counts before and after.

    Returns a new DataFrame with column 'target' added.
    """
    df = df.copy()
    if raw_col not in df.columns:
        raise KeyError(f"Column '{raw_col}' not found. Cannot binarise target.")

    raw_counts = df[raw_col].value_counts().sort_index()
    log.info("Raw target distribution:\n%s", raw_counts.to_string())

    df["target"] = (df[raw_col] > 0).astype(int)

    binary_counts = df["target"].value_counts().sort_index()
    log.info(
        "Binary target: 0 (no disease)=%d, 1 (disease)=%d, prevalence=%.2f%%",
        binary_counts.get(0, 0),
        binary_counts.get(1, 0),
        100 * binary_counts.get(1, 0) / len(df),
    )
    return df, {"raw": raw_counts.to_dict(), "binary": binary_counts.to_dict()}


# ---------------------------------------------------------------------------
# Impossible zero detection and replacement
# ---------------------------------------------------------------------------

def flag_impossible_zeros(
    df: pd.DataFrame, features: List[str] = IMPOSSIBLE_ZERO_FEATURES
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Count zeros in physiologically-impossible features per site,
    then replace them with NaN.

    Returns
    -------
    df_clean : DataFrame with zeros → NaN for the listed features
    zero_report : DataFrame with columns [feature, site, n_zeros_before]
    """
    records = []
    df_clean = df.copy()

    for feat in features:
        if feat not in df.columns:
            continue
        for site, grp in df.groupby("site"):
            n_zeros = (grp[feat] == 0).sum()
            if n_zeros > 0:
                records.append({"feature": feat, "site": site, "n_zeros_before": int(n_zeros)})

        # Replace 0 → NaN
        zero_mask = df_clean[feat] == 0
        n_total = zero_mask.sum()
        df_clean.loc[zero_mask, feat] = np.nan
        if n_total:
            log.info("Replaced %d zero(s) in '%s' with NaN", n_total, feat)

    zero_report = pd.DataFrame(records)
    return df_clean, zero_report


# ---------------------------------------------------------------------------
# Missingness report
# ---------------------------------------------------------------------------

def missingness_report(df: pd.DataFrame) -> pd.DataFrame:
    """
    Per-site × per-feature missingness table.
    Returns a DataFrame indexed by site, columns = features, values = pct missing.
    """
    feature_cols = [c for c in df.columns if c not in ("site", "target", "num")]
    rows = []
    for site, grp in df.groupby("site"):
        row = {"site": site, "n": len(grp)}
        for col in feature_cols:
            pct = 100 * grp[col].isna().mean()
            row[col] = round(pct, 1)
        rows.append(row)
    result = pd.DataFrame(rows).set_index("site")

    # Flag entirely-missing features per site
    entirely_missing = []
    for site in result.index:
        for col in feature_cols:
            if result.loc[site, col] == 100.0:
                entirely_missing.append((site, col))
    if entirely_missing:
        log.warning("Features ENTIRELY missing at a site: %s", entirely_missing)

    return result


# ---------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------

def find_exact_duplicates(
    df: pd.DataFrame, subset: Optional[List[str]] = None
) -> Tuple[pd.DataFrame, int]:
    """
    Find exact duplicate rows (all feature columns + target).
    Returns (cleaned_df, n_dropped).
    """
    feature_cols = subset or [c for c in df.columns if c != "site"]
    dup_mask = df.duplicated(subset=feature_cols, keep="first")
    n_dropped = dup_mask.sum()

    if n_dropped:
        dropped_sites = df.loc[dup_mask, "site"].value_counts().to_dict() if "site" in df.columns else {}
        log.warning("Dropping %d exact duplicate rows: %s", n_dropped, dropped_sites)
    else:
        log.info("No exact duplicates found.")

    return df[~dup_mask].copy(), n_dropped


def _threshold_pair_counts(dist_matrix: np.ndarray) -> dict:
    """Count near-duplicate pairs at several thresholds for reporting."""
    n = dist_matrix.shape[0]
    counts = {}
    for t in [0.05, 0.10, 0.15, 0.20]:
        # Upper triangle only (exclude diagonal)
        pairs = int(np.sum(dist_matrix < t) - n) // 2
        counts[t] = max(pairs, 0)
    return counts


def assign_near_duplicate_clusters(
    df: pd.DataFrame,
    threshold: float = 0.05,        # Tighter: 0.05 not 0.15
    categorical_cols: Optional[List[str]] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Compute near-duplicate clusters using Gower distance.
    Assigns 'duplicate_cluster' column (0 = singleton).

    IMPORTANT: Gower distance excludes NaN features from both numerator and
    denominator, so rows sharing many NaN features appear artificially close.
    To avoid this artifact, Gower is computed ONLY on complete-case rows
    (no NaN in any modelling feature). Rows with any NaN are singletons (cluster 0).

    Returns (df_with_clusters, cluster_summary_df).
    Note: Only reports clusters; does NOT drop rows.
    """
    try:
        import gower
    except ImportError:
        log.warning("gower not installed; skipping near-duplicate clustering.")
        df = df.copy()
        df["duplicate_cluster"] = 0
        return df, pd.DataFrame()

    feature_cols = [
        c for c in df.columns
        if c not in ("site", "target", "num", "duplicate_cluster")
    ]
    cat_bool = [c in (categorical_cols or []) for c in feature_cols]

    # Complete-case restriction: NaN rows are singletons.
    complete_mask = df[feature_cols].notna().all(axis=1)
    n_complete = complete_mask.sum()
    n_incomplete = (~complete_mask).sum()
    log.info(
        "Near-duplicate: %d complete-case rows, %d rows with NaN (assigned cluster 0).",
        n_complete, n_incomplete,
    )

    df = df.copy()
    df["duplicate_cluster"] = 0  # default: singleton

    if n_complete < 2:
        log.info("Too few complete-case rows for near-duplicate clustering.")
        return df, pd.DataFrame()

    complete_idx = df.index[complete_mask].tolist()
    data_for_gower = df.loc[complete_idx, feature_cols].reset_index(drop=True)

    log.info("Computing Gower distance matrix for %d complete-case rows ...", n_complete)
    dist_matrix = gower.gower_matrix(data_for_gower, cat_features=cat_bool)

    # Report pair counts at multiple thresholds for G0 review
    pair_counts = _threshold_pair_counts(dist_matrix)
    log.info(
        "Near-duplicate pair counts (complete-case rows only):\n"
        "  threshold=0.05: %d pairs\n"
        "  threshold=0.10: %d pairs\n"
        "  threshold=0.15: %d pairs\n"
        "  threshold=0.20: %d pairs",
        pair_counts[0.05], pair_counts[0.10], pair_counts[0.15], pair_counts[0.20],
    )

    # Union-find clustering at chosen threshold
    n = n_complete
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        px, py = find(x), find(y)
        if px != py:
            parent[px] = py

    for i in range(n):
        for j in range(i + 1, n):
            if dist_matrix[i, j] < threshold:
                union(i, j)

    roots = [find(i) for i in range(n)]
    from collections import Counter
    root_counts = Counter(roots)
    cluster_map = {}
    cid = 1
    for root, count in root_counts.items():
        if count > 1:
            cluster_map[root] = cid
            cid += 1
        else:
            cluster_map[root] = 0

    # Write cluster IDs back to original DataFrame positions
    for local_pos, orig_idx in enumerate(complete_idx):
        df.at[orig_idx, "duplicate_cluster"] = cluster_map[roots[local_pos]]

    n_clusters = cid - 1
    n_in_clusters = (df["duplicate_cluster"] > 0).sum()
    log.info(
        "Near-duplicate clusters (threshold=%.2f): %d clusters, %d rows involved",
        threshold, n_clusters, n_in_clusters,
    )

    cluster_summary = (
        df[df["duplicate_cluster"] > 0]
        .groupby("duplicate_cluster")
        .agg(n_rows=("duplicate_cluster", "count"), sites=("site", lambda x: list(x.unique())))
        .reset_index()
    ) if n_clusters > 0 else pd.DataFrame()

    return df, cluster_summary


# ---------------------------------------------------------------------------
# Site confounding: AUC of site as predictor
# ---------------------------------------------------------------------------

def site_auc(df: pd.DataFrame) -> float:
    """
    Compute AUC of 'site' alone as a predictor of 'target'.

    Method: prevalence-based predictor (resubstitution).
    Each row is assigned its site's mean positive rate as the predicted
    probability. AUC is computed against the actual target.
    This gives the maximum possible AUC from site knowledge alone (~0.72
    for UCI-920 given the extreme site prevalences).

    This is deliberately a resubstitution estimate (no CV), which is correct
    here: we want to quantify the information in site, not generalisation.
    Label it as such in the report.
    """
    from sklearn.metrics import roc_auc_score

    try:
        site_prevalence = df.groupby("site")["target"].mean()
        predicted = df["site"].map(site_prevalence).values
        target = df["target"].values
        auc = roc_auc_score(target, predicted)
        log.info(
            "Site-as-predictor AUC (resubstitution, prevalence-based): %.4f  "
            "[note: this is NOT cross-validated; it measures site information, not generalisation]",
            auc,
        )
        log.info("Site prevalences used: %s",
                 {k: f"{v:.3f}" for k, v in site_prevalence.to_dict().items()})
        return float(auc)
    except Exception as e:
        log.warning("Could not compute site AUC: %s", e)
        return float("nan")


# ---------------------------------------------------------------------------
# Class balance per site
# ---------------------------------------------------------------------------

def class_balance_table(df: pd.DataFrame) -> pd.DataFrame:
    """Return per-site n, positive count, negative count, and prevalence."""
    rows = []
    for site, grp in df.groupby("site"):
        pos = grp["target"].sum()
        neg = len(grp) - pos
        rows.append({
            "site": site,
            "n": len(grp),
            "positive": int(pos),
            "negative": int(neg),
            "prevalence_pct": round(100 * pos / len(grp), 1),
        })
    overall = {
        "site": "TOTAL",
        "n": len(df),
        "positive": int(df["target"].sum()),
        "negative": int(len(df) - df["target"].sum()),
        "prevalence_pct": round(100 * df["target"].mean(), 1),
    }
    rows.append(overall)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Main audit runner
# ---------------------------------------------------------------------------

def run_audit(
    df_raw: pd.DataFrame,
    output_dir: Optional[Path] = None,
    write_outputs: bool = True,
    categorical_cols: Optional[List[str]] = None,
) -> Dict:
    """
    Run the full data audit pipeline:
      1. Validate ranges
      2. Binarise target
      3. Flag impossible zeros → NaN
      4. Report missingness
      5. Find exact duplicates → drop
      6. Find near-duplicate clusters → assign IDs
      7. Class balance
      8. Site AUC
      9. Write data_audit.md

    Returns a dict with all intermediate results and the cleaned DataFrame.
    """
    from src.data.validate import run_all_validations

    results = {}

    # Step 1: Schema + range validation
    results["validation"] = run_all_validations(df_raw)

    # Step 2: Binarise target
    df, target_counts = binarise_target(df_raw)
    results["target_counts"] = target_counts

    # Step 3: Impossible zeros → NaN
    df, zero_report = flag_impossible_zeros(df)
    results["zero_report"] = zero_report

    # Step 4: Missingness
    miss = missingness_report(df)
    results["missingness"] = miss

    # Step 5: Exact duplicates
    df, n_dup = find_exact_duplicates(df)
    results["n_exact_duplicates_dropped"] = n_dup

    # Step 6: Near-duplicate clusters
    df, cluster_summary = assign_near_duplicate_clusters(
        df, categorical_cols=categorical_cols
    )
    results["cluster_summary"] = cluster_summary

    # Step 7: Class balance
    balance = class_balance_table(df)
    results["class_balance"] = balance

    # Step 8: Site AUC
    results["site_auc"] = site_auc(df)

    # Attach cleaned df
    results["df_clean"] = df

    if write_outputs and output_dir is not None:
        _write_outputs(results, output_dir)

    return results


def _write_outputs(results: Dict, output_dir: Path) -> None:
    """Write audit CSVs and data_audit.md."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    zero_report = results["zero_report"]
    if not zero_report.empty:
        zero_report.to_csv(output_dir / "zero_counts_before_cleaning.csv", index=False)

    results["missingness"].to_csv(output_dir / "missingness_by_site.csv")
    results["class_balance"].to_csv(output_dir / "class_balance.csv", index=False)

    if not results["cluster_summary"].empty:
        results["cluster_summary"].to_csv(output_dir / "near_duplicate_clusters.csv", index=False)

    # Write markdown audit
    audit_path = output_dir / "data_audit.md"
    lines = [
        "# Data Audit Report\n",
        f"Total rows after deduplication: {len(results['df_clean'])}\n",
        f"Exact duplicates dropped: {results['n_exact_duplicates_dropped']}\n",
        f"Site confounding AUC (site → target): {results['site_auc']:.4f}\n\n",
        "## Class balance per site\n",
        results["class_balance"].to_markdown(index=False),
        "\n\n## Missingness (% missing per feature per site)\n",
        results["missingness"].to_markdown(),
        "\n\n## Impossible zeros replaced with NaN\n",
    ]
    if not zero_report.empty:
        lines.append(zero_report.to_markdown(index=False))
    else:
        lines.append("No impossible zeros found.\n")

    val = results["validation"]
    lines += [
        "\n\n## Validation\n",
        f"Schema issues: {val['schema_issues'] or 'None'}\n",
        f"Site count issues: {val['site_count_issues'] or 'None'}\n",
        f"Overall pass: {val['pass']}\n",
    ]

    if not results["cluster_summary"].empty:
        lines += [
            "\n\n## Near-duplicate clusters\n",
            results["cluster_summary"].to_markdown(index=False),
        ]
    else:
        lines.append("\n\nNo near-duplicate clusters found.\n")

    lines.append(
        "\n\n## Questions for human at G0\n"
        "1. Are the impossible-zero counts above expected for each site?\n"
        "2. Do the per-site prevalence rates match your prior knowledge?\n"
        "3. If any near-duplicate clusters were found, do their members belong on the same split side?\n"
        "4. The site AUC indicates how much site alone predicts the target — "
        "a high value (>0.6) means site confounding is present and LOHO results will partly reflect this.\n"
    )

    with open(audit_path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    log.info("data_audit.md written to %s", audit_path)
