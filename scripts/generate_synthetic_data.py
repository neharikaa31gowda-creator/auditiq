#!/usr/bin/env python3
"""Generate clearly-labelled SYNTHETIC AuditIQ transactions.

Usage:
    python scripts/generate_synthetic_data.py [--count 2000] [--out data/sample_transactions.csv]

Output is entirely invented data with injected anomalies (duplicate
invoices, round amounts, weekend postings, out-of-policy vendors).
Never present it as real company data.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.synthetic import generate, write_csv


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--count", type=int, default=2000)
    p.add_argument("--out", default="data/sample_transactions.csv")
    args = p.parse_args()
    rows = generate(count=args.count)
    write_csv(rows, args.out)
    print(f"Wrote {len(rows)} SYNTHETIC transactions to {args.out}")


if __name__ == "__main__":
    main()
