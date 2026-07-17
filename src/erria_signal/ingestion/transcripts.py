"""Sales-call transcript ingestion.

Fixture shape assumes an upstream speech-to-text step (e.g. Azure AI Speech
or Whisper) already produced diarized turns. The document body is the
flattened conversation so the extractor sees speaker attribution inline.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..models import SourceDocument, SourceType


def load_transcripts(path: Path) -> list[SourceDocument]:
    calls = json.loads(path.read_text(encoding="utf-8"))
    documents: list[SourceDocument] = []
    for call in calls:
        turns = call.get("turns", [])
        body = "\n".join(f"{t['speaker']}: {t['text']}" for t in turns)
        documents.append(
            SourceDocument(
                id=call["call_id"],
                source_type=SourceType.TRANSCRIPT,
                title=call.get("title", "Sales call"),
                body=body,
                sender=None,
                participants=sorted({t["speaker"] for t in turns}),
                occurred_at=call.get("occurred_at", ""),
                metadata={"duration_minutes": call.get("duration_minutes")},
            )
        )
    return documents
