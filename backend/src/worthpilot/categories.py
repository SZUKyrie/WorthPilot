"""Category contracts: the single source of truth for category-specific checks.

A contract declares which hard requirements a category compares, which soft preferences
it ranks by, and how searches are phrased per market. Categories without a contract are
accepted as well-formed input and then explicitly blocked before any source call.
"""

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Requirement:
    """One hard numeric requirement, e.g. ``minimum_ram_gb`` against ``ram_gb``."""

    request_field: str
    candidate_field: str
    label: str
    unit: str
    default: int
    minimum: int
    maximum: int
    preference: str
    query_label: str


@dataclass(frozen=True)
class CategoryContract:
    category: str
    label: str
    requirements: tuple[Requirement, ...]
    preferences: tuple[str, ...]
    search_terms: MappingProxyType
    default_search_term: str
    markets: tuple[str, ...]

    def requirement(self, request_field: str) -> Requirement:
        for requirement in self.requirements:
            if requirement.request_field == request_field:
                return requirement
        raise KeyError(request_field)


LAPTOP = CategoryContract(
    category="laptop",
    label="laptop",
    requirements=(
        Requirement(
            request_field="minimum_ram_gb",
            candidate_field="ram_gb",
            label="RAM",
            unit="GB",
            default=16,
            minimum=1,
            maximum=256,
            preference="more_ram",
            query_label="RAM",
        ),
        Requirement(
            request_field="minimum_storage_gb",
            candidate_field="storage_gb",
            label="Storage",
            unit="GB",
            default=512,
            minimum=1,
            maximum=16000,
            preference="more_storage",
            query_label="SSD",
        ),
    ),
    preferences=("lower_price", "more_ram", "more_storage"),
    search_terms=MappingProxyType(
        {"JD_CN": "笔记本电脑", "PDD_CN": "笔记本电脑", "TAOBAO_CN": "笔记本电脑"}
    ),
    default_search_term="laptop",
    markets=("EBAY_US", "SHOP_US", "JD_CN", "BESTBUY_US", "PDD_CN", "TAOBAO_CN"),
)

CATEGORY_CONTRACTS = {"laptop": LAPTOP}


def get_contract(category: str) -> CategoryContract | None:
    return CATEGORY_CONTRACTS.get(category)


def supported_categories() -> list[str]:
    return sorted(CATEGORY_CONTRACTS)


def category_blockers(category: str) -> list[str]:
    if category in CATEGORY_CONTRACTS:
        return []
    return [
        f"Product category '{category}' is not supported yet; "
        f"supported categories: {', '.join(supported_categories())}"
    ]


def search_term(contract: CategoryContract, market: str | None) -> str:
    return contract.search_terms.get(market, contract.default_search_term)


def default_query(request) -> str:
    contract = get_contract(request.category)
    if contract is None:
        raise ValueError("Unsupported product category")
    return search_term(contract, request.market)


def shop_query(contract: CategoryContract, request) -> str:
    parts = [search_term(contract, request.market)]
    parts.extend(
        f"{getattr(request, requirement.request_field)}{requirement.unit} {requirement.query_label}"
        for requirement in contract.requirements
    )
    return " ".join(parts)
