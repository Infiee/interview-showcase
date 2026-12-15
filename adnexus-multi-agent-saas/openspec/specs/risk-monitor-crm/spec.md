# risk-monitor-crm Specification

## Purpose
定义 AdNexus 多租户内核隔离底座、小时级异步投放异常盯盘 Agent 与自动化 CRM 跟进流转体系（`database.py`、`monitor_graph.py`、`crm.py`、`sales_graph.py`）的核心行为契约。

## Requirements

### Requirement: Kernel-Level Multi-Tenant Row-Level Security on PostgreSQL 18
平台多租户隔离 MUST 在 PostgreSQL 18 数据库内核层通过 `NOBYPASSRLS` 非特权角色 `ad_saas_app` 及 `ENABLE / FORCE ROW LEVEL SECURITY` 策略强制执行；即使上层应用代码未显式拼接 `WHERE tenant_id = ...`，跨租户数据读取与写入 MUST 被数据库策略自动拦截。

#### Scenario: Non-internal advertiser cannot read or write other tenant rows under RLS
- **WHEN** 使用 `apply_rls_context` 将事务角色设为 `advertiser` 并绑定 `app.current_tenant_id` 为 `xingchen_drama`
- **THEN** 对 `campaigns`、`chat_sessions`、`lead_customers`、`anomaly_alerts` 等受保护业务表的查询结果 MUST 仅返回归属 `xingchen_drama` 的行，绝不包含 `aurora_game` 等其他租户数据
- **AND** `super_admin` 与 `internal_bd` 角色上下文 MUST 具备联盟全盘跨租户管理视角

### Requirement: Traffic Anomaly Detection and Automated CRM SOP Handoff
系统 MUST 支持由 Celery 调度或模拟器触发的投放异常诊断工作流（`run_monitor_workflow`），并在商务谈判识别 S/A 级高意向客户时自动流转至 CRM 建档与跟进 SOP 排期。

#### Scenario: Empty-spend or CVR-drop anomaly creates alert and CRM follow-up SOP
- **WHEN** 小时级监控或仿真器注入空耗（`empty_spend_spike`）、CVR 暴跌或核减异常数据并运行 `run_monitor_workflow`
- **THEN** `monitor_graph` MUST 检出异常并持久化 `AnomalyAlert` 记录，生成诊断简报与跟进 SOP，同时将各节点执行流水写入 `AgentDispatchLog` 并广播至调度总线

#### Scenario: High-intent S or A sales conversation triggers automated CRM handoff
- **WHEN** 商务对话在完成工具执行且无需挂起时识别客户意向等级 `intent_level` 属于 `S` 或 `A` 且尚未触发交接
- **THEN** 状态机 MUST 从 `sales_agent` 自动路由至 `crm_sop_handoff_node`，创建或更新 `LeadCustomer` 档案，去重生成开户与次日跟进 `FollowUpSOP`，并写入 `HighIntentAutoHandoff` 调度日志
