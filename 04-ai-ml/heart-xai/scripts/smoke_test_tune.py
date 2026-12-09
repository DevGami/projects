"""
Smoke test: run 2 Optuna trials for each model to verify the full stack
(XGBoost 3.4.1, sklearn 1.8, numpy 2.3, imbalanced-learn 0.14) works
on Python 3.13.

Run: python scripts/smoke_test_tune.py
Expected: all 5 models complete without error, OOF AUC printed.
"""
import logging
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("smoke_test")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.data.loader import load_train
from src.data.split import load_folds
from src.models.train import train_model

df_train = load_train()
folds, _ = load_folds(ROOT / "data" / "splits")

# Use only the first 2 folds to keep it fast
folds_subset = folds[:2]

results = {}
for model_name in ["dummy", "lr", "rf", "xgb", "stack"]:
    log.info("=" * 50)
    log.info("Smoke test: %s (2 trials, 2 folds)", model_name)
    try:
        if model_name == "stack":
            best_base = {
                "rf": results["rf"]["best_params"],
                "xgb": results["xgb"]["best_params"],
                "lr": results["lr"]["best_params"],
            }
        else:
            best_base = None

        r = train_model(
            model_name,
            df_train,
            folds_subset,
            output_dir=ROOT / "results" / "smoke" / model_name,
            seed=42,
            best_base_params=best_base,
            n_trials=2,
            models_dir=ROOT / "results" / "smoke" / "models",
        )
        results[model_name] = r
        log.info("PASS  %s — OOF AUC=%.4f", model_name, r.get("oof_auc", float("nan")))
    except Exception as e:
        log.error("FAIL  %s — %s: %s", model_name, type(e).__name__, e)
        import traceback; traceback.print_exc()
        sys.exit(1)

log.info("=" * 50)
log.info("Smoke test PASSED for all models on Python 3.13 / numpy 2.3 / sklearn 1.8 / XGBoost 3.4")
