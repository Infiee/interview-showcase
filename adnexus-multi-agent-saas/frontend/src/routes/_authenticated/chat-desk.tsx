import { createFileRoute } from '@tanstack/react-router'
import { ChatDesk } from '@/features/chat-desk'

export const Route = createFileRoute('/_authenticated/chat-desk')({
  component: ChatDesk,
})
