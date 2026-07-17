"""SQLite persistence.

The PoC keeps the schema deliberately small: one table per pipeline artifact,
complex fields as JSON columns. In production this maps to Postgres with the
same logical model (see docs/SYSTEM_DESIGN.md).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .models import (
    CanonicalCompany,
    Lead,
    MarketEvent,
    Resolution,
    SourceDocument,
    VesselRecord,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    title TEXT,
    sender TEXT,
    occurred_at TEXT,
    body TEXT,
    metadata TEXT
);
CREATE TABLE IF NOT EXISTS companies (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    aliases TEXT,
    domains TEXT,
    country TEXT,
    crm_account_id TEXT,
    relationship TEXT,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS vessels (
    imo TEXT PRIMARY KEY,
    name TEXT,
    operator TEXT
);
CREATE TABLE IF NOT EXISTS market_events (
    id TEXT PRIMARY KEY,
    event_type TEXT,
    vessel_imo TEXT,
    vessel_name TEXT,
    operator TEXT,
    port TEXT,
    country TEXT,
    eta TEXT,
    details TEXT
);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL,
    signal_type TEXT NOT NULL,
    summary TEXT,
    quote TEXT,
    confidence REAL,
    entities TEXT
);
CREATE TABLE IF NOT EXISTS resolutions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mention TEXT,
    kind TEXT,
    document_id TEXT,
    canonical_company_id TEXT,
    verdict TEXT,
    confidence REAL,
    rationale TEXT,
    method TEXT
);
CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    company_id TEXT,
    company_name TEXT,
    business_unit TEXT,
    trigger_type TEXT,
    score INTEGER,
    summary TEXT,
    recommended_action TEXT,
    evidence TEXT
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def reset(self) -> None:
        for table in ("documents", "companies", "vessels", "market_events",
                      "signals", "resolutions", "leads"):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.commit()

    # -- writers -------------------------------------------------------------

    def save_documents(self, docs: list[SourceDocument]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO documents VALUES (?,?,?,?,?,?,?)",
            [
                (d.id, d.source_type.value, d.title, d.sender, d.occurred_at,
                 d.body, json.dumps(d.metadata))
                for d in docs
            ],
        )
        self.conn.commit()

    def save_companies(self, companies: list[CanonicalCompany]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO companies VALUES (?,?,?,?,?,?,?,?)",
            [
                (c.id, c.name, json.dumps(c.aliases), json.dumps(c.domains),
                 c.country, c.crm_account_id, c.relationship, c.notes)
                for c in companies
            ],
        )
        self.conn.commit()

    def save_vessels(self, vessels: list[VesselRecord]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO vessels VALUES (?,?,?)",
            [(v.imo, v.name, v.operator) for v in vessels],
        )
        self.conn.commit()

    def save_market_events(self, events: list[MarketEvent]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO market_events VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (e.id, e.event_type, e.vessel_imo, e.vessel_name, e.operator,
                 e.port, e.country, e.eta, e.details)
                for e in events
            ],
        )
        self.conn.commit()

    def save_signal(self, document_id: str, signal) -> None:
        self.conn.execute(
            "INSERT INTO signals (document_id, signal_type, summary, quote,"
            " confidence, entities) VALUES (?,?,?,?,?,?)",
            (
                document_id,
                signal.signal_type.value,
                signal.summary,
                signal.quote,
                signal.confidence,
                json.dumps([e.model_dump() for e in signal.entities]),
            ),
        )
        self.conn.commit()

    def save_resolution(self, r: Resolution) -> None:
        self.conn.execute(
            "INSERT INTO resolutions (mention, kind, document_id,"
            " canonical_company_id, verdict, confidence, rationale, method)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (r.mention, r.kind, r.document_id, r.canonical_company_id,
             r.verdict.value, r.confidence, r.rationale, r.method),
        )
        self.conn.commit()

    def save_lead(self, lead: Lead) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO leads VALUES (?,?,?,?,?,?,?,?,?)",
            (
                lead.id, lead.company_id, lead.company_name, lead.business_unit,
                lead.trigger_type, lead.score, lead.summary,
                lead.recommended_action,
                json.dumps([e.model_dump() for e in lead.evidence]),
            ),
        )
        self.conn.commit()

    # -- readers -------------------------------------------------------------

    def leads(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM leads ORDER BY score DESC"
        ).fetchall()
        return [dict(row) | {"evidence": json.loads(row["evidence"])} for row in rows]

    def lead(self, lead_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM leads WHERE id = ?", (lead_id,)
        ).fetchone()
        if row is None:
            return None
        return dict(row) | {"evidence": json.loads(row["evidence"])}

    def companies(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM companies ORDER BY name").fetchall()
        return [
            dict(row)
            | {"aliases": json.loads(row["aliases"]), "domains": json.loads(row["domains"])}
            for row in rows
        ]

    def signals(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM signals").fetchall()
        return [dict(row) | {"entities": json.loads(row["entities"])} for row in rows]

    def resolutions(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM resolutions").fetchall()]

    def counts(self) -> dict:
        out = {}
        for table in ("documents", "companies", "market_events", "signals",
                      "resolutions", "leads"):
            out[table] = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return out
