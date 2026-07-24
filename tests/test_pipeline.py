from erria_signal.store import Store


def test_pipeline_produces_expected_leads(pipeline_db):
    _, summary = pipeline_db
    companies = {lead["company"] for lead in summary["leads"]}
    assert "Baltic Bridge Shipping A/S" in companies
    assert "Song Hong Container Lines" in companies
    assert "Meridian Bulk Carriers Pte Ltd" in companies


def test_dry_docking_email_produces_offshore_lead_end_to_end(pipeline_db):
    """A5 extension, wired through the full demo: Nordfjord Offshore emails a
    dry-docking + special-survey request; it resolves via sender domain and
    qualifies to the third business unit (Offshore), not ECS or Mermaid."""
    _, summary = pipeline_db
    offshore = next(l for l in summary["leads"] if "Nordfjord" in l["company"])
    assert offshore["business_unit"] == "Offshore"
    assert offshore["trigger"] == "dry_docking_project"


def test_crewing_lead_routes_to_mermaid(pipeline_db):
    _, summary = pipeline_db
    meridian = next(l for l in summary["leads"] if "Meridian" in l["company"])
    assert meridian["business_unit"] == "Mermaid"


def test_container_leads_route_to_ecs(pipeline_db):
    _, summary = pipeline_db
    baltic = next(l for l in summary["leads"] if "Baltic" in l["company"])
    song_hong = next(l for l in summary["leads"] if "Song Hong" in l["company"])
    assert baltic["business_unit"] == "ECS"
    assert song_hong["business_unit"] == "ECS"


def test_market_activity_without_private_signal_is_not_a_lead(pipeline_db):
    """Pacific Star has a scheduled port call but no email/call signal —
    assumption A7: public activity alone is context, not a lead."""
    _, summary = pipeline_db
    assert not any("Pacific Star" in l["company"] for l in summary["leads"])


def test_leads_carry_cross_source_evidence(pipeline_db):
    db_path, _ = pipeline_db
    store = Store(db_path)
    try:
        baltic = next(l for l in store.leads() if "Baltic" in l["company_name"])
        sources = {e["source"] for e in baltic["evidence"]}
        # public market data + private documents + CRM context, joined by ER
        assert {"market_data", "document", "crm"} <= sources
    finally:
        store.close()


def test_resolution_audit_trail_persisted(pipeline_db):
    db_path, _ = pipeline_db
    store = Store(db_path)
    try:
        resolutions = store.resolutions()
        assert resolutions, "every match decision must be auditable"
        assert all(r["rationale"] for r in resolutions)
        methods = {r["method"] for r in resolutions}
        assert "exact_domain" in methods            # deterministic path used
        assert methods & {"mock", "llm"}            # adjudication path used
    finally:
        store.close()


def test_dry_docking_signal_routes_to_offshore():
    """New signal type + third business unit (A5 extension): a dry-docking
    plan is an Offshore project scope, not container or crewing work."""
    from erria_signal.llm import MockBackend
    from erria_signal.models import BusinessUnit, CanonicalCompany, ExtractedSignal
    from erria_signal.signals import qualify_company

    company = CanonicalCompany(id="CMP-9", name="Nordfjord Offshore A/S", relationship="prospect")
    signal = ExtractedSignal(
        signal_type="dry_docking_plan",
        summary="Planning a special survey and dry dock in Q1",
        quote="We need a yard slot for dry-docking MV Fjord Star before her special survey.",
        confidence=0.8,
    )
    lead = qualify_company(company, [("DOC-9", signal)], [], MockBackend(), lead_id="LEAD-900")
    assert lead is not None
    assert lead.business_unit == BusinessUnit.OFFSHORE
