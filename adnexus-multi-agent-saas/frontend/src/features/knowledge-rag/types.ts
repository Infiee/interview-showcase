export type RetrievalMode = 'hybrid_rerank' | 'hybrid_rrf' | 'dense_only' | 'bm25_only'

export interface KnowledgeDocItem {
  id: string
  title: string
  category: string
  visibility: 'public' | 'internal' | string
  source_type: string
  chunk_size: number
  chunk_overlap: number
  chunk_count: number
  char_count: number
  milvus_synced: boolean
  content: string
  created_at: string
  updated_at: string
}

export interface KnowledgeOverviewResponse {
  is_internal: boolean
  actor_role: string
  pipeline_info: {
    collection_name: string
    embedding_dim: number
    dense_index: string
    sparse_index: string
    milvus_row_count: number
    embedding_model: string
    rerank_model: string
    llm_primary_model: string
    siliconflow_configured: boolean
    llm_configured: boolean
    total_docs: number
    total_chunks: number
  }
  categories: string[]
  documents: KnowledgeDocItem[]
  preset_queries: {
    label: string
    tag: string
    query: string
  }[]
}

export interface MilvusChunkItem {
  milvus_id: string
  chunk_index: number
  char_count: number
  content: string
  visibility: string
}

export interface DocumentChunksResponse {
  document: {
    id: string
    title: string
    category: string
    visibility: string
    chunk_size: number
    chunk_overlap: number
    chunk_count: number
    milvus_synced: boolean
    synced_in_milvus: boolean
  }
  chunks: MilvusChunkItem[]
}

export interface DiagnosticHit {
  id?: string | number
  doc_id: string
  doc_title: string
  category: string
  visibility?: string
  chunk_index: number
  content: string
  rrf_score: number
  dense_rank: number | null
  dense_score: number | null
  bm25_rank: number | null
  bm25_score: number | null
  coarse_rank: number
  final_rank: number
  rank_delta: number
  rerank_score: number | null
  reranked: boolean
}

export interface RetrieveResponse {
  query: string
  mode: RetrievalMode
  embed_source: string
  rerank_used: boolean
  recall_count: number
  dense_recall_count?: number
  bm25_recall_count?: number
  timings: {
    embed_ms: number
    recall_ms: number
    rerank_ms: number
    total_ms: number
  }
  hits: DiagnosticHit[]
}

export interface CompareResponse {
  query: string
  embed_ms: number
  embed_source: string
  strategies: {
    mode: RetrievalMode
    label: string
    subtitle: string
    embed_source: string
    rerank_used: boolean
    recall_count: number
    timings: {
      embed_ms: number
      recall_ms: number
      rerank_ms: number
      total_ms: number
    }
    hits: DiagnosticHit[]
  }[]
}

export const MODE_OPTIONS: { value: RetrievalMode; label: string; short: string }[] = [
  { value: 'hybrid_rerank', label: '混合检索 + BGE Rerank 精排', short: 'Hybrid + Rerank' },
  { value: 'hybrid_rrf', label: '仅 Milvus RRF 混合粗排', short: 'RRF 粗排' },
  { value: 'dense_only', label: '仅 bge-m3 稠密向量检索', short: 'Dense 向量' },
  { value: 'bm25_only', label: '仅中文 BM25 全文检索', short: '中文 BM25' },
]

export function extractQueryTerms(query: string): string[] {
  const raw = (query || '')
    .replace(/[？?！!。，,、：:；;（）()《》""''\s]+/g, ' ')
    .trim()
  if (!raw) return []
  const tokens = new Set<string>()
  for (const part of raw.split(' ')) {
    const p = part.trim()
    if (p.length >= 2) {
      tokens.add(p)
      // Extract meaningful 2-4 char sub-keywords for Chinese phrases
      if (/[\u4e00-\u9fff]/.test(p) && p.length > 4) {
        const subMatches = p.match(/[\u4e00-\u9fff]{2,4}/g)
        subMatches?.forEach((m) => tokens.add(m))
      }
    }
  }
  return Array.from(tokens)
    .sort((a, b) => b.length - a.length)
    .slice(0, 10)
}

export function splitHighlightedSegments(
  text: string,
  query: string
): { text: string; highlight: boolean }[] {
  const terms = extractQueryTerms(query)
  if (terms.length === 0) return [{ text, highlight: false }]
  const escaped = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))
  const regex = new RegExp(`(${escaped.join('|')})`, 'gi')
  return text
    .split(regex)
    .filter(Boolean)
    .map((part) => ({
      text: part,
      highlight: terms.some((t) => t.toLowerCase() === part.toLowerCase()),
    }))
}
