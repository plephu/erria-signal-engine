from fastapi.testclient import TestClient

import erria_signal.api as api_module
from erria_signal import config


def test_api_serves_pipeline_output(pipeline_db, monkeypatch):
    db_path, _ = pipeline_db
    monkeypatch.setattr(config, "DEFAULT_DB_PATH", db_path)

    client = TestClient(api_module.app)

    assert client.get("/health").json()["status"] == "ok"

    leads = client.get("/leads").json()
    assert len(leads) >= 3
    # ordered by score descending
    scores = [l["score"] for l in leads]
    assert scores == sorted(scores, reverse=True)

    detail = client.get(f"/leads/{leads[0]['id']}").json()
    assert detail["evidence"]

    assert client.get("/leads/LEAD-999").status_code == 404
    assert client.get("/stats").json()["documents"] == 6


def test_dashboard_served_at_root():
    client = TestClient(api_module.app)
    res = client.get("/")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert "Mermaid Maritime Signal Engine" in res.text
