"""End-to-end pipeline orchestrator.

Stages:
  1. ingest    — load & normalize all four sources
  2. extract   — LLM entity + buying-signal extraction per document
  3. resolve   — link mentions to the canonical registry (blocking + LLM)
  4. qualify   — join private signals with public market events per company;
                 LLM decides trigger, business unit and score
  5. persist   — everything (incl. LLM rationales) lands in SQLite for audit

Run it:  python -m erria_signal.pipeline --data data/samples --db erria.db
"""

from __future__ import annotations

import argparse
import logging
from collections import defaultdict
from pathlib import Path

from . import config
from .ingestion import load_crm, load_emails, load_market_data, load_transcripts
from .llm import LLMBackend, MockBackend, default_backend
from .models import CanonicalCompany, ExtractedSignal, MarketEvent, SourceDocument
from .resolution import EntityResolver, normalize_company_name
from .signals import extract_from_document, qualify_company
from .store import Store

log = logging.getLogger("erria_signal")


def _merge_registries(
    crm: list[CanonicalCompany], market: list[CanonicalCompany]
) -> list[CanonicalCompany]:
    """CRM entries win; market-registry entries that match an existing CRM
    company by normalized name become aliases instead of duplicates."""
    merged = {normalize_company_name(c.name): c for c in crm}
    for company in market:
        key = normalize_company_name(company.name)
        if key in merged:
            existing = merged[key]
            if company.name != existing.name and company.name not in existing.aliases:
                existing.aliases.append(company.name)
        else:
            merged[key] = company
    return list(merged.values())


def run_pipeline(
    data_dir: Path,
    db_path: Path | str,
    backend: LLMBackend | None = None,
) -> dict:
    backend = backend or default_backend()
    log.info("Backend: %s", backend.name)

    # 1. ingest ---------------------------------------------------------------
    documents: list[SourceDocument] = []
    documents += load_emails(data_dir / "emails_graph.json")
    documents += load_transcripts(data_dir / "transcripts.json")
    crm_companies = load_crm(
        data_dir / "crm_accounts.csv", data_dir / "crm_contacts.csv"
    )
    market_companies, vessels, market_events = load_market_data(
        data_dir / "market_companies.json", data_dir / "market_vessel_events.json"
    )
    registry = _merge_registries(crm_companies, market_companies)

    store = Store(db_path)
    store.reset()
    store.save_documents(documents)
    store.save_companies(registry)
    store.save_vessels(vessels)
    store.save_market_events(market_events)

    resolver = EntityResolver(backend, registry, vessels)

    # 2+3. extract & resolve ----------------------------------------------------
    # signals grouped by canonical company id
    company_signals: dict[str, list[tuple[str, ExtractedSignal]]] = defaultdict(list)

    for doc in documents:
        extraction = extract_from_document(doc, backend)
        resolved_ids: set[str] = set()

        # deterministic anchor: sender email domain
        if doc.sender:
            res = resolver.resolve_domain(doc.sender, doc.id)
            if res is not None:
                store.save_resolution(res)
                resolved_ids.add(res.canonical_company_id)

        for entity in extraction.entities:
            if entity.kind == "company":
                res = resolver.resolve_company(entity.name, doc.id)
            elif entity.kind == "vessel":
                maybe = resolver.resolve_vessel(entity.name, doc.id)
                if maybe is None:
                    continue
                res = maybe
            else:
                continue
            store.save_resolution(res)
            if res.verdict.value == "match" and res.canonical_company_id:
                resolved_ids.add(res.canonical_company_id)

        for signal in extraction.signals:
            store.save_signal(doc.id, signal)
            for company_id in resolved_ids:
                company_signals[company_id].append((doc.id, signal))

        log.info(
            "%s: %d signals, %d entity mentions, resolved to %s",
            doc.id, len(extraction.signals), len(extraction.entities),
            sorted(resolved_ids) or "nothing",
        )

    # resolve market-event operators to canonical companies
    company_events: dict[str, list[MarketEvent]] = defaultdict(list)
    for event in market_events:
        if not event.operator:
            continue
        res = resolver.resolve_company(event.operator, event.id)
        store.save_resolution(res)
        if res.verdict.value == "match" and res.canonical_company_id:
            company_events[res.canonical_company_id].append(event)

    # 4. qualify ---------------------------------------------------------------
    registry_by_id = {c.id: c for c in registry}
    leads = []
    lead_seq = 1
    for company_id in sorted(set(company_signals) | set(company_events)):
        company = registry_by_id.get(company_id)
        if company is None:
            continue
        signals = company_signals.get(company_id, [])
        if not signals:
            # Market activity alone is context, not a lead — skip companies
            # with no private buying signal (documented assumption A7).
            continue
        lead = qualify_company(
            company,
            signals,
            company_events.get(company_id, []),
            backend,
            lead_id=f"LEAD-{lead_seq:03d}",
        )
        if lead is not None:
            store.save_lead(lead)
            leads.append(lead)
            lead_seq += 1

    summary = {
        "backend": backend.name,
        "documents": len(documents),
        "companies": len(registry),
        "market_events": len(market_events),
        "leads": [
            {
                "id": l.id,
                "company": l.company_name,
                "business_unit": l.business_unit.value,
                "trigger": l.trigger_type,
                "score": l.score,
            }
            for l in sorted(leads, key=lambda x: x.score, reverse=True)
        ],
    }
    store.close()
    return summary


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Run the Mermaid Maritime signal pipeline")
    parser.add_argument("--data", type=Path, default=config.DEFAULT_DATA_DIR)
    parser.add_argument("--db", type=Path, default=config.DEFAULT_DB_PATH)
    parser.add_argument(
        "--mock", action="store_true",
        help="Force the offline mock backend even if ANTHROPIC_API_KEY is set",
    )
    args = parser.parse_args()

    backend = MockBackend() if args.mock else default_backend()
    summary = run_pipeline(args.data, args.db, backend)

    print(f"\nPipeline complete (backend: {summary['backend']})")
    print(f"  documents: {summary['documents']}, companies: {summary['companies']},"
          f" market events: {summary['market_events']}")
    print(f"  qualified leads: {len(summary['leads'])}")
    for lead in summary["leads"]:
        print(f"   - [{lead['score']:>3}] {lead['company']} -> {lead['business_unit']}"
              f" ({lead['trigger']})")
    print("\nInspect details: uvicorn erria_signal.api:app  ->  http://127.0.0.1:8000/docs")


if __name__ == "__main__":
    main()
