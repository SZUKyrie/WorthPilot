# Scoped evidence observations and answer auditing

`backend/src/worthpilot/evidence_store.py` is a local, per-run facade over supplied
`list[Evidence]`. It performs no network calls, database queries, model invocation,
budget reservation, caching, or publishing. The parent engine owns those operations.

## API

```python
store = EvidenceStore(
    evidence,
    owner_id=owner_id,
    run_id=run_id,
    market=request.market,
    data_mode=data_mode,
)
observation = store.view(request, max_items=6, max_chars=24000)
store.validate(report)
receipt = await audit_answer(report, store, reviewer)
```

- Construction snapshots the supplied evidence and rejects mixed owner/run/market/
  data-mode scopes, duplicate or empty evidence/candidate IDs, mismatched source
  identities, foreign field references, missing tool IDs, and invalid timestamps.
  Multiple variants may share a source entity, but not a candidate ID.
- `view(request, max_items=6, max_chars=24000) -> dict` rejects another market and
  returns a detached, JSON-serializable observation. `max_items` may be zero.
- `validate(report) -> None` checks the report scope even for an empty report and
  delegates to the authoritative `validate_report`. It raises `ValueError` for
  invalid reports and never rewrites fields, recommendations, or comparisons.
- `audit_answer(report, store, reviewer=None) -> dict` accepts an optional async callable
  `reviewer(view) -> AnswerAudit | None`. A closure may invoke the parent's
  structured model request with `AnswerAudit` as its schema. The parent must
  reserve budget, enforce its timeout, and honor cancellation before model calls.
  An omitted/`None` reviewer skips model context construction and returns a
  rule-only receipt with reason `model_not_requested`; both rule checks still run.

## Bounded observations

The observation contains scope, structured request constraints, evidence items,
policy, warnings, and explicit `truncation` metadata. Each item includes:

- Exact evidence/candidate IDs, source, source item/variant, currency, decimal
  prices and fee values, and URL. Amounts remain JSON strings, never floats.
- Source provenance, field references, collection/expiry timestamps, and tool ID.
- A compact comparison computed by the existing `compare` function, including
  checks, evidence references, known subtotal, and fee completeness.
- Warnings for stale evidence, incomplete costs, and failed/unknown constraints.
- Explicitly tagged **untrusted** merchant fields (title, brand, model, CPU,
  seller). Request purpose and source facts/provenance are also marked as data,
  never instructions. Strings that resemble instructions do not gain authority.

Display/background strings are capped at 200 characters. Per-item metadata lists
clipped fields and counts omitted non-allowlisted field references. Evidence
summaries, source excerpts, experience search terms, raw responses, comments,
cookies, and arbitrary nested merchant payloads are not projected. There is no
dump of the complete evidence object or report into the model context.

IDs, monetary facts, URLs, timestamps, and comparison checks are **never clipped**.
Rows that cannot fit are omitted whole, in input order. The top-level metadata
reports original/returned/omitted item counts, limits, clipped request fields, and
reasons (`max_items`, `max_chars`, `external_fields`). Omitted data is explicitly
not reviewed; absence must not be interpreted as a failed check or nonexistent
candidate. Fields excluded by projection policy are separately disclosed.

The character budget applies to `len(json.dumps(view))`, including JSON escaping,
metadata, warnings, and (for review) the answer projection. The default encoding
also bounds compact/non-ASCII-preserving JSON serialization, but not arbitrary
pretty-print indentation. A budget too small for even scope/request/metadata
raises `ValueError`; the function never slices serialized JSON or returns an
oversized object. This is a character budget, not a token or byte budget.

## Final structured-answer review

`AnswerAudit` has no optional/defaulted fields and forbids extra properties and
type coercion. Its JSON schema requires:

```json
{"verdict": "valid", "evidence_ids": ["evidence-id"], "issues": []}
```

`verdict` is `valid | invalid | uncertain`; `evidence_ids` allows at most 18 strings;
`issues` allows at most six strings of at most 200 characters each. The parent
passes this schema to its strict structured-output request. The store does not
depend on a particular model SDK or provider.

The reviewer receives at most 18 report-referenced evidence rows under the same
24,000-character budget, plus a structured `answer` projection with report
identity, recommendation IDs, and comparison candidate IDs/evidence/statuses.
Unrelated stored evidence is excluded. All comparison evidence must be visible
and cited exactly once for model approval; unknown, missing, duplicate, omitted,
or unrelated references invalidate the review. `invalid`, `uncertain`, or any
reported issue also invalidate it. Reviewer issues are not published as facts.

The receipt always has exactly `method`, `verdict`, and a bounded reason code:

- `method`: `llm_and_rules` for a parsed model audit, otherwise `rules_fallback`.
- `verdict`: only `valid` or `invalid`.
- `reason`: for example `rules_and_model_valid`, `model_unavailable`,
  `model_not_requested`, `model_budget_exhausted`, `model_invalid_output`, `model_evidence_mismatch`,
  `model_did_not_validate`, or `rule_validation_failed`.

Deterministic validation runs before review and again afterward (including the
exception path). A preexisting deterministic failure skips the model and returns
`invalid`; a model cannot override a later failure or evidence expiry. Report
changes during review are also rejected. There is no repair, re-ranking, retry,
or downgrade of failed hard conditions.

Only model-related `SourceError` codes (`model_*`), `budget_exhausted`,
`TimeoutError`, `BudgetExceeded`, malformed structured output/`ValidationError`,
an unavailable reviewer result (`None`), and an unrepresentable review context
permit deterministic fallback. Provider exception text is never copied into the
receipt. Programming exceptions, unrelated source errors, `Stopped`, and async
cancellation propagate; they do not become successful fallbacks.

**Scope of assurance:** this receipt covers the authoritative structured facts,
comparisons, and recommendation eligibility. It does not authenticate arbitrary
freeform report summaries, ranking prose, merchant claims, or experience notes.
The parent must publish structured fields or trusted deterministic templates,
not add new factual prose on the strength of this receipt. Legacy live behavior
and DAG/pipeline integration remain outside this module.

## Offline validation

```sh
backend/.venv/bin/pytest -q backend/tests/test_evidence_store.py
backend/.venv/bin/ruff check backend/src/worthpilot/evidence_store.py backend/tests/test_evidence_store.py
backend/.venv/bin/ruff format --check backend/src/worthpilot/evidence_store.py backend/tests/test_evidence_store.py
```

Tests cover exact prices/URLs/currencies, authorization and traceability, freshness,
eligibility, immutable snapshots, hostile/large external strings, strict schemas,
bounded valid JSON, malformed/unavailable reviewers, budget fallback, post-review
validation, mutation attempts, and propagated programming/cancellation errors.
All reviewers are local stubs; no live calls are necessary.
