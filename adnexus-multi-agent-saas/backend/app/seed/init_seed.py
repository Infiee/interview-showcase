import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.agents.dispatch_logger import emit_dispatch_log
from app.agents.sales_graph import process_customer_turn
from app.core.database import AsyncSessionLocal
from app.core.runtime_config import DEFAULT_SALES_PROMPT, DEFAULT_THRESHOLDS, get_runtime_settings
from app.core.security import hash_password
from app.models.ad_ops import (
    AnomalyAlert,
    Campaign,
    Channel,
    HourlyStat,
    PricingPolicy,
    SettlementStatement,
)
from app.models.agent import ChatMessage, ChatSession, KnowledgeDocument, SystemRuleConfig
from app.models.crm import FollowUpSOP, LeadCustomer, OnboardingApplication
from app.models.tenant import AuditLog, Tenant, User
from app.rag.milvus_service import milvus_rag

logger = logging.getLogger(__name__)

KNOWLEDGE_DOCS = [
    {
        "title": "《2026短剧CPS分佣阶梯与核减申诉政策》",
        "category": "短剧CPS政策",
        "visibility": "internal",
        "content": (
            "1. 短剧 CPS 标准分佣刊例为充值流水的 65%（含通道费）；日消耗稳定超过 2 万元且次留达标者，BD 最高可审批至 70% 分佣。\n"
            "2. 超过 70% 分佣或要求保底 ROI 赔付的客户，必须触发主管特批审批流程（Human-in-the-Loop），未经特批禁止口头承诺。\n"
            "3. 结算周期默认 T+3 周结或 T+7 双周结；甲方核减率若超过 15%，系统自动冻结渠道尾款并要求提供设备号/订单归因核减明细，申诉期为 3 个工作日。"
        ),
    },
    {
        "title": "《手游CPA激活归因与次留考核规范》",
        "category": "手游CPA政策",
        "visibility": "internal",
        "content": (
            "1. 仙侠/SLG 手游安卓端 CPA 激活标准刊例为 ¥18.00/激活，BD 让利底线为 ¥15.50/激活；iOS 端标准刊例为 ¥24.00/激活。\n"
            "2. 考核口径：T+1 次日留存率需 >= 28%，若某子渠道次留低于 18% 且设备集中度异常，甲方有权按协议对异常时段转化进行核减。\n"
            "3. 新游首发测试最低日预算门槛为 ¥5,000，测试期 3 天内配备数据监控 Agent 小时级盯盘。"
        ),
    },
    {
        "title": "《S2S实时回调Postback接口对接指南》",
        "category": "技术对接规范",
        "visibility": "public",
        "content": (
            "1. AdNexus 广告联盟采用标准 Server-to-Server (S2S) 异步回调机制追踪 CPA 激活与 CPS 充值事件。\n"
            "2. 甲方需在监测链接中携带联盟宏参数 `click_id={click_id}&campaign_id={campaign_id}`，用户转化后通过 HTTP GET/POST 回调至 "
            "`/api/v1/onboarding/postback?api_key=YOUR_KEY&click_id=...&event_type=pay&amount=99.00`。\n"
            "3. 为防止网络抖动或重复回传导致账目偏差，联盟后台对 (stat_hour, campaign_id, channel_id) 建立唯一幂等键，支持 5xx 重试。"
        ),
    },
    {
        "title": "《流量渠道资源矩阵与适用行业说明》",
        "category": "渠道介绍",
        "visibility": "public",
        "content": (
            "联盟目前聚合四大高转化流量矩阵：\n"
            "1) 穿山甲激励视频聚合：日均曝光 800w+，适合短剧解锁试看、工具 App 拉新，转化稳定。\n"
            "2) 星图短剧私域矩阵：微信生态小程序/公众号矩阵，适合短剧 CPS 充值分佣，首日 ROI 表现优异。\n"
            "3) 应用宝/硬核联盟商店 CPA：高净值手游安卓玩家，次留通常 32%-38%。\n"
            "4) 趣玩积分墙渠道：冲榜与快速起量首选，需严格开启风控监控防止低质刷量。"
        ),
    },
    {
        "title": "《流量渠道反作弊与空耗赔付红线说明》",
        "category": "风控与SLA",
        "visibility": "internal",
        "content": (
            "1. 空耗熔断线：单计划单小时消耗 >= ¥500 且转化数为 0 时，数据监控 Agent 自动标记空耗异常并暂停问题子渠道包。\n"
            "2. 转化骤降预警：CVR 较近 6 小时均值下跌超过 45% 时，立即生成运营简报并推送飞书/企业微信告警群。\n"
            "3. 反作弊赔付：经风控核实属于渠道机刷、模拟器群控导致的无效流量，由联盟先行向渠道追缴并全额免除甲方对应时段账单。"
        ),
    },
    {
        "title": "《2026 广告联盟跨渠道归因防作弊与异常核减仲裁白皮书》",
        "category": "风控与SLA",
        "visibility": "internal",
        "content": (
            "第一章 归因窗口与设备指纹校验规则\n"
            "1. AdNexus 统一执行 7 天点击归因窗口（7d Click-Through）与 24 小时曝光归因窗口（24h View-Through），同一设备 ID 在归因窗口内遵循 Last-Click 末次归因覆盖原则。\n"
            "2. 监测系统实时采集 OAID / IDFA / AndroidID 哈希、客户端 IP 段、User-Agent 与网络类型，禁止任意渠道私自篡改或拼接伪造 click_id。\n\n"
            "第二章 实时反作弊拦截红线（CTIT 与机刷特征）\n"
            "1. CTIT（点击至激活/首充耗时）拦截：安卓端激活 CTIT < 3 秒或短剧小程序首次付费耗时异常集中于 2 秒内，系统自动标记为『疑似前置劫持/脚本机刷』并剔除计费。\n"
            "2. 模拟器与机房 IP 浓度熔断：当单个子渠道包 1 小时内模拟器设备占比 >= 8%，或同一 /24 C 段 IP 聚合转化占比超过 12% 时，数据监控 Agent 立即触发自动熔断，关停该子渠道投放权并通知商务复核。\n\n"
            "第三章 三级结算核减仲裁 SOP\n"
            "1. 绿色通道（核减率 <= 5%）：属于正常自然波动或用户卸载退费，系统自动确认对账单并按账期进入打款队列。\n"
            "2. 抽样复核（5% < 核减率 <= 15%）：客户管理 Agent 自动发起工单，要求渠道侧与甲方交叉核对 10% 抽样设备日志与时段留存曲线，T+2 个工作日内完成定责。\n"
            "3. 红线仲裁（核减率 > 15%）：立即冻结当期渠道尾款结算，甲方须在 72 小时内上传带有原始设备号、订单号及拒付原因码的 CSV 明细清单；若查实为渠道混入积分墙激励假量或黑产群控，联盟先行追缴渠道保证金并全额免除甲方对应异常时段账单；若甲方无明细凭证强行高额核减，由运营总监介入三方仲裁。"
        ),
    },
    {
        "title": "《KA大客户季度阶梯返点、保底ROI特批与账期授信内控细则》",
        "category": "大客户返点机密",
        "visibility": "internal",
        "content": (
            "第一章 季度阶梯返点核算口径（仅内部商务掌握，禁止直接透传全表）\n"
            "1. 消费返点仅统计已确认无争议的净结算流水（扣除高额核减与作弊退款时段），按自然季度累计达标发放：\n"
            "   - 第一档（季度净消耗 >= 50 万元且 < 150 万元）：给予 3.0% 广告金反充额度（不可提现，有效期 90 天）；\n"
            "   - 第二档（季度净消耗 >= 150 万元且 < 300 万元）：给予 6.0% 广告金反充，并赠送穿山甲/星图优质黄金时段优先放量配额；\n"
            "   - 第三档（季度净消耗 >= 300 万元）：可选 9.0% 现金返点冲抵当期应付款，或 12.0% 广告金反充支持。\n"
            "2. 严禁红线：日预算低于 ¥20,000 的普通直客严禁承诺任何形式的现金返点；所有返点协议必须录入合同附件并经财务复核生效。\n\n"
            "第二章 保底 ROI / 次留对赌特批机制（HITL）\n"
            "1. 任何涉及『首日 ROI 保底』『次日留存不达标按比例扣款赔付』的条款，均属于高风险经营承诺，商务 Agent 必须立即挂起并触发主管特批（interrupt）。\n"
            "2. 准入前提：仅限 S 级大客户（合作满 30 天以上且历史履约回款率 100%），单次测试保底赔付上限不得超过首波测试预算的 20%，且必须绑定双周对赌排查窗口。\n\n"
            "第三章 账期授信与逾期熔断规则\n"
            "1. 新签约甲方默认执行『预付充值或 T+3 周结』；合作满两个季度且月均消耗 >= 80 万元的客户，可申请升级至 T+15 月结授信。\n"
            "2. 若客户存在任意账单逾期超过 5 个自然日，风控系统自动冻结其全部在投计划新开预算配额，客户管理 Agent 每日触发催收 SOP，直至财务确认回款到账后自动解封。"
        ),
    },
    {
        "title": "《微信小程序短剧 CPS 支付回传与深度转化事件联调手册》",
        "category": "技术对接规范",
        "visibility": "public",
        "content": (
            "第一章 小程序落地页参数承接规范\n"
            "1. 星图短剧私域矩阵及穿山甲跳转微信小程序时，启动路径统一规范为：`pages/player/index?aid={campaign_id}&cid={click_id}&ch={channel_code}`。\n"
            "2. 甲方小程序必须在 `App.onLaunch` 与 `Page.onLoad` 中第一时间解析 `cid`（即联盟唯一点击 ID）和 `aid`，并写入本地缓存 `wx.setStorageSync('adn_click_ctx', ...)`，缓存有效期不少于 7 天，防止用户次日复访充值时丢失归因。\n\n"
            "第二章 深度付费事件上报与 HMAC 签名校验\n"
            "1. 关键回传事件枚举：`register`（新用户授权）、`unlock_free`（试看前 5 集完成）、`pay_first`（首次单集或全集解锁付费）、`pay_repeat`（复购充值）。\n"
            "2. 金额单位严格以『元（保留两位小数，如 39.90）』上报至 `https://api.adnexus.cn/api/v1/onboarding/postback`，禁止传入『分』导致后台 ROI 虚高 100 倍。\n"
            "3. 生产环境建议开启签名防伪造校验：请求头携带 `X-AdNexus-Signature`，计算公式为 `HMAC-SHA256(api_secret, click_id + \"|\" + timestamp + \"|\" + amount)`，允许服务端时间误差窗口为 ±300 秒。\n\n"
            "第三章 高点击 0 转化（空耗告警）四步自检清单\n"
            "1. 校验微信小程序后台 `request 合法域名` 是否已配置回传域名；\n"
            "2. 检查测试链接宏替换 `{click_id}` 是否被中转落地页静默截断或编码两次；\n"
            "3. 核对订单异步通知（微信支付回调）触发后，是否正确读取了用户首次进入时缓存的 `cid` 而非空字符串；\n"
            "4. 验证服务器 TLS 证书链完整性（需支持 TLS 1.2+），联调前务必在『甲方入驻与 API 授权』页面发送至少 1 次模拟 Postback 验证 HTTP 200 返回。"
        ),
    },
]


async def seed_all_if_empty() -> None:
    """首次启动幂等初始化：租户、账号、刊例底价、渠道、14天投放数据、Milvus 知识库与可演示对话断点."""
    async with AsyncSessionLocal() as db:
        existing_tenant = (await db.execute(select(Tenant).limit(1))).scalar_one_or_none()
        if existing_tenant is not None:
            logger.info("Database already seeded, ensuring Milvus corpus & metadata sync.")
            await _sync_knowledge_corpus_and_milvus(db)
            return

        logger.info("Seeding initial AdNexus SaaS data...")

        # 1. 租户（1个联盟总部 + 2个甲方租户用于验证 PG RLS 隔离）
        t_hq = Tenant(name="AdNexus 智联广告联盟总部", code="alliance_hq", plan_tier="enterprise", monthly_quota_chats=100000, used_chats=1840)
        t_star = Tenant(name="星辰短剧科技有限公司", code="xingchen_drama", plan_tier="pro", monthly_quota_chats=10000, used_chats=420)
        t_game = Tenant(name="极光互动手游发行", code="aurora_game", plan_tier="pro", monthly_quota_chats=10000, used_chats=315)
        db.add_all([t_hq, t_star, t_game])
        await db.flush()

        # 2. 用户（对应 3 个 1-Click 演示视角 + 第2个甲方隔离账号）
        demo_pw = hash_password("AdNexus@2026")
        users = [
            User(tenant_id=t_hq.id, email="director@adnexus.cn", name="林总监", password_hash=demo_pw, role="super_admin", title="联盟运营总监"),
            User(tenant_id=t_hq.id, email="bd@adnexus.cn", name="王商务", password_hash=demo_pw, role="internal_bd", title="短剧/手游商务主管"),
            User(tenant_id=t_star.id, email="chen@xingchen.tv", name="陈总 (星辰短剧)", password_hash=demo_pw, role="advertiser", title="星辰短剧投放负责人"),
            User(tenant_id=t_game.id, email="li@aurora.game", name="李总 (极光手游)", password_hash=demo_pw, role="advertiser", title="极光互动买量总监"),
        ]
        db.add_all(users)
        await db.flush()

        # 3. 运行时规则配置
        db.add_all(
            [
                SystemRuleConfig(
                    config_key="sales_agent_prompt",
                    category="prompt",
                    label="商务对话 Agent 话术与 SOP 规则",
                    value_json={"prompt": DEFAULT_SALES_PROMPT},
                ),
                SystemRuleConfig(
                    config_key="monitor_thresholds",
                    category="threshold",
                    label="数据监控 Agent 空耗/暴跌/核减告警阈值",
                    value_json=DEFAULT_THRESHOLDS,
                ),
                SystemRuleConfig(
                    config_key="llm_config",
                    category="llm",
                    label="主备大模型与硅基流动 RAG 配置",
                    value_json={},
                ),
            ]
        )

        # 4. 流量渠道与刊例底价表
        channels = [
            Channel(name="穿山甲激励视频聚合", code="csj_reward", channel_type="激励视频", base_cost_rate=Decimal("46.00"), quality_score=94),
            Channel(name="星图短剧私域矩阵", code="xingtu_private", channel_type="短剧私域", base_cost_rate=Decimal("48.00"), quality_score=96),
            Channel(name="硬核联盟商店 CPA", code="hardcore_cpa", channel_type="应用商店", base_cost_rate=Decimal("11.80"), quality_score=91),
            Channel(name="趣玩积分墙渠道", code="quwan_wall", channel_type="积分墙", base_cost_rate=Decimal("9.50"), quality_score=78),
        ]
        db.add_all(channels)
        await db.flush()

        policies = [
            PricingPolicy(
                product_category="短剧CPS",
                billing_mode="CPS",
                standard_quote=Decimal("65.00"),
                bd_limit_quote=Decimal("70.00"),
                channel_floor_quote=Decimal("52.00"),
                min_daily_budget=Decimal("5000.00"),
                settlement_cycle="T+3 周结",
                notes="标准65%分佣；BD上限70%；突破70%需主管特批。",
            ),
            PricingPolicy(
                product_category="手游CPA",
                billing_mode="CPA",
                standard_quote=Decimal("18.00"),
                bd_limit_quote=Decimal("15.50"),
                channel_floor_quote=Decimal("12.00"),
                min_daily_budget=Decimal("5000.00"),
                settlement_cycle="T+7 双周结",
                notes="安卓激活标准18元，BD最低让利15.5元，考核次留>=28%。",
            ),
            PricingPolicy(
                product_category="工具App CPA",
                billing_mode="CPA",
                standard_quote=Decimal("8.50"),
                bd_limit_quote=Decimal("7.20"),
                channel_floor_quote=Decimal("5.50"),
                min_daily_budget=Decimal("3000.00"),
                settlement_cycle="T+3 周结",
                notes="实用工具注册激活，支持应用商店与激励视频混投。",
            ),
        ]
        db.add_all(policies)

        # 5. 投放计划
        camp_star_1 = Campaign(
            tenant_id=t_star.id,
            channel_id=channels[1].id,
            name="《霸总归来》短剧小程序CPS主推计划",
            product_category="短剧CPS",
            billing_mode="CPS",
            unit_price=Decimal("65.00"),
            channel_cost_price=Decimal("48.00"),
            daily_budget=Decimal("30000.00"),
            status="active",
        )
        camp_star_2 = Campaign(
            tenant_id=t_star.id,
            channel_id=channels[0].id,
            name="《古镇迷踪》激励视频解锁扩量计划",
            product_category="短剧CPS",
            billing_mode="CPS",
            unit_price=Decimal("68.00"),
            channel_cost_price=Decimal("50.00"),
            daily_budget=Decimal("18000.00"),
            status="active",
        )
        camp_game_1 = Campaign(
            tenant_id=t_game.id,
            channel_id=channels[2].id,
            name="《苍穹剑影》仙侠手游安卓CPA首测",
            product_category="手游CPA",
            billing_mode="CPA",
            unit_price=Decimal("18.00"),
            channel_cost_price=Decimal("12.20"),
            daily_budget=Decimal("25000.00"),
            status="active",
        )
        camp_game_2 = Campaign(
            tenant_id=t_game.id,
            channel_id=channels[3].id,
            name="《苍穹剑影》积分墙冲榜测试计划",
            product_category="手游CPA",
            billing_mode="CPA",
            unit_price=Decimal("16.00"),
            channel_cost_price=Decimal("10.50"),
            daily_budget=Decimal("10000.00"),
            status="active",
        )
        db.add_all([camp_star_1, camp_star_2, camp_game_1, camp_game_2])
        await db.flush()

        # 6. 近 14 天投放统计数据（每日汇总点 + 最近 6 小时细粒度点）
        now_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        rng = random.Random(2026)
        stat_rows: list[HourlyStat] = []
        all_camps = [camp_star_1, camp_star_2, camp_game_1, camp_game_2]

        for day_offset in range(13, 0, -1):
            day_dt = now_hour - timedelta(days=day_offset)
            for camp in all_camps:
                imp = rng.randint(120000, 260000)
                clk = int(imp * rng.uniform(0.024, 0.038))
                conv = int(clk * rng.uniform(0.042, 0.068))
                if camp.billing_mode == "CPS":
                    spend = Decimal(str(round(conv * rng.uniform(52, 78), 2)))
                    cost = Decimal(str(round(float(spend) * rng.uniform(0.68, 0.75), 2)))
                else:
                    spend = Decimal(str(round(conv * float(camp.unit_price), 2)))
                    cost = Decimal(str(round(conv * float(camp.channel_cost_price), 2)))
                profit = spend - cost
                stat_rows.append(
                    HourlyStat(
                        tenant_id=camp.tenant_id,
                        campaign_id=camp.id,
                        channel_id=camp.channel_id,
                        stat_hour=day_dt,
                        impressions=imp,
                        clicks=clk,
                        conversions=conv,
                        spend=spend,
                        channel_cost=cost,
                        gross_profit=profit,
                        roi=Decimal(str(round(float(spend) / max(float(cost), 1), 2))),
                        cvr=Decimal(str(round(conv / max(clk, 1), 4))),
                    )
                )

        # 最近 4 小时点（排除当前小时，留给模拟器注入测试）
        for h_offset in range(4, 0, -1):
            h_dt = now_hour - timedelta(hours=h_offset)
            for camp in all_camps:
                imp = rng.randint(25000, 48000)
                clk = int(imp * 0.03)
                conv = int(clk * 0.05)
                spend = Decimal(str(round(conv * (60.0 if camp.billing_mode == "CPS" else float(camp.unit_price)), 2)))
                cost = Decimal(str(round(float(spend) * 0.71, 2)))
                stat_rows.append(
                    HourlyStat(
                        tenant_id=camp.tenant_id,
                        campaign_id=camp.id,
                        channel_id=camp.channel_id,
                        stat_hour=h_dt,
                        impressions=imp,
                        clicks=clk,
                        conversions=conv,
                        spend=spend,
                        channel_cost=cost,
                        gross_profit=spend - cost,
                        roi=Decimal(str(round(float(spend) / max(float(cost), 1), 2))),
                        cvr=Decimal(str(round(conv / max(clk, 1), 4))),
                    )
                )
        db.add_all(stat_rows)

        # 7. 结算预报表（含 1 条核减差异 21.4% 预警单）
        today = datetime.now(UTC).date()
        db.add_all(
            [
                SettlementStatement(
                    tenant_id=t_star.id,
                    campaign_id=camp_star_1.id,
                    period_start=today - timedelta(days=7),
                    period_end=today - timedelta(days=1),
                    channel_conversions=1840,
                    advertiser_valid_conversions=1792,
                    deduction_rate=Decimal("2.61"),
                    gross_amount=Decimal("119600.00"),
                    net_payable=Decimal("116480.00"),
                    channel_cost_amount=Decimal("84224.00"),
                    net_profit=Decimal("32256.00"),
                    status="confirmed",
                    discrepancy_note="核减率 2.61% 在正常波动范围内，双方已确认对账。",
                ),
                SettlementStatement(
                    tenant_id=t_game.id,
                    campaign_id=camp_game_2.id,
                    period_start=today - timedelta(days=7),
                    period_end=today - timedelta(days=1),
                    channel_conversions=980,
                    advertiser_valid_conversions=770,
                    deduction_rate=Decimal("21.43"),
                    gross_amount=Decimal("15680.00"),
                    net_payable=Decimal("12320.00"),
                    channel_cost_amount=Decimal("10290.00"),
                    net_profit=Decimal("2030.00"),
                    status="disputed",
                    discrepancy_note="积分墙渠道次留低于 18% 导致甲方核减 21.43%，超出 15% 红线，等待申诉复核。",
                ),
            ]
        )

        # 8. 初始告警
        db.add(
            AnomalyAlert(
                tenant_id=t_game.id,
                campaign_id=camp_game_2.id,
                channel_id=channels[3].id,
                alert_type="deduction_dispute",
                severity="high",
                title="【结算核减预警】《苍穹剑影》积分墙测试计划核减率达 21.4%",
                diagnosis_brief="数据监控Agent诊断：渠道上报 980 激活而极光手游仅认 770 有效激活，核减率超 15% 红线，已自动创建渠道对账复核 SOP。",
                metric_snapshot={"deduction_rate": 21.43, "channel_conversions": 980, "valid_conversions": 770},
                status="open",
                notified_webhook=False,
            )
        )

        # 9. CRM 客户档案、SOP 跟进与甲方入驻开户申请
        lead_star = LeadCustomer(
            tenant_id=t_star.id,
            company_name="星辰短剧科技有限公司",
            contact_name="陈总",
            contact_channel="商务工作台",
            product_category="短剧CPS",
            billing_mode="CPS",
            target_quote=Decimal("75.00"),
            daily_budget=Decimal("30000.00"),
            kpi_target="首日ROI >= 1.15",
            intent_level="S",
            tags=["短剧CPS", "S级大预算", "要求高分佣特批"],
            long_term_memory="历史沟通偏好：看重微信生态私域矩阵量级，对分佣比例较敏感（曾要求75%），结算周期希望 T+3。",
            risk_level="low",
            stage="pending_approval",
            contract_expire_at=datetime.now(UTC) + timedelta(days=11),
        )
        lead_game = LeadCustomer(
            tenant_id=t_game.id,
            company_name="极光互动手游发行",
            contact_name="李总",
            contact_channel="企业微信对接",
            product_category="手游CPA",
            billing_mode="CPA",
            target_quote=Decimal("18.00"),
            daily_budget=Decimal("25000.00"),
            kpi_target="次留 >= 28%",
            intent_level="A",
            tags=["手游CPA", "考核次留", "积分墙扣量争议"],
            long_term_memory="极光互动对硬核商店流量满意，但对积分墙次留敏感，近期出现21.4%核减争议。",
            risk_level="high",
            stage="active_delivery",
            contract_expire_at=datetime.now(UTC) + timedelta(days=65),
        )
        db.add_all([lead_star, lead_game])
        await db.flush()

        db.add_all(
            [
                FollowUpSOP(
                    tenant_id=t_star.id,
                    lead_id=lead_star.id,
                    title="星辰短剧框架合同 11 天后到期，跟进年度返点续签",
                    action_type="renewal_reminder",
                    due_at=datetime.now(UTC) + timedelta(days=1),
                    status="pending",
                    assigned_agent="客户管理Agent",
                    notes="客户日预算 3 万元，属于 S 级核心盘，建议提前锁定 Q1 排期。",
                ),
                FollowUpSOP(
                    tenant_id=t_game.id,
                    lead_id=lead_game.id,
                    title="拉取积分墙次留核减明细，与渠道对账申诉",
                    action_type="risk_check",
                    due_at=datetime.now(UTC) + timedelta(hours=3),
                    status="pending",
                    assigned_agent="客户管理Agent",
                    notes="核减率 21.43%，需在 3 个工作日内完成设备号排查。",
                ),
            ]
        )

        db.add_all(
            [
                OnboardingApplication(
                    tenant_id=t_star.id,
                    company_name="星辰短剧科技有限公司",
                    business_license_no="91310115MA1K8X9021",
                    qualification_status="approved",
                    contract_status="signed",
                    api_key="adn_live_xingchen_8f92a1c3",
                    api_secret="sec_xc_9948120a7b6e",
                    postback_url="https://api.xingchen.tv/callbacks/adnexus",
                    test_callback_count=12,
                    last_callback_at=datetime.now(UTC) - timedelta(hours=2),
                ),
                OnboardingApplication(
                    tenant_id=t_game.id,
                    company_name="极光互动手游发行",
                    business_license_no="91440300MA5D77189X",
                    qualification_status="pending",
                    contract_status="sent",
                    api_key="adn_test_aurora_4b19e0f2",
                    api_secret="sec_au_3319847c1d2a",
                    postback_url="https://track.aurora.game/s2s/postback",
                    test_callback_count=2,
                    last_callback_at=datetime.now(UTC) - timedelta(days=1),
                ),
            ]
        )

        # 10. 知识库文档记录
        for doc in KNOWLEDGE_DOCS:
            db.add(
                KnowledgeDocument(
                    title=doc["title"],
                    category=doc["category"],
                    visibility=doc.get("visibility", "internal"),
                    source_type="seed",
                    chunk_size=420,
                    chunk_overlap=70,
                    content=doc["content"],
                    chunk_count=1,
                    milvus_synced=False,
                )
            )

        # 11. 初始对话会话（1个正常已完成流转 + 1个待真实LangGraph特批中断）
        sess_game = ChatSession(
            tenant_id=t_game.id,
            lead_id=lead_game.id,
            thread_id="thread_aurora_game_001",
            title="极光互动 - 《苍穹剑影》CPA投放洽谈",
            mode="agent_auto",
            intent_level="A",
            extracted_profile={
                "product_category": "手游CPA",
                "billing_mode": "CPA",
                "target_quote": 18.0,
                "daily_budget": 25000,
                "kpi_target": "次留 >= 28%",
            },
        )
        sess_star_interrupt = ChatSession(
            tenant_id=t_star.id,
            lead_id=lead_star.id,
            thread_id="thread_xingchen_drama_vip",
            title="星辰短剧 - 首单75%高分佣特批谈判",
            mode="agent_auto",
            intent_level="S",
            extracted_profile={
                "product_category": "短剧CPS",
                "billing_mode": "CPS",
                "daily_budget": 30000,
            },
        )
        db.add_all([sess_game, sess_star_interrupt])
        await db.flush()

        db.add_all(
            [
                ChatMessage(
                    tenant_id=t_game.id,
                    session_id=sess_game.id,
                    sender_type="customer",
                    sender_name="李总 (极光手游)",
                    content="我们下周上新一款仙侠手游，安卓端希望走 CPA，日预算 2.5 万，要求次留 28% 以上，目前怎么报价？",
                ),
                ChatMessage(
                    tenant_id=t_game.id,
                    session_id=sess_game.id,
                    sender_type="agent",
                    sender_name="商务对话Agent",
                    content="您好李总！欢迎合作。针对仙侠手游安卓端 CPA，我们硬核联盟商店与穿山甲资源次留普遍在 30%~35%，标准刊例价 ¥18.00/激活，T+7 双周结。考虑到您 2.5 万/天的稳定预算，我已自动通知客户管理Agent为您开户并排期 S2S 联调测试！",
                ),
            ]
        )

        db.add(
            AuditLog(
                tenant_id=t_hq.id,
                user_id=users[0].id,
                actor_name=users[0].name,
                actor_role=users[0].role,
                action="SYSTEM_BOOTSTRAP",
                resource_type="tenant",
                resource_id=str(t_hq.id),
                detail={"message": "系统首次启动完成多租户 RLS、刊例策略与演示数据初始化"},
            )
        )
        await db.commit()

        # 先把知识库写入 Milvus，再触发真实的星辰短剧 75% 特批中断会话
        await _sync_knowledge_corpus_and_milvus(db)
        try:
            await process_customer_turn(
                sess_star_interrupt,
                "我们星辰短剧日预算3万元，想走短剧CPS分佣，能不能给我们做到75%分成？同时想了解结算核减怎么申诉？",
            )
        except Exception as exc:
            logger.warning("Pre-seeded LangGraph interrupt turn warning: %s", exc)

        await emit_dispatch_log(
            trace_id="tr_seed_boot",
            tenant_id=t_hq.id,
            source_agent="调度中枢",
            target_agent="全系统Agent集群",
            event_type="SystemBootstrapReady",
            status="success",
            model_used="adnexus-orchestrator",
            payload={"message": "4大核心角色与Milvus混合RAG就绪"},
        )


async def _sync_knowledge_corpus_and_milvus(db) -> None:
    try:
        cfg = await get_runtime_settings(db)
        existing_docs = (await db.execute(select(KnowledgeDocument))).scalars().all()
        by_title = {d.title: d for d in existing_docs}

        for item in KNOWLEDGE_DOCS:
            found = by_title.get(item["title"])
            target_vis = item.get("visibility", "internal")
            if found is None:
                new_doc = KnowledgeDocument(
                    title=item["title"],
                    category=item["category"],
                    visibility=target_vis,
                    source_type="seed",
                    chunk_size=420,
                    chunk_overlap=70,
                    content=item["content"],
                    chunk_count=1,
                    milvus_synced=False,
                )
                db.add(new_doc)
                existing_docs.append(new_doc)
            elif found.visibility != target_vis or found.content != item["content"]:
                found.visibility = target_vis
                found.content = item["content"]
                found.milvus_synced = False
        await db.flush()

        milvus_rag.ensure_collection()
        needs_upgrade = milvus_rag.needs_metadata_upgrade()
        if needs_upgrade:
            milvus_rag.reset_collection()
            for doc in existing_docs:
                doc.milvus_synced = False

        synced_any = False
        for doc in existing_docs:
            if not doc.milvus_synced:
                chunks, _ = await milvus_rag.upsert_document(
                    doc_id=str(doc.id),
                    title=doc.title,
                    category=doc.category,
                    content=doc.content,
                    runtime_cfg=cfg,
                    visibility=doc.visibility,
                    chunk_size=doc.chunk_size,
                    chunk_overlap=doc.chunk_overlap,
                    flush=False,
                )
                doc.chunk_count = chunks
                doc.milvus_synced = True
                synced_any = True
        if synced_any:
            milvus_rag.flush_collection()
        await db.commit()
    except Exception as exc:
        logger.warning("Milvus seed sync deferred: %s", exc)
