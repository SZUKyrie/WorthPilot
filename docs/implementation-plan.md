# M0 / M1 implementation plan and boundaries

This document is a historical record of the initial stage. The project has since moved on to DAG / Ref / partial replanning and preference management; for the latest capabilities and live acceptance boundaries see `architecture.md` and `testing.md`. The old "not implemented" status here does not describe the current code.

Date: 2026-12-23. Applicable parent spec: `/Users/heyanhong/Develop/AGENTS.md`. The startup check found only `DEVELOPMENT_PROMPT.md` in this directory and no Git repository, so we cannot claim "Git working tree clean"; the original file was not changed.

## M0: feasibility and contracts

Deliverables: this doc, architecture diagram, data-source permission inventory, dependency locks, minimal Pydantic domain models, two-dimension modes, and 6 self-authored CC0 laptop records.

End-to-end scenario: the user explicitly chooses US market / USD, a 1000 list-price budget, new, at least 16 GB / 512 GB. Default eligible candidates are the synthetic Aurora 16 and Pine 32. The lower-spec Aurora 8 is a different variant and is not merged; used Orbit fails new; Mist has unknown attributes; Summit is over budget. Changing to 32 GB leaves only Pine. Under an all-in-cost basis, unknown shipping/tax cannot pass.

Feasibility conclusions:

- demo data: usable; tools read the local synthetic catalog, not a hard-coded final report.
- scripted model: usable; an explicit fixed ranking rule that consumes no model call budget.
- live model: adapter code and offline SDK contract tests; no `OPENAI_API_KEY`, so real calls are **blocked / not_verified**.
- live products: official API contracts checked, offline MockTransport tests; no eBay token, production/sandbox access, or storage confirmation, so real search and detail are **blocked / not_verified**.

M0 acceptance uses configuration gates, fixture source labels, and domain rule tests; it does not assume real platform access.

## M1: minimal full-stack loop

Implementation order: business migration and domain rules → read-only adapters → LangGraph fixed four steps with a separate worker → resourceized API → Chinese workbench → unit / contract / integration / browser verification.

Deliverables: startable frontend and backend, persisted sessions and request revisions, claim and budget transactions, bounded retries, evidence, comparison and reports, mode labels, visible errors, and history. A local API / worker / fixture chain runs in a real browser; test results are recorded separately and test doubles are not treated as real external interfaces.

To keep M1 from producing obvious errors, some M3 basics were done early: revision-based stale-write protection, cancel publish protection, SSE reconnect cursor, and a single-instance worker lock. This is not the full M3 delivery.

## Later stages, not in this delivery

| Stage | Next step | Not claimed done this time |
| --- | --- | --- |
| M2 | DAG / Ref contracts and validation, bounded concurrency, shared budget extension, clarification wait points, partial replanning and cache invalidation | no dynamic plans, top-up loops, or reuse benefit metrics |
| M3 | Revision consistency with all side effects, checkpoint recovery, in-flight cancellation, fault matrix and reliability stress | no exact-once external execution or production availability guarantee |
| M4 | Second authorized source, consented preferences, multi-user, etc. | no default addition of frameworks, platforms, or sub-agents |

Network permissions, model costs, and data-storage rules for each stage need separate confirmation. This round did not register, purchase, publicly deploy, order, submit, or push code.
