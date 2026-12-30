r"""PolicySense AI - rebuild the synthetic data so every table agrees with every other table.

Run from the backend folder (dry run first - nothing is saved):
    .\.venv312\Scripts\python.exe rebuild_synthetic_data.py
Then, after taking a backup, save it for real:
    .\.venv312\Scripts\python.exe rebuild_synthetic_data.py --apply

What it replaces:   policies, payments, claims, renewals,
                    bank_accounts, bank_transactions, bank_cards, bank_loans, bank_complaints
What it keeps:      customers, bank_customers, users (logins), documents, chunks, query_logs
What it adjusts:    customer_since of a few generated customers whose join date was before age 18

The hand-made demo story (Rahul CUST1001, CUST1002-1006, BANK1001-1003) is re-created with the
same ids, policy numbers and accounts, with dates moved to today so nothing looks stale.
Late fees follow the policy documents: Health 6.2 (Rs 500 for 1-15 days, Rs 1,000 for 16-30 days)
and Motor 5.1 (Rs 300 up to 15 days).

Backup first (PostgreSQL), for example:
    pg_dump -U postgres -h localhost policysense > policysense_backup.sql
"""
import argparse
import random
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, func, select

import check_data_consistency as checker
from app import models as m
from app.db import SessionLocal, engine

TODAY = date.today()
NOW = datetime.now().replace(microsecond=0)
DEMO_CUSTOMERS = {"CUST1001", "CUST1002", "CUST1003", "CUST1004", "CUST1005", "CUST1006"}
DEMO_BANK_CUSTOMERS = {"BANK1001", "BANK1002", "BANK1003"}


# ----------------------------------------------------------------------------- helpers
def late_fee(policy_type, days_late):
    """Late fee defined by the policy documents. Types without a document never carry a fee."""
    if days_late <= 0:
        return 0.0
    if policy_type == "Health":      # Health_Secure_Plus_Terms.txt, Section 6.2
        return 500.0 if days_late <= 15 else 1000.0 if days_late <= 30 else 0.0
    if policy_type == "Motor":       # Motor_Shield_Terms.txt, Section 5.1
        return 300.0 if days_late <= 15 else 0.0
    return 0.0


def day(offset, base=None):
    return (base or TODAY) + timedelta(days=offset)


def rand_date(rnd, lo, hi):
    return lo + timedelta(days=rnd.randint(0, max(0, (hi - lo).days)))


class Ids:
    """Sequential ids such as SYN-TXN0000001."""
    def __init__(self, prefix, width):
        self.prefix, self.width, self.n = prefix, width, 0

    def next(self):
        self.n += 1
        return f"{self.prefix}{self.n:0{self.width}d}"


# ----------------------------------------------------------------------------- insurance
def add_policy(db, cid, number, ptype, name, issue, premium, cover):
    due = issue + timedelta(days=365)
    expiry = due - timedelta(days=1)
    p = m.Policy(customer_id=cid, policy_number=number, policy_type=ptype, policy_name=name, issue_date=issue,
                 expiry_date=expiry, renewal_due_date=due, premium_amount=premium, coverage_amount=cover,
                 policy_status="Active" if expiry >= TODAY else "Expired")
    db.add(p)
    db.flush()
    return p


HEALTH_REJECTIONS = [
    "The procedure is classified as cosmetic surgery, which is excluded under Section 8.1.",
    "Dental treatment that was not caused by an accident is excluded under Section 8.1.",
    "The condition falls within the waiting period in Section 4.3 (12 months for specified illnesses, 24 months for pre-existing conditions).",
    "Claim documents were not submitted within 15 days of discharge, as required by Section 9.1.",
    "Emergency hospitalisation was not intimated within 48 hours of admission, as required by Section 9.1.",
]
MOTOR_REJECTIONS = [
    "The incident was not intimated within 24 hours, as required by Section 6.1.",
    "The driver did not hold a valid driving licence at the time of the incident (Section 6.1).",
    "The vehicle was being used outside the permitted purpose (Section 6.1).",
    "No FIR was filed for a theft / third-party injury claim, as required by Section 6.1.",
]


def demo_insurance(db):
    """Rahul's story (CUST1001) and five smaller demo customers, dated relative to today."""
    soon = day(12)
    health = add_policy(db, "CUST1001", "POL10245", "Health", "Health Secure Plus", date(2026, 7, 2), 12500, 500000)
    motor = add_policy(db, "CUST1001", "POL20871", "Motor", "Motor Shield Comprehensive", soon - timedelta(days=365), 8200, 650000)
    life = add_policy(db, "CUST1001", "POL30412", "Life", "Term Life Assure", date(2026, 3, 15), 18400, 5000000)

    def pay(policy, due, paid, amount, fee, status, mode, tid):
        db.add(m.Payment(customer_id="CUST1001", policy_id=policy.policy_id, due_date=due, payment_date=paid, amount_paid=amount,
                         late_fee=fee, payment_status=status, payment_mode=mode, transaction_id=tid))
    pay(health, date(2026, 7, 2), date(2026, 7, 5), 12500, 500, "Paid", "UPI", "TXN1001")             # 3 days late -> Rs 500 (Section 6.2)
    pay(life, date(2026, 3, 15), date(2026, 3, 14), 18400, 0, "Paid", "Net Banking", "TXN1002")
    pay(motor, soon - timedelta(days=365), soon - timedelta(days=366), 8200, 0, "Paid", "Card", "TXN1003")
    pay(motor, soon, None, 0, 0, "Pending", None, "TXN1004")

    def claim(cid, policy, cdate, amount, status, reason=None, settlement=None):
        db.add(m.Claim(claim_id=cid, customer_id="CUST1001", policy_id=policy.policy_id, claim_date=cdate, claim_amount=amount,
                       claim_status=status, rejection_reason=reason, settlement_amount=settlement))
    claim("CLM7001", health, date(2026, 8, 12), 85000, "Approved", settlement=78000)
    claim("CLM7002", motor, day(-20), 42000, "Pending")
    claim("CLM7003", health, date(2026, 9, 2), 60000, "Rejected",
          reason="The procedure is classified as cosmetic surgery, which is excluded under Section 8.1.")

    def ren(policy, due, status, reminder, renewed=None):
        db.add(m.Renewal(customer_id="CUST1001", policy_id=policy.policy_id, renewal_due_date=due, renewal_status=status,
                         reminder_sent=reminder, renewal_date=renewed))
    ren(health, date(2026, 7, 2), "Renewed", True, date(2026, 7, 5))
    ren(health, date(2027, 7, 2), "Upcoming", False)
    ren(motor, soon, "Pending", True)
    ren(life, date(2027, 3, 15), "Upcoming", False)

    others = [("CUST1002", "Health", 9800, 12, "Pending"), ("CUST1003", "Motor", 7600, 40, "Upcoming"),
              ("CUST1004", "Life", 21000, 90, "Upcoming"), ("CUST1005", "Health", 14200, 5, "Pending"),
              ("CUST1006", "Motor", 6400, 200, "Upcoming")]
    names = {"Health": "Health Secure Plus", "Motor": "Motor Shield Comprehensive", "Life": "Term Life Assure"}
    for i, (cid, ptype, prem, days, rstat) in enumerate(others):
        due = day(days)
        pol = add_policy(db, cid, f"POL4{i}{100 + i}", ptype, names[ptype], due - timedelta(days=365), prem, prem * 40)
        db.add(m.Payment(customer_id=cid, policy_id=pol.policy_id, due_date=pol.issue_date, payment_date=pol.issue_date,
                         amount_paid=prem, late_fee=0, payment_status="Paid", payment_mode="UPI", transaction_id=f"TXN{2000 + i}"))
        db.add(m.Renewal(customer_id=cid, policy_id=pol.policy_id, renewal_due_date=due, renewal_status=rstat, reminder_sent=rstat == "Pending"))
        if i % 2 == 0:
            amount = prem * 5
            status = ["Approved", "Pending", "Rejected"][i // 2 % 3]
            reason = (HEALTH_REJECTIONS if ptype == "Health" else MOTOR_REJECTIONS)[0] if status == "Rejected" else None
            db.add(m.Claim(claim_id=f"CLM80{i}", customer_id=cid, policy_id=pol.policy_id, claim_date=day(-30), claim_amount=amount,
                           claim_status=status, rejection_reason=reason,
                           settlement_amount=round(amount * 0.8, 2) if status == "Approved" else None))


def generated_insurance(db, rnd, customers):
    pol_ids, pay_ids, clm_ids = Ids("SYN-P", 6), Ids("SYN-TXN", 7), Ids("SYN-CL", 6)
    modes = ["UPI", "Card", "Net Banking", "Auto Debit"]
    for c in customers:
        since = c.customer_since
        types = [rnd.choice(["Health", "Motor"])] if rnd.random() < 0.55 else ["Health", "Motor"]
        for ptype in types:
            expired = rnd.random() < 0.15
            lo_e, hi_e = max(since, day(-900)), day(-366)
            if expired and lo_e <= hi_e:
                issue = rand_date(rnd, lo_e, hi_e)
            else:
                expired = False
                issue = rand_date(rnd, max(since, day(-364)), TODAY)
            if ptype == "Health":
                premium, cover = rnd.randrange(6000, 25001, 100), rnd.randrange(300000, 1000001, 50000)
            else:
                premium, cover = rnd.randrange(4000, 15001, 100), rnd.randrange(250000, 1200001, 50000)
            name = "Health Secure Plus" if ptype == "Health" else "Motor Shield Comprehensive"
            pol = add_policy(db, c.customer_id, pol_ids.next(), ptype, name, issue, premium, cover)

            # Premium for this term: paid on time, or late within the 30-day grace period.
            r = rnd.random()
            if ptype == "Health":
                delay = -rnd.randint(0, 3) if r < 0.70 else rnd.randint(1, 15) if r < 0.90 else rnd.randint(16, 30)
            else:
                delay = -rnd.randint(0, 3) if r < 0.80 else rnd.randint(1, 15)
            paid = min(max(issue + timedelta(days=delay), since), TODAY)
            days_late = (paid - issue).days
            db.add(m.Payment(customer_id=c.customer_id, policy_id=pol.policy_id, due_date=issue, payment_date=paid,
                             amount_paid=premium, late_fee=late_fee(ptype, days_late), payment_status="Paid",
                             payment_mode=rnd.choice(modes), transaction_id=pay_ids.next()))
            if rnd.random() < 0.55:   # this term is itself a renewal of an earlier one
                db.add(m.Renewal(customer_id=c.customer_id, policy_id=pol.policy_id, renewal_due_date=issue,
                                 renewal_status="Renewed", reminder_sent=True, renewal_date=paid))

            # The next renewal.
            due = pol.renewal_due_date
            if expired:
                db.add(m.Renewal(customer_id=c.customer_id, policy_id=pol.policy_id, renewal_due_date=due,
                                 renewal_status="Overdue", reminder_sent=True))
                db.add(m.Payment(customer_id=c.customer_id, policy_id=pol.policy_id, due_date=due, payment_date=None,
                                 amount_paid=0, late_fee=0, payment_status="Overdue", payment_mode=None, transaction_id=pay_ids.next()))
            else:
                soon = (due - TODAY).days <= 30
                db.add(m.Renewal(customer_id=c.customer_id, policy_id=pol.policy_id, renewal_due_date=due,
                                 renewal_status="Pending" if soon else "Upcoming", reminder_sent=soon))
                if soon:
                    db.add(m.Payment(customer_id=c.customer_id, policy_id=pol.policy_id, due_date=due, payment_date=None,
                                     amount_paid=0, late_fee=0, payment_status="Pending", payment_mode=None, transaction_id=pay_ids.next()))

            # Claims inside the policy period, after the premium was paid.
            for _ in range(2 if rnd.random() < 0.08 else 1):
                if rnd.random() > (0.40 if ptype == "Health" else 0.30):
                    continue
                lo, hi = max(issue, paid) + timedelta(days=1), min(pol.expiry_date, TODAY)
                if lo > hi:
                    continue
                cdate = rand_date(rnd, lo, hi)
                top = min(300000, cover * 0.5) if ptype == "Health" else min(250000, cover * 0.4)
                amount = float(rnd.randrange(15000 if ptype == "Health" else 8000, int(top), 500))
                age = (TODAY - cdate).days
                if age <= 14:
                    status = rnd.choices(["Pending", "Under Review"], [60, 40])[0]
                elif age <= 60:
                    status = rnd.choices(["Under Review", "Approved", "Settled", "Rejected"], [30, 25, 20, 25])[0]
                else:
                    status = rnd.choices(["Settled", "Approved", "Rejected", "Under Review"], [50, 10, 35, 5])[0]
                reason = rnd.choice(HEALTH_REJECTIONS if ptype == "Health" else MOTOR_REJECTIONS) if status == "Rejected" else None
                settlement = round(amount * rnd.uniform(0.70, 0.95), 2) if status in ("Approved", "Settled") else None
                db.add(m.Claim(claim_id=clm_ids.next(), customer_id=c.customer_id, policy_id=pol.policy_id, claim_date=cdate,
                               claim_amount=amount, claim_status=status, rejection_reason=reason, settlement_amount=settlement))
    return pol_ids.n, pay_ids.n, clm_ids.n


# ----------------------------------------------------------------------------- banking
MERCHANTS = ["Amazon", "Flipkart", "Swiggy", "Zomato", "BigBasket", "Reliance Fresh", "Apollo Pharmacy", "IRCTC", "Uber", "Myntra", "Airtel", "BookMyShow"]
PEOPLE = ["Ramesh Kumar", "Sunita Verma", "Imran Khan", "Lakshmi Iyer", "Rohit Gupta", "Meera Pillai", "Suresh Reddy", "Anita Desai"]
UTILITIES = ["Electricity bill payment", "Mobile recharge", "Broadband bill payment", "Water bill payment", "DTH recharge"]


def make_transaction(rnd, tid, account, when, atm_fee_ok=True):
    r = rnd.random()
    fee = 0.0
    if r < 0.10:
        kind, desc, amt = "Credit", "Salary credit", rnd.randrange(15000, 90001, 500)
    elif r < 0.22:
        kind, desc, amt = "Credit", f"UPI credit from {rnd.choice(PEOPLE)}", rnd.randrange(200, 15001, 50)
    elif r < 0.26:
        kind, desc, amt = "Credit", "Interest credited", rnd.randrange(50, 1500, 10)
    elif r < 0.38:
        kind, desc, amt = "Debit", "ATM cash withdrawal", rnd.randrange(500, 20001, 500)
        if atm_fee_ok and rnd.random() < 0.12:
            fee = 21.0                      # charged only beyond the free ATM limit
    elif r < 0.62:
        kind, desc, amt = "Payment", f"UPI payment to {rnd.choice(MERCHANTS)}", rnd.randrange(50, 8001, 10)
    elif r < 0.72:
        kind, desc, amt = "Payment", rnd.choice(UTILITIES), rnd.randrange(150, 4001, 10)
    elif r < 0.82:
        kind, desc, amt = "Transfer", f"NEFT transfer to {rnd.choice(PEOPLE)}", rnd.randrange(1000, 60001, 500)
    elif r < 0.94:
        kind, desc, amt = "Debit", f"POS purchase at {rnd.choice(MERCHANTS)}", rnd.randrange(100, 12001, 10)
    else:
        kind, desc, amt = "Debit", "Account service charge", rnd.choice([17.70, 35.40, 59.00])
    status = "Successful"
    if kind in ("Debit", "Payment", "Transfer") and desc != "Account service charge":
        roll = rnd.random()
        if roll < 0.05:
            status, fee = "Failed", 0.0     # nothing is charged on a failed transaction
        elif roll < 0.09 and when >= NOW - timedelta(days=3):
            status = "Pending"
    return m.BankTransaction(transaction_id=tid, account_id=account.account_id, transaction_date=when, amount=float(amt),
                             transaction_type=kind, transaction_status=status, description=desc, fee=fee)


def history(rnd, ids, account, since_date, newest_days_ago, count):
    """Transactions that all fall between the account's opening date and `newest_days_ago` days before now."""
    out = []
    opening = min(datetime.combine(account.opened_date, time(9, 30)), NOW - timedelta(minutes=1))
    if opening.date() < account.opened_date:
        opening = NOW
    out.append(m.BankTransaction(transaction_id=ids.next(), account_id=account.account_id, transaction_date=opening,
                                 amount=float(rnd.randrange(1000, 25001, 500)), transaction_type="Credit",
                                 transaction_status="Successful", description="Account opening deposit", fee=0.0))
    start = max(datetime.combine(account.opened_date, time(10, 0)), NOW - timedelta(days=365))
    end = NOW - timedelta(days=newest_days_ago)
    if start < end:
        for _ in range(count):
            when = start + timedelta(seconds=rnd.randint(0, int((end - start).total_seconds())))
            out.append(make_transaction(rnd, ids.next(), account, when))
    return out


def demo_banking(db, rnd, tx_ids):
    def acct(cid, number, atype, balance, opened):
        a = m.BankAccount(customer_id=cid, account_number=number, account_type=atype, balance=balance, account_status="Active", opened_date=opened)
        db.add(a)
        db.flush()
        return a
    a1 = acct("BANK1001", "900100000001", "Savings", 42500.00, date(2023, 4, 12))
    a2 = acct("BANK1001", "900100000002", "Current", 120000.00, date(2024, 2, 10))
    a3 = acct("BANK1002", "900100000003", "Savings", 18750.50, date(2024, 1, 20))
    a4 = acct("BANK1003", "900100000004", "Savings", 9800.00, date(2025, 6, 15))
    tx = lambda tid, a, days, amt, kind, status, desc: db.add(m.BankTransaction(
        transaction_id=tid, account_id=a.account_id, transaction_date=NOW - timedelta(days=days), amount=amt,
        transaction_type=kind, transaction_status=status, description=desc, fee=0.0))
    tx("BTX1001", a1, 1, 2500.00, "Debit", "Successful", "UPI payment to demo merchant")
    tx("BTX1002", a1, 3, 7500.00, "Credit", "Successful", "Demo salary credit")
    tx("BTX1003", a3, 2, 1200.00, "Debit", "Pending", "Demo online purchase")
    tx("BTX1004", a4, 5, 850.00, "Debit", "Failed", "Demo bill payment")
    for a, n in ((a1, 14), (a2, 10), (a3, 10), (a4, 6)):      # older history, so the demo items above stay the newest
        db.add_all(history(rnd, tx_ids, a, a.opened_date, 8, n))
    db.add(m.BankCard(card_id="BCARD1001", account_id=a1.account_id, card_type="Debit", last_four_digits="1234", card_status="Active", expiry_date=date(2029, 12, 31)))
    db.add(m.BankCard(card_id="BCARD1002", account_id=a3.account_id, card_type="Debit", last_four_digits="5678", card_status="Blocked", expiry_date=date(2028, 10, 31)))
    db.add(m.BankLoan(loan_id="BLOAN1001", customer_id="BANK1001", loan_type="Personal", principal_amount=200000.0, outstanding_amount=145000.0,
                      interest_rate=11.5, loan_status="Active", next_due_date=day(10)))
    db.add(m.BankLoan(loan_id="BLOAN1002", customer_id="BANK1002", loan_type="Personal", principal_amount=100000.0, outstanding_amount=0.0,
                      interest_rate=10.5, loan_status="Closed", next_due_date=None))
    db.add(m.BankComplaint(complaint_id="BCOMP1001", customer_id="BANK1002", transaction_id="BTX1003", complaint_date=day(-1),
                           category="Transaction Dispute", description="Demo complaint about a pending transaction.",
                           complaint_status="Open", resolution=None))
    db.add(m.BankComplaint(complaint_id="BCOMP1002", customer_id="BANK1003", transaction_id="BTX1004", complaint_date=day(-3),
                           category="Failed Payment", description="Demo complaint about a failed bill payment.",
                           complaint_status="Resolved", resolution="Demo resolution recorded for testing."))


def generated_banking(db, rnd, bcustomers, tx_ids):
    acct_n = 0
    card_ids, loan_ids = Ids("SYN-BC", 6), Ids("SYN-BL", 6)
    owner_accounts, all_accounts = {}, []
    for c in bcustomers:
        owner_accounts[c.customer_id] = []
        for k in range(rnd.choices([1, 2, 3], [60, 30, 10])[0]):
            acct_n += 1
            opened = rand_date(rnd, c.customer_since, min(TODAY, c.customer_since + timedelta(days=30))) if k == 0 else rand_date(rnd, c.customer_since, TODAY)
            dormant = (TODAY - opened).days > 220 and rnd.random() < 0.07
            atype = "Savings" if k == 0 else rnd.choice(["Savings", "Current", "Salary"])
            balance = round(10 ** rnd.uniform(3.3, 5.4) * (2 if atype == "Current" else 1), 2) if not dormant else round(rnd.uniform(100, 5000), 2)
            a = m.BankAccount(customer_id=c.customer_id, account_number=f"9{acct_n:011d}", account_type=atype, balance=balance,
                              account_status="Dormant" if dormant else "Active", opened_date=opened)
            db.add(a)
            db.flush()
            owner_accounts[c.customer_id].append(a)
            all_accounts.append(a)
            db.add_all(history(rnd, tx_ids, a, opened, 200 if dormant else 0, 0 if dormant else rnd.randint(4, 14)))
    db.flush()

    # Cards: only on accounts that are Active, or Blocked on dormant ones.
    for a in all_accounts:
        if a.account_status == "Dormant":
            if rnd.random() < 0.5:
                db.add(m.BankCard(card_id=card_ids.next(), account_id=a.account_id, card_type="Debit", last_four_digits=f"{rnd.randint(0, 9999):04d}",
                                  card_status="Blocked", expiry_date=day(rnd.randint(200, 1500))))
            continue
        used = set()
        for _ in range(2 if rnd.random() < 0.08 else 1 if rnd.random() < 0.55 else 0):
            last4 = f"{rnd.randint(0, 9999):04d}"
            if last4 in used:
                continue
            used.add(last4)
            if rnd.random() < 0.20:
                status, expiry = "Expired", day(-rnd.randint(30, 700))
            else:
                status, expiry = rnd.choices(["Active", "Blocked"], [90, 10])[0], day(rnd.randint(200, 1800))
            db.add(m.BankCard(card_id=card_ids.next(), account_id=a.account_id, card_type="Credit" if rnd.random() < 0.15 else "Debit",
                              last_four_digits=last4, card_status=status, expiry_date=expiry))

    # Loans.
    specs = {"Personal": (50000, 800000, 10, 16), "Home": (1000000, 8000000, 8, 10),
             "Vehicle": (300000, 1500000, 9, 12), "Education": (200000, 2000000, 9, 12)}
    for c in bcustomers:
        for _ in range(2 if rnd.random() < 0.05 else 1 if rnd.random() < 0.52 else 0):
            ltype = rnd.choice(list(specs))
            lo, hi, rlo, rhi = specs[ltype]
            principal = float(rnd.randrange(lo, hi + 1, 10000))
            status = rnd.choices(["Active", "Overdue", "Closed"], [70, 15, 15])[0]
            outstanding = 0.0 if status == "Closed" else round(principal * rnd.uniform(0.2, 0.95), 2)
            due = None if status == "Closed" else (day(rnd.randint(1, 30)) if status == "Active" else day(-rnd.randint(1, 45)))
            db.add(m.BankLoan(loan_id=loan_ids.next(), customer_id=c.customer_id, loan_type=ltype, principal_amount=principal,
                              outstanding_amount=outstanding, interest_rate=round(rnd.uniform(rlo, rhi), 1), loan_status=status, next_due_date=due))
    db.flush()


COMPLAINTS = {
    "Failed Transaction": ("My payment of Rs {amount:,.0f} failed. Please confirm that the amount has not been debited.",
                           ["The amount was reversed to the account within the standard reversal timeline."]),
    "Unauthorized Transaction": ("I do not recognise the debit of Rs {amount:,.0f} on my account. Please investigate.",
                                 ["The card and UPI access were blocked and a dispute was raised. The outcome was shared with the customer.",
                                  "The transaction was verified as made by the customer's own device and the dispute was closed."]),
    "Account Charges": ("A service charge of Rs {amount:,.2f} was deducted from my account and I would like to know the reason.",
                        ["The charge was reviewed and explained to the customer.", "The charge was reversed as a one-time goodwill gesture."]),
    "Card Issue": ("My card is not working at merchants. Please check its status.",
                   ["The card was re-activated and the customer was informed.", "A replacement card was issued."]),
    "Loan Query": ("I would like to confirm the outstanding amount and the next due date on my loan.",
                   ["The outstanding amount and due date were shared with the customer."]),
}


def generated_complaints(db, rnd, bcustomers):
    since = {c.customer_id: c.customer_since for c in bcustomers}
    accounts = db.scalars(select(m.BankAccount)).all()
    owner = {a.account_id: a.customer_id for a in accounts}
    txns = db.scalars(select(m.BankTransaction)).all()
    cards = db.scalars(select(m.BankCard)).all()
    loans = db.scalars(select(m.BankLoan)).all()
    options = []
    for t in txns:
        cid = owner[t.account_id]
        if cid not in since or t.transaction_id.startswith("BTX"):
            continue
        age = (NOW - t.transaction_date).days
        if t.transaction_status == "Failed":
            options.append(("Failed Transaction", cid, t))
        elif t.transaction_status == "Successful" and t.transaction_type in ("Debit", "Payment") and age <= 60 and t.description != "Account service charge":
            options.append(("Unauthorized Transaction", cid, t))
        if t.description == "Account service charge" or t.fee > 0:
            options.append(("Account Charges", cid, t))
    options += [("Card Issue", owner[c.account_id], None) for c in cards if owner[c.account_id] in since and c.card_id.startswith("SYN")]
    options += [("Loan Query", l.customer_id, None) for l in loans if l.customer_id in since and l.loan_id.startswith("SYN")]
    rnd.shuffle(options)
    ids, per_customer, made = Ids("SYN-BCC", 6), {}, 0
    for category, cid, t in options:
        if made >= 200:
            break
        if per_customer.get(cid, 0) >= 2:
            continue
        per_customer[cid] = per_customer.get(cid, 0) + 1
        if t is not None:
            lo = max(t.transaction_date.date(), since[cid])
            amount = t.fee if (category == "Account Charges" and t.fee > 0) else t.amount
        else:
            lo, amount = max(since[cid], day(-120)), 0
        cdate = rand_date(rnd, lo, TODAY)
        status = rnd.choices(["Open", "In Progress", "Resolved"], [35, 25, 40])[0]
        text, resolutions = COMPLAINTS[category]
        db.add(m.BankComplaint(complaint_id=ids.next(), customer_id=cid, transaction_id=t.transaction_id if t else None,
                               complaint_date=cdate, category=category, description=text.format(amount=amount),
                               complaint_status=status, resolution=rnd.choice(resolutions) if status == "Resolved" else None))
        made += 1
    return made


# ----------------------------------------------------------------------------- main
def rebuild(db, seed):
    rnd = random.Random(seed)
    before = {model.__tablename__: db.scalar(select(func.count()).select_from(model)) for model in (
        m.Policy, m.Payment, m.Claim, m.Renewal, m.BankAccount, m.BankTransaction, m.BankCard, m.BankLoan, m.BankComplaint)}
    for model in (m.BankAlertReview, m.BankComplaint, m.BankCard, m.BankTransaction, m.BankLoan, m.BankAccount, m.Claim, m.Renewal, m.Payment, m.PolicyPaymentPlan, m.Policy):
        db.execute(delete(model))

    customers = db.scalars(select(m.Customer).order_by(m.Customer.customer_id)).all()
    bcustomers = db.scalars(select(m.BankCustomer).order_by(m.BankCustomer.customer_id)).all()
    fixed = 0
    for c in customers:   # a customer cannot have joined before turning 18, or in the future
        floor = c.date_of_birth + timedelta(days=int(18 * 365.25) + 30)
        if c.customer_id not in DEMO_CUSTOMERS and (c.customer_since < floor or c.customer_since > TODAY):
            c.customer_since = min(TODAY, floor + timedelta(days=rnd.randint(0, 800)))
            fixed += 1
    db.flush()

    demo_insurance(db)
    generated_insurance(db, rnd, [c for c in customers if c.customer_id not in DEMO_CUSTOMERS])
    tx_ids = Ids("SYN-BTX", 7)
    demo_banking(db, rnd, tx_ids)
    generated_banking(db, rnd, [c for c in bcustomers if c.customer_id not in DEMO_BANK_CUSTOMERS], tx_ids)
    db.flush()
    complaints = generated_complaints(db, rnd, bcustomers)
    db.flush()
    return before, fixed, complaints


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="save the rebuilt data (default is a dry run that saves nothing)")
    ap.add_argument("--yes", action="store_true", help="skip the confirmation question")
    ap.add_argument("--seed", type=int, default=2026, help="random seed (same seed = same data)")
    args = ap.parse_args()

    print(f"Database: {engine.url.render_as_string(hide_password=True)}")
    print("MODE: " + ("APPLY (changes will be saved)" if args.apply else "DRY RUN (nothing will be saved)"))
    if args.apply and not args.yes:
        print("\nBack up the database first, for example:  pg_dump -U postgres -h localhost policysense > policysense_backup.sql")
        if input("Type REBUILD to continue: ").strip() != "REBUILD":
            print("Cancelled.")
            return

    with SessionLocal() as db:
        try:
            before, fixed, complaints = rebuild(db, args.seed)
            counts = checker.collect(db)
            print("\nRows replaced (before -> after):")
            after = dict(counts)
            names = {"policies": "policies", "payments": "payments", "claims": "claims", "renewals": "renewals",
                     "bank_accounts": "accounts", "bank_transactions": "transactions", "bank_cards": "cards",
                     "bank_loans": "loans", "bank_complaints": "complaints"}
            for table, label in names.items():
                print(f"  {table:<18} {before[table]:>6} -> {len(after[label]):>6}")
            print(f"  customers whose join date was fixed: {fixed}")
            print("\nConsistency check on the rebuilt data (problems only):")
            totals = checker.report(counts, write_csv=False, only_problems=True)
            if args.apply:
                db.commit()
                print("\nSaved. Run check_data_consistency.py once more to write the full report.")
            else:
                db.rollback()
                print("\nDry run finished - nothing was saved. Run again with --apply to save.")
        except Exception:
            db.rollback()
            print("\nSomething went wrong - the database was NOT changed.")
            raise


if __name__ == "__main__":
    main()
