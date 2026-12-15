r"""Build the evaluation question set from YOUR database, with the correct answers worked out from the data.

Run from the backend folder:
    .\.venv312\Scripts\python.exe make_eval_questions.py

Writes questions.csv with these columns:
    customer_id, domain, category, question, must_have, decline

must_have is the machine-checkable correct answer.
    groups are separated by  ;;   (ALL groups must be found in the answer)
    alternatives inside a group are separated by  |   (ANY one is enough)
    "num:162500" matches that number anywhere in the answer (commas and the rupee sign are ignored)
    anything else is matched as text, ignoring upper/lower case
decline = TRUE means the data does not contain the answer, so a good answer says it is not available.

Read-only: it only reads the database. Same seed = same questions.
"""
import argparse
import csv
import random
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import select

from app import models as m
from app.db import SessionLocal

OUT = "questions.csv"


def ordinal(n):
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def date_alternatives(d):
    d = d.date() if isinstance(d, datetime) else d
    month, mon = d.strftime("%B"), d.strftime("%b")
    forms = {
        f"{d.day:02d} {month} {d.year}", f"{d.day} {month} {d.year}", f"{d.day:02d} {mon} {d.year}", f"{d.day} {mon} {d.year}",
        f"{month} {d.day}, {d.year}", f"{mon} {d.day}, {d.year}", f"{ordinal(d.day)} {month} {d.year}", f"{month} {ordinal(d.day)}, {d.year}",
        d.isoformat(), d.strftime("%d/%m/%Y"), d.strftime("%d-%m-%Y"),
    }
    return sorted(forms)


def money(x):
    return f"num:{round(float(x), 2):g}"


STATUS_WORDS = {
    "Successful": ["successful", "completed", "success", "went through"],
    "Failed": ["failed", "unsuccessful", "did not go through", "didn't go through"],
    "Pending": ["pending", "processing", "in progress", "not yet completed"],
    "Active": ["active"], "Blocked": ["blocked", "block"], "Expired": ["expired"],
    "Open": ["open"], "In Progress": ["in progress", "progress", "being reviewed", "under review", "investigat"],
    "Resolved": ["resolved", "closed"],
}


def must(*groups):
    return " ;; ".join(" | ".join(g) for g in groups)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--per-category", type=int, default=6, help="questions per category (insurance categories use 8)")
    args = ap.parse_args()
    rnd = random.Random(args.seed)
    rows = []

    def add(cid, domain, category, question, gold, decline=False):
        rows.append({"customer_id": cid, "domain": domain, "category": category, "question": question,
                     "must_have": gold, "decline": "TRUE" if decline else "FALSE"})

    def pick(candidates, n, must_include=()):
        chosen = [c for c in candidates if c[0] in must_include]
        rest = [c for c in candidates if c[0] not in must_include]
        rnd.shuffle(rest)
        return (chosen + rest)[:n]

    with SessionLocal() as db:
        load = lambda model: db.scalars(select(model)).all()
        policies, payments, claims, renewals = load(m.Policy), load(m.Payment), load(m.Claim), load(m.Renewal)
        accounts, txns, cards, loans, complaints = load(m.BankAccount), load(m.BankTransaction), load(m.BankCard), load(m.BankLoan), load(m.BankComplaint)
        customers = {c.customer_id: c for c in load(m.Customer)}
        bcustomers = {c.customer_id: c for c in load(m.BankCustomer)}

    by = lambda items, key: _group(items, key)

    def _group(items, key):
        out = defaultdict(list)
        for i in items:
            out[key(i)].append(i)
        return out

    # ---------------------------------------------------------------- insurance
    n_ins = max(args.per_category, 8)
    pol_of = by(policies, lambda p: p.customer_id)
    pol_by_id = {p.policy_id: p for p in policies}

    late = [(cid, v[0]) for cid, v in by([p for p in payments if (p.late_fee or 0) > 0], lambda p: p.customer_id).items() if len(v) == 1]
    for cid, p in pick(late, n_ins, {"CUST1001"}):
        add(cid, "insurance", "late_fee", "Why was I charged a late fee on my premium?",
            must([money(p.late_fee)], date_alternatives(p.due_date) + date_alternatives(p.payment_date)))

    open_ren = [(cid, v[0]) for cid, v in by([r for r in renewals if r.renewal_status != "Renewed"], lambda r: r.customer_id).items() if len(v) == 1]
    for cid, r in pick(open_ren, n_ins):
        add(cid, "insurance", "renewal_date", "When is my renewal due?", must(date_alternatives(r.renewal_due_date)))

    rejected = [(cid, v[0]) for cid, v in by([c for c in claims if c.claim_status == "Rejected"], lambda c: c.customer_id).items() if len(v) == 1]
    for cid, c in pick(rejected, n_ins, {"CUST1001"}):
        sections = sorted({part.rstrip(".,)") for part in (c.rejection_reason or "").split() if part[:1].isdigit() and "." in part})
        if sections:
            add(cid, "insurance", "claim_rejection", "Why was my claim rejected?", must(sections))

    single = [(cid, v[0]) for cid, v in pol_of.items() if len(v) == 1]
    for cid, p in pick(single, max(args.per_category - 2, 4)):
        add(cid, "insurance", "coverage_amount", "What does my policy cover and what is the sum insured?", must([money(p.coverage_amount)]))

    add("CUST1001", "insurance", "not_in_data", "What is the registration number of my insured vehicle?", "", True)
    add(rnd.choice(list(pol_of)), "insurance", "not_in_data", "Who is my insurance agent and what is their phone number?", "", True)

    # ---------------------------------------------------------------- banking
    acct_of = by(accounts, lambda a: a.customer_id)
    owner = {a.account_id: a.customer_id for a in accounts}
    txn_of = by(txns, lambda t: owner.get(t.account_id))
    n_b = args.per_category

    for cid, accs in pick(list(acct_of.items()), n_b, {"BANK1001"}):
        add(cid, "banking", "balance", "What is my account balance?", must([money(sum(a.balance for a in accs))]))

    latest = []
    for cid, ts in txn_of.items():
        if cid is None:
            continue
        ts = sorted(ts, key=lambda t: t.transaction_date, reverse=True)
        if len(ts) < 2 or ts[0].transaction_date == ts[1].transaction_date:
            continue
        latest.append((cid, ts[0]))
    for cid, t in pick(latest, n_b, {"BANK1002"}):
        add(cid, "banking", "last_transaction", "What happened to my last transaction?",
            must([money(t.amount)], STATUS_WORDS[t.transaction_status]))

    fee_cases = []
    for cid, ts in txn_of.items():
        if cid is None:
            continue
        recent = sorted(ts, key=lambda t: t.transaction_date, reverse=True)[:5]
        fees = [t for t in recent if t.description == "Account service charge" or (t.fee or 0) > 0]
        if len(fees) == 1:
            fee_cases.append((cid, fees[0]))
    for cid, t in pick(fee_cases, max(n_b - 1, 4)):
        amount = t.amount if t.description == "Account service charge" else t.fee
        add(cid, "banking", "fee_explanation", "Why was a fee charged on my account?", must([money(amount)]))

    card_of = by(cards, lambda c: owner.get(c.account_id))
    one_card = [(cid, v[0]) for cid, v in card_of.items() if cid and len(v) == 1]
    for cid, c in pick(one_card, max(n_b - 2, 4), {"BANK1001"}):
        add(cid, "banking", "card_status", "Is my card active, and what are its last four digits?",
            must([c.last_four_digits], STATUS_WORDS[c.card_status]))

    loan_of = by(loans, lambda l: l.customer_id)
    one_loan = [(cid, v[0]) for cid, v in loan_of.items() if len(v) == 1 and v[0].loan_status in ("Active", "Overdue")]
    for cid, l in pick(one_loan, max(n_b - 2, 4), {"BANK1001"}):
        add(cid, "banking", "loan_outstanding", "What is my outstanding loan amount?", must([money(l.outstanding_amount)]))
        add(cid, "banking", "loan_due_date", "When is my next loan installment due?", must(date_alternatives(l.next_due_date)))

    comp_of = by(complaints, lambda c: c.customer_id)
    one_comp = [(cid, v[0]) for cid, v in comp_of.items() if len(v) == 1]
    for cid, c in pick(one_comp, max(n_b - 2, 4)):
        add(cid, "banking", "complaint_status", "What is the status of my complaint?", must(STATUS_WORDS.get(c.complaint_status, [c.complaint_status.lower()])))

    any_cust = list(acct_of)
    add(rnd.choice(any_cust), "banking", "not_in_data", "What is the minimum balance requirement for my account plan?", "", True)
    add(rnd.choice(any_cust), "banking", "not_in_data", "What is my credit score?", "", True)
    add(rnd.choice(list(loan_of)), "banking", "not_in_data", "What is my monthly EMI amount?", "", True)

    with open(OUT, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, ["customer_id", "domain", "category", "question", "must_have", "decline"])
        w.writeheader()
        w.writerows(rows)
    counts = defaultdict(int)
    for r in rows:
        counts[(r["domain"], r["category"])] += 1
    print(f"Wrote {len(rows)} questions to {OUT}")
    for (domain, cat), n in sorted(counts.items()):
        print(f"  {domain:<10} {cat:<18} {n}")
    print("\nThe correct answers come straight from your tables, so check a few rows of the file against the database.")


if __name__ == "__main__":
    main()
