# 小红书公开体验补充：只读 MCP 接入边界

核对日期：2026-12-23。**本次完成的是源码核对、适配器与离线合同测试，不是小红书真实登录联调成功。**

本模块不替代任何商品报价来源，也不向商品规格核验写入事实。它只返回用户公开笔记中的很短原文摘录，作为主观体验和待核实风险线索。笔记中的价格、内存、续航等即使有数字，也不能变成报价、具体 SKU 参数、硬条件通过依据或已证实风险。

## 1. 核对的一手资料

- 平台官方 robots：<https://www.xiaohongshu.com/robots.txt>。本次读取的 `User-agent: *` 段为 `Disallow: /`。不能将公开网页可见、账号已登录或第三方 MCP 能运行，理解为平台允许自动采集。本应用不直接抓取平台网页，也不能把第三方服务作为绕过访问控制的方式。
- 平台官方开放平台：<https://open.xiaohongshu.com/>。这是官方入口，**不是本适配器使用的 MCP 端点**；未从该页面获得公开笔记 MCP 的官方授权承诺。
- 官方协议入口：<https://agree.xiaohongshu.com/h5/terms/ZXXY20220331001/-1>。本次仅取得动态页面外壳，没有取得可完整核对的协议正文，因此不宣称已完成平台协议或笔记保存权利审查。
- MCP 官方 Streamable HTTP 规范：<https://modelcontextprotocol.io/specification/2025-06-18/basic/transports>。适配器执行初始化、初始化通知、工具目录核对和 JSON-RPC 工具调用；处理 JSON 与有界 SSE 返回，携带协商后的协议版本及服务端会话头。
- 第三方维护项目：<https://github.com/xpzouying/xiaohongshu-mcp>。**不是小红书官方 MCP，也不是官方购物 API。** 本次通过 `git ls-remote` 确认并按以下 revision 阅读源码：`7f0fe84a319b66d4226d9a71373406b663ffe67c`。未安装、启动或执行该项目。

具体源码：

- [工具名称和输入结构](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/mcp_server.go)
- [登录、搜索、详情的结果包装](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/mcp_handlers.go)
- [HTTP MCP 路由](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/routes.go)
- [服务鉴权](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/middleware.go)
- [笔记搜索及详情字段](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/xiaohongshu/types.go)
- [服务层搜索返回](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/service.go)
- [详情最外层返回](https://github.com/xpzouying/xiaohongshu-mcp/blob/7f0fe84a319b66d4226d9a71373406b663ffe67c/types.go)

因此应用方法和真实远端工具名有意不同：

| 应用方法 | 远端工具及参数 | 读取结果 |
| --- | --- | --- |
| `check_login_status()` | `check_login_status`, `{}` | 一个 text 内容块，严格识别 `✅ 已登录` 或 `❌ 未登录` 的首行 |
| `search_notes(query, approved_terms)` | `search_feeds`, `{"keyword": query}` | JSON 文本中的 `feeds[].id / xsecToken / modelType / noteCard.displayTitle` |
| `get_note_detail(note_id, approved_terms)` | `get_feed_detail`, `{"feed_id": note_id, "xsec_token": ephemeral_token, "load_all_comments": false}` | JSON 文本中的 `feed_id / data.note.noteId / title / desc` |

适配器没有向服务发送 `search_notes` 或 `get_note_detail` 这两个虚构的远端名称。部署版本工具名、参数结构、登录文本或返回结构有变动时明确报协议错误，不猜另一套接口。

## 2. 主任务接线

独立配置与证据定义在 `backend/src/worthpilot/xiaohongshu.py`，不需要修改全局 Settings 或 domain。主任务可将结果映射到单独的 `ExperienceNote`；不要让 domain 反向导入本适配器，以免与现有 adapters 导入形成循环。

```python
from worthpilot.xiaohongshu import XhsConfig, XiaohongshuAdapter

if request.include_experiences:
    adapter = XiaohongshuAdapter(
        XhsConfig(
            enabled=settings.allow_xhs_calls,
            mcp_url=settings.xhs_mcp_url,
            auth_token=settings.xhs_mcp_token,
            access_approved=settings.xhs_access_approved,
            storage_approved=settings.xhs_storage_approved,
        ),
        client,
    )
    notes = await adapter.collect(
        query="ThinkPad X1 Carbon Gen 12 体验",
        approved_terms=["ThinkPad", "X1 Carbon Gen 12"],
    )
```

这里的品牌型号仅演示调用语法，**不是返回过真实笔记的查询记录**。实际查询由主任务从已取得的商品身份信息构造；身份不足时跳过补充，不让模型随意挑宽泛词来假装匹配。

- `include_experiences=False` 时不要调用适配器，包括登录检查；该项未选中不能产生任何 HTTP。
- 客户端必须由调用方传入。适配器不创建自己的 client，不关闭传入 client，不调用模型网关，也不自动重试。
- 使用专用 `httpx.AsyncClient`，建议 `trust_env=False`、`follow_redirects=False`、transport retries 为 0。主任务通过该 client 的 async request hook 预留共享工具预算；初始化和通知都经过同一 hook。不要在 hook 中记录请求正文、认证头、会话头或远端原始响应。
- 每次运行单独创建 adapter；重建实例不能重置主任务的持久化总预算。同一实例拒绝并发操作，避免令牌引用互相污染。
- `auth_token` 是用户自有 MCP 服务的可选 Bearer 令牌，不是平台 cookie；其默认值为空，序列化配置时不包含它。空地址和 disabled 均明确阻塞。
- 仅接受显式 `/mcp` 地址；远程地址必须 HTTPS，HTTP 仅允许回环地址。禁止地址内嵌认证、查询令牌、fragment 和重定向。
- `access_approved` 与 `storage_approved` 必须分别由用户确认，默认 false。这两个本地标记**不是**平台授予的访问权或存储许可；未完成实际授权核查时保持关闭。

### 配置及上限

| 字段 | 默认值 | 边界 |
| --- | --- | --- |
| `enabled` | `False` | 明确选择才启用 |
| `mcp_url` | `None` | `""` 同样视为未配置 |
| `access_approved` / `storage_approved` | `False` | 任一缺失都在网络前阻塞 |
| `auth_token` | 空 `SecretStr` | 可选用户自有 MCP 认证 |
| `timeout_seconds` | 15 | 每个实际 HTTP 的墙钟上限，最大 60 |
| `operation_timeout_seconds` | 60 | 一次公开方法整体墙钟上限，最大 120 |
| `max_http_requests` | 12 | 实例生命周期尝试上限，最大 24；包含握手、失败；不因 clear 重置 |
| `max_notes` | 2 | 硬上限 2 |
| `max_response_bytes` | 512000 | 单 HTTP 解码前后保护，硬上限 1000000 |
| `max_excerpt_chars` | 240 | 描述摘录硬上限 400 字符，且最多取清理后正文的一半，短笔记也不全文复制；标题另限 120 |

一次首次 `collect()` 返回两条笔记正常需要最多 **7 次 HTTP**：initialize、initialized 通知、tools/list、检查登录、一次搜索、两次详情。没有合适笔记通常 5 次；未登录 4 次后停止；未配置/授权缺失为 0。不会翻页、补搜、滚动评论、下载媒体或自动重连。`http_attempts` 是保守尝试计数，若共享 hook 拒绝发送，该次本地尝试仍计数，但不能宣称发生了真实网络访问。

## 3. 输出模型及用途

`collect(query: str, approved_terms: list[str] | tuple[str, ...]) -> list[PublicNoteEvidence]`，最多两项。

- 识别与追溯：`evidence_id`、`note_id`、`source_url`、UTC `observed_at`。
- 最小摘录：`title`、`excerpt`、`matched_terms`、`source_fields`、`mentioned_topics`。
- 固定来源语义：`source_kind="xiaohongshu_public_note"`、`evidence_kind="subjective_experience"`、`trust="unverified_author_claim"`、`match_basis="explicit_terms_only"`。
- 固定约束：`content_is_untrusted=True`、`usable_for_constraints=False`、`product_identity_verified=False`。
- 没有价格、币种、RAM、SSD、库存、SKU 或约束通过字段；报告必须把它放在主观体验区，不并入商品事实 evidence 或确定性核验。

`approved_terms` 最多六个，必须由调用方确认，至少包含具体型号或代际编号；仅品牌或仅内存容量会拒绝。搜索标题与最终保存的标题/摘录都需要满足全部词，英文数字边界严格匹配，例如 Gen 12 不匹配 Gen 120/12s。算法刻意保守：省略型号、超出短摘录的型号、只有泛品牌内容的笔记可能被丢弃。

即使全部词出现，也**不证明笔记讨论同一配置或 SKU**，更不证明作者真实使用过商品。`mentioned_topics` 只是原文出现了“续航/发热/噪音/售后/卡顿/故障”等词，并不是情感判断或风险已经存在；“没有发热”同样只能标为提及发热。

来源 URL 只含规范 note ID，不包含访问令牌。这个干净链接可能要求用户自己登录或在平台内搜索；不能保证匿名点击即可打开，不能为提高可访问性把 `xsec_token` 再存入链接。

## 4. 安全、保留与阻塞

- 白名单只有 `check_login_status / search_feeds / get_feed_detail`。永不调用扫码、写笔记、评论、点赞、收藏、用户主页、消息通知、cookie 管理等工具。
- `load_all_comments=False` 是源码核实的默认详情方式，服务仍可能附带首批评论。适配器不滚动/展开评论，所有评论字段立即丢弃，不存储、不转交模型或 UI。所核对接口没有“完全不返回评论”的独立参数，不编造该能力。
- `xsec_token` 只保留为 adapter 内存里的 SecretStr 引用，最多两个，120 秒过期；只有同次搜索 ID 可以读详情，一次性消费，collect 完成、错误或取消时清除。不得将 adapter 内部状态放入 LangGraph checkpoint、工具事件或日志。
- 输出按字段白名单构造。不复制作者身份、头像、IP 地域、互动数、评论、媒体链接、原始响应；描述中的已知令牌、外链、邮箱、明显手机号和敏感赋值字段进行脱敏。不是对任意自然语言个人信息的完美匿名化保证。
- 不自动写文件、数据库或缓存。调用方若保存短摘录，需要真实保存许可、与任务一致的访问控制、删除/过期机制，不能借用商品价格的缓存政策。未确认权限时只报告阻塞。
- JSON 深度、单页条目数、工具数、HTTP 大小和总墙钟均有限制。错误仅暴露安全分类，不回传原始上游错误文本。不静默切换 fixture 或 demo。
- `health()` 不联网，给出状态、登录状态、阻塞码、尝试计数和能力限制。`check_login_status()` 会联网，只返回 bool；未登录后 `collect()` 抛 `SourceError("login_required", ...)`，不触发任何登录流程。
- 常见阻塞码：`not_configured`、`access_not_approved`、`storage_not_approved`、`login_required`、`authorization_denied`；失败码另有 `rate_limited`、`budget_exhausted`、`timeout`、`source_error`、`protocol_error`、`parse_error`。
- 空列表只说明本次搜索没有满足保守匹配的可用摘录，不表示“该商品没有风险”。HTTP、登录、协议错误必须在报告中显示为补充来源失败/阻塞，而不是转换成“没有负面评价”。

## 5. 验证及未解决前提

合同测试：

```bash
backend/.venv/bin/pytest -q backend/tests/test_xiaohongshu.py
backend/.venv/bin/ruff check backend/src/worthpilot/xiaohongshu.py backend/tests/test_xiaohongshu.py
```

测试使用 `httpx.MockTransport` 和自行构造的数据，覆盖真实源码规定的 JSON-RPC、会话、JSON/SSE、工具目录、登录文本、搜索/详情包装；同时检查共享 request hook、两条上限、匹配、脱敏、HTTP 错误、超时、预算、禁止工具和错误不回退。**这些是离线合同结果，不是平台联调记录。**

当前外部阻塞：没有为本子任务提供或验证用户控制的 MCP 服务地址、已登录会话、实际平台访问及保存许可；本任务未从其他项目读取任何 cookie，也未请求二维码、启动第三方服务或消耗任何模型调用。因此不能宣称已抓取真实笔记、已接通小红书生产来源或完成该来源端到端验收。后续只能在用户明确提供合规服务及权限后做有界只读验收，并如实记录请求次数和取得的 note ID，而非重新安装未知服务碰运气。

## 6. 2026-12-26：F3 本地小红书 MCP 授权后研究（已实现，未真实联网验证）

状态：**已实现**，仅离线测试通过；本机没有运行真实的本地小红书 MCP 服务，也没有真实登录态或真实笔记读取记录。PRD 要求不得绕过登录、验证码和平台风控，本实现遵守。

流程：

1. 用户表达研究意图（如“看看小红书上的使用体验”）时，先发出 `xhs_research` 授权请求，解释 Why / What happens / Sign-in（使用本地已登录 MCP 服务、只读公开笔记、不代登录、不扫码、不读其他项目凭证、不绕过登录/验证码/风控）。用户同意前不连接 MCP。
2. 同意后由 `worthpilot.research` 执行：从授权 scope 里用户消息命中的品类/用途词（词表 `research_match_terms`，最多 6 个）构造查询，调用既有只读适配器 `XiaohongshuAdapter.research(query, terms)`，最多返回 2 条带真实帖子链接的笔记。
3. 回复只展示标题、匹配词、提及话题、短摘录与真实帖子链接，并明确“主观、未核实、不是规格”，不进入价格/规格硬条件；同时询问是否继续查价格。
4. 无匹配词时返回 `needs_terms`，请用户给出品类或用途，不发送搜索；Demo 模式、未配置、未确认访问/存储许可、未登录或授权被拒时返回阻塞说明，不编造笔记、不跳去京东登录。
5. 授权记录在执行后标记 `executed_at`；执行失败或阻塞时按既有规则处理。

模块：`worthpilot.research`（`run_research`、`research_reply`、`research_attempted`、`complete_research_consent`、`research_terms_from_message`）。聊天与 API 的 consent-reply 均接入。

离线验证：`backend/tests/test_research.py`（假适配器，不联网）。不证明真实 MCP 服务可用、已登录或真实返回结构；部署版本变化时明确报错，不猜接口。
