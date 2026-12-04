import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, Database, Layers, Loader2, Lock, Play, ShieldCheck } from 'lucide-react'
import { api } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { type DocumentChunksResponse } from './types'

interface ChunkInspectorDrawerProps {
  docId: string | null
  onClose: () => void
  onTestDocInPlayground: (sampleQuery: string) => void
}

export function ChunkInspectorDrawer({
  docId,
  onClose,
  onTestDocInPlayground,
}: ChunkInspectorDrawerProps) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['knowledge-doc-chunks', docId],
    enabled: Boolean(docId),
    queryFn: async () =>
      (await api.get<DocumentChunksResponse>(`/knowledge/documents/${docId}/chunks`)).data,
  })

  const doc = data?.document
  const chunks = data?.chunks ?? []

  return (
    <Sheet open={Boolean(docId)} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side='right' className='flex w-full flex-col gap-0 p-0 sm:max-w-xl'>
        <SheetHeader className='border-b border-border/70 bg-muted/30 px-5 py-4'>
          <div className='flex items-center gap-2 pe-6'>
            <Layers className='h-4 w-4 shrink-0 text-[var(--brand-clay)]' />
            <SheetTitle className='truncate text-sm font-semibold'>
              {doc?.title ?? 'Milvus 切片透视'}
            </SheetTitle>
          </div>
          {doc && (
            <SheetDescription className='flex flex-wrap items-center gap-2 pt-1 text-xs'>
              <Badge variant='outline' className='text-[11px]'>
                {doc.category}
              </Badge>
              <Badge
                variant='outline'
                className={
                  doc.visibility === 'public'
                    ? 'border-[var(--brand-sage)]/30 bg-[var(--brand-sage-soft)] text-[var(--brand-sage)]'
                    : 'border-[var(--brand-clay)]/30 bg-[var(--brand-clay-soft)] text-[var(--brand-clay)]'
                }
              >
                {doc.visibility === 'public' ? (
                  <>
                    <ShieldCheck className='me-1 h-3 w-3' />
                    对外公开
                  </>
                ) : (
                  <>
                    <Lock className='me-1 h-3 w-3' />
                    内部机密
                  </>
                )}
              </Badge>
              <span className='font-num text-[11px] text-muted-foreground'>
                chunk_size {doc.chunk_size} · overlap {doc.chunk_overlap} · 共 {chunks.length} 片
              </span>
            </SheetDescription>
          )}
        </SheetHeader>

        <div className='min-h-0 flex-1 overflow-x-hidden overflow-y-auto p-5'>
          {isLoading ? (
            <div className='flex h-48 items-center justify-center gap-2 text-xs text-muted-foreground'>
              <Loader2 className='h-4 w-4 animate-spin text-[var(--brand-clay)]' />
              正在从 Milvus 读取真实向量切片...
            </div>
          ) : isError || !doc ? (
            <div className='rounded-xl border border-destructive/30 bg-destructive/5 p-4 text-xs text-destructive'>
              切片数据读取失败或当前权限无权查看该文档。
            </div>
          ) : (
            <div className='space-y-3'>
              <div className='flex items-center justify-between rounded-xl border border-border/70 bg-secondary/40 px-3.5 py-2.5 text-[11px]'>
                <span className='flex items-center gap-1.5 font-medium text-foreground'>
                  <Database className='h-3.5 w-3.5 text-[var(--brand-sage)]' />
                  Milvus 持久化状态
                </span>
                <span className='font-num flex items-center gap-1 text-[var(--brand-sage)]'>
                  <CheckCircle2 className='h-3.5 w-3.5' />
                  {doc.synced_in_milvus
                    ? `已在 Milvus 检索集合命中 ${chunks.length} 条记录`
                    : '本地切分预览（待同步）'}
                </span>
              </div>

              {chunks.map((ch) => (
                <div
                  key={`${ch.milvus_id}-${ch.chunk_index}`}
                  className='space-y-2 rounded-xl border border-border/80 bg-card p-4 text-xs shadow-2xs'
                >
                  <div className='flex items-center justify-between gap-2'>
                    <div className='flex items-center gap-2'>
                      <span className='font-num rounded-md bg-[var(--brand-clay-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--brand-clay)]'>
                        Chunk #{ch.chunk_index + 1}
                      </span>
                      <span className='font-num text-[11px] text-muted-foreground'>
                        ID: {ch.milvus_id}
                      </span>
                    </div>
                    <span className='font-num text-[11px] text-muted-foreground'>
                      {ch.char_count} 字符
                    </span>
                  </div>
                  <p className='break-words whitespace-pre-wrap text-[12px] leading-relaxed text-foreground/90'>
                    {ch.content}
                  </p>
                </div>
              ))}
            </div>
          )}
        </div>

        {doc && (
          <SheetFooter className='border-t border-border/70 bg-muted/20 px-5 py-3.5'>
            <div className='flex w-full items-center justify-between gap-2'>
              <Button variant='outline' size='sm' onClick={onClose}>
                关闭
              </Button>
              <Button
                size='sm'
                onClick={() => {
                  const keyword = doc.title.replace(/[《》]/g, '')
                  onTestDocInPlayground(`${keyword} 的核心规则与关键指标是什么？`)
                  onClose()
                }}
              >
                <Play className='me-1.5 h-3.5 w-3.5' />
                带入实验台检索测试
              </Button>
            </div>
          </SheetFooter>
        )}
      </SheetContent>
    </Sheet>
  )
}
