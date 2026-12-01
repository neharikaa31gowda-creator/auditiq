import io
import json
import os
from collections import Counter, defaultdict
from datetime import datetime

import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import ml, rag
from app.auth import require_api_key
from app.database import get_db, init_db
from app.models import AuditTrail, Document, Finding, Transaction
from app.synthetic import generate as generate_synthetic

init_db()

app = FastAPI(
    title="AuditIQ",
    description="AI-powered enterprise audit and compliance platform. "
                "Local, explainable ML on synthetic data — not a certified audit tool.",
    version="0.1.0",
)
STATIC_DIR = os.path.join(os.path.dirname(__file__), "..", "static")
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

REQUIRED_COLUMNS = ["date", "vendor", "amount", "category", "department", "description"]
ALLOWED_STATUSES = {"pending", "approved", "rejected", "escalated"}
ALLOWED_TRANSITIONS = {
    "pending": {"approved", "rejected", "escalated"},
    "approved": {"escalated"},
    "rejected": {"escalated", "pending"},
    "escalated": {"approved", "rejected", "pending"},
}


class GenerateRequest(BaseModel):
    count: int = Field(default=2000, ge=10, le=5000)


class StatusChange(BaseModel):
    status: str
    reviewer: str = "auditor"
    note: str = ""


class SearchRequest(BaseModel):
    query: str
    top_k: int = Field(default=3, ge=1, le=5)


def _row_dict(t: Transaction) -> dict:
    return {"id": t.id, "date": t.date, "vendor": t.vendor, "amount": t.amount,
            "category": t.category, "department": t.department, "description": t.description}


def _finding_dict(f: Finding, txn: Transaction | None = None) -> dict:
    return {"id": f.id, "transaction_id": f.transaction_id,
            "vendor": txn.vendor if txn else None,
            "amount": txn.amount if txn else None,
            "date": txn.date if txn else None,
            "category": txn.category if txn else None,
            "department": txn.department if txn else None,
            "title": f.title, "risk_score": f.risk_score,
            "anomaly_score": f.anomaly_score,
            "reasons": json.loads(f.reasons or "[]"),
            "rule_citations": json.loads(f.rule_citations or "[]"),
            "status": f.status, "reviewer": f.reviewer,
            "created_at": f.created_at.isoformat() if f.created_at else None}


def _insert_rows(db: Session, rows: list[dict]) -> int:
    for r in rows:
        db.add(Transaction(date=str(r["date"]), vendor=str(r["vendor"]),
                           amount=float(r["amount"]), category=str(r["category"]),
                           department=str(r["department"]),
                           description=str(r.get("description", ""))))
    db.commit()
    return len(rows)


@app.get("/health")
def health(db: Session = Depends(get_db)):
    return {"status": "ok", "service": "auditiq", "version": "0.1.0",
            "transactions": db.query(Transaction).count(),
            "findings": db.query(Finding).count()}


@app.get("/")
def index():
    path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(path):
        return FileResponse(path)
    return {"service": "auditiq", "docs": "/docs"}


@app.get("/api/stats", dependencies=[Depends(require_api_key)])
def stats(db: Session = Depends(get_db)):
    txns = db.query(Transaction).all()
    findings = db.query(Finding).all()
    by_dept: dict[str, dict] = {}
    for f in findings:
        t = db.query(Transaction).filter(Transaction.id == f.transaction_id).first()
        dept = t.department if t else "Unknown"
        d = by_dept.setdefault(dept, {"findings": 0, "high_risk": 0, "total_risk": 0.0})
        d["findings"] += 1
        d["total_risk"] += f.risk_score
        if f.risk_score >= 70:
            d["high_risk"] += 1
    for d in by_dept.values():
        d["avg_risk"] = round(d["total_risk"] / d["findings"], 1) if d["findings"] else 0
        del d["total_risk"]
    buckets = {"0-29": 0, "30-49": 0, "50-69": 0, "70-100": 0}
    for f in findings:
        if f.risk_score < 30:
            buckets["0-29"] += 1
        elif f.risk_score < 50:
            buckets["30-49"] += 1
        elif f.risk_score < 70:
            buckets["50-69"] += 1
        else:
            buckets["70-100"] += 1
    return {"transactions": len(txns),
            "total_amount": round(sum(t.amount for t in txns), 2),
            "findings": len(findings),
            "high_risk": sum(1 for f in findings if f.risk_score >= 70),
            "findings_by_status": dict(Counter(f.status for f in findings)),
            "risk_by_department": by_dept,
            "risk_distribution": buckets}


@app.post("/api/upload-csv", dependencies=[Depends(require_api_key)])
async def upload_csv(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only .csv files are accepted")
    raw = await file.read()
    try:
        df = pd.read_csv(io.BytesIO(raw))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not parse CSV: {e}")
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing required columns: {missing}")
    if df.empty:
        raise HTTPException(status_code=400, detail="CSV contains no rows")
    rows, errors = [], []
    for i, rec in df.iterrows():
        try:
            amount = float(rec["amount"])
            if amount <= 0:
                raise ValueError("amount must be positive")
            pd.to_datetime(str(rec["date"]))
            rows.append({"date": str(rec["date"]), "vendor": str(rec["vendor"]),
                         "amount": amount, "category": str(rec["category"]),
                         "department": str(rec["department"]),
                         "description": str(rec.get("description", ""))})
        except Exception as e:
            errors.append(f"row {i}: {e}")
    if not rows:
        raise HTTPException(status_code=400, detail=f"No valid rows. Errors: {errors[:5]}")
    _insert_rows(db, rows)
    return {"inserted": len(rows), "skipped": len(errors), "errors": errors[:10]}


@app.post("/api/generate-synthetic", dependencies=[Depends(require_api_key)])
def generate(req: GenerateRequest, db: Session = Depends(get_db)):
    rows = generate_synthetic(count=req.count)
    _insert_rows(db, rows)
    return {"inserted": len(rows), "source": "synthetic",
            "note": "Synthetic data only — labelled anomalies were injected for evaluation."}


@app.get("/api/transactions", dependencies=[Depends(require_api_key)])
def list_transactions(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                      department: str | None = None, db: Session = Depends(get_db)):
    q = db.query(Transaction)
    if department:
        q = q.filter(Transaction.department == department)
    total = q.count()
    return {"total": total, "transactions": [_row_dict(t) for t in q.offset(offset).limit(limit).all()]}


@app.post("/api/analyze", dependencies=[Depends(require_api_key)])
def analyze(db: Session = Depends(get_db)):
    txns = db.query(Transaction).order_by(Transaction.id).all()
    if len(txns) < 10:
        raise HTTPException(status_code=400, detail="Need at least 10 transactions before analysis — upload a CSV or generate synthetic data")
    rows = [_row_dict(t) for t in txns]
    try:
        results = ml.analyse_transactions(rows)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    docs = [{"id": d.id, "filename": d.filename, "content": d.content} for d in db.query(Document).all()]
    # Replace previous findings so re-analysis is deterministic.
    db.query(AuditTrail).delete()
    db.query(Finding).delete()
    db.commit()
    created = 0
    for txn, res in zip(txns, results):
        if res["risk_score"] < 50:
            continue
        query = f"{txn.category} {txn.vendor} amount {txn.amount} {txn.description}"
        citations = rag.search_rules(query, documents=docs, top_k=2)
        title = "High-risk transaction" if res["risk_score"] >= 70 else "Transaction flagged for review"
        f = Finding(transaction_id=txn.id, title=title, risk_score=res["risk_score"],
                    anomaly_score=res["anomaly_score"], reasons=json.dumps(res["reasons"]),
                    rule_citations=json.dumps(citations), status="pending")
        db.add(f)
        created += 1
    db.commit()
    return {"analyzed": len(txns), "findings_created": created,
            "high_risk": sum(1 for r in results if r["risk_score"] >= 70)}


@app.get("/api/findings", dependencies=[Depends(require_api_key)])
def list_findings(status: str | None = None, department: str | None = None,
                  min_risk: float = Query(0, ge=0, le=100), limit: int = Query(100, ge=1, le=500),
                  db: Session = Depends(get_db)):
    findings = db.query(Finding).order_by(Finding.risk_score.desc()).all()
    out = []
    for f in findings:
        txn = db.query(Transaction).filter(Transaction.id == f.transaction_id).first()
        if status and f.status != status:
            continue
        if department and (not txn or txn.department != department):
            continue
        if f.risk_score < min_risk:
            continue
        out.append(_finding_dict(f, txn))
    return {"total": len(out), "findings": out[:limit]}


@app.get("/api/findings/{finding_id}", dependencies=[Depends(require_api_key)])
def get_finding(finding_id: int, db: Session = Depends(get_db)):
    f = db.query(Finding).filter(Finding.id == finding_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="Finding not found")
    txn = db.query(Transaction).filter(Transaction.id == f.transaction_id).first()
    return _finding_dict(f, txn)


@app.post("/api/findings/{finding_id}/status", dependencies=[Depends(require_api_key)])
def change_status(finding_id: int, body: StatusChange, db: Session = Depends(get_db)):
    if body.status not in ALLOWED_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status '{body.status}'. Allowed: {sorted(ALLOWED_STATUSES)}")
    f = db.query(Finding).filter(Finding.id == finding_id).first()
    if not f:
        raise HTTPException(status_code=404, detail="Finding not found")
    if body.status not in ALLOWED_TRANSITIONS.get(f.status, set()) and body.status != f.status:
        raise HTTPException(status_code=400, detail=f"Cannot move finding from '{f.status}' to '{body.status}'")
    old = f.status
    f.status = body.status
    f.reviewer = body.reviewer
    f.updated_at = datetime.utcnow()
    db.add(AuditTrail(finding_id=f.id, action=f"{old} -> {body.status}",
                      reviewer=body.reviewer, note=body.note))
    db.commit()
    return {"id": f.id, "status": f.status, "previous_status": old, "reviewer": f.reviewer}


@app.get("/api/findings/{finding_id}/trail", dependencies=[Depends(require_api_key)])
def get_trail(finding_id: int, db: Session = Depends(get_db)):
    if not db.query(Finding).filter(Finding.id == finding_id).first():
        raise HTTPException(status_code=404, detail="Finding not found")
    trail = db.query(AuditTrail).filter(AuditTrail.finding_id == finding_id).order_by(AuditTrail.id).all()
    return {"finding_id": finding_id, "trail": [
        {"action": t.action, "reviewer": t.reviewer, "note": t.note,
         "created_at": t.created_at.isoformat() if t.created_at else None} for t in trail]}


@app.post("/api/documents/upload", dependencies=[Depends(require_api_key)])
async def upload_document(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.filename or not file.filename.lower().endswith((".txt", ".md", ".csv")):
        raise HTTPException(status_code=400, detail="Only .txt, .md and .csv documents are accepted")
    raw = await file.read()
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="Document must be UTF-8 text")
    if not content.strip():
        raise HTTPException(status_code=400, detail="Document is empty")
    doc = Document(filename=file.filename, content=content)
    db.add(doc)
    db.commit()
    return {"id": doc.id, "filename": doc.filename, "chars": len(content)}


@app.get("/api/documents", dependencies=[Depends(require_api_key)])
def list_documents(db: Session = Depends(get_db)):
    docs = db.query(Document).order_by(Document.id).all()
    return {"documents": [{"id": d.id, "filename": d.filename, "chars": len(d.content)} for d in docs]}


@app.post("/api/documents/search", dependencies=[Depends(require_api_key)])
def search_documents(body: SearchRequest, db: Session = Depends(get_db)):
    if not body.query.strip():
        raise HTTPException(status_code=400, detail="Query must not be empty")
    docs = [{"id": d.id, "filename": d.filename, "content": d.content} for d in db.query(Document).all()]
    citations = rag.search_rules(body.query, documents=docs, top_k=body.top_k)
    return {"query": body.query, "citations": citations}


def _build_report(db: Session) -> dict:
    txns = db.query(Transaction).all()
    findings = db.query(Finding).order_by(Finding.risk_score.desc()).all()
    by_dept: dict[str, int] = defaultdict(int)
    by_status: dict[str, int] = defaultdict(int)
    for f in findings:
        txn = db.query(Transaction).filter(Transaction.id == f.transaction_id).first()
        by_dept[txn.department if txn else "Unknown"] += 1
        by_status[f.status] += 1
    top = []
    for f in findings[:10]:
        txn = db.query(Transaction).filter(Transaction.id == f.transaction_id).first()
        top.append({**_finding_dict(f, txn)})
    return {"generated_at": datetime.utcnow().isoformat() + "Z",
            "methodology": "IsolationForest (scikit-learn, contamination=0.08) on amount, "
                           "category, department and posting-date features, plus transparent "
                           "rule-based boosts (amount z-score, duplicate, round amount, rare "
                           "vendor, weekend). TF-IDF retrieval over an illustrative local "
                           "compliance rulebook provides citations.",
            "disclaimer": "Synthetic / illustrative data only. This report is not a certified "
                          "audit opinion and the rules are illustrative, not legal advice.",
            "summary": {"transactions": len(txns),
                        "total_amount": round(sum(t.amount for t in txns), 2),
                        "findings": len(findings),
                        "high_risk": sum(1 for f in findings if f.risk_score >= 70),
                        "by_status": dict(by_status),
                        "by_department": dict(by_dept)},
            "top_findings": top}


@app.get("/api/report", dependencies=[Depends(require_api_key)])
def get_report(db: Session = Depends(get_db)):
    return _build_report(db)


@app.get("/api/report.md", dependencies=[Depends(require_api_key)])
def get_report_md(db: Session = Depends(get_db)):
    r = _build_report(db)
    s = r["summary"]
    lines = ["# AuditIQ — Audit Report", "", f"Generated: {r['generated_at']}", "",
             "## Summary",
             f"- Transactions analysed: {s['transactions']}",
             f"- Total amount: ${s['total_amount']:,.2f}",
             f"- Findings: {s['findings']} (high risk >= 70: {s['high_risk']})",
             f"- By status: {s['by_status']}",
             f"- By department: {s['by_department']}", "",
             "## Methodology", r["methodology"], "",
             "## Top findings"]
    for f in r["top_findings"]:
        lines.append(f"- **#{f['id']}** {f['title']} — {f['vendor']} ${f['amount']:,.2f} "
                     f"({f['department']}), risk {f['risk_score']}/100, status {f['status']}")
        for reason in f["reasons"]:
            lines.append(f"  - {reason}")
        for c in f["rule_citations"]:
            lines.append(f"  - Citation: {c['rule_id']} — {c['excerpt'][:160]}")
    lines += ["", "## Disclaimer", r["disclaimer"]]
    return PlainTextResponse("\n".join(lines), media_type="text/markdown")


@app.post("/api/reset", dependencies=[Depends(require_api_key)])
def reset(db: Session = Depends(get_db)):
    db.query(AuditTrail).delete()
    db.query(Finding).delete()
    db.query(Transaction).delete()
    db.query(Document).delete()
    db.commit()
    return {"reset": True}
