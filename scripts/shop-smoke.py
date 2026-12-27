import asyncio
import json

import httpx

from worthpilot.config import Settings
from worthpilot.domain import ShoppingRequest, utcnow
from worthpilot.shop import ShopAdapter


async def main():
    settings = Settings()
    if not settings.allow_shop_calls:
        raise SystemExit(
            "Set WP_ALLOW_SHOP_CALLS=true for a read-only live catalog check"
        )
    request = ShoppingRequest(
        market="SHOP_US",
        currency="USD",
        budget="1000",
        budget_basis="item",
        purpose="编程与学习",
        minimum_ram_gb=16,
        minimum_storage_gb=512,
    )
    ledger = {
        "checked_at": utcnow().isoformat(),
        "source": "shop_catalog",
        "model_calls": 0,
        "tool_calls": 0,
        "status": "failed",
        "offers": [],
        "errors": [],
    }
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        adapter = ShopAdapter(settings, client)
        try:
            ledger["tool_calls"] += 1
            identifiers = await adapter.search(request)
            ledger["search_count"] = len(identifiers)
            for identifier in identifiers[:2]:
                ledger["tool_calls"] += 1
                candidate = await adapter.details(identifier)
                ledger["offers"].append(candidate.model_dump(mode="json"))
            if ledger["offers"]:
                ledger["status"] = "passed"
        except Exception as error:
            ledger["errors"].append(
                {
                    "type": type(error).__name__,
                    "code": getattr(error, "code", "unexpected_error"),
                }
            )
    settings.storage.mkdir(parents=True, exist_ok=True)
    destination = settings.storage / "shop-smoke.json"
    destination.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {key: value for key, value in ledger.items() if key != "offers"},
            ensure_ascii=False,
        )
    )
    print(f"Local live-data receipt: {destination}")
    if ledger["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
