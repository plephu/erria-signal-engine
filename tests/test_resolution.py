from erria_signal.llm import MockBackend
from erria_signal.models import CanonicalCompany, VesselRecord
from erria_signal.resolution import EntityResolver, candidates_for, normalize_company_name

REGISTRY = [
    CanonicalCompany(
        id="CMP-1", name="Baltic Bridge Shipping A/S",
        domains=["balticbridge.dk"], country="DK",
    ),
    CanonicalCompany(id="CMP-2", name="Pacific Star Maritime Co", country="KR"),
]
VESSELS = [VesselRecord(imo="9412345", name="Nordic Hav", operator="Baltic Bridge Shipping A/S")]


def _resolver():
    return EntityResolver(MockBackend(), REGISTRY, VESSELS)


def test_normalization_strips_legal_suffixes():
    assert normalize_company_name("Baltic Bridge Shipping A/S") == "baltic bridge shipping"
    assert normalize_company_name("Meridian Bulk Carriers Pte Ltd") == "meridian bulk carriers"


def test_blocking_shortlists_fuzzy_variant():
    cands = candidates_for("BalticBridge Shipping", REGISTRY)
    assert cands and cands[0][0].id == "CMP-1"


def test_exact_domain_resolution_skips_llm():
    res = _resolver().resolve_domain("j.dahl@balticbridge.dk", "DOC-1")
    assert res is not None
    assert res.canonical_company_id == "CMP-1"
    assert res.method == "exact_domain"


def test_fuzzy_variant_resolves_via_adjudication():
    res = _resolver().resolve_company("BalticBridge Shipping", "DOC-1")
    assert res.verdict.value == "match"
    assert res.canonical_company_id == "CMP-1"


def test_unrelated_name_does_not_match():
    res = _resolver().resolve_company("Andes Mining Logistics", "DOC-1")
    assert res.verdict.value != "match" or res.canonical_company_id is None


def test_vessel_resolves_to_operator_company():
    res = _resolver().resolve_vessel("Nordic Hav", "DOC-1")
    assert res is not None
    assert res.canonical_company_id == "CMP-1"
    assert res.method == "exact_imo"
