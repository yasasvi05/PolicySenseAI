"""'What if' simulator: what happens if a premium is paid late, missed, or the payment plan is changed.

The rules come straight from the policy documents (Health Secure Plus 6.2 and 7.1, Motor Shield 5.1 and 5.2),
and the numbers come from the customer's own policy. The language model never calculates anything: it is
only given the finished result and asked to explain it. Where a document says nothing, the result says so
instead of guessing.
"""
import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models, payment_plans

HEALTH = "Health"
MOTOR = "Motor"
DEFINED_TYPES = (HEALTH, MOTOR)

SRC = {
    "H61": {"section": "6.1", "title": "Premium Payment", "document": "Health Secure Plus"},
    "H62": {"section": "6.2", "title": "Late Payment Clause", "document": "Health Secure Plus"},
    "H71": {"section": "7.1", "title": "Renewal and Grace Period", "document": "Health Secure Plus"},
    "M51": {"section": "5.1", "title": "Premium and Late Payment", "document": "Motor Shield Comprehensive"},
    "M52": {"section": "5.2", "title": "Renewal and No-Claim Bonus", "document": "Motor Shield Comprehensive"},
}


def money(value: float) -> str:
    return f"₹{value:,.2f}"


def next_due(db: Session, policy: models.Policy, today: date | None = None) -> tuple[date, float]:
    """The next premium date and amount (the next instalment if the customer pays in instalments)."""
    summary = payment_plans.plan_summary(db, policy, today)
    if summary["upcoming_dues"]:
        first = summary["upcoming_dues"][0]
        return date.fromisoformat(first["due_date"]), first["amount"]
    return policy.renewal_due_date, policy.premium_amount


def _timeline(policy_type: str, due: date) -> list[dict]:
    if policy_type == HEALTH:
        return [
            {"label": "Premium due", "date": due.isoformat(), "note": "Pay on or before this date to avoid a fee."},
            {"label": "Rs 500 fee band ends", "date": (due + timedelta(days=15)).isoformat(), "note": "1 to 15 days late: Rs 500."},
            {"label": "Grace period ends", "date": (due + timedelta(days=30)).isoformat(), "note": "16 to 30 days late: Rs 1,000. After this the policy lapses."},
        ]
    if policy_type == MOTOR:
        return [
            {"label": "Premium due", "date": due.isoformat(), "note": "Pay on or before this date to avoid a fee."},
            {"label": "Rs 300 fee band ends", "date": (due + timedelta(days=15)).isoformat(), "note": "Up to 15 days late: Rs 300."},
            {"label": "No-claim bonus forfeited after", "date": (due + timedelta(days=90)).isoformat(), "note": "More than 90 days late: bonus lost and a vehicle inspection is required."},
        ]
    return []


def bands(policy_type: str) -> list[dict]:
    if policy_type == HEALTH:
        return [
            {"from_day": 0, "to_day": 0, "label": "On or before the due date", "late_fee": 0, "outcome": "No late fee."},
            {"from_day": 1, "to_day": 15, "label": "1 to 15 days late", "late_fee": 500, "outcome": "Late fee Rs 500. No claims are payable during the grace period."},
            {"from_day": 16, "to_day": 30, "label": "16 to 30 days late", "late_fee": 1000, "outcome": "Late fee Rs 1,000. No claims are payable during the grace period."},
            {"from_day": 31, "to_day": None, "label": "More than 30 days late", "late_fee": None, "outcome": "The policy lapses. Waiting-period credits and the no-claim bonus are lost."},
        ]
    if policy_type == MOTOR:
        return [
            {"from_day": 0, "to_day": 0, "label": "On or before the due date", "late_fee": 0, "outcome": "No late fee."},
            {"from_day": 1, "to_day": 15, "label": "Up to 15 days late", "late_fee": 300, "outcome": "Late fee Rs 300."},
            {"from_day": 16, "to_day": 90, "label": "16 to 90 days late", "late_fee": None, "outcome": "The policy document does not say what fee applies."},
            {"from_day": 91, "to_day": None, "label": "More than 90 days late", "late_fee": None, "outcome": "The no-claim bonus is forfeited and a vehicle inspection is required."},
        ]
    return []


def late_assessment(policy: models.Policy, due: date, amount_due: float, days_late: int) -> dict:
    """What happens if the premium is paid `days_late` days after the due date (0 or less = on time)."""
    n = max(0, int(days_late))
    base = {
        "scenario": "late", "days_late": n, "due_date": due.isoformat(), "amount_due": amount_due,
        "pay_date": (due + timedelta(days=n)).isoformat(), "late_fee": None, "total_payable": None,
        "claims_payable": None, "defined": True, "status": "on_time", "headline": "", "consequences": [],
        "sources": [], "timeline": _timeline(policy.policy_type, due), "bands": bands(policy.policy_type),
    }
    t = policy.policy_type

    if t not in DEFINED_TYPES:
        base.update(defined=False, status="not_defined", headline=f"Your policy documents do not define late payment rules for {t} policies.",
                    consequences=["No late fee, grace period or lapse rule is available, so no figure is shown. Please check with the insurer."])
        return base

    if n == 0:
        src = ["H61", "H62"] if t == HEALTH else ["M51"]
        base.update(status="on_time", late_fee=0.0, total_payable=amount_due, claims_payable=True,
                    headline="Paid on or before the due date: no late fee.",
                    consequences=[f"You pay {money(amount_due)} and nothing extra.",
                                  "The policy document mentions no discount for paying early, so there is no saving to be had."],
                    sources=[SRC[s] for s in src])
        return base

    if t == HEALTH:
        if n <= 30:
            fee = 500.0 if n <= 15 else 1000.0
            base.update(status="grace", late_fee=fee, total_payable=round(amount_due + fee, 2), claims_payable=False,
                        headline=f"Paying {n} day{'s' if n != 1 else ''} late adds a late fee of {money(fee)}.",
                        consequences=[f"You pay {money(amount_due)} plus the {money(fee)} fee, {money(amount_due + fee)} in total.",
                                      "No claims are payable during the grace period.",
                                      "The late fee is charged once per renewal cycle and cannot be refunded."],
                        sources=[SRC["H62"], SRC["H71"]])
        else:
            base.update(status="lapsed", late_fee=None, total_payable=None, claims_payable=False,
                        headline=f"After {n} days the policy has lapsed.",
                        consequences=["The grace period is 30 days. If the policy is not renewed within it, the policy lapses.",
                                      "Waiting-period credits and the no-claim bonus are lost.",
                                      "A lapsed policy can only be revived by fresh underwriting."],
                        sources=[SRC["H71"]])
        return base

    # Motor
    if n <= 15:
        base.update(status="late", late_fee=300.0, total_payable=round(amount_due + 300, 2), claims_payable=None,
                    headline=f"Paying {n} day{'s' if n != 1 else ''} late adds a late fee of {money(300)}.",
                    consequences=[f"You pay {money(amount_due)} plus the {money(300)} fee, {money(amount_due + 300)} in total."],
                    sources=[SRC["M51"]])
    elif n <= 90:
        base.update(status="not_defined", defined=False,
                    headline="The policy document does not say what fee applies after 15 days.",
                    consequences=["Section 5.1 sets a late fee only for delays up to 15 days.",
                                  "Delays of more than 90 days forfeit the no-claim bonus (Section 5.2). Please check with the insurer for the exact amount."],
                    sources=[SRC["M51"], SRC["M52"]])
    else:
        base.update(status="penalised", defined=False,
                    headline=f"After {n} days the no-claim bonus is forfeited.",
                    consequences=["The accumulated no-claim bonus is forfeited.", "A vehicle inspection is mandatory.",
                                  "The policy document does not give a fee for delays beyond 15 days."],
                    sources=[SRC["M52"], SRC["M51"]])
    return base


def missed_assessment(policy: models.Policy, due: date, amount_due: float) -> dict:
    """What happens if the premium is never paid."""
    t = policy.policy_type
    if t == HEALTH:
        grace_end = due + timedelta(days=30)
        res = late_assessment(policy, due, amount_due, 31)
        res.update(scenario="missed", days_late=None, pay_date=None,
                   headline=f"If you do not pay, the policy lapses after {grace_end.strftime('%d %B %Y')}.",
                   consequences=[f"From {due.strftime('%d %B %Y')} you are in the 30-day grace period, and no claims are payable during it.",
                                 f"Paying within the grace period costs a late fee: Rs 500 up to {(due + timedelta(days=15)).strftime('%d %B %Y')}, then Rs 1,000 up to {grace_end.strftime('%d %B %Y')}.",
                                 "After the grace period the policy lapses and waiting-period credits and the no-claim bonus are lost.",
                                 "A lapsed policy can only be revived by fresh underwriting."],
                   sources=[SRC["H62"], SRC["H71"]])
        return res
    if t == MOTOR:
        res = late_assessment(policy, due, amount_due, 91)
        res.update(scenario="missed", days_late=None, pay_date=None,
                   headline="If you do not pay, you keep paying late fees only up to 15 days, then risk losing your no-claim bonus.",
                   consequences=[f"A late fee of Rs 300 applies for delays up to 15 days ({(due + timedelta(days=15)).strftime('%d %B %Y')}).",
                                 f"If renewal is delayed by more than 90 days (after {(due + timedelta(days=90)).strftime('%d %B %Y')}), the no-claim bonus is forfeited and a vehicle inspection is mandatory.",
                                 "The policy document does not say when the policy lapses."],
                   sources=[SRC["M51"], SRC["M52"]])
        return res
    return late_assessment(policy, due, amount_due, 31) | {"scenario": "missed"}


def switch_assessment(db: Session, policy: models.Policy, plan: str) -> dict:
    """What happens if the customer moves to another payment plan (uses the payment plan calculator)."""
    summary = payment_plans.plan_summary(db, policy)
    option = next((o for o in summary["options"] if o["plan"] == plan), None)
    base = {"scenario": "switch", "plan": plan, "current_plan": summary["current_plan"], "defined": True,
            "effective_from": summary["renewal_due_date"], "option": option, "sources": [], "consequences": []}
    if not option or not option["allowed"]:
        base.update(defined=False, status="not_permitted",
                    headline=f"The {plan} plan is not permitted for this policy.",
                    consequences=[option["reason"] if option else "Unknown plan."])
        return base
    n = option["instalments_per_year"]
    extra = option["extra_vs_yearly"]
    base.update(status="ok",
                headline=f"On the {plan} plan you would pay {n} time{'s' if n > 1 else ''} a year, {money(option['total_per_year'])} in total.",
                consequences=[
                    f"Each payment is {money(option['instalment_amount'])}.",
                    (f"That is {money(extra)} more than paying yearly." if extra > 0 else "That is the lowest-cost plan."),
                    f"A change takes effect at your next renewal on {date.fromisoformat(summary['renewal_due_date']).strftime('%d %B %Y')}.",
                ])
    return base


def simulate(db: Session, policy: models.Policy, scenario: str, days: int = 0, plan: str | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    info = {"policy_id": policy.policy_id, "policy_number": policy.policy_number, "policy_name": policy.policy_name,
            "policy_type": policy.policy_type, "policy_status": policy.policy_status}
    if policy.policy_status != "Active" or policy.expiry_date < today:
        return info | {"scenario": scenario, "defined": False, "status": "inactive",
                       "headline": "This policy is not active, so there is no premium to simulate.", "consequences": [], "sources": []}
    due, amount = next_due(db, policy, today)
    if scenario == "late":
        result = late_assessment(policy, due, amount, days)
    elif scenario == "missed":
        result = missed_assessment(policy, due, amount)
    elif scenario == "switch":
        result = switch_assessment(db, policy, plan or "Quarterly")
        result.setdefault("due_date", due.isoformat())
    else:
        raise ValueError("scenario must be late, missed or switch")
    result.update(info)
    result["due_date"] = due.isoformat()
    result["amount_due"] = amount
    return result


# ---------------------------------------------------------------- assistant support
_PLAN_WORDS = (
    (("half-yearly", "half yearly", "halfyearly"), "Half-yearly"),
    (("quarterly",), "Quarterly"),
    (("monthly",), "Monthly"),
    (("yearly", "annual"), "Yearly"),
)
_MISS_WORDS = ("miss", "skip", "don't pay", "dont pay", "do not pay", "not pay", "forget", "never pay", "stop paying")


def parse_days(message: str):
    """'10 days' -> 10, '2 weeks' -> 14, '1 month' -> 30. None if the customer gave no length of time."""
    m = re.search(r"(\d+)\s*(day|days|week|weeks|month|months)\b", message.lower())
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    return n * (7 if unit.startswith("week") else 30 if unit.startswith("month") else 1)


def assistant_record(db: Session, customer_id: str, message: str, today: date | None = None):
    """Verified what-if results for the assistant (one entry per relevant policy), or None if there is no active policy."""
    today = today or date.today()
    text = message.lower()
    policies = db.scalars(
        select(models.Policy).where(models.Policy.customer_id == customer_id, models.Policy.policy_status == "Active")
        .order_by(models.Policy.renewal_due_date)
    ).all()
    if not policies:
        return None

    plan = next((name for words, name in _PLAN_WORDS if any(w in text for w in words)), None)
    days = parse_days(message)
    if plan and days is None and not any(w in text for w in _MISS_WORDS):
        scenario = "switch"
    elif any(w in text for w in _MISS_WORDS) and days is None:
        scenario = "missed"
    else:
        scenario = "late"

    named = [p for p in policies if p.policy_type.lower() in text]
    if named:
        pool = named
    elif scenario == "switch":
        flexible = [p for p in policies if len(payment_plans.rules_for(p.policy_type)) > 1]
        pool = flexible or policies
    else:
        pool = [p for p in policies if p.policy_type in DEFINED_TYPES] or policies
    pool = pool[:2]

    entries = []
    for policy in pool:
        result = simulate(db, policy, scenario, days=days or 0, plan=plan, today=today)
        if scenario == "late" and days is None:
            entry = {k: result.get(k) for k in ("policy_id", "policy_number", "policy_name", "policy_type", "due_date", "amount_due")}
            entry["note"] = "The customer did not say how many days late. The result depends on that, so every case is listed."
            entry["all_cases"] = bands(policy.policy_type)
            entry["sources"] = result.get("sources") or [SRC[k] for k in (("H62", "H71") if policy.policy_type == HEALTH else ("M51", "M52") if policy.policy_type == MOTOR else ())]
        else:
            entry = {"assessment": result, "policy_number": result["policy_number"], "policy_name": result["policy_name"], "policy_type": result["policy_type"]}
        entries.append(entry)
    return {"question_type": scenario, "days_late": days, "policies": entries}
