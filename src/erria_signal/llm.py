"""LLM backends.

The pipeline is LLM-first: extraction, entity-resolution adjudication and
lead qualification are all Claude tasks with JSON-schema-constrained output.

Two backends implement the same interface:

* ``ClaudeBackend`` — production path. Calls the Anthropic Messages API with
  structured outputs (``output_config.format``) so every response is valid
  JSON matching the task schema.
* ``MockBackend`` — deterministic offline stand-in so the PoC runs and is
  testable without credentials. It is intentionally naive (regex + string
  similarity); it exists to exercise the pipeline plumbing, not to compete
  with the model.

Backends receive both the rendered prompt (used by Claude) and the raw
structured ``payload`` (used by the mock), so prompt text never needs to be
re-parsed.
"""

from __future__ import annotations

import difflib
import json
import re
from typing import Any, Optional, Protocol

from . import config

# Task identifiers
TASK_EXTRACT = "extract"
TASK_RESOLVE = "resolve"
TASK_QUALIFY = "qualify"


class LLMError(RuntimeError):
    pass


class LLMBackend(Protocol):
    name: str

    def run(
        self,
        task: str,
        system: str,
        user: str,
        schema: dict,
        payload: Optional[dict] = None,
    ) -> dict: ...


# --------------------------------------------------------------------------
# Claude backend (production path)
# --------------------------------------------------------------------------

class ClaudeBackend:
    """Anthropic Messages API with JSON-schema structured outputs."""

    name = "claude"

    def __init__(self, model: str | None = None):
        import anthropic  # imported lazily so the mock path has no hard dependency

        self._anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model or config.CLAUDE_MODEL

    def run(
        self,
        task: str,
        system: str,
        user: str,
        schema: dict,
        payload: Optional[dict] = None,
    ) -> dict:
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=4096,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={
                    "format": {"type": "json_schema", "schema": schema}
                },
            )
        except self._anthropic.APIStatusError as exc:
            raise LLMError(f"Claude API error on task '{task}': {exc.message}") from exc
        except self._anthropic.APIConnectionError as exc:
            raise LLMError(f"Network error on task '{task}'") from exc

        if response.stop_reason == "refusal":
            raise LLMError(f"Claude refused task '{task}'")
        if response.stop_reason == "max_tokens":
            raise LLMError(f"Task '{task}' truncated at max_tokens; raise the limit")

        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise LLMError(f"No text block in response for task '{task}'")
        return json.loads(text)


# --------------------------------------------------------------------------
# Deterministic mock backend (offline demos / CI)
# --------------------------------------------------------------------------

_COMPANY_RE = re.compile(
    r"\b([A-Z][\w&'-]*(?:\s+[A-Z][\w&'-]*){0,3}\s+"
    r"(?:Shipping|Lines|Carriers|Maritime|Logistics|Freight)"
    r"(?:\s+(?:A/S|Pte\s+Ltd|Ltd|JSC|Co\.?|Inc\.?))?)"
)
_VESSEL_RE = re.compile(r"\bMV\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)")

_SIGNAL_KEYWORDS: list[tuple[str, list[str]]] = [
    ("rfq_intent", ["quotation", "quote", "pricing", "rates"]),
    ("service_need", ["repair", "depot", "maintenance", "storage", "ship management"]),
    ("capacity_constraint", ["full capacity", "congestion", "capacity", "no space"]),
    ("crewing_need", ["crewing", "crew", "seafarer"]),
    ("route_expansion", ["new service", "expanding", "will be calling", "new route"]),
    ("dissatisfaction_with_incumbent", ["unhappy", "disappointed", "current provider", "switch"]),
    ("dry_docking_plan", ["dry dock", "drydock", "dry-docking", "special survey", "conversion"]),
]


class MockBackend:
    """Keyword/similarity heuristics that mimic the three Claude tasks."""

    name = "mock"

    def run(
        self,
        task: str,
        system: str,
        user: str,
        schema: dict,
        payload: Optional[dict] = None,
    ) -> dict:
        payload = payload or {}
        if task == TASK_EXTRACT:
            return self._extract(payload)
        if task == TASK_RESOLVE:
            return self._resolve(payload)
        if task == TASK_QUALIFY:
            return self._qualify(payload)
        raise LLMError(f"Unknown task '{task}'")

    # -- extraction --------------------------------------------------------

    def _extract(self, payload: dict) -> dict:
        text: str = payload.get("text", "")
        companies = sorted({m.strip() for m in _COMPANY_RE.findall(text)})
        vessels = sorted({m.strip() for m in _VESSEL_RE.findall(text)})
        entities = (
            [{"kind": "company", "name": c} for c in companies]
            + [{"kind": "vessel", "name": v} for v in vessels]
        )

        sentences = re.split(r"(?<=[.!?])\s+", text)
        signals: list[dict] = []
        seen: set[str] = set()
        for signal_type, keywords in _SIGNAL_KEYWORDS:
            for sentence in sentences:
                lowered = sentence.lower()
                if any(k in lowered for k in keywords) and signal_type not in seen:
                    seen.add(signal_type)
                    signals.append(
                        {
                            "signal_type": signal_type,
                            "summary": f"Mock-detected {signal_type} signal",
                            "quote": sentence.strip()[:300],
                            "confidence": 0.6,
                            "entities": entities,
                        }
                    )
                    break
        return {"entities": entities, "signals": signals}

    # -- entity resolution adjudication -------------------------------------

    def _resolve(self, payload: dict) -> dict:
        mention: str = payload["mention_normalized"]
        best_id, best_ratio, best_name = None, 0.0, ""
        for cand in payload.get("candidates", []):
            ratio = difflib.SequenceMatcher(
                None, mention, cand["name_normalized"]
            ).ratio()
            if ratio > best_ratio:
                best_id, best_ratio, best_name = cand["id"], ratio, cand["name"]

        if best_id is not None and best_ratio >= 0.82:
            return {
                "canonical_company_id": best_id,
                "verdict": "match",
                "confidence": round(best_ratio, 2),
                "rationale": f"Mock similarity {best_ratio:.2f} to '{best_name}'",
            }
        if best_id is not None and best_ratio >= 0.60:
            return {
                "canonical_company_id": best_id,
                "verdict": "uncertain",
                "confidence": round(best_ratio, 2),
                "rationale": f"Mock similarity {best_ratio:.2f} to '{best_name}' below match threshold",
            }
        return {
            "canonical_company_id": None,
            "verdict": "no_match",
            "confidence": round(1 - best_ratio, 2),
            "rationale": "No candidate above mock similarity threshold",
        }

    # -- lead qualification --------------------------------------------------

    def _qualify(self, payload: dict) -> dict:
        signal_types = {s["signal_type"] for s in payload.get("signals", [])}
        market_events = payload.get("market_events", [])
        relationship = payload.get("relationship", "none")

        score = 40 + 15 * len(signal_types)
        if market_events:
            score += 20
        if relationship in ("dormant", "active_customer"):
            score += 10
        score = min(score, 100)

        if "dry_docking_plan" in signal_types:
            business_unit = "Offshore"
            trigger = "dry_docking_project"
        elif "crewing_need" in signal_types:
            business_unit = "Mermaid"
            trigger = "crewing_and_ship_management_demand"
        elif "rfq_intent" in signal_types:
            business_unit = "ECS"
            trigger = "inbound_rfq"
        elif "route_expansion" in signal_types or market_events:
            business_unit = "ECS"
            trigger = "new_activity_in_vietnam_trade"
        else:
            business_unit = "ECS"
            trigger = "general_buying_signal"

        return {
            "is_qualified": bool(signal_types),
            "trigger_type": trigger,
            "business_unit": business_unit,
            "score": score,
            "summary": (
                f"Mock qualification: {', '.join(sorted(signal_types)) or 'no signals'};"
                f" {len(market_events)} market event(s); relationship={relationship}"
            ),
            "recommended_action": "Route to business unit for outreach within 5 working days",
        }


def default_backend() -> LLMBackend:
    """Claude when a key is configured, otherwise the offline mock."""
    if config.anthropic_key_present():
        return ClaudeBackend()
    return MockBackend()
