# llmops-golden-eval Specification

## Purpose
定义 AdNexus 企业级 LLMOps 全链路可观测中心、官方 FinOps 透明计量、主备流式容灾切换与 12-Case Golden Dataset 自动化回归评测体系（`langfuse_tracing.py`、`llm_gateway.py`、`orchestrator.py`、`evals/suite.py`、`api/v1/evals.py`）的行为契约。

## Requirements

### Requirement: End-to-End Trace Waterfall, Streaming Failover and Official FinOps Metrics
系统 MUST 对接自部署 Langfuse v4 + ClickHouse 26.3 LTS 实现 OpenTelemetry 链路追踪，MUST 支持流式网关主备无缝 Failover 清理残稿，且 MUST 仅展示官方精确拆解的 Token 用量与账户余额、MUST NOT 基于固定单价估算模型金额。

#### Scenario: Primary streaming failure clears draft tokens and fails over seamlessly
- **WHEN** 主大模型通道（如 DeepSeek）在 `stream_with_failover` 流式生成过程中发生超时、限流或网络异常
- **THEN** 网关 MUST 触发 `on_reset` 回调向前端推送 `clear_draft_tokens` 清空半截草稿，并自动切换至备用模型通道（如 `qwen-plus`）重新流式输出
- **AND** 若主备 Key 均未配置或不可用，系统 MUST 降级至确定性规则引擎完成答复，并写入带 `fallback_used` 与错误堆栈上下文的 `AgentDispatchLog`

#### Scenario: Orchestrator dashboard displays paginated traces, token breakdown and official balance
- **WHEN** 内部用户访问 `GET /api/v1/orchestrator/overview` 或打开 `/orchestrator` 调度中枢
- **THEN** 系统 MUST 返回带 `10/30/50` 分页能力的全链路瀑布流 Trace（支持 DeepLink 跳转 Langfuse v4）、四段精确 Token 统计（未命中 / 缓存命中 / 输出 / 今日），以及带 60s 缓存的 DeepSeek 官方 `/user/balance` 实时余额

### Requirement: Automated 12-Case Golden Benchmark Suite with Langfuse v4 Score Write-Back
系统 MUST 内置覆盖核心 Agent 能力的 12 条 Golden Dataset 自动化基准评测套件（`adnexus-golden-eval-v1`），支持一键回归并将量化指标回写至 Langfuse v4 Score API。

#### Scenario: Internal user runs golden benchmark and syncs scores to Langfuse v4
- **WHEN** 内部商务或超级管理员调用 `POST /api/v1/evals/run`（`advertiser` 调用 MUST 返回 HTTP `403`）
- **THEN** `run_golden_eval_suite` MUST 执行全部 12 条基准用例（覆盖混合 RAG `Hit@3 / MRR`、五维槽位准确率、真实 `MemorySaver` 图内 HITL `interrupt()` 拦截率、以及防越狱与底价脱敏护栏拦截率）
- **AND** 系统 MUST 将各维度 `NUMERIC` Score 写入对应 `langfuse_trace_id` 的 Langfuse v4 Trace，并将最新评测报告持久化至 `SystemRuleConfig` 以供 `GET /api/v1/evals/latest` 查询
