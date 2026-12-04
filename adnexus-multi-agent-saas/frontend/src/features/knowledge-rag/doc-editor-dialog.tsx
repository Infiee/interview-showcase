import { useRef, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { FileUp, Layers, Loader2, Scissors } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { type KnowledgeDocItem } from './types'

interface ChunkPreviewResult {
  chunk_size: number
  chunk_overlap: number
  chunk_count: number
  total_chars: number
  avg_chunk_chars: number
  chunks: { chunk_index: number; char_count: number; content: string }[]
}

interface DocEditorDialogProps {
  open: boolean
  editingDoc: KnowledgeDocItem | null
  initialUploadMode?: boolean
  onOpenChange: (open: boolean) => void
  onSaved: () => void
}

function resolveInitialSourceType(
  editingDoc: KnowledgeDocItem | null,
  initialUploadMode: boolean
): 'manual' | 'upload' | 'seed' {
  if (!editingDoc) return initialUploadMode ? 'upload' : 'manual'
  if (editingDoc.source_type === 'upload') return 'upload'
  if (editingDoc.source_type === 'seed') return 'seed'
  return 'manual'
}

function DocEditorForm({
  editingDoc,
  initialUploadMode = false,
  onOpenChange,
  onSaved,
}: Omit<DocEditorDialogProps, 'open'>) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [title, setTitle] = useState(editingDoc?.title ?? '')
  const [category, setCategory] = useState(editingDoc?.category ?? '业务政策')
  const [visibility, setVisibility] = useState<'internal' | 'public'>(
    editingDoc?.visibility === 'public' ? 'public' : 'internal'
  )
  const [sourceType, setSourceType] = useState<'manual' | 'upload' | 'seed'>(() =>
    resolveInitialSourceType(editingDoc, initialUploadMode)
  )
  const [chunkSize, setChunkSize] = useState(String(editingDoc?.chunk_size || 420))
  const [chunkOverlap, setChunkOverlap] = useState(String(editingDoc?.chunk_overlap ?? 70))
  const [content, setContent] = useState(editingDoc?.content ?? '')
  const [preview, setPreview] = useState<ChunkPreviewResult | null>(null)

  const previewMutation = useMutation({
    mutationFn: async () =>
      (
        await api.post<ChunkPreviewResult>('/knowledge/chunk-preview', {
          content,
          chunk_size: Number(chunkSize) || 420,
          chunk_overlap: Number(chunkOverlap) || 70,
        })
      ).data,
    onSuccess: (res) => setPreview(res),
    onError: () => toast.error('切片预览失败，请检查参数'),
  })

  const saveMutation = useMutation({
    mutationFn: async () => {
      const payload = {
        title: title.trim(),
        category: category.trim() || '业务政策',
        visibility,
        source_type: sourceType,
        chunk_size: Number(chunkSize) || 420,
        chunk_overlap: Number(chunkOverlap) || 70,
        content: content.trim(),
      }
      if (editingDoc) {
        return (await api.put(`/knowledge/documents/${editingDoc.id}`, payload)).data
      }
      return (await api.post('/knowledge/documents', payload)).data
    },
    onSuccess: (res) => {
      toast.success(
        `${editingDoc ? '文档已更新并重切' : '文档已入库 Milvus'}（共 ${res.chunk_count} 个切片，向量源：${res.embed_source}）`
      )
      onSaved()
      onOpenChange(false)
    },
    onError: () => toast.error('保存知识文档失败'),
  })

  async function handleFileSelect(file: File | undefined) {
    if (!file) return
    const text = await file.text()
    const cleanName = file.name.replace(/\.(md|markdown|txt)$/i, '')
    if (!title.trim()) {
      setTitle(`《${cleanName}》`)
    }
    setContent(text)
    setSourceType('upload')
    setPreview(null)
    toast.success(`已读取文件 ${file.name}（${text.length} 字）`)
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle className='text-base font-semibold'>
          {editingDoc ? '编辑知识文档并重切索引' : '新增 / 导入知识文档入库 Milvus'}
        </DialogTitle>
        <DialogDescription className='text-xs'>
          支持直接粘贴或导入 .md / .txt 文件，提交前可实时预览滑动窗口切分结果
        </DialogDescription>
      </DialogHeader>

      <div className='space-y-4 py-1'>
        {!editingDoc && (
          <div className='flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-border bg-secondary/35 px-4 py-3 text-xs'>
            <div className='flex items-center gap-2.5'>
              <FileUp className='h-4 w-4 text-[var(--brand-clay)]' />
              <div>
                <div className='font-medium text-foreground'>导入本地 Markdown / 文本规范</div>
                <div className='text-[11px] text-muted-foreground'>
                  支持 .md、.txt 格式，自动填充标题与正文内容
                </div>
              </div>
            </div>
            <input
              ref={fileInputRef}
              type='file'
              accept='.md,.markdown,.txt,text/markdown,text/plain'
              className='hidden'
              onChange={(e) => void handleFileSelect(e.target.files?.[0])}
            />
            <Button
              type='button'
              variant='outline'
              size='sm'
              onClick={() => fileInputRef.current?.click()}
            >
              选择 .md / .txt 文件
            </Button>
          </div>
        )}

        <div className='grid gap-3 sm:grid-cols-2'>
          <div className='space-y-1.5'>
            <Label className='text-xs'>文档标题</Label>
            <Input
              placeholder='例如：《2026 Q4 短剧CPS激励返点政策》'
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>
          <div className='space-y-1.5'>
            <Label className='text-xs'>分类标签</Label>
            <Input
              placeholder='如：短剧CPS政策 / 风控与SLA / 技术对接规范'
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            />
          </div>
        </div>

        <div className='grid gap-3 sm:grid-cols-3'>
          <div className='space-y-1.5'>
            <Label className='text-xs'>可见权限</Label>
            <Select
              value={visibility}
              onValueChange={(v) => setVisibility(v === 'public' ? 'public' : 'internal')}
            >
              <SelectTrigger className='w-full text-xs'>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value='internal'>内部机密（仅内部角色可见）</SelectItem>
                <SelectItem value='public'>对外公开（甲方亦可检索）</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className='space-y-1.5'>
            <Label className='text-xs'>切片最大字数 (chunk_size)</Label>
            <Input
              type='number'
              min={150}
              max={2000}
              className='font-num text-xs'
              value={chunkSize}
              onChange={(e) => setChunkSize(e.target.value)}
            />
          </div>
          <div className='space-y-1.5'>
            <Label className='text-xs'>重叠窗口 (overlap)</Label>
            <Input
              type='number'
              min={0}
              max={400}
              className='font-num text-xs'
              value={chunkOverlap}
              onChange={(e) => setChunkOverlap(e.target.value)}
            />
          </div>
        </div>

        <div className='space-y-1.5'>
          <div className='flex items-center justify-between'>
            <Label className='text-xs'>文档正文内容</Label>
            <span className='font-num text-[11px] text-muted-foreground'>
              当前 {content.trim().length} 字
            </span>
          </div>
          <Textarea
            rows={7}
            className='text-xs leading-relaxed'
            placeholder='粘贴制度正文、技术对接文档或渠道说明...'
            value={content}
            onChange={(e) => {
              setContent(e.target.value)
              setPreview(null)
            }}
          />
        </div>

        {preview && (
          <div className='space-y-2.5 rounded-xl border border-border/80 bg-secondary/35 p-3.5'>
            <div className='flex flex-wrap items-center justify-between gap-2 text-xs'>
              <span className='flex items-center gap-1.5 font-semibold text-foreground'>
                <Layers className='h-3.5 w-3.5 text-[var(--brand-clay)]' />
                实时切片预览
              </span>
              <div className='font-num flex items-center gap-2 text-[11px]'>
                <Badge variant='outline'>共 {preview.chunk_count} 个 Chunk</Badge>
                <Badge variant='outline'>平均 {preview.avg_chunk_chars} 字/片</Badge>
              </div>
            </div>
            <div className='max-h-48 space-y-2 overflow-x-hidden overflow-y-auto pe-1'>
              {preview.chunks.map((c) => (
                <div
                  key={c.chunk_index}
                  className='rounded-lg border border-border/70 bg-card p-2.5 text-[11.5px]'
                >
                  <div className='mb-1 flex items-center justify-between font-num text-[10.5px] text-muted-foreground'>
                    <span className='font-semibold text-[var(--brand-clay)]'>
                      Chunk #{c.chunk_index + 1}
                    </span>
                    <span>{c.char_count} 字</span>
                  </div>
                  <p className='line-clamp-3 break-words leading-relaxed text-foreground/90'>
                    {c.content}
                  </p>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      <DialogFooter className='flex-wrap gap-2'>
        <Button
          type='button'
          variant='outline'
          size='sm'
          disabled={!content.trim() || previewMutation.isPending}
          onClick={() => previewMutation.mutate()}
        >
          {previewMutation.isPending ? (
            <Loader2 className='me-1.5 h-3.5 w-3.5 animate-spin' />
          ) : (
            <Scissors className='me-1.5 h-3.5 w-3.5' />
          )}
          实时预览切片
        </Button>
        <div className='flex items-center gap-2'>
          <Button type='button' variant='ghost' size='sm' onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            type='button'
            size='sm'
            disabled={!title.trim() || !content.trim() || saveMutation.isPending}
            onClick={() => saveMutation.mutate()}
          >
            {saveMutation.isPending && <Loader2 className='me-1.5 h-3.5 w-3.5 animate-spin' />}
            {editingDoc ? '保存并重切入库' : '切片并写入 Milvus'}
          </Button>
        </div>
      </DialogFooter>
    </>
  )
}

export function DocEditorDialog({
  open,
  editingDoc,
  initialUploadMode = false,
  onOpenChange,
  onSaved,
}: DocEditorDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className='max-h-[90vh] overflow-x-hidden overflow-y-auto sm:max-w-3xl'>
        {open && (
          <DocEditorForm
            key={`${editingDoc?.id ?? 'create'}-${initialUploadMode ? 'upload' : 'manual'}`}
            editingDoc={editingDoc}
            initialUploadMode={initialUploadMode}
            onOpenChange={onOpenChange}
            onSaved={onSaved}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}
