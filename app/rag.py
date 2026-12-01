"""TF-IDF retrieval over the local compliance rulebook + uploaded documents.

No external model or API. Rules in data/compliance_rules.json are
ILLUSTRATIVE — they are not legal advice and do not represent any real
firm's audit methodology.
"""
import json
import os

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

RULES_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "compliance_rules.json")


def load_rules() -> list[dict]:
    with open(RULES_PATH, encoding="utf-8") as f:
        return json.load(f)


def search_rules(query: str, documents: list[dict] | None = None, top_k: int = 3) -> list[dict]:
    """Return top-k citations: {rule_id, title, excerpt, score}."""
    if not query or not query.strip():
        return []
    rules = load_rules()
    corpus = [f"{r['title']} {r['text']}" for r in rules]
    labels = [{"rule_id": r["id"], "title": r["title"], "excerpt": r["text"][:280]} for r in rules]
    for doc in documents or []:
        corpus.append(doc.get("content", "")[:4000])
        labels.append({"rule_id": f"DOC-{doc.get('id', '?')}",
                       "title": doc.get("filename", "Uploaded document"),
                       "excerpt": (doc.get("content", "")[:280])})
    if not corpus:
        return []
    vectorizer = TfidfVectorizer(stop_words="english")
    try:
        matrix = vectorizer.fit_transform(corpus)
        q = vectorizer.transform([query])
    except ValueError:
        return []
    sims = cosine_similarity(q, matrix)[0]
    ranked = sorted(range(len(corpus)), key=lambda i: sims[i], reverse=True)[:top_k]
    out = []
    for i in ranked:
        if sims[i] <= 0:
            continue
        out.append({**labels[i], "score": round(float(sims[i]), 3)})
    return out
