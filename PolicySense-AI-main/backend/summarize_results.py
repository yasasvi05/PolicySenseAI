r"""Turn results.csv into the tables for your paper.

    .\.venv312\Scripts\python.exe summarize_results.py

Writes summary_by_model.csv and summary_by_category.csv and prints both as tables.
Columns for faithful_0_or_1 and plain_language_1_to_5 only appear once you have filled them in by hand.
"""
import csv
from collections import defaultdict
from statistics import mean, median


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def avg(values):
    values = [v for v in values if v is not None]
    return round(mean(values), 2) if values else ""


def pct(part, whole):
    return f"{100 * part / whole:.1f}%" if whole else ""


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def main():
    with open("results.csv", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    by_model = defaultdict(list)
    for r in rows:
        by_model[r["model"]].append(r)

    headers = ["Model", "Answered", "Errors", "Auto accuracy", "Answerable Qs", "Not-in-data Qs", "Median sec", "Avg words",
               "Reading ease", "Avg in tok", "Avg out tok", "Cost / 1,000 answers (USD)", "Faithful", "Plain-language (1-5)"]
    summary = []
    for model, items in by_model.items():
        ok = [r for r in items if not r["error"]]
        answerable = [r for r in ok if r["category"] != "not_in_data"]
        declines = [r for r in ok if r["category"] == "not_in_data"]
        costs = [num(r["cost_usd"]) for r in ok]
        faithful = [num(r["faithful_0_or_1"]) for r in ok if r["faithful_0_or_1"] != ""]
        plain = [num(r["plain_language_1_to_5"]) for r in ok if r["plain_language_1_to_5"] != ""]
        known = [c for c in costs if c is not None]
        summary.append([
            model, len(ok), len(items) - len(ok), pct(sum(int(r["auto_correct"]) for r in ok), len(ok)),
            pct(sum(int(r["auto_correct"]) for r in answerable), len(answerable)),
            pct(sum(int(r["auto_correct"]) for r in declines), len(declines)),
            round(median([num(r["seconds"]) for r in ok]), 2) if ok else "", avg([num(r["words"]) for r in ok]),
            avg([num(r["reading_ease"]) for r in ok]), avg([num(r["input_tokens"]) for r in ok]), avg([num(r["output_tokens"]) for r in ok]),
            round(mean(known) * 1000, 3) if known else "",
            pct(sum(faithful), len(faithful)) if faithful else "", avg(plain) if plain else ""])
    with open("summary_by_model.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(headers)
        w.writerows(summary)

    cats = sorted({r["category"] for r in rows})
    cat_rows = []
    for cat in cats:
        line = [cat]
        for model in by_model:
            items = [r for r in by_model[model] if r["category"] == cat and not r["error"]]
            line.append(f"{pct(sum(int(r['auto_correct']) for r in items), len(items))} ({len(items)})")
        cat_rows.append(line)
    with open("summary_by_category.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["category"] + list(by_model))
        w.writerows(cat_rows)

    print("\nOverall, by model\n")
    print(table(headers, summary))
    print("\nAccuracy by question type (number of questions in brackets)\n")
    print(table(["category"] + list(by_model), cat_rows))
    print("\nAuto accuracy checks the key facts (numbers, dates, status) in each answer. Check faithfulness and plain language by hand.")


if __name__ == "__main__":
    main()
