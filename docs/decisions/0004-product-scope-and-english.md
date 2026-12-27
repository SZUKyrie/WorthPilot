# Product-wide positioning and English interface

Date: December 24, 2026.

## Decision

WorthPilot is a shopping research platform intended for products and merchandise across categories. Laptop research is the first implemented vertical, not the product identity. The earlier computer-specific hero, breadcrumb, session names, and capability descriptions incorrectly equated current implementation coverage with platform scope.

The user explicitly requested an English interface and corrected this positioning. This overrides the original development prompt's Chinese-UI requirement without modifying that preserved document.

## Implementation boundaries

- Use generic product-research branding, including “Find the right product. Know why.”
- Display a product category field. Laptops are currently supported; other products are explicitly unavailable, not silently searched as laptops.
- Keep RAM/storage filters and saved laptop preferences labelled as category-specific. Do not generalize those constraints to arbitrary merchandise.
- Set the document language and component-library locale to English. Translate interface-owned copy and newly generated application reports, diagnostics, and progress messages.
- Preserve source product names, merchant excerpts, user input, and existing stored reports in their original language. Translation must not alter evidence or imply fresh verification.
- Translate project-authored demo names and descriptions into English while retaining fictional labels, identifiers, amounts, specifications, and synthetic provenance. This is distinct from translating real merchant evidence.
- Preserve optional workflow disclosure, visible mode/error warnings, API enum values, authorization boundaries, and model/tool budgets.

## Not delivered by this change

This is not verified support for every merchandise category. Category-specific schemas, search/detail normalization, evidence requirements, comparisons, and real source acceptance are still needed before each additional category can be enabled. No new live model or shopping calls are authorized by a copy/language change.
