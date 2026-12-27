"""Commercial neutrality guarantees.

Affiliate-backed sources (JD Union, Pinduoduo DDK, Taobao Union) may pay a commission.
The product rule is absolute: commission never enters ranking, filtering or scoring,
and every affiliate-backed candidate must carry a visible disclosure.
"""

from worthpilot.domain import ComparisonResult

AFFILIATE_SOURCES = frozenset({"jd_union", "pdd_ddk", "taobao_tbk"})
AFFILIATE_NOTE = (
    "Affiliate source: WorthPilot may earn a commission if you buy through this listing. "
    "Commission is never used in ranking, filtering or scoring."
)


def is_affiliate(source: str) -> bool:
    return source in AFFILIATE_SOURCES


def affiliate_disclosure(source: str) -> str | None:
    """Return the candidate-level disclosure required for affiliate sources."""
    return AFFILIATE_NOTE if is_affiliate(source) else None


def ranking_fields() -> tuple[str, ...]:
    """The only candidate attributes the ranker may read.

    Kept as an explicit tuple so a future change cannot silently introduce a
    commercial signal (commission, affiliate status) into ordering.
    """
    return ("offer.price", "known_subtotal", "candidate_id", "spec.ram_gb", "spec.storage_gb")


def assert_neutral(results: list[ComparisonResult]) -> None:
    """Reject any affiliate data leaking into deterministic ranking inputs.

    ``Offer`` forbids extra fields, so a commission amount cannot even be stored.
    This guard documents and verifies the invariant for callers that extend offers.
    """
    for result in results:
        offer = result.candidate.offer
        if hasattr(offer, "commission") or hasattr(offer, "commission_rate"):
            raise ValueError("Commission data must never reach ranking inputs")
