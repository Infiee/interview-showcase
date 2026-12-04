import {
  Activity,
  BarChart3,
  BookOpenText,
  Bot,
  FileCheck2,
  LayoutDashboard,
  MessagesSquare,
  Settings2,
  Users,
} from 'lucide-react'
import { type SidebarData } from '../types'

export const sidebarData: SidebarData = {
  user: {
    name: '林总监',
    email: 'director@adnexus.cn',
    avatar: '',
  },
  teams: [
    {
      name: 'AdNexus 智联商务通',
      logo: Bot,
      plan: '多Agent广告联盟SaaS',
    },
  ],
  navGroups: [
    {
      title: '多 Agent 智能协作',
      items: [
        {
          title: '运营总览看板',
          url: '/',
          icon: LayoutDashboard,
        },
        {
          title: '智能商务工作台',
          url: '/chat-desk',
          badge: 'HITL',
          icon: MessagesSquare,
        },
        {
          title: '多 Agent 调度中枢',
          url: '/orchestrator',
          badge: 'SSE',
          icon: Activity,
        },
        {
          title: '知识库与混合 RAG',
          url: '/knowledge-rag',
          badge: 'RAG',
          icon: BookOpenText,
        },
      ],
    },
    {
      title: '广告联盟业务闭环',
      items: [
        {
          title: '客户 CRM 与 SOP',
          url: '/crm',
          icon: Users,
        },
        {
          title: '投放报表与结算',
          url: '/reports',
          icon: BarChart3,
        },
        {
          title: '甲方入驻与 API 授权',
          url: '/onboarding',
          icon: FileCheck2,
        },
      ],
    },
    {
      title: '模型网关与系统规则',
      items: [
        {
          title: '模型网关与业务规则',
          url: '/settings-rules',
          icon: Settings2,
        },
      ],
    },
  ],
}
