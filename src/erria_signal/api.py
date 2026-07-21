"""Read API over the pipeline output.

Start:  uvicorn erria_signal.api:app --reload
Docs:   http://127.0.0.1:8000/docs
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from . import config
from .store import Store

app = FastAPI(
    title="Mermaid Maritime Signal Engine (PoC)",
    description="Qualified top-of-funnel leads joined from group email, CRM, "
                "call transcripts and purchased maritime market data.",
    version="0.1.0",
)

_STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def dashboard() -> str:
    """Single-file demo dashboard (no build step; talks to the JSON API)."""
    return (_STATIC_DIR / "index.html").read_text(encoding="utf-8")


def _store() -> Store:
    db = Path(config.DEFAULT_DB_PATH)
    if not db.exists():
        raise HTTPException(
            status_code=409,
            detail="No pipeline output found. Run: python -m erria_signal.pipeline",
        )
    return Store(db)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": "0.1.0"}


@app.get("/leads")
def leads() -> list[dict]:
    store = _store()
    try:
        return store.leads()
    finally:
        store.close()


@app.get("/leads/{lead_id}")
def lead(lead_id: str) -> dict:
    store = _store()
    try:
        found = store.lead(lead_id)
        if found is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found")
        return found
    finally:
        store.close()


@app.get("/companies")
def companies() -> list[dict]:
    store = _store()
    try:
        return store.companies()
    finally:
        store.close()


@app.get("/signals")
def signals() -> list[dict]:
    store = _store()
    try:
        return store.signals()
    finally:
        store.close()


@app.get("/resolutions")
def resolutions() -> list[dict]:
    """Audit trail: every entity-resolution decision incl. LLM rationale."""
    store = _store()
    try:
        return store.resolutions()
    finally:
        store.close()


@app.get("/stats")
def stats() -> dict:
    store = _store()
    try:
        return store.counts()
    finally:
        store.close()
