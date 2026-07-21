"""LLM extraction of entities and buying signals from unstructured text."""

from __future__ import annotations

from ..llm import TASK_EXTRACT, LLMBackend
from ..models import (
    ExtractedEntity,
    ExtractedSignal,
    ExtractionResult,
    SignalType,
    SourceDocument,
)

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["company", "vessel", "person"]},
                    "name": {"type": "string"},
                },
                "required": ["kind", "name"],
                "additionalProperties": False,
            },
        },
        "signals": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "signal_type": {
                        "type": "string",
                        "enum": [s.value for s in SignalType],
                    },
                    "summary": {"type": "string"},
                    "quote": {"type": "string"},
                    "confidence": {"type": "number"},
                    "entities": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "kind": {"type": "string", "enum": ["company", "vessel", "person"]},
                                "name": {"type": "string"},
                            },
                            "required": ["kind", "name"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["signal_type", "summary", "quote", "confidence", "entities"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["entities", "signals"],
    "additionalProperties": False,
}

EXTRACT_SYSTEM = """\
You extract sales-relevant information for Mermaid Maritime, a Danish maritime
group operating in Vietnam through two business units:

- ECS (Container Services): container depot, storage, repair and
  maintenance (incl. reefer), container sales and leasing — Ho Chi Minh City.
- Mermaid Maritime Vietnam: ship management, crewing, marine services and
  vessel repair support.

From the document, extract:
1. entities — companies, vessels (name or IMO) and people mentioned.
2. signals — concrete buying triggers, typed as one of:
   rfq_intent, service_need, capacity_constraint, crewing_need,
   route_expansion, dissatisfaction_with_incumbent.

Rules:
- A signal needs textual evidence. Set `quote` to the verbatim sentence(s)
  that support it — never paraphrase inside `quote`.
- Newsletters, marketing blasts and generic industry news contain no
  signals; return empty lists rather than inventing weak ones.
- `confidence` reflects how clearly the text expresses buying intent for
  Mermaid Maritime's services (0.0–1.0).
- Attach to each signal only the entities actually involved in it.
"""


def extract_from_document(doc: SourceDocument, backend: LLMBackend) -> ExtractionResult:
    user = (
        f"Source type: {doc.source_type.value}\n"
        f"Title: {doc.title}\n"
        f"Sender: {doc.sender or 'n/a'}\n"
        f"Date: {doc.occurred_at}\n"
        f"---\n{doc.body}"
    )
    raw = backend.run(
        TASK_EXTRACT,
        EXTRACT_SYSTEM,
        user,
        EXTRACT_SCHEMA,
        payload={"text": doc.body, "title": doc.title},
    )
    return ExtractionResult(
        document_id=doc.id,
        entities=[ExtractedEntity(**e) for e in raw.get("entities", [])],
        signals=[ExtractedSignal(**s) for s in raw.get("signals", [])],
    )
