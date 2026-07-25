from pathlib import Path

from erria_signal.ingestion import (
    load_audio_jobs,
    load_crm,
    load_emails,
    load_market_data,
    load_transcripts,
    transcribe,
    write_transcripts,
)
from erria_signal.ingestion.stt import MockSTTBackend

DATA = Path(__file__).resolve().parents[1] / "data" / "samples"


def test_emails_normalize_graph_shape():
    docs = load_emails(DATA / "emails_graph.json")
    assert len(docs) == 4
    rfq = next(d for d in docs if d.id == "EML-001")
    assert rfq.sender == "ops@songhonglines.vn"
    assert "reefer containers" in rfq.body


def test_html_email_body_is_stripped():
    docs = load_emails(DATA / "emails_graph.json")
    html_mail = next(d for d in docs if d.id == "EML-002")
    assert "<p>" not in html_mail.body
    assert "Baltic Bridge Shipping is expanding" in html_mail.body


def test_crm_folds_contact_domains_into_accounts():
    companies = load_crm(DATA / "crm_accounts.csv", DATA / "crm_contacts.csv")
    song_hong = next(c for c in companies if c.crm_account_id == "ACC-001")
    assert "songhonglines.vn" in song_hong.domains
    assert song_hong.relationship == "dormant"


def test_transcripts_flatten_turns():
    docs = load_transcripts(DATA / "transcripts.json")
    assert len(docs) == 2
    assert "Prospect:" in docs[0].body


def test_stt_output_feeds_transcript_loader_unchanged(tmp_path):
    # STT stage (A3): audio jobs -> diarized-turns JSON -> load_transcripts, no loader change.
    jobs = load_audio_jobs(DATA / "audio_jobs.json")
    calls = transcribe(jobs, backend=MockSTTBackend())

    # contract: same keys the fixture-shaped loader reads, plus timestamps + version
    first = calls[0]
    assert first["call_id"] == "CALL-001"
    assert first["stt_model_version"] == "mock-stt-v1"
    turns = first["turns"]
    assert turns[0]["start"] == 0.0
    assert all(t["end"] > t["start"] for t in turns)  # every turn has a positive span

    # the persisted JSON is consumed by the existing loader untouched
    written = write_transcripts(calls, tmp_path / "transcripts.json")
    docs = load_transcripts(written)
    assert len(docs) == 2
    assert "Prospect:" in docs[0].body
    # mis-transcribed name survives verbatim into the document body (feeds ER, §5)
    assert "BalticBridge Shipping" in docs[1].body


def test_market_data_builds_vessel_registry():
    companies, vessels, events = load_market_data(
        DATA / "market_companies.json", DATA / "market_vessel_events.json"
    )
    assert len(companies) == 4
    assert len(events) == 5
    imos = {v.imo for v in vessels}
    assert {"9412345", "9538921", "9265432"} <= imos
    # two distinct look-alike companies share the tokens "Pacific Star"
    names = {c.name for c in companies}
    assert {"Pacific Star Maritime Co", "Pacific Star Shipping Pte Ltd"} <= names
