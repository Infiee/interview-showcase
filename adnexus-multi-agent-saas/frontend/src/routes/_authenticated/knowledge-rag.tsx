import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeRagPage } from '@/features/knowledge-rag'

export const Route = createFileRoute('/_authenticated/knowledge-rag')({
  component: KnowledgeRagPage,
})
