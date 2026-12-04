import { createFileRoute } from '@tanstack/react-router'
import { AuthenticatedShell } from '@/components/layout/authenticated-shell'

export const Route = createFileRoute('/_authenticated')({
  component: AuthenticatedShell,
})
