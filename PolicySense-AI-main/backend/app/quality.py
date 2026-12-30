"""Feedback and evaluation: what customers say about answers, and how well retrieval and generation are doing.

Everything here is computed from the query log plus the customers' ratings. Retrieval "accuracy" without
labelled examples can only be estimated, so the report separates three things and labels each one:
  1. a live proxy   - how often a policy clause with a reasonable similarity score was found
  2. a human check  - how often customers did NOT flag a wrong clause or wrong record
  3. an offline test - the 66-question evaluation (evaluate.py), which is run separately
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models

LOW_SCORE = 0.30          # a clause below this similarity is treated as a weak match
LLM_LABELS = ("groq", "gemini")

REASONS = {
    "wrong_figure": "Wrong amount or date",
    "wrong_clause": "Wrong policy clause",
    "wrong_record": "Not my policy or account",
    "not_answered": "Did not answer my question",
    "hard_to_understand": "Hard to understand",
    "other": "Other",
}
RETRIEVAL_REASONS = ("wrong_clause", "wrong_record")

DECLINE_PHRASES = [
    "not available", "don't have", "do not have", "doesn't include", "does not include", "not present", "not found",
    "cannot", "can't", "couldn't", "could not", "unable", "no information", "not mentioned", "not specified",
    "does not contain", "doesn't contain", "isn't available", "is not available", "not enough information", "not defined", "does not say", "doesn't say",
]

TOPIC = {
    "penalty": "fees, charges and late payment", "renewal": "renewal and grace period", "claim": "claim rules and exclusions",
    "coverage": "coverage and benefits", "payment_plan": "premium payment plans", "transaction": "payments, transfers and disputes",
    "account": "accounts and minimum balance", "card": "cards", "loan": "loans and repayment", "dispute": "complaints and disputes",
    "complaint": "complaints and disputes", "general": "general customer questions",
}


def reading_ease(text: str):
    """Approximate Flesch Reading Ease (higher = simpler)."""
    words = re.findall(r"[A-Za-z]+", text or "")
    if not words:
        return None
    sentences = max(1, len(re.findall(r"[.!?](?=\s|$)", text)))
    syllables = sum(max(1, len(re.findall(r"[aeiouy]+", w.lower()))) for w in words)
    return round(206.835 - 1.015 * len(words) / sentences - 84.6 * syllables / len(words), 1)


def normalise(question: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9₹ ]+", " ", (question or "").lower()).split())


def declined(answer: str) -> bool:
    text = (answer or "").lower().replace("’", "'")
    return any(p in text for p in DECLINE_PHRASES)


def _pct(part, whole):
    return round(100 * part / whole, 1) if whole else None


def _avg(values, digits=1):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), digits) if values else None


def log_metrics(log: models.QueryLog) -> dict:
    """The measurements saved with the answer; older logs without them are worked out from what they hold."""
    sources = log.sources or {}
    saved = dict(sources.get("metrics") or {})
    chunks = sources.get("policy_sources") or []
    retrieval = saved.get("retrieval")
    scores = [c["score"] for c in chunks if isinstance(c.get("score"), (int, float))]
    top = saved.get("top_score", max(scores) if scores else None)
    return {
        "retrieval": retrieval,
        "scored": retrieval == "chromadb" and top is not None,
        "top_score": top,
        "n_chunks": saved.get("n_chunks", len(chunks)),
        "record_found": saved.get("record_found", bool(sources.get("customer_record"))),
        "latency_ms": saved.get("latency_ms"),
        "words": saved.get("words", len((log.answer or "").split())),
        "reading_ease": saved.get("reading_ease", reading_ease(log.answer)),
        "model": saved.get("model") or log.generation,
        "chunks": chunks,
    }


def unanswered_reason(log: models.QueryLog, m: dict):
    if log.generation not in LLM_LABELS:
        return "Fallback answer (no language-model reply)"
    if not m["record_found"] and m["n_chunks"] == 0:
        return "Nothing relevant was retrieved"
    if declined(log.answer):
        return "The assistant said the information is not available"
    if not m["record_found"] and m["scored"] and m["top_score"] < LOW_SCORE:
        return "Only weak policy matches were found"
    return None


def quality_report(db: Session, days: int = 30, domain: str = "all", include_demo: bool = False) -> dict:
    now = datetime.utcnow()
    since = now - timedelta(days=days)
    logs = db.scalars(select(models.QueryLog).where(models.QueryLog.created_at >= since).order_by(models.QueryLog.created_at)).all()
    if domain in ("insurance", "banking"):
        logs = [l for l in logs if l.domain == domain]
    if not include_demo:
        logs = [l for l in logs if l.user_id is not None]       # seeded demo logs have no user

    ids = [l.id for l in logs]
    feedback = {}
    if ids:
        for fb in db.scalars(select(models.ResponseFeedback).where(models.ResponseFeedback.query_id.in_(ids)).order_by(models.ResponseFeedback.updated_at)).all():
            feedback[fb.query_id] = fb                           # the newest rating wins

    rows = []
    for l in logs:
        m = log_metrics(l)
        fb = feedback.get(l.id)
        rating = fb.rating if fb else l.feedback          # older thumbs have no reason
        rows.append({"log": l, "m": m, "rating": rating, "reason": fb.reason if fb else None, "comment": fb.comment if fb else None,
                     "unanswered": unanswered_reason(l, m)})

    rated = [r for r in rows if r["rating"] in ("up", "down")]
    helpful = [r for r in rated if r["rating"] == "up"]
    scored = [r for r in rows if r["m"]["scored"]]
    hits = [r for r in scored if r["m"]["top_score"] >= LOW_SCORE]
    flagged = [r for r in rated if r["reason"] in RETRIEVAL_REASONS]
    with_model = [r for r in rows if r["log"].generation in LLM_LABELS]

    def group(key_fn):
        buckets = defaultdict(list)
        for r in rows:
            buckets[key_fn(r)].append(r)
        out = []
        for name, items in buckets.items():
            rt = [i for i in items if i["rating"] in ("up", "down")]
            out.append({"name": name, "answers": len(items), "rated": len(rt),
                        "helpful_pct": _pct(sum(i["rating"] == "up" for i in rt), len(rt))})
        return sorted(out, key=lambda x: -x["answers"])

    # weekly satisfaction for the last 8 weeks
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    trend = []
    for k in range(7, -1, -1):
        start = monday - timedelta(weeks=k)
        wk = [r for r in rated if start <= r["log"].created_at < start + timedelta(weeks=1)]
        trend.append({"week": start.strftime("%d %b"), "rated": len(wk), "helpful_pct": _pct(sum(r["rating"] == "up" for r in wk), len(wk))})

    # 1. frequently unanswered questions
    groups = defaultdict(list)
    for r in rows:
        if r["unanswered"]:
            groups[(r["log"].domain, normalise(r["log"].query))].append(r)
    unanswered = []
    for (dom, _), items in groups.items():
        intent = Counter(i["log"].intent for i in items).most_common(1)[0][0]
        unanswered.append({
            "question": items[-1]["log"].query, "count": len(items), "domain": dom, "intent": intent,
            "reason": Counter(i["unanswered"] for i in items).most_common(1)[0][0],
            "last_asked": max(i["log"].created_at for i in items).isoformat(timespec="minutes"),
            "suggestion": (
                "Check the language-model keys and connection; this answer came from the template."
                if Counter(i["unanswered"] for i in items).most_common(1)[0][0].startswith("Fallback")
                else f"Add or improve {'an' if dom.startswith(('i', 'a')) else 'a'} {dom} policy document about {TOPIC.get(intent, 'this topic')}."
            ),
        })
    unanswered = sorted(unanswered, key=lambda u: (-u["count"], u["last_asked"]))[:15]

    # 2. incorrect retrieval results
    issues = []
    for r in reversed(rows):
        why = None
        if r["reason"] in RETRIEVAL_REASONS:
            why = f"Customer said: {REASONS[r['reason']]}"
        elif r["m"]["scored"] and r["m"]["top_score"] < LOW_SCORE and not r["m"]["record_found"]:
            why = f"Weak match (top similarity {r['m']['top_score']:.2f})"
        if why:
            issues.append({
                "query_id": r["log"].id, "question": r["log"].query, "domain": r["log"].domain, "intent": r["log"].intent,
                "issue": why, "comment": r["comment"], "top_score": r["m"]["top_score"],
                "retrieved": [{"section": c.get("section"), "title": c.get("title"), "score": c.get("score")} for c in r["m"]["chunks"][:3]],
                "created_at": r["log"].created_at.isoformat(timespec="minutes"),
            })
        if len(issues) >= 25:
            break

    # 5. response quality
    down = [r for r in rated if r["rating"] == "down"]
    reason_counts = Counter(r["reason"] or "no_reason" for r in down)
    reasons = [{"reason": k, "label": REASONS.get(k, "No reason given"), "count": v} for k, v in reason_counts.most_common()]
    by_model = []
    providers = defaultdict(list)
    for r in rows:
        providers[r["log"].generation or "unknown"].append(r)
    for name, items in sorted(providers.items()):
        rt = [i for i in items if i["rating"] in ("up", "down")]
        by_model.append({
            "model": items[0]["m"]["model"] if items and items[0]["log"].generation in LLM_LABELS else name,
            "provider": name, "answers": len(items), "rated": len(rt),
            "helpful_pct": _pct(sum(i["rating"] == "up" for i in rt), len(rt)),
            "avg_latency_ms": _avg([i["m"]["latency_ms"] for i in items], 0),
            "avg_words": _avg([i["m"]["words"] for i in items]),
            "avg_reading_ease": _avg([i["m"]["reading_ease"] for i in items]),
        })

    return {
        "period_days": days, "domain": domain, "include_demo": include_demo, "low_score_threshold": LOW_SCORE,
        "summary": {
            "answers": len(rows), "rated": len(rated), "rating_coverage_pct": _pct(len(rated), len(rows)),
            "helpful_pct": _pct(len(helpful), len(rated)),
            "unanswered": sum(1 for r in rows if r["unanswered"]), "unanswered_pct": _pct(sum(1 for r in rows if r["unanswered"]), len(rows)),
            "retrieval_hit_pct": _pct(len(hits), len(scored)), "avg_top_score": _avg([r["m"]["top_score"] for r in scored], 2),
            "avg_latency_ms": _avg([r["m"]["latency_ms"] for r in rows], 0),
            "avg_reading_ease": _avg([r["m"]["reading_ease"] for r in rows]), "avg_words": _avg([r["m"]["words"] for r in rows]),
        },
        "satisfaction": {"trend": trend, "by_domain": group(lambda r: r["log"].domain),
                         "by_intent": group(lambda r: r["log"].intent), "by_model": group(lambda r: r["log"].generation or "unknown")},
        "unanswered": unanswered,
        "retrieval_issues": issues,
        "retrieval": {
            "scored_answers": len(scored), "hit_pct": _pct(len(hits), len(scored)), "avg_top_score": _avg([r["m"]["top_score"] for r in scored], 2),
            "record_found_pct": _pct(sum(1 for r in rows if r["m"]["record_found"]), len(rows)),
            "human_ok_pct": _pct(len(rated) - len(flagged), len(rated)), "human_rated": len(rated), "flagged": len(flagged),
            "note": "The hit rate is a live proxy (a clause with similarity above the threshold was found). It is not the same as "
                    "labelled retrieval accuracy; run evaluate.py for the test-set figures.",
        },
        "quality": {"reasons": reasons, "by_model": by_model, "model_answers": len(with_model)},
    }
