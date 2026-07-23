"""Lead qualification: join private signals with public market events per
resolved company and let the LLM decide trigger, business unit and score."""

from __future__ import annotations

import json

from ..llm import TASK_QUALIFY, LLMBackend
from ..models import (
    BusinessUnit,
    CanonicalCompany,
    Evidence,
    ExtractedSignal,
    Lead,
    MarketEvent,
)

QUALIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "is_qualified": {"type": "boolean"},
        "trigger_type": {"type": "string"},
        "business_unit": {"type": "string", "enum": [b.value for b in BusinessUnit]},
        "score": {"type": "integer"},
        "summary": {"type": "string"},
        "recommended_action": {"type": "string"},
    },
    "required": [
        "is_qualified",
        "trigger_type",
        "business_unit",
        "score",
        "summary",
        "recommended_action",
    ],
    "additionalProperties": False,
}

QUALIFY_SYSTEM = """\
You qualify top-of-funnel leads for Mermaid Maritime, a Danish maritime group
in Vietnam.

Business units and what they sell:
- ECS (Container Services): container depot, storage, repair &
  maintenance (incl. reefer), container sales/leasing — Ho Chi Minh City.
- Mermaid Maritime Vietnam: ship management, crewing, marine services.
- Offshore (Offshore & Renewables): offshore support vessels, subsea and
  offshore-wind support, dry-docking and conversion project management.
  Prefer this unit when the need is a docked/converted vessel, an offshore
  or wind-farm project, or a specialist project scope rather than routine
  container or crewing work.

You receive, for one company: the relationship context from the CRM, the
buying signals extracted from private data (emails, calls), and public
market events (port calls, vessel acquisitions) joined via entity
resolution.

Decide:
- is_qualified: is this worth a salesperson's time now?
- business_unit: which unit should own the lead.
- trigger_type: short snake_case label for the primary trigger.
- score: 0-100. Weigh (a) explicitness of intent, (b) corroboration
  between private signal and public market activity, (c) existing
  relationship (a dormant customer asking for a quote outranks a cold
  prospect), (d) recency.
- summary: 2-3 sentences a salesperson reads first. Mention the evidence.
- recommended_action: one concrete next step.
"""


def qualify_company(
    company: CanonicalCompany,
    signals: list[tuple[str, ExtractedSignal]],   # (document_id, signal)
    events: list[MarketEvent],
    backend: LLMBackend,
    lead_id: str,
) -> Lead | None:
    if not signals and not events:
        return None

    payload = {
        "company": company.name,
        "relationship": company.relationship,
        "crm_notes": company.notes,
        "signals": [
            {
                "document_id": doc_id,
                "signal_type": s.signal_type.value,
                "summary": s.summary,
                "quote": s.quote,
                "confidence": s.confidence,
            }
            for doc_id, s in signals
        ],
        "market_events": [e.model_dump() for e in events],
    }
    user = (
        f"Company under review: {company.name}\n"
        f"CRM relationship: {company.relationship}\n"
        f"CRM notes: {company.notes or 'none'}\n\n"
        f"Private buying signals:\n{json.dumps(payload['signals'], indent=2)}\n\n"
        f"Public market events:\n{json.dumps(payload['market_events'], indent=2)}\n\n"
        "Qualify this company as a lead."
    )
    result = backend.run(TASK_QUALIFY, QUALIFY_SYSTEM, user, QUALIFY_SCHEMA, payload=payload)
    if not result.get("is_qualified"):
        return None

    evidence = [
        Evidence(source="market_data", reference=e.id,
                 detail=f"{e.event_type}: {e.vessel_name or ''} → {e.port or 'n/a'} (ETA {e.eta or 'n/a'})")
        for e in events
    ] + [
        Evidence(source="document", reference=doc_id,
                 detail=f"{s.signal_type.value}: \"{s.quote[:160]}\"")
        for doc_id, s in signals
    ]
    if company.crm_account_id:
        evidence.append(
            Evidence(
                source="crm",
                reference=company.crm_account_id,
                detail=f"relationship={company.relationship}; {company.notes or ''}".strip("; "),
            )
        )

    return Lead(
        id=lead_id,
        company_id=company.id,
        company_name=company.name,
        business_unit=result["business_unit"],
        trigger_type=result["trigger_type"],
        score=max(0, min(100, int(result["score"]))),
        summary=result["summary"],
        recommended_action=result["recommended_action"],
        evidence=evidence,
    )
