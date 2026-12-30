r"""PolicySense AI - data consistency checker (READ-ONLY).

Run from the backend folder:
    .\.venv312\Scripts\python.exe check_data_consistency.py

It only runs SELECT queries against whatever database your .env points to.
Nothing is changed. It prints a summary and writes every offending record to
data_consistency_report.csv so you can open it in Excel.

Severity
    ERROR  records contradict each other or a policy document. Fix these first.
    WARN   suspicious or unrealistic, but not strictly contradictory.
    INFO   observations that explain how the assistant will behave.
"""
import csv
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import inspect, select

from app import models as m
from app.config import settings
from app.db import SessionLocal, engine

TODAY = date.today()
REPORT = Path("data_consistency_report.csv")
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

results = []  # (rule_id, severity, description, [(table, record_id, detail), ...])


def check(rule, severity, description, rows):
    results.append((rule, severity, description, list(rows)))


def d(value):
    """datetime -> date; leaves dates and None alone."""
    return value.date() if isinstance(value, datetime) else value


def collect(db):
    """Run every rule against an open session. Fills `results`."""
    results.clear()
    load = lambda model: db.scalars(select(model)).all()
    customers, policies, payments = load(m.Customer), load(m.Policy), load(m.Payment)
    claims, renewals = load(m.Claim), load(m.Renewal)
    bcustomers, accounts, txns = load(m.BankCustomer), load(m.BankAccount), load(m.BankTransaction)
    cards, loans, complaints = load(m.BankCard), load(m.BankLoan), load(m.BankComplaint)
    users, docs, chunks, logs = load(m.User), load(m.Document), load(m.DocumentChunk), load(m.QueryLog)
    plan_requests = load(m.PolicyPaymentPlan) if inspect(db.get_bind()).has_table("policy_payment_plans") else []
    ratings = load(m.ResponseFeedback) if inspect(db.get_bind()).has_table("response_feedback") else []
    counts = [("customers", customers), ("policies", policies), ("payments", payments), ("claims", claims),
              ("renewals", renewals), ("bank_customers", bcustomers), ("accounts", accounts), ("transactions", txns),
              ("cards", cards), ("loans", loans), ("complaints", complaints), ("users", users),
              ("documents", docs), ("chunks", chunks), ("query_logs", logs), ("payment_plans", plan_requests), ("feedback", ratings)]

    cust = {c.customer_id: c for c in customers}
    pol = {p.policy_id: p for p in policies}
    bcust = {c.customer_id: c for c in bcustomers}
    acct = {a.account_id: a for a in accounts}
    txn = {t.transaction_id: t for t in txns}
    user_by_id = {u.id: u for u in users}

    # ------------------------------------------------------------------ INSURANCE
    orphans = [("policies", p.policy_number, f"customer {p.customer_id} missing") for p in policies if p.customer_id not in cust]
    for table, rows, key in (("payments", payments, "payment_id"), ("claims", claims, "claim_id"), ("renewals", renewals, "renewal_id")):
        for r in rows:
            if r.customer_id not in cust or r.policy_id not in pol:
                orphans.append((table, getattr(r, key), "customer or policy missing"))
    check("I01", "ERROR", "Policies, payments, claims or renewals point to a customer/policy that does not exist", orphans)

    owner_bad = []
    for table, rows, key in (("payments", payments, "payment_id"), ("claims", claims, "claim_id"), ("renewals", renewals, "renewal_id")):
        for r in rows:
            p = pol.get(r.policy_id)
            if p and p.customer_id != r.customer_id:
                owner_bad.append((table, getattr(r, key), f"row says {r.customer_id} but policy {p.policy_number} belongs to {p.customer_id}"))
    check("I02", "ERROR", "Payment/claim/renewal customer differs from the owner of its policy", owner_bad)

    check("I03", "ERROR", "Policy expiry date is not after its issue date",
          [("policies", p.policy_number, f"issue {p.issue_date}, expiry {p.expiry_date}") for p in policies if p.expiry_date <= p.issue_date])
    check("I04", "WARN", "Policy renewal_due_date is more than 1 day away from expiry_date",
          [("policies", p.policy_number, f"expiry {p.expiry_date}, renewal due {p.renewal_due_date}") for p in policies
           if abs((p.renewal_due_date - p.expiry_date).days) > 1])
    check("I05", "ERROR", "Policy status contradicts its dates (Active but already expired, or Expired but not yet expired)",
          [("policies", p.policy_number, f"{p.policy_status}, expiry {p.expiry_date}") for p in policies
           if (p.policy_status == "Active" and p.expiry_date < TODAY) or (p.policy_status == "Expired" and p.expiry_date >= TODAY)])

    # Payments
    check("I06", "ERROR", "Paid payment has no payment date or no amount",
          [("payments", p.transaction_id, f"date {p.payment_date}, amount {p.amount_paid}") for p in payments
           if p.payment_status == "Paid" and (p.payment_date is None or (p.amount_paid or 0) <= 0)])
    check("I07", "ERROR", "Pending/Overdue payment already has a payment date or amount paid",
          [("payments", p.transaction_id, f"{p.payment_status}, date {p.payment_date}, amount {p.amount_paid}") for p in payments
           if p.payment_status != "Paid" and (p.payment_date is not None or (p.amount_paid or 0) > 0)])
    check("I08", "ERROR", "Overdue payment whose due date is still in the future",
          [("payments", p.transaction_id, f"due {p.due_date}") for p in payments if p.payment_status == "Overdue" and p.due_date >= TODAY])
    check("I09", "WARN", "Pending payment more than 30 days past due (should probably be Overdue)",
          [("payments", p.transaction_id, f"due {p.due_date}") for p in payments
           if p.payment_status == "Pending" and p.due_date < TODAY - timedelta(days=30)])

    def expected_fee(policy_type, days_late):
        """Late fee according to the sample policy documents. None = no document for this type."""
        if policy_type == "Health":      # Health_Secure_Plus_Terms.txt, Section 6.2
            return 0 if days_late <= 0 else 500 if days_late <= 15 else 1000 if days_late <= 30 else None
        if policy_type == "Motor":       # Motor_Shield_Terms.txt, Section 5.1
            return 0 if days_late <= 0 else 300 if days_late <= 15 else None
        return None

    fee_bad, fee_nodoc = [], []
    for p in payments:
        po = pol.get(p.policy_id)
        if not po:
            continue
        days_late = (d(p.payment_date) - p.due_date).days if p.payment_date else None
        if days_late is None:
            continue
        want = expected_fee(po.policy_type, days_late)
        if want is None:
            if (p.late_fee or 0) > 0:
                fee_nodoc.append(("payments", p.transaction_id, f"{po.policy_type}: late fee {p.late_fee} but no policy document defines one (paid {days_late} days late)"))
        elif abs((p.late_fee or 0) - want) > 0.01:
            fee_bad.append(("payments", p.transaction_id, f"{po.policy_type} paid {days_late} days late: late_fee {p.late_fee}, policy document says {want}"))
    check("I10", "ERROR", "Late fee does not match the fee schedule in the policy document (Health 6.2, Motor 5.1)", fee_bad)
    check("I11", "WARN", "Late fee charged for a policy type that has no policy document / fee rule (Life, Travel, General...)", fee_nodoc)
    check("I12", "ERROR", "Overdue payment has a late fee but no payment date, so 'days late' cannot be explained",
          [("payments", p.transaction_id, f"late fee {p.late_fee}, no payment date") for p in payments
           if p.payment_status == "Overdue" and (p.late_fee or 0) > 0])
    check("I13", "ERROR", "Payment due date is before the policy was issued",
          [("payments", p.transaction_id, f"due {p.due_date}, policy issued {pol[p.policy_id].issue_date}") for p in payments
           if p.policy_id in pol and p.due_date < pol[p.policy_id].issue_date])
    check("I14", "WARN", "Paid amount differs from the policy premium",
          [("payments", p.transaction_id, f"paid {p.amount_paid}, premium {pol[p.policy_id].premium_amount}") for p in payments
           if p.payment_status == "Paid" and p.policy_id in pol and abs((p.amount_paid or 0) - pol[p.policy_id].premium_amount) > 0.01])

    # Claims
    check("I15", "ERROR", "Claim date is outside the policy period (claim on a policy that was not in force)",
          [("claims", c.claim_id, f"claim {c.claim_date}, policy {pol[c.policy_id].issue_date} to {pol[c.policy_id].expiry_date}") for c in claims
           if c.policy_id in pol and not (pol[c.policy_id].issue_date <= c.claim_date <= pol[c.policy_id].expiry_date)])
    check("I16", "ERROR", "Claim date is in the future", [("claims", c.claim_id, str(c.claim_date)) for c in claims if c.claim_date > TODAY])
    check("I17", "ERROR", "Rejected claim has no rejection reason",
          [("claims", c.claim_id, "reason empty") for c in claims if c.claim_status == "Rejected" and not (c.rejection_reason or "").strip()])
    check("I18", "WARN", "Rejection reason is a placeholder (assistant cannot give a real explanation)",
          [("claims", c.claim_id, c.rejection_reason) for c in claims if c.rejection_reason and "synthetic demo" in c.rejection_reason.lower()])
    check("I19", "WARN", "Non-rejected claim still carries a rejection reason",
          [("claims", c.claim_id, f"{c.claim_status}: {c.rejection_reason}") for c in claims if c.claim_status != "Rejected" and c.rejection_reason])
    check("I20", "ERROR", "Settlement amount contradicts the claim status or exceeds the claim amount",
          [("claims", c.claim_id, f"{c.claim_status}, claim {c.claim_amount}, settlement {c.settlement_amount}") for c in claims
           if (c.claim_status == "Settled" and not c.settlement_amount)
           or (c.settlement_amount and c.claim_status not in ("Settled", "Approved"))
           or (c.settlement_amount and c.settlement_amount > c.claim_amount + 0.01)])
    check("I21", "WARN", "Claim amount is larger than the policy's sum insured",
          [("claims", c.claim_id, f"claim {c.claim_amount}, cover {pol[c.policy_id].coverage_amount}") for c in claims
           if c.policy_id in pol and c.claim_amount > pol[c.policy_id].coverage_amount])

    # Renewals
    check("I22", "ERROR", "Renewal status and renewal_date disagree (Renewed without a date, a date without Renewed, or a future date)",
          [("renewals", r.renewal_id, f"{r.renewal_status}, renewal_date {r.renewal_date}") for r in renewals
           if (r.renewal_status == "Renewed" and not r.renewal_date) or (r.renewal_status != "Renewed" and r.renewal_date)
           or (r.renewal_date and r.renewal_date > TODAY)])
    check("I23", "ERROR", "Overdue renewal whose due date is still in the future",
          [("renewals", r.renewal_id, f"due {r.renewal_due_date}") for r in renewals if r.renewal_status == "Overdue" and r.renewal_due_date >= TODAY])
    check("I24", "WARN", "Pending renewal already past its due date (should be Overdue)",
          [("renewals", r.renewal_id, f"due {r.renewal_due_date}") for r in renewals if r.renewal_status == "Pending" and r.renewal_due_date < TODAY])
    check("I25", "WARN", "Renewal due date differs from the policy's renewal_due_date",
          [("renewals", r.renewal_id, f"renewal {r.renewal_due_date}, policy {pol[r.policy_id].renewal_due_date}") for r in renewals
           if r.policy_id in pol and r.renewal_status != "Renewed" and r.renewal_due_date != pol[r.policy_id].renewal_due_date])
    open_by_policy = Counter(r.policy_id for r in renewals if r.renewal_status != "Renewed")
    check("I26", "WARN", "More than one open (not Renewed) renewal on the same policy",
          [("policies", pol[pid].policy_number if pid in pol else pid, f"{n} open renewals") for pid, n in open_by_policy.items() if n > 1])
    check("I27", "WARN", "Upcoming/Pending renewal on an Expired policy (an expired, unrenewed policy should show Overdue)",
          [("renewals", r.renewal_id, f"policy {pol[r.policy_id].policy_number} is Expired, renewal {r.renewal_status}") for r in renewals
           if r.renewal_status in ("Upcoming", "Pending") and r.policy_id in pol and pol[r.policy_id].policy_status == "Expired"])

    # Insurance customers
    emails = defaultdict(list)
    for c in customers:
        emails[c.email.lower().strip()].append(c.customer_id)
    check("I28", "ERROR", "Duplicate insurance customer emails", [("customers", ", ".join(v), k) for k, v in emails.items() if len(v) > 1])
    check("I29", "WARN", "Invalid email, phone (<10 digits) or pincode (not 6 digits)",
          [("customers", c.customer_id, f"email {c.email}, phone {c.phone}, pincode {c.pincode}") for c in customers
           if not EMAIL.match(c.email) or len(re.sub(r"\D", "", c.phone or "")) < 10 or not re.fullmatch(r"\d{6}", c.pincode or "")])
    check("I30", "WARN", "Customer age under 18 or over 100, or customer_since before age 18 / in the future",
          [("customers", c.customer_id, f"dob {c.date_of_birth}, customer_since {c.customer_since}") for c in customers
           if (TODAY - c.date_of_birth).days / 365.25 < 18 or (TODAY - c.date_of_birth).days / 365.25 > 100
           or c.customer_since > TODAY or (c.customer_since - c.date_of_birth).days / 365.25 < 18])
    check("I31", "WARN", "Policy issued before the customer joined",
          [("policies", p.policy_number, f"issued {p.issue_date}, customer since {cust[p.customer_id].customer_since}") for p in policies
           if p.customer_id in cust and p.issue_date < cust[p.customer_id].customer_since])
    has_policy = {p.customer_id for p in policies}
    check("I32", "INFO", "Insurance customers with no policies (their dashboard and assistant answers will be empty)",
          [("customers", c.customer_id, c.full_name) for c in customers if c.customer_id not in has_policy])

    from app import payment_plans as _plans
    check("P01", "ERROR", "Payment plan request points to a missing policy, another customer's policy, or a plan not permitted for that policy type",
          [("policy_payment_plans", r.id, f"policy {r.policy_id}, plan {r.plan}") for r in plan_requests
           if r.policy_id not in pol or pol[r.policy_id].customer_id != r.customer_id
           or r.plan not in _plans.rules_for(pol[r.policy_id].policy_type)])

    # ------------------------------------------------------------------ BANKING
    owner_of_acct = {a.account_id: a.customer_id for a in accounts}
    check("B01", "ERROR", "Bank accounts, transactions, cards, loans or complaints point to something that does not exist", (
        [("bank_accounts", a.account_number, f"customer {a.customer_id} missing") for a in accounts if a.customer_id not in bcust]
        + [("bank_transactions", t.transaction_id, f"account {t.account_id} missing") for t in txns if t.account_id not in acct]
        + [("bank_cards", c.card_id, f"account {c.account_id} missing") for c in cards if c.account_id not in acct]
        + [("bank_loans", l.loan_id, f"customer {l.customer_id} missing") for l in loans if l.customer_id not in bcust]
        + [("bank_complaints", c.complaint_id, f"customer {c.customer_id} missing") for c in complaints if c.customer_id not in bcust]
        + [("bank_complaints", c.complaint_id, f"transaction {c.transaction_id} missing") for c in complaints if c.transaction_id and c.transaction_id not in txn]))
    check("B02", "ERROR", "Complaint is linked to a transaction that belongs to a DIFFERENT customer",
          [("bank_complaints", c.complaint_id, f"complaint by {c.customer_id}, but {c.transaction_id} belongs to {owner_of_acct.get(txn[c.transaction_id].account_id)}") for c in complaints
           if c.transaction_id in txn and owner_of_acct.get(txn[c.transaction_id].account_id) != c.customer_id])
    check("B03", "WARN", "Negative account balance", [("bank_accounts", a.account_number, a.balance) for a in accounts if a.balance < 0])
    check("B04", "ERROR", "Account opened in the future", [("bank_accounts", a.account_number, str(a.opened_date)) for a in accounts if a.opened_date > TODAY])
    check("B05", "WARN", "Account opened before the customer joined the bank",
          [("bank_accounts", a.account_number, f"opened {a.opened_date}, customer since {bcust[a.customer_id].customer_since}") for a in accounts
           if a.customer_id in bcust and a.opened_date < bcust[a.customer_id].customer_since])
    check("B06", "WARN", "Account number is not 12 digits or is duplicated",
          [("bank_accounts", a.account_number, "bad length or non-numeric") for a in accounts if not re.fullmatch(r"\d{12}", a.account_number or "")]
          + [("bank_accounts", n, "duplicate") for n, c in Counter(a.account_number for a in accounts).items() if c > 1])
    check("B07", "ERROR", "Transaction dated before its account was opened or in the future",
          [("bank_transactions", t.transaction_id, f"txn {d(t.transaction_date)}, account opened {acct[t.account_id].opened_date}") for t in txns
           if t.account_id in acct and (d(t.transaction_date) < acct[t.account_id].opened_date or d(t.transaction_date) > TODAY)])
    check("B08", "WARN", "Dormant account has transactions in the last 90 days",
          [("bank_transactions", t.transaction_id, f"account {acct[t.account_id].account_number} is {acct[t.account_id].account_status}") for t in txns
           if t.account_id in acct and acct[t.account_id].account_status != "Active" and d(t.transaction_date) >= TODAY - timedelta(days=90)])
    check("B09", "ERROR", "Transaction amount is zero/negative, or fee is larger than the amount",
          [("bank_transactions", t.transaction_id, f"amount {t.amount}, fee {t.fee}") for t in txns if t.amount <= 0 or (t.fee or 0) > t.amount])
    check("B10", "WARN", "Fee charged on a Failed transaction",
          [("bank_transactions", t.transaction_id, f"fee {t.fee}") for t in txns if t.transaction_status == "Failed" and (t.fee or 0) > 0])
    check("B11", "WARN", "Pending transaction older than 7 days (stale)",
          [("bank_transactions", t.transaction_id, str(d(t.transaction_date))) for t in txns
           if t.transaction_status == "Pending" and d(t.transaction_date) < TODAY - timedelta(days=7)])
    check("B12", "WARN", "Placeholder transaction description (assistant cannot tell transactions apart)",
          [("bank_transactions", t.transaction_id, t.description) for t in txns if "synthetic demo" in (t.description or "").lower()])
    check("B13", "ERROR", "Card status contradicts its expiry date (expired but not marked Expired, or marked Expired with a future date)",
          [("bank_cards", c.card_id, f"{c.card_status}, expiry {c.expiry_date}") for c in cards
           if (c.expiry_date < TODAY and c.card_status != "Expired") or (c.card_status == "Expired" and c.expiry_date >= TODAY)])
    check("B14", "ERROR", "Card last-four digits are not 4 digits", [("bank_cards", c.card_id, c.last_four_digits) for c in cards if not re.fullmatch(r"\d{4}", c.last_four_digits or "")])
    check("B15", "WARN", "Active card on an account that is not Active",
          [("bank_cards", c.card_id, f"account {acct[c.account_id].account_number} is {acct[c.account_id].account_status}") for c in cards
           if c.card_status == "Active" and c.account_id in acct and acct[c.account_id].account_status != "Active"])
    check("B16", "ERROR", "Loan outstanding is larger than the principal, or a Closed loan still has an outstanding amount",
          [("bank_loans", l.loan_id, f"{l.loan_status}, principal {l.principal_amount}, outstanding {l.outstanding_amount}") for l in loans
           if l.outstanding_amount > l.principal_amount + 0.01 or (l.loan_status == "Closed" and l.outstanding_amount > 0)])
    check("B17", "WARN", "Active/Overdue loan with zero outstanding, a Closed loan with a due date, or an active loan with no due date",
          [("bank_loans", l.loan_id, f"{l.loan_status}, outstanding {l.outstanding_amount}, due {l.next_due_date}") for l in loans
           if (l.loan_status != "Closed" and l.outstanding_amount <= 0) or (l.loan_status == "Closed" and l.next_due_date)
           or (l.loan_status != "Closed" and not l.next_due_date)])
    check("B18", "WARN", "Loan status contradicts its due date (Overdue but due date in the future, or Active but due date already passed)",
          [("bank_loans", l.loan_id, f"{l.loan_status}, due {l.next_due_date}") for l in loans
           if l.next_due_date and ((l.loan_status == "Overdue" and l.next_due_date >= TODAY) or (l.loan_status == "Active" and l.next_due_date < TODAY))])
    check("B19", "WARN", "Loan interest rate outside 1%-40%", [("bank_loans", l.loan_id, l.interest_rate) for l in loans if not 1 <= l.interest_rate <= 40])
    check("B20", "ERROR", "Complaint resolution contradicts its status (Resolved without a resolution, or open with a resolution)",
          [("bank_complaints", c.complaint_id, f"{c.complaint_status}, resolution {c.resolution!r}") for c in complaints
           if (c.complaint_status == "Resolved" and not c.resolution) or (c.complaint_status != "Resolved" and c.resolution)])
    check("B21", "ERROR", "Complaint dated in the future, before the customer joined, or before the transaction it refers to",
          [("bank_complaints", c.complaint_id, f"complaint {c.complaint_date}") for c in complaints
           if c.complaint_date > TODAY
           or (c.customer_id in bcust and c.complaint_date < bcust[c.customer_id].customer_since)
           or (c.transaction_id in txn and c.complaint_date < d(txn[c.transaction_id].transaction_date))])
    cards_of = defaultdict(int)
    for c in cards:
        if c.account_id in owner_of_acct:
            cards_of[owner_of_acct[c.account_id]] += 1
    loans_of = Counter(l.customer_id for l in loans)
    check("B22", "WARN", "Complaint category does not match the customer's data (Card Issue with no card, Loan Query with no loan, Failed Transaction on a successful one)",
          [("bank_complaints", c.complaint_id, f"{c.category} for {c.customer_id}") for c in complaints
           if (c.category == "Card Issue" and not cards_of[c.customer_id]) or (c.category == "Loan Query" and not loans_of[c.customer_id])
           or (c.category == "Failed Transaction" and c.transaction_id in txn and txn[c.transaction_id].transaction_status != "Failed")])
    bemails = defaultdict(list)
    for c in bcustomers:
        bemails[c.email.lower().strip()].append(c.customer_id)
    check("B23", "ERROR", "Duplicate banking customer emails", [("bank_customers", ", ".join(v), k) for k, v in bemails.items() if len(v) > 1])
    check("B24", "WARN", "Invalid banking customer email or phone",
          [("bank_customers", c.customer_id, f"{c.email} / {c.phone}") for c in bcustomers
           if not EMAIL.match(c.email) or len(re.sub(r"\D", "", c.phone or "")) < 10])
    check("B25", "INFO", "Same email used by both an insurance and a banking customer",
          [("customers/bank_customers", e, "") for e in set(emails) & set(bemails)])

    # ------------------------------------------------------------------ USERS
    user_bad = []
    for u in users:
        if u.role == "customer":
            if u.domain == "banking":
                c = bcust.get(u.bank_customer_id)
                if not c or u.customer_id:
                    user_bad.append(("users", u.email, f"banking user has bank_customer_id={u.bank_customer_id}, customer_id={u.customer_id}"))
                elif c.email.lower() != u.email.lower():
                    user_bad.append(("users", u.email, f"login email differs from bank customer email {c.email}"))
            else:
                c = cust.get(u.customer_id)
                if not c or u.bank_customer_id:
                    user_bad.append(("users", u.email, f"insurance user has customer_id={u.customer_id}, bank_customer_id={u.bank_customer_id}"))
                elif c.email.lower() != u.email.lower():
                    user_bad.append(("users", u.email, f"login email differs from customer email {c.email}"))
        elif u.customer_id or u.bank_customer_id:
            user_bad.append(("users", u.email, "admin account is linked to a customer"))
    check("U01", "ERROR", "User accounts linked to missing/mismatched customer records", user_bad)
    ids = Counter((u.domain, u.customer_id or u.bank_customer_id) for u in users if u.customer_id or u.bank_customer_id)
    check("U02", "ERROR", "Two user accounts for the same customer", [("users", str(k), f"{n} accounts") for k, n in ids.items() if n > 1])

    # ------------------------------------------------------------------ DOCUMENTS
    chunk_count = Counter(c.document_id for c in chunks)
    doc_ids = {x.id for x in docs}
    check("D01", "ERROR", "Document chunk_count does not match the real number of chunk rows",
          [("documents", x.filename, f"stored {x.chunk_count}, actual {chunk_count.get(x.id, 0)}") for x in docs if x.chunk_count != chunk_count.get(x.id, 0)])
    check("D02", "ERROR", "Chunks that belong to no document", [("document_chunks", c.id, f"document {c.document_id}") for c in chunks if c.document_id not in doc_ids])
    check("D03", "ERROR", "Document marked Indexed/Chunked but has no chunks",
          [("documents", x.filename, x.status) for x in docs if x.status in ("Indexed", "Chunked") and not chunk_count.get(x.id)])
    check("D04", "WARN", "Failed documents", [("documents", x.filename, x.detail) for x in docs if x.status == "Failed"])
    check("D05", "WARN", "Same filename registered more than once in the same domain",
          [("documents", f"{k[0]}:{k[1]}", f"{n} copies") for k, n in Counter((x.domain, x.filename) for x in docs).items() if n > 1])
    allowed = {"insurance": {"Health", "Motor", "Life", "General"}, "banking": {"Accounts", "Payments", "Cards", "Loans", "Disputes"}}
    check("D06", "WARN", "Document category is not one the admin upload page offers (banking index script uses 'Banking')",
          [("documents", x.filename, f"{x.domain}/{x.policy_type}") for x in docs if x.policy_type not in allowed.get(x.domain, set())])
    doc_types = {x.policy_type for x in docs if x.domain == "insurance" and chunk_count.get(x.id)}
    check("D07", "WARN", "Insurance policy types that exist in the data but have NO policy document (coverage/penalty/claim questions get no clause)",
          [("policies", t, f"{n} policies, no document") for t, n in Counter(p.policy_type for p in policies).items() if t not in doc_types])

    # Vector store vs database
    vec_rows = []
    try:
        from app.rag import vectorstore
        expected = sum(x.chunk_count for x in docs if x.status == "Indexed")
        if not vectorstore.available():
            vec_rows.append(("chromadb", "-", "chromadb / sentence-transformers not installed"))
        elif not Path(settings.chroma_dir).exists():
            vec_rows.append(("chromadb", settings.chroma_dir, f"folder missing, but database says {expected} chunks are Indexed"))
        else:
            actual = vectorstore._col().count()
            if actual != expected:
                vec_rows.append(("chromadb", settings.chroma_dir, f"database says {expected} indexed chunks, ChromaDB holds {actual}"))
    except Exception as exc:  # never let this stop the report
        vec_rows.append(("chromadb", "-", f"could not inspect: {exc}"))
    check("D08", "ERROR", "ChromaDB does not hold the chunks the database says are indexed (assistant falls back to keyword search)", vec_rows)

    # ------------------------------------------------------------------ QUERY LOGS
    check("Q01", "ERROR", "Query log belongs to a missing user, or customer/domain differs from that user",
          [("query_logs", l.id, f"user {l.user_id}") for l in logs
           if l.user_id is not None and (l.user_id not in user_by_id
                                         or (l.customer_id or None) != (user_by_id[l.user_id].customer_id or user_by_id[l.user_id].bank_customer_id)
                                         or l.domain != (user_by_id[l.user_id].domain or "insurance"))])
    check("Q02", "WARN", "Query logs not tied to any user (demo seed data; inflates admin analytics, incl. fake 'gemini' counts)",
          [("query_logs", "count", f"{sum(1 for l in logs if l.user_id is None)} of {len(logs)} logs")] if any(l.user_id is None for l in logs) else [])

    log_by_id = {l.id: l for l in logs}
    check("F01", "ERROR", "A rating points to a missing answer, or was given by a user who did not receive that answer",
          [("response_feedback", r.id, f"query {r.query_id}, user {r.user_id}") for r in ratings
           if r.query_id not in log_by_id or log_by_id[r.query_id].user_id != r.user_id])

    # ------------------------------------------------------------------ WHAT THE ASSISTANT WILL DO WITH THIS DATA
    accts_of = defaultdict(list)
    for a in accounts:
        accts_of[a.customer_id].append(a)
    check("A01", "WARN", "Banking customers with several accounts: 'what is my balance' is answered from ONE account only, but the dashboard shows the total",
          [("bank_customers", cid, f"{len(v)} accounts, total balance {sum(a.balance for a in v):,.2f}") for cid, v in accts_of.items() if len(v) > 1])
    check("A02", "INFO", "Banking customers with no account (balance questions cannot be answered)",
          [("bank_customers", c.customer_id, c.full_name) for c in bcustomers if c.customer_id not in accts_of])
    check("A03", "INFO", "Banking customers with no cards / no loans (card or loan questions find nothing)",
          [("bank_customers", c.customer_id, f"cards {cards_of[c.customer_id]}, loans {loans_of[c.customer_id]}") for c in bcustomers
           if not cards_of[c.customer_id] or not loans_of[c.customer_id]][:50])
    late_fee_cust = Counter(p.customer_id for p in payments if (p.late_fee or 0) > 0)
    check("A04", "INFO", "Insurance customers with no payment carrying a late fee ('why was I charged extra?' finds no record)",
          [("customers", c.customer_id, c.full_name) for c in customers if c.customer_id not in late_fee_cust][:50])
    check("A05", "INFO", "Insurance customers with several late-fee payments (assistant explains only the latest one)",
          [("customers", cid, f"{n} payments with late fees") for cid, n in late_fee_cust.items() if n > 1])
    check("A06", "INFO", "Status vocabulary in the data (the screens only know some of these)", [
        ("claims", "claim_status", dict(Counter(c.claim_status for c in claims))),
        ("renewals", "renewal_status", dict(Counter(r.renewal_status for r in renewals))),
        ("payments", "payment_status", dict(Counter(p.payment_status for p in payments))),
        ("policies", "policy_type", dict(Counter(p.policy_type for p in policies)))])

    return counts


def report(counts, write_csv=True, only_problems=False):
    print(f"\nDatabase: {engine.url.render_as_string(hide_password=True)}")
    print("Rows: " + ", ".join(f"{n} {len(v)}" for n, v in counts))
    print("=" * 100)
    totals = Counter()
    writer = None
    handle = REPORT.open("w", newline="", encoding="utf-8-sig") if write_csv else None
    if handle:
        writer = csv.writer(handle)
        writer.writerow(["rule", "severity", "description", "table", "record", "detail"])
    for rule, sev, desc, rows in results:
        status = "PASS" if not rows else sev
        totals[status] += 1
        if not (only_problems and status in ("PASS", "INFO")):
            print(f"[{status:5}] {rule}  {len(rows):>5}  {desc}")
            for table, rid, detail in rows[:2]:
                print(f"            e.g. {table}: {rid} -> {detail}")
        if writer:
            for table, rid, detail in rows:
                writer.writerow([rule, sev, desc, table, rid, detail])
    if handle:
        handle.close()
    print("=" * 100)
    print("Rules: " + ", ".join(f"{k} {v}" for k, v in sorted(totals.items())))
    if write_csv:
        print(f"Full list of every offending record: {REPORT.resolve()}")
    return totals


def main():
    with SessionLocal() as db:
        counts = collect(db)
    report(counts)


if __name__ == "__main__":
    main()
