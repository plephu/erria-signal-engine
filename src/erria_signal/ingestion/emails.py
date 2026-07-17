"""Microsoft Graph email ingestion.

The fixture mirrors the Graph ``/messages`` resource shape
(https://learn.microsoft.com/graph/api/resources/message) so swapping the
file read for a Graph delta query is a connector change, not a model change.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..models import SourceDocument, SourceType

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(content: str) -> str:
    return _TAG_RE.sub(" ", content).strip()


def load_emails(path: Path) -> list[SourceDocument]:
    messages = json.loads(path.read_text(encoding="utf-8"))
    documents: list[SourceDocument] = []
    for msg in messages:
        body = msg.get("body", {})
        content = body.get("content", "")
        if body.get("contentType", "text").lower() == "html":
            content = _strip_html(content)
        sender = (
            msg.get("from", {}).get("emailAddress", {}).get("address")
        )
        recipients = [
            r.get("emailAddress", {}).get("address", "")
            for r in msg.get("toRecipients", [])
        ]
        documents.append(
            SourceDocument(
                id=msg["id"],
                source_type=SourceType.EMAIL,
                title=msg.get("subject", "(no subject)"),
                body=content,
                sender=sender,
                participants=[p for p in recipients if p],
                occurred_at=msg.get("receivedDateTime", ""),
                metadata={
                    "sender_name": msg.get("from", {})
                    .get("emailAddress", {})
                    .get("name"),
                    "conversation_id": msg.get("conversationId"),
                },
            )
        )
    return documents
