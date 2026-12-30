r"""Compare LLMs on identical questions, data and policy text.

Run from the backend folder:
    .\.venv312\Scripts\python.exe evaluate.py                      (all four models)
    .\.venv312\Scripts\python.exe evaluate.py --models gemini      (just one)
    .\.venv312\Scripts\python.exe evaluate.py --limit 5            (first 5 questions - a quick trial)

Reads questions.csv (make it with make_eval_questions.py) and writes results.csv.
Re-running skips answers that already worked and retries the ones that failed.
"""
import argparse
import csv
import json
import re
import time
import unicodedata
import urllib.request
from pathlib import Path

from dotenv import dotenv_values

from app.config import settings
from app.db import SessionLocal
from app.rag import generator, retriever

# key -> (provider, model id).  Change the ids here if a provider renames a model.
MODELS = {
    "gemini": ("gemini", settings.gemini_model),
    "gpt-oss-120b": ("groq", "openai/gpt-oss-120b"),
    "qwen-27b": ("groq", "qwen/qwen3.8-27b"),
    "local": ("ollama", "llama3.2:3b"),
}
# USD per million tokens (input, output). Prices change - check each provider's pricing page before you publish.
PRICES = {
    settings.gemini_model: (0.30, 2.50),     # Gemini 3.5 Flash-Lite, paid tier
    "openai/gpt-oss-120b": (0.33, 0.71),     # Groq; was 0.15/0.60 until Dec 2026 - verify
    "qwen/qwen3.8-27b": (0.80, 4.00),        # Groq preview model
    "llama3.2:3b": (0.0, 0.0),               # runs on your own computer
}
TEMPERATURE = 0.2                            # Gemini 3.x ignores this and uses its own fixed sampling
DECLINE_PHRASES = ["not available", "don't have", "do not have", "doesn't include", "does not include", "not present", "not found",
                   "cannot", "can't", "couldn't", "could not", "unable", "no information", "not mentioned", "not specified",
                   "does not contain", "doesn't contain", "not defined", "does not say", "doesn't say", "not stated", "does not specify", "doesn't specify", "contact", "not in your", "isn't available", "is not available"]
OUT = Path("results.csv")
FIELDS = ["customer_id", "domain", "category", "question", "model", "answer", "auto_correct", "facts_found", "seconds",
          "input_tokens", "output_tokens", "cost_usd", "words", "reading_ease", "retrieval", "context", "error",
          "faithful_0_or_1", "plain_language_1_to_5"]
GROQ_KEY = dotenv_values(".env").get("GROQ_API_KEY")


def reading_ease(text):
    """Approximate Flesch Reading Ease (higher = simpler)."""
    words = re.findall(r"[A-Za-z]+", text)
    if not words:
        return ""
    sentences = max(1, len(re.findall(r"[.!?](?=\s|$)", text)))
    syllables = sum(max(1, len(re.findall(r"[aeiouy]+", w.lower()))) for w in words)
    return round(206.835 - 1.015 * len(words) / sentences - 84.6 * syllables / len(words), 1)


def clean(text):
    """Some models write 1 000 with a special thin space, or use non-breaking hyphens in dates. Make them plain."""
    # only a space before exactly three digits is a thousands separator (1 000); "3 2027" is a date and keeps its space
    text = re.sub(r"(?<=\d)[\u00a0\u2007\u2009\u202f\u2060](?=\d{3}(?!\d))", "", text)
    text = unicodedata.normalize("NFKC", text)
    for ch in "\u2010\u2011\u2012\u2013\u2014\u2212":
        text = text.replace(ch, "-")
    for ch in "\u2018\u2019\u02bc":
        text = text.replace(ch, "'")
    return text.replace("*", "")


def squash(text):
    """Lower-case, drop commas and ordinal endings so 'January 3, 2027' and '3rd January 2027' compare equal."""
    text = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text.lower())
    return " ".join(text.replace(",", " ").split())


def score(answer, must_have, decline):
    """Returns (correct?, 'found/needed'). Decline questions are right when the answer says the data is not available."""
    answer = clean(answer)
    text = squash(answer)
    if decline:
        hit = any(p in text for p in DECLINE_PHRASES)
        return hit, "declined" if hit else "answered"
    numbers = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", answer.replace(",", ""))]
    groups = [g for g in must_have.split(";;") if g.strip()]
    found = 0
    for group in groups:
        for alt in (a.strip() for a in group.split("|")):
            if alt.startswith("num:"):
                hit = any(abs(n - float(alt[4:])) <= 0.51 for n in numbers)
            else:
                hit = squash(alt) in text
            if hit:
                found += 1
                break
    return found == len(groups), f"{found}/{len(groups)}"


def build_llm(provider, model):
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model, google_api_key=settings.gemini_api_key)
    if provider == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(model=model, api_key=GROQ_KEY, temperature=TEMPERATURE)
    from langchain_ollama import ChatOllama
    return ChatOllama(model=model, temperature=TEMPERATURE)


def ask(llm, system, human):
    reply = llm.invoke([("system", system), ("human", human)])
    text = generator._text(reply.content)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    usage = getattr(reply, "usage_metadata", None) or {}
    return text, usage.get("input_tokens"), usage.get("output_tokens")


def ollama_running():
    try:
        urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3)
        return True
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default=",".join(MODELS), help="comma list of: " + ", ".join(MODELS))
    ap.add_argument("--limit", type=int, default=0, help="only the first N questions")
    ap.add_argument("--sleep", type=float, default=20, help="seconds to wait between questions (free-tier limits)")
    ap.add_argument("--rescore", action="store_true", help="re-check the saved answers in results.csv (no API calls)")
    args = ap.parse_args()

    if args.rescore:
        with open("questions.csv", encoding="utf-8-sig", newline="") as f:
            gold = {(q["customer_id"], q["question"]): q for q in csv.DictReader(f)}
        with OUT.open(encoding="utf-8-sig", newline="") as f:
            saved = list(csv.DictReader(f))
        changed = 0
        for r in saved:
            q = gold.get((r["customer_id"], r["question"]))
            if r["error"] or not q:
                continue
            ok, found = score(r["answer"], q["must_have"], q["decline"] == "TRUE")
            changed += int(str(int(ok)) != r["auto_correct"])
            r["auto_correct"], r["facts_found"] = int(ok), found
        with OUT.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            w.writerows(saved)
        print(f"Re-scored {len(saved)} saved answers; {changed} changed. Next: python summarize_results.py")
        return

    chosen = [k.strip() for k in args.models.split(",") if k.strip()]
    for k in chosen:
        if k not in MODELS:
            raise SystemExit(f"Unknown model '{k}'. Choose from: {', '.join(MODELS)}")
    if "local" in chosen and not ollama_running():
        print("Ollama is not running on this computer, so the 'local' model is skipped. (Install Ollama and run: ollama pull llama3.2:3b)")
        chosen.remove("local")
    if any(MODELS[k][0] == "groq" for k in chosen) and not GROQ_KEY:
        raise SystemExit("GROQ_API_KEY is missing from backend\\.env")

    rows = []
    if OUT.exists():
        with OUT.open(encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.DictReader(f) if not r["error"]]
    done = {(r["customer_id"], r["question"], r["model"]) for r in rows}
    with open("questions.csv", encoding="utf-8-sig", newline="") as f:
        questions = list(csv.DictReader(f))
    if args.limit:
        questions = questions[:args.limit]
    llms = {}

    with SessionLocal() as db:
        for qn, q in enumerate(questions, 1):
            todo = [k for k in chosen if (q["customer_id"], q["question"], k) not in done]
            if not todo:
                continue
            domain, cid, question = q["domain"], q["customer_id"], q["question"]
            ctx = retriever.customer_context(db, cid, question, None, domain=domain)
            chunks, retrieval = retriever.policy_chunks(db, question, ctx["intent"], domain=domain)
            clauses = "\n\n".join(f"[Section {c.get('section', 'N/A')} - {c.get('title', 'Untitled')}] {c.get('excerpt', '')}"
                                  for c in chunks) or "None retrieved"
            record = json.dumps(ctx["record"], indent=2, default=str) if ctx["record"] else "None retrieved"
            system = generator.SYSTEM_TEMPLATES[domain]
            human = generator.HUMAN.format(question=question, customer=record, clauses=clauses)

            for key in todo:
                provider, model = MODELS[key]
                row = dict.fromkeys(FIELDS, "")
                row.update(customer_id=cid, domain=domain, category=q["category"], question=question, model=key,
                           retrieval=retrieval, context=record + "\n\n" + clauses)
                start = time.perf_counter()
                try:
                    if key not in llms:
                        llms[key] = build_llm(provider, model)
                    answer, tin, tout = ask(llms[key], system, human)
                    ok, found = score(answer, q["must_have"], q["decline"] == "TRUE")
                    price = PRICES.get(model)
                    row.update(answer=answer, seconds=round(time.perf_counter() - start, 2), words=len(answer.split()),
                               reading_ease=reading_ease(answer), auto_correct=int(ok), facts_found=found,
                               input_tokens=tin if tin is not None else "", output_tokens=tout if tout is not None else "")
                    if price and tin is not None and tout is not None:
                        row["cost_usd"] = round((tin * price[0] + tout * price[1]) / 1e6, 6)
                except Exception as exc:
                    row["error"] = str(exc)[:300]
                print(f"[{qn}/{len(questions)}] {key:<13} {q['category']:<17} {'ERROR ' + row['error'][:70] if row['error'] else 'correct' if row['auto_correct'] else 'wrong'}")
                rows.append(row)
                with OUT.open("w", encoding="utf-8-sig", newline="") as f:
                    w = csv.DictWriter(f, FIELDS)
                    w.writeheader()
                    w.writerows(rows)
            time.sleep(args.sleep)
    print(f"\nDone. Answers are in {OUT}. Next: python summarize_results.py")


if __name__ == "__main__":
    main()
