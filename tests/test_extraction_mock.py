"""The mock backend only approximates Claude, but the extraction contract
(schema, evidence quotes, no signals from newsletters) must hold in both
modes — these tests pin that contract."""

from erria_signal.llm import MockBackend
from erria_signal.models import SourceDocument, SourceType
from erria_signal.signals import extract_from_document


def _doc(body: str) -> SourceDocument:
    return SourceDocument(
        id="DOC-X", source_type=SourceType.EMAIL, title="t",
        body=body, occurred_at="2026-07-01T00:00:00Z",
    )


def test_rfq_and_entities_extracted():
    doc = _doc(
        "We would like a quotation for repair of 40 reefer containers. "
        "Regards, Song Hong Container Lines JSC"
    )
    result = extract_from_document(doc, MockBackend())
    types = {s.signal_type.value for s in result.signals}
    assert "rfq_intent" in types
    assert any(e.kind == "company" and "Song Hong" in e.name for e in result.entities)


def test_vessel_mention_extracted():
    doc = _doc("MV Nordic Hav will be calling Cat Lai monthly.")
    result = extract_from_document(doc, MockBackend())
    assert any(e.kind == "vessel" and e.name == "Nordic Hav" for e in result.entities)


def test_signals_carry_verbatim_quotes():
    doc = _doc("Our biggest headache is crewing. We need officers fast.")
    result = extract_from_document(doc, MockBackend())
    crewing = next(s for s in result.signals if s.signal_type.value == "crewing_need")
    assert crewing.quote.startswith("Our biggest headache is crewing")


def test_newsletter_produces_no_signals():
    doc = _doc("This week's stories from around the industry. Unsubscribe at any time.")
    result = extract_from_document(doc, MockBackend())
    assert result.signals == []
