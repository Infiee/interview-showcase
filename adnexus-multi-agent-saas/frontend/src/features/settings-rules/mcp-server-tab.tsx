import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Check, Copy, Loader2, Play, PlugZap, Wrench } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { useAuthStore } from '@/stores/auth-store'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

interface McpToolItem {
  name: string
  description: string
  inputSchema: Record<string, unknown>
}

interface McpInfoResponse {
  server_name: string
  server_version: string
  protocol_version: string
  status: string
  endpoint_url: string
  backend_direct_url: string
  is_internal: boolean
  tools: McpToolItem[]
  client_configs: {
    cursor_mcp_json: string
    claude_code_cli: string
  }
}

const SAMPLE_RPC_PAYLOADS: Record<
  string,
  { label: string; method: string; params?: Record<string, unknown> }
> = {
  tools_list: {
    label: 'tools/list（枚举 MCP 工具清单）',
    method: 'tools/list',
    params: {},
  },
  quote_check: {
    label: 'tools/call · adnexus_calculate_quote（短剧 CPS 75% 超限评估）',
    method: 'tools/call',
    params: {
      name: 'adnexus_calculate_quote',
      arguments: {
        product_category: '短剧CPS',
        billing_mode: 'CPS',
        requested_rate: 75,
        daily_budget: 30000,
        requires_guarantee: false,
      },
    },
  },
  rag_search: {
    label: 'tools/call · adnexus_search_knowledge（检索 S2S 回传规范）',
    method: 'tools/call',
    params: {
      name: 'adnexus_search_knowledge',
      arguments: {
        query: 'S2S Postback 回调签名',
        top_k: 2,
      },
    },
  },
  list_alerts: {
    label: 'tools/call · adnexus_list_active_alerts（获取最新风控告警）',
    method: 'tools/call',
    params: {
      name: 'adnexus_list_active_alerts',
      arguments: {
        limit: 3,
      },
    },
  },
}

export function McpServerTab() {
  const token = useAuthStore((s) => s.auth.accessToken)
  const [selectedPreset, setSelectedPreset] = useState<string>('quote_check')
  const [rpcOutput, setRpcOutput] = useState<string>('')
  const [copied, setCopied] = useState(false)

  const { data } = useQuery({
    queryKey: ['mcp-server-info'],
    queryFn: async () => (await api.get<McpInfoResponse>('/mcp/info')).data,
  })

  const invokeMutation = useMutation({
    mutationFn: async (presetKey: string) => {
      const preset = SAMPLE_RPC_PAYLOADS[presetKey] ?? SAMPLE_RPC_PAYLOADS.tools_list
      const reqBody = {
        jsonrpc: '2.0',
        id: Date.now(),
        method: preset.method,
        params: preset.params ?? {},
      }
      const res = await fetch('/mcp', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify(reqBody),
      })
      const json = await res.json()
      return { reqBody, status: res.status, response: json }
    },
    onSuccess: (result) => {
      setRpcOutput(JSON.stringify(result, null, 2))
      toast.success('MCP JSON-RPC 2.0 联调调用成功')
    },
    onError: (err) => {
      setRpcOutput(String(err))
      toast.error('MCP 调用失败')
    },
  })

  const copyConfig = async () => {
    if (!data?.client_configs.cursor_mcp_json) return
    try {
      await navigator.clipboard.writeText(data.client_configs.cursor_mcp_json)
      setCopied(true)
      toast.success('已复制 mcp.json 客户端配置')
      setTimeout(() => setCopied(false), 1800)
    } catch {
      toast.error('复制失败，请手动复制')
    }
  }

  return (
    <div className='mt-4 space-y-4'>
      <Card>
        <CardHeader className='flex flex-row flex-wrap items-center justify-between gap-3'>
          <div className='space-y-1'>
            <CardTitle className='flex items-center gap-2 text-sm font-semibold'>
              <PlugZap className='h-4 w-4 text-[#C96442]' />
              Model Context Protocol (MCP) 标准协议端点
            </CardTitle>
            <CardDescription className='text-xs'>
              通过标准 Streamable HTTP (JSON-RPC 2.0) 对外暴露 AdNexus 混合检索、确定性刊例算价与异常告警工具，支持 Cursor / Claude Desktop / 外部 Agent 生态无缝挂载。
            </CardDescription>
          </div>
          <Badge
            variant='outline'
            className='border-emerald-200 bg-emerald-50 font-num text-[11px] text-[#167A4B]'
          >
            {data?.status === 'online' ? '● MCP Online' : '连接中'} · Protocol{' '}
            {data?.protocol_version ?? '2025-03-26'}
          </Badge>
        </CardHeader>

        <CardContent className='space-y-4'>
          <div className='grid gap-3 rounded-xl border border-stone-200/80 bg-[#FAF9F5] p-3.5 text-xs md:grid-cols-3'>
            <div>
              <div className='text-[11px] text-muted-foreground'>服务标识</div>
              <div className='mt-0.5 font-mono font-medium text-stone-900'>
                {data?.server_name ?? 'adnexus-alliance-mcp'} v
                {data?.server_version ?? '1.0.0'}
              </div>
            </div>
            <div>
              <div className='text-[11px] text-muted-foreground'>
                Streamable HTTP 端点
              </div>
              <div className='mt-0.5 font-mono text-stone-900'>
                {data?.endpoint_url ?? 'http://localhost:3000/mcp'}
              </div>
            </div>
            <div>
              <div className='text-[11px] text-muted-foreground'>
                CLI 一键挂载命令
              </div>
              <div className='mt-0.5 truncate font-mono text-[11px] text-stone-700'>
                {data?.client_configs.claude_code_cli ??
                  'claude mcp add --transport http adnexus http://localhost:3000/mcp'}
              </div>
            </div>
          </div>

          {/* Client mcp.json snippet */}
          <div className='space-y-1.5'>
            <div className='flex items-center justify-between'>
              <span className='text-xs font-medium text-stone-700'>
                Cursor / Claude Desktop `mcp.json` 接入配置
              </span>
              <Button
                size='sm'
                variant='outline'
                className='h-7 gap-1 text-xs'
                onClick={copyConfig}
              >
                {copied ? (
                  <Check className='h-3 w-3 text-[#167A4B]' />
                ) : (
                  <Copy className='h-3 w-3' />
                )}
                {copied ? '已复制' : '复制配置'}
              </Button>
            </div>
            <pre className='overflow-auto rounded-lg border border-stone-200 bg-stone-50 p-3 font-mono text-[11px] text-stone-800'>
              {data?.client_configs.cursor_mcp_json ?? '加载中...'}
            </pre>
          </div>
        </CardContent>
      </Card>

      {/* Registered Tools List */}
      <Card>
        <CardHeader>
          <CardTitle className='flex items-center gap-2 text-sm font-semibold'>
            <Wrench className='h-4 w-4 text-[#C96442]' />
            已暴露 MCP Tools 清单 ({data?.tools.length ?? 3})
          </CardTitle>
        </CardHeader>
        <CardContent className='grid gap-3 md:grid-cols-3'>
          {(data?.tools ?? []).map((tool) => (
            <div
              key={tool.name}
              className='space-y-2 rounded-xl border border-stone-200/80 bg-[#FAF9F5]/60 p-3.5 text-xs'
            >
              <code className='rounded bg-white px-2 py-0.5 font-mono text-[11px] font-semibold text-[#C96442] ring-1 ring-stone-200'>
                {tool.name}
              </code>
              <p className='leading-relaxed text-stone-600'>
                {tool.description}
              </p>
              <pre className='max-h-28 overflow-auto rounded bg-white p-2 font-mono text-[10px] text-stone-700 ring-1 ring-stone-100'>
                {JSON.stringify(tool.inputSchema, null, 2)}
              </pre>
            </div>
          ))}
        </CardContent>
      </Card>

      {/* Live JSON-RPC 2.0 Sandbox Tester */}
      <Card>
        <CardHeader>
          <CardTitle className='text-sm font-semibold'>
            在线 JSON-RPC 2.0 协议联调沙盒
          </CardTitle>
          <CardDescription className='text-xs'>
            向 <code className='font-mono'>POST /mcp</code> 发送真实 MCP 协议报文，同步记录至多 Agent 调度流水与 Langfuse Trace。
          </CardDescription>
        </CardHeader>
        <CardContent className='space-y-3'>
          <div className='flex flex-wrap items-center gap-2'>
            <Select value={selectedPreset} onValueChange={setSelectedPreset}>
              <SelectTrigger className='w-full text-xs sm:w-[420px]'>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {Object.entries(SAMPLE_RPC_PAYLOADS).map(([k, item]) => (
                  <SelectItem key={k} value={k} className='text-xs'>
                    {item.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Button
              size='sm'
              disabled={invokeMutation.isPending}
              onClick={() => invokeMutation.mutate(selectedPreset)}
              className='bg-[#C96442] text-xs text-white hover:bg-[#b55838]'
            >
              {invokeMutation.isPending ? (
                <>
                  <Loader2 className='mr-1.5 h-3.5 w-3.5 animate-spin' />
                  发送中...
                </>
              ) : (
                <>
                  <Play className='mr-1.5 h-3.5 w-3.5' />
                  发送 MCP 请求
                </>
              )}
            </Button>
          </div>

          {rpcOutput ? (
            <pre className='max-h-72 overflow-auto rounded-lg border border-stone-200 bg-stone-950 p-3.5 font-mono text-[11px] leading-relaxed text-emerald-300'>
              {rpcOutput}
            </pre>
          ) : null}
        </CardContent>
      </Card>
    </div>
  )
}
