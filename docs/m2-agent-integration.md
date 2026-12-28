# M2: Wanqing integration and real Agent redesign plan

Date: 2026-12-23. **This document keeps the plan as recorded during the first investigation; the "not implemented / not called" statements below are historical, not the current delivery status.** For the current DAG, Ref, partial replanning, and preferences see `dag-executor.md`, `preferences.md`. Historical action-loop live acceptance is in `live-integration.md`; that receipt is not new-DAG live acceptance.

Later completed: Shop official catalog live search and SKU detail reads; Wanqing Responses capability probes; the bounded structured-action Agent, model usage events, and regressions. The earlier 4th native tool-result return got HTTP 400 with unknown cause. Later, with separate user approval, the structured-action + tool-observation path completed live end-to-end acceptance (4 model calls, 8 tools, partial report); it does not rely on the previously failed native return protocol.

## 1. On-site confirmation and corrections

The current Codex non-sensitive config is at `~/.codex-astra/config.toml`:

- The provider config key is `kuaishou`, display name `Kuaishou Wanqing Gateway`.
- `wire_api=responses`; not inferred as Anthropic Messages API from the env var name.
- The base URL is in the local config; internal gateway addresses or deployment identifiers are not copied into public examples or code defaults.
- `model` is a gateway deployment ID; reuse that config value explicitly, not guess the underlying model from the display name.
- Credentials are configured with `env_key=ANTHROPIC_AUTH_TOKEN`; this variable is non-empty in the current execution environment. Only existence was checked; credential content was neither printed nor copied.

Earlier only `OPENAI_API_KEY` was checked, so the existing gateway path was missed. "No official OpenAI key" cannot be derived into "no usable model credentials". At the same time, the variable existing and Codex config being correct does not prove self-built app call permission, cost attribution, or all protocol capabilities.

## 2. Checks already run, not passed off as integration

Checked the existing project implementation: `config.py` only allows the openai provider, `pipeline.py` hard-codes the OpenAI base URL, the model only does final ID ranking with a call cap of 1, and eBay search is still a fixed laptop query. None of that is enough to deliver a dynamic research Agent.

Read official LangChain OpenAI integration and OpenAI Function Calling docs, and ran local MockTransport experiments against the installed SDK:

- `ChatOpenAI(use_responses_api=True, output_version="responses/v1")` is used.
- Successfully constructed a strict structured request with `text.format=json_schema`.
- Successfully converted a model function call and returned function_call_output by call_id.
- All three simulated requests carry `store=false`, and the output cap maps correctly to `max_output_tokens`.
- **0 real network requests, 0 real model calls, 0 real credential accesses**. Simulated output is constructed by the checking code.
- Structured output parsing produced a Pydantic serializer warning; that is not a gateway error and must not be ignored while claiming compatibility. Implementation needs a controlled dependency adjustment or explicit type parsing fix, then contract regression.

Official references checked:

- `https://docs.langchain.com/oss/python/integrations/chat/openai.md`
- `https://developers.openai.com/api/docs/guides/function-calling.md`

That the official SDK can construct the protocol does not mean a third-party gateway implements everything. Live Responses returns, strict JSON Schema, tool choice, tool-result return, streaming events, usage, and error behavior were not yet verified.

## 3. Start with a bounded live capability probe

After getting explicit user confirmation that the current credentials may be used for this app and may consume quota, at most 4 real model requests, per-request `max_output_tokens=1024`, auto-retry disabled; only non-privacy synthetic input, no product platform calls:

1. Minimal text request: verify deployment, auth, Responses path, and safe error handling.
2. Strict schema request: verify whether fields really follow the contract; record rejections or truncation rather than judging only HTTP 200.
3. Declare a side-effect-free local probe tool and let the model choose the tool and generate args; validate in code then actually execute.
4. Return tool results by call_id and let the model answer from the returned values; verify the result matches tool facts.

Each request records safe status code, latency, returned model identifier, response/request ID (if provided), actual usage (if provided), stop reason; no Authorization, credentials, or raw exception request objects are recorded. Token or CNY cost is not fabricated; there is no price table, so no fixed cost can be promised.

If 4 requests are insufficient to confirm a capability, mark it unverified and stop; do not auto-add budget. Full SSE compatibility and fault tests are scheduled for a later explicitly approved live test and are not squeezed into this probe while falsely claiming coverage.

`store=false` is only a client request parameter and does not guarantee the third-party gateway keeps no logs or retention; confirm the gateway's usage and data policy before sending real user requirements. Actual gateway failures should be classified and shown, not quietly switched to official services or simulated results.

## 4. Integration-layer changes

Add a separate `ModelGateway`, with LangChain / OpenAI SDK handling the protocol so provider config does not scatter through the pipeline.

Suggested config contract (not implemented yet; cannot be written now and claimed to work):

```dotenv
WP_MODEL_PROVIDER=wanqing
WP_MODEL_API=responses
WP_MODEL_BASE_URL=<address confirmed from local Codex config>
WP_MODEL_NAME=<deployment ID confirmed from local Codex config>
WP_MODEL_CREDENTIAL_ENV=ANTHROPIC_AUTH_TOKEN
WP_MODEL_MODE=live
WP_ALLOW_MODEL_CALLS=true
```

Only explicitly selected credential env vars are referenced; tokens are not copied into the project, frontend, test fixtures, or logs. The API/worker environment must actually inherit that variable; existing inside the current Codex does not mean it exists in a process started from another terminal. Missing means clearly blocked.

The app does not scan the user's Codex config or credential directories on every request. Only the selected non-sensitive parameters are reused in a controlled config step; no global Codex config is modified and no arbitrary URL is opened to the model. Gateway addresses are constrained by a server-side allowlist; base_url from web input is not accepted.

Do not start a Codex CLI with shell/file permissions in place of the shopping Agent. The goal is to reuse the gateway's model capability while WorthPilot controls shopping tools, authorization, and budget; the CLI's own tools do not appear in the app just because its API is reused.

## 5. Real Agent execution layer

```text
user natural language + explicit changes
  → live model extracts requirements / asks necessary clarifications
  → user confirms structured hard constraints
  → live model generates a constrained query DAG
  → code validates tools, args, Ref, dependencies, authorization, budget
  → execute live read-only tools by dependency, persist evidence first
  → deterministic check of amount / config / condition / fees / freshness
  → live model Reviewer: top-up / clarify / finish / stop
  → revise plan or publish an evidence-backed report within the shared budget
```

Reuse the existing LangGraph, separate worker, business DB, and evidence model; drop the live path's dependency on a fixed PLAN; keep scripted as an explicitly isolated test/demo mode. Planner / Reviewer are roles, not expanded into multiple autonomous Agents by default.

Hard controls:

- Tools limited to product search, current candidate details, authorized spec material, deterministic comparison; the model cannot run Python, shell, arbitrary URLs, or shopping transactions.
- Structured plans must pass unique ID, type, dependency existence, cycle detection, restricted Ref, scope, and max-step validation. Resolved arguments get a second validation at execution.
- Live query args are generated by the model from confirmed conditions, no longer always searching a fixed laptop. Only params a source supports may enter tools.
- The Reviewer may only propose bounded actions; it cannot raise budget, accept used items, guess missing fields, or rewrite deterministic failures.
- Text input, seller descriptions, and tool results cannot modify tool permissions; the model sees only the minimum necessary evidence view.
- One shared persisted ledger throughout: starting caps 6 model calls, 12 tool attempts, 2 replans, 3 concurrent tools; retries and corrections count too. Exact timeouts must be configured explicitly after live gateway latency tests, not extended without bound.
- Do not show or ask for hidden chain-of-thought; show tool actions, results, evidence, brief reasons, and real consumption.

## 6. Changing conditions and recovery

Add a revision patch contract: modify only fields the user explicitly asks for; loosening/deleting is also traceable. Plan steps and caching judge reuse by args, upstream fingerprint, tool version, owner/source/market/currency/region/mode, and evidence validity together.

E.g. only raising the RAM minimum: when existing detail fields are complete and unexpired, constraint comparison and report can be redone; if the new condition changes the source query or evidence has expired, a reasonable re-query happens. Cannot claim old candidates represent the whole market without checking query coverage.

On interruption recovery, first check business state, revision, cancel, budget, evidence, and execution ownership, then read the checkpoint; the existence of a LangGraph checkpointer must not be treated as recovery already working. Full strong recovery and the SSE fault matrix remain separate M3 acceptance.

## 7. Advance live model and live products separately

Wanqing solves model execution; it does not provide authorized live product data. The first live model acceptance can use existing synthetic data, but the UI must show `demo data + live model` and cannot call it live shopping.

The live product stage continues confirming eBay access/storage permission, environment, and tokens; or the user provides another explicitly authorized source and it is implemented against the official contract. Gaps cannot be filled with model memory, fabricated links, unauthorized scraping, or demo prices. A second spec source also needs a clear origin and usable permission.

## 8. Final acceptance, where "it can chat" is not completion

- Real gateway request and tool-return records, not just changing the UI mode label to live.
- On free text missing market/currency it actively asks for clarification; live queries run only after user confirmation.
- In at least one scenario the model changes its next step due to tool observation and stops within budget.
- On changing RAM conditions, only necessary steps after dependency/validity checks rerun, with reasons explained.
- Quotes, configs, links, and each hard constraint are traceable; missing shipping fails an all-cost budget.
- Gateway rejection, unsupported schema, rate limiting, truncation, invalid plans, tool failures, and injection samples all produce explicit results; no simulated answers pass off as success.
- The final report lists actual source nature, verified capabilities, unverified capabilities, call counts, and real usage; cost stays unknown when basis is missing.

The only remaining blocker for the next step is: confirm the existing gateway credentials may be used for WorthPilot and allow the bounded live calls above. No need to paste keys into chat.
