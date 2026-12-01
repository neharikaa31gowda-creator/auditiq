"""Clearly-labelled SYNTHETIC transaction generator.

Produces realistic-looking but entirely invented transactions, with a
known set of injected anomalies so the anomaly detector can be evaluated.
Never present this output as real company data.
"""
import csv
import random
from datetime import date, timedelta

from app.ml import CATEGORIES, DEPARTMENTS

VENDORS = {
    "Travel": ["SkyLine Travel", "CityStay Hotels", "QuickCab Ltd"],
    "Software": ["CloudSoft Inc", "DataWorks Ltd", "LicenceHub"],
    "Consulting": ["Meridian Advisory", "NorthBridge Consulting", "Apex Partners"],
    "Office Supplies": ["OfficeDepot Direct", "PaperTrail Supplies"],
    "Marketing": ["BrightAds Media", "SocialReach Co"],
    "Equipment": ["TechGear Supplies", "LabEquip Ltd"],
    "Training": ["SkillUp Academy", "ProLearn Institute"],
    "Utilities": ["CityPower Utility", "NetConnect Telecom"],
}
BASE_AMOUNT = {"Travel": 850, "Software": 1200, "Consulting": 4500,
               "Office Supplies": 180, "Marketing": 2200, "Equipment": 1600,
               "Training": 900, "Utilities": 420}


def generate(count: int = 2000, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    rows: list[dict] = []
    start = date(2025, 1, 6)
    for i in range(count):
        category = rng.choice(CATEGORIES)
        vendor = rng.choice(VENDORS[category])
        department = rng.choice(DEPARTMENTS)
        base = BASE_AMOUNT[category]
        amount = round(rng.gauss(base, base * 0.35), 2)
        amount = max(20.0, amount)
        d = start + timedelta(days=rng.randrange(0, 330))
        rows.append({
            "date": d.isoformat(),
            "vendor": vendor,
            "amount": amount,
            "category": category,
            "department": department,
            "description": f"{category} expense — {vendor}",
        })
    # Inject labelled anomalies (~4% of rows).
    n_anom = max(1, count // 25)
    for j in range(n_anom):
        kind = j % 4
        idx = rng.randrange(len(rows))
        r = dict(rows[idx])
        if kind == 0:  # duplicate invoice
            rows.append({**r, "description": r["description"] + " (duplicate invoice)"})
        elif kind == 1:  # round amount, very large
            r["amount"] = float(rng.choice([5000, 10000, 15000]))
            r["description"] += " — round-amount payment, no invoice ref"
            rows[idx] = r
        elif kind == 2:  # weekend posting
            d = date(2025, 3, 2)  # a Sunday
            r["date"] = d.isoformat()
            r["amount"] = round(r["amount"] * 3, 2)
            rows[idx] = r
        else:  # out-of-policy / rare vendor
            r["vendor"] = "Unknown Vendor LLC"
            r["amount"] = round(rng.uniform(4000, 9000), 2)
            r["description"] += " — vendor not on approved list"
            rows[idx] = r
    rng.shuffle(rows)
    return rows


def write_csv(rows: list[dict], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["date", "vendor", "amount", "category", "department", "description"])
        w.writeheader()
        w.writerows(rows)
