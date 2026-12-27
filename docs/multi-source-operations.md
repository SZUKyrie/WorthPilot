# 多源工作台：当前真实状态与启动前提

日期：2026-12-23。模型权限与购物平台权限是两回事，**不得将 Wanqing token 发往电商或 MCP 服务**。

当前默认引擎已升级 `dag`。本页的真实模型 + Shop 回执仅覆盖历史 `action_loop`，不能当作新版 DAG 验收；新版代码、测试和剩余边界见 `architecture.md`、`testing.md`。真实来源缓存默认关闭。

| 来源 | 角色与市场 | 本次实际验证 | 外部前提 |
| --- | --- | --- | --- |
| Shop 官方目录 | 主商品源之一，SHOP_US / USD | 真实模型 + 商品 + API + worker + 报告已验收；有部分来源错误和未知规格 | 匿名只读 API，显式允许联网 |
| eBay Browse | 可选商品源，EBAY_US / USD | 适配器合同回归通过，未做真实业务联调 | 独立 OAuth token、对应环境与访问/保存权限 |
| 京东联盟 | 实验商品源，JD_CN / CNY | 官方协议 adapter 与合同测试通过，**blocked / 未真实联调** | goods.query 权限、独立 sceneId=2 权限、app key / secret、保存许可 |
| 小红书 MCP | 公开主观体验，不是价格/规格源 | 固定版本第三方 MCP 的只读协议与合同测试通过，**blocked / 未真实联调** | 用户控制且已登录的兼容服务、访问/摘录保存许可，可选服务认证 token |

## 当前可直接运行的核心

本机 `.env` 选择 live/live + Shop，并指向保留了真实验收会话的 `.data/live-acceptance`。三个终端分别运行：

```bash
bash scripts/dev.sh api
bash scripts/dev.sh worker
bash scripts/dev.sh frontend
```

工作台在 `http://127.0.0.1:5173`。进入已有验收会话即可查看真实报告，不需要重新调用模型。历史报价超过 15 分钟会明确提示过期。重新提交才会再次读取现价并产生至多 4 次模型请求；费用由网关计费，应用不虚构金额。

## 京东实验链路

仅在平台实际授予所需权限后，在本机 `.env` 配置（不要将值发到聊天）：

```dotenv
WP_JD_ENDPOINT=https://api.jd.com/routerjson
JD_APP_KEY=<本机填写>
JD_APP_SECRET=<本机填写>
WP_ALLOW_JD_CALLS=true
WP_JD_ACCESS_APPROVED=true
WP_JD_SCENE2_APPROVED=true
WP_JD_STORAGE_APPROVED=true
```

这些布尔标记只是操作者确认，不会向京东自动申请权限。API 和 worker 重启后，在界面明确选择 `JD_CN` / `CNY`。不能将美元预算或 Shop 报价混进该次比较。

当前接口仅能保守证明主站 SKU 链接和标价，不能证明 RAM、硬盘、全新成色等。即便真实查询成功，也可能所有候选都是“未知”、没有推荐；不是让模型猜规格。官方字段变化及已下线 skuId 的处理见 `jd-integration.md`。

## 小红书体验补充

本项目不自动安装或启动第三方 MCP、不获取扫码、不读取其他项目 cookies、不代登录。用户先独立提供经过审查且获准访问公开内容的已登录服务；例如本机兼容服务可能位于 `http://127.0.0.1:18060/mcp`，**这只是配置示例，不代表该服务已经存在**。

```dotenv
WP_XHS_MCP_URL=http://127.0.0.1:18060/mcp
WP_ALLOW_XHS_CALLS=true
WP_XHS_ACCESS_APPROVED=true
WP_XHS_STORAGE_APPROVED=true
```

若自己的 MCP 网关需要认证，另外在本机设置 `XHS_MCP_TOKEN`；这是服务 Bearer token，不是小红书 cookie，更不是模型 token。

在界面勾选体验补充，填写经确认的品牌/具体型号匹配词，例如 `联想`、`ThinkBook 14 G6`。只保存至多两条匹配公开笔记的短摘录，标为作者主观说法、型号关键词匹配，不声称对应同一 SKU。风险话题仅从摘录里的字面关键词标注，不自动判定质量好坏。

笔记原链接不携带 `xsec_token` 或服务令牌；平台可能要求用户在自己的浏览器登录，不能保证匿名直接打开。

此阶段在模型完成商品比较后执行，不修改价格、硬条件、已完成的模型推荐；不再调用模型生成未经证实的评论总结。笔记缺失、未登录、限流、协议不兼容或预算不足，都明确显示；不会说“没有风险”。

协议握手、登录检查、搜索和详情都计入共享 12 次工具尝试预算。第一次最多两条笔记正常需 7 次 HTTP；商品补查或重试较多时可能没有足够预算，报告会说明体验未完成，不偷偷扩大上限。

## 保留与验收

Shop / JD 真实运行，以及启用了体验补充的真实运行，其终止报告、证据与检查点在最后更新时间超过 24 小时后由 API 启动 / worker 清理。UI 可主动清除会话。不自动删除手工诊断回执、截图或备份；不保证磁盘安全擦除。

Shop 端到端回执为 `.data/live-acceptance/receipt.json`，真实界面只读检查截图为 `.data/live-acceptance/live-workbench.png`。京东、小红书、eBay 不共享该验收状态：必须在各自外部前提满足后单独验证，当前不能声称这些来源已取得真实数据。
