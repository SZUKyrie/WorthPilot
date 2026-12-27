from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from worthpilot.categories import CATEGORY_CONTRACTS, get_contract

CategoryName = Annotated[str, Field(strict=True, pattern=r"^[a-z][a-z0-9_]{0,31}$", max_length=32)]
PreferenceName = Annotated[
    str, Field(strict=True, pattern=r"^[a-z][a-z0-9_]{0,31}$", max_length=32)
]

Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Verdict = Literal["passed", "failed", "unknown"]
RunStatus = Literal[
    "queued",
    "running",
    "waiting_for_input",
    "blocked",
    "succeeded",
    "partial",
    "failed",
    "cancelled",
]
TERMINAL = {"blocked", "succeeded", "partial", "failed", "cancelled"}


def utcnow() -> datetime:
    return datetime.now(UTC)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


Market = Literal["EBAY_US", "SHOP_US", "JD_CN", "BESTBUY_US", "PDD_CN", "TAOBAO_CN"]
CNY_MARKETS = frozenset({"JD_CN", "PDD_CN", "TAOBAO_CN"})


class ShoppingRequest(Contract):
    category: CategoryName = "laptop"
    market: Market | None = None
    currency: Literal["USD", "CNY"] | None = None
    budget: Money | None = None
    budget_basis: Literal["item", "total"] | None = None
    purpose: str = Field(min_length=1, max_length=500)
    minimum_ram_gb: int = Field(default=16, ge=1, le=256)
    minimum_storage_gb: int = Field(default=512, ge=1, le=16000)
    condition: Literal["new", "any"] = "new"
    brands: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=3
    )
    excluded_brands: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=3
    )
    include_experiences: bool = False
    experience_terms: list[Annotated[str, Field(min_length=2, max_length=80)]] = Field(
        default_factory=list, max_length=6
    )
    preferences: list[PreferenceName] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def check_market_currency(self):
        if self.market and self.currency:
            expected = "CNY" if self.market in CNY_MARKETS else "USD"
            if self.currency != expected:
                raise ValueError(
                    "Market and currency do not match; "
                    "no automatic conversion or mixed-currency comparison"
                )
        return self

    @model_validator(mode="after")
    def check_preferences(self):
        contract = get_contract(self.category)
        allowed = (
            contract.preferences
            if contract is not None
            else tuple(
                dict.fromkeys(
                    preference
                    for known in CATEGORY_CONTRACTS.values()
                    for preference in known.preferences
                )
            )
        )
        for preference in self.preferences:
            if preference not in allowed:
                raise ValueError(f"Unsupported preference '{preference}'")
        return self

    @model_validator(mode="after")
    def check_brands(self):
        def clean(values: list[str]) -> list[str]:
            cleaned: list[str] = []
            seen: set[str] = set()
            for value in values:
                name = " ".join(value.split())
                if not name:
                    raise ValueError("Brand names must not be blank")
                key = name.casefold()
                if key not in seen:
                    seen.add(key)
                    cleaned.append(name)
            return cleaned

        brands = clean(self.brands)
        excluded = clean(self.excluded_brands)
        overlap = {name.casefold() for name in brands} & {name.casefold() for name in excluded}
        if overlap:
            raise ValueError("A brand cannot be both included and excluded")
        self.brands = brands
        self.excluded_brands = excluded
        return self

    def clarifications(self) -> list[str]:
        names = {
            "market": "the shopping market",
            "currency": "the currency",
            "budget": "the budget limit",
            "budget_basis": "the budget basis (listed price or total cost)",
        }
        questions = [
            f"Please confirm {label}"
            for name, label in names.items()
            if getattr(self, name) is None
        ]
        if self.include_experiences and not self.experience_terms:
            questions.append(
                "Please provide brand and exact-model matching terms for Xiaohongshu search"
            )
        return questions


class Offer(Contract):
    source: Literal[
        "synthetic_catalog",
        "ebay_browse",
        "shop_catalog",
        "jd_union",
        "jd_browser",
        "bestbuy_products",
        "pdd_ddk",
        "taobao_tbk",
    ]
    source_item_id: str = Field(min_length=1, max_length=256)
    variant_id: str | None = None
    market: str
    currency: str
    price: Money
    shipping: Money | None = None
    tax: Money | None = None
    other_fees: Money | None = None
    url: str | None = None
    seller: str | None = Field(default=None, max_length=200)
    available: bool | None = None
    observed_at: datetime | None = None

    @property
    def known_subtotal(self) -> Decimal:
        return sum(
            (
                amount
                for amount in (self.price, self.shipping, self.tax, self.other_fees)
                if amount is not None
            ),
            Decimal("0"),
        )

    @property
    def total_complete(self) -> bool:
        return all(amount is not None for amount in (self.shipping, self.tax, self.other_fees))


class ProductCandidate(Contract):
    candidate_id: str
    title: str | None = Field(default=None, max_length=300)
    brand: str | None = None
    model: str | None = None
    cpu: str | None = None
    ram_gb: int | None = Field(default=None, ge=1, le=1024)
    storage_gb: int | None = Field(default=None, ge=1, le=100000)
    condition: Literal["new", "used", "refurbished", "unknown"] = "unknown"
    offer: Offer
    field_sources: dict[str, str] = Field(default_factory=dict)
    source_excerpts: dict[str, str] = Field(default_factory=dict)


class Evidence(Contract):
    evidence_id: str
    owner_id: str
    run_id: str
    source_kind: Literal[
        "synthetic",
        "ebay_authorized",
        "shop_public_catalog",
        "jd_authorized",
        "bestbuy_products",
        "pdd_ddk",
        "taobao_tbk",
    ]
    source_entity_id: str
    source_url: str | None
    collected_at: datetime
    expires_at: datetime
    market: str
    data_mode: Literal["demo", "live"]
    tool_execution_id: str
    facts: ProductCandidate
    summary: str


class ConstraintCheck(Contract):
    field: str
    status: Verdict
    reason: str
    evidence_ids: list[str]


class ComparisonResult(Contract):
    candidate: ProductCandidate
    status: Verdict
    checks: list[ConstraintCheck]
    evidence_ids: list[str]
    known_subtotal: Money
    total_complete: bool
    collected_at: datetime
    affiliate_disclosure: str | None = None


class ExperienceNote(Contract):
    evidence_id: str
    note_id: str = Field(pattern=r"^[a-f0-9]{24}$")
    source_kind: Literal["xiaohongshu_public_note"] = "xiaohongshu_public_note"
    trust: Literal["unverified_author_claim"] = "unverified_author_claim"
    usable_for_constraints: Literal[False] = False
    product_identity_verified: Literal[False] = False
    title: str = Field(max_length=120)
    excerpt: str = Field(max_length=400)
    source_url: str = Field(pattern=r"^https://www\.xiaohongshu\.com/explore/[a-f0-9]{24}$")
    matched_terms: list[str] = Field(max_length=6)
    mentioned_topics: list[str] = Field(default_factory=list, max_length=6)
    observed_at: datetime


class CandidateCoverage(Contract):
    item_id: str = Field(min_length=1, max_length=256)
    status: Literal["compared", "missing"]
    candidate_ids: list[str] = Field(default_factory=list, max_length=6)


class DecisionReport(Contract):
    run_id: str
    revision: int
    data_mode: Literal["demo", "live"]
    model_mode: Literal["scripted", "live"]
    request: ShoppingRequest
    comparisons: list[ComparisonResult]
    recommended_ids: list[str] = Field(max_length=3)
    summary: str
    ranking_explanation: str
    limitations: list[str]
    created_at: datetime
    experience_status: Literal["not_requested", "blocked", "collected", "empty", "failed"] = (
        "not_requested"
    )
    experience_notes: list[ExperienceNote] = Field(default_factory=list, max_length=2)
    coverage: list[CandidateCoverage] = Field(default_factory=list, max_length=6)


class Ranking(Contract):
    candidate_ids: list[str] = Field(max_length=3)
