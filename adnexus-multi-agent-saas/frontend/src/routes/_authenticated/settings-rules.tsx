import { createFileRoute } from '@tanstack/react-router'
import { SettingsRulesPage } from '@/features/settings-rules'

export const Route = createFileRoute('/_authenticated/settings-rules')({
  component: SettingsRulesPage,
})
