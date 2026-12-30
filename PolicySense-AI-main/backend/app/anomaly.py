"""Transaction screening: flag payments that look unusual compared with the customer's own history.

This is rule-based screening, not a fraud decision. Two rules are used, both explained to the customer in plain numbers:

  1. Unusually large payment  a debit that is at least Rs 10,000, at least 5 times the customer's usual (median)
                              debit, and at least 1.5 times the largest debit they have made before.
  2. Burst of payments        3 or more debits within 30 minutes that add up to at least Rs 10,000.

Risk is low, medium or high depending on which rules fire. The thresholds are plain constants below so they can be
discussed and tuned. Nothing here blocks a payment; the customer is only asked to confirm or report it.
"""
import hashlib
from datetime import datetime, timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models

DEBIT_TYPES = ("Debit", "Payment", "Transfer")
MIN_HISTORY = 5               # debits needed before "usual" can be judged
ABS_FLOOR = 10_000.0          # ignore payments below this amount for the size rule
RATIO = 5.0                   # at least this many times the customer's median debit
MAX_RATIO = 1.5               # and at least this many times their largest earlier debit
BURST_COUNT = 3
BURST_MINUTES = 30
BURST_TOTAL = 10_000.0
HISTORY_DAYS = 365
WINDOW_DAYS = 30              # only recent transactions raise alerts

GUIDANCE = [
    "If you did not make these payments, block your card and UPI access in your bank's app, or call your bank on the number printed on your card or shown on its official website.",
    "Never share your OTP, PIN, CVV or password with anyone, including people who say they are from the bank.",
    "Do not click links in unexpected messages. Open your bank's app yourself instead.",
    "In India you can also report cyber fraud on the helpline 1930 or at cybercrime.gov.in (check the official site for the current details).",
]


def money(value: float) -> str:
    return f"₹{value:,.2f}"


def is_debit(t: models.BankTransaction) -> bool:
    return (
        t.transaction_type in DEBIT_TYPES
        and t.transaction_status in ("Successful", "Pending")
        and t.description != "Account service charge"
    )


def _percentile(sorted_values: list[float], p: float) -> float:
    return sorted_values[min(len(sorted_values) - 1, int(p * (len(sorted_values) - 1) + 0.5))]


def _baseline(history: list[float]) -> dict:
    s = sorted(history)
    return {"median": round(median(s), 2), "largest": round(s[-1], 2),
            "typical_low": round(_percentile(s, 0.1), 2), "typical_high": round(_percentile(s, 0.9), 2), "debits": len(s)}


def _tx(t: models.BankTransaction) -> dict:
    return {"transaction_id": t.transaction_id, "date": t.transaction_date.isoformat(timespec="minutes"), "amount": t.amount,
            "description": t.description, "status": t.transaction_status}


def _key(ids: list[str]) -> str:
    return hashlib.sha1("|".join(sorted(ids)).encode()).hexdigest()[:16]


def detect(transactions: list[models.BankTransaction], now: datetime | None = None, window_days: int = WINDOW_DAYS) -> list[dict]:
    """Alerts for one customer's transactions (all accounts together), newest first."""
    now = now or datetime.now()
    txns = sorted(transactions, key=lambda t: t.transaction_date)
    debits = [t for t in txns if is_debit(t)]
    recent_from = now - timedelta(days=window_days)

    def baseline_before(t):
        history = [x.amount for x in debits if x.transaction_date < t.transaction_date
                   and x.transaction_date >= t.transaction_date - timedelta(days=HISTORY_DAYS)]
        return _baseline(history) if len(history) >= MIN_HISTORY else None

    # rule 1: unusually large single payments
    big = {}
    for t in debits:
        if t.transaction_date < recent_from:
            continue
        base = baseline_before(t)
        if base and t.amount >= max(ABS_FLOOR, RATIO * base["median"], MAX_RATIO * base["largest"]):
            big[t.transaction_id] = (t, base)

    # rule 2: bursts of payments
    recent = [t for t in debits if t.transaction_date >= recent_from]
    bursts, i = [], 0
    while i < len(recent):
        j = i
        while j + 1 < len(recent) and recent[j + 1].transaction_date - recent[i].transaction_date <= timedelta(minutes=BURST_MINUTES):
            j += 1
        group = recent[i:j + 1]
        if len(group) >= BURST_COUNT and sum(t.amount for t in group) >= BURST_TOTAL:
            bursts.append(group)
            i = j + 1
        else:
            i += 1

    alerts, in_burst = [], set()
    for group in bursts:
        ids = [t.transaction_id for t in group]
        in_burst.update(ids)
        total = round(sum(t.amount for t in group), 2)
        minutes = max(1, round((group[-1].transaction_date - group[0].transaction_date).total_seconds() / 60))
        base = baseline_before(group[0])
        flagged = [big[i][0] for i in ids if i in big]
        points = 2 + (1 if flagged else 0)
        reasons = [f"{len(group)} payments totalling {money(total)} were made within {minutes} minute{'s' if minutes != 1 else ''}."]
        if base:
            reasons.append(f"Your usual payment is about {money(base['median'])} (most are between {money(base['typical_low'])} and {money(base['typical_high'])}).")
        if flagged:
            reasons.append(f"{len(flagged)} of them {'is' if len(flagged) == 1 else 'are'} also much larger than anything you have paid before.")
        alerts.append({"kind": "burst", "points": points, "title": f"{len(group)} payments totalling {money(total)} in {minutes} minutes",
                       "reasons": reasons, "transactions": [_tx(t) for t in group], "total_amount": total, "baseline": base, "ids": ids,
                       "created_at": group[-1].transaction_date})

    for tid, (t, base) in big.items():
        if tid in in_burst:
            continue
        ratio = t.amount / base["median"] if base["median"] else None
        points = 2 if ratio and ratio >= 10 else 1
        reasons = [f"This payment of {money(t.amount)} is much larger than your usual payment of about {money(base['median'])}."]
        reasons.append(f"Your largest earlier payment was {money(base['largest'])}, and most of your payments are between {money(base['typical_low'])} and {money(base['typical_high'])}.")
        alerts.append({"kind": "large_payment", "points": points, "title": f"Unusually large payment of {money(t.amount)}",
                       "reasons": reasons, "transactions": [_tx(t)], "total_amount": t.amount, "baseline": base, "ids": [tid],
                       "created_at": t.transaction_date})

    for a in alerts:
        a["risk"] = "high" if a["points"] >= 3 else "medium" if a["points"] == 2 else "low"
        a["alert_key"] = _key(a.pop("ids"))
        a["created_at"] = a["created_at"].isoformat(timespec="minutes")
    return sorted(alerts, key=lambda a: a["created_at"], reverse=True)


def customer_transactions(db: Session, customer_id: str) -> list[models.BankTransaction]:
    ids = db.scalars(select(models.BankAccount.account_id).where(models.BankAccount.customer_id == customer_id)).all()
    if not ids:
        return []
    return db.scalars(select(models.BankTransaction).where(models.BankTransaction.account_id.in_(ids))).all()


def customer_alerts(db: Session, customer_id: str, include_reviewed: bool = False, now: datetime | None = None) -> list[dict]:
    alerts = detect(customer_transactions(db, customer_id), now=now)
    reviews = {r.alert_key: r for r in db.scalars(select(models.BankAlertReview).where(models.BankAlertReview.customer_id == customer_id)).all()}
    out = []
    for a in alerts:
        review = reviews.get(a["alert_key"])
        a["status"] = "new" if not review else ("confirmed" if review.decision == "me" else "reported")
        if review and not include_reviewed and review.decision == "me":
            continue
        a["guidance"] = GUIDANCE if a["status"] in ("new", "reported") else []
        out.append(a)
    return out


class AlertError(ValueError):
    pass


def review_alert(db: Session, customer_id: str, alert_key: str, decision: str) -> dict:
    if decision not in ("me", "not_me"):
        raise AlertError("Decision must be 'me' or 'not_me'.")
    if alert_key not in {a["alert_key"] for a in detect(customer_transactions(db, customer_id))}:
        raise AlertError("Alert not found.")
    row = db.scalars(select(models.BankAlertReview).where(
        models.BankAlertReview.customer_id == customer_id, models.BankAlertReview.alert_key == alert_key)).first()
    if row:
        row.decision, row.decided_at = decision, datetime.utcnow()
    else:
        db.add(models.BankAlertReview(customer_id=customer_id, alert_key=alert_key, decision=decision))
    db.commit()
    return next(a for a in customer_alerts(db, customer_id, include_reviewed=True) if a["alert_key"] == alert_key)


def assistant_record(db: Session, customer_id: str) -> dict:
    alerts = customer_alerts(db, customer_id, include_reviewed=True)
    return {
        "alerts_found": len(alerts),
        "alerts": [{"risk": a["risk"], "title": a["title"], "reasons": a["reasons"], "date": a["created_at"], "status": a["status"],
                    "transactions": [{"id": t["transaction_id"], "amount": t["amount"], "description": t["description"]} for t in a["transactions"]]}
                   for a in alerts[:3]],
        "how_it_works": "Each payment is compared with the customer's own history; this is a screening check, not a fraud decision.",
        "safety_advice": GUIDANCE,
    }
