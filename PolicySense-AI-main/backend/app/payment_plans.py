"""Premium payment plans: which plans a policy allows, what each one costs, and what to recommend.

All the arithmetic lives here, in plain Python, so the language model never has to calculate anything.
The loading rates below are ILLUSTRATIVE DEMO RATES (real insurers set their own). Change them in
PLAN_RULES and every screen, recommendation and assistant answer follows.
"""
import calendar
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models

PLANS = ["Yearly", "Half-yearly", "Quarterly", "Monthly"]
PER_YEAR = {"Yearly": 1, "Half-yearly": 2, "Quarterly": 4, "Monthly": 12}
STEP_MONTHS = {"Yearly": 12, "Half-yearly": 6, "Quarterly": 3, "Monthly": 1}

# Extra cost, as a percentage of the annual premium, for paying in instalments.
# A plan that is missing from a policy type is NOT allowed for that type.
PLAN_RULES = {
    "Health": {"Yearly": 0.0, "Half-yearly": 1.8, "Quarterly": 2.8, "Monthly": 3.2},
    "Motor": {"Yearly": 0.0},
}
DEFAULT_RULES = {"Yearly": 0.0}

LATE_FEE_TEXT = {
    "Health": (
        "If a premium is paid after its due date, the late payment fee in Section 6.2 applies "
        "(Rs 500 for 1 to 15 days late, Rs 1,000 for 16 to 30 days late). A policy that is not paid "
        "within the 30-day grace period lapses (Section 7.1)."
    ),
    "Motor": "If a premium is paid after its due date, a late fee of Rs 300 applies for delays up to 15 days (Section 5.1).",
}


def money(value: float) -> str:
    return f"₹{value:,.2f}"


def rules_for(policy_type: str) -> dict:
    return PLAN_RULES.get(policy_type, DEFAULT_RULES)


def add_months(d: date, months: int) -> date:
    index = d.month - 1 + months
    year, month = d.year + index // 12, index % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def instalment_dates(start: date, plan: str) -> list[date]:
    return [add_months(start, i * STEP_MONTHS[plan]) for i in range(PER_YEAR[plan])]


def plan_options(policy: models.Policy) -> list[dict]:
    """Every plan with its instalment amount, yearly total and extra cost compared with paying yearly."""
    rules = rules_for(policy.policy_type)
    options = []
    for plan in PLANS:
        n = PER_YEAR[plan]
        if plan not in rules:
            options.append({
                "plan": plan, "instalments_per_year": n, "allowed": False, "loading_pct": None,
                "instalment_amount": None, "total_per_year": None, "extra_vs_yearly": None,
                "reason": (
                    f"{policy.policy_type} policies can only be paid yearly."
                    if policy.policy_type in PLAN_RULES
                    else f"No instalment plans are set up for {policy.policy_type} policies."
                ),
            })
            continue
        loading = rules[plan]
        instalment = round(policy.premium_amount * (1 + loading / 100) / n, 2)
        total = round(instalment * n, 2)
        options.append({
            "plan": plan, "instalments_per_year": n, "allowed": True, "loading_pct": loading,
            "instalment_amount": instalment, "total_per_year": total,
            "extra_vs_yearly": round(total - policy.premium_amount, 2), "reason": None,
        })
    return options


def _changes(db: Session, policy_id: int) -> list[models.PolicyPaymentPlan]:
    return db.scalars(
        select(models.PolicyPaymentPlan)
        .where(models.PolicyPaymentPlan.policy_id == policy_id)
        .order_by(models.PolicyPaymentPlan.requested_at, models.PolicyPaymentPlan.id)
    ).all()


def current_and_pending(db: Session, policy: models.Policy, today: date):
    """(plan in force today, pending change or None, full history). The newest request wins."""
    changes = _changes(db, policy.policy_id)
    in_force = [c for c in changes if c.effective_from <= today]
    current = in_force[-1].plan if in_force else "Yearly"
    later = [c for c in changes if c.effective_from > today]
    pending = later[-1] if later else None
    if pending and pending.plan == current:
        pending = None            # the customer cancelled an earlier request by choosing the current plan again
    return current, pending, changes


def upcoming_dues(policy: models.Policy, current: str, pending, today: date, limit: int = 8) -> list[dict]:
    if policy.policy_status != "Active":
        return []
    by_plan = {o["plan"]: o for o in plan_options(policy)}
    dues = []
    if by_plan.get(current, {}).get("allowed"):
        amount = by_plan[current]["instalment_amount"]
        for d in instalment_dates(policy.issue_date, current):
            if today <= d < policy.renewal_due_date:
                dues.append({"due_date": d.isoformat(), "amount": amount, "plan": current, "term": "current term"})
    next_plan = pending.plan if pending else current
    if by_plan.get(next_plan, {}).get("allowed"):
        amount = by_plan[next_plan]["instalment_amount"]
        for d in instalment_dates(policy.renewal_due_date, next_plan):
            dues.append({"due_date": d.isoformat(), "amount": amount, "plan": next_plan, "term": "next term"})
    return dues[:limit]


def late_history(db: Session, customer_id: str, today: date) -> dict:
    """Late fees this customer paid in the last 24 months, across all policies."""
    since = date(today.year - 2, today.month, min(today.day, 28))
    rows = db.scalars(
        select(models.Payment).where(
            models.Payment.customer_id == customer_id,
            models.Payment.late_fee > 0,
            models.Payment.due_date >= since,
        )
    ).all()
    return {"count": len(rows), "total": round(sum(r.late_fee for r in rows), 2)}


def recommendations(policy: models.Policy, options: list[dict], current: str, late: dict, scheduled: bool = False) -> list[dict]:
    by_plan = {o["plan"]: o for o in options}
    allowed = [o for o in options if o["allowed"]]
    if policy.policy_status != "Active":
        return [{"kind": "info", "title": "This policy is not active", "detail": "Payment plans can only be changed on active policies.", "plan": None, "saving": 0}]
    if len(allowed) <= 1:
        return [{"kind": "info", "title": "Yearly payment only",
                 "detail": f"{policy.policy_type} policies are paid once a year, so there is no other plan to choose.", "plan": None, "saving": 0}]

    out = []
    cur = by_plan.get(current)
    cur_extra = cur["extra_vs_yearly"] if cur and cur["allowed"] else 0.0
    if current != "Yearly" and cur_extra > 0:
        out.append({"kind": "save", "plan": "Yearly", "saving": cur_extra,
                    "title": f"Switch to Yearly and save {money(cur_extra)} a year",
                    "detail": f"You pay {money(cur['total_per_year'])} a year on the {'scheduled ' if scheduled else ''}{current} plan, against {money(policy.premium_amount)} if you pay once a year."})
        steps = [o for o in allowed if o["plan"] not in ("Yearly", current) and o["extra_vs_yearly"] < cur_extra]
        if steps:
            best = min(steps, key=lambda o: o["extra_vs_yearly"])
            gain = round(cur_extra - best["extra_vs_yearly"], 2)
            out.append({"kind": "save", "plan": best["plan"], "saving": gain,
                        "title": f"Prefer smaller payments? {best['plan']} saves {money(gain)} a year",
                        "detail": f"{best['plan']} costs {money(best['total_per_year'])} a year, paid as {best['instalments_per_year']} instalments of {money(best['instalment_amount'])}."})
    else:
        smallest = min((o for o in allowed if o["plan"] != "Yearly"), key=lambda o: o["extra_vs_yearly"])
        out.append({"kind": "info", "plan": None, "saving": 0,
                    "title": "Yearly is already your lowest-cost plan",
                    "detail": f"If one large payment is hard, {smallest['plan']} splits it into {smallest['instalments_per_year']} instalments of "
                              f"{money(smallest['instalment_amount'])} for only {money(smallest['extra_vs_yearly'])} more a year."})

    if late["count"]:
        more = " More instalments mean more due dates, so a late fee can happen more often." if current != "Yearly" else " A reminder before the due date can help you avoid it."
        out.append({"kind": "caution", "plan": None, "saving": 0,
                    "title": f"You paid {money(late['total'])} in late fees recently",
                    "detail": f"{late['count']} late payment(s) in the last two years.{more}"})
    return out


def conditions(policy: models.Policy) -> list[str]:
    items = [
        f"A plan change takes effect at your next renewal on {policy.renewal_due_date.strftime('%d %B %Y')}. Payments already scheduled for the current term stay as they are.",
        "Instalment plans cost slightly more than paying yearly because of a loading on the annual premium. The rates shown are illustrative demo rates.",
        LATE_FEE_TEXT.get(policy.policy_type, "Late payments may carry a fee. Check your policy document for the exact rule."),
        "For this demo, the same late-fee rule is applied to each instalment.",
    ]
    return items


def plan_summary(db: Session, policy: models.Policy, today: date | None = None) -> dict:
    today = today or date.today()
    current, pending, changes = current_and_pending(db, policy, today)
    options = plan_options(policy)
    late = late_history(db, policy.customer_id, today)
    active = policy.policy_status == "Active" and policy.expiry_date >= today
    allowed_count = sum(1 for o in options if o["allowed"])
    reason = None
    if not active:
        reason = "This policy is not active, so its payment plan cannot be changed."
    elif allowed_count <= 1:
        reason = "This policy type is paid yearly only."
    return {
        "policy_id": policy.policy_id,
        "policy_number": policy.policy_number,
        "policy_name": policy.policy_name,
        "policy_type": policy.policy_type,
        "policy_status": policy.policy_status,
        "premium_amount": policy.premium_amount,
        "renewal_due_date": policy.renewal_due_date.isoformat(),
        "current_plan": current,
        "pending_change": ({"plan": pending.plan, "effective_from": pending.effective_from.isoformat()} if pending else None),
        "can_change": active and allowed_count > 1,
        "cannot_change_reason": reason,
        "options": options,
        "upcoming_dues": upcoming_dues(policy, current, pending, today),
        "recommendations": recommendations(policy, options, pending.plan if pending else current, late, scheduled=bool(pending)),
        "conditions": conditions(policy),
        "history": [
            {"requested_at": c.requested_at.isoformat(timespec="minutes"), "from_plan": c.previous_plan, "to_plan": c.plan,
             "effective_from": c.effective_from.isoformat()}
            for c in reversed(changes)
        ],
    }


class PlanChangeError(ValueError):
    pass


def change_plan(db: Session, policy: models.Policy, plan: str, today: date | None = None) -> models.PolicyPaymentPlan:
    """Check that the plan is permitted for this policy, then record the request to start at the next renewal."""
    today = today or date.today()
    if plan not in PLANS:
        raise PlanChangeError(f"'{plan}' is not a payment plan we offer.")
    if policy.policy_status != "Active" or policy.expiry_date < today:
        raise PlanChangeError("This policy is not active, so its payment plan cannot be changed.")
    if plan not in rules_for(policy.policy_type):
        only = "yearly only" if policy.policy_type in PLAN_RULES else "not set up for instalments"
        raise PlanChangeError(f"The {plan} plan is not permitted for {policy.policy_type} policies, which are {only}.")
    current, pending, _ = current_and_pending(db, policy, today)
    if pending and pending.plan == plan:
        raise PlanChangeError(f"A change to the {plan} plan is already scheduled from {pending.effective_from.strftime('%d %B %Y')}.")
    if not pending and plan == current:
        raise PlanChangeError(f"You are already on the {plan} plan.")
    record = models.PolicyPaymentPlan(
        policy_id=policy.policy_id, customer_id=policy.customer_id, plan=plan, previous_plan=current,
        effective_from=policy.renewal_due_date, requested_at=datetime.utcnow(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def assistant_overview(db: Session, customer_id: str, today: date | None = None, limit: int = 3) -> list[dict]:
    """A compact version for the assistant: only active policies, only verified numbers."""
    today = today or date.today()
    policies = db.scalars(
        select(models.Policy)
        .where(models.Policy.customer_id == customer_id, models.Policy.policy_status == "Active")
        .order_by(models.Policy.renewal_due_date)
    ).all()
    summaries = sorted((plan_summary(db, p, today) for p in policies), key=lambda s: not s["can_change"])[:limit]
    result = []
    for s in summaries:   # policies that offer a choice of plans come first
        result.append({
            "policy_number": s["policy_number"], "policy_name": s["policy_name"], "policy_type": s["policy_type"],
            "can_change_plan": s["can_change"], "annual_premium": s["premium_amount"], "current_plan": s["current_plan"],
            "pending_change": s["pending_change"], "change_takes_effect_on": s["renewal_due_date"],
            "plans": [
                {"plan": o["plan"], "allowed": o["allowed"], "instalments_per_year": o["instalments_per_year"],
                 "amount_per_instalment": o["instalment_amount"], "total_per_year": o["total_per_year"],
                 "extra_cost_vs_yearly": o["extra_vs_yearly"], "note": o["reason"]}
                for o in s["options"]
            ],
            "recommendations": [f"{r['title']}. {r['detail']}" for r in s["recommendations"]],
        })
    return result
