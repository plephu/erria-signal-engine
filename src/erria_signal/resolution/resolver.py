"""Entity resolution: link extracted mentions to the canonical registry.

Resolution order (cheapest certainty first):

1. **Exact email-domain match** — inbound sender domain equals a registry
   domain. Deterministic; no LLM call.
2. **Exact IMO match** — vessel mentions resolve through the vessel registry
   to the operator company. Deterministic.
3. **Exact normalized-name match** — names identical after suffix stripping.
4. **LLM adjudication** — everything else goes to Claude with the blocked
   candidate shortlist. The model decides match / no_match / uncertain with a
   confidence and a written rationale that is persisted for auditability.
"""

from __future__ import annotations

import json
from typing import Optional

from ..llm import TASK_RESOLVE, LLMBackend
from ..models import (
    CanonicalCompany,
    MatchVerdict,
    Resolution,
    VesselRecord,
)
from .blocking import candidates_for, normalize_company_name

RESOLVE_SCHEMA = {
    "type": "object",
    "properties": {
        "canonical_company_id": {"type": ["string", "null"]},
        "verdict": {"type": "string", "enum": ["match", "no_match", "uncertain"]},
        "confidence": {"type": "number"},
        "rationale": {"type": "string"},
    },
    "required": ["canonical_company_id", "verdict", "confidence", "rationale"],
    "additionalProperties": False,
}

RESOLVE_SYSTEM = """\
You are the entity-resolution adjudicator for Mermaid Maritime, a Danish maritime group.
You decide whether a company mention extracted from an email, CRM record or
call transcript refers to one of the candidate companies from the canonical
registry.

Rules:
- Maritime company names vary by legal suffix (A/S, Pte Ltd, JSC), spacing,
  abbreviation and transliteration. Treat these as cosmetic.
- Different companies can share generic words ("Pacific", "Ocean", "Lines").
  A shared generic token alone is NOT a match.
- Prefer "uncertain" over guessing when evidence is thin. An "uncertain"
  verdict is routed to human review; a wrong "match" pollutes the graph.
- Return the candidate id exactly as given, or null.
"""


class EntityResolver:
    def __init__(self, backend: LLMBackend, registry: list[CanonicalCompany],
                 vessels: list[VesselRecord]):
        self.backend = backend
        self.registry = registry
        self._by_domain = {
            d.lower(): c for c in registry for d in c.domains
        }
        self._by_norm_name: dict[str, CanonicalCompany] = {}
        for company in registry:
            for name in [company.name, *company.aliases]:
                self._by_norm_name.setdefault(normalize_company_name(name), company)
        self._vessel_by_imo = {v.imo: v for v in vessels}
        self._vessel_by_norm_name = {
            normalize_company_name(v.name): v for v in vessels
        }
        self._cache: dict[str, Resolution] = {}

    # -- deterministic paths -------------------------------------------------

    def resolve_domain(self, email_address: str, document_id: str) -> Optional[Resolution]:
        domain = email_address.split("@", 1)[-1].lower()
        company = self._by_domain.get(domain)
        if company is None:
            return None
        return Resolution(
            mention=email_address,
            kind="company",
            document_id=document_id,
            canonical_company_id=company.id,
            verdict=MatchVerdict.MATCH,
            confidence=0.99,
            rationale=f"Sender domain '{domain}' registered to {company.name}",
            method="exact_domain",
        )

    def resolve_vessel(self, mention: str, document_id: str) -> Optional[Resolution]:
        vessel = self._vessel_by_imo.get(mention) or self._vessel_by_norm_name.get(
            normalize_company_name(mention)
        )
        if vessel is None:
            return None
        operator = self._resolve_company_mention(vessel.operator, document_id)
        if operator.canonical_company_id is None:
            return None
        return Resolution(
            mention=mention,
            kind="vessel",
            document_id=document_id,
            canonical_company_id=operator.canonical_company_id,
            verdict=MatchVerdict.MATCH,
            confidence=min(0.97, operator.confidence),
            rationale=(
                f"Vessel '{vessel.name}' (IMO {vessel.imo}) operated by "
                f"{vessel.operator}; {operator.rationale}"
            ),
            method="exact_imo",
        )

    # -- main entry ------------------------------------------------------------

    def resolve_company(self, mention: str, document_id: str) -> Resolution:
        cache_key = normalize_company_name(mention)
        if cache_key in self._cache:
            cached = self._cache[cache_key]
            return cached.model_copy(update={"mention": mention, "document_id": document_id})
        resolution = self._resolve_company_mention(mention, document_id)
        self._cache[cache_key] = resolution
        return resolution

    def _resolve_company_mention(self, mention: str, document_id: str) -> Resolution:
        norm = normalize_company_name(mention)
        exact = self._by_norm_name.get(norm)
        if exact is not None:
            return Resolution(
                mention=mention,
                kind="company",
                document_id=document_id,
                canonical_company_id=exact.id,
                verdict=MatchVerdict.MATCH,
                confidence=0.98,
                rationale=f"Normalized name equals registry entry '{exact.name}'",
                method="exact_normalized",
            )

        candidates = candidates_for(mention, self.registry)
        if not candidates:
            return Resolution(
                mention=mention,
                kind="company",
                document_id=document_id,
                canonical_company_id=None,
                verdict=MatchVerdict.NO_MATCH,
                confidence=0.9,
                rationale="No blocking candidate above similarity floor",
                method="blocking",
            )

        payload = {
            "mention": mention,
            "mention_normalized": norm,
            "candidates": [
                {
                    "id": c.id,
                    "name": c.name,
                    "name_normalized": normalize_company_name(c.name),
                    "aliases": c.aliases,
                    "country": c.country,
                    "blocking_similarity": round(score, 2),
                }
                for c, score in candidates
            ],
        }
        user = (
            "Company mention to resolve:\n"
            f"  mention: {mention}\n\n"
            "Candidate registry entries:\n"
            f"{json.dumps(payload['candidates'], indent=2)}\n\n"
            "Decide whether the mention refers to one of the candidates."
        )
        result = self.backend.run(
            TASK_RESOLVE, RESOLVE_SYSTEM, user, RESOLVE_SCHEMA, payload=payload
        )
        return Resolution(
            mention=mention,
            kind="company",
            document_id=document_id,
            canonical_company_id=result.get("canonical_company_id"),
            verdict=MatchVerdict(result["verdict"]),
            confidence=max(0.0, min(1.0, float(result["confidence"]))),
            rationale=result["rationale"],
            method="llm" if self.backend.name == "claude" else "mock",
        )
