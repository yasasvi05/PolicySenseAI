r"""Print every answer the checker marked wrong, next to the correct answer from questions.csv.

    .\.venv312\Scripts\python.exe show_misses.py
"""
import csv

gold = {(q["customer_id"], q["question"]): q for q in csv.DictReader(open("questions.csv", encoding="utf-8-sig"))}
n = 0
for r in csv.DictReader(open("results.csv", encoding="utf-8-sig")):
    if r["auto_correct"] != "0" or r["error"]:
        continue
    n += 1
    q = gold.get((r["customer_id"], r["question"]), {})
    print(f"--- {r['model']} | {r['category']} | customer {r['customer_id']} | found {r['facts_found']}")
    print("QUESTION:", r["question"])
    print("CORRECT (must have):", (q.get("must_have") or "(should say it is not available)")[:160])
    print("ANSWER:", r["answer"].strip(), "\n")
print(f"{n} answers marked wrong.")
