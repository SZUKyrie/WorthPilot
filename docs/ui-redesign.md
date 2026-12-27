# Result-first workbench UI

Researched and implemented on December 24, 2026. This changes presentation, not platform authorization, model budgets, or the status of live acceptance.

The product-wide positioning correction and English-language interface supersede the initial laptop-specific headline. See `decisions/0004-product-scope-and-english.md`: the platform is intended for products across categories, while laptop research remains the only currently connected category. Generic branding must not imply unsupported categories are operational.

## Primary-source references

The following upstream source files were retrieved directly from the projects' public GitHub repositories. These are specific inspected implementations, not claims that every screen in each product works identically. No source code or visual assets were copied.

- LangChain Agent Chat UI: `src/components/thread/messages/tool-calls.tsx` uses an initially collapsed expansion state and truncation for long tool results. Adopt the principle that technical payloads should not dominate the primary task.
  - https://github.com/langchain-ai/agent-chat-ui/blob/main/src/components/thread/messages/tool-calls.tsx
- Open WebUI: `src/lib/components/common/Collapsible.svelte` defaults `open` to false and exposes `aria-expanded` on a toggle for details including reasoning/steps. Adopt accessible, user-controlled disclosure, not a fabricated reasoning trace.
  - https://github.com/open-webui/open-webui/blob/main/src/lib/components/common/Collapsible.svelte
- Dify: `web/app/components/workflow/run/index.tsx` separates RESULT, DETAIL, and TRACING views, with RESULT as the default prop and a different detail view while listening. Adopt separation between useful output and inspection, rather than permanently displaying everything together.
  - https://github.com/langgenius/dify/blob/main/web/app/components/workflow/run/index.tsx

## WorthPilot application

1. A quiet single-column canvas replaces the equally prominent request/execution columns. The empty state explains the three supported actions: constrain, compare with evidence, revise.
2. Budget, purpose, market and currency remain explicit. Advanced configuration is collapsed, but its summary shows the current RAM/storage/condition constraints. Hidden validation errors reopen their controls.
3. A run overview shows real status, counts and the latest persisted event. Published results come before request editing and workflow inspection. The complete candidate table is optional when recommendations exist; without recommendations, it starts open so rejection/unknown reasons remain visible. No synthetic percentage or completion stages are added.
4. Workflow starts collapsed for each selected run. Expanding reveals the existing persisted DAG, reviewer, audit, limits and events. Folding never cancels, submits, restarts or changes the run; updates do not force the panel open.
5. Source diagnostics and historical receipts move behind a separate disclosure. Current-mode labels, selected-source/model blockers, run errors, clarification/cancel actions and the incomplete-DAG summary remain outside folded workflow details.
6. Preferences stay opt-in; opening configuration does not apply or save them. There is no added free-form chatbot or unsupported buying action.

## Verification scope

Use the existing isolated demo/scripted Playwright stack and mocked frontend tests. Never submit a live task just to inspect a visual change. Passing these UI checks does not change the failed/incomplete historical live DAG acceptance.
