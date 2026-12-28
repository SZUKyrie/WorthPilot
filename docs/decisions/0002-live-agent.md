# ADR 0002: live catalog and structured-action Agent

Status: implemented; on 2026-12-23 a real model + Shop product-data end-to-end acceptance run completed with 4 model / 8 tool requests and a partial report. Other sources' authorization and acceptance status is independent.

The original M1 only let the model rank IDs, which was insufficient for the user's added requirement of a real research Agent. demo is kept as an explicit offline regression mode, but the local startup config switched to live data + live Agent; missing credentials or cost permission cause a block.

The Shop official anonymous read-only MCP catalog was chosen so the live data path does not depend on missing eBay tokens. Only catalog search and details are used; no trading. The MCP transport uses httpx JSON-RPC against the fixed official endpoint; no generic arbitrary-service executor.

Wanqing configuration comes from the explicitly specified current Codex config, with credentials still referenced via its env_key. Native tool round-trip actually returned HTTP 400, so the chosen path was the verified "structured action + local tools + new request observation" pattern. The OpenAI SDK keeps the streaming Responses protocol; LangGraph owns the persisted bounded loop. The broken protocol is not presented as fixed.

The model cannot invent facts; facts come from specific-variant evidence and deterministic comparison. Caps: 4 model calls, 12 tool attempts; no unbounded ReAct loop. On failure evidence is kept, with no silent fallback. Parallel DAG, cache reuse, and automatic recovery are not implemented in this increment, so this change is not advertised as completing all of M2.
