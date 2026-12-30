r"""Add labelled unusual-payment cases to the banking data, so the alert feature has something to find.

Run from the backend folder:
    .\.venv312\Scripts\python.exe inject_anomalies.py            (add cases; safe to run again, it replaces its own)
    .\.venv312\Scripts\python.exe inject_anomalies.py --remove   (take them all away again)

It adds extra transactions whose ids start with ANOM-, so the evaluation script knows the right answers:
    ANOM-B...  a burst of 3 or 4 payments within a few minutes             (should raise an alert)
    ANOM-O...  one payment far above the customer's usual and largest      (should raise an alert)
    ANOM-N...  a large but ordinary payment just below the thresholds      (should NOT raise an alert)
It also adds one burst to the demo customer BANK1001 (Aarav) so the feature can be shown straight away.
Account balances are not changed; these are test transactions. Same seed = same cases.
"""
import argparse
import random
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from sqlalchemy import delete, select

import app.anomaly as anomaly
from app import models
from app.db import Base, SessionLocal, engine

NOW = datetime.now().replace(microsecond=0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=8, help="cases of each kind")
    ap.add_argument("--seed", type=int, default=5)
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--no-demo", action="store_true", help="do not add the demo burst for BANK1001")
    args = ap.parse_args()
    rnd = random.Random(args.seed)
    Base.metadata.create_all(engine)          # adds any table the running backend has not created yet

    with SessionLocal() as db:
        db.execute(delete(models.BankTransaction).where(models.BankTransaction.transaction_id.like("ANOM-%")))
        db.execute(delete(models.BankAlertReview))
        db.commit()
        if args.remove:
            print("Removed all ANOM- transactions and alert reviews.")
            return

        accounts = [a for a in db.scalars(select(models.BankAccount).where(models.BankAccount.account_status == "Active")).all()]
        by_customer = defaultdict(list)
        for a in accounts:
            by_customer[a.customer_id].append(a)
        txns = defaultdict(list)
        owner = {a.account_id: a.customer_id for a in accounts}
        for t in db.scalars(select(models.BankTransaction)).all():
            if t.account_id in owner:
                txns[owner[t.account_id]].append(t)

        def stats(cid):
            amounts = [t.amount for t in txns[cid] if anomaly.is_debit(t) and t.transaction_date >= NOW - timedelta(days=anomaly.HISTORY_DAYS)]
            return (median(amounts), max(amounts), len(amounts)) if len(amounts) >= anomaly.MIN_HISTORY + 1 else None

        eligible = [c for c in sorted(by_customer) if not c.startswith("BANK") and stats(c)]
        rnd.shuffle(eligible)
        need = args.count * 3
        if len(eligible) < need:
            raise SystemExit(f"Only {len(eligible)} customers have enough history; lower --count (needs {need}).")
        picks = {"B": eligible[:args.count], "O": eligible[args.count:2 * args.count], "N": eligible[2 * args.count:need]}

        def add(cid, tid, when, amount, desc):
            acct = by_customer[cid][0]
            db.add(models.BankTransaction(transaction_id=tid, account_id=acct.account_id, transaction_date=when, amount=float(amount),
                                          transaction_type="Payment", transaction_status="Successful", description=desc, fee=0.0))

        def when(days_back):
            return NOW - timedelta(days=days_back, hours=rnd.randint(0, 8), minutes=rnd.randint(0, 50))

        for n, cid in enumerate(picks["B"], 1):                       # bursts: payments that are small one by one
            start = when(rnd.randint(1, 10))
            for k in range(rnd.choice([3, 4])):
                add(cid, f"ANOM-B{n:03d}-{k + 1}", start + timedelta(minutes=k * rnd.randint(2, 6)), rnd.randrange(4000, 9001, 500),
                    f"UPI payment to unknown merchant {rnd.randint(1000, 9999)}")
        for n, cid in enumerate(picks["O"], 1):                       # one very large payment
            m, mx, _ = stats(cid)
            amount = max(15000, 6 * m, 2 * mx)
            add(cid, f"ANOM-O{n:03d}-1", when(rnd.randint(1, 10)), round(amount / 500) * 500, "NEFT transfer to new payee")
        for n, cid in enumerate(picks["N"], 1):                       # large but ordinary: should stay quiet
            m, mx, _ = stats(cid)
            limit = max(anomaly.ABS_FLOOR, anomaly.RATIO * m, anomaly.MAX_RATIO * mx)
            add(cid, f"ANOM-N{n:03d}-1", when(rnd.randint(1, 10)), int(limit * 0.8 / 100) * 100, "NEFT transfer to existing payee")

        if not args.no_demo and "BANK1001" in by_customer:
            start = NOW - timedelta(hours=3)
            base = stats("BANK1001")
            amount = round(max(12000, 1.6 * base[1]) / 500) * 500 if base else 15000      # clearly above anything Aarav has paid before
            for k in range(3):
                add("BANK1001", f"ANOM-B900-{k + 1}", start + timedelta(minutes=k * 4), amount, f"UPI payment to unknown merchant {4470 + k}")
        db.commit()
        print(f"Added {args.count} burst, {args.count} large-payment and {args.count} near-miss cases" + ("" if args.no_demo else ", plus a demo burst for BANK1001") + ".")
        print("Bursts      :", ", ".join(picks["B"]))
        print("Large       :", ", ".join(picks["O"]))
        print("Near-misses :", ", ".join(picks["N"]))


if __name__ == "__main__":
    main()
