"""
src/data/eda.py
===============
Exploratory Data Analysis — TRAIN portion only.
All functions accept a DataFrame and output_dir, write figures to disk.
"""

import logging
from pathlib import Path
from typing import Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

log = logging.getLogger(__name__)

DPI = 300
FONT_SIZE = 10
CONTINUOUS = ["age", "trestbps", "chol", "thalach", "oldpeak"]


def _save(fig, path: Path, tight: bool = True):
    if tight:
        fig.tight_layout()
    fig.savefig(path, dpi=DPI, bbox_inches="tight")
    plt.close(fig)
    log.info("Saved figure: %s", path)


# ---------------------------------------------------------------------------
# Individual EDA plots
# ---------------------------------------------------------------------------

def plot_class_distribution(df: pd.DataFrame, output_dir: Path) -> None:
    """Bar chart of class counts overall and per site."""
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))

    # Overall
    counts = df["target"].value_counts().sort_index()
    axes[0].bar(["No disease (0)", "Disease (1)"], counts.values, color=["#4C72B0", "#DD8452"])
    axes[0].set_title("Overall class distribution")
    axes[0].set_ylabel("Count")
    for i, v in enumerate(counts.values):
        axes[0].text(i, v + 2, str(v), ha="center")

    # Per site
    site_counts = df.groupby(["site", "target"]).size().unstack(fill_value=0)
    site_counts.plot(kind="bar", ax=axes[1], color=["#4C72B0", "#DD8452"])
    axes[1].set_title("Class distribution by site (train)")
    axes[1].set_xlabel("")
    axes[1].set_ylabel("Count")
    axes[1].tick_params(axis="x", rotation=20)
    axes[1].legend(["No disease", "Disease"])

    _save(fig, output_dir / "class_distribution.png")


def plot_feature_distributions(df: pd.DataFrame, output_dir: Path) -> None:
    """Histograms for continuous features, split by target."""
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    axes = axes.flatten()

    for i, feat in enumerate(CONTINUOUS):
        if feat not in df.columns:
            continue
        for cls, color in [(0, "#4C72B0"), (1, "#DD8452")]:
            subset = df[df["target"] == cls][feat].dropna()
            axes[i].hist(subset, bins=25, alpha=0.6, color=color,
                         label=f"Target={cls} (n={len(subset)})")
        axes[i].set_title(feat)
        axes[i].set_xlabel(feat)
        axes[i].set_ylabel("Count")
        axes[i].legend(fontsize=8)

    # Turn off the spare axes
    for j in range(len(CONTINUOUS), len(axes)):
        axes[j].set_visible(False)

    fig.suptitle("Continuous feature distributions by target (train only)", y=1.01)
    _save(fig, output_dir / "feature_distributions.png")


def plot_correlation_heatmap(df: pd.DataFrame, output_dir: Path) -> None:
    """
    Spearman correlation heatmap for numeric features.
    Says 'Spearman' in the title (appropriate for mixed/ordinal data).
    """
    num_cols = [c for c in df.columns
                if c not in ("site", "target", "num", "duplicate_cluster")
                and pd.api.types.is_numeric_dtype(df[c])]
    corr = df[num_cols].corr(method="spearman")

    fig, ax = plt.subplots(figsize=(10, 8))
    mask = np.triu(np.ones_like(corr, dtype=bool))
    sns.heatmap(
        corr, mask=mask, annot=True, fmt=".2f", cmap="RdBu_r",
        center=0, ax=ax, annot_kws={"size": 7}, square=True,
    )
    ax.set_title("Spearman correlation — numeric features (train only)")
    _save(fig, output_dir / "correlation_heatmap.png")


def plot_missingness_heatmap(df: pd.DataFrame, output_dir: Path) -> None:
    """Binary missingness heatmap: rows=features, cols=sites."""
    feature_cols = [c for c in df.columns
                    if c not in ("site", "target", "num", "duplicate_cluster")]
    sites = sorted(df["site"].unique())
    miss_pct = pd.DataFrame(index=feature_cols, columns=sites, dtype=float)

    for site in sites:
        grp = df[df["site"] == site]
        for feat in feature_cols:
            miss_pct.loc[feat, site] = 100 * grp[feat].isna().mean()

    fig, ax = plt.subplots(figsize=(8, 8))
    sns.heatmap(
        miss_pct.astype(float), annot=True, fmt=".0f", cmap="YlOrRd",
        linewidths=0.5, ax=ax, cbar_kws={"label": "% missing"},
    )
    ax.set_title("Missingness (%) by feature and site (train only)")
    ax.set_xlabel("Site")
    ax.set_ylabel("Feature")
    _save(fig, output_dir / "missingness_heatmap.png")


def plot_site_distributions(df: pd.DataFrame, output_dir: Path) -> None:
    """Age distribution per site, coloured by target."""
    fig, ax = plt.subplots(figsize=(10, 5))
    for site in sorted(df["site"].unique()):
        grp = df[df["site"] == site]["age"].dropna()
        ax.hist(grp, bins=20, alpha=0.5, label=site)
    ax.set_title("Age distribution by site (train only)")
    ax.set_xlabel("Age")
    ax.set_ylabel("Count")
    ax.legend()
    _save(fig, output_dir / "age_by_site.png")


# ---------------------------------------------------------------------------
# Main EDA runner
# ---------------------------------------------------------------------------

def run_eda(df_train: pd.DataFrame, output_dir: Path) -> None:
    """
    Run all EDA plots on the TRAINING portion only.
    Writes figures to output_dir.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    plot_class_distribution(df_train, output_dir)
    plot_feature_distributions(df_train, output_dir)
    plot_correlation_heatmap(df_train, output_dir)
    plot_missingness_heatmap(df_train, output_dir)
    plot_site_distributions(df_train, output_dir)

    log.info("EDA complete. Figures saved to %s", output_dir)
