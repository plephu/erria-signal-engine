"""Domain models shared across the pipeline.

Everything the pipeline produces is a Pydantic model so that stage
boundaries are typed and serializable (SQLite JSON columns, API responses).
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------
# Ingested inputs
# --------------------------------------------------------------------------

class SourceType(str, Enum):
    EMAIL = "email"
    TRANSCRIPT = "transcript"
    CRM_NOTE = "crm_note"


class SourceDocument(BaseModel):
    """A normalized unstructured document from any internal source."""

    id: str
    source_type: SourceType
    title: str
    body: str
    sender: Optional[str] = None          # email address or speaker handle
    participants: list[str] = Field(default_factory=list)
    occurred_at: str                      # ISO 8601
    metadata: dict = Field(default_factory=dict)


class CanonicalCompany(BaseModel):
    """One entry in the canonical company registry.

    Seeded from the CRM export and the purchased market-data company
    registry; grows as entity resolution confirms new organizations.
    """

    id: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    country: Optional[str] = None
    crm_account_id: Optional[str] = None
    # Relationship strength drives lead scoring:
    # active_customer | dormant | prospect | none
    relationship: str = "none"
    notes: Optional[str] = None


class VesselRecord(BaseModel):
    imo: str
    name: str
    operator: str                         # operator company name as reported
    vessel_type: Optional[str] = None
    flag: Optional[str] = None


class MarketEvent(BaseModel):
    """A buying-relevant event from the purchased maritime data feed."""

    id: str
    event_type: str                       # port_call_scheduled | vessel_acquired | ...
    vessel_imo: Optional[str] = None
    vessel_name: Optional[str] = None
    operator: Optional[str] = None
    port: Optional[str] = None
    country: Optional[str] = None
    eta: Optional[str] = None
    details: Optional[str] = None


# --------------------------------------------------------------------------
# LLM extraction output
# --------------------------------------------------------------------------

class SignalType(str, Enum):
    RFQ_INTENT = "rfq_intent"
    SERVICE_NEED = "service_need"
    CAPACITY_CONSTRAINT = "capacity_constraint"
    CREWING_NEED = "crewing_need"
    ROUTE_EXPANSION = "route_expansion"
    DISSATISFACTION_WITH_INCUMBENT = "dissatisfaction_with_incumbent"
    DRY_DOCKING_PLAN = "dry_docking_plan"


class BusinessUnit(str, Enum):
    """Lead destinations (A5). Adding a unit = one member + one prompt block."""

    ECS = "ECS"
    MERMAID = "Mermaid"
    OFFSHORE = "Offshore"


class ExtractedEntity(BaseModel):
    kind: str                             # company | vessel | person
    name: str


class ExtractedSignal(BaseModel):
    signal_type: SignalType
    summary: str
    quote: str                            # verbatim evidence from the source
    confidence: float = Field(ge=0.0, le=1.0)
    entities: list[ExtractedEntity] = Field(default_factory=list)


class ExtractionResult(BaseModel):
    document_id: str
    entities: list[ExtractedEntity] = Field(default_factory=list)
    signals: list[ExtractedSignal] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Entity resolution output
# --------------------------------------------------------------------------

class MatchVerdict(str, Enum):
    MATCH = "match"
    NO_MATCH = "no_match"
    UNCERTAIN = "uncertain"


class Resolution(BaseModel):
    """Decision linking one extracted mention to the canonical registry."""

    mention: str
    kind: str                             # company | vessel
    document_id: Optional[str] = None
    canonical_company_id: Optional[str] = None
    verdict: MatchVerdict
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    method: str                           # exact_domain | exact_imo | exact_normalized | llm | mock


# --------------------------------------------------------------------------
# Lead output
# --------------------------------------------------------------------------

class Evidence(BaseModel):
    source: str                           # email | transcript | market_data | crm
    reference: str                        # document id / event id / account id
    detail: str


class Lead(BaseModel):
    id: str
    company_id: str
    company_name: str
    business_unit: BusinessUnit
    trigger_type: str
    score: int = Field(ge=0, le=100)
    summary: str
    recommended_action: str
    evidence: list[Evidence] = Field(default_factory=list)
