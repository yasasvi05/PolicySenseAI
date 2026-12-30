r"""Does the what-if calculator help? Compare a model ALONE with a model that is GIVEN the calculator's result.

Run from the backend folder:
    .\.venv312\Scripts\python.exe evaluate_whatif.py --limit 4          (quick trial)
    .\.venv312\Scripts\python.exe evaluate_whatif.py                    (all questions, all online models)
    .\.venv312\Scripts\python.exe evaluate_whatif.py --summary          (tables only, no model calls)

For each question the model gets the same policy clauses (from ChromaDB) and the same customer facts.
  alone      : only the customer's policy facts (premium, due date, policy type)
  calculator : the same facts plus the calculator's verified result (what the assistant now sends)
The correct answers are computed by the calculator from the policy documents, not by a model.
Writes whatif_questions.csv, whatif_results.csv and whatif_summary.csv. Close them in Excel before running.
"""
import argparse
import csv
import json
import random
import time
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

import evaluate as ev
from app import models, whatif
from app.db import SessionLocal
from app.rag import generator, retriever
from make_eval_questions import date_alternatives

QUESTIONS = Path("whatif_questions.csv")
RESULTS = Path("whatif_results.csv")
SUMMARY = Path("whatif_summary.csv")
FIELDS = ["customer_id", "policy_number", "category", "question", "model", "condition", "answer", "auto_correct", "facts_found",
          "seconds", "input_tokens", "output_tokens", "cost_usd", "error", "faithful_0_or_1"]


def must(*groups):
    return " ;; ".join(" | ".join(g) for g in groups)


def build_questions(seed, health_n, motor_n):
    rnd = random.Random(seed)
    rows = []
    with SessionLocal() as db:
        active = db.scalars(select(models.Policy).where(models.Policy.policy_status == "Active").order_by(models.Policy.policy_number)).all()
        health = [p for p in active if p.policy_type == "Health"]
        motor = [p for p in active if p.policy_type == "Motor"]
        rnd.shuffle(health), rnd.shuffle(motor)
        health = sorted(health[:health_n], key=lambda p: p.policy_number)
        motor = sorted(motor[:motor_n], key=lambda p: p.policy_number)
        for p in health + motor:
            due, amount = whatif.next_due(db, p)
            t = p.policy_type
            plan = [10, 20, 40] if t == "Health" else [10, 40, 100]
            for n in plan:
                a = whatif.late_assessment(p, due, amount, n)
                q = f"What happens if I pay my {t} insurance premium {n} days late?"
                if a["late_fee"]:
                    cat, gold, decline = "late_fee_amount", must([f"num:{a['late_fee']:g}"]), False
                elif a["status"] == "lapsed":
                    cat, gold, decline = "lapse", must(["lapse"]), False
                elif a["status"] == "not_defined":
                    cat, gold, decline = "rule_not_defined", "", True
                else:
                    cat, gold, decline = "bonus_and_inspection", must(["forfeit"], ["inspection"]), False
                rows.append(dict(customer_id=p.customer_id, policy_number=p.policy_number, category=cat, question=q, must_have=gold, decline="TRUE" if decline else "FALSE"))
            if t == "Health":
                grace_end = due + timedelta(days=30)
                rows.append(dict(customer_id=p.customer_id, policy_number=p.policy_number, category="lapse_date",
                                 question="What happens if I do not pay my Health insurance premium at all? When would my policy lapse?",
                                 must_have=must(["lapse"], date_alternatives(grace_end)), decline="FALSE"))
    return rows


def facts_only(db, policy):
    due, amount = whatif.next_due(db, policy)
    return {"policy_number": policy.policy_number, "policy_name": policy.policy_name, "policy_type": policy.policy_type,
            "premium_amount_due": amount, "premium_due_date": due.isoformat(), "policy_expiry_date": policy.expiry_date.isoformat()}


def summarise():
    with RESULTS.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if not r["error"]]
    cell = defaultdict(lambda: [0, 0])
    cat = defaultdict(lambda: [0, 0])
    for r in rows:
        ok = int(r["auto_correct"])
        cell[(r["model"], r["condition"])][0] += ok
        cell[(r["model"], r["condition"])][1] += 1
        cat[(r["category"], r["condition"])][0] += ok
        cat[(r["category"], r["condition"])][1] += 1
    pct = lambda v: f"{100 * v[0] / v[1]:.1f}% ({v[0]}/{v[1]})" if v[1] else "-"
    models_seen = sorted({m for m, _ in cell})
    print("\nAccuracy: model alone vs. model given the calculator's result\n")
    print("| Model | Alone | With calculator |\n|---|---|---|")
    out = [["model", "alone", "with_calculator"]]
    for m in models_seen:
        print(f"| {m} | {pct(cell[(m, 'alone')])} | {pct(cell[(m, 'calculator')])} |")
        out.append([m, pct(cell[(m, 'alone')]), pct(cell[(m, 'calculator')])])
    print("\nBy question type (all models together)\n\n| Type | Alone | With calculator |\n|---|---|---|")
    out.append([])
    out.append(["question type", "alone", "with_calculator"])
    for c in sorted({c for c, _ in cat}):
        print(f"| {c} | {pct(cat[(c, 'alone')])} | {pct(cat[(c, 'calculator')])} |")
        out.append([c, pct(cat[(c, 'alone')]), pct(cat[(c, 'calculator')])])
    with SUMMARY.open("w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(out)
    print(f"\nSaved {SUMMARY}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="gemini,gpt-oss-120b,qwen-27b")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--sleep", type=float, default=20)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--health", type=int, default=6, help="how many Health policies to use")
    ap.add_argument("--motor", type=int, default=4, help="how many Motor policies to use")
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()
    if args.summary:
        return summarise()

    qs = build_questions(args.seed, args.health, args.motor)
    with QUESTIONS.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, ["customer_id", "policy_number", "category", "question", "must_have", "decline"])
        w.writeheader(), w.writerows(qs)
    if args.limit:
        qs = qs[:args.limit]
    chosen = [k.strip() for k in args.models.split(",") if k.strip()]
    for k in chosen:
        if k not in ev.MODELS:
            raise SystemExit(f"Unknown model '{k}'. Choose from: {', '.join(ev.MODELS)}")
    if any(ev.MODELS[k][0] == "groq" for k in chosen) and not ev.GROQ_KEY:
        raise SystemExit("GROQ_API_KEY is missing from backend\\.env")
    print(f"{len(qs)} questions x {len(chosen)} models x 2 conditions")

    rows = []
    if RESULTS.exists():
        with RESULTS.open(encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.DictReader(f) if not r["error"]]
    done = {(r["policy_number"], r["question"], r["model"], r["condition"]) for r in rows}
    llms = {}

    with SessionLocal() as db:
        for qn, q in enumerate(qs, 1):
            policy = db.scalars(select(models.Policy).where(models.Policy.policy_number == q["policy_number"])).first()
            todo = [(k, c) for k in chosen for c in ("alone", "calculator") if (q["policy_number"], q["question"], k, c) not in done]
            if not todo:
                continue
            chunks, _ = retriever.policy_chunks(db, q["question"], "what_if", domain="insurance")
            clauses = "\n\n".join(f"[Section {c.get('section', 'N/A')} - {c.get('title', 'Untitled')}] {c.get('excerpt', '')}" for c in chunks) or "None retrieved"
            records = {
                "alone": facts_only(db, policy),
                "calculator": whatif.assistant_record(db, q["customer_id"], q["question"]),
            }
            system = generator.SYSTEM_TEMPLATES["insurance"]
            for key, cond in todo:
                provider, model = ev.MODELS[key]
                human = generator.HUMAN.format(question=q["question"], customer=json.dumps(records[cond], indent=2, default=str), clauses=clauses)
                row = dict.fromkeys(FIELDS, "")
                row.update(customer_id=q["customer_id"], policy_number=q["policy_number"], category=q["category"], question=q["question"], model=key, condition=cond)
                start = time.perf_counter()
                try:
                    if key not in llms:
                        llms[key] = ev.build_llm(provider, model)
                    answer, tin, tout = ev.ask(llms[key], system, human)
                    ok, found = ev.score(answer, q["must_have"], q["decline"] == "TRUE")
                    price = ev.PRICES.get(model)
                    row.update(answer=answer, auto_correct=int(ok), facts_found=found, seconds=round(time.perf_counter() - start, 2),
                               input_tokens=tin if tin is not None else "", output_tokens=tout if tout is not None else "")
                    if price and tin is not None and tout is not None:
                        row["cost_usd"] = round((tin * price[0] + tout * price[1]) / 1e6, 6)
                except Exception as exc:
                    row["error"] = str(exc)[:300]
                print(f"[{qn}/{len(qs)}] {key:<13} {cond:<10} {q['category']:<20} {'ERROR ' + row['error'][:60] if row['error'] else 'correct' if row['auto_correct'] else 'wrong'}")
                rows.append(row)
                with RESULTS.open("w", encoding="utf-8-sig", newline="") as f:
                    w = csv.DictWriter(f, FIELDS)
                    w.writeheader(), w.writerows(rows)
            time.sleep(args.sleep)
    summarise()


if __name__ == "__main__":
    main()
