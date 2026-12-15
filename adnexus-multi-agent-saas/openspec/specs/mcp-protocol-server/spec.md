# mcp-protocol-server Specification

## Purpose
定义 AdNexus 标准 Model Context Protocol（MCP）Streamable HTTP JSON-RPC 2.0 服务端与控制台调试面板（`mcp/server.py`、`nginx.conf`、`mcp-server-tab.tsx`）的行为契约。

## Requirements

### Requirement: Standard MCP Streamable HTTP JSON-RPC 2.0 Lifecycle
系统 MUST 通过 `GET /mcp`、`POST /mcp`（经 Nginx `:3000/mcp` 反向代理）及 `GET /api/v1/mcp/info` 暴露兼容 MCP `2025-03-26` 规范的 Streamable HTTP JSON-RPC 2.0 服务（服务名 `adnexus-alliance-mcp`），支持标准握手与工具发现调用。

#### Scenario: External or sandbox MCP client completes initialize, tools/list and ping
- **WHEN** MCP 客户端向 `GET /mcp` 发起服务发现探测或向 `POST /mcp` 发送 JSON-RPC 2.0 `initialize`、`ping`、`tools/list`、`resources/list` 或 `prompts/list` 请求
- **THEN** 服务端 MUST 返回协议版本 `2025-03-26`、服务信息 `adnexus-alliance-mcp` 以及已注册的 3 个标准工具清单与 JSON Schema（`adnexus_search_knowledge`、`adnexus_calculate_quote`、`adnexus_list_active_alerts`）

### Requirement: Floor-Price Desensitization and Audit Logging for MCP Tools
所有通过 `/mcp` 暴露的外部工具调用 MUST 继承内部安全护栏与商业机密隔离规则（严禁返回 `channel_floor_quote`），并纳入多 Agent 可观测链路审计。

#### Scenario: MCP adnexus_calculate_quote evaluates red line without leaking floor cost
- **WHEN** 客户端通过 `POST /mcp` 执行 `tools/call` 调用 `adnexus_calculate_quote` 并传入突破商务上限的参数（如短剧 CPS `requested_rate: 75`）
- **THEN** 响应结果的 JSON 载荷 MUST 包含 `requires_supervisor_approval: true` 等脱敏报价评估信息且 MUST NOT 包含 `channel_floor_quote` 字段
- **AND** 服务端 MUST 在 `AgentDispatchLog` 与 Langfuse 中记录一条 `MCPToolCall:adnexus_calculate_quote` 审计观测记录
