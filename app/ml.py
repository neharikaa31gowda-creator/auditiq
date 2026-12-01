"""Explainable anomaly detection + risk scoring.

Model: IsolationForest (scikit-learn) on numeric + one-hot features.
Risk score: 0-100, built from the model score plus transparent rule-based
boosts. Every boost is returned as a human-readable reason, so a reviewer
can see *why* a transaction was flagged — no black box.
"""
import math

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

CATEGORIES = ["Travel", "Software", "Consulting", "Office Supplies", "Marketing",
              "Equipment", "Training", "Utilities"]
DEPARTMENTS = ["Finance", "Engineering", "Sales", "Operations", "HR", "Legal"]


def _features(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["amount"] = pd.to_numeric(d["amount"], errors="coerce").fillna(0.0)
    d["log_amount"] = np.log1p(d["amount"].clip(lower=0))
    dates = pd.to_datetime(d["date"], errors="coerce")
    d["day_of_week"] = dates.dt.day_of_week.fillna(2).astype(int)
    d["is_weekend"] = (d["day_of_week"] >= 5).astype(int)
    d["is_round_100"] = ((d["amount"] % 100 == 0) & (d["amount"] >= 1000)).astype(int)
    for c in CATEGORIES:
        d[f"cat_{c}"] = (d["category"] == c).astype(int)
    for dep in DEPARTMENTS:
        d[f"dept_{dep}"] = (d["department"] == dep).astype(int)
    cols = ["amount", "log_amount", "day_of_week", "is_weekend", "is_round_100"] + \
        [f"cat_{c}" for c in CATEGORIES] + [f"dept_{d}" for d in DEPARTMENTS]
    return d[cols].astype(float)


def analyse_transactions(rows: list[dict]) -> list[dict]:
    """Return one result per row: anomaly_score, risk_score, reasons.

    Rows are dicts with date, vendor, amount, category, department, description.
    Raises ValueError if fewer than 10 rows (IsolationForest needs a sample).
    """
    if len(rows) < 10:
        raise ValueError("Need at least 10 transactions to run anomaly detection")
    df = pd.DataFrame(rows)
    X = _features(df)
    scaler = StandardScaler()
    Xs = scaler.fit_transform(X)
    # contamination is the expected share of anomalies in synthetic data.
    model = IsolationForest(n_estimators=200, contamination=0.08, random_state=42)
    model.fit(Xs)
    # decision_function: higher = more normal. Invert and scale to 0-100.
    raw = model.decision_function(Xs)
    lo, hi = float(raw.min()), float(raw.max())
    span = (hi - lo) or 1.0
    anomaly = [round(float((hi - v) / span * 100), 1) for v in raw]

    amounts = df["amount"].astype(float)
    mean, std = float(amounts.mean()), float(amounts.std() or 1.0)
    vendor_counts = df["vendor"].value_counts().to_dict()
    dup_keys = df.duplicated(subset=["vendor", "amount", "date"], keep=False)
    dates = pd.to_datetime(df["date"], errors="coerce")

    results = []
    for i, row in enumerate(rows):
        amount = float(row["amount"])
        z = (amount - mean) / std if std else 0.0
        reasons: list[str] = []
        risk = anomaly[i] * 0.55  # model contributes just over half
        if z > 3:
            risk += 25
            reasons.append(f"Amount ${amount:,.2f} is {z:.1f} std devs above the mean (${mean:,.2f})")
        elif z > 2:
            risk += 15
            reasons.append(f"Amount ${amount:,.2f} is {z:.1f} std devs above the mean (${mean:,.2f})")
        if amount >= 1000 and amount % 100 == 0:
            risk += 10
            reasons.append("Round amount ($%.2f) — round amounts need supporting detail" % amount)
        if vendor_counts.get(row["vendor"], 0) <= 2:
            risk += 12
            reasons.append(f"Rare vendor '{row['vendor']}' — only {vendor_counts.get(row['vendor'], 0)} transaction(s) in the dataset")
        if bool(dup_keys.iloc[i]):
            risk += 20
            reasons.append("Duplicate: same vendor, amount and date appear more than once")
        dow = dates.iloc[i]
        if pd.notna(dow) and dow.day_of_week >= 5:
            risk += 8
            reasons.append(f"Posted on a {dow.day_name()} — weekend spending is unusual")
        if anomaly[i] >= 70:
            reasons.append(f"IsolationForest anomaly score {anomaly[i]:.1f}/100 — this transaction is unlike the bulk of the data")
        if not reasons:
            reasons.append("No rule-based flags; model score is within the normal range")
        risk = max(0.0, min(100.0, round(float(risk), 1)))
        results.append({
            "anomaly_score": anomaly[i],
            "risk_score": risk,
            "reasons": reasons,
            "amount_zscore": round(float(z), 2),
        })
    return results
