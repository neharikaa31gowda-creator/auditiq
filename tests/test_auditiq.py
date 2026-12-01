import io

import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import AuditTrail, Document, Finding, Transaction

HEADERS = {"X-API-Key": "test-key"}
client = TestClient(app)


@pytest.fixture(autouse=True)
def clean_db():
    db = SessionLocal()
    for model in (AuditTrail, Finding, Transaction, Document):
        db.query(model).delete()
    db.commit()
    db.close()
    yield


def _seed(count=120):
    r = client.post("/api/generate-synthetic", json={"count": count}, headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def _analyse():
    r = client.post("/api/analyze", headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_unauthorized_rejected():
    r = client.get("/api/stats")
    assert r.status_code == 401
    r = client.get("/api/stats", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


def test_csv_upload_validation():
    # Missing required column
    bad = "date,vendor,amount\n2025-01-01,Acme,100\n"
    r = client.post("/api/upload-csv", files={"file": ("bad.csv", io.BytesIO(bad.encode()), "text/csv")}, headers=HEADERS)
    assert r.status_code == 400
    # Non-CSV file
    r = client.post("/api/upload-csv", files={"file": ("x.txt", io.BytesIO(b"hi"), "text/plain")}, headers=HEADERS)
    assert r.status_code == 400
    # Valid CSV
    good = ("date,vendor,amount,category,department,description\n"
            + "\n".join(f"2025-01-{i+1:02d},Vendor{i},100.5,Software,Finance,item {i}" for i in range(12)))
    r = client.post("/api/upload-csv", files={"file": ("ok.csv", io.BytesIO(good.encode()), "text/csv")}, headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["inserted"] == 12


def test_anomaly_detection_creates_findings():
    seeded = _seed(200)
    out = _analyse()
    assert out["analyzed"] == seeded["inserted"]
    assert out["findings_created"] > 0
    r = client.get("/api/findings", headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["total"] == out["findings_created"]
    f = r.json()["findings"][0]
    assert f["risk_score"] >= 50
    assert f["reasons"], "findings must carry human-readable reasons"
    assert f["rule_citations"], "findings must carry rule citations"


def test_risk_scoring_range_and_aggregation():
    seeded = _seed(200)
    _analyse()
    r = client.get("/api/stats", headers=HEADERS)
    s = r.json()
    assert s["transactions"] == seeded["inserted"]
    assert s["findings"] > 0
    assert s["risk_by_department"], "risk must aggregate by department"
    for dept, agg in s["risk_by_department"].items():
        assert 0 <= agg["avg_risk"] <= 100
    assert sum(s["risk_distribution"].values()) == s["findings"]


def test_document_retrieval_citations():
    r = client.post("/api/documents/search", json={"query": "duplicate payments to the same vendor", "top_k": 3}, headers=HEADERS)
    assert r.status_code == 200
    cites = r.json()["citations"]
    assert cites, "search must return citations"
    assert cites[0]["rule_id"] == "SOX-02"
    assert "excerpt" in cites[0] and cites[0]["excerpt"]
    # Empty query is rejected
    r = client.post("/api/documents/search", json={"query": "   "}, headers=HEADERS)
    assert r.status_code == 400


def test_approval_workflow_transitions():
    _seed(200)
    _analyse()
    fid = client.get("/api/findings", headers=HEADERS).json()["findings"][0]["id"]
    # pending -> approved is valid
    r = client.post(f"/api/findings/{fid}/status", json={"status": "approved", "reviewer": "neharika"}, headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["status"] == "approved"
    # approved -> pending is NOT a valid transition
    r = client.post(f"/api/findings/{fid}/status", json={"status": "pending", "reviewer": "neharika"}, headers=HEADERS)
    assert r.status_code == 400
    # approved -> escalated is valid, and the trail records it
    r = client.post(f"/api/findings/{fid}/status", json={"status": "escalated", "reviewer": "neharika", "note": "needs senior review"}, headers=HEADERS)
    assert r.status_code == 200
    trail = client.get(f"/api/findings/{fid}/trail", headers=HEADERS).json()["trail"]
    assert len(trail) == 2
    assert trail[-1]["action"] == "approved -> escalated"
    assert trail[-1]["reviewer"] == "neharika"
    # Invalid status value
    r = client.post(f"/api/findings/{fid}/status", json={"status": "bogus"}, headers=HEADERS)
    assert r.status_code == 400
    # Unknown finding
    r = client.post("/api/findings/99999/status", json={"status": "approved"}, headers=HEADERS)
    assert r.status_code == 404


def test_report_generation():
    seeded = _seed(120)
    _analyse()
    r = client.get("/api/report", headers=HEADERS)
    assert r.status_code == 200
    rep = r.json()
    assert rep["summary"]["transactions"] == seeded["inserted"]
    assert rep["summary"]["findings"] > 0
    assert rep["top_findings"]
    assert "methodology" in rep and "disclaimer" in rep
    md = client.get("/api/report.md", headers=HEADERS)
    assert md.status_code == 200
    assert "# AuditIQ" in md.text
    assert "Synthetic" in md.text or "synthetic" in md.text


def test_error_handling():
    # Analyse with no data
    r = client.post("/api/analyze", headers=HEADERS)
    assert r.status_code == 400
    # Unknown finding
    r = client.get("/api/findings/99999", headers=HEADERS)
    assert r.status_code == 404
    # Generate with too few rows is rejected by validation (422)
    r = client.post("/api/generate-synthetic", json={"count": 1}, headers=HEADERS)
    assert r.status_code == 422
