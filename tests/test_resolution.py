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


def test_shared_generic_token_is_not_a_confident_match():
    """Two distinct companies share the generic tokens 'Pacific Star'. An
    ambiguous bare mention must NOT be auto-merged into either — blocking
    shortlists both and adjudication returns 'uncertain' (A9: a wrong merge
    poisons the graph; prefer human review over guessing)."""
    registry = [
        CanonicalCompany(id="CMP-2", name="Pacific Star Maritime Co", country="KR"),
        CanonicalCompany(id="CMP-3", name="Pacific Star Shipping Pte Ltd", country="SG"),
    ]
    resolver = EntityResolver(MockBackend(), registry, [])

    # blocking is recall-oriented: it surfaces BOTH look-alikes, not one.
    cand_ids = {c.id for c, _ in candidates_for("Pacific Star", registry)}
    assert cand_ids == {"CMP-2", "CMP-3"}

    # the ambiguous mention is routed to review, never silently merged.
    res = resolver.resolve_company("Pacific Star", "DOC-X")
    assert res.verdict.value == "uncertain"

    # the disambiguated full names still resolve deterministically and apart.
    assert resolver.resolve_company("Pacific Star Maritime Co", "DOC-X").canonical_company_id == "CMP-2"
    assert resolver.resolve_company("Pacific Star Shipping Pte Ltd", "DOC-X").canonical_company_id == "CMP-3"
