# Fixture 使用范围

The project-authored demo names, CPU labels, and purpose text were translated into English on December 24, 2026. Product identifiers, prices, specifications, and synthetic provenance are unchanged. Existing stored evidence is not rewritten.

全部商品由本项目自行构造，CC0-1.0，仅作功能验证；不是真实 eBay 响应或报价，没有虚构商品跳转链接。`authored_at` 是编写日期，`collected_at` 是工具实际读取时间，不能据此称为实时商情。

默认场景：美国市场、USD、标价不超过 1000、全新、16 GB / 512 GB。
Aurora 16 与 Pine 32 通过；Aurora 8 是不同配置，Orbit 为二手，Mist 属性未知，Summit 超预算。
全部费用口径下 Pine 的运费未知，Aurora 的税费未知，均不得宣称符合总预算。

`WP_DEMO_SCENARIO` 只在 demo 生效：`normal`、`partial`（一条详情失败）、`source_failure`（搜索暂时失败）、`stale`（全部证据过期）、`empty`（无匹配）。这些是明确标识的故障注入，不是真实平台故障。
