from decimal import Decimal

from worthpilot.categories import get_contract
from worthpilot.domain import (
    ComparisonResult,
    ConstraintCheck,
    DecisionReport,
    Evidence,
    ShoppingRequest,
    utcnow,
)
from worthpilot.neutrality import affiliate_disclosure, assert_neutral


def compare(request: ShoppingRequest, evidence: Evidence) -> ComparisonResult:
    candidate = evidence.facts
    offer = candidate.offer
    checks = []
    contract = get_contract(request.category)
    if contract is None:
        raise ValueError("Unsupported product category; no contract to compare against")

    def add(field, status, reason):
        checks.append(
            ConstraintCheck(
                field=field, status=status, reason=reason, evidence_ids=[evidence.evidence_id]
            )
        )

    add(
        "market",
        "passed" if offer.market == request.market else "failed",
        f"Offer market {offer.market}; requested {request.market}",
    )
    same_currency = offer.currency == request.currency
    add(
        "currency",
        "passed" if same_currency else "failed",
        f"Offer currency {offer.currency}; requested {request.currency}. No currency conversion.",
    )
    for requirement in contract.requirements:
        actual = getattr(candidate, requirement.candidate_field)
        required = getattr(request, requirement.request_field)
        status = "unknown" if actual is None else "passed" if actual >= required else "failed"
        add(
            requirement.candidate_field,
            status,
            f"Requires at least {required} {requirement.unit}; "
            f"evidence shows {actual if actual is not None else 'unknown'}",
        )
    if request.condition == "new":
        status = (
            "unknown"
            if candidate.condition == "unknown"
            else "passed"
            if candidate.condition == "new"
            else "failed"
        )
        add("condition", status, f"New condition required; source condition: {candidate.condition}")
    if request.brands:
        wanted = {name.casefold() for name in request.brands}
        if candidate.brand is None:
            brand_status = "unknown"
        else:
            brand_status = "passed" if candidate.brand.casefold() in wanted else "failed"
        add(
            "brand",
            brand_status,
            f"Requested brand: {', '.join(request.brands)}; "
            f"source brand: {candidate.brand if candidate.brand is not None else 'unknown'}",
        )
    if request.excluded_brands:
        unwanted = {name.casefold() for name in request.excluded_brands}
        if candidate.brand is None:
            excluded_status = "unknown"
        else:
            excluded_status = "failed" if candidate.brand.casefold() in unwanted else "passed"
        add(
            "excluded_brand",
            excluded_status,
            f"Excluded brand: {', '.join(request.excluded_brands)}; "
            f"source brand: {candidate.brand if candidate.brand is not None else 'unknown'}",
        )
    if offer.source == "shop_catalog":
        add(
            "availability",
            "unknown" if offer.available is None else "passed" if offer.available else "failed",
            "Catalog availability: "
            + (
                "unknown"
                if offer.available is None
                else "available (purchase not guaranteed)"
                if offer.available
                else "unavailable"
            ),
        )
    if evidence.expires_at <= utcnow():
        add(
            "freshness",
            "unknown",
            "Offer evidence has expired; current requirements cannot be verified",
        )
    else:
        add(
            "freshness",
            "passed",
            "Evidence is within its validity period; purchase price is not guaranteed",
        )
    if not same_currency or request.budget is None:
        add(
            "budget", "unknown", "Currency differs or budget is missing; amounts cannot be compared"
        )
    elif request.budget_basis == "item":
        add(
            "budget",
            "passed" if offer.price <= request.budget else "failed",
            f"Listed price {offer.price} {offer.currency}; excludes shipping, tax and other fees",
        )
    elif request.budget_basis == "total":
        if offer.known_subtotal > request.budget:
            add(
                "budget",
                "failed",
                f"Known subtotal {offer.known_subtotal} already exceeds the budget",
            )
        elif not offer.total_complete:
            add(
                "budget",
                "unknown",
                f"Known subtotal {offer.known_subtotal}; "
                "costs are incomplete. Unknown does not mean zero.",
            )
        else:
            add("budget", "passed", f"Complete total cost {offer.known_subtotal} {offer.currency}")
    else:
        add("budget", "unknown", "Budget basis has not been confirmed")
    statuses = {check.status for check in checks}
    overall = "failed" if "failed" in statuses else "unknown" if "unknown" in statuses else "passed"
    return ComparisonResult(
        candidate=candidate,
        status=overall,
        checks=checks,
        evidence_ids=[evidence.evidence_id],
        known_subtotal=offer.known_subtotal,
        total_complete=offer.total_complete,
        collected_at=evidence.collected_at,
        affiliate_disclosure=affiliate_disclosure(offer.source),
    )


def rank(request: ShoppingRequest, comparisons: list[ComparisonResult]) -> list[str]:
    eligible = [result for result in comparisons if result.status == "passed"]
    assert_neutral(eligible)
    contract = get_contract(request.category)
    if contract is None:
        raise ValueError("Unsupported product category; no contract to rank against")
    preference_fields = {item.preference: item.candidate_field for item in contract.requirements}

    def ranking_key(result):
        cost = (
            result.candidate.offer.price
            if request.budget_basis == "item"
            else result.known_subtotal
        )
        values = {"lower_price": cost}
        for preference, field in preference_fields.items():
            values[preference] = -Decimal(getattr(result.candidate, field) or 0)
        return (
            *[values[preference] for preference in request.preferences],
            cost,
            result.candidate.candidate_id,
        )

    return [result.candidate.candidate_id for result in sorted(eligible, key=ranking_key)[:3]]


def validate_report(report: DecisionReport, evidence: list[Evidence], owner_id: str):
    known = {item.evidence_id: item for item in evidence}
    candidate_ids = set()
    eligible_ids = set()
    for result in report.comparisons:
        if len(result.evidence_ids) != 1 or result.evidence_ids[0] not in known:
            raise ValueError("Report references missing evidence")
        source = known[result.evidence_ids[0]]
        if (
            source.owner_id != owner_id
            or source.run_id != report.run_id
            or source.data_mode != report.data_mode
            or source.market != report.request.market
        ):
            raise ValueError("Report evidence crosses authorization or mode boundaries")
        if source.facts != result.candidate:
            raise ValueError("Reported product attributes do not match the evidence")
        if source.source_entity_id != result.candidate.offer.source_item_id:
            raise ValueError("Product identity is not traceable")
        if any(
            reference != source.evidence_id for reference in result.candidate.field_sources.values()
        ):
            raise ValueError("Field evidence references are invalid")
        recalculated = compare(report.request, source)
        if recalculated != result:
            raise ValueError(
                "Reported constraints differ from deterministic checks or evidence has expired"
            )
        candidate_id = result.candidate.candidate_id
        if candidate_id in candidate_ids:
            raise ValueError("Duplicate product identity")
        candidate_ids.add(candidate_id)
        if result.status == "passed":
            eligible_ids.add(candidate_id)
    if len(report.recommended_ids) != len(set(report.recommended_ids)) or not set(
        report.recommended_ids
    ).issubset(eligible_ids):
        raise ValueError(
            "Recommendations must come from candidates that pass every hard constraint"
        )
    coverage_ids = [entry.item_id for entry in report.coverage]
    if len(coverage_ids) != len(set(coverage_ids)):
        raise ValueError("Coverage lists a candidate more than once")
    compared_candidates = {result.candidate.candidate_id: result for result in report.comparisons}
    for entry in report.coverage:
        if len(entry.candidate_ids) != len(set(entry.candidate_ids)):
            raise ValueError("Coverage candidate references are duplicated")
        for candidate_id in entry.candidate_ids:
            result = compared_candidates.get(candidate_id)
            if result is None or entry.item_id not in {
                candidate_id,
                result.candidate.offer.source_item_id,
            }:
                raise ValueError("Coverage is not traceable to compared evidence")
        if entry.status == "missing" and entry.candidate_ids:
            raise ValueError("Missing coverage entries cannot reference candidates")
        if entry.status == "compared" and not entry.candidate_ids:
            raise ValueError("Compared coverage entries must reference a candidate")
