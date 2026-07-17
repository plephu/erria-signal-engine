"""Purchased maritime market data ingestion.

Simulates an external provider feed (company registry + vessel events).
The event stream is where public buying signal originates: scheduled port
calls into Vietnamese ports, vessel acquisitions, route changes.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..models import CanonicalCompany, MarketEvent, VesselRecord


def load_market_data(
    companies_path: Path, events_path: Path
) -> tuple[list[CanonicalCompany], list[VesselRecord], list[MarketEvent]]:
    raw_companies = json.loads(companies_path.read_text(encoding="utf-8"))
    companies = [
        CanonicalCompany(
            id=f"CMP-{c['company_id']}",
            name=c["name"],
            country=c.get("country"),
            relationship="none",
            notes=f"Market registry entry; fleet size {c.get('fleet_size', '?')}",
        )
        for c in raw_companies
    ]

    raw_events = json.loads(events_path.read_text(encoding="utf-8"))
    events = [MarketEvent(id=e["event_id"], **{k: v for k, v in e.items() if k != "event_id"}) for e in raw_events]

    vessels: dict[str, VesselRecord] = {}
    for e in events:
        if e.vessel_imo and e.vessel_name and e.operator:
            vessels.setdefault(
                e.vessel_imo,
                VesselRecord(imo=e.vessel_imo, name=e.vessel_name, operator=e.operator),
            )
    return companies, list(vessels.values()), events
