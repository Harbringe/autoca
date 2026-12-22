import { createFileRoute } from '@tanstack/react-router'
import { SupportScreen } from '@/features/support/SupportScreen'

export const Route = createFileRoute('/_app/support/')({ component: SupportScreen })
