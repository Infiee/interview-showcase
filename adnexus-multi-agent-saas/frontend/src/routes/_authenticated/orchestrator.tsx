import { createFileRoute } from '@tanstack/react-router'
import { OrchestratorPage } from '@/features/orchestrator'

export const Route = createFileRoute('/_authenticated/orchestrator')({
  component: OrchestratorPage,
})
