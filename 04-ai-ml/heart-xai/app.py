"""
Heart-XAI demo (Streamlit).

Loads the frozen, train-fitted pipelines from results/models/ and the frozen
operating thresholds from results/FREEZE.json, scores one patient, and explains
the prediction with KernelSHAP over the 11 raw clinical features.

Run:  streamlit run app.py
Research demo only -- not a medical device.
"""

import json
import warnings
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap
import streamlit as st

from src.preprocessing.pipeline import PRIMARY_FEATURES

ROOT = Path(__file__).resolve().parent
MODELS = {"mlp": "Multilayer Perceptron", "svm": "Linear SVM", "lr": "Logistic Regression",
          "stack": "Stacking (RF+XGB+LR)", "rf": "Random Forest", "et": "Extra Trees", "xgb": "XGBoost"}
LABELS = {
    "age": "Age", "sex": "Sex", "cp": "Chest pain type", "trestbps": "Resting BP",
    "chol": "Cholesterol", "fbs": "Fasting blood sugar >120", "restecg": "Resting ECG",
    "thalach": "Max heart rate", "exang": "Exercise angina", "oldpeak": "ST depression",
    "slope": "ST slope",
}


@st.cache_resource
def load_freeze():
    return json.loads((ROOT / "results" / "FREEZE.json").read_text())


@st.cache_resource
def load_model(name):
    return joblib.load(ROOT / "results" / "models" / f"{name}_train_fit.joblib")


@st.cache_data
def load_background(n=40):
    df = pd.read_csv(ROOT / "data" / "processed" / "clean.csv")
    train_idx = json.loads((ROOT / "data" / "splits" / "split_v1.json").read_text())["train_indices"]
    X = df.loc[train_idx, PRIMARY_FEATURES]
    X = X.fillna(X.median(numeric_only=True))
    return X.sample(n, random_state=42)


def explain(model, x_row, bg):
    f = lambda a: model.predict_proba(pd.DataFrame(a, columns=PRIMARY_FEATURES))[:, 1]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ex = shap.KernelExplainer(f, bg)
        sv = ex.shap_values(x_row, nsamples=300, silent=True)
    return pd.Series(np.asarray(sv).reshape(-1), index=PRIMARY_FEATURES), float(np.ravel(ex.expected_value)[0])


st.set_page_config(page_title="Heart-XAI demo", layout="wide")
st.title("Heart-XAI: explainable CAD risk")
st.caption("Frozen models from the locked protocol (UCI Heart Disease, 4 sites). Research demo, not for clinical use.")

freeze = load_freeze()
with st.sidebar:
    model_key = st.selectbox("Model", list(MODELS), format_func=lambda k: f"{MODELS[k]} ({k})")
    thr = float(freeze["thresholds"][model_key])
    st.write(f"Frozen threshold t* = **{thr:.2f}** (OOF recall >= 0.85)")
    st.divider()
    age = st.slider("Age", 28, 77, 54)
    sex = st.radio("Sex", [1, 0], format_func=lambda v: "Male" if v else "Female", horizontal=True)
    cp = st.selectbox("Chest pain type", [1, 2, 3, 4], index=3,
                      format_func=lambda v: {1: "1 typical angina", 2: "2 atypical angina",
                                             3: "3 non-anginal", 4: "4 asymptomatic"}[v])
    trestbps = st.slider("Resting BP (mm Hg)", 80, 200, 130)
    chol_known = st.checkbox("Cholesterol measured", value=True)
    chol = st.slider("Cholesterol (mg/dl)", 85, 603, 240) if chol_known else np.nan
    fbs = st.radio("Fasting blood sugar >120 mg/dl", [0, 1], format_func=lambda v: "Yes" if v else "No", horizontal=True)
    restecg = st.selectbox("Resting ECG", [0, 1, 2],
                           format_func=lambda v: {0: "0 normal", 1: "1 ST-T abnormality", 2: "2 LV hypertrophy"}[v])
    thalach = st.slider("Max heart rate", 60, 202, 140)
    exang = st.radio("Exercise-induced angina", [0, 1], format_func=lambda v: "Yes" if v else "No", horizontal=True)
    oldpeak = st.slider("ST depression (oldpeak)", -2.6, 6.2, 0.5, 0.1)
    slope = st.selectbox("ST slope", [1, 2, 3], index=1,
                         format_func=lambda v: {1: "1 upsloping", 2: "2 flat", 3: "3 downsloping"}[v])

x = pd.DataFrame([[age, sex, cp, trestbps, chol, fbs, restecg, thalach, exang, oldpeak, slope]],
                 columns=PRIMARY_FEATURES, dtype=float)
model = load_model(model_key)
p = float(model.predict_proba(x)[:, 1][0])
tier = "Low" if p < 0.30 else ("Moderate" if p <= 0.60 else "High")

c1, c2, c3 = st.columns(3)
c1.metric("Predicted CAD probability", f"{p:.1%}")
c2.metric("Decision at t*", "Positive" if p >= thr else "Negative")
c3.metric("Risk tier", tier)

st.subheader("Why this prediction (KernelSHAP, 11 raw features)")
with st.spinner("Computing SHAP values..."):
    sv, base = explain(model, x, load_background())
order = sv.abs().sort_values().index
fig, ax = plt.subplots(figsize=(7, 4))
ax.barh([LABELS[f] for f in order], sv[order], color=["#c0392b" if v > 0 else "#2471a3" for v in sv[order]])
ax.axvline(0, color="#555", lw=0.8)
ax.set_xlabel("Contribution to predicted probability (red raises risk, blue lowers it)")
fig.tight_layout()
st.pyplot(fig)
st.caption(f"Baseline (mean prediction on background sample) = {base:.2f}; baseline + contributions ~= {base + sv.sum():.2f}.")
