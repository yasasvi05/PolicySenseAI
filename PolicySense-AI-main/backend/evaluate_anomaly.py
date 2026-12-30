r"""How well does the unusual-payment screening work? Measured against the labelled cases from inject_anomalies.py.

Run from the backend folder (after inject_anomalies.py):
    .\.venv312\Scripts\python.exe evaluate_anomaly.py
    .\.venv312\Scripts\python.exe evaluate_anomaly.py --sweep     (also tries other thresholds)

Reports, for the rules as shipped:
    recall              injected bursts / large payments that raised an alert
    near-miss alerts    large-but-ordinary payments that wrongly raised an alert (should be 0)
    false-alert rate    customers with no injected case who still received an alert on their normal data
    precision           alerts that contain an injected anomaly / all alerts
This is rule-based screening checked on synthetic data with injected cases; it is not a fraud-detection benchmark.
Writes anomaly_results.csv (every case) and prints a paper-ready table.
"""
import argparse
import csv
from collections import defaultdict
from datetime import datetime

from sqlalchemy import select

import app.anomaly as anomaly
from app import models
from app.db import SessionLocal


def load():
    with SessionLocal() as db:
        owner = {a.account_id: a.customer_id for a in db.scalars(select(models.BankAccount)).all()}
        by = defaultdict(list)
        for t in db.scalars(select(models.BankTransaction)).all():
            if t.account_id in owner:
                by[owner[t.account_id]].append(t)
    return by


def measure(by, now):
    cases = defaultdict(set)              # case id -> customers
    case_ids = {}
    for cid, ts in by.items():
        for t in ts:
            if t.transaction_id.startswith("ANOM-") and not t.transaction_id.startswith("ANOM-B9"):
                case_ids.setdefault(t.transaction_id.rsplit("-", 1)[0], cid)
    caught, near_alerts, rows = defaultdict(int), 0, []
    totals = defaultdict(int)
    alert_count = true_alerts = false_cust = normal_cust = 0
    injected_customers = set(case_ids.values())
    for cid, ts in by.items():
        alerts = anomaly.detect(ts, now=now)
        txn_ids = [{tx["transaction_id"] for tx in a["transactions"]} for a in alerts]
        alert_count += len(alerts)
        for ids in txn_ids:
            if any(i.startswith("ANOM-B") or i.startswith("ANOM-O") for i in ids):
                true_alerts += 1
        if cid not in injected_customers and not any(t.transaction_id.startswith("ANOM-") for t in ts):
            normal_cust += 1
            false_cust += bool(alerts)
        for case, owner in case_ids.items():
            if owner != cid:
                continue
            kind = {"B": "burst", "O": "large payment", "N": "near-miss"}[case[5]]
            hit = any(i.startswith(case + "-") for ids in txn_ids for i in ids)
            totals[kind] += 1
            if kind == "near-miss":
                near_alerts += hit
            else:
                caught[kind] += hit
            rows.append([case, cid, kind, "alert" if hit else "no alert", "correct" if hit == (kind != "near-miss") else "WRONG"])
    return {"totals": dict(totals), "caught": dict(caught), "near_alerts": near_alerts, "alerts": alert_count, "true_alerts": true_alerts,
            "false_customers": false_cust, "normal_customers": normal_cust}, rows


def show(label, r):
    t, c = r["totals"], r["caught"]
    pct = lambda a, b: f"{100 * a / b:.0f}% ({a}/{b})" if b else "-"
    print(f"| {label} | {pct(c.get('burst', 0), t.get('burst', 0))} | {pct(c.get('large payment', 0), t.get('large payment', 0))} | "
          f"{pct(r['near_alerts'], t.get('near-miss', 0))} | {pct(r['false_customers'], r['normal_customers'])} | {pct(r['true_alerts'], r['alerts'])} |")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep", action="store_true")
    args = ap.parse_args()
    by, now = load(), datetime.now()
    if not any(t.transaction_id.startswith("ANOM-") for ts in by.values() for t in ts):
        raise SystemExit("No labelled cases found. Run inject_anomalies.py first.")

    print("\n| Rules | Bursts caught | Large payments caught | Near-misses wrongly alerted | Normal customers alerted | Alert precision |")
    print("|---|---|---|---|---|---|")
    result, rows = measure(by, now)
    show(f"As shipped (floor Rs {anomaly.ABS_FLOOR:,.0f}, {anomaly.RATIO:g}x median, {anomaly.MAX_RATIO:g}x largest)", result)
    with open("anomaly_results.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["case", "customer", "kind", "result", "verdict"])
        w.writerows(rows)

    if args.sweep:
        keep = (anomaly.ABS_FLOOR, anomaly.RATIO, anomaly.MAX_RATIO)
        for floor, ratio, maxr in [(5000, 3, 1.0), (5000, 5, 1.0), (10000, 3, 1.5), (10000, 8, 1.5), (15000, 5, 1.5), (20000, 5, 2.0)]:
            anomaly.ABS_FLOOR, anomaly.RATIO, anomaly.MAX_RATIO = floor, ratio, maxr
            show(f"floor Rs {floor:,}, {ratio}x median, {maxr}x largest", measure(by, now)[0])
        anomaly.ABS_FLOOR, anomaly.RATIO, anomaly.MAX_RATIO = keep
    print("\nSaved anomaly_results.csv")


if __name__ == "__main__":
    main()
