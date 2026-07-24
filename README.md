# Mermaid Maritime Signal Engine — Proof of Concept

An **AI-driven top-of-funnel sales engine** PoC for the Mermaid Maritime group: it joins
purchased maritime market data (vessels, companies, port calls) with the
group's private relationship data (Microsoft Graph email, CRM exports,
transcribed sales calls), detects buying triggers with Claude, and hands
scored, evidence-backed leads to the right business unit — **ECS** (container
services) or **Mermaid Maritime Vietnam** (ship management & crewing).

Design decisions and all documented assumptions live in
[docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md).

## What it demonstrates

| JD requirement | Where |
|---|---|
| Ingestion pipelines (Graph email, CRM, transcripts, market APIs) | `src/erria_signal/ingestion/` — fixtures mirror the real payload shapes |
| **LLM-first** extraction / classification / entity resolution | `src/erria_signal/llm.py`, `signals/`, `resolution/` — Claude with JSON-schema structured outputs is the primary decision-maker |
| The core challenge: entity resolution (public ↔ private data) | `resolution/blocking.py` (cheap candidate generation) + `resolution/resolver.py` (LLM adjudication with persisted rationales) |
| Buying-trigger detection & qualified leads | `signals/qualifier.py` — joins private signals with public market events per resolved company |
| Documents as it builds / auditability | Every LLM decision (verdict, confidence, rationale) is persisted to SQLite and served at `/resolutions` |

## Quickstart

Requires Python 3.11+.

```powershell
pip install -e ".[dev]"

# Offline demo — deterministic mock backend, no credentials needed
python -m erria_signal.pipeline --mock

# LLM mode — Claude does extraction, resolution and qualification
$env:ANTHROPIC_API_KEY = "sk-ant-..."
python -m erria_signal.pipeline

# Browse the results
uvicorn erria_signal.api:app
# -> http://127.0.0.1:8000/       demo dashboard (leads, ER audit trail, signals)
# -> http://127.0.0.1:8000/docs   raw JSON API (/leads, /resolutions, /signals, /stats)

# Tests (26, run fully offline)
python -m pytest -q
```

Expected mock output:

```
qualified leads: 4
 - [100] Baltic Bridge Shipping A/S -> ECS (inbound_rfq)
 - [ 95] Song Hong Container Lines -> ECS (inbound_rfq)
 - [ 90] Meridian Bulk Carriers Pte Ltd -> Mermaid (crewing_and_ship_management_demand)
 - [ 55] Nordfjord Offshore A/S -> Offshore (dry_docking_project)
```

## How the demo scenario works

The sample data contains four deliberately messy, realistic threads:

1. **Baltic Bridge Shipping** — appears as `Baltic Bridge Shipping A/S` (CRM),
   `Baltic Bridge Shipping` (email signature), `BalticBridge Shipping`
   (call transcript) and as the operator of `MV Nordic Hav` (IMO 9412345) in
   the purchased market feed. Entity resolution unifies all four; the lead
   combines a route-expansion email, depot dissatisfaction, an RFQ on a call,
   and a scheduled Cat Lai port call.
2. **Song Hong Container Lines** — a dormant CRM account whose ops manager
   emails an RFQ for reefer repair. Resolved deterministically via the sender
   domain; scored up because of the prior relationship (reactivation lead).
3. **Meridian Bulk Carriers** — not in the CRM at all. Known only from the
   market-data registry; a call transcript reveals a crewing pain point that
   corroborates the vessel-acquisition event → routed to **Mermaid**.
4. **Nordfjord Offshore** — emails a `dry-docking` and `special survey`
   request for `MV Fjord Star`. Resolved via sender domain; the new
   `dry_docking_plan` signal routes it to the **Offshore** business unit —
   a worked example of extending the pipeline with a new signal type and a
   third business unit at once (see the `BusinessUnit` enum in `models.py`).

Negative cases: a newsletter email produces no signals, and a company with a
port call but **no** private signal (Pacific Star) is deliberately not a lead.

Entity-resolution edge case: the market feed also contains two distinct
look-alike companies — `Pacific Star Maritime Co` (KR) and `Pacific Star
Shipping Pte Ltd` (SG). A port-call event whose operator the feed reports as
the bare, unqualified `Pacific Star` cannot be safely attributed to either;
it resolves to **`uncertain`** (blocking shortlists both, adjudication
refuses to guess) and is routed to human review rather than merged — visible
at `/resolutions`. The two full names resolve deterministically and apart.

## Architecture (PoC)

```
 Microsoft Graph JSON ─┐
 CRM export CSV ───────┤  ingestion   ┌──────────────┐
 Call transcripts ─────┼────────────► │  normalize    │
 Market data feed ─────┘              └──────┬───────┘
                                             ▼
                        Claude: extract entities + buying signals
                                             ▼
                 Entity resolution: blocking → Claude adjudication
                    (exact domain / IMO paths skip the LLM)
                                             ▼
                 Claude: qualify per company (signals ⨝ market events)
                                             ▼
                        SQLite (full audit trail) → FastAPI
```

Two interchangeable LLM backends implement the same interface:
`ClaudeBackend` (production; structured outputs, refusal/stop-reason
handling) and `MockBackend` (regex/similarity heuristics so the pipeline runs
offline in CI). The mock exists for plumbing, not accuracy — see
[docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md) §4.

## Project layout

```
src/erria_signal/
  ingestion/       # per-source loaders (Graph email, CRM, transcripts, market)
  resolution/      # blocking + LLM adjudication
  signals/         # LLM extraction + lead qualification
  llm.py           # Claude backend + offline mock behind one interface
  pipeline.py      # orchestrator + CLI
  store.py         # SQLite persistence (audit trail included)
  api.py           # FastAPI read API + demo dashboard
  static/          # single-file dashboard (vanilla HTML/JS, no build step)
data/samples/      # realistic fixtures shaped like the real payloads
docs/SYSTEM_DESIGN.md
tests/             # 26 offline tests
```
